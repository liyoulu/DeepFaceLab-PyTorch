/* 从修复面板返回原位：入口记下项目/素材/剪辑实例/源帧/成片帧/缩放/滚动/焦点，
   应用或关闭后回到同一处。规则（见《界面改造实施方案》§2）：
   - 重复素材以剪辑实例为准，不看"第一次出现"；
   - 素材或项目换了就不恢复，也不假装恢复；
   - 原位置被后来的修剪弄没了，就落到同一剪辑里最近的有效帧。 */
(function () {
  'use strict';

  function decide(snapshot, now) {
    if (!snapshot) return { restore: false, reason: 'none' };
    if (snapshot.projectId && now.projectId !== snapshot.projectId) return { restore: false, reason: 'project' };
    if (snapshot.path && now.path !== snapshot.path) return { restore: false, reason: 'asset' };
    if (!now.clipExists) return { restore: false, reason: 'clip' };

    // 剪辑没动过：原成片帧就是原位置。
    if (now.revision === snapshot.revision) return { restore: true, frame: snapshot.sequenceFrame, exact: true };

    // 动过：优先把同一个源帧映射回现在的成片位置（前面的修剪会顺移，后面的不影响）。
    if (Number.isInteger(now.movedFrame)) return { restore: true, frame: now.movedFrame, exact: false };

    // 那一帧已经被剪掉了：落在同一剪辑内最近的有效帧。
    if (!Number.isFinite(now.clipStart) || !Number.isFinite(now.clipEnd)) return { restore: false, reason: 'trimmed' };
    const frame = Math.min(now.clipEnd, Math.max(now.clipStart, snapshot.sequenceFrame));
    return { restore: true, frame, exact: false, clamped: true };
  }

  var api = { decide: decide };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else (window.App = window.App || {}).RepairReturn = api;
})();
