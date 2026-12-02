/* Save the composited face from the frame that was actually drawn. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const canvas = $('canvas-swapped');
  const dialog = $('model-face-dialog');
  const target = $('model-face-target');
  const save = $('model-face-save');
  let frame, pendingCrop;

  function imageGeometry(snapshot) {
    const {original, swapped, fitted} = snapshot;
    const width = swapped.naturalWidth, height = swapped.naturalHeight;
    const sourceWidth = original.naturalWidth, sourceHeight = original.naturalHeight;
    if (!width || !height || !sourceWidth || !sourceHeight) return null;
    const scale = Math.min(width/sourceWidth, height/sourceHeight);
    const pictureWidth = fitted ? Math.round(sourceWidth*scale) : width;
    const pictureHeight = fitted ? Math.round(sourceHeight*scale) : height;
    return {left:Math.floor((width-pictureWidth)/2), top:Math.floor((height-pictureHeight)/2),
      width:pictureWidth, height:pictureHeight, sx:pictureWidth/sourceWidth, sy:pictureHeight/sourceHeight};
  }

  function faceAt(event, snapshot, picture) {
    const {swapped, faces} = snapshot;
    const bounds = canvas.getBoundingClientRect(), fit = canvas._fit;
    if (!fit || !fit.w || !fit.h || !bounds.width || !bounds.height) return null;
    const x = ((event.clientX-bounds.left)*canvas.width/bounds.width-fit.x)*swapped.naturalWidth/fit.w;
    const y = ((event.clientY-bounds.top)*canvas.height/bounds.height-fit.y)*swapped.naturalHeight/fit.h;
    const sourceX = (x-picture.left)/picture.sx, sourceY = (y-picture.top)/picture.sy;
    if (sourceX < 0 || sourceY < 0 || x >= picture.left+picture.width || y >= picture.top+picture.height) return null;
    const eligible = faces.filter(face => {
      const rect = face.rect;
      return rect?.length === 4 && rect.every(Number.isFinite) && rect[2]>rect[0] && rect[3]>rect[1] &&
        (snapshot.sequence ? Boolean(face.applied_model) : !face.identity || face.identity.status === 'matched');
    });
    if (eligible.length === 1) return eligible[0];
    const area = ([left,top,right,bottom]) => (right-left)*(bottom-top);
    return eligible.filter(({rect:[left,top,right,bottom]}) =>
      left <= sourceX && sourceX <= right && top <= sourceY && sourceY <= bottom)
      .sort((a,b) => area(a.rect)-area(b.rect))[0];
  }

  function cropFace(image, picture, rect) {
    const [left,top,right,bottom] = rect;
    const padX = (right-left)*.12, padY = (bottom-top)*.12;
    const x = picture.left + Math.max(0,left-padX)*picture.sx;
    const y = picture.top + Math.max(0,top-padY)*picture.sy;
    const width = Math.min(picture.left+picture.width,picture.left+(right+padX)*picture.sx)-x;
    const height = Math.min(picture.top+picture.height,picture.top+(bottom+padY)*picture.sy)-y;
    if (width < 1 || height < 1) return null;
    const crop = document.createElement('canvas');
    const scale = Math.min(1,640/Math.max(width,height));
    crop.width = Math.max(1,Math.round(width*scale));
    crop.height = Math.max(1,Math.round(height*scale));
    crop.getContext('2d').drawImage(image,x,y,width,height,0,0,crop.width,crop.height);
    return crop;
  }

  async function saveCrop(crop, model) {
    const image = await new Promise(resolve => crop.toBlob(resolve,'image/jpeg',.93));
    if (!image) throw Error('无法生成脸图');
    await CandidateModels.saveFace(model,image);
  }

  function chooseModel(crop, models, suggested) {
    if (dialog.open) return;
    pendingCrop = crop;
    $('model-face-crop').replaceChildren(crop);
    target.replaceChildren(...models.map(model => new Option(model.label || model.name,model.id)));
    if (suggested) target.value = suggested.id;
    target.onchange();
    dialog.showModal();
    target.focus();
  }

  target.onchange = () => {
    const model = CandidateModels.list().find(row => row.id === target.value);
    $('model-face-target-note').textContent = model?.faceRevision ? '保存后会替换这个模型现有的展示脸图。' : '';
  };
  $('model-face-cancel').onclick = () => dialog.close();
  dialog.addEventListener('close',() => {
    pendingCrop = null;
    $('model-face-crop').replaceChildren();
  });
  dialog.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    const model = CandidateModels.list().find(row => row.id === target.value);
    if (!pendingCrop || !model || save.disabled) return;
    save.disabled = true;
    try {await saveCrop(pendingCrop,model);dialog.close();}
    catch (error) {App.setStatus(error.message,'error');}
    finally {save.disabled = false;}
  };

  canvas.addEventListener('contextmenu',event => {
    const snapshot = frame;
    if (!snapshot || snapshot.generation !== App._frameGen || snapshot.sequenceFrame !== App.state.currentFrame ||
        App._playInterval || App._buffering || window.Heat?.playing || canvas._lastImg !== snapshot.swapped) return;
    const picture = imageGeometry(snapshot);
    const face = picture && faceAt(event,snapshot,picture);
    const crop = face && cropFace(snapshot.swapped,picture,face.rect);
    const models = CandidateModels.list().filter(row => row.id && row.format === 'dfm');
    if (!crop || !models.length) return;
    event.preventDefault();
    const modelId = face.applied_model || face.identity?.model || snapshot.defaultModel;
    const suggested = CandidateModels.options(models,[modelId]).find(row => !row.missing);
    const items = [];
    if (suggested) items.push({
      label:(suggested.faceRevision ? '替换脸图 · ' : '保存脸图 · ') + (suggested.label || suggested.name),
      action:() => saveCrop(crop,suggested).catch(error => App.setStatus(error.message,'error'))
    });
    items.push({label:suggested ? '保存脸图到其他模型…' : '保存脸图到模型…',
      action:() => chooseModel(crop,models,suggested)});
    Timeline._showContextMenu(event.clientX,event.clientY,items,null,{label:'合成脸图'});
  });

  window.ModelFaceCapture = {setFrame(snapshot) {frame = snapshot;}};
})();
