/* 合成窗自己的等待与失败。
   换模型、给人物换模型这类"会改变这一格"的操作都在合成窗里等，
   不再另开角落提示；token 递增，晚到的旧请求不能关掉新请求的遮罩。 */
(function () {
  'use strict';

  function create(doc) {
    var token = 0, hideTimer = null;

    function loadingEl() { return doc.getElementById('loading-swapped'); }
    function errorEl() { return doc.getElementById('swapped-error'); }

    return {
      begin: function (text) {
        token += 1;
        this.hideError();
        var box = loadingEl();
        if (box) {
          clearTimeout(hideTimer);
          hideTimer = null;
          box.style.opacity = '1';
          box.style.display = 'flex';
          var label = box.querySelector('.panel-loading-label');
          if (label) label.textContent = text || '正在生成…';
        }
        return token;
      },

      end: function (stale) {
        if (stale != null && stale !== token) return false;
        var box = loadingEl();
        if (box) {
          clearTimeout(hideTimer);
          hideTimer = null;
          box.style.display = 'none';
          box.style.opacity = '1';
        }
        return true;
      },

      error: function (message, onRetry) {
        this.end();
        var box = errorEl();
        if (!box) return;
        var text = doc.getElementById('swapped-error-text');
        if (text) text.textContent = message || '合成没有完成';
        var retry = doc.getElementById('swapped-error-retry');
        if (retry) {
          retry.hidden = typeof onRetry !== 'function';
          retry.onclick = function () {
            box.hidden = true;
            if (typeof onRetry === 'function') onRetry();
          };
        }
        box.hidden = false;
      },

      hideError: function () {
        var box = errorEl();
        if (box) box.hidden = true;
      }
    };
  }

  var api = { create: create };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else (window.App = window.App || {}).PreviewFeedback = api;
})();
