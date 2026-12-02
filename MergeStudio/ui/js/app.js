(function () {
  'use strict';

  window.App = {
    state: {
      projectPath: null, videoPath: null, totalFrames: 0, currentFrame: 0, fps: 0,
      models: [], videos: [], videoDflMap: {},  // {videoName: true/false}
      selectedModels: {},  // {modelName: true} for multi-select
      faceModelMap: {},    // {faceIdx: modelName} per-face model assignment
      faceEmbeddings: {},  // {key: [512 floats]} ArcFace embeddings for face DB
      faceClusters: {},    // {main_key: [member_keys]} clustering groups
      resScale: 0.5,
      config: {
        face_type: 'whole_face', mode: 'overlay', mask_mode: 4, seg_mode: 'model',
        erode_mask_modifier: 0, blur_mask_modifier: 0, motion_blur_power: 0,
        output_face_scale: 0, super_resolution_power: 0, color_transfer_mode: 1,
        image_denoise_power: 0, bicubic_degrade_power: 0, color_degrade_power: 0,
        sharpen_mode: 0, blursharpen_amount: 0,
        show_debug: false, detect_mode: 'skip_dfl', face_margin: 0.4,
      },
      detector: 'RetinaFace_10g', landmarker: 'insightface-2d106det',
      faceDatabase: {},
      playbackMode: 'merge', mergePlayRate: 4, loadedModel: null, cutSegments: [], angleSegments: [], zoom: 1.0,
    },
    _playInterval: null,
    _cachePollInterval: null,

    // 空态收敛：没载入素材时隐藏整个工作台（预览三联/传输条/时间轴/导出等），只留欢迎卡。
    // 最近打开不直接铺在空态里，收进 ⌄ 菜单（toolbar.js）的「浏览目录」下面。
    refreshEmptyChrome: function () {
      document.getElementById('app')?.classList.toggle('is-empty', !this.state.videoPath);
    },

    init: function () {
      this.refreshSidebarModel();
      this.refreshEmptyChrome();
      this.initTransportSVG();
      this.initEventListeners();
      const closeError=document.getElementById('swapped-error-close');
      const confirm=document.getElementById('confirm-primary-ok');
      const skip=document.getElementById('confirm-primary-skip');
      if(closeError)closeError.onclick=()=>this.hideSwappedError();
      if(confirm)confirm.onclick=()=>this.confirmPrimary();
      if(skip)skip.onclick=()=>this.dismissPrimary();
      var playbackMode='merge';try{playbackMode=localStorage.getItem('ms_playback_mode')||'merge';}catch(_){}
      this.setPlaybackMode(playbackMode,false);
      document.getElementById('play-toggle').onclick=()=>this.setPlaybackMode(this.state.playbackMode==='merge'?'source':'merge');
      document.getElementById('video-original').addEventListener('ended',()=>{
        if(window.WorkspaceProject?.active()){WorkspaceProject.sourceEnded();return;}
        const next=window.CutEditor?.playbackFrame?.(CutEditor.sourceTotal(),this.state.currentFrame);
        if(this._playInterval&&next?.seek){this.state.currentFrame=next.frame;const vid=document.getElementById('video-original');vid.currentTime=CutEditor.sourceFrame(next.frame)/Math.max(1,this.state.fps);vid.play().catch(()=>this.stopPlayback());}
        else{this.stopPlayback();this.loadFrame(this.state.currentFrame,{afterSourcePlayback:this.state.playbackMode==='source'});}
      });
      Params.init();
      Timeline.init();
      Preview.init();
      this.initDragDrop();
      this.initSliders();
      this._syncFromBackend();
    },

    refreshSidebarModel: function () {
      var el=document.getElementById('workspace-name');
      if(!el)return;
      var name=this.state.loadedModel;
      el.textContent=name||'未选择模型';
      el.title=name||'未选择模型';
      if(window.AppShell)AppShell.setTitle(name||'未选择模型');
    },

    initTransportSVG: function () {
      document.getElementById('transport-controls').innerHTML =
        '<button type="button" aria-label="播放" title="播放或暂停（空格）">' + this._playSVG + '</button>';
    },

    _playSVG: '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" data-icon="lucide:play" aria-hidden="true"><path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z" /></svg>',
    _pauseSVG: '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" data-icon="lucide:pause" aria-hidden="true"><rect x="14" y="3" width="5" height="18" rx="1" /> <rect x="5" y="3" width="5" height="18" rx="1" /></svg>',

    initEventListeners: function () {
      var self = this;
      document.getElementById('frame-input').addEventListener('change', function (e) {
        var val = parseInt(e.target.value);
        if (!isNaN(val) && val >= 0 && val < self.state.totalFrames) self.seekFrame(val);
      });
      document.getElementById('frame-input').addEventListener('keydown',function(e){
        if(e.key==='Enter'){e.preventDefault();var frame=Number(this.value);if(Number.isInteger(frame)&&frame>=0&&frame<self.state.totalFrames)self.seekFrame(frame);}
      });
      document.getElementById('transport-controls').addEventListener('click', function (e) {
        if (e.target.closest('button')) self.togglePlay();
      });
      var tlZoomOut = document.getElementById('zoom-out');
      if (tlZoomOut) tlZoomOut.addEventListener('click', function () {
        Timeline.setZoom(self.state.zoom / 2);
      });
      var tlZoomIn = document.getElementById('zoom-in');
      if (tlZoomIn) tlZoomIn.addEventListener('click', function () {
        Timeline.setZoom(self.state.zoom * 2);
      });
      this.initScaleControl();
      // 工作区入口：侧栏左上角的文件夹按钮（顶栏不再放路径输入框）
      var wsBtn = document.getElementById('btn-open-workspace');
      if (wsBtn) {
        wsBtn.addEventListener('click', function () {
          var path = window.prompt('工作区路径', self.state.projectPath || '');
          if (path && path.trim()) self.openProject(path.trim());
        });
      }
      // ExportFlow owns this button, including edit validation before opening.

      // Collapsible sidebar sections
      document.querySelectorAll('#sidebar .section-header').forEach(function (header) {
        header.addEventListener('click', function () {
          this.classList.toggle('section-header--collapsed');
        });
      });
    },

    initDragDrop: function () {
      var dz = document.getElementById('video-list');
      if (!dz) return;
      dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('drop-zone--dragover'); });
      dz.addEventListener('dragleave', function () { dz.classList.remove('drop-zone--dragover'); });
      dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('drop-zone--dragover'); });
    },

    _resizeInput: function (inp) {
      if (!inp) return;
      inp.style.width = Math.max(28, inp.value.length * 8 + 8) + 'px';
    },

    initSliders: function () {
      var self = this;
      document.addEventListener('mousedown', function (e) {
        if (e.target.tagName === 'INPUT') return;
        var track = e.target.closest('.param-slider__track');
        if (!track) return;
        var slider = track.closest('.param-slider');
        if (!slider) return;
        var isBipolar = slider.dataset.bipolar === '1';

        var update = function (cx) {
          var r = track.getBoundingClientRect();
          var pct = Math.max(0, Math.min(1, (cx - r.left) / r.width));
          var inp = slider.querySelector('.param-slider__input');
          var fl = slider.querySelector('.param-slider__fill');
          var tb = slider.querySelector('.param-slider__thumb');

          if (isBipolar) {
            var min = parseInt(slider.dataset.min || '-100');
            var max = parseInt(slider.dataset.max || '100');
            var val = Math.round(min + pct * (max - min));
            var zeroPct = (0 - min) / (max - min);
            if (inp) { inp.value = val; self._resizeInput(inp); }
            if (tb) tb.style.left = (pct * 100) + '%';
            if (fl) {
              if (val > 0) {
                fl.className = 'param-slider__fill param-slider__fill--pos';
                fl.style.cssText = 'left:' + (zeroPct * 100) + '%;width:' + ((pct - zeroPct) * 100) + '%';
              } else {
                fl.className = 'param-slider__fill param-slider__fill--neg';
                fl.style.cssText = 'right:' + ((1 - zeroPct) * 100) + '%;width:' + ((zeroPct - pct) * 100) + '%';
              }
            }
          } else {
            var min = parseInt(slider.dataset.min || '0');
            var max = parseInt(slider.dataset.max || '100');
            var val = Math.round(min + pct * (max - min));
            if (inp) { inp.value = val; self._resizeInput(inp); }
            if (fl) fl.style.width = (pct * 100) + '%';
            if (tb) tb.style.left = (pct * 100) + '%';
          }
        };
        update(e.clientX);
        var onMove = function (ev) { update(ev.clientX); };
        var onUp = function () {
          document.removeEventListener('mousemove', onMove);
          document.removeEventListener('mouseup', onUp);
          var app = window.App;
          if (app) {
            var param = slider.dataset.param;
            var inp = slider.querySelector('.param-slider__input');
            if (param && inp) {
              var raw = parseInt(inp.value) || 0;
              app.state.config[param] = param === 'face_margin' ? raw / 100 : raw;
              if (param === 'face_margin') {
                app.loadFrame(app.state.currentFrame);
              } else {
                app.remergeFrame(app.state.currentFrame);
              }
            }
          }
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
      });
      // Input resize on typing
      document.addEventListener('input', function (e) {
        var inp = e.target.closest('.param-slider__input');
        if (inp) self._resizeInput(inp);
      });
      // Input change handler for manual typing
      document.addEventListener('change', function (e) {
        var inp = e.target.closest('.param-slider__input');
        if (!inp) return;
        var slider = inp.closest('.param-slider');
        if (!slider) return;
        self._resizeInput(inp);
        var val = parseInt(inp.value);
        if (isNaN(val)) return;
        var min = parseInt(slider.dataset.min || '0');
        var max = parseInt(slider.dataset.max || '100');
        val = Math.max(min, Math.min(max, val));
        inp.value = val;
        var pct = max > min ? (val - min) / (max - min) : 0;
        var fl = slider.querySelector('.param-slider__fill');
        var tb = slider.querySelector('.param-slider__thumb');
        if (slider.dataset.bipolar === '1') {
          var zeroPct = (0 - min) / (max - min);
          if (tb) tb.style.left = (pct * 100) + '%';
          if (fl) {
            if (val > 0) {
              fl.className = 'param-slider__fill param-slider__fill--pos';
              fl.style.cssText = 'left:' + (zeroPct * 100) + '%;width:' + ((pct - zeroPct) * 100) + '%';
            } else {
              fl.className = 'param-slider__fill param-slider__fill--neg';
              fl.style.cssText = 'right:' + ((1 - zeroPct) * 100) + '%;width:' + ((zeroPct - pct) * 100) + '%';
            }
          }
        } else {
          if (fl) fl.style.width = (pct * 100) + '%';
          if (tb) tb.style.left = (pct * 100) + '%';
        }
        var app = window.App;
        if (app) {
          var p = slider.dataset.param;
          app.state.config[p] = p === 'face_margin' ? val / 100 : val;
          if (p === 'face_margin') {
            app.loadFrame(app.state.currentFrame);
          } else {
            app.remergeFrame(app.state.currentFrame);
          }
        }
      });
    },

    openProject: function (path) {
      var self = this;
      API.openProject(path).then(function (data) {
        if (data.status === 'ok') {
          self.state.projectPath = path; self.state.videoPath = null;
          self.state.totalFrames = data.total_frames; self.state.fps = data.fps;
          self.state.cutSegments = [];
          self.state.angleSegments = [];
          App._setWorkspaceName(path);
          document.getElementById('frame-total').textContent = data.total_frames;
          window.App.setStatus('已载入', 'live');
          self.state.models = data.models || [];
          self.state.videos = data.videos || [];
          self.state.videoDflMap = data.video_dfl_map || {};
          CutEditor.loadVideo(self.state.videoPath, data.total_frames);
          Timeline.updateZoom(self.state.zoom, self.state.totalFrames, 0);
          self.renderModelList(self.state.models);
          self.renderVideoList(self.state.videos);
          // Don't auto-seek — user clicks a video to load it
          if (data.has_aligned && data.aligned_count > 0) {
            self.state.faceDensityData = [{ frame: 0, face_count: data.aligned_count }];
            Timeline.renderFaceDensityLine(self.state.faceDensityData);
          }
        } else { alert('Failed: ' + (data.message || '')); }
      });
    },


    selectVideo: function (name, importedPath) {
      var self = this;
      if (!this.state.projectPath && !importedPath && !(this.state.videoPaths||{})[name]) return;
      this.stopPlayback();this._frameGen=(this._frameGen||0)+1;
      var fullPath = importedPath || (this.state.videoPaths||{})[name] || this.state.projectPath.replace(/\\/g, '/') + '/' + name;
      var selection=self._videoSelection=(self._videoSelection||0)+1;
      var loading=self.beginMediaLoad?.('正在载入视频…',name);
      return API.selectVideo(fullPath).then(async function (data) {
        if(selection!==self._videoSelection)return;
        if (data.status === 'ok') {
          document.getElementById('app').classList.add('has-workspace');
          self.state.videoPath = fullPath; self.state.totalFrames = data.total_frames; self.state.fps = data.fps;
          self.state.faceDensityData = [];
          self.state.faceDatabase = {};  // clear face DB on video switch
          self.state.faceModelMap = {}; self.state.faceEmbeddings = {}; self.state.faceClusters = {};
          if(window.MergeIdentity)await MergeIdentity.restore();
          if(self.state.videoPath!==fullPath||selection!==self._videoSelection)return;
          // Reset video element for new video (lazy load on next play)
          var vid = document.getElementById('video-original');
          if (vid) { vid.removeAttribute('src'); vid.load(); }
          document.getElementById('frame-total').textContent = data.total_frames;
          window.App.setStatus(name, 'live');
          self.renderVideoList(self.state.videos);
          self.renderFaceSection();
          // Auto-set detect_mode for DFL projects
          self.state.config.detect_mode = (data.is_dfl && data.aligned_count > 0) ? 'skip_dfl' : 'always';
          window.Params?.refreshUI?.();
          CutEditor.loadVideo(self.state.videoPath, data.total_frames);
          Timeline.updateZoom(self.state.zoom, self.state.totalFrames, 0);
          self.updateMediaLoad?.(loading,{label:'正在生成首帧…',detail:name});
          const frameReady=await self.seekFrame(0);
          if(frameReady!==false&&selection===self._videoSelection)void window.CutEditor?.queueOriginalScans?.();
          return frameReady!==false;
        }else throw Error(data.detail||data.message||'视频载入失败');
      }).catch(function(error){if(selection===self._videoSelection)self.setStatus(error.message+'；请重新选择视频','error');return false;})
        .finally(function(){self.endMediaLoad?.(loading);});
    },

    selectModel: function (modelName) {
      var self = this;
      var isActive = !!this.state.selectedModels[modelName];
      if (isActive) {
        // Deselect
        delete self.state.selectedModels[modelName];
        self.renderModelList(self.state.models);
        return;
      }
      // Load model
      var modelSection = document.getElementById('model-section');
      if (modelSection) modelSection.classList.add('model-section--loading');
      API.loadModel(modelName).then(function (data) {
        if (modelSection) modelSection.classList.remove('model-section--loading');
        // 后端 set_current_model 失败时仍会返回 200（loaded=true），只有 predictor_ready 是假的：
        // 这种模型每一帧都会在后台"合成"成原片，界面看着像"预览不到 merge 效果"。
        if (data.predictor_ready === false) {
          delete self.state.selectedModels[modelName];
          if (self.state.loadedModel === modelName) self.state.loadedModel = null;
          self.renderModelList(self.state.models);
          self.refreshSidebarModel();
          window.App.setStatus('模型 ' + modelName + ' 无法加载为可合成状态（.dfm 损坏或格式不支持），已跳过', 'error');
          return;
        }
        if (data.status === 'loading' || data.status === 'loaded') {
          self.state.selectedModels[modelName] = true;
          // If single model, set as default loadedModel
          var keys = Object.keys(self.state.selectedModels);
          if (keys.length === 1) {
            self.state.loadedModel = modelName;
            self.refreshSidebarModel();
          }
          window.App.setStatus('模型 ' + keys.join('、'), 'live');
          self.renderModelList(self.state.models);
          if (self.state.videoPath && self.state.totalFrames > 0) {
            self.loadFrame(self.state.currentFrame);
          }
        }
      });
    },

    seekFrame: function (idx, quick, options) {
      var completion;
      idx=Math.max(0,Math.min(this.state.totalFrames-1,Math.round(idx)));
      this.state.currentFrame = idx;
      document.getElementById('frame-input').value = idx;
      var vid = document.getElementById('video-original');
      // During playback: seek the <video> element directly (GPU fast seek)
      if (quick && this._playInterval && vid && vid.readyState >= 1) {
        vid.currentTime = (window.CutEditor?.sourceFrame?.(idx)??idx) / Math.max(1, this.state.fps || 30);
        if (Timeline._syncScroll) Timeline._syncScroll(idx);
        if (Timeline.updatePlayhead) Timeline.updatePlayhead(idx, this.state.totalFrames);
      } else if (quick) {
        if (Timeline._syncScroll) Timeline._syncScroll(idx);
        if (Timeline.updatePlayhead) Timeline.updatePlayhead(idx, this.state.totalFrames);
      } else {
        // Non-quick seek: stop playback first, then show frame
        if (this._playInterval) {
          this._cancelBuffering();
          clearInterval(this._playInterval); this._playInterval = null;
          clearInterval(this._playUIInterval); this._playUIInterval = null;
          Preview.stopPlayback();
          this._setPlayButtonIcon(false);
        }
        if (Timeline._syncScroll) Timeline._syncScroll(idx);
        completion=this.loadFrame(idx, options);
      }
      if (Timeline.updatePlayhead) Timeline.updatePlayhead(idx, this.state.totalFrames);
      this.updateTimecode(idx);
      return completion;
    },

    seekSourceFrame: function (source) {
      const frame=window.CutEditor?.sequenceFrame?.(source);
      if(frame===null){this.setStatus('该素材帧已不在当前成片中','live');return;}
      return this.seekFrame(frame??source);
    },

    // A completed promise means the corresponding images have actually been decoded and drawn.
    loadFrame: async function (idx, opts) {
      if(!this.state.videoPath)return false;
      var sequenceIdx=idx;
      idx=window.CutEditor?.sourceFrame?.(sequenceIdx)??idx;
      var self=this,gen=this._frameGen=(this._frameGen||0)+1,url;
      var valid=()=>gen===self._frameGen&&(!opts?.isCurrent||opts.isCurrent());
      self._currentFrameId=idx;Preview.stopPlayback();
      window.PreviewPeople?.clear?.();
      window.IdentityReview?.framePending();
      var showLoaders=!opts?.playback&&!opts?.modelLoading;
      if(showLoaders)self.setPanelLoading('loading-original',true,'Loading frame...');
      var keepOriginal=!!window.CutEditor?.isOriginal(sequenceIdx);
      var trial=!!window.WorkspaceProject?.trialModel?.(sequenceIdx);
      var project=window.WorkspaceProject;
      var modelEnabled=project?.active()?project.canPreviewModels():!!(this.state.loadedModel||window.MergeIdentity?.people().some(p=>p.model));
      // 换检测器/标记器时即使不在合成模式也要重新检测，否则预览沿用旧框
      var forceDetect=!!(opts&&opts.forceDetect);
      var merging=!opts?.sourceOnly&&(trial||!keepOriginal)&&modelEnabled&&!forceDetect;
      const repairPreview=opts?.repairPreview||null;
      const showPersonBoxes=!!window.PreviewPeople?.enabled&&project?.active()&&
        !opts?.sourceOnly&&!opts?.playback&&!repairPreview&&!window.IdentityReview?.opened&&
        !document.getElementById('app')?.classList?.contains('review-mode');
      var analyze=!opts?.sourceOnly&&(merging||forceDetect||!!repairPreview||showPersonBoxes);
      // A temporary source image would be drawn with the previous frame's face transform.
      const holdFocusedFrame=showLoaders&&window.MSFaceFocus?.enabled?.();
      const canShowMergeProgress=showLoaders&&merging&&!opts?.remerge&&!repairPreview;
      const usePlaceholder=canShowMergeProgress&&!holdFocusedFrame&&!opts?.afterSourcePlayback;
      let progressTimer, faded=false, pending=true;
      const sequencePreview=window.AutoIdentity?.ready()||window.WorkspaceProject?.active();
      const progressId=canShowMergeProgress&&sequencePreview?this.newPreviewProgressId():null;
      if(!opts?.playback)this.hideSwappedError();
      const confirmBar=document.getElementById('confirm-primary');
      const pickLayer=document.getElementById('primary-pick-boxes');
      if(confirmBar)confirmBar.hidden=true;
      if(pickLayer)pickLayer.hidden=true;
      this._primaryPlan=null;
      const sourceKey=JSON.stringify([this.state.videoPath,idx]);
      const faceLocations=this._mergeFaceLocations ||= new Map();
      Preview.clearMergeTransition?.();
      document.getElementById('preview-area').setAttribute('aria-busy','true');
      if(merging)this.setStatus('正在生成 · Frame '+idx,'busy');
      if(showLoaders){
        self.setPanelLoading('loading-detection',true,'载入中');
        const swappedLabel=merging&&opts?.afterSourcePlayback?'正在合成当前帧…':
          opts?.showMergeLoadingImmediately||holdFocusedFrame&&merging?'正在合成…':'载入中';
        self.setPanelLoading('loading-swapped',true,swappedLabel);
      }
      var decode=(src,retry)=>new Promise((resolve,reject)=>{
        var started=Date.now();
        function attempt(){
          if(!valid()){resolve(null);return;}
          var image=new Image();image.onload=()=>resolve(valid()?image:null);
          image.onerror=()=>{if(retry&&valid()&&Date.now()-started<60000)setTimeout(attempt,100);else reject(Error('预览加载失败，请重试'));};
          image.src=src;
        }attempt();
      });
      try{
        const cached=opts?.reviewFirstFrame&&window.CutEditor?.reviewPage?.firstFrame?.(sequenceIdx);
        let blob;
        if(cached)blob=await cached;
        else{
          const response=await API.getFrame(idx,85,this.state.videoPath,true);
          if(response.ok===false)throw Error('原片帧读取失败');
          blob=await response.blob();
        }
        if(!valid())return false;
        url=URL.createObjectURL(blob);var original=await decode(url,false);if(!original||!valid())return false;
        if(showLoaders&&analyze&&!holdFocusedFrame){
          Preview._lastOriginal=original;
          Preview._drawImage(Preview.canvasOriginal,original,[]);
          Preview._drawImage(Preview.canvasDetection,original,[]);
          self.setPanelLoading('loading-original',false);
          self.setPanelLoading('loading-detection',false);
        }
        if(usePlaceholder){
          Preview.showMergePlaceholder?.(original);
          Preview.setSwappedPlaybackTime?.(this.frameTimecode(sequenceIdx,3));
          if(!opts?.showMergeLoadingImmediately)self.setPanelLoading('loading-swapped',false);
          const showFaceProgress=rect=>{
            if(!rect)return;
            Preview.showMergeProgress?.(rect);
            if(opts?.showMergeLoadingImmediately)self.setPanelLoading('loading-swapped',false);
          };
          const showProgress=async()=>{
            if(!pending||!valid())return;
            if(!progressId){
              showFaceProgress(faceLocations.get(sourceKey));
              return;
            }
            let rects=null;
            try {
              const response=await fetch('/api/sequence/preview-progress/'+progressId);
              if(response.ok)rects=(await response.json()).rects;
            }catch(_){ /* Keep the current source frame visible while the merge runs. */ }
            if(!pending||!valid())return;
            if(rects?.length){
              window.MSFaceFocus?.setFrame({
                path:this.state.videoPath,sequenceFrame:sequenceIdx,generation:gen,
                size:[original.naturalWidth,original.naturalHeight],
                faces:rects.map(rect=>({rect}))
              });
              showFaceProgress(rects[0]);
            }
            else if(rects==null)progressTimer=setTimeout(showProgress,110);
          };
          progressTimer=setTimeout(showProgress,180);
        }
        var data=null,detection=original,swapped=original,debug=[];
        if(analyze&&(window.AutoIdentity?.ready()||window.WorkspaceProject?.active())){
          const planned=await (!repairPreview&&merging&&window.AutoIdentity?.ready()
            ? AutoIdentity.preview(sequenceIdx,progressId,opts?.repairComparison)
            : WorkspaceProject.preview(sequenceIdx,!repairPreview&&(!merging||forceDetect),progressId,repairPreview,opts?.repairComparison));
          if(!valid())return false;
          swapped=await decode(planned.image,false);detection=planned.detectionImage?await decode(planned.detectionImage,false):original;
          data={faces:planned.faces||[],face_count:planned.faces?.length||0,swapped_url:planned.image,detect_source:'identity-plan',frame_status:planned.frameStatus,sourceGeometry:planned.sourceGeometry};
        }else if(analyze){
          var selected=[],frameModelMap={};
          Object.keys(this.state.faceDatabase).forEach(k=>{var p=k.split('_');if(Number(p[0])===idx)selected.push(Number(p[1]||0));});
          Object.keys(this.state.faceModelMap).forEach(k=>{var p=k.split('_');if(Number(p[0])===idx)frameModelMap[Number(p[1]||0)]=self.state.faceModelMap[k];});
           var identityPolicy=window.MergeIdentity?await MergeIdentity.preview(sequenceIdx):{};
          if(!valid())return false;
          data=await (opts?.remerge?API.remergeFrame:API.analyzeFrame)({...identityPolicy,frame_idx:idx,config:this.state.config,detector:this.state.detector,landmarker:this.state.landmarker,
            res_scale:this.state.resScale,selected_faces:identityPolicy.person_mode||identityPolicy.identity_scope==='selected'?[]:selected,face_model_map:frameModelMap,angle_segments:this.state.angleSegments||[]});
          if(!valid())return false;if(!data||data.detail)throw Error(data?.detail||'人脸分析失败');
          // 检测到脸却没有 swapped_url = 后端没有可用模型；以前会静默退回原片，
          // 于是"合成"面板看着和原片一模一样（2026-10-26 实测：整帧像素零差异）。
          if(data.face_count&&!data.swapped_url)throw Error('模型未处于可合成状态，合成被跳过（请重新选择模型）');
          var stamp='?_='+Date.now();
          var images=await Promise.all([
            data.face_count?decode(data.detection_url+stamp,true):Promise.resolve(original),
            data.swapped_url?decode(data.swapped_url+stamp,true):Promise.resolve(original),
            Promise.all((data.debug_urls||[]).map(src=>decode(src+stamp,true)))
          ]);
          detection=images[0];swapped=images[1];debug=images[2];
        }
        if(!valid()||!detection||!swapped)return false;
        // Commit the frame pair together, keeping the previous pair visible while computing.
        Preview._lastOriginal=original;Preview._drawImage(Preview.canvasOriginal,original,[]);
        Preview._lastDetection={img:detection,faces:[]};Preview._drawImage(Preview.canvasDetection,(window.IdentityReview?.opened||window.PreviewPeople?.enabled&&!opts?.playback&&!repairPreview)?original:detection,[]);
        if(data){
          const rect=(data.faces||[]).filter(face=>!face.identity||face.identity.status==='matched').map(face=>face.rect).filter(box=>box?.length===4&&box.every(Number.isFinite)&&box[2]>box[0]&&box[3]>box[1]).sort((a,b)=>(b[2]-b[0])*(b[3]-b[1])-(a[2]-a[0])*(a[3]-a[1]))[0];
          faceLocations.delete(sourceKey);
          if(rect)faceLocations.set(sourceKey,rect);
          if(faceLocations.size>64)faceLocations.delete(faceLocations.keys().next().value);
        }
        if(usePlaceholder&&swapped!==original&&!debug.length){
          Preview.fadeMergePlaceholder?.();
          faded=true;
        }
        Preview.hideDebugGrid();Preview._lastSwapped=swapped;
        Preview._lastSwappedUrl=data?.swapped_url||'/api/preview/frame/'+idx;
        const frameSize=data?.sourceGeometry?{width:original.naturalWidth,height:original.naturalHeight}:null;
        if(frameSize)Preview._drawImage(Preview.canvasSwapped,swapped,[],frameSize);
        else Preview._drawImage(Preview.canvasSwapped,swapped,[]);
        window.ModelFaceCapture?.setFrame(merging&&swapped!==original&&!debug.length&&!repairPreview
          ? {generation:gen,sequenceFrame:sequenceIdx,original,swapped,faces:data?.faces || [],
            fitted:sequencePreview&&!data?.sourceGeometry,sequence:Boolean(sequencePreview),
            defaultModel:this.state.modelKey||this.state.loadedModel}
          : null);
        Preview.setSwappedPlaybackTime?.(this.frameTimecode(sequenceIdx,3));
        if(debug.length)Preview.showDebugGrid(data.debug_urls);
        var count=data?.face_count||0;
        var needsReview=(data?.faces||[]).some(face=>face.alignment_quality?.ok===false)||['alignment_failed','identity_unmatched','identity_ambiguous','processing_failed','not_detected'].includes(data?.frame_status);
        const trackedGeometry=(data?.faces||[]).some(face=>face.geometry_source==='light_tracking');
        document.getElementById('face-count').textContent=analyze?count+' faces'+(data?.detect_source==='dfl'?' · DFL':'')+(data?.detect_source==='corrected'?' · 已纠正':'')+(trackedGeometry?' · 光流跟踪':'')+(needsReview?' · 需检查':''):'';
        document.getElementById('frame-info').textContent='成片 '+sequenceIdx+' · 素材 '+idx;
        this.state.currentFaces=data?(data.faces||[]).map((face,fi)=>({key:window.MergeIdentity?.referenceKey?.(idx,face.face_idx??fi)||idx+'_'+(face.face_idx??fi),face:face,frameIdx:idx,faceIdx:face.face_idx??fi,referenceSource:sequencePreview&&!repairPreview?this.state.videoPath:null})):
          this._currentFaceSource===this.state.videoPath?(this.state.currentFaces||[]).filter(face=>face.frameIdx===idx):[];
        if(data)this._currentFaceSource=this.state.videoPath;
        window.MSFaceFocus?.setFrame({
          path: this.state.videoPath, sequenceFrame: sequenceIdx, generation: gen,
          size: [original.naturalWidth, original.naturalHeight],
          faces: data?.faces?.length || forceDetect ? data?.faces || [] : null
        });
        if(showPersonBoxes&&data)window.PreviewPeople.commit(sequenceIdx,gen,original,this.state.currentFaces,true);
        this.renderFaceSection();this._saveState();
        if(!repairPreview)this.updateConfirmPrimary();
        window.IdentityReview?.frameCommitted({sequenceFrame:sequenceIdx,sourceFrame:idx,path:this.state.videoPath,fingerprint:window.CutEditor?.currentAsset()?.fingerprint});
        this.setStatus(trial&&merging?(count===1&&!needsReview?'单人试换 · 首次导出前请点选主角':'当前帧未试换 · 请在「多人物」中选人') :needsReview?'此处仍有未确认的人脸，请检查标记':keepOriginal?'已忽略 · Frame '+idx:merging?'合成 · Frame '+idx:this.state.playbackMode==='source'?'原片 · Frame '+idx:'选择模型以预览合成',needsReview?'error':'live');
        return true;
      }catch(error){
        if(valid()){
          this.setStatus(error.message,'error');
          if(analyze&&!opts?.playback&&!repairPreview)this.showSwappedError(error.message,()=>this.loadFrame(sequenceIdx,opts));
        }
        return false;
      }
      finally{
        pending=false;
        clearTimeout(progressTimer);
        if(valid()&&!faded)Preview.clearMergeTransition?.();
        if(url)URL.revokeObjectURL(url);
        if(gen===self._frameGen){document.getElementById('preview-area').setAttribute('aria-busy','false');['original','detection','swapped'].forEach(id=>self.setPanelLoading('loading-'+id,false));}
      }
    },

    remergeFrame: function (idx, opts) {
      this._saveState();
      if (!this.state.videoPath || this.state.playbackMode==='source'&&this._playInterval) return Promise.resolve(false);
      return this.loadFrame(idx,{...opts,remerge:true});
    },

    renderFaceSection: function () {
      var self = this;
      var container = document.getElementById('face-db-list');
      if (!container) return;
      const drag = this._referenceDrag;
      if (drag && drag.path === this.state.videoPath && drag.projectId === window.CutEditor?.document?.()?.id) return;
      this._referenceDrag = null;
      if(!self.state.videoPath){
        const asset=document.getElementById('asset-inspector');if(asset)asset.hidden=true;
        container.replaceChildren();const hint=document.createElement('p');hint.className='people-setup';hint.textContent='导入视频后，在顶部选模型即可试换。画面有多人，需要指定替换谁或给不同人物用不同模型时，在这里设置。';container.appendChild(hint);
        window.App.guide?.refresh();return;
      }
      if(!window.MergeIdentity)return;
      const active=document.activeElement,focused=container.contains(active)?{label:active.dataset.focusLabel||active.getAttribute('aria-label'),person:active.closest('.person-card')?.dataset.person,key:active.closest('.ref-row')?.dataset.key}:null;

      // 模型目录第一次是异步取的：拿到后重画一次，卡片里的菜单才是完整库。
      if(!MergeIdentity._models.length&&!this._modelsRequested){
        this._modelsRequested=true;
        MergeIdentity.models().then(function(){self._modelLoadError='';self.renderFaceSection();}).catch(function(error){self._modelLoadError=error.message;self.renderFaceSection();});
      }

      var people = MergeIdentity.people();
      this.renderAssetInspector();
      window.MergeIdentity?.sync?.();   // 阈值已移到检测页：保持数值与状态同步
      container.innerHTML = '';
      if(self._modelLoadError){const retry=document.createElement('button');retry.type='button';retry.className='btn btn--quiet';retry.textContent=self._modelLoadError+' · 重试';retry.onclick=function(){self._modelsRequested=false;self._modelLoadError='';MergeIdentity._modelsLoaded=false;self.renderFaceSection();};container.appendChild(retry);}

      const reviewEvents = window.IdentityReview?.pendingEvents?.() || [];
      const sourceFaces = this._referenceCandidates();
      const cards = people.map(person => ({person, card:self._renderPersonCard(person, reviewEvents, sourceFaces)}));
      cards.forEach(({card}) => container.appendChild(card));
      cards.push(...this._renderUnassignedPeople(container, sourceFaces, people.length));
      for (const entry of cards) this._installPersonMenu(entry, cards);
      window.SelectMenu?.enhanceAll(container);

      if(!people.length&&!container.querySelector('.person-card')){
        var empty = document.createElement('div');
        empty.className = 'empty';
        empty.textContent = '暂停在人物清楚露面的画面，点击预览中的人脸框。';
        container.appendChild(empty);
      }

      window.App.guide?.refresh();
      if(focused?.label){let scope=container;if(focused.person)scope=Array.from(container.querySelectorAll('.person-card')).find(n=>n.dataset.person===focused.person)||scope;if(focused.key)scope=Array.from(scope.querySelectorAll('.ref-row')).find(n=>n.dataset.key===focused.key)||scope;
        Array.from(scope.querySelectorAll('[aria-label]:not(.sm__native)')).find(n=>(n.dataset.focusLabel||n.getAttribute('aria-label'))===focused.label&&!n.disabled)?.focus({preventScroll:true});}
    },

    renderAssetInspector: function () {
      const host = document.getElementById('asset-inspector-content');
      const panel = document.getElementById('asset-inspector');
      if (!host || !panel) return;
      const asset = window.CutEditor?.currentAsset?.();
      panel.hidden = !asset?.singlePerson || !asset.singlePersonId;
      host.replaceChildren();
      if (panel.hidden) return;
      const person = MergeIdentity.people().find(row => row.id === asset.singlePersonId);
      const note = document.createElement('p');
      note.textContent = asset.name + ' 的默认换脸目标为' + (person ? '「' + person.label + '」' : '此前指定的人物') + '。';
      const clear = document.createElement('button');
      clear.type = 'button';
      clear.className = 'btn btn--quiet';
      clear.textContent = '清除旧声明';
      clear.onclick = () => {
        if (CutEditor.currentAsset()?.id === asset.id && CutEditor.setSinglePerson('')) this.renderAssetInspector();
      };
      host.append(note, clear);
    },

    _icons: {
      'chevron-down': '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:chevron-down" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
      'plus': '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:plus" aria-hidden="true"><path d="M5 12h14"/><path d="M12 5v14"/></svg>',
      'x': '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:x" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>'
    },

    _svg: function (name) {
      return this._icons[name] || '';
    },

    _thumb: function (className, url, alt) {
      var node = url ? document.createElement('img') : document.createElement('div');
      node.className = className;
      if (url) { node.src = url; node.alt = alt || ''; }
      return node;
    },

    _frameOf: function (key) {
      var frame = this.state.faceDatabase[key]?.frame??parseInt(String(key).split(':').at(-1).split('_')[0], 10);
      return Number.isFinite(frame) ? frame : 0;
    },

    newPreviewProgressId: function () {
      const random=window.crypto;
      if(random?.randomUUID)return random.randomUUID();
      if(!random?.getRandomValues)return null;
      const bytes=random.getRandomValues(new Uint8Array(16));
      bytes[6]=(bytes[6]&15)|64;
      bytes[8]=(bytes[8]&63)|128;
      const hex=Array.from(bytes,byte=>byte.toString(16).padStart(2,'0')).join('');
      return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
    },

    primaryFaces: function () {
      const sourceFrame=window.CutEditor?.sourceFrame?.(this.state.currentFrame)??this.state.currentFrame;
      if(this._currentFaceSource!==this.state.videoPath)return [];
      return this._pendingFaces().filter(face=>face.frameIdx===sourceFrame);
    },

    /* 确认主角：出现在预览下沿，而不是让人去打开「多人物」。
       一张脸直接确认；多张脸先点原片里的人；绑定写进项目人物数据，Ctrl+Z 可撤销。 */
    updateConfirmPrimary: function () {
      var bar = document.getElementById('confirm-primary');
      var logic = window.App && window.App.ConfirmPrimary;
      if (!bar || !logic) return;
      var project = window.WorkspaceProject;
      var trial = project && project.trialModel ? project.trialModel(this.state.currentFrame) : '';
      var plan = logic.decide({
        trial: !!trial,
        playing: !!this._playInterval,
        faces: this.primaryFaces(),
        picked: this._primaryPickPath===this.state.videoPath&&this._primaryPickFrame===this.state.currentFrame?this._primaryPickKey:'',
        frame: this.state.currentFrame,
        dismissedFrame: this._primaryDismissedPath===this.state.videoPath?this._primaryDismissedFrame:null
      });
      bar.hidden = !plan.show;
      this._primaryPlan = plan.show ? plan : null;
      if (!plan.show) { this.renderPrimaryPicks(null); return; }
      document.getElementById('confirm-primary-text').textContent = plan.title;
      document.getElementById('confirm-primary-hint').textContent = plan.hint;
      document.getElementById('confirm-primary-ok').disabled = !plan.canConfirm;
      this.renderPrimaryPicks(plan);
    },

    renderPrimaryPicks: function (plan) {
      var layer = document.getElementById('primary-pick-boxes');
      if (!layer) return;
      layer.replaceChildren();
      var multi = plan && plan.mode === 'multi';
      layer.hidden = !multi;
      if (!multi) return;
      var canvas = Preview.canvasOriginal, fit = canvas && canvas._fit, img = canvas && canvas._lastImg;
      if (!fit || !img) return;
      var iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height, self = this;
      layer.style.transform = canvas.style.transform;
      layer.style.transformOrigin = canvas.style.transformOrigin;
      this.primaryFaces().forEach(function (face, index) {
        var rect = face.rect;
        if (!rect || rect.length !== 4) return;
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'primary-pick';
        button.style.left = (canvas.offsetLeft + fit.x + fit.w * rect[0] / iw) + 'px';
        button.style.top = (canvas.offsetTop + fit.y + fit.h * rect[1] / ih) + 'px';
        button.style.width = (fit.w * (rect[2] - rect[0]) / iw) + 'px';
        button.style.height = (fit.h * (rect[3] - rect[1]) / ih) + 'px';
        button.textContent = String(index + 1);
        button.setAttribute('aria-label', '把原片里的第 ' + (index + 1) + ' 张脸设为主角');
        button.setAttribute('aria-pressed', String(face.key === plan.picked));
        button.onclick = function () {
          self._primaryPickPath = self.state.videoPath;
          self._primaryPickFrame = self.state.currentFrame;
          self._primaryPickKey = face.key;
          self.updateConfirmPrimary();
        };
        layer.appendChild(button);
      });
    },

    confirmPrimary: function () {
      var plan = this._primaryPlan;
      if (!plan || !plan.canConfirm) return;
      var faces = this.primaryFaces();
      var face = faces.find(row => row.key === plan.picked) || (faces.length === 1 ? faces[0] : null);
      if (!face || !window.MergeIdentity) return;
      var model = this.state.modelKey || '';
      var created = MergeIdentity.addReference(face.key, face, {
        id: this.ConfirmPrimary.newPersonId(window.crypto),
        label: '主角',
        model: model,
        needsBinding: !model
      });
      if (!created) return;
      this._primaryPickFrame = null;
      this._primaryPickKey = '';
      this.setStatus('主角已确认：全片沿用 · Ctrl+Z 可撤销', 'live');
      this.renderFaceSection();
      this.updateConfirmPrimary();
      void this.loadFrame(this.state.currentFrame, { remerge: true });
    },

    dismissPrimary: function () {
      this._primaryDismissedPath = this.state.videoPath;
      this._primaryDismissedFrame = this.state.currentFrame;
      this.updateConfirmPrimary();
      this.setStatus('这次先跳过；换一帧再看，或到「多人物」里指定', 'live');
    },

    // 当前帧里还没进参考库的脸 = 算法结果；只在「新建人物 / 补充角度」里出现。
    _pendingFaces: function () {
      var db = this.state.faceDatabase || {}, out = [];
      (this.state.currentFaces || []).forEach(function (cf) {
        if (db[cf.key]) return;
        out.push({key: cf.key, faceIdx: cf.faceIdx ?? 0, thumb_url: cf.face?.thumb_url || null, label: '人脸 ' + ((cf.faceIdx ?? 0) + 1), frameIdx: cf.frameIdx, identity: cf.face?.identity,embedding:cf.face?.embedding,rect:cf.face?.rect,landmarks:cf.face?.landmarks});
      });
      return out;
    },

    _referenceCandidates: function () {
      const source = this.state.videoPath;
      const frame = window.CutEditor?.sourceFrame?.(this.state.currentFrame) ?? this.state.currentFrame;
      if (!source || this._currentFaceSource !== source) return [];
      const db = this.state.faceDatabase || {};
      return (this.state.currentFaces || []).flatMap(row => {
        const face = row.face;
        if (db[row.key] || row.referenceSource !== source || row.frameIdx !== frame) return [];
        if (face?.alignment_quality?.ok === false || face?.identity?.status === 'manual_ignored') return [];
        const {embedding, rect} = face || {};
        if (!Array.isArray(embedding) || !embedding.length || !embedding.every(Number.isFinite)) return [];
        if (!Array.isArray(rect) || rect.length !== 4 || !rect.every(Number.isFinite) ||
            rect[2] <= rect[0] || rect[3] <= rect[1]) return [];
        const query = new URLSearchParams({path:source,frame,rect:rect.join(',')});
        return [{...face, key:row.key, frameIdx:frame, faceIdx:row.faceIdx,
          thumb_url:'/api/sequence/face?'+query}];
      });
    },

    _renderPersonCard: function (person, reviewEvents, sourceFaces) {
      var card = document.createElement('div');
      card.className = 'person-card';
      card.dataset.person = person.id;
      card.dataset.referenceTarget = '';

      var head = document.createElement('div');
      head.className = 'person-card__head';
      head.appendChild(this._thumb('person-card__thumb', person.thumb, person.label));
      var info = document.createElement('div');
      info.className = 'person-card__info';
      const name = document.createElement('span');
      name.className = 'person-card__title';
      name.textContent = person.label;
      name.title = person.label;
      info.appendChild(name);
      const firstIssue = reviewEvents.find(event => event.personIds?.includes(person.id));
      if (firstIssue) {
        const dot = document.createElement('span');
        dot.className = 'person-card__issue-dot';
        dot.setAttribute('aria-hidden', 'true');
        info.appendChild(dot);
        const locate = document.createElement('button');
        locate.type = 'button';
        locate.className = 'person-card__jump';
        locate.setAttribute('aria-label', '定位' + person.label + '的待检查画面');
        locate.onclick = () => window.IdentityReview?.open(firstIssue.id, person.id);
        card.appendChild(locate);
      }
      head.appendChild(info);
      head.appendChild(this._modelSelect(person));
      card.appendChild(head);

      card.appendChild(this._renderPersonRefs(person, sourceFaces));
      return card;
    },

    _renderUnassignedPeople: function (container, currentFaces, knownCount) {
      const asset = window.CutEditor?.currentAsset?.();
      const source = this.state.videoPath;
      const threshold = MergeIdentity.settings().threshold;
      const references = Object.values(this.state.faceDatabase || {}).filter(ref=>!ref.invalid);
      const matches = (a, b) => {
        if (!a.length || a.length !== b?.length) return false;
        let dot = 0, aa = 0, bb = 0;
        for (let i = 0; i < a.length; i++) { dot += a[i] * b[i]; aa += a[i] ** 2; bb += b[i] ** 2; }
        return dot / Math.sqrt(aa * bb) >= threshold;
      };
      const faces = [];
      if (asset?.path) {
        for (const [candidateIndex, entry] of (window.CutEditor?.candidates?.() || []).entries()) {
          const face = entry.faces?.find(item => Array.isArray(item.rect) && Array.isArray(item.embedding) && item.embedding.length && Number.isInteger(item.frame));
          if (!face) continue;
          const rect = face.rect.map(Math.round);
          const key = asset.id + ':survey:' + face.frame + '_' + rect.join('_');
          const thumb_url = '/api/sequence/face?path=' + encodeURIComponent(asset.path) + '&frame=' + face.frame + '&rect=' + rect.join(',');
          faces.push({...face, key, rect, thumb_url, frameIdx:face.frame, faceIdx:0, candidateIndex});
        }
      }
      const surveyed = faces.slice();
      faces.push(...currentFaces.filter(face => !face.identity?.person_id &&
        !surveyed.some(other => matches(face.embedding, other.embedding))));
      let index = knownCount;
      const cards = [];
      const scope = JSON.stringify([CutEditor.document()?.id, asset?.id, source]);
      if (this._candidateScope !== scope) {
        this._candidateScope = scope;
        this._dismissedFrameFaces = new Set();
      }
      for (const face of faces) {
        if (this._dismissedFrameFaces.has(face.key) || this.state.faceDatabase?.[face.key] ||
            references.some(ref => matches(face.embedding, ref.embedding))) continue;
        const person = {id:face.key, label:'人物 ' + (++index), thumb:face.thumb_url};
        const card = document.createElement('div');
        card.className = 'person-card';
        card.dataset.person = person.id;
        const head = document.createElement('div');
        head.className = 'person-card__head';
        head.appendChild(this._thumb('person-card__thumb', person.thumb, person.label));
        const name = document.createElement('span');
        name.className = 'person-card__info';
        name.textContent = person.label;
        head.appendChild(name);
        head.appendChild(this._modelSelect(person, async model => {
          if (!model) return;
          try {
            const modelId = await MergeIdentity.modelKey(model);
            if (this.state.videoPath !== source || CutEditor.currentAsset()?.id !== asset?.id || this.state.faceDatabase?.[face.key]) return;
            if (MergeIdentity.addReference(face.key, face, {...person, model:modelId})) {
              await this.remergeFrame(this.state.currentFrame);
            }
          } catch (error) {
            this.setStatus(error.message, 'error');
          }
        }));
        card.appendChild(head);
        container.appendChild(card);
        cards.push({card, person, face, assetId:asset?.id});
      }
      return cards;
    },

    _installPersonMenu: function (entry, cards) {
      const {card, person, face, assetId} = entry;
      card.tabIndex = 0;
      card.setAttribute('aria-haspopup', 'menu');
      const invoke = action => () => {
        if (!card.isConnected) {
          this.setStatus('人物列表已更新，请重新打开菜单','live');
          return;
        }
        action();
      };
      const open = (x, y) => {
        const items = cards.filter(other => other !== entry && (face || !other.face)).map(other => ({
          label: '合并到「' + other.person.label + '」',
          action: invoke(() => {
            if (face) CutEditor.mergePersonCandidate(assetId, face, other.person, other.face);
            else MergeIdentity.mergePeople(person.id, other.person.id);
          })
        }));
        items.push({label:face?'删除候选人物':'删除人物', danger:true, action:invoke(() => {
          if (!face) MergeIdentity.removePerson(person.id);
          else if (face.candidateIndex != null) CutEditor.removePersonCandidate(assetId, face.candidateIndex);
          else {
            this._dismissedFrameFaces.add(face.key);
            this.renderFaceSection();
          }
        })});
        Timeline._showContextMenu(x, y, items, null, {label:person.label + '的操作', className:'person-context-menu'});
      };
      card.oncontextmenu = event => {
        event.preventDefault();
        event.stopPropagation();
        const box = card.getBoundingClientRect();
        const keyboard = event.clientX === 0 && event.clientY === 0;
        open(keyboard ? box.left : event.clientX, keyboard ? box.bottom + 4 : event.clientY);
      };
    },

    _modelSelect: function (person, assign) {
      const rows = window.CandidateModels?.available() || [];
      const select = document.createElement('select');
      select.className = 'face-model-select select--quiet';
      select.id='person-model-'+person.id;
      select.setAttribute('aria-label', person.label + ' 的换脸模型');
      select.add(new Option('None', ''));
      rows.forEach(function (model) { select.add(new Option(model.label || model.name, model.id || model.name)); });
      const saved = window.CandidateModels?.options(MergeIdentity._models, [person.model])[0];
      const selectedModel = saved?.id || saved?.name || person.model || '';
      if(selectedModel && !Array.from(select.options).some(option=>option.value===selectedModel)){
        const bound = new Option(MergeIdentity.modelLabel(person.model), selectedModel);
        bound.disabled = true;
        select.add(bound);
      }
      select.value = selectedModel;
      select.addEventListener('click', function (event) { event.stopPropagation(); });
      select.addEventListener('change', async function () {
        const value = select.value;
        select.disabled = true;
        try {
          if (assign) await assign(value);
          else await MergeIdentity.bindModel(person.refs[0], value, null);
        } finally {
          if (select.isConnected) { select.disabled = false; select.value = selectedModel; window.SelectMenu?.syncAll(); }
        }
      });
      return select;
    },

    _renderPersonRefs: function (person, sourceFaces) {
      var self = this;
      var box = document.createElement('div');
      box.className = 'person-card__refs';

      person.refs.forEach(function (key) { box.appendChild(self._renderRefRow(key)); });

      const pending = sourceFaces.filter(face => !face.identity?.person_id || face.identity.person_id === person.id);
      if (pending.length) {
        const generation = this._frameGen;
        var strip = document.createElement('div');
        strip.className = 'person-card__candidates';
        pending.forEach(function (face) {
          strip.appendChild(self._candidateButton(face, '把 Frame ' + face.frameIdx + ' 的这张脸加入 ' + person.label, function () {
            if (self._frameGen !== generation || self._playInterval || self._buffering || window.Heat?.playing) return;
            const current = self._referenceCandidates().find(row => row.key === face.key);
            if (current) MergeIdentity.addReference(current.key, current, person);
          }));
        });
        box.appendChild(strip);
      }

      return box;
    },

    _renderRefRow: function (key) {
      var ref = (this.state.faceDatabase || {})[key] || {};
      var row = document.createElement('div');
      row.className = 'ref-row';
      row.dataset.key = key;
      const thumbnail = this._thumb('ref-row__thumb', ref.thumb_url, '');
      if (ref.thumb_url && ref.person_id) {
        thumbnail.draggable = false;
        thumbnail.classList.add('ref-row__thumb--draggable');
        thumbnail.title = '拖到另一张人物卡片以更改归属';
        let gesture;
        const targetAt = event => {
          const card = document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-reference-target]');
          return card && card.dataset.person !== ref.person_id ? card : null;
        };
        thumbnail.onpointerdown = event => {
          if (event.button !== 0 || !event.isPrimary || gesture) return;
          event.preventDefault();
          gesture = {pointer:event.pointerId, x:event.clientX, y:event.clientY, path:this.state.videoPath,
            projectId:window.CutEditor?.document?.()?.id, target:null, ghost:null};
          this._referenceDrag = gesture;
          thumbnail.setPointerCapture(event.pointerId);
        };
        thumbnail.onpointermove = event => {
          if (gesture?.pointer !== event.pointerId || this._referenceDrag !== gesture) return;
          if (!gesture.ghost) {
            if (Math.hypot(event.clientX-gesture.x,event.clientY-gesture.y)<4) return;
            gesture.ghost = thumbnail.cloneNode();
            gesture.ghost.classList.add('ref-drag-ghost');
            document.body.append(gesture.ghost);
          }
          gesture.ghost.style.left = event.clientX+'px';
          gesture.ghost.style.top = event.clientY+'px';
          const target = targetAt(event);
          if (target !== gesture.target) {
            gesture.target?.classList.remove('is-reference-drop-target');
            gesture.target = target;
            target?.classList.add('is-reference-drop-target');
          }
        };
        const finish = event => {
          if (gesture?.pointer !== event.pointerId) return;
          const active = this._referenceDrag === gesture;
          const target = active && gesture.ghost && event.type === 'pointerup' ? targetAt(event) : null;
          gesture.ghost?.remove();
          gesture.target?.classList.remove('is-reference-drop-target');
          gesture = null;
          if (!active) return;
          this._referenceDrag = null;
          if (target && this.state.faceDatabase?.[key]?.person_id === ref.person_id &&
              MergeIdentity.moveReference(key,target.dataset.person)) return;
          this.renderFaceSection();
        };
        thumbnail.onpointerup = thumbnail.onpointercancel = thumbnail.onlostpointercapture = finish;
      }
      row.appendChild(thumbnail);
      var frame = this._frameOf(key), faceIdx = ref.face??Number(String(key).split(':').at(-1).split('_')[1] || 0);
      var meta = document.createElement('span');
      meta.className = 'ref-row__meta';
      meta.textContent = '第 ' + frame + ' 帧';
      if (ref.invalid) {
        const status = document.createElement('small');
        status.className = 'ref-row__status';
        status.textContent = '参考失效';
        meta.appendChild(status);
      }
      row.appendChild(meta);
      // 右键这张脸 = 让诊断面板拿它当「指定人物」的锚点。
      row.addEventListener('contextmenu', async function (event) {
        if (!window.MergeAnalysis) return;
        event.preventDefault();
        event.stopPropagation();
        if(window.WorkspaceProject?.active()&&ref.assetId){const doc=CutEditor.document(),c=SequenceModel.layout(doc).find(c=>c.assetId===ref.assetId&&c.sourceIn<=frame&&c.sourceOut>frame);if(!c){App.setStatus('参考帧不在当前主线，请在素材中定位','error');return;}await App.seekFrame(c.sequenceIn);}
        MergeAnalysis.open({frame: frame, face: faceIdx});
      });

      var remove = document.createElement('button');
      remove.type = 'button';
      remove.type = 'button';
      remove.className = 'btn btn--quiet ref-row__remove';
      remove.setAttribute('aria-label', '移除第 ' + frame + ' 帧的参考脸');
      remove.title = '移除参考脸';
      remove.innerHTML = this._svg('x');
      remove.onclick = function () { MergeIdentity.removeReference(key); };
      row.appendChild(remove);
      return row;
    },

    _candidateButton: function (face, title, action) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'ref-candidate';
      button.title = title;
      button.setAttribute('aria-label', title);
      if (face.thumb_url) {
        var img = document.createElement('img');
        img.src = face.thumb_url;
        img.alt = '';
        button.appendChild(img);
      }
      button.insertAdjacentHTML('beforeend', this._svg('plus'));
      button.onclick = action;
      button.addEventListener('contextmenu', function (event) {
        if (!window.MergeAnalysis) return;
        event.preventDefault();
        MergeAnalysis.open({frame: face.frameIdx, face: face.faceIdx});
      });
      return button;
    },

    stopPlayback: function () {
      var vid=document.getElementById('video-original');
      if(this._playInterval&&vid&&this.state.fps){const point=window.CutEditor?.playbackFrame?.(Math.floor(vid.currentTime*this.state.fps),this.state.currentFrame);this.state.currentFrame=point?.frame??Math.max(0,Math.min(this.state.totalFrames-1,Math.floor(vid.currentTime*this.state.fps)));}
      this._nativePlaybackRun=(this._nativePlaybackRun||0)+1;
      this._cancelBuffering();clearInterval(this._playInterval);this._playInterval=null;
      clearInterval(this._playUIInterval);this._playUIInterval=null;Preview.stopPlayback();this._setPlayButtonIcon(false);
      document.getElementById('frame-input').value=this.state.currentFrame;this.updateTimecode(this.state.currentFrame);
      Timeline._syncScroll(this.state.currentFrame);Timeline.updatePlayhead(this.state.currentFrame,this.state.totalFrames);
    },
    _syncSourcePlayback: function (seconds) {
      const vid=document.getElementById('video-original');if(!vid||vid.seeking||!this.state.fps)return;
      const source=Math.floor(seconds*this.state.fps+1e-5),point=window.CutEditor?.playbackFrame?.(source,this.state.currentFrame);
      if(point?.ended){this.state.currentFrame=point.frame;this.stopPlayback();this.loadFrame(point.frame,{afterSourcePlayback:this.state.playbackMode==='source'});return;}
      if(point?.seek)vid.currentTime=CutEditor.sourceFrame(point.frame)/this.state.fps;
      const frame=Math.min(point?.frame??source,this.state.totalFrames-1);
      if(frame!==this.state.currentFrame){this.state.currentFrame=frame;document.getElementById('frame-input').value=frame;this.updateTimecode(frame);Timeline._syncScroll(frame);Timeline.updatePlayhead(frame,this.state.totalFrames);}
    },

    setPlaybackMode: function (mode,load) {
      mode=mode==='source'?'source':'merge';
      if(load!==false)this.stopPlayback();
      this.state.playbackMode=mode;
      document.getElementById('preview-area').classList.toggle('source-mode',mode==='source');
      document.getElementById('app').classList.toggle('source-playback',mode==='source');
      var playToggle=document.getElementById('play-toggle');
      if(playToggle){
        var src=mode==='source';
        playToggle.setAttribute('aria-pressed',String(src));
        playToggle.setAttribute('aria-label',src?'原片播放':'逐帧预览');
        playToggle.title=src?'原片播放 · 按正常速度播放原画和原声 · 点击切换到逐帧预览'
                            :'逐帧预览 · 等当前帧算完再前进 · 点击切换到原片播放';
        playToggle.innerHTML=(src
          ?'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:film" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18M3 7.5h4M3 12h4M3 16.5h4M17 3v18M17 7.5h4M17 12h4M17 16.5h4"/></svg>'
          :'<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="ui:film-stack" aria-hidden="true"><path d="M6 2h14a2 2 0 0 1 2 2v14"/><rect x="2" y="6" width="16" height="16" rx="2"/><path d="M6 6v16M14 6v16M2 10h4M2 14h16M2 18h4M14 10h4M14 18h4"/></svg>');
      }
      document.getElementById('sw-orient').disabled=innerWidth<1024;
      try{localStorage.setItem('ms_playback_mode',mode);}catch(_){}
      if(window.MSLayoutApply)MSLayoutApply();Preview.refit();
      if(load!==false&&this.state.videoPath)this.loadFrame(this.state.currentFrame);
    },
    togglePlay: function () {
      var vid = document.getElementById('video-original');
      if (!vid) return;

      if(!this.state.videoPath||!this.state.totalFrames)return;
      if(this.state.playbackMode==='merge'){
        // 旧 heat 慢放已退役：合并预览走普通逐帧播放。
        const project=window.WorkspaceProject;
        const modelEnabled=project?.active()?project.canPreviewModels():this.state.loadedModel||window.MergeIdentity?.people().some(p=>p.model);
        if(!modelEnabled){this.setStatus('请先选择模型，或切换到原片播放','error');return;}
      }

      if(this._playInterval||this._buffering){this.stopPlayback();this.loadFrame(this.state.currentFrame,{afterSourcePlayback:this.state.playbackMode==='source'});return;}

      // ---- PLAY (with pre-buffering) ----
      var self = this;
      this._cancelBuffering();
      if(!vid.src.includes('/api/preview/video-stream'))Preview.setVideoSrc('/api/preview/video-stream');
      vid.currentTime = (window.CutEditor?.sourceFrame?.(this.state.currentFrame)??this.state.currentFrame) / Math.max(1, this.state.fps || 30);
      window.App.setStatus('缓冲中', 'busy');
      self.setPanelLoading('loading-original', true, 'Buffering video...');
      self._buffering = { cancelled: false };

      var startPlay = function () {
        if (self._buffering && self._buffering.cancelled) return;
        self._cancelBuffering();
        self.setPanelLoading('loading-original', false);
        Preview.showPlayback();
        vid.play().catch(function(error){self.stopPlayback();self.setStatus('视频无法播放：'+error.message,'error');});
        self._setPlayButtonIcon(true);
        self._playInterval = setInterval(function () {}, 1000000);
        if(vid.requestVideoFrameCallback){
          const generation=self._nativePlaybackRun=(self._nativePlaybackRun||0)+1;
          const tick=(_time,metadata)=>{if(!self._playInterval||generation!==self._nativePlaybackRun)return;self._syncSourcePlayback(metadata.mediaTime);if(self._playInterval&&generation===self._nativePlaybackRun)vid.requestVideoFrameCallback(tick);};
          vid.requestVideoFrameCallback(tick);
        }
        self._playUIInterval = setInterval(function () {
          if(!vid.requestVideoFrameCallback&&!vid.paused)self._syncSourcePlayback(vid.currentTime);
          var ba = Preview.bufferedAhead();
          if (ba > 0) {
            window.App.setStatus('已缓冲 ' + Math.round(ba) + ' 秒', 'busy');
          }
        }, 200);
      };

      var bufferedEnough = function () {
        return vid.buffered.length > 0 &&
          vid.buffered.end(vid.buffered.length - 1) - vid.currentTime >= 10;
      };

      if (vid.readyState >= 3 || bufferedEnough()) {
        startPlay();
      } else {
        var checkBuffer = setInterval(function () {
          if (self._buffering && self._buffering.cancelled) {
            clearInterval(checkBuffer);
            return;
          }
          if (bufferedEnough() || vid.readyState >= 3) {
            clearInterval(checkBuffer);
            startPlay();
          }
        }, 200);

        var onCanPlay = function () {
          clearInterval(checkBuffer);
          startPlay();
        };
        vid.addEventListener('canplaythrough', onCanPlay, { once: true });

        // Fallback after 15s
        var fallbackTimer = setTimeout(function () {
          if (self._buffering && self._buffering.cancelled) return;
          clearInterval(checkBuffer);
          vid.removeEventListener('canplaythrough', onCanPlay);
          window.App.setStatus('播放中', 'live');
          startPlay();
        }, 15000);

        // Save refs so _cancelBuffering can clean them up
        this._buffering = {
          cancelled: false,
          checkBuffer: checkBuffer,
          onCanPlay: onCanPlay,
          fallbackTimer: fallbackTimer,
        };
      }
    },

    setPanelLoading: function (panelId, show, label) {
      var el = document.getElementById(panelId);
      if (!el) return;
      clearTimeout(el._hideTimer);
      // 慢放/连续预览中：不弹 loading 遮罩（画面自己会更新，遮罩只会每帧闪烁）
      if (show && window.__HEAT_SLOW__) return;
      if (show) {
        el.style.opacity = '1';
        el.style.display = 'flex';
        var lbl = el.querySelector('.panel-loading-label');
        if (lbl && label) lbl.textContent = label;
      } else {
        el.style.opacity = '0';
        var self = this;
        el._hideTimer=setTimeout(function () { el.style.display = 'none'; el.style.opacity = '1'; }, 200);
      }
    },

    /* 合成窗自己的等待与失败：换模型、给人物换模型这类"会改变这一格"的操作都在这格等，
       不在角落另开提示。实现在 js/preview-feedback.js（有独立测试）。 */
    _swappedFeedback: function () {
      var api = window.App && window.App.PreviewFeedback;
      if (!api) return null;
      if (!this.__swappedFeedback) this.__swappedFeedback = api.create(document);
      return this.__swappedFeedback;
    },
    beginSwappedLoading: function (label) { var f = this._swappedFeedback(); return f ? f.begin(label) : null; },
    endSwappedLoading: function (token) { var f = this._swappedFeedback(); return f ? f.end(token) : false; },
    showSwappedError: function (message, onRetry) { var f = this._swappedFeedback(); if (f) f.error(message, onRetry); },
    hideSwappedError: function () { var f = this._swappedFeedback(); if (f) f.hideError(); },
    _cancelBuffering: function () {
      if (this._buffering) {
        this._buffering.cancelled = true;
        if (this._buffering.checkBuffer) clearInterval(this._buffering.checkBuffer);
        if (this._buffering.onCanPlay) {
          var vid = document.getElementById('video-original');
          if (vid) vid.removeEventListener('canplaythrough', this._buffering.onCanPlay);
        }
        if (this._buffering.fallbackTimer) clearTimeout(this._buffering.fallbackTimer);
        this._buffering = null;
      }
    },

    _setPlayButtonIcon: function (isPlaying) {
      if(isPlaying)window.PreviewPeople?.clear?.();
      this.guide?.schedule();
      var tc = document.getElementById('transport-controls');
      if (!tc) return;
      const button = tc.querySelector('button');
      if (!button) return;
      button.innerHTML = isPlaying ? this._pauseSVG : this._playSVG;
      button.setAttribute('aria-label', isPlaying ? '暂停' : '播放');
    },

    frameTimecode: function (idx, decimals=2) {
      if (!(this.state.fps > 0)) return '';
      const scale=10**decimals, ticks=Math.round(idx/this.state.fps*scale);
      const seconds=Math.floor(ticks/scale);
      return String(Math.floor(seconds/60)).padStart(2,'0')+':'+
        String(seconds%60).padStart(2,'0')+'.'+String(ticks%scale).padStart(decimals,'0');
    },

    updateTimecode: function (idx) {
      const text=this.frameTimecode(idx);
      if(text)document.getElementById('timecode').textContent=text;
    },

    renderModelList: function (models) {
      var self = this;
      var container = document.getElementById('model-list');
      if (!container) return;
      container.innerHTML = '';
      if (!models || models.length === 0) {
        container.innerHTML = '<div class="empty">工作区里没有找到模型</div>';
        return;
      }
      models.forEach(function (m) {
        var isDfm = m.format === 'dfm';
        var isSelected = !!self.state.selectedModels[m.name];
        var item = document.createElement('div');
        var cls = 'list-item';
        if (isSelected) cls += ' list-item--selected';
        else if (isDfm) cls += ' list-item--active';
        else cls += ' list-item--disabled';
        item.className = cls;
        var checkHtml = isDfm ? '<span class="list-item__check">' + (isSelected ? '<span class="check-mark"></span>' : '') + '</span>' : '';
        item.innerHTML =
          checkHtml +
          '<span class="list-item__name">' + m.name + '</span>' +
          '<span class="list-item__meta">' + (isDfm ? 'ONNX' : '需导出') + '</span>';
        if (isDfm) {
          item.addEventListener('click', function () { self.selectModel(m.name); });
        }
        container.appendChild(item);
      });
    },

    renderVideoList: function (videos) {
      var self = this;
      var container = document.getElementById('video-list');
      if (!container) return;
      container.innerHTML = '';
      if (!videos || videos.length === 0) {
        container.innerHTML = '<div class="drop-zone">Drop video here</div>';
        return;
      }
      videos.forEach(function (v) {
        var isSelected = self.state.videoPath && self.state.videoPath.endsWith('/' + v);
        var cls = 'list-item' + (isSelected ? ' list-item--selected' : ' list-item--active');
        var item = document.createElement('div');
        item.className = cls;
        var dflBadge = self.state.videoDflMap && self.state.videoDflMap[v] ? '<span class="list-item__dfl">DFL</span>' : '';
        item.innerHTML = '<span class="list-item__name">' + v + '</span>' + dflBadge;
        item.addEventListener('click', function () { self.selectVideo(v); });
        container.appendChild(item);
      });
    },

    _saveState: function () {
      var s = this.state;
      if(window.MergeIdentity)MergeIdentity.persist();
      window.AutoIdentity?.changed();
      var cfg = {};
      // Normalize: convert int color_transfer_mode to string for consistent save
      Object.keys(s.config).forEach(function (k) { cfg[k] = s.config[k]; });
      if (typeof cfg.color_transfer_mode === 'number') {
        cfg.color_transfer_mode = {0:'none',1:'rct',2:'lct',3:'mkl',4:'idt',5:'sot-m',6:'mix-m',9:'mt',10:'lut'}[cfg.color_transfer_mode] || cfg.color_transfer_mode;
      }
      // 旧 last_config.json 槽位已随旧流退役：合成参数随项目文档持久化。
    },

    // ── 自动加载：页面打开时同步后端已就绪的 workspace/模型/视频 (autoload-sync) ──
    _syncFromBackend: function () {
      /* 旧流 autoload 同步已退役：项目流的会话恢复由 WorkspaceProject 接管 */
      return;
    },
    initScaleControl: function () { window.MergeSettings?.init(); },
    updateScaleUI: function () { window.MergeSettings?.sync(); },

  };

  document.addEventListener('DOMContentLoaded', function () { try { window.App.init(); window.App._initError=null; } catch(error) { window.App._initError=error; console.error('页面初始化失败',error); } });
})();

