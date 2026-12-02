/* 单行工具栏的收纳规则：剪辑动作在左、播放居中、时间码/缩放在右。
   宽了全放，窄了按顺序收进「更多」：先重做，再把帧号输入收成点时间码，
   最后收「显示全片」。播放、定位、修复永远常驻。纯函数 + 一次性的 DOM 接线。 */
(function () {
  'use strict';

  var ITEMS = [
    { id: 'cut-redo', label: '重做剪辑', fit: 'low' },
    { id: 'frame-jump-input', label: '跳转到帧', fit: 'mid' },
  ];

  function tierOf(width) {
    var w = Number(width) || 0;
    if (w >= 1040) return 'wide';
    if (w >= 880) return 'mid';
    if (w >= 700) return 'narrow';
    return 'tiny';
  }

  function plan(width) {
    var tier = tierOf(width);
    var hidden = ITEMS.filter(function (item) {
      if (item.fit === 'low') return tier !== 'wide';
      if (item.fit === 'mid') return tier === 'narrow' || tier === 'tiny';
      return tier === 'tiny';
    }).map(function (item) { return item.id; });
    return { tier: tier, hidden: hidden };
  }

  function labels(hidden) {
    return ITEMS.filter(function (item) { return hidden.indexOf(item.id) >= 0; }).map(function (item) { return item.label; });
  }

  function attach(doc) {
    var row = doc.getElementById('frame-jumper'), more = doc.getElementById('toolbar-more');
    if (!row || !more) return null;
    var state = { plan: plan(row.clientWidth) };
    var frame = 0;

    function apply() {
      state.plan = plan(row.clientWidth);
      row.dataset.w = state.plan.tier;
      var count = state.plan.hidden.length;
      // 没有东西被收起时不摆一个点了没反应的按钮。
      more.hidden = count === 0;
      more.setAttribute('aria-disabled', String(count === 0));
      more.title = count ? '更多：' + labels(state.plan.hidden).join('、') : '更多工具栏动作';
    }

    function schedule() {
      if (frame) return;
      if (typeof requestAnimationFrame !== 'function') { apply(); return; }
      frame = requestAnimationFrame(function () { frame = 0; apply(); });
    }

    function jumpToFrame() {
      var input = doc.getElementById('frame-input');
      if (!input) return;
      row.classList.add('is-jumping');
      input.focus();
      if (input.select) input.select();
    }

    if (typeof ResizeObserver === 'function') new ResizeObserver(schedule).observe(row);
    else window.addEventListener('resize', schedule);
    apply();

    more.addEventListener('click', function (event) {
      event.stopPropagation();
      if (!state.plan.hidden.length) return;
      var rect = more.getBoundingClientRect();
      var items = state.plan.hidden.map(function (id) {
        if (id === 'frame-jump-input') return { label: '跳转到帧', action: jumpToFrame };
        var el = doc.getElementById(id);
        if (!el) return null;
        return { label: el.getAttribute('aria-label') || el.title || id, action: function () { el.click(); } };
      }).filter(Boolean);
      if (window.Timeline && window.Timeline._showContextMenu) window.Timeline._showContextMenu(rect.left, rect.bottom + 4, items);
    });

    var input = doc.getElementById('frame-input'), timecode = doc.getElementById('timecode');
    if (timecode) timecode.addEventListener('click', jumpToFrame);
    if (input) {
      input.addEventListener('blur', function () { row.classList.remove('is-jumping'); });
      input.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' || event.key === 'Escape') input.blur();
      });
    }
    return { apply: apply, state: state };
  }

  var api = { plan: plan, labels: labels, attach: attach, ITEMS: ITEMS };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else window.App = window.App || {}, window.App.ToolbarFit = api;
  if (typeof document !== 'undefined' && document.addEventListener) {
    document.addEventListener('DOMContentLoaded', function () {
      if (typeof module === 'undefined' || !module.exports) attach(document);
    });
  }
})();
