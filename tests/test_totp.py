"""codeagent.web.totp 单元测试：RFC 6238 向量、±1 窗口、重放防护、失败限速、secret 存储。

锁死的行为（见 docs/webui-totp-login.md）：
- RFC 6238 官方测试向量（HMAC-SHA1，8 位 / 6 位）
- 窗口 ±1 步有效，-2/+2 步拒绝
- 限速：15 分钟内 5 次失败 → 锁 15 分钟，成功清零
- secret 文件 0600；环境变量优先；未配置 → 关闭
"""
import base64
import stat
from pathlib import Path

import pytest

from codeagent.web import totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode("ascii")

# RFC 6238 Appendix B 的 SHA1 向量（8 位）
RFC_VECTORS = [
    (59, "94287082", "287082"),
    (1111111109, "07081804", "081804"),
    (1111111111, "14050471", "050471"),
    (1234567890, "89005924", "005924"),
    (2000000000, "69279037", "279037"),
    (20000000000, "65353130", "353130"),
]


# ---------- RFC 6238 ----------
@pytest.mark.parametrize("ts,code8,code6", RFC_VECTORS)
def test_rfc6238_vectors(ts, code8, code6):
    assert totp.code_at(RFC_SECRET, now=ts, digits=8) == code8
    assert totp.code_at(RFC_SECRET, now=ts, digits=6) == code6
    assert totp.verify_code(RFC_SECRET, code6, now=ts) is True


def test_verify_rejects_wrong_code():
    assert totp.verify_code(RFC_SECRET, "000000", now=1111111109) is False


def test_verify_rejects_short_or_non_digit():
    ts = 1111111109
    assert totp.verify_code(RFC_SECRET, "81804", now=ts) is False   # 截短一位不能当命中
    assert totp.verify_code(RFC_SECRET, "abcdef", now=ts) is False
    assert totp.verify_code(RFC_SECRET, "", now=ts) is False
    assert totp.verify_code(RFC_SECRET, None, now=ts) is False


def test_verify_rejects_bad_secret():
    assert totp.verify_code("not-valid-base32!!", "123456", now=1111111109) is False
    assert totp.verify_code("", "123456", now=1111111109) is False


def test_normalize_code_accepts_grouped_digits():
    assert totp.normalize_code("123 456") == "123456"
    assert totp.normalize_code(" 123456 ") == "123456"
    assert totp.normalize_code(123456) == "123456"


# ---------- 非 ASCII 数字（回归：str.isdigit() 为 True → compare_digest 抛 TypeError → 500） ----------
UNICODE_DIGIT_CODES = [
    "١٢٣٤٥٦",   # 阿拉伯-印地数字
    "１２３４５６",  # 全角数字
    "¹²³⁴⁵⁶",   # 上标数字
    "12٣456",   # 只混入一个非 ASCII 数字
]


@pytest.mark.parametrize("code", UNICODE_DIGIT_CODES)
def test_verify_rejects_unicode_digits_without_raising(code):
    assert code.isdigit()  # 这正是旧实现的漏判点：isdigit() 挡不住它们
    assert totp.is_ascii_digits(code) is False
    assert totp.verify_code(RFC_SECRET, code, now=1111111109) is False


def test_is_ascii_digits_accepts_ascii_only():
    assert totp.is_ascii_digits("123456") is True
    assert totp.is_ascii_digits("0") is True
    assert totp.is_ascii_digits("") is False
    assert totp.is_ascii_digits("１２") is False
    assert totp.is_ascii_digits("12 34") is False
    assert totp.is_ascii_digits(123456) is False


@pytest.mark.parametrize("value", ["1234\n", "123456\n", "\n123456", "12\n34"])
def test_is_ascii_digits_rejects_trailing_newline(value):
    """回归：``^[0-9]+$`` + re.match 会放行末尾换行（'1234\\n' 曾为 True）→ 改用 fullmatch。"""
    assert totp.is_ascii_digits(value) is False


@pytest.mark.parametrize("code", UNICODE_DIGIT_CODES)
def test_replay_guard_rejects_unicode_digits_without_raising(code):
    g = totp.ReplayGuard()
    now = 1111111110.0
    assert g.verify(RFC_SECRET, code, now=now) is False
    # 无效尝试不消耗 step：同一时刻的正确码随后仍可成功一次
    assert g.verify(RFC_SECRET, totp.code_at(RFC_SECRET, now=now), now=now) is True


def test_replay_guard_non_ascii_secret_does_not_raise():
    g = totp.ReplayGuard()
    assert g.verify("秘密不是-base32", "123456", now=1111111110.0) is False


# ---------- 窗口 ±1 ----------
def test_window_accepts_adjacent_steps():
    now = 1111111110.0
    for offset in (-1, 0, 1):
        code = totp.code_at(RFC_SECRET, now=now + offset * totp.PERIOD_SEC)
        assert totp.verify_code(RFC_SECRET, code, now=now) is True, offset


def test_window_rejects_far_steps():
    now = 1111111110.0
    for offset in (-2, 2):
        code = totp.code_at(RFC_SECRET, now=now + offset * totp.PERIOD_SEC)
        assert totp.verify_code(RFC_SECRET, code, now=now) is False, offset