// ── Top-bar layout switches: 单按钮切换 双栏/三栏 + 左右/上下 ──
(function() {
  var pa = document.getElementById('preview-area');
  var swCols = document.getElementById('sw-cols');
  var swOr = document.getElementById('sw-orient');
  if (!pa || !swCols || !swOr) return;
  function settle() {
    // v2 owns panel sizing: re-run it so the orientation/column change really applies
    if (window.MSLayoutApply) window.MSLayoutApply();
    setTimeout(function() {
      if (window.MSZoomApply) window.MSZoomApply();
    }, 150);
  }
  // 单按钮：按下即切换，选定态用 aria-pressed + 类名表达
  function setPressed(btn, on) {
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.classList.toggle('is-on', on);
  }
  function applyCols(on3) {
    pa.classList.remove('layout-3col-swap-big');
    pa.classList.toggle('layout-2col', !on3);
    setPressed(swCols, on3);
    // 图标固定为「三栏」符号，不随状态换成双栏
    try { localStorage.setItem('ms_layout', on3 ? '3col' : '2col'); } catch (_) {}
    settle();
  }
  function applyOr(vert) {
    pa.classList.toggle('layout-vertical', vert);
    setPressed(swOr, vert);
    // 图标固定为「上下两栏」符号，不随状态换成左右
    try { if(innerWidth>=1024)localStorage.setItem('ms_layout_mode', vert ? 'v' : 'h'); } catch (_) {}
    settle();
  }
  let columns='2col', orientation;
  try {
    columns=localStorage.getItem('ms_layout')||columns;
    orientation=localStorage.getItem('ms_layout_mode');
  } catch (_) {}
  applyCols(columns==='3col');
  applyOr(orientation==='v');
  swCols.addEventListener('click', function () {
    applyCols(!this.classList.contains('is-on'));
  });
  swOr.addEventListener('click', function () {
    applyOr(!this.classList.contains('is-on'));
  });
})();


