(function () {
  'use strict';

  window.Timeline = {
    _pxPerFrame: 1,
    visibleStart: 0,
    visibleEnd: 0,

    _log: function (msg) {
      fetch('/api/preview/log?msg=' + encodeURIComponent(msg)).catch(function(){});
    },

    _ctxMenu: null,  // right-click context menu element

    _showContextMenu: function (x, y, label, callback, options = {}) {
      var self = this;
      this._hideContextMenu();
      this._ctxReturnFocus=document.activeElement;
      var menu = document.createElement('div');
      menu.className = 'timeline-ctx-menu menu';
      if(options.className)menu.classList.add(options.className);
      menu.style.left = x + 'px';
      menu.style.top = y + 'px';
      menu.setAttribute('role','menu');menu.setAttribute('aria-label',options.label||'片段操作');
      if(options.guide)menu.dataset.guide=options.guide;
      var items=Array.isArray(label)?label:[{label:label,action:callback}];
      items.forEach(function(entry){
        var item=document.createElement('button');item.type='button';item.className='ctx-item menu__item'+(entry.danger?' menu__item--danger':'');
        var text=document.createElement('span');text.className='ms-menu-label';text.textContent=entry.label;
        item.appendChild(text);
        if(entry.title)item.title=entry.title;
        item.setAttribute('role',typeof entry.checked==='boolean'?'menuitemradio':'menuitem');
        item.disabled=!!entry.disabled;
        if(typeof entry.checked==='boolean')item.setAttribute('aria-checked',String(entry.checked));
        if(entry.mode)item.dataset.mode=entry.mode;
        item.onclick=function(){self._hideContextMenu();if(entry.action)entry.action();};menu.appendChild(item);
      });
      document.body.appendChild(menu);
      this._ctxMenu = menu;
      menu.style.left=Math.max(8,Math.min(x,innerWidth-menu.offsetWidth-8))+'px';
      menu.style.top=Math.max(8,Math.min(y,innerHeight-menu.offsetHeight-8))+'px';
      this._ctxOutside=function(e){if(!menu.contains(e.target))self._hideContextMenu();};
      document.addEventListener('pointerdown',this._ctxOutside);
      this._ctxKey=function(e){
        var buttons=Array.from(menu.querySelectorAll('button:not(:disabled)')),at=buttons.indexOf(document.activeElement);
        if(e.key==='Escape'||e.key==='Tab'){self._hideContextMenu();if(e.key==='Escape')e.preventDefault();}
        else if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){
          e.preventDefault();if(!buttons.length)return;var next=e.key==='Home'?0:e.key==='End'?buttons.length-1:(at+(e.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[next].focus();
        }
      };document.addEventListener('keydown',this._ctxKey);menu.querySelector('button:not(:disabled)')?.focus();
    },

    _hideContextMenu: function () {
      if (this._ctxMenu) { this._ctxMenu.remove(); this._ctxMenu = null; }
      document.removeEventListener('pointerdown',this._ctxOutside);document.removeEventListener('keydown',this._ctxKey);
      if(this._ctxReturnFocus?.isConnected)this._ctxReturnFocus.focus({preventScroll:true});
      this._ctxReturnFocus=null;
    },

    init: function () {
      if(this._initialized)return;this._initialized=true;
      this._ensureTrackInner();
      this._initScrollSync();
      this._initTrackDrag();  // unified click + drag
      this.initCutButton();
      this.bindZoomKeys();
      this.renderLegend();
      this._initNavigation();
      this._initKeyboardDelete();
      var scrollbar=document.getElementById('track-scrollbar'),self=this,lastWidth=0;
      if(scrollbar&&window.ResizeObserver)new ResizeObserver(function(){
        if(scrollbar.clientWidth===lastWidth)return;lastWidth=scrollbar.clientWidth;
        var state=window.App?.state;if(state)self.updateZoom(state.zoom,state.totalFrames,state.currentFrame);
      }).observe(scrollbar);
    },

    _initKeyboardDelete: function () {
      var self = this;
      document.addEventListener('keydown', function (e) {
        if(e.defaultPrevented||document.querySelector('dialog[open]')||e.target.closest('input,textarea,select,[contenteditable=true]'))return;
        if (e.key === 'Delete' || e.key === 'Del') {
          // Angle segment delete
          var aidx = self._selectedAngleIdx;
          if (aidx !== undefined && aidx !== null) {
            var as = window.App.state.angleSegments;
            if (as && aidx < as.length) {
              as.splice(aidx, 1);
              window.App.state.angleSegments = as;
              self._selectedAngleIdx = null;
              self.updateAngleSegments();
              window.App._saveState && window.App._saveState();
              self._log('Angle segment deleted via Del key, re-detecting');
              var a2 = window.App;
              if (a2) { a2._detectGen = (a2._detectGen || 0) + 1; a2.loadFrame(a2.state.currentFrame); }
            }
            return;
          }

        }
      });
    },

    _ensureTrackInner: function () {
      ['track-video', 'track-issues', 'track-faces', 'track-angle', 'track-scrollbar'].forEach(function (id) {
        var tc = document.getElementById(id);
        if (!tc) return;
        if (tc.querySelector('.track-inner')) return;
        var inner = document.createElement('div');
        inner.className = 'track-inner';
        while (tc.firstChild) inner.appendChild(tc.firstChild);
        tc.appendChild(inner);
      });
    },

    _initScrollSync: function () {
      var self = this;
      var sb = document.getElementById('track-scrollbar');
      if (!sb) return;
      sb.addEventListener('scroll', function () { self._syncViewport(sb); });
    },

    _syncViewport: function (sb) {
      ['track-video', 'track-issues', 'track-faces', 'track-angle'].forEach(function (id) {
        var el = document.getElementById(id);
        if (el) el.scrollLeft = sb.scrollLeft;
      });
      var state = window.App?.state;
      this.renderRuler(state?.totalFrames);
      this._updateVisibleRange();
      if (state) this.updatePlayhead(state.currentFrame, state.totalFrames);
      window.CutEditor?.refreshStrips?.();
    },

    // Unified drag handler: mousedown starts, mousemove updates, mouseup finalizes
    _initTrackDrag: function () {
      var dragging = false;
      var lastFrame = -1;
      var previewTimer = null;
      var self = this;
      var timeline = document.getElementById('timeline');
      // 所有轨道的横向几何一致，统一用视频轨的内层坐标换算。
      var host = document.getElementById('track-video');
      var innerOf = function () {
        return (host || timeline)?.querySelector('.track-inner');
      };

      var getFrame = function (clientX) {
        var inner = innerOf();
        if (!inner) return -1;
        var iRect = inner.getBoundingClientRect();
        var fullW = inner.offsetWidth || 1;
        // The inner DOM rect already includes its container's scroll offset.
        var pct = Math.max(0, Math.min(1, (clientX - iRect.left) / fullW));
        var total = window.App ? window.App.state.totalFrames : 0;
        if (total <= 0) return -1;
        return Math.max(0, Math.min(total - 1, Math.round(pct * total)));
      };

      var updateFrame = function (f) {
        if (f < 0) return;
        if (f === lastFrame) return;
        lastFrame = f;
        document.getElementById('frame-input').value = f;
        self.updatePlayhead(f,window.App.state.totalFrames);
        window.App.updateTimecode(f);
        if(previewTimer===null)previewTimer=setTimeout(function(){
          previewTimer=null;
          if(dragging&&lastFrame>=0)window.App.seekFrame(lastFrame);
        },100);
      };

      // 点时间轴任意空白处（刻度尺、轨道空隙）都会定位到该水平位置的帧；
      // 片段、按钮、原生滚动条保持各自的交互。
      var interactive = '.cut-segment, .angle-segment, .issue-tick, button, input, select, textarea, [role="slider"]';
      timeline?.addEventListener('mousedown', function (e) {
        if (e.button !== 0) return;
        if (e.target.closest(interactive)) return;
        // 底部横向滚动条保持原生拖动，但点它同样是「点空白」，要取消选中。
        if (e.target.closest('#track-scrollbar')) {
          window.CutEditor?.clearSelection?.();
          return;
        }
        if (window.App._playInterval || window.App._buffering || window.Heat?.playing) window.App.stopPlayback();
        window.CutEditor?.clearSelection?.();     // 点空白 = 取消选中
        // preventDefault 会阻止焦点转移，这里主动收起片段/手柄的焦点态。
        if (document.activeElement?.closest('#timeline')) document.activeElement.blur();
        dragging = true;
        lastFrame = -1;
        updateFrame(getFrame(e.clientX));
        e.preventDefault();
      });

      // 滚轮仍然落在轨道上：竖向滚动换算成时间轴横向滚动。
      ['track-video', 'track-faces', 'track-angle'].forEach(function (id) {
        var el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('wheel', function (e) {
          if (e.ctrlKey) return;
          var sb = document.getElementById('track-scrollbar');
          if (sb) sb.scrollLeft += e.deltaY || e.deltaX;
          e.preventDefault();
        }, { passive: false });
      });

      // mousemove on document for smooth drag
      document.addEventListener('mousemove', function (e) {
        if (!dragging) return;
        updateFrame(getFrame(e.clientX));
      });

      // mouseup on document
      document.addEventListener('mouseup', function (e) {
        if (!dragging) return;
        dragging = false;
        if(previewTimer!==null){clearTimeout(previewTimer);previewTimer=null;}
        var finalFrame = getFrame(e.clientX);
        if (finalFrame >= 0 && window.App) {
          window.App.seekFrame(finalFrame);
        }
        lastFrame = -1;
      });
    },

    _updateVisibleRange: function () {
      var sb = document.getElementById('track-scrollbar');
      if (!sb) return;
      var containerWidth = sb.clientWidth;
      var scrollL = sb.scrollLeft;
      var startFrame = Math.round(scrollL / this._pxPerFrame);
      var endFrame = Math.round((scrollL + containerWidth) / this._pxPerFrame);
      var total = window.App ? window.App.state.totalFrames : 0;
      this.visibleStart = Math.max(0, startFrame);
      this.visibleEnd = Math.min(total, endFrame);
    },

    initCutButton: function () { CutEditor.init(); },

    updateAngleSegments: function () {
      this._selectedAngleIdx=null;
      const rows=(window.App?.state.angleSegments||[]).map((r,sourceIndex)=>({...r,sourceIndex}));
      const visible=window.CutEditor?.projectRanges?.(rows)||rows;
      this.renderAngleSegments(visible.map(r=>({...r,startPx:r.start*this._pxPerFrame,endPx:(r.end+1)*this._pxPerFrame})));
    },

    /* 角度轴是给"整幅画面被旋转"的素材（竖屏、翻转镜头）用的，普通素材用不到。
       没有角度段时整条收起，不占一行。 */
    renderAngleSegments: function (rows) {
      const self=this,inner=document.querySelector('#track-angle .track-inner');if(!inner)return;
      const track=document.getElementById('track-angle');
      const owner=track?track.closest('.track--angle'):null;
      if(owner)owner.hidden=!rows.length;
      inner.querySelectorAll('.angle-segment').forEach(n=>n.remove());
      for(const row of rows){
        const index=row.sourceIndex,node=document.createElement('div');node.className='angle-segment';node.style.left=row.startPx+'px';node.style.width=Math.max(2,row.endPx-row.startPx)+'px';node.title='检测角度：'+row.angles;node.setAttribute('aria-label',node.title);
        node.onclick=()=>{self._selectedAngleIdx=index;};
        node.oncontextmenu=e=>{e.preventDefault();e.stopPropagation();self._showContextMenu(e.clientX,e.clientY,'删除',()=>{App.state.angleSegments.splice(index,1);commit();});};
        function commit(){self.updateAngleSegments();App._saveState();App.loadFrame(App.state.currentFrame,{forceDetect:true});}
        function drag(e,side){
          if(e.button!==0)return;e.preventDefault();e.stopPropagation();const target=e.currentTarget,x=e.clientX,original={...App.state.angleSegments[index]},total=window.CutEditor?.sourceTotal?.()||App.state.totalFrames,ppf=self._pxPerFrame;let next={...original};
          target.setPointerCapture(e.pointerId);
          function move(ev){const delta=Math.round((ev.clientX-x)/ppf);next={...original};
            if(side==='move'){const shift=Math.max(-original.start,Math.min(total-1-original.end,delta));next.start+=shift;next.end+=shift;node.style.transform='translateX('+(shift*ppf)+'px)';}
            else if(side==='start'){next.start=Math.max(0,Math.min(original.end,original.start+delta));node.style.left=(row.startPx+(next.start-original.start)*ppf)+'px';node.style.width=Math.max(2,row.endPx-row.startPx-(next.start-original.start)*ppf)+'px';}
            else{next.end=Math.min(total-1,Math.max(original.start,original.end+delta));node.style.width=Math.max(2,row.endPx-row.startPx+(next.end-original.end)*ppf)+'px';}
          }
          function finish(ev){target.removeEventListener('pointermove',move);target.removeEventListener('pointerup',finish);target.removeEventListener('pointercancel',finish);if(target.hasPointerCapture(e.pointerId))target.releasePointerCapture(e.pointerId);if(ev.type==='pointerup')App.state.angleSegments[index]=next;commit();}
          target.addEventListener('pointermove',move);target.addEventListener('pointerup',finish);target.addEventListener('pointercancel',finish);
        }
        node.onpointerdown=e=>{if(!e.target.classList.contains('angle-handle'))drag(e,'move');};
        for(const side of ['start','end']){const handle=document.createElement('span');handle.className='angle-handle'+(side==='end'?' angle-handle--right':'');handle.onpointerdown=e=>drag(e,side);node.append(handle);}inner.append(node);
      }
    },

    renderLegend: function () {
      var host=document.getElementById('timeline-legend');if(host){host.replaceChildren();host.hidden=true;}
    },

    _initNavigation: function () {
      var self=this,zoom=document.getElementById('timeline-zoom');
      if(zoom)zoom.oninput=function(){self.setZoom(Math.pow(2,Number(zoom.value)));};
      var start=document.getElementById('timeline-jump-start');
      if(start)start.onclick=function(){
        var app=window.App;
        if(!app?.state.totalFrames)return;
        if(app._playInterval||app._buffering||window.Heat?.playing)app.stopPlayback();
        var scrollbar=document.getElementById('track-scrollbar');
        if(scrollbar&&scrollbar.scrollLeft){scrollbar.scrollLeft=0;self._syncViewport(scrollbar);}
        window.CutEditor?.clearSelection?.();
        app.seekFrame(0);
      };
      document.getElementById('timeline')?.addEventListener('wheel', function (event) {
        if (!event.ctrlKey || !event.deltaY || !window.App?.state.totalFrames) return;
        var viewport = document.getElementById('track-video');
        if (!viewport?.clientWidth) return;
        event.preventDefault();
        var delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 160 : 1);
        var factor = Math.pow(2, -Math.max(-180, Math.min(180, delta)) / 180);
        self.setZoom((window.App.state.zoom || 1) * factor, event.clientX - viewport.getBoundingClientRect().left);
      }, { passive: false });
      this._updateNavigation();
    },

    setZoom: function (value, pointerX) {
      var state=window.App?.state,sb=document.getElementById('track-scrollbar');if(!state||!sb||!state.totalFrames)return;
      var old=this._pxPerFrame,head=state.currentFrame*old-sb.scrollLeft;
      var anchorPx=Number.isFinite(pointerX)?Math.max(0,Math.min(sb.clientWidth,pointerX)):
        head>=0&&head<=sb.clientWidth?head:sb.clientWidth/2;
      var anchorFrame=(sb.scrollLeft+anchorPx)/old;
      state.zoom=Math.max(1,Math.min(Math.max(128,state.totalFrames/Math.max(1,sb.clientWidth)*8),value));
      this.updateZoom(state.zoom,state.totalFrames,state.currentFrame,anchorFrame,anchorPx);
    },

    _updateNavigation: function () {
      var state=window.App?.state,sb=document.getElementById('track-scrollbar'),zoom=document.getElementById('timeline-zoom');
      if(!state||!sb)return;var total=state.totalFrames||0;
      if(zoom){zoom.disabled=!total;zoom.max=Math.log2(Math.max(128,total/Math.max(1,sb.clientWidth)*8));zoom.value=Math.log2(Math.max(1,state.zoom));zoom.setAttribute('aria-valuetext',Number(state.zoom.toFixed(1))+' 倍');}
    },

    /* 缩放没有按钮了：+ / - 缩放，0 回到"显示全片"。 */
    bindZoomKeys: function () {
      var self = this;
      document.addEventListener('keydown', function (e) {
        if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
        if (e.target && e.target.closest && e.target.closest('input,textarea,select,[contenteditable=true]')) return;
        if (e.key === '+' || e.key === '=') { e.preventDefault(); self.setZoom((window.App.state.zoom || 1) * 2); }
        else if (e.key === '-' || e.key === '_') { e.preventDefault(); self.setZoom((window.App.state.zoom || 1) / 2); }
        else if (e.key === '0') { e.preventDefault(); self.setZoom(1); }
      });
    },

    updateZoom: function (zoom, totalFrames, currentFrame, anchorFrame, anchorPx) {
      if (totalFrames <= 0) return;
      var sb = document.getElementById('track-scrollbar');
      var containerWidth = sb ? sb.clientWidth : 800;
      var basePx = Math.max(1, containerWidth) / Math.max(1, totalFrames);
      this._pxPerFrame = basePx * zoom;
      var innerWidth = Math.ceil(totalFrames * this._pxPerFrame);

      ['track-video', 'track-issues', 'track-faces', 'track-angle', 'track-scrollbar'].forEach(function (id) {
        var inner = document.querySelector('#' + id + ' .track-inner');
        if (inner) inner.style.width = innerWidth + 'px';
      });
      var scale = document.getElementById('ruler-scale');
      if (scale) scale.style.width = innerWidth + 'px';
      if (sb) {
        if (Number.isFinite(anchorFrame)) sb.scrollLeft = Math.max(0, anchorFrame * this._pxPerFrame - anchorPx);
        else this._syncScroll(currentFrame);
      }
      this.updateCutSegments();
      this.updateAngleSegments();
      if (sb) this._syncViewport(sb);
      else this.renderRuler(totalFrames);
    },

    _syncScroll: function (currentFrame) {
      var total = window.App ? window.App.state.totalFrames : 0;
      if (total <= 0) return;
      var targetX = currentFrame * this._pxPerFrame;
      var sb = document.getElementById('track-scrollbar');
      if (sb) {
        var halfW = sb.clientWidth / 2;
        sb.scrollLeft = Math.max(0, targetX - halfW);
      }
    },

    renderRuler: function (totalFrames) {
      var host = document.getElementById('ruler-scale');
      if (!host || !document.createElement) return;
      host.replaceChildren();
      var ppf = this._pxPerFrame;
      if (!totalFrames || !(ppf > 0)) return;
      var sb = document.getElementById('track-scrollbar');
      var fps = Number(window.App?.state.fps) || 30;
      var fpsLabel = Math.max(1, Math.round(fps));
      var scroll = sb?.scrollLeft || 0, width = sb?.clientWidth || host.parentElement?.clientWidth || 800;
      var strides = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];
      var byFrame = fps * ppf >= 240;
      var step = (byFrame ? strides.find(frames => frames * ppf >= 140) : strides.find(seconds => seconds * fps * ppf >= 140)) || 7200;
      var framesPerTick = byFrame ? step : step * fps;
      var first = Math.max(0, Math.floor(scroll / (framesPerTick * ppf)));
      var last = Math.min(Math.floor(totalFrames / framesPerTick), Math.ceil((scroll + width) / (framesPerTick * ppf)));
      var pad = value => String(value).padStart(2, '0');
      function mark(frame, kind, text) {
        var x = frame * ppf - scroll;
        if (x < -120 || x > width) return;
        var node = document.createElement('span');
        node.className = 'timeline-ruler__tick' + (kind ? ' timeline-ruler__tick--' + kind : '');
        node.style.left = x + 'px';
        if (text) node.textContent = text;
        host.append(node);
      }
      for (var i = first; i <= last; i++) {
        var frame = Math.round(i * framesPerTick);
        var seconds = byFrame ? Math.floor(frame / fps) : i * step;
        var remainder = byFrame ? Math.min(fpsLabel - 1, frame - Math.ceil(seconds * fps)) : 0;
        mark(frame, '', [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60, Math.max(0, remainder)].map(pad).join(':'));
        var divisions = Math.min(5, Math.max(1, Math.floor(framesPerTick)));
        for (var n = 1; n < divisions; n++) {
          var subframe = Math.round((i + n / divisions) * framesPerTick);
          if (subframe > frame && subframe < totalFrames) mark(subframe, 'minor');
        }
      }
    },

    updatePlayhead: function (frameIdx, totalFrames) {
      window.CutEditor?.paintTrimHint?.(frameIdx);
      var ph = document.getElementById('playhead');
      var content = document.getElementById('track-video');
      var start=document.getElementById('timeline-jump-start');
      if(start)start.disabled=!totalFrames;
      var timeline=document.getElementById('timeline');
      if(!ph||!content||!timeline)return;
      if(!totalFrames){ph.style.visibility='hidden';return;}
      var x=frameIdx*this._pxPerFrame-content.scrollLeft;
      var origin=content.getBoundingClientRect().left-timeline.getBoundingClientRect().left;
      ph.style.left=(origin+x)+'px';
      this._updateNavigation();
      if(x<0||x>content.clientWidth){ph.style.visibility='hidden';return;}
      // 竖线从游标箭头尖（18px）开始，贯穿到最下面一条轨道的底边。
      var tracks = Array.prototype.filter.call(
        document.querySelectorAll('#timeline .track'), function (t) { return t.offsetParent !== null; });
      if (!tracks.length) { ph.style.visibility = 'hidden'; return; }
      ph.style.visibility = 'visible';
      var last = tracks[tracks.length - 1];
      var head = 18;
      ph.style.top = head + 'px';
      ph.style.height = Math.max(0, last.offsetTop + last.offsetHeight - head) + 'px';
    },

    // Legacy callers also notify the editor when analysis has changed.
    renderFaceDensityLine: function () {
      window.CutEditor?.renderTrack();
    },

    updateCutSegments: function () { CutEditor.renderTrack(); },
  };

  document.addEventListener('DOMContentLoaded', function () { window.Timeline.init(); });
})();
