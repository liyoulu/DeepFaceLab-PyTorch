/* 顶栏分组后的收口 + 导入按钮的「其他导入方式」菜单。 */
(function () {
  'use strict';

  function item(id) {
    var el = document.getElementById(id);
    return el ? { label: el.getAttribute('aria-label') || el.title || id, checked: el.getAttribute('aria-pressed') === 'true', action: function () { el.click(); } } : null;
  }

  // ── 1. 「导入视频」旁边的 ⌄ → 其他导入方式 ─────────────────────────────
  // 这一段必须在最前面，而且**不能被任何提前 return 跳过**：
  // 2026-10-23 088fd50 把顶栏下拉换成 `var BUTTON = null` 却留着 addEventListener，
  // 加载即抛 TypeError → 中断整个 IIFE，这个下拉从此点了没反应；
  // 2026-10-25 3649692 用 `if (!BUTTON) return;` 把抛错"修好"了，
  // 但那个 return 一样会跳过这一段 —— 同一个洞又补回去了一次。
  // 主按钮（#empty-import-video → 文件选择器）由 app.js 单独绑定，所以只有 ⌄ 是死的。
  var importMore = document.getElementById('empty-import-more');
  if (importMore) {
    importMore.addEventListener('click', function (event) {
      event.stopPropagation();
      if (!window.Timeline || !window.Timeline._showContextMenu) return;
      var rect = importMore.getBoundingClientRect();
      var items = [
        { label: '上传视频', action: function () { document.getElementById('video-import-input').click(); } },
        { label: '浏览目录', action: function () { window.App?.openVideoBrowser?.('', true); } }
      ];
      // 最近打开收进菜单里（空态不直接铺开）；路径大小写不敏感去重，最多 5 条。
      var recents = [];
      try { recents = JSON.parse(localStorage.getItem('ms-recent-videos') || '[]'); } catch (_) {}
      var seen = {};
      recents = recents.filter(function (p) {
        if (typeof p !== 'string' || !p) return false;
        var k = p.toLowerCase();
        if (seen[k]) return false;
        seen[k] = true;
        return true;
      }).slice(0, 5);
      if (recents.length) {
        items.push({ label: '最近打开', disabled: true });
        recents.forEach(function (path) {
          items.push({
            label: String(path).split(/[\\/]/).pop(),
            title: path,
            action: function () { window.App?.openVideoPath(path); }
          });
        });
      }
      window.Timeline._showContextMenu(rect.left, rect.bottom + 4, items, null, {
        guide: 'video-import', label: '打开视频方式'
      });
      window.App.guide?.schedule();
    });
  }
})();
