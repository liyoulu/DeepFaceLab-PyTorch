/* DOM-level controller tests. No browser, network, real project or model state. */
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const Review=require('../ui/js/identity-review.js'),{Model}=require('../ui/js/cut-sequence.js');

class Element{
  constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.attributes={};this.style={};this.hidden=false;this.value='';this.classList={add(){},remove(){}};}
  append(...nodes){this.children.push(...nodes);}add(node){this.append(node);}replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(k,v){this.attributes[k]=String(v);}getAttribute(k){return this.attributes[k];}
  get options(){return this.children;}querySelector(){return this.label||(this.label=new Element('span'));}
  focus(){}get textContent(){return this.text||'';}set textContent(value){this.text=value;}
}
function fixture(){
  const saved={document:global.document,Option:global.Option,fetch:global.fetch,ResizeObserver:global.ResizeObserver};
  const html=fs.readFileSync('MergeStudio/ui/index.html','utf8'),nodes=new Map();
  for(const match of html.matchAll(/<([a-z][\w-]*)[^>]*\bid="([^"]+)"/g)){assert(!nodes.has(match[2]),'duplicate id: '+match[2]);nodes.set(match[2],new Element(match[1]));}
  const events={};global.Option=class extends Element{constructor(text,value){super('option');this.textContent=text;this.value=value;}};
  global.ResizeObserver=class{observe(){}};
  const selectedTab={dataset:{pane:'insp-face'}};
  const descendants=node=>node.children.flatMap(child=>[child,...descendants(child)]);
  global.document={getElementById:id=>nodes.get(id)||[...nodes.values()].flatMap(descendants).find(n=>n.id===id)||null,createElement:tag=>new Element(tag),activeElement:null,
    addEventListener:(name,fn)=>(events[name]||=[]).push(fn),querySelector:selector=>selector.startsWith('#insp-tabs')?selectedTab:null,
    querySelectorAll:()=>nodes.get('auto-review-candidates').children};
  const m=new Model('test.mp4',90,30),a=m.asset,c=m.doc.clips[0];a.width=100;a.height=100;a.fingerprint='fixture';
  m.doc.people=[{id:'A',name:'Alice',model:'model-A',references:[]}];
  const base=[{id:'first',sourceEventId:'source-first',assetId:a.id,clipId:c.id,start:5,end:6,reason:'identity_unmatched',personIds:[],previewFrames:[5,6]},
    {id:'second',sourceEventId:'source-second',assetId:a.id,clipId:c.id,start:15,end:16,reason:'alignment_failed',personIds:[],previewFrames:[15,16]}];
  const box={frame:5,rect:[10,20,40,60],faceIdx:0,status:'identity_unmatched',personId:'',canConfirm:true};
  const w={CutEditor:{document:()=>m.doc,renderTrack(){},selectReviewClip:id=>{m.selected=id;},
      ignoreIdentityBoxes:boxes=>{m.decideReviewBoxes(boxes);return true;},confirmIdentityBoxes:(boxes,pid)=>{m.decideReviewBoxes(boxes,pid);return true;},keepIdentityEventsOriginal:events=>{m.keepReviewOriginal(events);return true;}},
    App:{state:{config:{},detector:'test',landmarker:'test',videoPath:a.path,currentFrame:0,angleSegments:[]},renderFaceSection(){},showInspector:id=>{w.pane=id;}},
    Preview:{canvasDetection:{_fit:{x:0,y:0,w:100,h:100},_lastImg:{naturalWidth:100,naturalHeight:100},style:{},offsetLeft:0,offsetTop:0}},
    MergeIdentity:{settings:()=>({threshold:.5})},AutoIdentity:{ready:()=>true,workingCuts:()=>[{}]}};
  global.fetch=async(url,{body})=>{const payload=JSON.parse(body);return {ok:true,json:async()=>({events:base.map(e=>({...e,state:(m.asset.identityOriginalRanges||[]).some(r=>r.start<=e.start&&r.end>=e.end)?'resolved':'pending'})),facesByClip:{[c.id]:[box]}})};};
  Review.install(w);for(const fn of events.DOMContentLoaded||[])fn();const r=w.IdentityReview;clearTimeout(r.timer);
  w.App.seekFrame=async frame=>{w.App.state.currentFrame=frame;await r.frameCommitted({sequenceFrame:frame,sourceFrame:frame,path:a.path,fingerprint:a.fingerprint});};
  return {nodes,m,a,c,w,r,events,async refresh(){clearTimeout(r.timer);await r.refresh();},close(){clearTimeout(r.timer);Object.assign(global,saved);}};
}

test('new review controller initializes against the actual HTML and selects a full-size face',async()=>{
  const f=fixture();try{
    await f.refresh();await f.r.open('first');
    assert.equal(f.w.pane,undefined);assert.equal(f.w.App.state.currentFrame,5);assert.equal(f.r.frameReady,true);
    assert.equal(global.document.getElementById('review-pop').hidden,false);
    const layer=global.document.getElementById('review-preview-boxes');
    assert.equal(layer.hidden,false);assert.equal(layer.children.length,1);
    assert.equal(layer.children[0].style.left,'10px');assert.equal(layer.children[0].style.top,'20px');
    assert.equal(layer.children[0].style.width,'30px');assert.equal(layer.children[0].style.height,'40px');
    const choices=f.nodes.get('auto-review-candidates').children;assert.equal(choices.length,1);
    choices[0].onclick();assert.equal(f.r.selected.size,1);assert.equal(f.nodes.get('auto-review-ignore').disabled,false);
    assert.equal(layer.children[0].getAttribute('aria-pressed'),'true');
    f.nodes.get('auto-review-ignore').onclick();assert.equal(f.m.asset.identityIgnored.length,1);
    assert.equal(f.r.pending,true);assert.equal(f.nodes.get('auto-review-ignore').disabled,true);
  }finally{f.close();}
});
test('after completing the current event next navigates to the next unresolved occurrence',async()=>{
  const f=fixture();try{
    await f.refresh();await f.r.open('first');f.nodes.get('auto-review-original').onclick();await f.refresh();
    assert.equal(f.r.current().state,'resolved');assert.equal(f.nodes.get('auto-review-next').disabled,false);
    await f.nodes.get('auto-review-next').onclick();
    // onclick dispatches navigation immediately; the frame request completes asynchronously.
    assert.equal(f.w.App.state.currentFrame,15);assert.equal(f.r.activeId,'second');
  }finally{f.close();}
});
test('explicit index selection applies one batch command and returns to the previous inspector',async()=>{
  const f=fixture();try{
    await f.refresh();await f.r.open('first',undefined,true);
    const rows=f.nodes.get('review-event-list').children;assert.equal(rows.length,2);
    for(const row of rows){row.children[0].checked=true;row.children[0].onchange();}
    assert.equal(f.nodes.get('auto-review-batch-original').disabled,false);
    const before=f.m.past.length;f.nodes.get('auto-review-batch-original').onclick();assert.equal(f.m.past.length,before+1);assert.equal(f.m.asset.identityOriginalRanges.length,2);
    clearTimeout(f.r.timer);await f.r.refresh();assert.equal(f.r.count(),0);
    f.m.undo();f.r.changed();await f.refresh();assert.equal(f.r.count(),2);
    f.r.close();assert.equal(f.w.pane,'insp-face');assert.equal(f.r.opened,false);
  }finally{f.close();}
});
