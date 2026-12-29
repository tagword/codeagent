/* 01g-tts-voice-link.js — 朗读面板「去语音设置」：切到配置页并滚到 #fieldsetVoice。
 * 声纹锁 / 全双工 / 录音保存控件已挪到配置页「语音」fieldset，
 * 各控件本身仍由 06h/06i/06e 按 id 绑定，这里只负责跳转。 */
(function initTtsVoiceSettingsLink() {
  var link = document.getElementById('composeTtsVoiceSettingsLink');
  if (!link) return;
  link.addEventListener('click', function (e) {
    e.preventDefault();
    if (typeof activatePage === 'function') activatePage('config');
    var target = document.getElementById('fieldsetVoice');
    if (!target) return;
    // 配置页刚显示时布局未完成，等下一帧再滚动
    requestAnimationFrame(function () {
      target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  });
})();
