(function () {
  'use strict';

  // 画布颜色统一从设计基座取（assets/ui-kit.css），不在 JS 里写死
  function cssVar(name, fallback) {
    try {
      var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    } catch (err) {
      return fallback;
    }
  }

  window.Preview = {
    init: function () {
      this.area = document.getElementById('preview-area');
      this.area = document.getElementById('preview-area');
      this.canvasOriginal = document.getElementById('canvas-original');
      this.canvasDetection = document.getElementById('canvas-detection');
      this.canvasSwapped = document.getElementById('canvas-swapped');
      this.videoOriginal = document.getElementById('video-original');
      this.debugGrid = document.getElementById('debug-grid');
    },

    showDebugGrid: function (urls) {
      this.canvasSwapped.style.display = 'none';
      this.debugGrid.style.display = 'flex';
      this.debugGrid.innerHTML = urls.map(function (u) {
        return '<img src="' + u + '?_=' + Date.now() + '" style="max-height:45vh;flex:1 1 300px;object-fit:contain;border-radius:var(--r-1);">'; cssVar('--act', 'white')
      }).join('');
    },

    hideDebugGrid: function () {
      this.debugGrid.style.display = 'none';
      this.debugGrid.innerHTML = '';
      this.canvasSwapped.style.display = 'block';
    },

    clearMergeTransition: function () {
      this._mergeOverlay?.remove();
      this._mergeOverlay = null;
      this._mergeSpinnerRect = null;
      this._mergeFadeFrame = null;
      this._mergeResizeObserver?.disconnect();
    },

    showMergePlaceholder: function (original) {
      this.hideDebugGrid();
      this._lastSwappedUrl = '';
      this._mergeSourceGeometry = { width: original.naturalWidth || original.width, height: original.naturalHeight || original.height };
      this._lastSwapped = original;
      this._drawImage(this.canvasSwapped, original, []);
    },

    _positionMergeSpinner: function (spinner, rect) {
      const canvas = this.canvasSwapped;
      const fit = canvas?._fit, img = canvas?._lastImg, geometry = this._mergeSourceGeometry;
      if (!fit || !img || !geometry || !canvas.width || !canvas.height) return;
      const bounds = canvas.getBoundingClientRect(), panel = canvas.parentElement.getBoundingClientRect();
      const scale = Math.min(bounds.width / canvas.width, bounds.height / canvas.height);
      const sx = fit.w / geometry.width * scale, sy = fit.h / geometry.height * scale;
      const faceW = (rect[2] - rect[0]) * sx, faceH = (rect[3] - rect[1]) * sy;
      const left = bounds.left - panel.left + (bounds.width - canvas.width * scale) / 2;
      const top = bounds.top - panel.top + (bounds.height - canvas.height * scale) / 2;
      const x = left + fit.x * scale + rect[0] * sx + faceW / 2;
      const y = top + fit.y * scale + rect[1] * sy + faceH / 2;
      const size = Math.min(faceW, faceH) * 0.6;
      if (!Number.isFinite(size) || size <= 0) return;
      spinner.style.left = x + 'px';
      spinner.style.top = y + 'px';
      spinner.style.width = spinner.style.height = size + 'px';
      spinner.hidden = x + size / 2 <= 0 || y + size / 2 <= 0 || x - size / 2 >= panel.width || y - size / 2 >= panel.height;
    },

    updateMergeOverlayGeometry: function () {
      const spinner = this._mergeOverlay?.querySelector('.merge-transition__spinner');
      if (spinner && this._mergeSpinnerRect) this._positionMergeSpinner(spinner, this._mergeSpinnerRect);
      const snapshot = this._mergeOverlay?.querySelector('canvas');
      if (!snapshot || !this._mergeFadeFrame) return;
      const canvas = this.canvasSwapped;
      if (snapshot.width !== canvas.width || snapshot.height !== canvas.height || !snapshot._lastImg) {
        snapshot.width = canvas.width;
        snapshot.height = canvas.height;
        const fit = canvas._fit;
        snapshot.getContext('2d').drawImage(this._mergeFadeFrame, fit.x, fit.y, fit.w, fit.h);
        snapshot._lastImg = this._mergeFadeFrame;
      }
      const bounds = canvas.getBoundingClientRect();
      const overlay = this._mergeOverlay.getBoundingClientRect();
      snapshot.style.left = (bounds.left - overlay.left) + 'px';
      snapshot.style.top = (bounds.top - overlay.top) + 'px';
      snapshot.style.width = bounds.width + 'px';
      snapshot.style.height = bounds.height + 'px';
    },

    observeMergeOverlay: function () {
      this._mergeResizeObserver ??= new ResizeObserver(() => this.updateMergeOverlayGeometry());
      this._mergeResizeObserver.observe(this.canvasSwapped.parentElement);
      this._mergeResizeObserver.observe(this.canvasSwapped);
    },

    showMergeProgress: function (rect) {
      if (!rect || !this._mergeSourceGeometry) return;
      const canvas = this.canvasSwapped;
      this._mergeOverlay?.remove();
      const overlay = document.createElement('div');
      overlay.className = 'merge-transition';
      overlay.setAttribute('role', 'status');
      overlay.setAttribute('aria-label', '正在合成');
      const spinner = document.createElement('span');
      spinner.className = 'merge-transition__spinner';
      this._mergeSpinnerRect = rect;
      this._positionMergeSpinner(spinner, rect);
      for (let i = 0; i < 12; i++) {
        const spoke = document.createElement('span');
        spoke.style.transform = 'rotate(' + i * 30 + 'deg)';
        spoke.style.opacity = (i + 1) / 12;
        spinner.append(spoke);
      }
      overlay.append(spinner);
      canvas.parentElement.append(overlay);
      this._mergeOverlay = overlay;
      this.observeMergeOverlay();
    },

    fadeMergePlaceholder: function () {
      if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
        this.clearMergeTransition();
        return;
      }
      const canvas = this.canvasSwapped;
      const overlay = this._mergeOverlay || document.createElement('div');
      overlay.className = 'merge-transition';
      const snapshot = document.createElement('canvas');
      this._mergeFadeFrame = canvas._lastImg;
      overlay.prepend(snapshot);
      if (!overlay.isConnected) canvas.parentElement.append(overlay);
      this._mergeOverlay = overlay;
      this.observeMergeOverlay();
      this.updateMergeOverlayGeometry();
      const fade = overlay.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 220, easing: 'ease-out', fill: 'forwards' });
      fade.onfinish = () => {
        if (this._mergeOverlay === overlay) this.clearMergeTransition();
      };
    },

    showPlayback: function () {
      this.clearMergeTransition();
      this.area?.classList.add('is-native-playing');
      this.syncPlaybackPanel();
      this.videoOriginal.style.display = 'block';
    },

    syncPlaybackPanel: function () {
      if (!this.area || !this.videoOriginal) return;
      var classes = this.area.classList;
      var canvas = classes.contains('is-native-playing') && classes.contains('layout-2col')
        ? this.canvasDetection : this.canvasOriginal;
      var panel = canvas?.parentElement;
      if (panel && this.videoOriginal.parentElement !== panel) {
        panel.insertBefore(this.videoOriginal, canvas);
      }
    },

    stopPlayback: function () {
      this.area?.classList.remove('is-native-playing');
      if (this.videoOriginal) {
        this.videoOriginal.pause();
        this.videoOriginal.style.display = 'none';
      }
      this.syncPlaybackPanel();
    },

    setVideoSrc: function (url) {
      this.videoOriginal.src = url;
      this.videoOriginal.load();
    },

    getVideoCurrentFrame: function (fps) {
      if (this.videoOriginal && this.videoOriginal.currentTime > 0 && fps > 0) {
        return Math.min(Math.round(this.videoOriginal.currentTime * fps), 999999);
      }
      return -1;
    },

    bufferedAhead: function () {
      var v = this.videoOriginal;
      if (!v || !v.buffered || v.buffered.length === 0) return 0;
      return v.buffered.end(v.buffered.length - 1) - v.currentTime;
    },

    _drawImage: function (canvas, img, faces, displaySize = null) {
      var ctx = canvas.getContext('2d');
      var parent = canvas.parentElement;
      var cw = parent.clientWidth;
      var ch = parent.clientHeight;
      canvas.width = cw;
      canvas.height = ch;

      var iw = displaySize?.width || img.naturalWidth || img.width;
      var ih = displaySize?.height || img.naturalHeight || img.height;
      var scale = Math.min(cw / iw, ch / ih);
      var dw = iw * scale;
      var dh = ih * scale;
      var dx = (cw - dw) / 2;
      var dy = (ch - dh) / 2;
      canvas._fit = { x: dx, y: dy, w: dw, h: dh };
      canvas._lastImg = img;          // per-canvas registration: refit() covers every path
      canvas._lastFaces = faces || [];
      canvas._displaySize = displaySize;

      ctx.clearRect(0, 0, cw, ch);
      ctx.drawImage(img, dx, dy, dw, dh);

      if (faces && faces.length > 0) {
        var sx = dw / iw;
        var sy = dh / ih;
        faces.forEach(function (face) {
          ctx.strokeStyle = cssVar('--act', 'white');
          ctx.lineWidth = 1.5;
          ctx.strokeRect(dx + face.x * sx, dy + face.y * sy, face.w * sx, face.h * sy);

          if (face.landmarks) {
            ctx.fillStyle = cssVar('--ink', 'white');
            face.landmarks.forEach(function (lm) {
              ctx.beginPath();
              ctx.arc(dx + lm[0] * sx, dy + lm[1] * sy, 1.5, 0, Math.PI * 2);
              ctx.fill();
            });
          }
        });
      }
    },

    updateOriginal: function (imageUrl) {
      var img = new Image();
      var self = this;
      img.onload = function () { self._lastOriginal = img; self._drawImage(self.canvasOriginal, img, null); };
      img.src = imageUrl;
    },

    updateDetection: function (imageUrl, faces) {
      var img = new Image();
      var self = this;
      img.onload = function () {
        self._lastDetection = { img: img, faces: faces || [] };
        self._drawImage(self.canvasDetection, img, faces || []);
        var countEl = document.getElementById('face-count');
        countEl.textContent = faces && faces.length > 0 ? faces.length + ' faces' : '';
      };
      img.src = imageUrl;
    },

    updateSwapped: function (imageUrl) {
      this._lastSwappedUrl = imageUrl;
      var img = new Image();
      var self = this;
      img.onload = function () { self._lastSwapped = img; self._drawImage(self.canvasSwapped, img, null); };
      img.src = imageUrl;
    },

    refit: function () {
      var canvases = [this.canvasOriginal, this.canvasDetection, this.canvasSwapped];
      for (var i = 0; i < canvases.length; i++) {
        var c = canvases[i];
        if (c && c._lastImg) this._drawImage(c, c._lastImg, c._lastFaces || [], c._displaySize);
      }
      this.updateMergeOverlayGeometry();
      window.IdentityReview?.drawBoxes();
    },

    setSwappedPlaybackTime: function (time) {
      const note=document.getElementById('swapped-playback-note');
      if(note)note.textContent=time?'· 停留在 '+time:'· 暂无预览';
    },

    clearAll: function () {
      this.clearMergeTransition();
      this._lastOriginal = null;
      this._lastDetection = null;
      this._lastSwapped = null;
      this.setSwappedPlaybackTime();
      ['canvas-original', 'canvas-detection', 'canvas-swapped'].forEach(function (id) {
        var c = document.getElementById(id);
        if (c) {
          c._lastImg = null; c._lastFaces = null;
          var ctx = c.getContext('2d');
          if (ctx) ctx.clearRect(0, 0, c.width, c.height);
        }
      });
    },

    _downloadSwapped: function () {
      if (!this._lastSwappedUrl) return;
      var a = document.createElement('a');
      a.href = this._lastSwappedUrl;
      a.download = 'swap_' + Math.round(Date.now() / 1000) + '.jpg';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    },
  };

  document.addEventListener('DOMContentLoaded', function () {
    var btn = document.getElementById('btn-download-swapped');
    if (btn) btn.addEventListener('click', function () {
      window.Preview._downloadSwapped();
    });
  });
})();
