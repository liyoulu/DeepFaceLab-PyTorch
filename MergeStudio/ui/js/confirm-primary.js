/* 确认主角：什么时候出现、是一键还是要先点人。
   纯函数，只吃状态、不碰 DOM——预览下沿那条提示的规则都在这里，方便单测。
   规则（见《界面改造实施方案》§1）：
   - 只在"单人试换还没绑定主角"的帧上出现；
   - 一张可用脸 → 直接确认；多张脸 → 先点原片里的人；
   - 播放、跳过这一帧、脸已进参考库时都不出现。 */
(function () {
  'use strict';

  function decide(input) {
    var trial = !!(input && input.trial);
    var faces = (input && input.faces) || [];
    var frame = input && input.frame;
    if (!trial) return { show: false, reason: 'bound' };
    if (input.playing) return { show: false, reason: 'playing' };
    if (input.dismissedFrame === frame) return { show: false, reason: 'dismissed' };
    if (!faces.length) return { show: false, reason: 'no-face' };

    if (faces.length === 1) {
      return {
        show: true, mode: 'single', picked: faces[0].key, canConfirm: true,
        title: '这次换的是这张脸吗？',
        hint: '确认后全片沿用；绑错了按 Ctrl+Z 撤销'
      };
    }
    var picked = faces.some(function (face) { return face.key === input.picked; }) ? input.picked : '';
    return {
      show: true, mode: 'multi', picked: picked, canConfirm: !!picked,
      title: '这一帧有 ' + faces.length + ' 张脸：点原片里要换的那个人',
      hint: picked ? '已选中 1 张，确认主角后全片沿用' : '选好再确认；不是主角就换一帧'
    };
  }

  /* 人物 id：crypto.randomUUID 只在安全上下文里有；从局域网 IP 打开 8002 时它是 undefined，
     不能因为这一下让人点「确认主角」没反应。 */
  function newPersonId(cryptoLike) {
    try {
      if (cryptoLike && typeof cryptoLike.randomUUID === 'function') return cryptoLike.randomUUID();
    } catch (_) {}
    return 'person-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  }

  var api = { decide: decide, newPersonId: newPersonId };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else (window.App = window.App || {}).ConfirmPrimary = api;
})();