// ── Draggable preview layout (ui-dark v2) ──
(function() {
  var pa = document.getElementById('preview-area');
  if (!pa) return;
  var splitter = document.getElementById('preview-splitter');
  var detP = document.getElementById('preview-detection');
  var swpP = document.getElementById('preview-swapped');
  if (!splitter || !detP || !swpP) return;

  var isDragging = false, grabOffset = 0;
  var twoPanelRatio = 50;
  var centerSnapPx = 5;
  var origP = document.getElementById('preview-original');
  var ratio = 50;
  try { ratio=parseFloat(localStorage.getItem('ms_layout_ratio'))||50; } catch (_) {}

  // Single source of truth for panel sizing — also driven by the top-bar switches.
  // Sizes every visible panel along the current axis and leaves room for the splitters.
  function applyLayout() {
    var vert = pa.classList.contains('layout-vertical') || innerWidth < 1024;
    var twoCol = pa.classList.contains('layout-2col');
    // 三栏时有两条 6px 分隔条（原图|检测 和 检测|合成），双栏时只有一条。
    // 两条分隔条各扣 3px 到相邻面板：原图与检测各让 3，检测与合成各让 3。
    var GAP_EDGE = twoCol ? 0 : 3;
    var GAP_SPLIT = 3;
    var wOrig = twoCol ? 0 : 100 / 3;             // 3-col: Original keeps one third
    var rest = 100 - wOrig;
    var split = twoCol ? twoPanelRatio : ratio;
    var wDet = rest * split / 100, wSwp = rest * (100 - split) / 100;

    function size(p, pct, gap) {
      if (!p || !pct) return;
      var v = 'calc(' + pct.toFixed(3) + '% - ' + gap + 'px)';
      if (vert) { p.style.height = v; p.style.width = ''; }
      else { p.style.width = v; p.style.height = ''; }
    }
    [origP, detP, swpP].forEach(function (p) {
      if (!p) return;
      p.classList.add('drag-set');
      p.style.width = '';
      p.style.height = '';
    });
    size(origP, wOrig, GAP_EDGE);
    size(detP, wDet, GAP_SPLIT);
    size(swpP, wSwp, GAP_SPLIT);
    window.Preview?.syncPlaybackPanel?.();
    try {
      if(innerWidth>=1024)localStorage.setItem('ms_layout_mode', vert ? 'v' : 'h');
      localStorage.setItem('ms_layout_ratio', ratio);
    } catch (_) {}
  }
  window.MSLayoutApply = applyLayout;

  splitter.addEventListener('mousedown', function(e) {
    var _v = pa.classList.contains('layout-vertical') || innerWidth < 1024;
    if (pa.classList.contains('layout-2col')) {
      var handle = splitter.getBoundingClientRect();
      grabOffset = _v ? e.clientY - (handle.top + handle.height / 2)
                      : e.clientX - (handle.left + handle.width / 2);
    }
    e.preventDefault(); e.stopPropagation();
    isDragging = true; splitter.classList.add('dragging');
    document.body.style.cursor = _v ? 'row-resize' : 'col-resize';
    document.body.style.userSelect = 'none';
  });
  document.addEventListener('mousemove', function(e) {
    if (!isDragging) return;
    var rect = pa.getBoundingClientRect();
    var _vert = pa.classList.contains('layout-vertical') || innerWidth < 1024;
    var position = _vert ? e.clientY - rect.top : e.clientX - rect.left;
    var length = _vert ? rect.height : rect.width;
    if (pa.classList.contains('layout-2col')) {
      var style = getComputedStyle(pa);
      var insetStart = parseFloat(_vert ? style.paddingTop : style.paddingLeft);
      var insetEnd = parseFloat(_vert ? style.paddingBottom : style.paddingRight);
      var innerLength = length - insetStart - insetEnd;
      if (innerLength <= 0) return;
      var fromCenter = position - grabOffset - insetStart - innerLength / 2;
      twoPanelRatio = Math.abs(fromCenter) <= centerSnapPx ? 50 :
        Math.max(15, Math.min(85, 50 + fromCenter * 100 / innerLength));
    } else {
      ratio = Math.max(15, Math.min(85, position * 100 / length));
    }
    applyLayout();
  });
  document.addEventListener('mouseup', function() {
    if (!isDragging) return;
    isDragging = false; splitter.classList.remove('dragging');
    document.body.style.cursor = ''; document.body.style.userSelect = '';
  });

  applyLayout();
})();


