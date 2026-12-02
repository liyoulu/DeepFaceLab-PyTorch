/* Project library, project assets and explicit video import choices. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const project = window.WorkspaceProject;
  const rows = $('project-tree-rows');
  const toggle = $('project-tree-toggle'), search = $('project-library-search');
  let listing = [], renderKey = '', listRequest = 0;
  const pendingRemovals = new Set();
  let index = {folders:[],locations:{},videos:[],favorites:[],hidden:[]}, indexAvailable = false, indexVersion = 0;
  let folderId = null, scope = 'all', activeId = null, sourcePreview = null, player, sourceVideo, sourceHeader;
  let selectedProjectId = null, updateListFilm;
  let sourceFrameRequest, paintFilmPlayhead;
  let previewEpoch=0, projectClips=[], projectClipIndex=0;
  let favoriteQueue = Promise.resolve();
  const recycleUndoStack = [];
  let undoingRecycle = false;
  const smartKey='ms-project-library-collections';
  const viewKey='ms-project-browser-view', openedRanges=new Set();
  let listMode=false, sortBy='name', sortDirection=1, showHidden=false;
  let filters=null, smart=[];
  try{const stored=JSON.parse(localStorage.getItem(smartKey)||'[]');if(Array.isArray(stored))smart=stored;}catch{}
  try{listMode=localStorage.getItem(viewKey)==='list';}catch{}

  function button(label, action, cls = 'btn btn--quiet') {
    const node = document.createElement('button');
    node.type = 'button';
    node.className = cls;
    node.textContent = label;
    node.onclick = action;
    return node;
  }
  function run(action) {
    if (project.importing) {
      App.setStatus('请等待当前视频导入完成', 'busy');
      return;
    }
    Promise.resolve().then(action).catch(error => App.setStatus(error.message, 'error'));
  }
  async function request(path, method = 'GET', body) {
    const options = body === undefined ? {method} : {
      method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    };
    const response = await fetch('/api' + path, options);
    let data;
    try { data = await response.json(); } catch (_) { throw Error('项目操作失败（HTTP ' + response.status + '）'); }
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : '项目操作失败（HTTP ' + response.status + '）');
    return data;
  }
  function choose(title, build, options = {}) {
    return new Promise(resolve => {
      const opener = document.activeElement;
      const dialog = document.createElement('dialog');
      dialog.className = 'global-settings project-dialog' + (options.className ? ' ' + options.className : '');
      const heading = document.createElement('h2');
      heading.textContent = title;
      heading.id = 'project-choice-title';
      dialog.setAttribute('aria-labelledby', heading.id);
      const choices = document.createElement('div');
      choices.className = 'project-choice';
      const actions = document.createElement('div');
      actions.className = 'project-dialog__actions';
      let result = null;
      const finish = value => { result = value; dialog.close(); };
      actions.append(button('取消', () => finish(null)));
      build(choices, finish, actions);
      dialog.append(heading, choices, actions);
      document.body.append(dialog);
      dialog.addEventListener('close', () => {
        dialog.remove();
        if (opener && opener.isConnected && typeof opener.focus === 'function') opener.focus();
        resolve(result);
      }, {once:true});
      dialog.showModal();
    });
  }
  function nameDialog(title, name = '', label = '项目名称') {
    return choose(title, (host, finish) => {
      const form = document.createElement('form'), input = document.createElement('input');
      input.className = 'vbrowse__input';
      input.value = name;
      input.required = true;
      input.maxLength = 120;
      input.autofocus = true;
      input.setAttribute('aria-label', label);
      const submit = button('确定');
      submit.type = 'submit';
      form.onsubmit = event => {
        event.preventDefault();
        if (input.value.trim()) finish(input.value.trim());
      };
      form.append(input, submit);
      host.append(form);
    });
  }
  async function importArchive() {
    const destination = folderId;
    const {archives} = await request('/project-archives');
    const id = await choose('导入项目', (host, finish) => {
      let selected = null;
      const confirm = button('导入并打开', () => finish(selected), 'btn btn--primary');
      confirm.disabled = true;
      const entries = [];
      for (const row of archives) {
        const item = button(row.name + ' · ' + row.assets + ' 段视频', () => {
          selected = row.id;
          for (const entry of entries) entry.setAttribute('aria-pressed', String(entry === item));
          confirm.disabled = false;
        }, 'btn btn--quiet project-archive-row');
        item.setAttribute('aria-pressed', 'false');
        entries.push(item);
        if (row.hasCover) {
          const img = document.createElement('img');
          img.className = 'project-archive-cover';
          img.alt = '';
          img.src = '/api/project-archives/' + encodeURIComponent(row.id) + '/cover';
          item.prepend(img);
        }
        host.append(item);
      }
      if (!archives.length) host.append('归档库里暂无项目。');
      else host.append(confirm);
      host.append(button('从项目文件打开…', () => finish('file')));
    });
    if (!id) return;
    if (id === 'file') { $('project-import').click(); return; }
    const data = await request('/project-archives/' + encodeURIComponent(id) + '/import', 'POST');
    await project.switchTo(data.document, data.changedAssets);
    if (destination) await assign(data.document.id,destination);
    await refresh();
    if (data.warnings?.length) App.setStatus(data.warnings.join('；'), 'live');
  }
  async function renameTo(row, nextName) {
    const name = String(nextName || '').trim();
    const current = project.current()?.id === row.id ? project.current().name : row.name;
    if (!name || name === current) return;
    if (project.current()?.id === row.id) {
      CutEditor.updateDocument('更改项目名称', d => { d.name = name; });
      await project.save();
    } else {
      const path = '/api/projects/' + encodeURIComponent(row.id);
      const data = await request('/projects/' + encodeURIComponent(row.id));
      const response = await fetch(path, {
        method:'PUT', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({document:{...data.document, name},baseRevision:data.document.revision})
      });
      const result = await response.json();
      if (!response.ok) throw Error(result.detail || '重命名失败');
    }
    await refresh();
  }
  async function rename(row) {
    const name = await nameDialog('重命名项目', row.name);
    if (!name || name === row.name) return;
    await renameTo(row, name);
  }
  function beginInlineRename(row, nameNode, currentName) {
    if (!nameNode.isConnected) return;
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'project-library__name-input';
    input.value = currentName;
    input.maxLength = 120;
    input.setAttribute('aria-label', '重命名项目');
    let settled = false;
    const restore = (label = currentName) => {
      nameNode.textContent = label;
      if (input.isConnected) input.replaceWith(nameNode);
    };
    const cancel = () => {
      if (settled) return;
      settled = true;
      restore(currentName);
    };
    const commit = () => {
      if (settled) return;
      settled = true;
      const next = input.value.trim();
      if (!next || next === currentName) {
        restore(currentName);
        return;
      }
      restore(next);
      run(async () => {
        try {
          await renameTo(row, next);
        } catch (error) {
          renderKey = '';
          render();
          throw error;
        }
      });
    };
    input.onclick = event => event.stopPropagation();
    input.ondblclick = event => event.stopPropagation();
    input.onmousedown = event => event.stopPropagation();
    input.onpointerdown = event => event.stopPropagation();
    input.onkeyup = event => {
      if (event.key === ' ' || event.key === 'Enter') {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    input.onkeydown = event => {
      event.stopPropagation();
      if (event.isComposing) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        commit();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        cancel();
      }
    };
    input.onblur = () => commit();
    nameNode.replaceWith(input);
    input.focus();
    input.select();
  }
  function projectNameNode(row, name, tag = 'strong', trigger = 'click') {
    const node = text(tag, name, 'project-library__name');
    if (trigger === 'dblclick') {
      node.ondblclick = event => {
        event.preventDefault();
        event.stopPropagation();
        beginInlineRename(row, node, name);
      };
      return node;
    }
    node.title = name + ' · 单击重命名';
    node.onclick = event => {
      event.preventDefault();
      event.stopPropagation();
      if (event.detail < 2) beginInlineRename(row, node, name);
    };
    node.ondblclick = event => {
      event.preventDefault();
      event.stopPropagation();
    };
    return node;
  }
  async function deleteProject(row) {
    if(pendingRemovals.has(row.id))return;
    pendingRemovals.add(row.id);
    render();
    try{
      await project.remove(row.id);
    }catch(error){
      pendingRemovals.delete(row.id);
      render();
      throw error;
    }
    listing=listing.filter(item=>item.id!==row.id);
    pendingRemovals.delete(row.id);
    App.setStatus('项目已移到回收站','live');
    void refresh();
  }
  function revealItem(path) {
    return {label:'在资源管理器中显示',action:()=>run(()=>request(path+'/reveal','POST'))};
  }
  function showMenu(event, target, items, label) {
    event.preventDefault();
    event.stopPropagation();
    target.focus({preventScroll:true});
    const rect = target.getBoundingClientRect();
    const pointer = event.type === 'contextmenu' && (event.clientX || event.clientY);
    Timeline._showContextMenu(pointer ? event.clientX : rect.left, pointer ? event.clientY : rect.bottom,
      items, null, {label,className:'project-context-menu'});
  }
  function bindMenu(target, open) {
    target.oncontextmenu = open;
    target.onkeydown = event => {
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) open(event);
    };
  }
  function rootMenu(event) {
    showMenu(event, event.currentTarget, [
      {label:'导入视频 · 浏览本机', action:() => App.openVideoBrowser('',true)},
      {label:'上传视频', action:() => $('video-import-input').click()},
      {label:'导入项目', action:() => run(importArchive)},
      {label:'素材与恢复', action:() => run(() => project.list())},
      {label:'新建项目', action:() => run(async () => {
        const name = await nameDialog('新建项目');
        if (!name) return;
        const destination = folderId;
        const id = await project.create(name);
        await project.save();
        if (destination) await assign(id,destination);
      })}
    ], '项目操作');
  }
  function openLibrary(id = null) {
    folderId = id;
    scope = 'all';
    filters=null;
    search.value = '';
    render();
  }
  function show(visible) {
    $('sidebar').hidden = !visible;
    $('app').classList.toggle('project-library-hidden', !visible);
    $('project-library-toggle').setAttribute('aria-expanded', String(visible));
    $('project-manager-grip').hidden = !visible;
    window.SelectMenu?.close?.();
  }
  function text(tag, value, cls) {
    const element = document.createElement(tag);
    element.textContent = value;
    if (cls) element.className = cls;
    return element;
  }
  function cover(row) {
    const display = text('span','','project-library__cover');
    const slate = text('span','','project-library__slate');
    const poster = text('span','','project-library__poster');
    const fallback = text('span','暂无封面');
    poster.append(fallback);
    if (row.hasCover && row.revision) {
      const image = document.createElement('img');
      image.loading = 'lazy';
      image.alt = '';
      image.onload = () => { fallback.hidden = true; };
      image.onerror = () => { image.hidden = true; };
      image.src = '/api/projects/' + encodeURIComponent(row.id) + '/cover?rev=' + row.revision;
      poster.append(image);
    }
    display.append(slate,poster);
    display.setAttribute('aria-hidden','true');
    return display;
  }
  async function assign(id, destination) {
    updateIndex(await request('/project-index/projects/'+encodeURIComponent(id),'PUT',{folderId:destination}));
  }
  async function move(row) {
    const result = await choose('移动「'+row.name+'」', (host, finish) => {
      const select = document.createElement('select');
      select.className = 'vbrowse__input';
      select.setAttribute('aria-label','目标文件夹');
      select.add(new Option('项目库（不分组）',''));
      for (const folder of index.folders) select.add(new Option(folder.name,folder.id));
      select.value = index.locations[row.id] || '';
      host.append(select,button('移动',()=>finish({destination:select.value || null})));
    });
    if (result) await assign(row.id,result.destination);
  }
  async function addFolder() {
    const name = await nameDialog('新建逻辑文件夹','','文件夹名称');
    if (!name) return;
    updateIndex(await request('/project-index/folders','POST',{name}));
  }
  function updateIndex(next) {
    index = next;
    indexVersion++;
    render();
  }
  function collection(label, selected, action) {
    const item = button(label,action,'project-collection');
    item.setAttribute('aria-pressed', String(selected));
    item.title = label;
    return item;
  }
  function setScope(value) {
    scope=value;
    filters=null;
    folderId=null;
    search.value='';
    render();
  }
  async function editFilters(){
    const saved=smart.find(item=>item.id===scope), before=filters||{};
    const next=await choose('组合筛选',(host,finish)=>{
      const select=(label,options,value)=>{
        const caption=text('label',label),element=document.createElement('select');
        element.className='vbrowse__input';
        for(const [key,name] of options)element.add(new Option(name,key));
        element.value=value||'';
        caption.append(element);host.append(caption);return element;
      };
      const kind=select('类型',[['','不限'],['video','视频'],['projects','项目']],before.kind);
      const rating=select('收藏',[['','不限'],['favorite','已收藏'],['unmarked','未收藏']],before.rating);
      const used=select('使用状态',[['','不限'],['used','已被项目引用'],['unused','未被项目引用']],before.used);
      const rules=()=>({kind:kind.value,rating:rating.value,used:used.value,query:search.value.trim()});
      host.append(button('应用筛选',()=>finish({rules:rules()})),button('存为智能精选',()=>finish({rules:rules(),save:true})));
      if(saved)host.append(button('移除当前精选',()=>finish({remove:true})));
    });
    if(!next)return;
    if(next.remove){smart=smart.filter(item=>item.id!==saved.id);persistSmart();openLibrary();return;}
    if(next.save){
      const name=await nameDialog('存为智能精选',saved?.name||'','精选名称');
      if(!name)return;
      const existing=smart.find(item=>item.name===name);
      if(existing)existing.rules=next.rules;
      else smart.push({id:crypto.randomUUID(),name,rules:next.rules});
      persistSmart();
      useSmart(existing||smart.at(-1));
      return;
    }
    scope='all';
    filters=next.rules;
    render();
  }
  function persistSmart(){try{localStorage.setItem(smartKey,JSON.stringify(smart));}catch{}}
  function useSmart(item){
    scope=item.id;folderId=null;filters=item.rules;
    search.value=item.rules.query||'';render();
  }
  function sourceKey(item, mark) {
    return mark?.sourceIn == null ? item.id : item.id+':'+mark.sourceIn+':'+mark.sourceOut;
  }
  function duration(seconds) {
    const n=Math.max(0,Math.floor(seconds)||0);
    return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0');
  }
  function sourceFrameSeconds(row, frame) {
    return frame / (window.SequenceModel?.fps(row.fps) || 30);
  }
  const stripLayouts=new WeakMap(), stripSelections=new WeakMap();
  const stripResize=new ResizeObserver(entries=>{
    for(const {target,contentRect} of entries)stripLayouts.get(target)?.(contentRect.width,contentRect.height);
  });
  function strip(row, mark, selection, selectRange, {expanded=false}={}) {
    const element=text('span','','library-source__strip');
    const low=mark?.sourceIn??0, high=mark?.sourceOut??row.totalFrames;
    const playhead=expanded?text('span','','library-source__playhead'):null;
    if(playhead)playhead.hidden=true;
    const trimEdges=expanded&&high>low?['start','end'].map(edge=>{
      const handle=text('span','','library-source__trim-edge');
      handle.dataset.trimEdge=edge;
      return handle;
    }):[];
    const extent=2*Math.round(Math.min(260,70+Math.log1p(sourceFrameSeconds(row,high-low))*27));
    const marks=mark?[mark]:index.favorites.filter(item=>item.videoId===row.id)
      .sort((a,b)=>(a.sourceOut??high)-(a.sourceIn??low)-((b.sourceOut??high)-(b.sourceIn??low)));
    let lanes=[], drag;
    const position=(line,range,lane)=>{
      const start=Math.max(lane.start,range?.sourceIn??low), end=Math.min(lane.end,range?.sourceOut??high);
      line.hidden=end<=start;
      if(line.hidden)return;
      line.style.left=((start-lane.start)/(lane.end-lane.start)*100)+'%';
      line.style.width=((end-start)/(lane.end-lane.start)*100)+'%';
    };
    const highlight=range=>{
      for(const lane of lanes){
        if(!lane.outline)continue;
        if(range)position(lane.outline,range,lane);
        else lane.outline.hidden=true;
      }
      if(trimEdges.length){
        const start=(range?.sourceIn??low)-low, end=(range?.sourceOut??high)-low;
        const percent=frame=>(frame/(high-low)*100)+'%';
        element.style.setProperty('--film-trim-middle',percent((start+end)/2));
        trimEdges[0].style.setProperty('--film-trim-edge',percent(start));
        trimEdges[1].style.setProperty('--film-trim-edge',percent(end));
      }
    };
    stripSelections.set(element,range=>{selection=range;highlight(range);});
    const makeLane=(target,start,end,frames)=>{
      const lane={target,start,end};
      for(const [i,frame] of frames.entries()){
        const image=document.createElement('img');
        image.loading='lazy';image.alt='';image.draggable=false;
        const coverURL=number=>'/api/project-index/videos/'+encodeURIComponent(row.id)+'/cover?frame='+number+'&v=tail2';
        image.src=coverURL(frame);
        const previous=frames[i-1];
        let retried=false;
        image.onerror=()=>{
          if(expanded&&frame===high-1&&previous!=null&&frame>previous&&!retried){
            retried=true;
            image.src=coverURL(previous);
          }else image.hidden=true;
        };
        if(expanded){
          const tile=text('span','','library-source__frame');
          tile.append(image);
          target.append(tile);
        }else{
          image.style.width=(100/frames.length)+'%';
          target.append(image);
        }
      }
      for(const favorite of marks){
        const line=text('span','','library-source__favorite');
        position(line,favorite,lane);
        if(!line.hidden)target.append(line);
      }
      if(!mark||expanded){
        lane.outline=text('span','','library-source__selection');
        target.append(lane.outline);
      }
      return lane;
    };
    if(expanded){
      const aspect=row.width>0&&row.height>0?row.width/row.height:16/9;
      let previousCount=0;
      stripLayouts.set(element,(width,height)=>{
        if(!width||!height)return;
        const frameWidth=Math.max(width/48,height*aspect);
        const count=Math.ceil(width/frameWidth);
        element.style.setProperty('--film-frame-width',frameWidth+'px');
        if(count===previousCount)return;
        previousCount=count;
        const frames=Array.from({length:count},(_,slot)=>
          low+Math.round(slot*(high-low-1)/Math.max(1,count-1)));
        element.replaceChildren();
        lanes=[makeLane(element,low,high,frames)];
        element.append(playhead,...trimEdges);
        highlight(drag?.range??selection);
      });
      stripResize.observe(element);
      const key=sourceKey(row,mark), start=sourceFrameSeconds(row,low), end=sourceFrameSeconds(row,high);
      paintFilmPlayhead=time=>{
        playhead.hidden=sourcePreview?.key!==key||!Number.isFinite(time);
        if(!playhead.hidden)playhead.style.left=(Math.max(0,Math.min(1,(time-start)/(end-start)))*100)+'%';
      };
    }else{
      element.classList.add('library-source__strip--wrapped');
      element.style.width=extent+'px';
      let previousWidth=0;
      stripLayouts.set(element,width=>{
        if(!width||width===previousWidth)return;
        previousWidth=width;
        lanes=[];
        const frameAtOffset=offset=>low+Math.round((high-low)*offset/extent);
        for(let left=0;left<extent;left+=width){
          const right=Math.min(extent,left+width), start=frameAtOffset(left), end=frameAtOffset(right);
          if(start===end)continue;
          const target=text('span','','library-source__lane');
          target.style.width=(right-left)+'px';
          const count=Math.min(end-start,Math.ceil((right-left)/80));
          const frames=Array.from({length:count},(_,slot)=>start+Math.floor((end-start-1)*slot/count));
          lanes.push(makeLane(target,start,end,frames));
        }
        element.replaceChildren(...lanes.map(lane=>lane.target));
        highlight(drag?.range??selection);
      });
      stripResize.observe(element);
    }
    if(mark&&!expanded)return element;

    element.classList.add('library-source__strip--selectable');
    element.title=mark?'单击定位播放点':expanded?'单击定位播放点 · 拖动选择片段 · 点击绿线选择收藏范围':'拖动选择片段 · 点击绿线选择收藏范围';
    const hit=event=>{
      const lane=lanes.find(lane=>event.clientY<lane.target.getBoundingClientRect().bottom)||lanes.at(-1);
      const rect=lane.target.getBoundingClientRect();
      const position=(event.clientX-rect.left)/rect.width;
      const length=lane.end-lane.start;
      return {frame:lane.start+Math.max(0,Math.min(length-1,Math.floor(position*length))),top:rect.top};
    };
    const updateDrag=event=>{
      if(!drag.range&&Math.hypot(event.clientX-drag.x,event.clientY-drag.y)<4)return;
      if(drag.edge){
        const {sourceIn,sourceOut}=drag.initialRange;
        const delta=Math.round((event.clientX-drag.x)*(high-low)/element.getBoundingClientRect().width);
        drag.range=drag.edge==='start'
          ?{sourceIn:Math.max(low,Math.min(sourceOut-1,sourceIn+delta)),sourceOut}
          :{sourceIn,sourceOut:Math.min(high,Math.max(sourceIn+1,sourceOut+delta))};
      }else{
        const end=hit(event).frame;
        drag.range={sourceIn:Math.min(drag.start,end),sourceOut:Math.max(drag.start,end)+1};
      }
      highlight(drag.range);
    };
    element.onpointerdown=event=>{
      if(event.button!==0||!event.isPrimary||high<=low||!lanes.length)return;
      const edge=event.target.dataset.trimEdge;
      drag={pointer:event.pointerId,x:event.clientX,y:event.clientY,start:hit(event).frame,edge,
        initialRange:selection??{sourceIn:low,sourceOut:high}};
      if(edge)event.preventDefault();
      element.setPointerCapture(event.pointerId);
    };
    element.onpointermove=event=>{if(drag?.pointer===event.pointerId&&(drag.edge||!mark))updateDrag(event);};
    element.onpointercancel=element.onlostpointercapture=()=>{
      if(drag){drag=null;highlight(selection);}
    };
    element.onpointerup=event=>{
      if(drag?.pointer!==event.pointerId)return;
      if(drag.edge||!mark)updateDrag(event);
      const {edge,range,start,initialRange}=drag;
      drag=null;
      if(edge){
        if(range&&(range.sourceIn!==initialRange.sourceIn||range.sourceOut!==initialRange.sourceOut)){
          selectRange(range.sourceIn===low&&range.sourceOut===high?mark:range);
        }
        return;
      }
      const {frame,top}=hit(event);
      const picked=event.clientY-top<=8&&marks.find(item=>
        start>=(item.sourceIn??low)&&start<(item.sourceOut??high));
      const current=selection&&frame>=selection.sourceIn&&frame<selection.sourceOut?selection:null;
      selectRange(mark?(current??mark):range??(picked?.sourceIn!=null?picked:expanded?current:null),expanded&&!range?frame:undefined);
    };
    element.onclick=event=>{if(event.detail>0)event.stopPropagation();};
    return element;
  }
  function favorite(row, enabled, mark) {
    const data={path:row.path,favorite:enabled,sourceIn:mark?.sourceIn??null,sourceOut:mark?.sourceOut??null};
    favoriteQueue=favoriteQueue.catch(()=>{}).then(async()=>{
      updateIndex(await request('/project-index/favorites','PUT',data));
      App.setStatus((enabled?'已收藏':'已取消收藏')+(data.sourceIn==null?'视频':'片段'),'live');
    }).catch(error=>App.setStatus(error.message,'error'));
  }
  function isHiddenSource(key) {
    return Array.isArray(index.hidden) && index.hidden.includes(key);
  }
  function setHidden(row, enabled, mark) {
    const key = sourceKey(row, mark);
    const data = {path:row.path, hidden:enabled, sourceIn:mark?.sourceIn??null, sourceOut:mark?.sourceOut??null};
    favoriteQueue = favoriteQueue.catch(()=>{}).then(async()=>{
      if (enabled && !showHidden && sourcePreview?.key === key) closeSource();
      updateIndex(await request('/project-index/hidden', 'PUT', data));
      App.setStatus(enabled ? '已隐藏片段' : '已取消隐藏片段', 'live');
    }).catch(error=>App.setStatus(error.message, 'error'));
  }
  async function recycleSource(row) {
    if (sourcePreview?.key === row.id || sourcePreview?.key?.startsWith(row.id + ':')) closeSource();
    const result = await request('/project-index/videos/' + encodeURIComponent(row.id), 'DELETE');
    if (result.undo) {
      recycleUndoStack.push(result.undo);
      if (recycleUndoStack.length > 20) recycleUndoStack.shift();
    }
    updateIndex(result);
    App.setStatus('已将「' + row.name + '」移到回收站 · Ctrl+Z 可撤销', 'live');
  }
  async function undoRecycle() {
    if (undoingRecycle || !recycleUndoStack.length) return;
    const undo = recycleUndoStack.pop();
    undoingRecycle = true;
    try {
      const result = await request('/project-index/videos/restore', 'POST', {undo});
      updateIndex(result);
      App.setStatus('已从回收站恢复「' + (undo.asset?.name || '视频') + '」', 'live');
    } catch (error) {
      recycleUndoStack.push(undo);
      throw error;
    } finally {
      undoingRecycle = false;
    }
  }
  function currentClip() {
    const doc=project.current();
    const range=doc?.clips.find(item=>item.id===CutEditor.selectedId());
    const row=doc?.assets.find(item=>item.id===range?.assetId);
    return row&&range?{row,range}:null;
  }
  function startProject(row, mark) {
    return run(async()=>{
      const name=await nameDialog('引用视频新建项目',row.name.replace(/\.[^.]+$/,''));
      if(!name)return;
      closeSource();
      const destination=folderId;
      await project.createFromVideo(name,row,mark?.sourceIn??0,mark?.sourceOut??row.totalFrames);
      if(destination&&project.current()?.name===name)await assign(project.current().id,destination);
    });
  }
  function mountPlayer() {
    if(player)return;
    player=text('div','','source-browser-preview');player.hidden=true;
    const heading=document.createElement('header');
    sourceHeader=text('strong','');
    heading.append(sourceHeader);
    sourceVideo=document.createElement('video');
    sourceVideo.preload='metadata';sourceVideo.playsInline=true;
    sourceVideo.addEventListener('loadedmetadata',()=>{
      if(!sourcePreview)return;
      sourceVideo.currentTime=sourcePreview.initialTime;
    });
    sourceVideo.addEventListener('seeked',()=>{
      paintFilmPlayhead?.(sourceVideo.currentTime);
      paintSourceTimecode(sourceVideo.currentTime);
    });
    sourceVideo.addEventListener('timeupdate',()=>{
      if(sourceVideo.seeking||!sourcePreview)return;
      paintFilmPlayhead?.(sourceVideo.currentTime);
      paintSourceTimecode(sourceVideo.currentTime);
      if(sourcePreview.end!=null)updateRangePlayback(sourceVideo.currentTime);
    });
    sourceVideo.addEventListener('play',()=>{
      if(sourcePreview)App._setPlayButtonIcon(true);
      if(sourcePreview&&sourceVideo.requestVideoFrameCallback&&sourceFrameRequest==null)
        sourceFrameRequest=sourceVideo.requestVideoFrameCallback(checkSourceFrame);
    });
    sourceVideo.addEventListener('pause',()=>{
      if(!sourceVideo.paused)return;
      if(sourcePreview)App._setPlayButtonIcon(false);
      if(sourceFrameRequest!=null){
        sourceVideo.cancelVideoFrameCallback(sourceFrameRequest);
        sourceFrameRequest=null;
      }
    });
    sourceVideo.addEventListener('error',()=>{
      if(sourcePreview)App.setStatus('浏览器无法直接播放这个视频格式','error');
    });
    sourceVideo.addEventListener('ended',()=>{
      if(sourcePreview?.projectId)finishPreviewClip();
    });
    player.append(heading,sourceVideo);
    new MutationObserver(placePlayer).observe($('preview-area'),{attributes:true,attributeFilter:['class']});
  }
  function updateRangePlayback(time) {
    if(sourcePreview?.end!=null&&time>=sourcePreview.end)finishPreviewClip();
  }
  function finishPreviewClip() {
    if(sourcePreview?.projectId&&projectClipIndex+1<projectClips.length){
      startPreviewClip(projectClips[++projectClipIndex]);
      return;
    }
    sourceVideo.pause();
    if(sourcePreview?.last!=null)sourceVideo.currentTime=sourcePreview.last;
  }
  function formatTimecode(seconds) {
    if (!Number.isFinite(seconds)) return '00:00.00';
    const ticks = Math.round(Math.max(0, seconds) * 100);
    const whole = Math.floor(ticks / 100);
    return String(Math.floor(whole / 60)).padStart(2, '0') + ':' +
      String(whole % 60).padStart(2, '0') + '.' +
      String(ticks % 100).padStart(2, '0');
  }
  function paintSourceTimecode(time) {
    const node = $('timecode');
    if (!node || !sourcePreview || !Number.isFinite(time)) return;
    let display = time;
    if (sourcePreview.projectId && projectClips.length) {
      let offset = 0;
      for (let i = 0; i < projectClipIndex; i++) {
        const clip = projectClips[i];
        offset += Math.max(0, sourceFrameSeconds(clip.row, clip.range.sourceOut) - sourceFrameSeconds(clip.row, clip.range.sourceIn));
      }
      display = offset + Math.max(0, time - (sourcePreview.start || 0));
    }
    node.textContent = formatTimecode(display);
  }
  function restoreTimelineTimecode() {
    const node = $('timecode');
    if (!node) return;
    if (App?.state?.fps > 0 && typeof App.updateTimecode === 'function') {
      App.updateTimecode(App.state.currentFrame || 0);
    } else {
      node.textContent = '00:00.00';
    }
  }
  function checkSourceFrame(_now,frame) {
    sourceFrameRequest=null;
    if(!sourcePreview)return;
    paintFilmPlayhead?.(frame.mediaTime);
    paintSourceTimecode(frame.mediaTime);
    const {last,end}=sourcePreview;
    if(end!=null&&frame.mediaTime>=last-(end-last)/2){
      finishPreviewClip();
    }else if(!sourceVideo.paused){
      sourceFrameRequest=sourceVideo.requestVideoFrameCallback(checkSourceFrame);
    }
  }
  function placePlayer() {
    if(!sourcePreview||!player)return;
    const panel=$('preview-area').classList.contains('layout-2col')?$('preview-detection'):$('preview-original');
    if(player.parentNode!==panel)panel.append(player);
  }
  function selectSource(row, mark, key=sourceKey(row,mark), {keepFilm=false, autoplay=true, frame}={}) {
    const time=frame==null?null:sourceFrameSeconds(row,frame);
    if(time!=null&&sourcePreview?.key===key&&sourceKey(row,sourcePreview.range)===sourceKey(row,mark)){
      sourcePreview.initialTime=time;
      if(sourceVideo.readyState)sourceVideo.currentTime=time;
      paintFilmPlayhead?.(time);
      paintSourceTimecode(time);
      return;
    }
    selectedProjectId=null;
    ++previewEpoch;
    projectClips=[];
    App.stopPlayback();
    mountPlayer();
    sourcePreview={key,range:mark};
    sourceHeader.textContent=(mark?'片段 · ':'原画 · ')+row.name;
    startPreviewClip({row,range:mark},autoplay,time);
    paintBrowserSelection(!keepFilm);
    paintFilmPlayhead?.(sourcePreview.initialTime);
  }
  function startPreviewClip({row,range}, autoplay=true, initialTime=null) {
    const current=sourcePreview;
    Object.assign(current,{
      start:sourceFrameSeconds(row,range?.sourceIn??0),
      end:range?sourceFrameSeconds(row,range.sourceOut):null,
      last:range?sourceFrameSeconds(row,range.sourceOut-1):null,
      initialTime:initialTime??sourceFrameSeconds(row,range?.sourceIn??0),
    });
    placePlayer();player.hidden=false;
    if(sourceFrameRequest!=null){
      sourceVideo.cancelVideoFrameCallback(sourceFrameRequest);
      sourceFrameRequest=null;
    }
    sourceVideo.pause();
    const url='/api/sequence/media?path='+encodeURIComponent(row.path);
    if(sourceVideo.getAttribute('src')!==url)sourceVideo.src=url;
    else if(Number.isFinite(sourceVideo.duration))sourceVideo.currentTime=current.initialTime;
    paintSourceTimecode(current.initialTime);
    if(autoplay)playPreview();
  }
  function playPreview(){
    const epoch=previewEpoch;
    void sourceVideo.play().catch(error=>{
      if(epoch===previewEpoch&&sourcePreview&&error.name!=='AbortError')
        App.setStatus(error.name==='NotAllowedError'?'请点击播放以预览原画':'原画视频无法播放','error');
    });
  }
  function projectSourceClips(doc) {
    const assets=new Map(doc.assets.map(asset=>[asset.id,asset]));
    return doc.clips.map(range=>({row:assets.get(range.assetId),range})).filter(clip=>clip.row);
  }
  async function previewProject(row) {
    closeSource();
    selectProject(row.id);
    App.stopPlayback();
    const epoch=previewEpoch;
    try{
      const active=project.current();
      const data=active?.id===row.id?{document:active}:await request('/projects/'+encodeURIComponent(row.id));
      if(epoch!==previewEpoch)return;
      projectClips=projectSourceClips(data.document);
      if(!projectClips.length){App.setStatus('此项目没有可播放的片段','live');return;}
      mountPlayer();
      sourcePreview={projectId:row.id};
      projectClipIndex=0;
      sourceHeader.textContent=data.document.name;
      startPreviewClip(projectClips[0]);
    }catch(error){
      if(epoch===previewEpoch)App.setStatus(error.message,'error');
    }
  }
  function closeSource() {
    ++previewEpoch;
    if(!sourcePreview)return;
    sourcePreview=null;projectClips=[];player.hidden=true;
    sourceVideo.pause();
    App._setPlayButtonIcon(false);
    sourceVideo.removeAttribute('src');sourceVideo.load();
    restoreTimelineTimecode();
    paintBrowserSelection();
  }
  function toggleSourcePlayback() {
    if(!sourcePreview)return false;
    if(sourceVideo.paused){
      if(sourcePreview.end!=null&&sourceVideo.currentTime>=sourcePreview.last){
        if(sourcePreview.projectId){projectClipIndex=0;startPreviewClip(projectClips[0]);return true;}
        sourceVideo.currentTime=sourcePreview.start;
      }else if(sourceVideo.ended)sourceVideo.currentTime=sourcePreview.start;
      playPreview();
    }else sourceVideo.pause();
    return true;
  }
  async function importLibraryVideo(path, name, mode = 'reference') {
    const body = {path, name, folderId, mode};
    if (mode === 'move' && project.current()?.id) body.projectId = project.current().id;
    const next=await request('/project-index/videos','POST',body);
    scope='all';filters=null;search.value='';
    updateIndex(next);
    const row=index.videos.find(item=>item.id===next.videoId);
    if(row){show(true);selectSource(row,null,sourceKey(row),{autoplay:false});}
  }
  function importSource(row, range) {
    run(async()=>{
      if(project.importing)return;
      const mode=await chooseMedia(row.name,false);
      if(!mode)return;
      closeSource();
      await project.importVideo(row.name,row.path,mode,undefined,range);
    });
  }
  function sourceMenu(event, target, row, mark, keepFilm=false) {
    const key=sourceKey(row,mark);
    if(sourcePreview?.key!==key)selectSource(row,mark,key,{keepFilm,autoplay:false});
    const range=sourcePreview.range;
    const marked=index.favorites.some(item=>item.id===sourceKey(row,range));
    const hidden=isHiddenSource(key);
    showMenu(event,target,[
      {label:range?'用此片段新建项目':'用此视频新建项目',action:()=>startProject(row,range)},
      ...(project.current()&&!range?[{label:'引用到当前项目',action:()=>run(async()=>{
        closeSource();
        await project.importVideo(row.name,row.path,'reference');
      })}]:[]),
      revealItem('/project-index/videos/'+encodeURIComponent(row.id)),
      {label:marked?'取消收藏 · U':'收藏 · F',action:()=>favorite(row,!marked,range)},
      {label:hidden?'取消隐藏':'隐藏片段',action:()=>setHidden(row,!hidden,mark)},
      ...(!mark?[{label:'移到回收站',danger:true,action:()=>run(()=>recycleSource(row))}]:[])
    ],row.name+'的操作');
  }
  function sourceKeydown(event, row, range, menu) {
    const shortcut=event.key.toLowerCase();
    if(!event.isComposing&&!event.repeat&&!event.ctrlKey&&!event.altKey&&!event.metaKey&&!event.shiftKey&&['f','u'].includes(shortcut)){
      event.preventDefault();event.stopPropagation();favorite(row,shortcut==='f',range);
    }else if(event.key==='Enter'&&!event.isComposing&&!event.repeat){
      event.preventDefault();event.stopPropagation();importSource(row,range);
    }else if(event.key==='ContextMenu'||event.shiftKey&&event.key==='F10')menu(event);
  }
  function sourceEntry(row, mark, compact=false) {
    const key=sourceKey(row,mark), isFavorite=index.favorites.some(item=>item.id===key), isHidden=isHiddenSource(key);
    const entry=button('',null,(compact?'project-browser-table__entry':'project-library__entry')+' library-source'+(isHidden?' library-source--hidden':''));
    entry.dataset.sourceKey=key;
    const name=mark?.sourceIn==null ? row.name : row.name+' · '+duration(sourceFrameSeconds(row,mark.sourceIn))+'–'+duration(sourceFrameSeconds(row,mark.sourceOut));
    const summary=duration(sourceFrameSeconds(row,(mark?.sourceOut??row.totalFrames)-(mark?.sourceIn??0)))+(isFavorite?' · 已收藏':'')+(isHidden?' · 已隐藏':'');
    const details=text('span','');
    details.append(text('strong',name),text('small',summary));
    const selectedRange=()=>sourcePreview?.key===key?sourcePreview.range:mark;
    if(compact)entry.append(listIcon('film'),text('span',name));
    else entry.append(strip(row,mark,selectedRange(),range=>{
        entry.focus({preventScroll:true});
        selectSource(row,range,key);
      }),details);
    if(!compact)entry.title=name+' · 双击导入时间线 · F 收藏 · U 取消收藏';
    entry.setAttribute('aria-keyshortcuts','F U');
    if(!selectedProjectId&&sourcePreview?.key===key)entry.setAttribute('aria-current','true');
    entry.onclick=event=>{if(event.detail<2){entry.focus({preventScroll:true});selectSource(row,mark);}};
    entry.ondblclick=()=>importSource(row,selectedRange());
    const menu=event=>sourceMenu(event,entry,row,mark);
    entry.onkeydown=event=>sourceKeydown(event,row,selectedRange(),menu);
    entry.oncontextmenu=menu;
    return entry;
  }
  function listIcon(name) {
    const image=document.createElement('img');
    image.alt='';
    image.src='icons/'+name+'.svg';
    return image;
  }
  function projectDetails(row, name) {
    const details=text('span','','project-library__details');
    const location=search.value.trim()&&!folderId&&index.folders.find(item=>item.id===index.locations[row.id]);
    details.append(projectNameNode(row,name,'strong'),text('small',location?.name||(row.models??0)+' 模型 · '+(row.assets??0)+' 视频'));
    if(row.duration>0)details.append(text('small',duration(row.duration)));
    return details;
  }
  function selectProject(id) {
    if(selectedProjectId===id)return;
    selectedProjectId=id;
    paintBrowserSelection();
  }
  function paintBrowserSelection(repaintFilm=true) {
    // A preview selection keeps the clicked row mounted for the second click.
    for(const entry of document.querySelectorAll('#sidebar [data-project-key],#sidebar .library-source')){
      const sourceSelected=!selectedProjectId&&Boolean(sourcePreview?.key)&&entry.dataset.sourceKey===sourcePreview.key;
      if(selectedProjectId&&entry.dataset.projectKey===selectedProjectId||sourceSelected)entry.setAttribute('aria-current','true');
      else entry.removeAttribute('aria-current');
      const strip=entry.querySelector('.library-source__strip');
      if(strip)stripSelections.get(strip)?.(sourceSelected?sourcePreview.range:null);
    }
    if(listMode&&repaintFilm)updateListFilm?.();
  }
  function projectMenu(event, target, row, name) {
    if(selectedProjectId!==row.id){closeSource();selectProject(row.id);}
    showMenu(event,target,[
      {label:'重命名',action:()=>run(()=>rename(row))},
      {label:'移动到文件夹…',disabled:!indexAvailable,action:()=>run(()=>move(row))},
      {label:'删除项目（移到回收站）',danger:true,action:()=>run(()=>deleteProject(row))}
    ],name+'的操作');
  }
  function projectEntry(row, active, compact=false) {
    const isActive=row.id===active?.id, name=isActive?active.name:row.name;
    const open=()=>run(async()=>{
      closeSource();
      if(project.current()?.id!==row.id)await project.open(row.id);
    });
    const entry=button('',event=>{if(event.detail<2)void previewProject(row);},(compact?'project-browser-table__entry':'project-library__entry')+' library-project');
    entry.dataset.projectKey=row.id;
    if(compact)entry.append(listIcon('clapperboard'),projectNameNode(row,name,'span','dblclick'));
    else entry.append(cover(row),projectDetails(row,name));
    if(!compact)entry.title=name+' · 双击打开';
    entry.setAttribute('aria-haspopup','menu');
    if(row.id===selectedProjectId)entry.setAttribute('aria-current','true');
    entry.ondblclick=open;
    entry.addEventListener('keydown',event=>{
      if(event.key!=='Enter'||event.isComposing||event.repeat)return;
      event.preventDefault();
      event.stopPropagation();
      selectProject(row.id);
      open();
    });
    bindMenu(entry,event=>projectMenu(event,entry,row,name));
    return entry;
  }
  function mediaDuration({row,mark}) {
    return row.totalFrames==null
      ? row.duration??0
      : sourceFrameSeconds(row,(mark?.sourceOut??row.totalFrames)-(mark?.sourceIn??0));
  }
  function durationTime(item) {
    const seconds=Math.max(0,Math.floor(mediaDuration(item))||0);
    return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60]
      .map(value=>String(value).padStart(2,'0')).join(':');
  }
  function renderBrowserList(projects, videos, ranges, active) {
    const host=$('project-browser-list-rows');
    const focused=document.activeElement?.dataset;
    const compare=(a,b)=>sortDirection*(sortBy==='duration'?mediaDuration(a)-mediaDuration(b):a.row.name.localeCompare(b.row.name,'zh-CN'));
    const entries=[...videos.map(row=>({row})),...ranges].sort(compare);
    const projectGroup=$('project-browser-project-group'), clipGroup=$('project-browser-clip-group');
    const groupRow=(group,label,count)=>{
      const line=text('tr','','project-browser-table__group'), cell=text('td','');
      cell.colSpan=2;
      const toggle=button('',()=>{
        group.open=!group.open;
        renderBrowserList(projects,videos,ranges,active);
      },'project-browser-table__disclosure');
      toggle.dataset.groupToggle=group.id;
      toggle.setAttribute('aria-expanded',String(group.open));
      toggle.append(listIcon('chevron-right'),text('span',label),text('small','('+count+')'));
      cell.append(toggle);
      line.append(cell);
      return line;
    };
    const makeRow=(entry,time,range)=>{
      const line=text('tr','',range?'project-browser-table__range':'');
      const cell=text('td','');
      cell.append(entry);
      line.append(cell,text('td',time));
      return line;
    };
    const sourceLine=item=>makeRow(sourceEntry(item.row,item.mark,true),durationTime(item),item.mark);
    const lines=[groupRow(projectGroup,'项目',projects.length)];
    if(projectGroup.open)lines.push(...projects.map(row=>({row})).sort(compare).map(item=>
      makeRow(projectEntry(item.row,active,true),durationTime(item))));
    lines.push(groupRow(clipGroup,'片段',entries.length));
    const favoriteOnly=scope==='favorite'||filters?.rating==='favorite';
    for(const item of clipGroup.open?entries:[]){
      const line=sourceLine(item);
      lines.push(line);
      if(item.mark||favoriteOnly)continue;
      const marked=index.favorites.filter(mark=>mark.videoId===item.row.id&&mark.sourceIn!=null&&(showHidden||!isHiddenSource(sourceKey(item.row,mark))))
        .sort((a,b)=>a.sourceIn-b.sourceIn||a.sourceOut-b.sourceOut);
      if(!marked.length)continue;
      const expanded=openedRanges.has(item.row.id);
      const toggle=button('',()=>{
        if(!openedRanges.delete(item.row.id))openedRanges.add(item.row.id);
        renderBrowserList(projects,videos,ranges,active);
      },'project-browser-table__expand');
      toggle.dataset.rangeToggle=item.row.id;
      toggle.setAttribute('aria-label',item.row.name+'的收藏片段');
      toggle.setAttribute('aria-expanded',String(expanded));
      toggle.append(listIcon('chevron-right'));
      line.firstChild.prepend(toggle);
      if(expanded)lines.push(...marked.map(mark=>sourceLine({row:item.row,mark})));
    }
    host.replaceChildren(...lines);
    const next=[...host.querySelectorAll('button')].find(node=>{
      const {sourceKey,projectKey,rangeToggle,groupToggle}=node.dataset;
      return sourceKey&&sourceKey===focused?.sourceKey||projectKey&&projectKey===focused?.projectKey||
        rangeToggle&&rangeToggle===focused?.rangeToggle||groupToggle&&groupToggle===focused?.groupToggle;
    });
    if(next)next.focus({preventScroll:true});
    else if(focused?.sourceKey)$('project-sort-name').focus({preventScroll:true});
    $('project-browser-list-count').textContent=(projects.length+entries.length)+' 项';
    for(const key of ['name','duration']){
      const header=$('project-sort-'+key);
      header.parentElement.setAttribute('aria-sort',sortBy===key?(sortDirection===1?'ascending':'descending'):'none');
      header.lastElementChild.textContent=sortBy===key?(sortDirection===1?'⌃':'⌄'):'';
    }

    updateListFilm=()=>renderBrowserFilm(host,projects,entries,videos,active);
    updateListFilm();
  }
  function renderBrowserFilm(host, projects, entries, videos, active) {
    const film=$('project-browser-film');
    const focusedKey=film.contains(document.activeElement)?film.dataset.sourceKey:null;
    delete film.dataset.sourceKey;
    paintFilmPlayhead=null;
    for(const oldStrip of film.querySelectorAll('.library-source__strip'))stripResize.unobserve(oldStrip);
    const visibleSource=sourcePreview&&entries.find(({row,mark})=>sourceKey(row,mark)===sourcePreview.key);
    const expandedSource=sourcePreview&&!visibleSource&&videos.find(row=>openedRanges.has(row.id)&&
      sourcePreview.range&&sourceKey(row,sourcePreview.range)===sourcePreview.key);
    const selectedProject=projects.find(row=>row.id===selectedProjectId);
    const source=selectedProject?null:visibleSource||(expandedSource?{row:expandedSource,mark:sourcePreview.range}:entries[0]);
    film.classList.toggle('project-browser-film--source',Boolean(source));
    if(source){
      const {row,mark}=source, key=sourceKey(row,mark);
      film.dataset.sourceKey=key;
      const selected=sourcePreview?.key===key?sourcePreview.range:null;
      const select=(range,frame)=>{
        focusTarget.focus({preventScroll:true});
        stripSelections.get(thumbnail)?.(range);
        selectSource(row,range,key,{keepFilm:true,frame,autoplay:sourcePreview?.key!==key||!sourceVideo.paused});
      };
      const thumbnail=strip(row,mark,selected,select,{expanded:true});
      const range=()=>sourcePreview?.key===key?sourcePreview.range:mark;
      thumbnail.ondblclick=()=>importSource(row,range());
      const caption=text('figcaption',row.name,'project-browser-film__caption');
      let focusTarget=thumbnail;
      if(mark){
        const preview=button('',event=>{if(event.detail<2)select(mark);},'project-browser-film__range');
        preview.ondblclick=event=>{if(event.target===preview)importSource(row,mark);};
        preview.setAttribute('aria-label','预览 '+row.name+' 的收藏片段');
        preview.append(thumbnail);
        focusTarget=preview;
        film.replaceChildren(preview,caption);
      }else{
        thumbnail.tabIndex=0;
        thumbnail.setAttribute('role','group');
        thumbnail.setAttribute('aria-label',row.name+'的胶片条');
        film.replaceChildren(thumbnail,caption);
      }
      const menu=event=>sourceMenu(event,focusTarget,row,mark,true);
      focusTarget.oncontextmenu=menu;
      focusTarget.onkeydown=event=>sourceKeydown(event,row,range(),menu);
      focusTarget.setAttribute('aria-keyshortcuts','F U');
      if(focusedKey===key)focusTarget.focus({preventScroll:true});
      if(sourcePreview?.key===key)paintFilmPlayhead?.(sourceVideo.readyState?sourceVideo.currentTime:sourcePreview.initialTime);
    }else if(selectedProject){
      const preview=text('figcaption','','project-browser-film__project library-project');
      preview.setAttribute('aria-current','true');
      const name=active?.id===selectedProject.id?active.name:selectedProject.name;
      preview.append(cover(selectedProject),projectDetails(selectedProject,name));
      preview.oncontextmenu=event=>{
        const target=[...host.querySelectorAll('.library-project')].find(item=>item.dataset.projectKey===selectedProject.id);
        projectMenu(event,target??preview,selectedProject,name);
      };
      film.replaceChildren(preview);
    }else film.replaceChildren(text('figcaption','暂无素材'));
  }
  function render() {
    const active = project.current();
    if (active?.id !== activeId) {
      activeId = active?.id;
      selectedProjectId=activeId??null;
      if(sourcePreview)closeSource();
    }
    const folder = index.folders.find(item => item.id === folderId);
    const scopeNames={video:'所有视频',projects:'项目',favorite:'个人收藏'};
    const heading=folder?.name||scopeNames[scope]||smart.find(item=>item.id===scope)?.name;
    $('project-library-path').hidden = !heading;
    $('project-library-current').hidden = !heading;
    $('project-library-current').textContent = heading || '';
    $('project-folder-new').hidden = !indexAvailable;
    const filterBtn = $('project-library-filter');
    filterBtn.setAttribute('aria-pressed', String(showHidden));
    const filterLabel = showHidden ? '恢复隐藏已隐藏片段（当前显示中）' : '显示已隐藏片段';
    filterBtn.setAttribute('aria-label', filterLabel);
    filterBtn.title = filterLabel;
    const query = search.value.trim().toLocaleLowerCase();
    const matches = name => name.toLocaleLowerCase().includes(query);
    const inScope=row=>scope!=='all'||query&&!folder||(index.locations[row.id]||null)===(folder?.id||null);
    const hiddenSet = new Set(index.hidden || []);
    const visibleProjects=listing.filter(row=>!pendingRemovals.has(row.id));
    const projects = ['favorite','video'].includes(scope)||filters?.kind==='video'||filters?.used||filters?.rating?
      []:visibleProjects.filter(row => matches(row.name)&&inScope(row));
    const videos=(index.videos||[]).filter(row=>matches(row.name));
    const used=new Set(visibleProjects.flatMap(row=>row.sourceIds||[]));
    const marks=new Set((index.favorites||[]).map(mark=>mark.id));
    const matchesUsed=id=>!filters?.used||used.has(id)===(filters.used==='used');
    const videoRows=scope==='projects'||filters?.kind==='projects'?[]:videos.filter(row=>inScope(row)&&matchesUsed(row.id)&&
      (showHidden||!hiddenSet.has(row.id))&&
      (scope==='favorite'||filters?.rating==='favorite'?marks.has(row.id):filters?.rating==='unmarked'?!marks.has(row.id):true));
    const ranges=scope==='favorite'||filters?.rating==='favorite'&&filters.kind!=='projects'?(index.favorites||[]).filter(mark=>mark.sourceIn!=null&&matchesUsed(mark.videoId))
      .map(mark=>({mark,row:videos.find(item=>item.id===mark.videoId)})).filter(item=>item.row&&(showHidden||!hiddenSet.has(sourceKey(item.row,item.mark)))):[];
    const key = JSON.stringify([query,scope,filters,folderId,activeId,active?.name,selectedProjectId,sourcePreview,projects,videoRows,ranges,index,indexAvailable,listMode,sortBy,sortDirection,showHidden]);
    if (key === renderKey) return;
    renderKey = key;
    const focusKey=document.activeElement?.dataset.sourceKey;
    $('project-collection-all').setAttribute('aria-pressed',String(scope==='all'&&!folder));
    $('project-collection-presets').replaceChildren(
      ...Object.entries(scopeNames).map(([key,name])=>collection(name,scope===key,()=>setScope(key))),
      ...smart.map(item=>collection(item.name,scope===item.id,()=>useSmart(item)))
    );
    $('project-collection-folders').replaceChildren(...index.folders.map(item=>collection(item.name,folderId===item.id,()=>openLibrary(item.id))));
    stripResize.disconnect();
    if(listMode){
      renderBrowserList(projects,videoRows,ranges,active);
      return;
    }
    const projectHost=$('project-browser-projects'), videoHost=$('project-browser-videos'), rangeHost=$('project-browser-ranges');
    const projectFocus=document.activeElement?.dataset.projectKey;
    projectHost.replaceChildren(...projects.map(row=>projectEntry(row,active)));
    videoHost.replaceChildren();rangeHost.replaceChildren();
    for(const row of videoRows)videoHost.append(sourceEntry(row));
    for(const item of ranges)rangeHost.append(sourceEntry(item.row,item.mark));
    $('project-count').textContent='('+projects.length+')';
    $('source-count').textContent='('+(videoRows.length+ranges.length)+')';
    for(const [host,count,label] of [[projectHost,projects.length,'项目'],[videoHost,videoRows.length+ranges.length,'片段']])
      if(!count)host.append(text('p','暂无'+label,'project-library__message'));
    if(focusKey){
      const next=[...rows.querySelectorAll('[data-source-key]')].find(button=>button.dataset.sourceKey===focusKey);
      if(next)next.focus({preventScroll:true});
      else if(scope==='favorite')videoHost.parentElement.querySelector('summary').focus({preventScroll:true});
    }
    if(projectFocus)[...projectHost.children].find(entry=>entry.dataset.projectKey===projectFocus)?.focus({preventScroll:true});
  }
  async function refresh() {
    const epoch = ++listRequest;
    const version = indexVersion;
    try {
      const [{projects}, projectIndex] = await Promise.all([request('/projects'),request('/project-index').catch(()=>null)]);
      if (epoch === listRequest) {
        listing = projects;
        if(selectedProjectId!==activeId&&!listing.some(row=>row.id===selectedProjectId))selectedProjectId=null;
        if (projectIndex?.folders && projectIndex.locations) {
          if (version === indexVersion) index = projectIndex;
          indexAvailable = true;
        }
        render();
      }
    } catch (error) {
      if (epoch === listRequest) App.setStatus(error.message, 'error');
    }
  }
  function chooseClipboardMedia(label) {
    return choose('视频导入方式', (host, finish) => {
      const targetText = project.current()?.id
        ? '后台通过 FastCopy 移动到工作区当前项目目录，原位置文件会移除。'
        : '后台通过 FastCopy 移动到工作区素材目录，原位置文件会移除。';
      const options = [
        ['reference', '引用原文件', '节省空间，保留原路径。内容按哈希绑定，后续改路径也可复用分析。'],
        ['move', '移动到工作区（FastCopy）', targetText]
      ];
      host.append(label);
      for (const [value, text, help] of options) {
        const option = button(text, () => finish(value), 'btn btn--quiet project-choice__option');
        const detail = document.createElement('small');
        detail.textContent = help;
        option.append(detail);
        host.append(option);
      }
    });
  }
  function chooseMedia(label, browserFile) {
    return choose('视频导入方式', (host, finish) => {
      const options = [
        ['reference', '引用原文件', '节省空间。原文件改名或移动后，需要重新链接。'],
        ['copy', '复制到项目文件夹', '保留原文件，项目副本会占用额外空间。'],
        ['move', '移动到项目文件夹', '原位置的文件会移除。依赖原路径的其他应用可能找不到它。']
      ];
      host.append(label);
      if (browserFile) host.append('浏览器只提供上传文件。要引用或移动，请从「浏览本机视频」选择原文件。');
      for (const [value, text, help] of options) {
        if (browserFile && value !== 'copy') continue;
        const option = button(text, () => finish(value), 'btn btn--quiet project-choice__option');
        const detail = document.createElement('small');
        detail.textContent = help;
        option.append(detail);
        host.append(option);
      }
      if (browserFile) host.append(button('浏览本机视频…', () => finish('browse')));
    });
  }
  toggle.onclick = rootMenu;
  bindMenu(toggle, rootMenu);
  $('project-library-root').onclick = () => openLibrary();
  $('project-folder-new').onclick = () => run(addFolder);
  $('project-library-filter').onclick = () => {
    showHidden = !showHidden;
    render();
  };
  $('project-library-toggle').onclick = () => show($('sidebar').hidden);
  $('project-collection-all').onclick = () => openLibrary();
  const collectionDisclosure=$('project-collections-disclosure'), collectionChildren=$('project-collections-children');
  collectionDisclosure.onclick=()=>{
    collectionChildren.hidden=!collectionChildren.hidden;
    collectionDisclosure.setAttribute('aria-expanded',String(!collectionChildren.hidden));
  };
  const collections=$('project-collections');
  const clipboardMenu=event=>showMenu(event,event.target.closest('button,summary')||collections,[
    {label:'从剪贴板导入视频',action:()=>App.openFromClipboard()}
  ],'资源库操作');
  collections.oncontextmenu=clipboardMenu;
  collections.onkeydown=event=>{
    if(event.key==='ContextMenu'||event.shiftKey&&event.key==='F10')clipboardMenu(event);
  };
  search.oninput = render;
  const modeButton=$('project-browser-view'), listPane=$('project-browser-list'), listGrip=$('project-browser-list-grip');
  rows.oncontextmenu=listPane.oncontextmenu=rootMenu;
  function syncMode(){
    modeButton.setAttribute('aria-pressed',String(listMode));
    modeButton.title=listMode?'切换到卡片模式':'切换到列表模式';
    rows.hidden=listMode;
    listPane.hidden=!listMode;
  }
  syncMode();
  modeButton.onclick=()=>{
    listMode=!listMode;
    try{localStorage.setItem(viewKey,listMode?'list':'cards');}catch{}
    syncMode();render();
  };
  for(const key of ['name','duration'])$('project-sort-'+key).onclick=()=>{
    sortDirection=key===sortBy?-sortDirection:1;
    sortBy=key;
    render();
  };
  const browserFilm=$('project-browser-film');
  const minFilmHeight=parseFloat(getComputedStyle(listPane).getPropertyValue('--browser-film-min-height'));
  const maxFilmHeight=()=>Math.max(minFilmHeight,listPane.clientHeight*.7);
  const filmSizeObserver=new ResizeObserver(()=>{
    if(!listPane.clientHeight)return;
    listGrip.setAttribute('aria-valuemin',minFilmHeight);
    listGrip.setAttribute('aria-valuemax',Math.round(maxFilmHeight()));
    listGrip.setAttribute('aria-valuenow',browserFilm.offsetHeight);
  });
  filmSizeObserver.observe(listPane);
  filmSizeObserver.observe(browserFilm);
  function resizeList(height){
    const size=Math.max(minFilmHeight,Math.min(maxFilmHeight(),height));
    listPane.style.setProperty('--browser-film-height',size+'px');
  }
  let listPointer;
  listGrip.onpointerdown=event=>{
    if(event.button!==0)return;
    listPointer={id:event.pointerId,offset:event.clientY-listGrip.getBoundingClientRect().top};
    listGrip.setPointerCapture(event.pointerId);
  };
  window.addEventListener('pointermove',event=>{
    if(event.pointerId!==listPointer?.id)return;
    const bounds=listPane.getBoundingClientRect();
    if(bounds.height)resizeList(event.clientY-listPointer.offset-bounds.top);
  });
  for(const type of ['pointerup','pointercancel'])window.addEventListener(type,event=>{
    if(event.pointerId===listPointer?.id)listPointer=undefined;
  });
  listGrip.onkeydown=event=>{
    if(!['ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
    event.preventDefault();
    event.stopPropagation();
    if(event.key==='Home')resizeList(minFilmHeight);
    else if(event.key==='End')resizeList(maxFilmHeight());
    else resizeList(browserFilm.offsetHeight+(event.key==='ArrowUp'?-8:8));
  };
  document.addEventListener('pointerdown',event=>{
    if(!event.target.closest('#timeline,#edit-bar'))return;
    if(document.activeElement?.closest('.library-source,#project-browser-film'))document.activeElement.blur();
    if(event.target.closest('#timeline'))closeSource();
  },true);
  document.addEventListener('keydown',event=>{
    if((event.ctrlKey||event.metaKey)&&!event.shiftKey&&!event.altKey&&!event.isComposing&&event.key.toLowerCase()==='z'){
      if(!recycleUndoStack.length||document.querySelector('dialog[open],.export-layer:not([hidden]),.timeline-ctx-menu'))return;
      const target=event.target;
      if(target&&(target.isContentEditable||['INPUT','TEXTAREA','SELECT'].includes(target.tagName)))return;
      const inSidebar=Boolean(document.activeElement?.closest('#sidebar')||target?.closest?.('#sidebar'));
      const timelineEmpty=$('cut-undo')?.disabled!==false;
      if(inSidebar||Boolean(sourcePreview)||timelineEmpty){
        event.preventDefault();
        event.stopPropagation();
        run(undoRecycle);
      }
    }
  },true);
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&sourcePreview&&!event.defaultPrevented&&!document.querySelector('dialog[open],.timeline-ctx-menu'))closeSource();
  });
  window.ProjectSidebar = {render,refresh,chooseMedia,chooseClipboardMedia,show,importLibraryVideo,closeSource,toggleSourcePlayback,
    newProjectFromClip(){const selected=currentClip();if(selected)startProject(selected.row,selected.range);}};
  document.addEventListener('DOMContentLoaded', () => {
    if (matchMedia('(max-width:700px)').matches) show(false);
    const grip=$('project-manager-grip'), app=$('app'), sidebar=$('sidebar');
    const collectionsGrip=$('project-collections-grip'), collectionsWidthKey='ms-project-collections-width';
    const collectionsWidth=()=> (collections.hidden ? $('model-collections') : collections).offsetWidth;
    const metrics=getComputedStyle(app);
    const navMin=parseFloat(metrics.getPropertyValue('--library-nav-min-width'));
    const browserMin=parseFloat(metrics.getPropertyValue('--library-browser-min-width'));
    const previewReserve=parseFloat(metrics.getPropertyValue('--library-preview-reserve'));
    const libraryMin=navMin+browserMin+1;
    const updateWidthGrips=()=>{
      if(!sidebar.clientWidth)return;
      const navMax=Math.max(navMin,sidebar.clientWidth-Math.min(browserMin,sidebar.clientWidth*.6));
      collectionsGrip.setAttribute('aria-valuemax',String(Math.round(navMax)));
      collectionsGrip.setAttribute('aria-valuenow',String(collectionsWidth()));
      grip.setAttribute('aria-valuemax',String(Math.max(libraryMin,app.clientWidth-previewReserve)));
      grip.setAttribute('aria-valuenow',String(sidebar.offsetWidth));
    };
    function bindWidthGrip(handle, widthOf, target, property, storageKey) {
      let drag;
      const setWidth=value=>{
        target.style.setProperty(property,Math.round(value)+'px');
        updateWidthGrips();
      };
      const save=()=>{try{localStorage.setItem(storageKey,String(widthOf()));}catch{}};
      try{const width=Number(localStorage.getItem(storageKey));if(width>0)setWidth(width);}catch{}
      handle.onpointerdown=event=>{
        if(event.button!==0)return;
        drag={pointer:event.pointerId,x:event.clientX,width:widthOf()};
        handle.setPointerCapture(event.pointerId);
      };
      window.addEventListener('pointermove',event=>{
        if(drag?.pointer===event.pointerId)setWidth(drag.width+event.clientX-drag.x);
      });
      for(const type of ['pointerup','pointercancel'])window.addEventListener(type,event=>{
        if(drag?.pointer!==event.pointerId)return;
        drag=null;
        save();
      });
      handle.onkeydown=event=>{
        if(!['ArrowLeft','ArrowRight'].includes(event.key))return;
        event.preventDefault();
        event.stopPropagation();
        setWidth(widthOf()+(event.key==='ArrowLeft'?-12:12));
        save();
      };
    }
    grip.setAttribute('aria-valuemin',String(libraryMin));
    bindWidthGrip(collectionsGrip,collectionsWidth,sidebar,'--collections-width',collectionsWidthKey);
    bindWidthGrip(grip,()=>sidebar.offsetWidth,app,'--library-width','ms-project-library-width');
    new ResizeObserver(updateWidthGrips).observe(sidebar);
    const ruler=document.querySelector('.timeline-ruler');
    ruler.oncontextmenu=event=>{
      const selected=currentClip();
      showMenu(event,ruler,[
        ...(selected?[{label:'从选中片段新建项目',action:()=>startProject(selected.row,selected.range)}]:[]),
        {label:'新建空项目',action:()=>run(async()=>{
          const name=await nameDialog('新建项目');
          if(!name)return;
          closeSource();await project.create(name);await project.save();
        })}
      ],'时间线项目操作');
    };
    render();
    void refresh();
  });
})();