# ---------- secret / URI ----------
def test_generate_secret_is_valid_base32_160bit():
    s = totp.generate_secret()
    assert len(s) == 32 and "=" not in s
    assert len(totp.decode_secret(s)) == 20
    assert totp.generate_secret() != s


def test_provisioning_uri_contains_issuer_account_secret():
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP")
    assert uri.startswith("otpauth://totp/CodeAgent%3Awebui?")
    assert "secret=JBSWY3DPEHPK3PXP" in uri
    assert "issuer=CodeAgent" in uri
    assert "digits=6" in uri and "period=30" in uri


# ---------- 重放防护 ----------
def test_replay_guard_rejects_same_step_twice():
    g = totp.ReplayGuard()
    now = 1111111110.0
    code = totp.code_at(RFC_SECRET, now=now)
    assert g.verify(RFC_SECRET, code, now=now) is True
    assert g.verify(RFC_SECRET, code, now=now) is False
    # 下一步的新码可用
    next_code = totp.code_at(RFC_SECRET, now=now + totp.PERIOD_SEC)
    assert g.verify(RFC_SECRET, next_code, now=now + totp.PERIOD_SEC) is True


def test_replay_guard_resets_when_secret_changes():
    g = totp.ReplayGuard()
    other = totp.generate_secret()
    now = 1111111110.0
    assert g.verify(RFC_SECRET, totp.code_at(RFC_SECRET, now=now), now=now) is True
    assert g.verify(other, totp.code_at(other, now=now), now=now) is True


def test_replay_guard_reset():
    g = totp.ReplayGuard()
    now = 1111111110.0
    code = totp.code_at(RFC_SECRET, now=now)
    assert g.verify(RFC_SECRET, code, now=now) is True
    g.reset()
    assert g.verify(RFC_SECRET, code, now=now) is True


# ---------- 失败限速 ----------
class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def test_limiter_locks_after_five_failures():
    ck = _Clock()
    lim = totp.AttemptLimiter(clock=ck)
    for i in range(totp.MAX_FAILURES - 1):
        assert lim.record_failure() == 0
        assert lim.retry_after() == 0
    assert lim.record_failure() == totp.LOCKOUT_SEC
    assert lim.retry_after() == totp.LOCKOUT_SEC


def test_limiter_lock_expires_after_lockout():
    ck = _Clock()
    lim = totp.AttemptLimiter(clock=ck)
    for _ in range(totp.MAX_FAILURES):
        lim.record_failure()
    ck.t += totp.LOCKOUT_SEC - 1
    assert lim.retry_after() == 1
    ck.t += 2
    assert lim.retry_after() == 0
    # 解锁后从头计数（第 1 次失败不再立刻锁）
    assert lim.record_failure() == 0


def test_limiter_success_clears():
    ck = _Clock()
    lim = totp.AttemptLimiter(clock=ck)
    for _ in range(totp.MAX_FAILURES - 1):
        lim.record_failure()
    lim.record_success()
    for _ in range(totp.MAX_FAILURES - 1):
        assert lim.record_failure() == 0
    assert lim.retry_after() == 0


def test_limiter_old_failures_fall_out_of_window():
    ck = _Clock()
    lim = totp.AttemptLimiter(clock=ck)
    for _ in range(totp.MAX_FAILURES - 1):
        lim.record_failure()
    ck.t += totp.WINDOW_SEC + 1
    assert lim.record_failure() == 0  # 旧失败已滑出窗口
    assert lim.retry_after() == 0


def test_limiter_approximate_retry_after_is_ceil():
    ck = _Clock()
    lim = totp.AttemptLimiter(clock=ck)
    for _ in range(totp.MAX_FAILURES):
        lim.record_failure()
    ck.t += 0.2
    assert lim.retry_after() == totp.LOCKOUT_SEC


# ---------- secret 存储 ----------
def test_save_secret_is_0600_and_readable(tmp_path: Path):
    p = totp.save_secret("JBSWY3DPEHPK3PXP", tmp_path)
    assert p == tmp_path / "config" / "totp.secret"
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert totp.get_totp_secret(tmp_path) == "JBSWY3DPEHPK3PXP"
    assert totp.totp_enabled(tmp_path) is True


def test_missing_secret_means_disabled(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(totp.ENV_SECRET, raising=False)
    assert totp.get_totp_secret(tmp_path) == ""
    assert totp.totp_enabled(tmp_path) is False


def test_env_secret_overrides_file(tmp_path: Path, monkeypatch):
    totp.save_secret("FILEFILEFILEFILE", tmp_path)
    monkeypatch.setenv(totp.ENV_SECRET, "ENVENVENVENVENV")
    assert totp.get_totp_secret(tmp_path) == "ENVENVENVENVENV"


def test_qr_ascii_never_raises():
    out = totp.render_qr_ascii("otpauth://totp/x")
    assert out is None or isinstance(out, str)


def test_global_runtime_state_reset():
    now = 1111111110.0
    code = totp.code_at(RFC_SECRET, now=now)
    for _ in range(totp.MAX_FAILURES):
        totp.login_limiter.record_failure()
    assert totp.login_limiter.retry_after() > 0
    assert totp.login_replay.verify(RFC_SECRET, code, now=now) is True
    totp.reset_runtime_state()
    assert totp.login_limiter.retry_after() == 0
    # 重放记录一并清空：同一步的码又可接受
    assert totp.login_replay.verify(RFC_SECRET, code, now=now) is True