// ── Preview zoom (ui-dark v3) ──
(function() {
  var slider = document.getElementById('zoom-slider');
  var label = document.getElementById('zoom-label');
  var canvas = document.getElementById('canvas-swapped');
  var zoomIn = document.getElementById('zoom-in');
  var zoomOut = document.getElementById('zoom-out');
  var zoomReset = document.getElementById('zoom-reset');
  var controls = document.getElementById('zoom-controls');
  if (!slider || !canvas) return;

  var zoom = 100;
  function applyZoom(z) {
    zoom = Math.max(100, Math.min(500, z));
    canvas.style.transform = 'scale(' + (zoom / 100) + ')';
    canvas.style.transformOrigin = 'center center';
    if (label) label.textContent = zoom + '%';
    if (slider) slider.value = zoom;
    localStorage.setItem('ms_zoom', zoom);
  }
  // 交换面板有图时显示缩放控制
  var swpPanel = document.getElementById('preview-swapped');
  if (swpPanel) {
    var obs = new MutationObserver(function() {
      var hasImg = canvas.width > 0;
      controls.style.display = hasImg ? 'flex' : 'none';
    });
    obs.observe(canvas, { attributes: true, attributeFilter: ['width'] });
  }

  if (slider) slider.addEventListener('input', function() { applyZoom(parseInt(this.value)); });
  if (zoomIn) zoomIn.addEventListener('click', function() { applyZoom(zoom + 25); });
  if (zoomOut) zoomOut.addEventListener('click', function() { applyZoom(zoom - 25); });
  if (zoomReset) zoomReset.addEventListener('click', function() { applyZoom(100); });
  applyZoom(parseInt(localStorage.getItem('ms_zoom')) || 100);
})();

