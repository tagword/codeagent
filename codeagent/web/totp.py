"""WebUI TOTP 登录：RFC 6238（HMAC-SHA1 / 30s / 6 位 / ±1 步窗口）。

设计取舍（见 docs/webui-totp-login.md）：
- 纯 stdlib 实现，不引入硬依赖（hmac/hashlib/base64/struct）；
- secret 存 ``config/totp.secret``（0600），环境变量 ``CODEAGENT_WEBUI_TOTP_SECRET`` 覆盖；
  未配置 → TOTP 登录关闭（不影响长 token 登录）；
- 6 位码只有 10^6 空间，**失败限速是前置条件**而不是可选项；
- 所有比较走 ``hmac.compare_digest``；secret 不进任何响应/日志。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import math
import os
import re
import secrets
import struct
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode

SECRET_FILENAME = "totp.secret"
ENV_SECRET = "CODEAGENT_WEBUI_TOTP_SECRET"
ISSUER = "CodeAgent"
ACCOUNT = "webui"

PERIOD_SEC = 30
DIGITS = 6
WINDOW = 1

# 失败限速参数：15 分钟内 5 次失败 → 锁 15 分钟（全局计数，单人内网足够）
MAX_FAILURES = 5
WINDOW_SEC = 15 * 60
LOCKOUT_SEC = 15 * 60


# ── secret 编解码 ────────────────────────────────────────
def generate_secret(num_bytes: int = 20) -> str:
    """生成 base32 secret（20 字节 = 160 bit，无 '=' 填充，适合 otpauth/手输）。"""
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def normalize_secret(secret: str | None) -> str:
    """去空白/短横线、统一大写、补回 base32 填充。空值返回空串。"""
    raw = (secret or "").strip().replace(" ", "").replace("-", "").upper()
    if not raw:
        return ""
    pad = (-len(raw)) % 8
    return raw + "=" * pad


def decode_secret(secret: str | None) -> bytes | None:
    norm = normalize_secret(secret)
    if not norm:
        return None
    try:
        return base64.b32decode(norm, casefold=True)
    except Exception:
        return None


def normalize_code(raw: object) -> str:
    """验证器常按 3+3 分组显示（'123 456'），去掉所有空白后应剩 6 位数字。

    只做空白剥离，**不**做 Unicode 数字归一化：非 ASCII 数字（"١٢٣٤٥٦" / "１２３４５６"）
    一律按无效码处理（见 ``is_ascii_digits``）。
    """
    return "".join(str(raw or "").split())


# fullmatch 而非 match：`$` 允许末尾的换行（"1234\n" 会被 match 放行）
_ASCII_DIGITS_RE = re.compile(r"[0-9]+")


def is_ascii_digits(value: object) -> bool:
    """是否纯 ASCII 数字串。

    为什么不能用 ``str.isdigit()``：Unicode 数字（阿拉伯-印地 "١٢٣٤٥٦"、全角 "１２３４５６"、
    上标 "¹²³"）的 isdigit() 同样返回 True，但 ``hmac.compare_digest`` 对含非 ASCII 的
    str **直接抛 TypeError** → 接口 500，且异常发生在限速记账之前（失败没被计数）。
    """
    return isinstance(value, str) and bool(_ASCII_DIGITS_RE.fullmatch(value))


# ── HOTP / TOTP ──────────────────────────────────────────
def hotp_bytes(key: bytes, counter: int, digits: int = DIGITS) -> str:
    """RFC 4226 HOTP：HMAC-SHA1 + 动态截断。digits 可调（RFC 6238 向量是 8 位）。"""
    if counter < 0:
        return ""
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code_int = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def time_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // PERIOD_SEC)


def code_at(secret: str, now: float | None = None, digits: int = DIGITS, step_offset: int = 0) -> str:
    """给定时刻（可偏移步数）的 TOTP 码；secret 无法解码时返回空串。"""
    key = decode_secret(secret)
    if not key:
        return ""
    return hotp_bytes(key, time_step(now) + step_offset, digits)


def _matched_step(
    secret: str, code: str, now: float | None, window: int, digits: int = DIGITS
) -> int | None:
    """在 ±window 步内找到匹配的 time step（找不到返回 None）。

    用 compare_digest 逐位比较；window 步的码都视为有效（容忍 ~90s 时钟漂移）。
    位数必须恰好等于 digits —— 否则「截短一位」的猜测会被当成命中。
    必须是 ASCII 数字（见 ``is_ascii_digits``），比较统一走 bytes，compare_digest 不会抛错。
    """
    key = decode_secret(secret)
    if not key or len(code) != digits or not is_ascii_digits(code):
        return None
    step = time_step(now)
    # bytes 比较：compare_digest 只对含非 ASCII 的 str 抛 TypeError，bytes 永不抛。
    # 上面已校验纯 ASCII 数字，此处严格 encode 不会失败
    code_bytes = code.encode("ascii")
    for offset in range(-window, window + 1):
        candidate = step + offset
        if candidate < 0:
            continue
        expected = hotp_bytes(key, candidate, digits).encode("ascii")
        if hmac.compare_digest(expected, code_bytes):
            return candidate
    return None


def verify_code(
    secret: str, code: object, now: float | None = None, window: int = WINDOW, digits: int = DIGITS
) -> bool:
    """校验 TOTP 码（纯函数，无状态）。code 必须是恰好 digits 位数字。"""
    return _matched_step(secret, normalize_code(code), now, window, digits) is not None


def render_qr_ascii(uri: str) -> str | None:
    """终端二维码（可选依赖 ``qrcode``）。缺库或渲染失败返回 None，绝不抛错。"""
    try:
        import qrcode
    except Exception:
        return None
    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(uri)
        qr.make(fit=True)
        buf = io.StringIO()
        qr.print_ascii(out=buf, invert=True)
        return buf.getvalue()
    except Exception:
        return None


def provisioning_uri(
    secret: str, account: str = ACCOUNT, issuer: str = ISSUER,
    digits: int = DIGITS, period: int = PERIOD_SEC,
) -> str:
    """otpauth:// URI，供验证器扫码或手输。"""
    label = quote(f"{issuer}:{account}")
    params = urlencode({
        "secret": normalize_secret(secret).rstrip("="),
        "issuer": issuer,
        "algorithm": "SHA1",
        "digits": digits,
        "period": period,
    })
    return f"otpauth://totp/{label}?{params}"


