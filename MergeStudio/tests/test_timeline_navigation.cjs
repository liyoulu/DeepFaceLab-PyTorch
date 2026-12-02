const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function fixture(){
  const nodes=new Map(),tracks=[];
  function node(id){if(!nodes.has(id))nodes.set(id,{id,clientWidth:1000,scrollLeft:0,style:{},value:0,setAttribute(name,value){this[name]=value;},replaceChildren(){}});return nodes.get(id);}
  for(const id of ['track-video','track-faces','track-angle','track-scrollbar']){node(id);node(id+'-inner');}
  const app={state:{totalFrames:216000,fps:30,zoom:1,currentFrame:0}},doc={addEventListener(){},getElementById:node,querySelector(selector){const match=selector.match(/^#([\w-]+) \.track-inner$/);return match?node(match[1]+'-inner'):null;},querySelectorAll(){return tracks;}};
  const context=vm.createContext({window:{App:app},App:app,document:doc,CutEditor:{renderTrack(){}},console});vm.runInContext(fs.readFileSync('MergeStudio/ui/js/timeline.js','utf8'),context);
  const timeline=context.window.Timeline;timeline.updatePlayhead=()=>{};timeline.updateAngleSegments=()=>{};return {timeline,node,app};
}
test('a two-hour video fits exactly, without an artificial minimum pixels per frame',()=>{
  const {timeline,node,app}=fixture();timeline.updateZoom(1,216000,0);
  assert.equal(parseFloat(node('track-video-inner').style.width),1000);assert.equal(node('timeline-zoom').value,0);
  app.state.currentFrame=108000;timeline.setZoom(2);assert.equal(parseFloat(node('track-video-inner').style.width),2000);
});
test('zoom preserves the visible playhead anchor and offers frame-level zoom for long footage',()=>{
  const {timeline,node,app}=fixture();timeline.updateZoom(1,216000,0);app.state.currentFrame=54000;
  timeline.setZoom(4);assert.equal(node('track-scrollbar').scrollLeft,750);assert.equal(app.state.currentFrame*timeline._pxPerFrame-750,250);
  timeline.setZoom(1e6);assert.equal(timeline._pxPerFrame,8);assert.equal(app.state.currentFrame,54000);
});
test('Ctrl-wheel zoom stays under the pointer without seeking or scrolling the page',()=>{
  const {timeline,node,app}=fixture();
  let wheel, prevented=0;
  node('timeline').addEventListener=(name,fn,options)=>{assert.equal(name,'wheel');assert.equal(options.passive,false);wheel=fn;};
  node('track-video').getBoundingClientRect=()=>({left:80});
  timeline.updateZoom(1,216000,0);
  timeline._initNavigation();
  const event={deltaY:-180,deltaMode:0,clientX:480,preventDefault(){prevented++;}};
  wheel(event);
  assert.equal(app.state.zoom,1);
  wheel({...event,ctrlKey:true});
  assert.equal(app.state.zoom,2);
  assert.equal(node('track-scrollbar').scrollLeft,400);
  assert.equal(app.state.currentFrame,0);
  assert.equal(prevented,1);
});

test('viewport navigation retains the zoom control value without seeking',()=>{
  const {timeline,node,app}=fixture();app.state.zoom=4;app.state.currentFrame=1234;timeline.updateZoom(4,216000,1234);
  node('track-scrollbar').scrollLeft=1000;timeline._updateNavigation();assert.equal(app.state.currentFrame,1234);
  assert.equal(node('timeline-zoom')['aria-valuetext'],'4 倍');
});

test('scrubbing an empty timeline previews during movement and commits the final frame',()=>{
  const timelineEvents={}, documentEvents={}, seek=[];
  let timer=null;
  const inner={offsetWidth:1000,getBoundingClientRect:()=>({left:-100})};
  const track={addEventListener(){},querySelector:()=>inner};
  const timelineEl={addEventListener:(name,handler)=>{timelineEvents[name]=handler;},querySelector:()=>inner};
  const input={value:0}, playhead={style:{}};
  const app={
    state:{totalFrames:500,currentFrame:20},
    updateTimecode(){},
    seekFrame(frame){seek.push(frame);this.state.currentFrame=frame;},
    loadFrame(){assert.fail('pointer movement issued a preview request');}
  };
  const document={
    getElementById:id=>({'timeline':timelineEl,'track-video':track,'frame-input':input,playhead})[id],
    addEventListener:(name,handler)=>{documentEvents[name]=handler;}
  };
  const context={window:{App:app},document,setTimeout(fn){timer=fn;return 1;},clearTimeout(){timer=null;}};
  vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/timeline.js','utf8'),context);
  const timeline=context.window.Timeline;
  for(const name of ['_ensureTrackInner','_initScrollSync','initCutButton','initAngleButton','renderLegend','_initNavigation','_initKeyboardDelete']){
    timeline[name]=()=>{};
  }
  timeline.updatePlayhead=()=>{};
  timeline.init();
  documentEvents.mousemove({clientX:300});
  assert.deepEqual(seek,[]);
  // 刻度尺或轨道空隙：目标不是片段/按钮，按水平位置定位。
  timelineEvents.mousedown({button:0,clientX:100,target:{closest:()=>null},preventDefault(){}});
  documentEvents.mousemove({clientX:350});
  assert.equal(input.value,225);
  assert.equal(app.state.currentFrame,20);
  assert.deepEqual(seek,[]);
  timer();
  assert.deepEqual(seek,[225]);
  documentEvents.mousemove({clientX:400});
  documentEvents.mouseup({clientX:400});
  assert.equal(timer,null);
  assert.deepEqual(seek,[225,250]);
  // 片段、按钮与原生滚动条不参与空白区定位。
  timelineEvents.mousedown({button:0,clientX:100,target:{closest:selector=>selector.includes('.cut-segment')?{}:null},preventDefault(){}});
  documentEvents.mouseup({clientX:100});
  assert.deepEqual(seek,[225,250]);
});


test('the start gutter stops playback and resets a scrolled timeline to the first frame',()=>{
  const {timeline,node,app}=fixture();
  node('timeline').addEventListener=()=>{};
  const scrollbar=node('track-scrollbar');
  scrollbar.scrollLeft=500;
  const events=[];
  app._playInterval=1;
  app.stopPlayback=()=>events.push('stop');
  app.seekFrame=frame=>events.push(frame);
  timeline._syncViewport=bar=>events.push(bar.scrollLeft===0?'origin':'scrolled');
  timeline._initNavigation();
  node('timeline-jump-start').onclick();
  assert.deepEqual(events,['stop','origin',0]);
  app.state.totalFrames=0;
  node('timeline-jump-start').onclick();
  assert.deepEqual(events,['stop','origin',0]);
});