// ── Synchronized Preview Zoom/Pan (ui-dark v4) ──
(function() {
  var pa = document.getElementById('preview-area');
  if (!pa) return;
  var panels = [].slice.call(pa.querySelectorAll('.preview-panel')).map(function(el) {
    return { el: el, canvas: el.querySelector('canvas') };
  }).filter(function(p) { return p.canvas; });
  if (panels.length === 0) return;

  var pz = { scale: 1, ox: 0, oy: 0 };
  var isPanning = false, panStart = { mx: 0, my: 0, ox: 0, oy: 0 };
  var pctEl = document.getElementById('pz-pct');
  var mm = document.getElementById('pz-minimap');
  var mmThumb = document.getElementById('pz-mini-thumb');
  var mmBox = document.getElementById('pz-mini-box');
  var swp = null;
  for (var k = 0; k < panels.length; k++) if (panels[k].el.id === 'preview-swapped') swp = panels[k];
  if (!swp) swp = panels[panels.length - 1];

  // 小地图使用未变换的画布坐标，蓝框标出预览窗口覆盖的范围。
  var MM_MAX = 120;                     // 缩略图最长边
  var mmThumbKey = null, mmView = null;
  // 画面此刻的真实变换：人脸聚焦时每面板有自己的 _faceT，共享 pz 状态是过期值，
  // 不解析它蓝框就会和实际视野对不上。
  function effT() {
    if (faceMode && swp._faceT) {
      var m = /scale\(([\d.]+)\)\s+translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(swp._faceT);
      if (m) return { s: parseFloat(m[1]), ox: parseFloat(m[2]), oy: parseFloat(m[3]) };
    }
    return { s: pz.scale, ox: pz.ox, oy: pz.oy };
  }
  function mapAxis(size, offset, scale, pan, range) {
    var viewStart = -offset / scale - pan;
    var viewSize = size / scale;
    // 为可达的视窗留出空间，包括适配画面和人脸聚焦时的留白。
    var start = Math.min(0, -offset / scale - range.max, viewStart);
    var end = Math.max(size, -offset / scale - range.min + viewSize, viewStart + viewSize);
    return { start: start, size: end - start, viewStart: viewStart, viewSize: viewSize };
  }
  function updateRegion() {
    if (!mm || !swp || !mmBox || !mmThumb) return;
    var pw = swp.el.clientWidth, ph = swp.el.clientHeight;
    var fit = swp.canvas._fit;
    var tr = effT(), s = tr.s;
    var rng = panRanges(s);
    if (!pw || !ph || !swp.canvas.width || !swp.canvas.height ||
        !fit || fit.w < 4 || fit.h < 4 || !rng.show) {
      mmView = null;
      mm.style.display = 'none';
      return;
    }

    var x = mapAxis(pw, swp.canvas.offsetLeft, s, tr.ox, rng.x);
    var y = mapAxis(ph, swp.canvas.offsetTop, s, tr.oy, rng.y);
    var sc = MM_MAX / Math.max(x.size, y.size);
    var mmW = Math.max(14, Math.round(x.size * sc)), mmH = Math.max(14, Math.round(y.size * sc));
    var sx = mmW / x.size, sy = mmH / y.size;
    mmView = {
      x: x, y: y, sx: sx, sy: sy,
      left: (x.viewStart - x.start) * sx, top: (y.viewStart - y.start) * sy,
      width: x.viewSize * sx, height: y.viewSize * sy
    };
    if (mm.style.display !== 'block') mm.style.display = 'block';
    mm.style.width = mmW + 'px';
    mm.style.height = mmH + 'px';

    var key = [
      swp.canvas._lastImg && swp.canvas._lastImg.src,
      swp.canvas.width, swp.canvas.height, pw, ph, x.start, y.start, x.size, y.size
    ].join('|');
    if (key !== mmThumbKey) {
      mmThumbKey = key;
      try {
        mmThumb.width = mmW; mmThumb.height = mmH;
        var tctx = mmThumb.getContext('2d');
        tctx.clearRect(0, 0, mmW, mmH);
        tctx.drawImage(swp.canvas, -x.start * sx, -y.start * sy, pw * sx, ph * sy);
      } catch (e) { /* 跨域或未初始化时静默 */ }
    }

    mmBox.style.left = mmView.left + 'px';
    mmBox.style.top = mmView.top + 'px';
    mmBox.style.width = mmView.width + 'px';
    mmBox.style.height = mmView.height + 'px';
  }

  function apply() {
    var t = 'scale(' + pz.scale + ') translate(' + pz.ox + 'px,' + pz.oy + 'px)';
    panels.forEach(function(p) {
      // 聚焦人脸模式下每个面板有自己的变换（各自几何独立居中）；
      // 其他情况共享手动缩放/平移状态。
      p.canvas.style.transform = (faceMode && p._faceT) ? p._faceT : t;
      p.canvas.style.transformOrigin = '0 0';
    });
    window.IdentityReview?.drawBoxes();
    pa.classList.toggle('pz-panning', isPanning && pz.scale > 1);
    if (pctEl) pctEl.textContent = Math.round(pz.scale * 100) + '%';
    var focused = hasFaceTransform();
    if (fitBtn) {
      var fitted = !focused && pz.scale === 1 && !pz.ox && !pz.oy;
      fitBtn.classList.toggle('active', fitted);
      fitBtn.setAttribute('aria-pressed', String(fitted));
    }
    window.Preview?.updateMergeOverlayGeometry?.();
    if (faceBtn) {
      faceBtn.classList.toggle('active', focused);
      faceBtn.setAttribute('aria-pressed', String(focused));
    }
    updateRegion();
  }

  function zoomAt(factor, cx, cy) {
    var oldS = pz.scale;
    var newS = Math.max(1, Math.min(8, oldS * factor));
    if (newS === oldS) return;
    clearFaceT();                          // 手动缩放接管，退出本帧的人脸聚焦构图
    var ratio = newS / oldS;
    pz.ox = cx - (cx - pz.ox) * ratio;
    pz.oy = cy - (cy - pz.oy) * ratio;
    pz.scale = newS;
    if (newS === 1 && window.Preview && typeof Preview.refit === 'function') Preview.refit();
    clampPan();
    apply();
  }

  // Auto-fit (re-drawing the canvases at the panel's current size) is allowed only while
  // the view is NOT zoomed in. Once zoomed the framed view is kept until the user hits FIT.
  function refitIfFit() {
    if (pz.scale > 1 && !faceMode) return;      // zoomed manual view is kept as-is
    if (window.Preview && typeof Preview.refit === 'function') Preview.refit();
    if (faceMode) maybeApplyFaceFocus();        // face mode re-centres for the new panel size
  }

  // Pan between the two edge alignments on each axis.
  function panRanges(s) {
    var out = { x: { min: 0, max: 0 }, y: { min: 0, max: 0 }, show: false };
    if (!swp || !swp.canvas._fit) return out;
    var fit = swp.canvas._fit;
    var pw = swp.el.clientWidth, ph = swp.el.clientHeight;
    var ex = swp.canvas.offsetLeft, ey = swp.canvas.offsetTop;
    if (faceMode) {
      // 人脸聚焦模式：以"人脸居中"为先，允许画面外留白，
      // 但至少保证 20% 的窗口仍被画面覆盖（不会把画面推出视野）
      var W = pw / s, H = ph / s;
      var loX = fit.x - 0.8 * W, hiX = fit.x + fit.w - 0.2 * W;
      var loY = fit.y - 0.8 * H, hiY = fit.y + fit.h - 0.2 * H;
      out.x = { min: -(hiX + ex / s), max: -(loX + ex / s) };
      out.y = { min: -(hiY + ey / s), max: -(loY + ey / s) };
      out.show = (out.x.max - out.x.min > 1) || (out.y.max - out.y.min > 1);
      return out;
    }
    var aX = -(fit.x + ex / s), bX = (pw - ex) / s - fit.x - fit.w;
    var aY = -(fit.y + ey / s), bY = (ph - ey) / s - fit.y - fit.h;
    out.x = { min: Math.min(aX, bX), max: Math.max(aX, bX) };
    out.y = { min: Math.min(aY, bY), max: Math.max(aY, bY) };
    out.show = (out.x.max - out.x.min > 1) || (out.y.max - out.y.min > 1);
    return out;
  }

  function clampPan() {
    if (!swp || !swp.canvas._fit) return;
    var r = panRanges(pz.scale);
    pz.ox = Math.min(r.x.max, Math.max(r.x.min, pz.ox));
    pz.oy = Math.min(r.y.max, Math.max(r.y.min, pz.oy));
  }

  function reset() {
    // FIT = manual re-enable of auto-fit (the panel may have changed size while zoomed)
    // and it leaves 聚焦人脸 mode (the two are alternative display modes)
    if (window.Preview && typeof Preview.refit === 'function') Preview.refit();
    pz.scale = 1; pz.ox = 0; pz.oy = 0;
    setFaceMode(false);
    apply();
  }

  panels.forEach(function(p) {
    p.el.addEventListener('wheel', function(e) {
      e.preventDefault();
      var rect = p.el.getBoundingClientRect();
      var cx = (e.clientX - rect.left) / pz.scale;
      var cy = (e.clientY - rect.top) / pz.scale;
      // 指数平滑缩放：随 deltaY 连续变化（滚轮一格约 ±10%，触控板小增量细步进），
      // 替代原来一格固定 15% 的猛跳。行模式（Firefox）按 ~33px/行 折算。
      var dy = e.deltaY * (e.deltaMode === 1 ? 33 : 1);
      zoomAt(Math.exp(-dy * 0.001), cx, cy);
    }, { passive: false });
    p.el.addEventListener('mousedown', function(e) {
      if (e.button !== 0 || pz.scale <= 1) return;
      e.preventDefault(); isPanning = true;
      clearFaceT();                        // 手动拖动接管
      panStart = { mx: e.clientX, my: e.clientY, ox: pz.ox, oy: pz.oy };
      pa.classList.add('pz-panning');
    });
    p.el.addEventListener('dblclick', function(e) { e.preventDefault(); reset(); });
    p.canvas.addEventListener('contextmenu', function(e) { e.preventDefault(); });
  });

  document.addEventListener('mousemove', function(e) {
    if (!isPanning) return;
    pz.ox = panStart.ox + (e.clientX - panStart.mx) / pz.scale;
    pz.oy = panStart.oy + (e.clientY - panStart.my) / pz.scale;
    clampPan(); apply();
  });
  document.addEventListener('mouseup', function() { isPanning = false; });

  // 拖动蓝框移动视窗，画布平移量取反；点框外直接定位到该处。
  if (mm) {
    var mmDrag = null;
    mm.addEventListener('mousedown', function(e) {
      if (!mmView || e.button !== 0) return;
      e.preventDefault(); e.stopPropagation();
      var view = mmView, tr = effT();
      var rect = mm.getBoundingClientRect();
      var x = e.clientX - rect.left - mm.clientLeft;
      var y = e.clientY - rect.top - mm.clientTop;
      var insideBox = x >= view.left && x <= view.left + view.width &&
                      y >= view.top && y <= view.top + view.height;
      clearFaceT();
      pz.scale = tr.s; pz.ox = tr.ox; pz.oy = tr.oy;
      if (!insideBox) {
        var sourceX = view.x.start + x / view.sx;
        var sourceY = view.y.start + y / view.sy;
        pz.ox = view.x.viewSize / 2 - swp.canvas.offsetLeft / tr.s - sourceX;
        pz.oy = view.y.viewSize / 2 - swp.canvas.offsetTop / tr.s - sourceY;
        clampPan(); apply();
      }
      mmDrag = { mx: e.clientX, my: e.clientY, ox: pz.ox, oy: pz.oy, sx: view.sx, sy: view.sy };
    });
    document.addEventListener('mousemove', function(e) {
      if (!mmDrag) return;
      pz.ox = mmDrag.ox - (e.clientX - mmDrag.mx) / mmDrag.sx;
      pz.oy = mmDrag.oy - (e.clientY - mmDrag.my) / mmDrag.sy;
      clampPan(); apply();
    });
    document.addEventListener('mouseup', function() { mmDrag = null; });
    var rzT = null;
    if (window.ResizeObserver) {
      var onPanelResize = function() {
        updateRegion();
        if (rzT) clearTimeout(rzT);
        rzT = setTimeout(function() { refitIfFit(); clampPan(); apply(); }, 120);
      };
      panels.forEach(function(p) { new ResizeObserver(onPanelResize).observe(p.el); });
    }
    if (window.MutationObserver && swp) {
      new MutationObserver(function() { updateRegion(); })
        .observe(swp.canvas, { attributes: true, attributeFilter: ['width', 'height', 'style'] });
    }
    // 画布重绘（新帧图/_drawImage）后 _fit 会变：聚焦需重算。
    // 用签名对比防止与 apply() 的 style 写入形成回环。
    var _lastFitSig = null;
    function fitSig() {
      return panels.map(function (p) {
        var f = p.canvas._fit;
        return f ? (p.canvas.width + 'x' + p.canvas.height + ':' +
                    [f.x, f.y, f.w, f.h].join(',')) : '0';
      }).join('|');
    }
    window.MSFaceFocusNoteFit = function () {
      var sig = fitSig();
      if (sig === _lastFitSig) return;
      _lastFitSig = sig;
      if (faceMode && focusFrame) focusWhenCanvasReady();
    };
    if (window.MutationObserver) {
      panels.forEach(function (p) {
        new MutationObserver(function () {
          if (window.MSFaceFocusNoteFit) window.MSFaceFocusNoteFit();
        }).observe(p.canvas, { attributes: true, attributeFilter: ['width', 'height'] });
      });
    }
  }

  // ── 聚焦人脸模式：主脸居中并逐帧跟随，放大倍率受预览分辨率限制 ──
  // 后端从 2026-10-09 起在每张脸里附带 align_rect（whole-face 对齐框，帧像素坐标，
  // = 换脸实际覆盖的区域）。实测 200 个样本：对齐框是检测框的 ~2.05x 宽 / ~1.42x 高。
  // 旧逻辑按检测框取 80% 缩放，实际换脸区域被放大到约 1.6x 卡片 → "脸大到显示不下"。
  // 优先以对齐框为构图依据，受限边最多占面板约 80%。
  // 旧代码只有一套 ox/oy 被三个尺寸不同的面板共享（swap 面板居中 → detection/original
  // 面板中心被甩出 300px+）。现在每个面板按自身几何独立居中，存在 p._faceT；
  // 手动缩放/拖动/小地图接管时清除，下一帧 analyze 自动恢复聚焦。
  var FACE_FILL = 0.8;                                   // 对齐框占卡片受限边的比例
  // 默认强制开启（用户指定 2026-10-09）：不记忆“关闭”状态，每次打开页面都自动聚焦。
  // FACE 按钮仍可临时关闭看全幅，但刷新/重开页面后恢复默认开启。
  var faceMode = true;
  var focusFrame = null, focusRequest = null;
  var faceBtn = document.getElementById('pz-face');

  function hasFaceTransform() {
    return faceMode && panels.some(function (p) {
      return p.el.clientWidth > 0 && p.el.clientHeight > 0 && p._faceT;
    });
  }

  function clearFaceT() {
    panels.forEach(function (p) { p._faceT = null; });
  }

  // 找主脸（面积最大）的聚焦目标框：优先 align_rect（DFL 检测链），否则回退
  // 序列预览管线的 rect（[l,t,r,b] 帧像素），最后才是 x/y/w/h 检测框
  function faceFocusBox(f) {
    var a = f && f.align_rect && f.align_rect.length === 4 ? f.align_rect
          : f && f.rect && f.rect.length === 4 ? f.rect : null;
    if (a) {
      var aw = a[2] - a[0], ah = a[3] - a[1];
      if (aw > 8 && ah > 8) return { x: a[0], y: a[1], w: aw, h: ah };
    }
    return f && f.w > 4 && f.h > 4 ? { x: f.x, y: f.y, w: f.w, h: f.h } : null;
  }

  function maybeApplyFaceFocus() {
    if (!faceMode) return false;
    var list = (focusFrame?.faces || []).map(faceFocusBox).filter(function (b) { return b; });
    if (!list.length || !focusFrame?.size) {    // 无人脸或缺帧尺寸 → 回到整幅
      pz.scale = 1; pz.ox = 0; pz.oy = 0; clearFaceT(); clampPan(); apply();
      return false;
    }
    var fw = focusFrame.size[0], fh = focusFrame.size[1];
    if (!fw || !fh) return false;
    var best = list[0];                       // 面积最大的脸 = 主脸
    for (var i = 1; i < list.length; i++) {
      if (list[i].w * list[i].h > best.w * best.h) best = list[i];
    }
    var target = 8;
    var visible = panels.map(function (p) {
      var fit = p.canvas._fit;
      var pw = p.el.clientWidth, ph = p.el.clientHeight;
      if (!fit?.w || !fit.h || !pw || !ph) {
        p._faceT = null;
        return null;
      }
      var img = p.canvas._lastImg;
      var iw = img?.naturalWidth || img?.width || fw;
      var ih = img?.naturalHeight || img?.height || fh;
      // 序列预览可能在图内加黑边；人脸坐标对应的是黑边内的源画面。
      var fitScale = Math.min(iw / fw, ih / fh);
      var imageW = Math.round(fw * fitScale), imageH = Math.round(fh * fitScale);
      var sx = fit.w / iw, sy = fit.h / ih;
      var kx = imageW * sx / fw, ky = imageH * sy / fh;
      var fcx = fit.x + Math.floor((iw - imageW) / 2) * sx + (best.x + best.w / 2) * kx;
      var fcy = fit.y + Math.floor((ih - imageH) / 2) * sy + (best.y + best.h / 2) * ky;
      var fillLimit = FACE_FILL * Math.min(pw / (best.w * kx), ph / (best.h * ky));
      // 对比窗口共用倍率。用界面的 CSS 像素计算上限，保持不同屏幕缩放设置下的构图。
      var pixelLimit = Math.min(1 / (Math.max(1, fitScale) * sx), 1 / (Math.max(1, fitScale) * sy));
      target = Math.min(target, fillLimit, pixelLimit);
      return { panel: p, fit: fit, width: pw, height: ph, fcx: fcx, fcy: fcy };
    }).filter(Boolean);
    if (!visible.length) return false;
    target = Math.max(1, target);
    visible.forEach(function (view) {
      var p = view.panel, fit = view.fit;
      var W = view.width / target, H = view.height / target;
      var tx = W / 2 - view.fcx, ty = H / 2 - view.fcy;
      // 20% 覆盖保护（与 panRanges 的 faceMode 分支同公式）
      var ex = p.canvas.offsetLeft / target, ey = p.canvas.offsetTop / target;
      var loX = fit.x - 0.8 * W, hiX = fit.x + fit.w - 0.2 * W;
      var loY = fit.y - 0.8 * H, hiY = fit.y + fit.h - 0.2 * H;
      tx = Math.min(-(loX + ex), Math.max(-(hiX + ex), tx));
      ty = Math.min(-(loY + ey), Math.max(-(hiY + ey), ty));
      p._faceT = 'scale(' + target + ') translate(' + tx + 'px,' + ty + 'px)';
      if (p === swp) {                        // 主面板状态同步给小地图/HUD/手动缩放
        pz.scale = target; pz.ox = tx; pz.oy = ty;
      }
    });
    clampPan();                               // 已按同公式预算过，此处通常为空操作
    apply();
    return true;
  }

  function setFaceMode(on) {
    faceMode = !!on;
    try { localStorage.setItem('ms_face_focus', faceMode ? 'on' : 'off'); } catch (e) {}  // 仅诊断用，加载时不再读取
    if (!faceMode) {                         // 关闭聚焦：回到整幅适配
      clearFaceT();
      pz.scale = 1; pz.ox = 0; pz.oy = 0;
      if (window.Preview && typeof Preview.refit === 'function') Preview.refit();
      clampPan(); apply();
      return;
    }
    focusWhenCanvasReady();
  }

  window.MSFaceFocus = {
    setFrame: function (frame) {
      focusFrame = frame;
      if (faceMode) focusWhenCanvasReady();
    },
    enabled: function () { return faceMode; },
    apply: maybeApplyFaceFocus,
    applyAsync: focusWhenCanvasReady,
    info: function () { return { faces: focusFrame?.faces, frameSize: focusFrame?.size, mode: faceMode }; }
  };
  if (faceBtn) faceBtn.addEventListener('click', async function () {
    var app = window.App;
    if (app?._playInterval && app.state.playbackMode === 'source') {
      app.stopPlayback();
      if (!await app.loadFrame(app.state.currentFrame)) return;
    } else if (hasFaceTransform()) {
      setFaceMode(false);
      return;
    }
    var frame = focusFrame;
    function isCurrent() {
      return frame && frame === focusFrame && app?.state.videoPath === frame.path &&
             app._frameGen === frame.generation;
    }
    if (!isCurrent()) return;
    setFaceMode(true);
    if (frame.faces !== null) {
      if (!frame.faces.some(faceFocusBox)) app.setStatus('当前帧未检测到可聚焦的人脸', 'live');
      return;
    }
    var project = window.WorkspaceProject;
    if (!project?.active() || focusRequest === frame) return;
    focusRequest = frame;
    faceBtn.setAttribute('aria-busy', 'true');
    app.setStatus('正在定位当前帧的人脸…', 'busy');
    try {
      // 只读取现有预览接口返回的坐标，保留已经画好的原片或合成结果。
      var result = await project.preview(frame.sequenceFrame, true);
      if (!isCurrent() || !faceMode) return;
      frame.faces = result.faces || [];
      focusWhenCanvasReady();
      app.setStatus(frame.faces.some(faceFocusBox) ? '已聚焦当前帧人脸' : '当前帧未检测到可聚焦的人脸', 'live');
    } catch (error) {
      if (isCurrent() && faceMode) app.setStatus('人脸聚焦失败 · ' + error.message, 'error');
    } finally {
      if (focusRequest === frame) {
        focusRequest = null;
        faceBtn.removeAttribute('aria-busy');
      }
    }
  });

  var fitBtn = document.getElementById('pz-fit');
  var zin = document.getElementById('pz-zin');
  var zout = document.getElementById('pz-zout');
  if (fitBtn) fitBtn.addEventListener('click', reset);
  if (zin) zin.addEventListener('click', function() { zoomAt(1.25, pa.clientWidth / 2, pa.clientHeight / 2); });
  if (zout) zout.addEventListener('click', function() { zoomAt(1 / 1.25, pa.clientWidth / 2, pa.clientHeight / 2); });
  setFaceMode(faceMode);                     // 默认开启
  // 首帧场景：analyze 返回时 swapped 画布可能还未绘制（无 _fit），此时聚焦不生效；
  // 画布就绪后由 MutationObserver 触发 updateRegion，但没人重算聚焦。
  // 轮询到 _fit 就绪即补算一次聚焦（也会等 faces 数据到位）。
  var ffTick = 0;
  function focusWhenCanvasReady() {
    if (!faceMode) return;
    if (!focusFrame?.size) return;
    ffTick = 0;                                // 外部入口重置放弃计数
    pollCanvasReady();
  }
  function pollCanvasReady() {
    if (!faceMode) return;
    // 只等可见面板（双栏布局下 Original 隐藏，clientWidth=0，永远不会有 _fit）
    var vis = panels.filter(function (p) { return p.el.clientWidth > 0 && p.el.clientHeight > 0; });
    if (!vis.length) return;
    var ready = vis.every(function (p) { return p.canvas._fit; });
    if (ready) { ffTick = 0; maybeApplyFaceFocus(); return; }
    if (++ffTick > 200) return;               // ~10s 后放弃
    setTimeout(pollCanvasReady, 50);
  }
  window.MSFaceFocus.applyAsync = focusWhenCanvasReady;
  window.MSZoomApply = function() { refitIfFit(); clampPan(); apply(); };
})();

