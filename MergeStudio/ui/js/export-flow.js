(function () {
  'use strict';

  window.ExportFlow = {
    state: { currentStep: 0, jobId: 'default' },

    init: function () {
      this._createLayers();
      this._bindEvents();
      // Set initial state: main page visible, all overlays hidden
      Object.values(this.layers).forEach(function (el) {
        if (el) { el.classList.remove('step-0','step-1','step-2','step-3'); if(el.classList.contains('export-layer')){el.inert=true;el.setAttribute('aria-hidden','true');} }
      });
      if (this.layers.main && this.layers.main.id === 'layer-main') {
        this.layers.main.classList.add('step-0');
      }
      var self = this;
      setTimeout(function () { self._checkRunningOnLoad(); }, 1500);  // U2
    },

    _createLayers: function () {
      this.layers = {
        main: document.getElementById('layer-main') || document.getElementById('app'),
        settings: document.getElementById('layer-settings'),
        progress: document.getElementById('layer-progress'),
      };
      this.exportBar = document.getElementById('fixed-export');
      if(this.exportBar)this.layers.settings.querySelector('.export-card').appendChild(this.exportBar);
    },

    _bindEvents: function () {
      var self = this;
      var btn = document.getElementById('btn-export');
      if (btn) btn.addEventListener('click', function () {
        if(['running','preparing'].includes(self._progressMode)||self._starting){self.advance(3);return;}
        try{CutEditor.exportRanges();}catch(error){CutEditor.reportError(error.message);return;}
        self.openSettings();
      });
      var start = document.getElementById('btn-start-export');
      if (start) start.addEventListener('click', function () { self.startExport(); });
      var cancel = document.getElementById('btn-cancel-export');
      if (cancel) cancel.addEventListener('click', function () { self.cancelExport(); });
      var back2 = document.getElementById('btn-back-settings');
      if (back2) back2.addEventListener('click', function () { self.advance(0); });
      var identities=document.getElementById('btn-export-identities');
      if(identities)identities.onclick=function(){
        self.close();App.renderFaceSection();
        document.querySelector('#insp-tabs [data-pane="insp-face"]').click();
        document.getElementById('app').classList.add('inspector-open');
        document.getElementById('btn-face-return-export').hidden=false;
        document.querySelector('#face-db-list select')?.focus();
      };
      var returnExport=document.getElementById('btn-face-return-export');
      if(returnExport)returnExport.onclick=function(){returnExport.hidden=true;self.openSettings();};
      var scope=document.getElementById('export-scope');if(scope)scope.onchange=function(){self._renderSummary();};
      var mode=document.getElementById('layer-export-mode');if(mode)mode.onchange=function(){document.getElementById('export-storage-options').hidden=this.value!=='chunked';};
      var edit=document.getElementById('btn-export-back');
      if(edit)edit.onclick=function(){
        if(self._progressMode==='failed'){
          self._setProgressActions('idle');
          if(self._needsTarget)document.getElementById('btn-export-identities')?.click();
          else self.openSettings();
        }
        else self.close();
      };
      document.addEventListener('keydown',function(e){
        if(!self.state.currentStep)return;
        var layer=self.state.currentStep===2?self.layers.settings:self.layers.progress;
        if(e.key==='Escape'){e.preventDefault();self.close();}
        if(e.key==='Tab'){
          var controls=Array.from(layer.querySelectorAll('button,input,select,[tabindex="0"]')).filter(n=>!n.disabled&&!n.hidden&&n.getClientRects().length);
          if(!controls.length)return;var first=controls[0],last=controls.at(-1);
          if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}
          else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}
        }
      });
    },

    openSettings: function(){
      var app=window.App,scope=document.getElementById('export-scope');
      if(!app?.state.videoPath){this._showToast('请先打开视频');return;}
      if(window.MergeIdentity)MergeIdentity.sync();
      else if(scope)scope.value=Object.keys(app.state.faceDatabase||{}).length?'selected':'all';
      window.SelectMenu?.syncAll();
      this.advance(2);this._inspection=this._inspectVideo();this._inspection.catch(function(){});
    },

    _inspectVideo: async function(){
      var path=window.App.state.videoPath,status=document.getElementById('export-preflight-status'),button=document.getElementById('btn-start-export');
      if(status)status.textContent='正在核对原视频帧数与剪辑范围…';
      if(button)button.disabled=true;
      try{
        // 网络盘（\NAS）上探测元数据可能长时间无响应：加一道前端兜底，
        // 超时后明确报错，不让状态栏永久停在"正在核对…"。
        var withTimeout=(promise,ms)=>Promise.race([promise,new Promise((_,reject)=>setTimeout(()=>reject(Error('核对超时（素材可能位于网络盘且响应缓慢），请重试或改用本地素材')),ms))]);
        var project=window.WorkspaceProject?.active(),data=await withTimeout(project?WorkspaceProject.inspect():window.API.inspectExport(path),90000);
        if(!project&&path!==window.App.state.videoPath)throw Error('视频已改变，请重新打开导出设置');
        if(!project)CutEditor.reconcileTotal(data.total_frames);
        var label=document.getElementById('frame-total');if(label)label.textContent=window.App.state.totalFrames;
        if(window.Timeline)Timeline.updateZoom(window.App.state.zoom,window.App.state.totalFrames,window.App.state.currentFrame);
        this._media=data;this._renderSummary();
        if(status)status.textContent='已核对 '+data.total_frames.toLocaleString()+' 帧';
        if(button)button.disabled=false;
        return data;
      }catch(error){if(status)status.textContent=error.message;throw error;}
    },

    _renderSummary: function(){
      var cuts=CutEditor.exportRanges(),frames=cuts.reduce((n,s)=>n+s.end-s.start+1,0),originals=cuts.filter(s=>s.mode==='original').reduce((n,s)=>n+s.end-s.start+1,0);
      if(CutEditor.exportCounts)({frames,originals}=CutEditor.exportCounts());
      var summary=document.getElementById('cut-export-summary');
      if(summary)summary.textContent='保留 '+cuts.length+' 段 · '+frames.toLocaleString()+' 帧'+(originals?' · '+originals.toLocaleString()+' 帧跳过换脸':'');
      const label=document.getElementById('export-model-summary'),originalOnly=cuts.every(s=>s.mode==='original');
      const bindings=window.MergeIdentity?.summary(),scope=document.getElementById('export-scope'),mapping=document.getElementById('btn-export-identities');
      if(label)label.textContent=originalOnly?'全部跳过换脸，无需模型':bindings||('当前模型：'+(window.App.state.loadedModel||'未选择'));
      if(scope){scope.disabled=true;scope.hidden=true;}
      if(mapping){mapping.disabled=false;mapping.hidden=false;}
      const people=document.getElementById('export-people-summary');
      if(people)people.textContent=originalOnly?'按编辑结果跳过换脸推理。':'沿用项目人物与片段局部设置；如需修改，请返回编辑。';
      window.SelectMenu?.syncAll();
    },

    advance: function (targetStep) {
      var layers = this.layers;
      Object.keys(layers).forEach(function (key) {
        var el = layers[key];
        if (el) el.classList.remove('step-0', 'step-1', 'step-2', 'step-3');
      });
      if (targetStep >= 0) {
        layers.main.classList.add('step-' + targetStep);
      }
      if (targetStep === 2) {
        layers.settings.classList.add('step-1');
        try{this._renderSummary();}catch(_){}
      }
      if (targetStep === 3) {
        layers.progress.classList.add('step-1');
      }
      if (this.exportBar) this.exportBar.classList.toggle('show', targetStep === 2);
      Object.values(layers).forEach(function(el){if(el && el.classList.contains('export-layer')){var active=el.classList.contains('step-1');el.inert=!active;el.setAttribute('aria-hidden',String(!active));if(active){el.setAttribute('role','dialog');el.setAttribute('aria-modal','true');var focus=el.querySelector(el===layers.progress?'#btn-export-back':'button,input,select');if(focus)focus.focus({preventScroll:true});}}});
      this.state.currentStep = targetStep;
      if(targetStep===2)void this._renderBlockers();
      else this._blockerRender=(this._blockerRender||0)+1;
      if(layers.main)layers.main.inert=targetStep>0;
      if(targetStep===0){var origin=document.getElementById('btn-export');if(origin)origin.focus();}
      window.App.guide?.refresh();
    },

    close: function () {
      this.advance(0);
    },

    _checkRunningOnLoad: function () {
      var self=this;
      if(!window.API?.getExportProgress)return;
      // Restore the task entry without interrupting the editor with a modal.
      window.API.getExportProgress('default').then(function(data){
        if(!data||(!data.running&&!data.job_id))return;
        self.state.jobId=data.job_id||'default';self._consumeProgress(data);
        if(data.running)self._pollProgress();
      }).catch(function(){});
    },

    _showResultBar: function (outputPath, ok) {
      // U4: persistent result line with a reveal button (toast disappears in 3s).
      var old = document.getElementById('export-result-bar');
      if (old && old.parentElement) old.parentElement.removeChild(old);
      var el = document.createElement('div');
      el.id = 'export-result-bar';
      el.className = 'export-result-bar';
      var txt = document.createElement('span');
      txt.className = 'export-result__text';
      txt.textContent = (ok ? '已导出 ' : '导出失败 ') + outputPath;
      el.appendChild(txt);
      (document.querySelector('#layer-progress .card-scroll') || document.body).appendChild(el);
    },

    _showToast: function (msg) {
      var el = document.createElement('div');
      el.textContent = msg;
      el.className = 'toast';
      document.body.appendChild(el);
      requestAnimationFrame(function () { el.setAttribute('data-show', '1'); });
      setTimeout(function () {
        el.removeAttribute('data-show');
        setTimeout(function () { el.remove(); }, 250);
      }, 3000);
    },

    // 缓存帧格式的唯一来源是参数区的「缓存帧格式」下拉（导出弹窗不再重复一份）
    _cacheFormat: function () {
      var sel = document.getElementById('export-format');
      return (sel && sel.value) || 'jpg';
    },

    _prepareIdentity: async function(cuts){
      if(window.MergeIdentity)return MergeIdentity.prepare(cuts);
      if(cuts.every(s=>s.mode==='original'))return {face_db:{},face_model_map:{},default_model:''};
      var app=window.App,models=Object.keys(app.state.selectedModels||{}),db=app.state.faceDatabase||{},scope=document.getElementById('export-scope')?.value||'all';
      var current=app.state.modelKey||app.state.loadedModel||(models.length===1?models[0]:'');
      if(scope==='all'){
        if(!current)throw Error('请先选择一个换脸模型，再开始导出');
        return {face_db:{},face_model_map:{},default_model:current};
      }
      var keys=Object.keys(db),mapping={},references={};
      if(!keys.length)throw Error('请先在人物页确认要替换的人物和参考画面');
      keys.forEach(function(key){
        var name=(app.state.faceModelMap||{})[key]||(models.length===1?models[0]:'');
        if(!name)throw Error('有参考人物尚未分配模型，请在侧栏人物卡片中设置');
        if(app.state.modelKey&&name===app.state.loadedModel)name=app.state.modelKey;
        mapping[key]=name;references[key]=db[key];
      });
      this._setStatusText('正在准备 '+keys.length+' 张人物参考，用于在视频中识别同一个人…');
      var data=await window.API.computeEmbeddings({video_path:app.state.videoPath,face_database:references});
      if(!data?.embeddings||keys.some(key=>!data.embeddings[key]))throw Error('部分人物参考已失效，请返回人物页重新选取参考画面');
      app.state.faceEmbeddings=data.embeddings;app.state.faceClusters=data.clusters||{};
      return {face_db:data.embeddings,face_model_map:mapping,default_model:''};
    },

    _gotoPrimary: function () {
      this.close();
      window.App.updateConfirmPrimary?.();
      const confirm=document.getElementById('confirm-primary-ok');
      const primary=document.getElementById('confirm-primary');
      const fallback=document.getElementById('preview-original');
      if(primary&&!primary.hidden&&confirm?.disabled)
        document.querySelector('#primary-pick-boxes button')?.focus();
      else if(primary&&!primary.hidden&&confirm)confirm.focus();
      else if(fallback){
        fallback.tabIndex=-1;
        fallback.focus();
      }
    },

    _gotoReview: async function (selectFirst) {
      this.close();
      const page=window.CutEditor?.reviewPage;
      await page?.open?.();
      const first=selectFirst && page?.undecided?.()[0];
      if(first)await page.select?.(first.id);
    },

    _collectBlockers: async function () {
      const editor=window.CutEditor, page=editor?.reviewPage, rows=[];
      const cuts=editor?.exportRanges?.();
      const target=window.WorkspaceProject?.hasUnconfirmedTrial?.();
      if(!target&&cuts?.every(cut=>cut.mode==='original'))return rows;
      if(target)
        rows.push({key:'target',text:'还没确认替换主角',label:'去预览确认',action:()=>this._gotoPrimary()});
      const result=await page?.gate?.();
      const blockers=result?.blockers||[];
      const isScan=row=>row.code==='scan_running'||row.code==='scan_absent';
      const scan=blockers.find(isScan);
      if(scan||(!result&&cuts&&editor?.originalScanIncomplete?.(cuts)))
        rows.push({key:'scan',text:scan?.message||'无脸扫描还没有完成',label:'去审阅页',action:()=>this._gotoReview(false)});
      const review=blockers.filter(row=>!isScan(row));
      if(review.length){
        const count=review.reduce((total,row)=>total+(row.count||0),0);
        const text=count?count+' 项待处理':review[0].message||'还有待审片段';
        rows.push({key:'review',text,label:'定位第一项',action:()=>this._gotoReview(true)});
      }
      return rows;
    },

    _renderBlockers: async function () {
      const host=document.getElementById('export-blockers');
      if(!host)return;
      const id=this._blockerRender=(this._blockerRender||0)+1;
      let rows;
      try{rows=await this._collectBlockers();}
      catch(error){rows=[{key:'error',text:error.message||'无法检查导出条件'}];}
      if(id!==this._blockerRender||this.state.currentStep!==2)return;
      host.hidden=false;
      host.replaceChildren(...(rows.length?rows:[{key:'safe',text:'检查通过'}]).map(item=>{
        const row=document.createElement('div'),label=document.createElement('span');
        row.className='export-blocker export-blocker--'+item.key;
        label.textContent=item.text;
        row.appendChild(label);
        if(item.action){
          const button=document.createElement('button');
          button.type='button';button.className='btn';button.textContent=item.label;
          button.onclick=item.action;row.appendChild(button);
        }
        return row;
      }));
    },

    startExport: async function () {
      if(this._starting||this._checkingReview)return;
      var cuts;
      try{window.WorkspaceProject?.capture();cuts=CutEditor.exportRanges();}
      catch(error){var issue=document.getElementById('cut-export-error');if(issue){issue.hidden=false;issue.textContent=error.message;}
        this._setStatusText(error.message);window.App.setStatus(error.message,'error');return;}
      this._checkingReview=true;
      try{
        const blockers=await this._collectBlockers();
        if(blockers.length){await this._renderBlockers();return;}
      }catch(error){this._setStatusText(error.message);window.App.setStatus(error.message,'error');return;}
      finally{this._checkingReview=false;}
      this._needsTarget=false;
      this._starting=true;this._finished=false;var generation=this._prepareGeneration=(this._prepareGeneration||0)+1;
      this._stopPolling();this.advance(3);this._resetProgressUI();
      this._setStatusText('正在核对视频与剪辑范围…');
      const prepare=async(label,operation)=>{
        this._setStatusText(label);
        var phase=document.getElementById('export-progress-estimate');
        if(phase)phase.textContent=label;
        let timer;
        try{
          const result=await Promise.race([
            Promise.resolve().then(operation),
            new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(label+'超时，请检查素材连接后重试')),90000);})
          ]);
          if(generation!==this._prepareGeneration)throw Error('导出准备已取消');
          return result;
        }finally{clearTimeout(timer);}
      };
      try{
        if(window.AutoIdentity&&(AutoIdentity.blockingAll?AutoIdentity.blockingAll():AutoIdentity.blocking()))throw Error('请先完成各素材的自动人物处理，或明确停用自动恢复后导出');
        await prepare('正在核对视频与剪辑范围…',()=>this._inspection||this._inspectVideo());
        cuts=CutEditor.exportRanges();
        var editToken=CutEditor.revisionToken?.();
        var identity=await prepare('正在准备人物参考与模型…',()=>this._prepareIdentity(cuts));
        if(window.MergeIdentity)identity.identity_scope=MergeIdentity.settings().scope;
        if(generation!==this._prepareGeneration)return;
        var app=window.App,api=window.API;
        var sequenceFeatures=CutEditor.exportDocument&&api.getExportFeatures?await prepare('正在检查导出服务…',()=>api.getExportFeatures()):{};
        if(CutEditor.exportDocument&&(!sequenceFeatures.sequence_documents||sequenceFeatures.project_schema<3))throw Error('当前后台尚未加载连续主线导出，请正常重启换脸服务后重试；剪辑已保留');
        var sequenceDocument=CutEditor.exportDocument?await prepare('正在生成导出文档并核对素材…',()=>CutEditor.exportDocument(identity)):null;
        if(sequenceDocument?.peoplePolicyVersion&&cuts.some(s=>s.mode!=='original')&&!(sequenceFeatures.people_policy>=2))throw Error('当前后台尚未加载统一人物规则，请更新换脸服务后导出；项目设置已保留');
        if(sequenceDocument?.automaticIdentity!==false&&sequenceDocument?.assets?.some(a=>a.identityPlan)&&cuts.some(s=>s.mode!=='original')&&!sequenceFeatures.identity_plan)throw Error('当前后台尚未加载自动人物处理，请更新换脸服务后导出；已保存的处理结果保留');
        if(editToken!==CutEditor.revisionToken?.())throw Error('剪辑在准备期间已改变，请重新开始导出');
        if(sequenceDocument?.assets?.length===1){sequenceDocument.angleSegments=app.state.angleSegments||[];sequenceDocument.identityThresholdRanges=window.MergeIdentityFix?.ranges?.()||[];}
        var settings={
          image_format:this._cacheFormat(),encoder:document.getElementById('layer-export-encoder')?.value||'h264_nvenc',
          hwaccel:document.getElementById('layer-export-gpu')?.checked?'auto':'',output_path:document.getElementById('export-path')?.value||'',
          config:app.state.config,video_path:app.state.videoPath,...identity,cut_segments:cuts,
          ...(sequenceDocument?{sequence_document:{...sequenceDocument,config:app.state.config,detector:app.state.detector,landmarker:app.state.landmarker,resScale:app.state.resScale,identityThreshold:window.MergeIdentity?MergeIdentity.settings().threshold:.5}}:{}),
          angle_segments:(app.state.angleSegments||[]).filter(s=>s&&typeof s.start==='number'&&typeof s.end==='number'&&s.angles),
          detector:app.state.detector||'TinyMog',landmarker:app.state.landmarker||'insightface-2d106det',res_scale:app.state.resScale||.5,
          identity_threshold:window.MergeIdentity?MergeIdentity.settings().threshold:.5,
        // 局部放松：只对断裂帧用低阈值（身份修复弹窗应用过才有）
        identity_threshold_ranges:(window.MergeIdentityFix&&window.MergeIdentityFix.ranges)?window.MergeIdentityFix.ranges():[],
          num_workers:parseInt(document.getElementById('export-workers')?.value)||0,
          export_mode:document.getElementById('layer-export-mode')?.value||'full',buffer_dir:document.getElementById('layer-export-buffer')?.value||'',
          free_frac:(parseFloat(document.getElementById('layer-export-freefrac')?.value)||25)/100,max_chunk_gb:parseFloat(document.getElementById('layer-export-maxgb')?.value)||20
        };
        if(!sequenceDocument&&cuts.some(s=>s.mode==='original')){
          var features=api.getExportFeatures?await api.getExportFeatures():{};
          if(!features.original_segments)throw Error('当前换脸服务尚未加载原画片段功能，请重启换脸服务后重试');
        }
        if(generation!==this._prepareGeneration)return;
        this._renderOutput(settings);
        this._setStatusText('正在启动导出…');
        var data=await api.startExport(settings);
        if(generation!==this._prepareGeneration){if(data?.status==='started')await api.cancelExport(data.job_id||'default');return;}
        if(!data||data.status!=='started'){
          var detail=data?.detail||data?.message||'服务未接受导出请求';
          if(/already running/i.test(detail)){
            var existing=await api.getExportProgress(this.state.jobId);
            if(existing?.running){this._setProgressActions('running');this._setStatusText('已有导出任务，已恢复进度显示');this._pollProgress();return;}
          }
          throw Error(detail);
        }
        this.state.jobId=data.job_id||'default';this._outputPath=data.output_path||'';this._pollProgress();
        this._setProgressActions('running');
        var title=document.getElementById('export-progress-title');if(title)title.textContent='正在导出视频';
        var cancel=document.getElementById('btn-cancel-export');if(cancel)cancel.textContent='取消导出';
      }catch(error){
        this._inspection=null;
        if(generation!==this._prepareGeneration)return; // 启动段已取消：丢弃迟到的启动结果/错误
        this._setStatusText('未开始导出：'+error.message);window.App.setStatus(error.message,'error');
        this._setProgressActions('failed');
      }finally{if(generation===this._prepareGeneration)this._starting=false;}
    },

    _stopPolling: function () {
      this._pollGeneration=(this._pollGeneration||0)+1;
      if (this._pollTimer) { clearInterval(this._pollTimer); this._pollTimer = null; }
    },

    _statusEl: function () {
      var el = document.getElementById('export-status-line');
      if (el) return el;
      var host = document.getElementById('layer-progress') || document.body;
      el = document.createElement('div');
      el.id = 'export-status-line';
      el.className = 'export-error';
      host.appendChild(el);
      return el;
    },

    _setStatusText: function (txt) { this._statusEl().textContent = txt || ''; },

    _setProgressActions: function(mode,outputPath){
      this._progressMode=mode;if(outputPath)this._outputPath=outputPath;
      window.CutEditor?.refreshOriginalScanStatus?.();
      var layer=document.getElementById('layer-progress');if(layer)layer.dataset.mode=mode;
      if(mode==='failed'){
        this._renderPrimary({percent:'未能导出',eta:'请处理下方提示后重试',phase:'导出已停止',summary:'尚未生成结果文件',failed:true,stage:this._lastStage||0});
        var title=document.getElementById('export-progress-title');if(title)title.textContent='导出未完成';
        var stage=document.getElementById('export-stage-count');if(stage)stage.textContent='';
        var caption=document.getElementById('export-progress-caption');if(caption)caption.textContent='需要处理';
        if(this._needsTarget){
          if(layer)layer.dataset.mode='needs-target';
          if(title)title.textContent='请先确认替换主角';
          var primary=document.getElementById('export-primary-value');if(primary)primary.textContent='未确认主角';
          var estimate=document.getElementById('export-progress-estimate');if(estimate)estimate.textContent='';
          var phase=document.getElementById('export-current-phase');if(phase)phase.textContent='在「多人物」中给要换的人选择模型，再返回导出。';
          this._setStatusText('');
        }
      }
      var left=document.getElementById('btn-cancel-export'),right=document.getElementById('btn-export-back');
      if(left){left.hidden=false;left.disabled=false;left.classList.toggle('btn--danger',mode==='running'||mode==='preparing');
        left.textContent=mode==='complete'?'打开文件夹':mode==='failed'?'关闭':mode==='preparing'?'取消准备':'取消导出';}
      if(right){right.hidden=false;right.textContent=mode==='complete'?'关闭面板':mode==='failed'?(this._needsTarget?'选择替换主角':'修改设置'):'隐藏面板';}
      var download=document.getElementById('export-download');
      if(download){download.hidden=mode!=='complete';download.href='/api/export/download/'+encodeURIComponent(this.state.jobId);}
      var toolbar=document.getElementById('btn-export');
      if(toolbar){var title=mode==='running'||mode==='preparing'?'查看导出进度':'批量导出';toolbar.title=title;toolbar.setAttribute('aria-label',title);}
    },

    _resetProgressUI: function () {
      this._setStatusText('');this._tracker=new window.ExportProgress.Tracker();
      this._outputPath='';
      var details=document.getElementById('export-stage-details');if(details)details.open=false;
      this._renderOutput();this._renderPrimary({percent:'准备中',eta:'正在准备导出',phase:'准备导出',summary:'准备开始处理',known:false,stage:0});
      var old=document.getElementById('export-result-bar');if(old)old.remove();
      var title=document.getElementById('export-progress-title');if(title)title.textContent='正在导出视频';
      this._setProgressActions('preparing');
      var names = ['抽帧', '检测', '匹配', '合成', '遮罩', '融合', '编码'];
      for (var i = 0; i < names.length; i++) {
        var bar = document.getElementById('progress-bar-' + i);
        if (bar) {bar.style.width = '0%';bar.closest('.progress-stage').dataset.state='pending';}
        var lab = document.getElementById('progress-label-' + i);
        if (lab) {lab.textContent = names[i];var value=lab.parentElement.querySelector('.progress-value');if(value)value.textContent='等待';}
      }
    },

    _offerForceReset: function () {
      var self = this;
      if (document.getElementById('export-force-reset')) return;
      var el = document.createElement('button');
      el.id = 'export-force-reset';
      el.textContent = '强制复位导出状态';
      el.className = 'btn';
      el.addEventListener('click', function () {
        if (window.API && window.API.resetExport) {
          window.API.resetExport().then(function () {
            self._setStatusText('');
            self._showToast('导出状态已复位');self._setProgressActions('idle');
            if (el.parentElement) el.parentElement.removeChild(el);
            self.advance(0);
          });
        }
      });
      (document.getElementById('layer-progress') || document.body).appendChild(el);
    },

    cancelExport: function () {
      if(this._progressMode==='complete'){
        fetch('/api/export/reveal',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:this._outputPath})}).then(r=>r.json()).then(d=>{if(d.status!=='ok')throw Error(d.message);}).catch(()=>this._setStatusText('暂时无法打开文件夹，可使用下载视频或复制下方路径。'));return;
      }
      if(this._progressMode==='failed'){this._setProgressActions('idle');this.close();return;}
      if(this._starting){this._prepareGeneration=(this._prepareGeneration||0)+1;this._starting=false;
        // 启动段取消：UI 立即复位，同时让后端启动段（核帧/逐个加载模型）也停——
        // 不然模型加载白跑几十秒，期间重新点导出会被「导出正在检查」挡住（5515f36 同款）。
        try{window.API.cancelExport('default');}catch(e){}
        this._setProgressActions('idle');this.advance(2);return;}
      // U3: confirm before cancelling - a long export is expensive to redo.
      var stages = ['读取画面', '检测人脸', '识别人物', '换脸', '生成遮罩', '融合画面', '编码视频'];
      var cur = (typeof this._lastStage === 'number') ? this._lastStage : 0;
      var msg = '确定取消导出？已处理的帧会作废，下次导出需从头再来。';
      if (!window.confirm(msg)) { return; }
      var self = this;
      var api = window.API;
      if (!api || !api.cancelExport) { self.close(); return; }
      self._setStatusText('正在取消…');
      api.cancelExport(self.state.jobId).then(function () {
        var n = 0;
        var t = setInterval(function () {
          n++;
          api.getExportProgress(self.state.jobId).then(function (d) {
            if (!d || !d.running) {
              clearInterval(t);
              self._stopPolling();
              self._setStatusText('');
              self._showToast('已取消导出');
              self._setProgressActions('idle');self.advance(0);
            } else if (n > 40) {
              clearInterval(t);
              self._setStatusText('后台任务仍未停下（可点下面按钮强制复位）');
              self._offerForceReset();
            }
          });
        }, 500);
      }).catch(function (e) { self._setStatusText('取消失败：' + e); });
    },

    _renderOutput: function(settings){
      settings=settings||{};
      var source=settings.video_path||window.App?.state.videoPath||'',path=settings.output_path||this._outputPath||source.replace(/(\.[^\\/.]+)?$/, '_result.mp4');
      var name=document.getElementById('export-output-name'),spec=document.getElementById('export-output-specs');
      if(name){name.textContent=path.split(/[\\/]/).pop()||'准备导出';name.title=path;}
      var media=settings.media||this._media||{},video=document.getElementById('video-original');
      var width=media.width||video?.videoWidth,height=media.height||video?.videoHeight;
      var encoder=settings.encoder||document.getElementById('layer-export-encoder')?.value||'';
      var codec=/265|hevc/i.test(encoder)?'HEVC':/av1/i.test(encoder)?'AV1':/264/i.test(encoder)?'H.264':encoder;
      var ext=path.split('.').at(-1)?.toUpperCase();
      if(spec)spec.textContent=[width&&height?width+' × '+height:'',codec,ext].filter(Boolean).join(' · ');
    },

    _renderPrimary: function(view){
      var text={'export-primary-value':view.percent,'export-progress-estimate':view.eta,'export-current-phase':view.phase,
        'export-completed-summary':view.summary,'export-stage-count':view.complete?'阶段 7/7':(view.scope?view.scope+' · ':'')+'阶段 '+(view.stage+1)+'/7',
        'export-progress-caption':view.complete?'导出完成':view.finalizing?'文件尚未就绪':'当前阶段进度'};
      Object.keys(text).forEach(function(id){var el=document.getElementById(id);if(el)el.textContent=text[id];});
      var track=document.getElementById('export-primary-track'),fill=document.getElementById('export-primary-fill');
      if(track){var known=(view.known||view.complete)&&!view.failed;track.dataset.indeterminate=String(!known&&!view.failed);
        track.setAttribute('aria-label',view.complete?'导出完成':'当前阶段进度');
        if(known){track.setAttribute('aria-valuenow',Math.floor(view.fraction*100));track.setAttribute('aria-valuemin','0');track.setAttribute('aria-valuemax','100');}
        else track.removeAttribute('aria-valuenow');
      }
      if(fill)fill.style.width=(view.failed?0:known?view.fraction*100:30)+'%';
    },

    _consumeProgress: function(data){
      if(data.job_id)this.state.jobId=data.job_id;
      this._updateProgressUI(data);this._lastStage=data.stage;
      if(data.output_path){this._outputPath=data.output_path;this._renderOutput({output_path:data.output_path,encoder:data.encoder,media:data.media});}
      if(data.running){this._finished=false;this._setProgressActions('running');this._setStatusText(data.message==='Complete'?'正在整理导出文件…':data.message||'正在处理…');return;}
      this._stopPolling();
      if(data.message!=='Complete'){
        this._setProgressActions('failed');
        this._setStatusText((data.message||'服务中已找不到该导出任务，请检查服务是否重启，并核对输出文件。').replace(/^Failed:\s*/i,'导出未完成：').replace(/^Cancelled.*$/i,'已取消导出'));
        if(this.state.currentStep===0)this._showToast('导出未完成，可从工具栏查看原因');
      }else{
        var announce=!this._finished;this._finished=true;this._setProgressActions('complete',data.output_path);
        this._setStatusText('文件已完成写入与校验。');
        if(data.output_path)this._showResultBar(data.output_path,true);
        if(announce&&this.state.currentStep===0)this._showToast('视频已导出，可从工具栏下载或打开结果');
      }
    },

    _pollProgress: function () {
      var self=this;this._stopPolling();var generation=this._pollGeneration=(this._pollGeneration||0)+1;
      async function poll(){
        if(self._pollPending)return;self._pollPending=true;
        try{var data=await window.API.getExportProgress(self.state.jobId);if(generation===self._pollGeneration){if(data?.detail)self._consumeProgress({running:false,message:String(data.detail)});else if(data)self._consumeProgress(data);}}
        catch(error){if(generation===self._pollGeneration){if(error.status===404){self._consumeProgress({running:false,message:error.message});return;}self._setStatusText('暂时无法读取进度，正在恢复连接；任务是否完成尚未确认。');var eta=document.getElementById('export-progress-estimate');if(eta)eta.textContent='连接中断 · 状态待确认';}}
        finally{self._pollPending=false;}
      }
      this._pollTimer=setInterval(poll,1000);poll();
    },

    _updateProgressUI: function (data) {
      if(!this._tracker)this._tracker=new window.ExportProgress.Tracker();
      var view=this._tracker.present(data);this._renderPrimary(view);
      this._renderTrips(data);
      var title=document.getElementById('export-progress-title');if(title)title.textContent=view.title;
      view.states.forEach(function(state,i){
        var bar=document.getElementById('progress-bar-'+i),label=document.getElementById('progress-label-'+i);if(!bar||!label)return;
        bar.closest('.progress-stage').dataset.state=state;bar.style.width=(state==='active'?view.fraction*100:0)+'%';
        var value=label.parentElement.querySelector('.progress-value');
        if(!value){value=document.createElement('span');value.className='progress-value';label.parentElement.appendChild(value);}
        label.textContent=window.ExportProgress.names[i];
        value.textContent=state==='complete'?'已完成':state==='skipped'?'已跳过':state==='pending'?'等待':view.finalizing?'收尾中':view.known?view.percent:'处理中';
      });
    },

    _renderTrips: function (data) {
      // 多人档趟指示器（方案 A）：[{name,faces}] + 当前趟 index。趟数<2 不渲染（空内容不占位）。
      var trips=data?.trips,cur=typeof data?.trip==='number'?data.trip:-1;
      var host=document.getElementById('export-trips');
      if(!host){
        var layer=document.getElementById('layer-progress');
        if(!layer)return;
        host=document.createElement('div');host.id='export-trips';host.className='export-trips';
        layer.appendChild(host);
      }
      if(!trips||trips.length<2){host.hidden=true;host.innerHTML='';return;}
      host.hidden=false;
      host.innerHTML=trips.map(function(t,i){
        var cls='export-trip'+(i<cur?' done':i===cur?' now':'');
        var mark=i<cur?'✓':'·';
        return '<span class="'+cls+'"><i class="dot"></i>'+mark+' '+t.name+' · '+t.faces+' 帧</span>';
      }).join('');
    },

  };

  document.addEventListener('DOMContentLoaded', function () { window.ExportFlow.init(); });
})();
