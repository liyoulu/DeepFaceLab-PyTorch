(function () {
  'use strict';
  var dialog, canvas, ctx, note, faces = [], points = [], image, roi, selected = -1;
  var frameIdx, videoPath, faceIdx = 0, mode = 'points', drag = null, busy = false;
  function state() { return window.App.state; }
  function color(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function request() {
    var s = state();
    return {frame_idx: frameIdx, config: s.config, detector: s.detector,
      landmarker: s.landmarker, res_scale: s.resScale};
  }
  function message(text) { note.textContent = text; }
  function setBusy(value) {
    busy = value;
    dialog.querySelectorAll('button,select,input').forEach(function (el) { el.disabled = value; });
    dialog.setAttribute('aria-busy', String(value));
  }
  function setFace(index) {
    faceIdx = index; selected = -1;
    points = (faces[index] && faces[index].landmarks || []).map(function (p) { return p.slice(); });
    if (points.length === 68) {
      var xs = points.map(function (p) { return p[0]; }), ys = points.map(function (p) { return p[1]; });
      var l = Math.min.apply(null, xs), r = Math.max.apply(null, xs), t = Math.min.apply(null, ys), b = Math.max.apply(null, ys);
      var pad = Math.max(r-l,b-t)*.5;
      roi = [Math.max(0,l-pad),Math.max(0,t-pad),Math.min(image.naturalWidth,r+pad),Math.min(image.naturalHeight,b+pad)];
      mode = 'points';
    } else { roi = [0,0,image.naturalWidth,image.naturalHeight]; mode = 'rect'; }
    draw();
  }
  function scale() { return canvas.width/(roi[2]-roi[0]); }
  function draw() {
    if (!image || !roi) return;
    var w = roi[2]-roi[0], h = roi[3]-roi[1], s = Math.min(800/w,460/h);
    canvas.width = Math.round(w*s); canvas.height = Math.round(h*s);
    ctx.drawImage(image,roi[0],roi[1],w,h,0,0,canvas.width,canvas.height);
    ctx.strokeStyle = color('--accent'); ctx.fillStyle = color('--accent');
    points.forEach(function (p,i) {
      ctx.beginPath(); ctx.arc((p[0]-roi[0])*scale(),(p[1]-roi[1])*scale(),i===selected?6:3,0,Math.PI*2); ctx.fill();
    });
    if (drag && mode === 'rect') {
      ctx.lineWidth = 2; ctx.strokeRect((drag.start[0]-roi[0])*scale(),(drag.start[1]-roi[1])*scale(),
        (drag.last[0]-drag.start[0])*scale(),(drag.last[1]-drag.start[1])*scale());
    }
    dialog.querySelector('[data-action="save"]').disabled = busy || points.length!==68;
  }
  function position(event) {
    var r = canvas.getBoundingClientRect();
    return [roi[0]+(event.clientX-r.left)/r.width*(roi[2]-roi[0]),roi[1]+(event.clientY-r.top)/r.height*(roi[3]-roi[1])];
  }
  async function open() {
    if (!state().videoPath) { App.setStatus('请先打开视频，再校正五官', 'idle'); return; }
    if (window.App.stopPlayback) window.App.stopPlayback();
    frameIdx = window.CutEditor?.sourceFrame?.(state().currentFrame)??state().currentFrame; videoPath = state().videoPath;
    if(dialog.open)return;
    dialog.showModal(); document.getElementById('alignment-open')?.setAttribute('aria-expanded','true');
    setBusy(true); message('正在自动对齐当前帧…');
    try {
      var response = await API.getFrame(frameIdx,95,videoPath,true);
      if (!response.ok) throw Error('无法读取原片');
      var url = URL.createObjectURL(await response.blob());
      try { image = new Image(); image.src = url; await image.decode(); } finally { URL.revokeObjectURL(url); }
      var result = await API.alignFrame(request());
      if (result.detail) throw Error(result.detail);
      faces = result.faces || [];
      var select = dialog.querySelector('select'); select.replaceChildren();
      (faces.length ? faces : [{}]).forEach(function (_,i) { var opt = new Option('人脸 '+(i+1),String(i)); select.add(opt); });
      setFace(0); message(points.length===68 ? '优先使用自动结果；需要时拖动标记点。选中点后可用方向键微调，Shift 加速。' : '未检出人脸，请在原图中拖出人脸框以重新估计五官。');
    } catch (error) { message(error.message); } finally { setBusy(false); draw(); }
  }
  async function estimate(rect) {
    setBusy(true); message('正在根据人脸框自动对齐…');
    try {
      var req = request(); req.manual_rect = rect;
      var result = await API.alignFrame(req);
      if (result.detail || !result.faces || !result.faces.length) throw Error(result.detail || '这个框内无法对齐，请重画');
      faces[faceIdx] = result.faces[0]; setFace(faceIdx);
      message('已重新估计五官；检查后保存，必要时拖动点位。');
    } catch (error) { message(error.message); } finally { setBusy(false); draw(); }
  }
  async function save() {
    if (points.length!==68 || state().videoPath!==videoPath) return;
    setBusy(true); message('正在保存关键帧并检查前后帧…');
    try {
      var s = state(), response = await fetch('/api/alignment/correct',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({frame_idx:frameIdx,face_idx:faceIdx,landmarks:points,video_path:videoPath,
          radius:Number(dialog.querySelector('input').value),detector:s.detector,landmarker:s.landmarker,face_type:s.config.face_type})});
      var result = await response.json(); if (!response.ok) throw Error(result.detail || '保存失败');
      var stops = Object.values(result.stopped || {}).map(function (r) { return 'Frame '+r.frame+'：'+r.reason; });
      message('已保存 '+result.saved_frames+' 帧，预览和导出均会使用。'+(stops.length?' 自动停止：'+stops.join('；'):''));
      if (state().videoPath===videoPath) {
        await App.loadFrame(frameIdx,{forceDetect:true});
        window.AutoIdentity?.refreshAfterRepair?.();
      }
    } catch (error) { message(error.message); } finally { setBusy(false); draw(); }
  }
  function init() {
    var button = document.getElementById('alignment-open');
    if(button)button.onclick=open;
    dialog = document.createElement('dialog'); dialog.id='alignment-dialog'; dialog.className='global-settings alignment-dialog';
    dialog.addEventListener('close',function () {button?.setAttribute('aria-expanded','false');});
    dialog.setAttribute('aria-label','五官对齐兜底');
    dialog.innerHTML='<div class="global-settings__heading"><h2>手动校正五官</h2><button class="btn btn--quiet" data-action="close" type="button">关闭</button></div>'+
      '<div class="alignment-actions"><select aria-label="要修正的人脸"></select><button class="btn btn--quiet" data-action="rect" type="button">重新画框</button>'+
      '<label>前后各 <input type="number" min="0" max="90" value="15" aria-label="前后传播帧数"> 帧</label></div>'+
      '<canvas tabindex="0" aria-label="拖动五官标记点，或选中后用方向键微调"></canvas>'+
      '<p class="global-settings__note" role="status"></p><div class="alignment-actions">'+
      '<button class="btn btn--quiet" data-action="reset" type="button">撤销本关键帧及传播</button>'+
      '<button class="btn btn--primary" data-action="save" type="button">保存并纠正前后帧</button></div>';
    document.body.appendChild(dialog); canvas=dialog.querySelector('canvas');ctx=canvas.getContext('2d');note=dialog.querySelector('[role="status"]');
    dialog.querySelector('select').onchange=function (e) {setFace(Number(e.target.value));};
    dialog.querySelector('[data-action="close"]').onclick=function () {dialog.close();};
    dialog.querySelector('[data-action="save"]').onclick=save;
    dialog.querySelector('[data-action="rect"]').onclick=function () {mode='rect';roi=[0,0,image.naturalWidth,image.naturalHeight];draw();message('拖出人脸框，松开后自动估计五官。');};
    dialog.querySelector('[data-action="reset"]').onclick=async function () {
      setBusy(true);
      try {var anchor=faces[faceIdx]?.correction_anchor??frameIdx;var r=await fetch('/api/alignment/correct/'+anchor+'?face_idx='+faceIdx,{method:'DELETE'});if(!r.ok)throw Error('撤销失败');message('已撤销本关键帧及其传播结果');await App.loadFrame(frameIdx,{forceDetect:true});window.AutoIdentity?.refreshAfterRepair?.();}
      catch(e){message(e.message);}finally{setBusy(false);draw();}
    };
    canvas.onpointerdown=function (event) {
      if (busy) return; var p=position(event);canvas.focus();canvas.setPointerCapture(event.pointerId);
      if(mode==='rect'){drag={start:p,last:p};}else{
        selected=points.reduce(function (best,q,i) {return Math.hypot(q[0]-p[0],q[1]-p[1])<(best<0?12/scale():Math.hypot(points[best][0]-p[0],points[best][1]-p[1]))?i:best;},-1);
        drag=selected>=0?{index:selected}:null;
      }draw();
    };
    canvas.onpointermove=function (event) {if(!drag||busy)return;var p=position(event);if(mode==='rect')drag.last=p;else points[drag.index]=p;draw();};
    canvas.onpointerup=function () {if(!drag)return;var d=drag;drag=null;if(mode==='rect'){var r=[Math.min(d.start[0],d.last[0]),Math.min(d.start[1],d.last[1]),Math.max(d.start[0],d.last[0]),Math.max(d.start[1],d.last[1])];if(r[2]-r[0]>5&&r[3]-r[1]>5)estimate(r);}draw();};
    canvas.onpointercancel=function () {drag=null;draw();};
    canvas.onkeydown=function (event) {if(busy||selected<0)return;var delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];if(delta){event.preventDefault();points[selected][0]+=delta[0]*(event.shiftKey?10:1);points[selected][1]+=delta[1]*(event.shiftKey?10:1);draw();}};
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();