// ── Timeline track collapse toggle (ui-dark v5) ──
(function() {
  var btn = document.getElementById('tl-collapse');
  if (!btn) return;
  var tracks = ['track--faces', 'track--angle'];
  var saved = localStorage.getItem('ms_tracks') || 'expanded';
  function apply(v) {
    tracks.forEach(function(t) {
      var el = document.querySelector('.' + t);
      if (el) el.classList.toggle('tl-collapsed', v === 'collapsed');
    });
    btn.setAttribute('aria-expanded', v === 'expanded' ? 'true' : 'false');
    localStorage.setItem('ms_tracks', v);
  }
  apply(saved);
  btn.addEventListener('click', function() {
    var cur = localStorage.getItem('ms_tracks') || 'expanded';
    apply(cur === 'collapsed' ? 'expanded' : 'collapsed');
  });
})();
// ============================================================================
// 设计基座 v2 追加块（assets/ui-kit.css 配套）
//   1) 状态栏统一写法  2) 滑块视觉 + 数值框上下拖动调参  3) 检查器页签
// ============================================================================
(function () {
  'use strict';
  var App = window.App;
  if (!App) return;

  // 状态栏：文案陈述事实，颜色由 data-state 决定
  App.setStatus = function (text, state) {
    var el = document.getElementById('status-indicator');
    if (!el) return;
    if (App._statusTimer) { clearTimeout(App._statusTimer); App._statusTimer = null; }
    el.textContent = text || '';
    if (state) el.setAttribute('data-state', state);
    el.hidden = !text;
    if (!text) return;
    // 错误多留一会儿，让眼睛来得及；live 只是过程提示，短一些
    var ttl = state === 'error' ? 6000 : 2400;
    App._statusTimer = setTimeout(function () { el.hidden = true; App._statusTimer = null; }, ttl);
  };

  // 把数值同步到滑轨：填充宽度与滑块位置。双极参数以 0 为原点。
  App._applySliderVisual = function (slider, val) {
    if (!slider) return;
    var min = parseFloat(slider.dataset.min || '0');
    var max = parseFloat(slider.dataset.max || '100');
    var range = max - min;
    if (!(range > 0)) return;
    var thumbPct = Math.max(0, Math.min(100, ((val - min) / range) * 100));
    var thumb = slider.querySelector('.param-slider__thumb');
    if (thumb) thumb.style.left = thumbPct + '%';
    var fill = slider.querySelector('.param-slider__fill');
    if (!fill) return;
    if (slider.dataset.bipolar === '1') {
      var zeroPct = ((0 - min) / range) * 100;
      if (thumbPct >= zeroPct) {
        fill.className = 'param-slider__fill param-slider__fill--pos';
        fill.style.left = zeroPct + '%';
        fill.style.right = '';
        fill.style.width = (thumbPct - zeroPct) + '%';
      } else {
        fill.className = 'param-slider__fill param-slider__fill--neg';
        fill.style.right = (100 - zeroPct) + '%';
        fill.style.left = '';
        fill.style.width = (zeroPct - thumbPct) + '%';
      }
    } else {
      fill.className = 'param-slider__fill';
      fill.style.left = '0';
      fill.style.right = '';
      fill.style.width = thumbPct + '%';
    }
  };

  App._sliderValue = function (slider) {
    var inp = slider.querySelector('.param-slider__input');
    var v = inp ? parseFloat(inp.value) : NaN;
    return isNaN(v) ? 0 : v;
  };

  function clampTo(slider, v) {
    var min = parseFloat(slider.dataset.min || '0');
    var max = parseFloat(slider.dataset.max || '100');
    return Math.max(min, Math.min(max, v));
  }

  // 写进 config（face_margin 在 config 里是 0.0–2.0，界面是 0–200）
  App._applyParam = function (slider, val) {
    var param = slider.dataset.param;
    if (!param) return;
    var inp = slider.querySelector('.param-slider__input');
    if (inp) inp.value = Math.round(val);
    App._applySliderVisual(slider, val);
    App.state.config[param] = param === 'face_margin' ? val / 100 : Math.round(val);
    // 偏离默认值时，左侧复位按钮常驻显示
    var def = parseFloat(slider.dataset.default || '0');
    slider.classList.toggle('is-dirty', Math.round(val) !== Math.round(def));
  };

  // 数值框左侧复位：回到 data-default
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('.field__reset');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    var box = btn.closest('.field--num.param-slider');
    if (!box) return;
    App._applyParam(box, parseFloat(box.dataset.default || '0'));
    App._commitParam(box);
  });

  App._commitParam = function (slider) {
    var param = slider.dataset.param;
    if (!param) return;
    if (param === 'face_margin') App.loadFrame(App.state.currentFrame);
    else App.remergeFrame(App.state.currentFrame);
  };

  // 覆盖旧实现：pointer 事件 + 上下拖动调参
  App.initSliders = function () {
    // —— 点击 / 拖动滑轨 ——
    document.addEventListener('pointerdown', function (e) {
      if (e.target.matches('input')) return;
      var track = e.target.closest('.param-slider__track');
      if (!track) return;
      var slider = track.closest('.param-slider');
      if (!slider) return;
      var min = parseFloat(slider.dataset.min || '0');
      var max = parseFloat(slider.dataset.max || '100');
      function paint(clientX) {
        var r = track.getBoundingClientRect();
        var pct = Math.max(0, Math.min(1, (clientX - r.left) / r.width));
        var val = clampTo(slider, min + pct * (max - min));
        var inp = slider.querySelector('.param-slider__input');
        if (inp) inp.value = Math.round(val);
        App._applySliderVisual(slider, val);
      }
      paint(e.clientX);
      try { track.setPointerCapture(e.pointerId); } catch (err) {}
      function onMove(ev) { paint(ev.clientX); }
      function onUp() {
        track.removeEventListener('pointermove', onMove);
        track.removeEventListener('pointerup', onUp);
        track.removeEventListener('pointercancel', onUp);
        App._applyParam(slider, App._sliderValue(slider));
        App._commitParam(slider);
      }
      track.addEventListener('pointermove', onMove);
      track.addEventListener('pointerup', onUp);
      track.addEventListener('pointercancel', onUp);
    });

    // —— 数值框：打字提交 ——
    document.addEventListener('change', function (e) {
      var inp = e.target.closest('.param-slider__input');
      if (!inp) return;
      var slider = inp.closest('.param-slider');
      if (!slider) return;
      var val = clampTo(slider, parseFloat(inp.value) || 0);
      App._applyParam(slider, val);
      App._commitParam(slider);
    });

    // —— 数值框：上下拖动微调 ——
    // 2px 一档；Shift 十倍；Alt 十分之一；Esc 回滚；松手才真正重绘
    document.addEventListener('pointerdown', function (e) {
      var inp = e.target.closest('.param-slider__input');
      if (!inp || e.button !== 0) return;
      var slider = inp.closest('.param-slider');
      if (!slider) return;
      var startY = e.clientY;
      var startVal = App._sliderValue(slider);
      var step = parseFloat(slider.dataset.step || '1');
      var active = false;
      var live = startVal;

      function onMove(ev) {
        var dy = ev.clientY - startY;
        if (!active) {
          if (Math.abs(dy) < 3) return;
          active = true;
          inp.blur();
          document.body.style.cursor = 'ns-resize';
          document.body.style.userSelect = 'none';
        }
        var mult = ev.shiftKey ? 10 : (ev.altKey ? 0.1 : 1);
        live = clampTo(slider, startVal + Math.round(-dy / 2) * step * mult);
        inp.value = Math.round(live);
        App._applySliderVisual(slider, live);
      }
      function finish(commit) {
        document.removeEventListener('pointermove', onMove);
        document.removeEventListener('pointerup', onUp);
        document.removeEventListener('pointercancel', onUp);
        document.removeEventListener('keydown', onKey, true);
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        if (!active) return;
        if (commit) {
          App._applyParam(slider, live);
          App._commitParam(slider);
        } else {
          inp.value = Math.round(startVal);
          App._applySliderVisual(slider, startVal);
        }
      }
      function onUp() { finish(true); }
      function onKey(ev) {
        if (ev.key === 'Escape') { ev.stopPropagation(); finish(false); }
      }
      document.addEventListener('pointermove', onMove);
      document.addEventListener('pointerup', onUp);
      document.addEventListener('pointercancel', onUp);
      document.addEventListener('keydown', onKey, true);
    });

    // —— 数值框：方向键微调 ——
    document.addEventListener('keydown', function (e) {
      var inp = e.target.closest('.param-slider__input');
      if (!inp) return;
      if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
      e.preventDefault();
      var slider = inp.closest('.param-slider');
      if (!slider) return;
      var step = parseFloat(slider.dataset.step || '1');
      var mult = e.shiftKey ? 10 : (e.altKey ? 0.1 : 1);
      var val = clampTo(slider, App._sliderValue(slider) + (e.key === 'ArrowUp' ? 1 : -1) * step * mult);
      App._applyParam(slider, val);
      clearTimeout(inp._commitTimer);
      inp._commitTimer = setTimeout(function () { App._commitParam(slider); }, 120);
    });

    // 初始视觉同步
    document.querySelectorAll('.param-slider').forEach(function (sl) {
      App._applySliderVisual(sl, App._sliderValue(sl));
    });
  };
})();

