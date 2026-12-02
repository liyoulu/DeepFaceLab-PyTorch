/* One source-scoped identity policy for preview, export and diagnostics. */
(function(){
  'use strict';
  const policy={
    _path:'',_settings:null,_prepared:null,_models:[],
    useDocument(doc,fromSaved=false){
      if(!doc?.assets?.some(a=>a.path===App.state.videoPath))return;
      const state=App.state;
      if(!doc.peoplePolicyVersion){
        // Freeze legacy effective bindings once; old browser records stay untouched.
        const one=Object.keys(state.selectedModels||{}),groups=new Map();
        for(const [key,ref] of Object.entries(this.personReferences())){
          const pid=ref.person_id;let p=groups.get(pid);
          const binding=Object.hasOwn(state.faceModelMap||{},key)?state.faceModelMap[key]:(one.length===1?one[0]:'');
          if(!p){p={id:pid,name:ref.person_label||'人物 '+(groups.size+1),model:binding||'',references:[]};groups.set(pid,p);}
          if(!Object.hasOwn(state.faceModelMap||{},key)&&one.length!==1)p.bindingUnresolved=true;
          if(p.model!==(binding||''))throw Error('旧人物的参考绑定存在冲突，请先检查人物设置');
          p.references.push({...ref,key});
        }
        if(!doc.people.length)doc.people=[...groups.values()];
        doc.identityScope=fromSaved||groups.size||this._legacyPeoplePath===state.videoPath?this.settings().scope:'selected';doc.identityThreshold=this.settings().threshold;doc.defaultModel=state.modelKey||state.loadedModel||'';doc.peoplePolicyVersion=1;
      }
      const db={},mapping={};
      for(const p of doc.people)for(const [i,ref] of (p.references||[]).entries()){
        ref.assetId||=doc.assets[0].id;ref.frame??=Number(String(ref.key||'0_0').split(':').at(-1).split('_')[0]);ref.face??=Number(String(ref.key||'0_0').split(':').at(-1).split('_')[1])||0;
        if(!ref.key)ref.key=ref.frame+'_'+ref.face+(ref.trackId?':'+ref.trackId+'_'+i:'');
        if(doc.assets.length>1&&!ref.key.startsWith(ref.assetId+':'))ref.key=ref.assetId+':'+ref.key;
        db[ref.key]={...ref,person_id:p.id,person_label:p.name};mapping[ref.key]=p.model||'';
      }
      state.faceDatabase=db;state.faceModelMap=mapping;this._settings=this.settings();this._settings.scope=doc.identityScope||'selected';
    },
    edit(label,change,activatePolicy=false){
      const state=App.state,draft={db:JSON.parse(JSON.stringify(this.personReferences())),mapping:{...state.faceModelMap},unresolved:new Set((window.CutEditor?.identityDocument?.()?.people||[]).filter(p=>p.bindingUnresolved).map(p=>p.id))};
      try{
        change(draft);const groups=new Map();
        for(const [key,ref] of Object.entries(draft.db)){
          let p=groups.get(ref.person_id);const model=draft.mapping[key]||'';
          if(!p){p={id:ref.person_id,name:ref.person_label||'人物 '+(groups.size+1),model,references:[]};if(draft.unresolved.has(p.id))p.bindingUnresolved=true;groups.set(p.id,p);}
          if(p.model!==model)throw Error('同一人物的参考必须使用相同的处理方式');p.references.push({...ref,key});
        }
        if(!window.CutEditor?.identityDocument?.())throw Error('请先载入视频，再设置人物');
        const changed=CutEditor.editIdentity(label,[...groups.values()],activatePolicy);
        if(!changed)return false;
        this._prepared=null;App._saveState();App.renderFaceSection();
        if(window.ExportFlow?.state.currentStep===2)ExportFlow._renderSummary();
        return true;
      }catch(error){App.setStatus(error.message,'error');return false;}
    },
    settings(){
      const path=App.state.videoPath||'';
      if(path!==this._path||!this._settings){
        this._path=path;this._prepared=null;
        let saved={};try{saved=JSON.parse(localStorage.getItem('ms-identity-v1:'+path)||'{}');}catch(_){}
        this._settings={scope:saved.scope==='selected'?'selected':'all',threshold:Number(saved.threshold)||.5};
      }
      const doc=window.CutEditor?.identityDocument?.();
      if(doc?.peoplePolicyVersion){this._settings.scope=doc.identityScope||'selected';this._settings.threshold=doc.identityThreshold??.5;}
      return this._settings;
    },
    save(){localStorage.setItem('ms-identity-v1:'+this._path,JSON.stringify(this._settings));},
    sync(){
      const settings=this.settings(),input=document.getElementById('identity-threshold');
      const needsReferences=(App.state.cutSegments||[]).some(s=>s.mode!=='original'&&['multi','unknown'].includes(s.person_mode));
      if(input){input.value=settings.threshold.toFixed(2);input.disabled=!needsReferences&&settings.scope!=='selected';}
    },
    changed(){
      const threshold=Math.max(.3,Math.min(.9,Number(document.getElementById('identity-threshold').value)||.5));
      window.CutEditor?.setIdentityThreshold(threshold);this._prepared=null;this.sync();
      // 三层签名的人话版：阈值属于判定层，消费期即时重算（重放），永不要求重扫。
      App.setStatus('阈值已生效：预览与导出即时按新阈值重算，无需重新分析','live');
      if(window.ExportFlow?.state.currentStep===2)ExportFlow._renderSummary();
    },
    personReferences(){
      const db=App.state.faceDatabase||{};
      for(const [key,value] of Object.entries(db)){
        if(Array.isArray(value))db[key]={embedding:value,person_id:crypto.randomUUID()};
        else if(!value||typeof value!=='object')db[key]={person_id:crypto.randomUUID()};
        else if(!value.person_id)value.person_id=crypto.randomUUID();
      }
      return db;
    },
    async models(){
      if(!this._modelsLoaded){
        if(!this._modelsRequest)this._modelsRequest=(async()=>{const result=await fetch('/api/library/models');if(!result.ok)throw Error('模型目录读取失败');const data=await result.json();this._models=Array.isArray(data)?data:data.models||[];this._modelsLoaded=true;return this._models;})();
        try{await this._modelsRequest;}finally{this._modelsRequest=null;}
      }
      return this._models;
    },
    async requireOriginalPeopleBackend(){
      if(this._originalPeopleBackend)return;
      const features=window.API?.getExportFeatures?await API.getExportFeatures():await (await fetch('/api/export/features')).json();
      if(features.people_policy<2||!features.people_policy)throw Error('当前后台尚未加载人物原画规则；请更新换脸服务后预览或导出，人物设置已保留');
      this._originalPeopleBackend=true;
    },
    // 人物是唯一的分组单位：侧栏一人一张卡，参考图只是人物下面的明细。
    people(){
      const db=this.personReferences(),out=[];
      for(const key of Object.keys(db)){
        const ref=db[key];let person=out.find(p=>p.id===ref.person_id);
        if(!person){person={id:ref.person_id,refs:[]};out.push(person);}
        person.refs.push(key);
      }
      const mapping=App.state.faceModelMap||{};
      // 只加载了一个模型时，单人/预览用的就是它；卡片照实显示，别让「选择模型」和实际不一致。
      out.forEach((person,index)=>{
        const first=db[person.refs[0]]||{};
        person.label=person.refs.map(key=>db[key]?.person_label).find(Boolean)||('人物 '+(index+1));
        person.model=mapping[person.refs[0]]||'';
        person.needsBinding=!!window.CutEditor?.identityDocument?.()?.people.find(p=>p.id===person.id)?.bindingUnresolved;
        person.thumb=first.thumb_url||'';
      });
      return out;
    },
    personLabel(id){
      return this.people().find(person=>person.id===id)?.label||'人物';
    },
    referenceKey(frame,face){const d=window.CutEditor?.identityDocument?.(),a=window.CutEditor?.currentAsset?.();return (d?.assets.length>1?a.id+':':'')+frame+'_'+face;},
    renamePerson(id,label){
      const text=String(label||'').trim();
      return this.edit('更改人物名称',({db})=>{for(const ref of Object.values(db))if(ref.person_id===id)ref.person_label=text||'';});
    },
    moveReference(key,personId){
      return this.edit('纠正参考归属',({db,mapping})=>{
        const ref=db[key];if(!ref||!personId)return;
        const target=Object.keys(db).find(other=>other!==key&&db[other].person_id===personId);
        ref.person_id=personId;ref.person_label=target?db[target].person_label:'';
        mapping[key]=target?(mapping[target]||''):(mapping[key]||'');
      });
    },
    addReference(key,face,person){
      return this.edit('确认人物参考',({db,mapping,unresolved})=>{if(person.needsBinding)unresolved.add(person.id);if(!db[key])db[key]={thumb_url:face.thumb_url||null,label:face.label||'',person_id:person.id,person_label:person.label||'',assetId:window.CutEditor?.currentAsset?.()?.id,frame:face.frameIdx??App._frameOf?.(key)??Number(key.split('_')[0]),face:face.faceIdx??(Number(key.split(':').at(-1).split('_')[1])||0),rect:face.rect,landmarks:face.landmarks,...(Array.isArray(face.embedding)?{embedding:face.embedding}:{})};mapping[key]=person.model||'';},true);
    },
    removeReference(key){
      return this.edit('移除人物参考',({db,mapping})=>{delete db[key];delete mapping[key];});
    },
    removePerson(id){
      return this.edit('移除人物',({db,mapping})=>{for(const key of Object.keys(db))if(db[key].person_id===id){delete db[key];delete mapping[key];}});
    },
    mergePeople(from,to){
      if(window.CutEditor?.mergePeople(from,to)){this._prepared=null;App._saveState();App.renderFaceSection();}
    },
    async modelKey(name){
      const models=await this.models();
      if(models.some(m=>m.id===name))return name;
      const found=models.filter(m=>m.name===name||m.name+'.dfm'===name);
      if(found.length===1)return found[0].id;
      if(name===App.state.loadedModel&&App.state.modelKey)return App.state.modelKey;
      throw Error('模型未找到或名称不唯一，请重新选择：'+name);
    },
    modelLabel(key){
      const models=this._models.length?this._models:App.state.models||[];
      const row=models.find(m=>m.id===key||m.name===key);
      return row?(row.label||row.name):key;
    },
    persist(){
      const state=App.state;if(!state.videoPath||this._restoring)return;
      const doc=window.CutEditor?.identityDocument?.();if(!doc?.peoplePolicyVersion)return;
      const needsDefault=doc.identityScope==='all'||doc.clips.some(c=>c.mode!=='original'&&c.legacyPersonMode==='single'&&!c.targetPersonIds?.length);
      if(needsDefault)doc.defaultModel=state.modelKey||state.loadedModel||doc.defaultModel||'';
      for(const person of doc.people)for(const ref of person.references){const cached=state.faceDatabase[ref.key];if(cached){if(cached.embedding)ref.embedding=cached.embedding;if(cached.thumb_url)ref.thumb_url=cached.thumb_url;}}
      CutEditor.persistIdentity();
    },
    async restore(){
      const state=App.state,source=state.videoPath;
      let saved;try{saved=JSON.parse(localStorage.getItem('ms-people-v1:'+source)||'null');}catch(_){}
      this._legacyPeoplePath=saved?source:'';
      try{
        const doc=JSON.parse(localStorage.getItem('ms-sequence-v3:'+source)||'null')?.document;
        if(doc?.peoplePolicyVersion){
          const references={},mapping={},models={};
          for(const p of doc.people||[])for(const ref of p.references||[]){if(ref.key){references[ref.key]={...ref,person_id:p.id,person_label:p.name};mapping[ref.key]=p.model||'';if(p.model)models[p.model]=true;}}
          const needsDefault=doc.identityScope==='all'||(doc.clips||[]).some(c=>c.mode!=='original'&&c.legacyPersonMode==='single'&&!c.targetPersonIds?.length);
          saved={references,mapping,models,current:needsDefault?(doc.defaultModel||state.modelKey||state.loadedModel):''};
        }
      }catch(_){}
      if(!saved)return;
      this._restoring=true;this._prepared=null;
      // Keep references visible even when a model was moved or cannot be loaded.
      state.faceDatabase=saved.references||{};state.faceModelMap=saved.mapping||{};state.selectedModels=saved.models||{};
      const previous=state.modelKey||state.loadedModel;
      try{
        const mapping={},models={},catalog=await this.models();
        for(const [key,name] of Object.entries(saved.mapping||{}))mapping[key]=name?await this.modelKey(name):'';
        for(const name of [...Object.keys(saved.models||{}),...Object.values(mapping)].filter(Boolean))models[await this.modelKey(name)]=true;
        const current=saved.current?await this.modelKey(saved.current):'';
        // Loading a model also activates it on the server. Restore the single-person default last.
        for(const key of [...Object.keys(models).filter(k=>k!==current),...(current?[current]:[])]){
          const result=await API.loadModel(key);
          if(result.predictor_ready===false||!['loading','loaded'].includes(result.status))throw Error(result.detail||'人物模型未能恢复');
          if(source!==state.videoPath)return;
        }
        if(source!==state.videoPath)return;
        state.faceDatabase=saved.references||{};state.faceModelMap=mapping;state.selectedModels=models;
        if(current){state.modelKey=current;state.loadedModel=catalog.find(m=>m.id===current)?.name||current;}
      }catch(error){
        if(source===state.videoPath){
          if(previous)try{await API.loadModel(await this.modelKey(previous));}catch(_){}
          App.setStatus('人物绑定已保留，请重新选择失效模型：'+error.message,'error');
        }
      }
      finally{this._restoring=false;}
    },
    assignModel(key,model){
      return this.edit('更改人物处理方式',({db,mapping,unresolved})=>{const person=db[key]?.person_id;if(!person)throw Error('参考已改变，请重新选择');unresolved.delete(person);for(const ref of Object.keys(db))if(db[ref].person_id===person)mapping[ref]=model;},true);
    },
    bindModel(key,name,reference){
      const source=App.state.videoPath;
      const run=()=>source===App.state.videoPath?this._bindModel(key,name,reference):undefined;
      this._binding=(this._binding||Promise.resolve()).then(run,run);return this._binding;
    },
    async _bindModel(key,name,reference){
      const state=App.state,source=state.videoPath,current=state.modelKey||state.loadedModel;
      const loading=name?App.beginModelLoad?.(this.modelLabel(name)):null;
      try{
        if(name===''){this.assignModel(key,'');App.setStatus('已忽略此人物的换脸','live');return;}
        if(source)App.stopPlayback?.();
        const model=await this.modelKey(name);
        const result=await API.loadModel(model);
        if(result.predictor_ready===false||!['loading','loaded'].includes(result.status))throw Error(result.detail||'模型未能加载');
        if(current&&current!==model){const previous=await API.loadModel(await this.modelKey(current));if(previous.predictor_ready===false||!['loading','loaded'].includes(previous.status))throw Error('当前模型恢复失败');}
        if(source!==state.videoPath)return;
        if(reference&&!state.faceDatabase[key])state.faceDatabase[key]=reference;
        if(!this.assignModel(key,model))return;
        App.rememberModel?.(model);
        App.renderFaceSection();
        if(window.ExportFlow?.state.currentStep===2)ExportFlow._renderSummary();
        if(loading!=null)App.updateMediaLoad?.(loading,{label:'正在生成新模型预览…'});
        await App.remergeFrame(state.currentFrame,{modelLoading:loading!=null});
      }catch(error){App.setStatus(error.message,'error');App.renderFaceSection();}
      finally{if(loading!=null)App.endModelLoad?.(loading);}
    },
    summary(){
      return this.people().map(person=>person.label+' → '+(person.needsBinding?'待确认处理':person.model?this.modelLabel(person.model):'已忽略')).join(' · ');
    },
    async prepare(cuts,options){
      cuts=cuts||App.state.cutSegments||[];
      const allowEmpty=!!options?.allowEmpty;
      if(cuts.length&&cuts.every(s=>s.mode==='original'))return {face_db:{},face_model_map:{},default_model:''};
      const settings=this.settings(),state=App.state;
      const active=cuts.filter(s=>s.mode!=='original'),needsReferences=!!options?.forceSelected||active.some(s=>s.targetPersonIds?.length||['multi','unknown'].includes(s.person_mode)||!s.person_mode&&settings.scope==='selected');
      const needsDefault=!options?.forceSelected&&(active.some(s=>!s.targetPersonIds?.length&&(s.person_mode==='single'||!s.person_mode&&settings.scope==='all'))||(allowEmpty&&!!(state.modelKey||state.loadedModel)));
      const current=state.modelKey||state.loadedModel;
      if(needsDefault&&!current)throw Error('请先选择单人片段使用的换脸模型');
      const defaultModel=needsDefault?await this.modelKey(current):'';
      if(!needsReferences)return {face_db:{},face_model_map:{},default_model:defaultModel};
      const referenceCuts=options?.forceSelected?active:active.filter(s=>s.targetPersonIds?.length||['multi','unknown'].includes(s.person_mode)||!s.person_mode&&settings.scope==='selected');
      const required=referenceCuts.some(s=>!s.targetPersonIds?.length)?null:new Set(referenceCuts.flatMap(s=>s.targetPersonIds||[]));
      if(this.people().some(p=>p.needsBinding&&(!required||required.has(p.id))))throw Error('旧项目中有未确定的人物处理，请明确选择模型或忽略该人物');
      if(this.people().some(p=>p.model&&(!required||required.has(p.id))&&p.refs.every(key=>this.personReferences()[key].invalid)))throw Error('人物参考已失效，请重新确认参考或忽略该人物');
      const db=Object.fromEntries(Object.entries(this.personReferences()).filter(([,ref])=>!ref.invalid)),keys=Object.keys(db),mapping={},models=Object.keys(state.selectedModels||{});
      // 验片允许没有人物参考：后端会用片段自身聚类出主要人物。
      if(!keys.length&&allowEmpty)return {face_db:{},face_model_map:{},default_model:defaultModel};
      if(!keys.length)throw Error('多人或待确认片段需要人物参考；请在「多人物」中选择模型，或右键确认该片段为单人');
      const personModels=new Map();
      for(const key of keys){
        const name=required&&!required.has(db[key].person_id)?'':state.faceModelMap?.[key]||'';
        const model=name?await this.modelKey(name):'',person=db[key].person_id;
        if(personModels.has(person)&&personModels.get(person)!==model)throw Error('同一人物的参考必须绑定同一个模型，请在侧栏重新选择');
        personModels.set(person,model);mapping[key]=model;
      }
      if(Object.values(mapping).some(model=>!model))await this.requireOriginalPeopleBackend();
      const signature=JSON.stringify([state.videoPath,db,mapping]);
      if(this._prepared?.signature===signature)return {...this._prepared.value,default_model:defaultModel};
      const source=state.videoPath,embeddings={},missing={};
      keys.forEach(k=>{const vector=db[k].embedding;if(Array.isArray(vector)&&vector.length&&vector.every(Number.isFinite)&&vector.some(v=>v!==0))embeddings[k]=vector;else missing[k]=db[k];});
      if(Object.keys(missing).length){
        const doc=window.CutEditor?.identityDocument?.(),groups=new Map();
        for(const [key,ref] of Object.entries(missing)){const path=doc?.assets.find(a=>a.id===ref.assetId)?.path||source;if(!groups.has(path))groups.set(path,[]);groups.get(path).push([key,ref]);}
        for(const [video_path,rows] of groups){const refs={},lookup={};for(const [key,ref] of rows){const local=(ref.frame??key.split('_')[0])+'_'+(ref.face??key.split('_')[1]??0);refs[local]=ref;(lookup[local]||=[]).push(key);}
          const data=await API.computeEmbeddings({video_path,face_database:refs});for(const [local,keys] of Object.entries(lookup))for(const key of keys)if(data.embeddings?.[local])embeddings[key]=data.embeddings[local];}
      }
      if(source!==state.videoPath)throw Error('视频已改变');
      if(keys.some(k=>!embeddings[k]))throw Error('人物参考失效，请重新选取');
      // Reference features and thumbnails survive backend preview-cache cleanup.
      await Promise.all(keys.map(async k=>{
        db[k].embedding=embeddings[k];const url=db[k].thumb_url;
        if(!url||url.startsWith('data:'))return;
        try{const response=await fetch(url);if(!response.ok)return;
          const bytes=new Uint8Array(await response.arrayBuffer());
          db[k].thumb_url='data:image/jpeg;base64,'+btoa(String.fromCharCode(...bytes));
        }catch(_){}
      }));
      if(source!==state.videoPath)throw Error('视频已改变');
      const refs={};keys.forEach(k=>{refs[k]={embedding:embeddings[k],person_id:db[k].person_id};});
      const value={face_db:refs,face_model_map:mapping,default_model:''};
      this._prepared={signature:JSON.stringify([source,db,mapping]),value};state.faceEmbeddings=embeddings;App._saveState();return {...value,default_model:defaultModel};
    },
    async preview(frame){
      const settings=this.settings();
      const current=frame===undefined?App.state.currentFrame:frame,targets=window.CutEditor?.targetsAt?.(current)||[];
      if(targets.length){const data=await this.prepare([{start:0,end:0,targetPersonIds:targets}],{forceSelected:true}),mapping={...data.face_model_map};for(const key of Object.keys(mapping))if(!targets.includes(data.face_db[key].person_id))mapping[key]='';if(Object.values(mapping).some(model=>!model))await this.requireOriginalPeopleBackend();return {identity_scope:'selected',identity_threshold:settings.threshold,identity_references:data.face_db,identity_models:mapping};}
      const mode=window.CutEditor?.peopleAt(current);
      if(mode==='single')return {person_mode:mode,identity_scope:'all',identity_threshold:settings.threshold};
      if(mode&&Object.keys(this.personReferences()).length===0)return {person_mode:mode,identity_scope:'selected',identity_threshold:settings.threshold};
      if(mode){const data=await this.prepare([{start:0,end:0,person_mode:mode}]);return {person_mode:mode,identity_scope:'selected',identity_threshold:settings.threshold,identity_references:data.face_db,identity_models:data.face_model_map};}
      if(settings.scope==='all')return {identity_scope:'all',identity_threshold:settings.threshold};
      if(!Object.keys(this.personReferences()).length)return {person_mode:'unknown',identity_scope:'selected',identity_threshold:settings.threshold};
      const data=await this.prepare();
      const mapping={...data.face_model_map};
      if(targets.length)for(const key of Object.keys(mapping))if(!targets.includes(data.face_db[key].person_id))mapping[key]='';
      return {identity_scope:'selected',identity_threshold:settings.threshold,identity_references:data.face_db,identity_models:mapping};
    }
  };
  window.MergeIdentity=policy;
  document.addEventListener('DOMContentLoaded',()=>{
    const input=document.getElementById('identity-threshold');if(input)input.addEventListener('change',()=>policy.changed());
    const scope=document.getElementById('export-scope');if(scope)scope.addEventListener('change',()=>policy.changed());
  });
})();