# ── 重放防护 ─────────────────────────────────────────────
class ReplayGuard:
    """同一 time step 的码只接受一次（被截获的旧码无法在窗口内重复使用）。

    按 secret 指纹隔离：``totp-init --force`` 重置 secret 后旧记录作废，
    新 secret 的当前码不会被「上一把 secret 用过的 step」误挡。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_step = -1
        self._secret_fp = ""

    def verify(self, secret: str, code: object, now: float | None = None, window: int = WINDOW) -> bool:
        step = _matched_step(secret, normalize_code(code), now, window)
        if step is None:
            return False
        # utf-8 指纹：secret 含非 ASCII 时 encode("ascii") 会抛 UnicodeEncodeError
        fp = hashlib.sha256(normalize_secret(secret).encode("utf-8", "replace")).hexdigest()[:16]
        with self._lock:
            if fp != self._secret_fp:
                self._secret_fp = fp
                self._last_step = -1
            if step <= self._last_step:
                return False
            self._last_step = step
            return True

    def reset(self) -> None:
        with self._lock:
            self._last_step = -1
            self._secret_fp = ""


# ── 失败限速（滑窗 + 锁定） ───────────────────────────────
class AttemptLimiter:
    """全局失败限速：window_sec 内失败 max_failures 次 → 锁定 lockout_sec。

    单实例内存实现（不做持久化）；clock 可注入便于单测。
    """

    def __init__(
        self,
        max_failures: int = MAX_FAILURES,
        window_sec: int = WINDOW_SEC,
        lockout_sec: int = LOCKOUT_SEC,
        clock=time.time,
    ) -> None:
        self.max_failures = max_failures
        self.window_sec = window_sec
        self.lockout_sec = lockout_sec
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: list[float] = []
        self._locked_until = 0.0

    def retry_after(self) -> int:
        """剩余锁定秒数（向上取整）；未锁定返回 0。"""
        with self._lock:
            remaining = self._locked_until - self._clock()
            return math.ceil(remaining) if remaining > 0 else 0

    def record_failure(self) -> int:
        """记一次失败；本次失败触发锁定则返回锁定秒数，否则 0。"""
        now = self._clock()
        with self._lock:
            self._failures = [t for t in self._failures if now - t < self.window_sec]
            self._failures.append(now)
            if len(self._failures) >= self.max_failures:
                self._failures.clear()
                self._locked_until = now + self.lockout_sec
                return self.lockout_sec
            return 0

    def record_success(self) -> None:
        """成功即清零（失败计数与锁定一并解除）。"""
        with self._lock:
            self._failures.clear()
            self._locked_until = 0.0

    def reset(self) -> None:
        self.record_success()


# 进程级单例（单实例、单人使用；路由与测试共用）
login_limiter = AttemptLimiter()
login_replay = ReplayGuard()


def reset_runtime_state() -> None:
    """清空限速与重放状态（测试 / 手工解锁用；不触碰 secret）。"""
    login_limiter.reset()
    login_replay.reset()


# ── secret 存储 ──────────────────────────────────────────
def _default_root() -> Path:
    from seed.core.config_plane import project_root

    return project_root()


def secret_file_path(project_root: Path | None = None) -> Path:
    root = project_root if project_root is not None else _default_root()
    return Path(root) / "config" / SECRET_FILENAME


def get_totp_secret(project_root: Path | None = None) -> str:
    """环境变量优先，其次 ``config/totp.secret``；都没有返回空串（= 关闭）。"""
    raw = os.environ.get(ENV_SECRET, "").strip()
    if raw:
        return raw
    path = secret_file_path(project_root)
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def totp_enabled(project_root: Path | None = None) -> bool:
    return bool(get_totp_secret(project_root))


def save_secret(secret: str, project_root: Path | None = None) -> Path:
    """以 0600 落盘（先建文件再写，避免短暂世界可读）。"""
    path = secret_file_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (secret.strip() + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path