// ============================================================================
// 检查器页签：只切可见性，不销毁 DOM（切回时状态还在）
// ============================================================================
(function () {
  'use strict';
  var tabs = document.querySelector('#insp-tabs .seg');
  if (!tabs) return;

  function show(id = 'insp-merge') {
    if(id!=='insp-review')window.IdentityReview?.leave();
    // insp-review 不再是独立页签：它是人物页内的一个状态（清单 ↔ 复核详情）。
    var review=document.getElementById('insp-review'),faceMain=document.getElementById('insp-face-main');
    if(review&&faceMain){var inReview=id==='insp-review';review.hidden=!inReview;faceMain.hidden=inReview;}
    var tab=id==='insp-review'?'insp-face':id;
    var inspectorToggle=document.getElementById('inspector-toggle');if(inspectorToggle)inspectorToggle.textContent='参数';
    tabs.querySelectorAll('.seg__item').forEach(function (b) {
      b.setAttribute('aria-selected', b.dataset.pane === tab ? 'true' : 'false');
      b.classList.toggle('is-on', b.dataset.pane === tab);
    });
    document.querySelectorAll('#params-panel .insp-pane').forEach(function (p) {
      p.inert = p.id !== tab;
      if (p.id === tab) p.removeAttribute('hidden');
      else p.setAttribute('hidden', '');
    });
  }

  tabs.addEventListener('click', function (e) {
    var b = e.target.closest('.seg__item');
    if(b&&b.dataset.pane){show(b.dataset.pane);if(innerWidth<=700&&e.isTrusted){document.getElementById('app').classList.add('inspector-open');document.getElementById('inspector-toggle').setAttribute('aria-expanded','true');}}
  });
  tabs.addEventListener('keydown',function(e){if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;const buttons=Array.from(tabs.querySelectorAll('[data-pane]')),index=buttons.indexOf(e.target);if(index<0)return;e.preventDefault();const at=e.key==='Home'?0:e.key==='End'?buttons.length-1:(index+(e.key==='ArrowLeft'?-1:1)+buttons.length)%buttons.length;show(buttons[at].dataset.pane);buttons[at].focus();});

  App.showInspector=show;
  show();
})();


// ============================================================================
// 左栏分区折叠（改版后分区标题是 .kicker，旧选择器已不适用）
// ============================================================================
(function () {
  'use strict';
  document.querySelectorAll('#sidebar .kicker').forEach(function (k) {
    k.addEventListener('click', function () { this.classList.toggle('is-collapsed'); });
    k.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); this.classList.toggle('is-collapsed'); }
    });
  });
})();


// ============================================================================
// 侧栏工作区名（只显示最后一级目录，完整路径进 title）
// ============================================================================
(function () {
  'use strict';
  window.App = window.App || {};
  window.App._setWorkspaceName = function (path) {
    var el = document.getElementById('workspace-name');
    if (!el) return;
    var p = String(path || '');
    var parts = p.replace(/\\/g, '/').split('/').filter(Boolean);
    el.dataset.workspace = p;
    if(window.App.refreshSidebarModel)window.App.refreshSidebarModel();
  };
})();

(function(){
  var app=document.getElementById('app');
  var button=document.getElementById('inspector-toggle');
  if(button)button.addEventListener('click',function(){var open=app.classList.toggle('inspector-open');button.setAttribute('aria-expanded',String(open));});

  var workspace=document.getElementById('workspace-name');
  if(workspace)new MutationObserver(function(){app.classList.toggle('has-workspace',!!workspace.dataset.workspace||!!App.state.videoPath);App.refreshEmptyChrome();}).observe(workspace,{attributes:true,attributeFilter:['data-workspace'],childList:true,subtree:true});
  var upload=document.getElementById('empty-import-video');
  if(upload)upload.addEventListener('click',function(){App.openFromClipboard();});
})();

(function(){
  function adapt(){
    if(window.MSLayoutApply)window.MSLayoutApply();
    var button=document.getElementById('sw-orient');var area=document.getElementById('preview-area');
    if(button&&area){var auto=innerWidth<1024;button.disabled=auto;button.setAttribute('aria-pressed',String(auto||area.classList.contains('layout-vertical')));button.title=auto?'窄窗口自动使用上下布局':'上下两栏';}
  }
  window.addEventListener('resize',adapt);adapt();
})();
