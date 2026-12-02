const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {create}=require('../ui/js/media-loading.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
  const state={cards:[],calls:[],reads:0,browses:0,selects:0};const nodes=new Map(['empty-import-video','empty-import-more','preview-area'].map(id=>[id,{disabled:false,setAttribute(){}}]));
  const app={state:{models:[],videos:[],videoPaths:{}},setStatus(){},guide:{refresh(){}},renderVideoList(){}};
  const context={App:app,document:{getElementById:id=>nodes.get(id)||null,addEventListener(){}},MediaLoading:{mount:()=>create(s=>{state.card=s;state.cards.push(s);})},
    navigator:{clipboard:{readText:async()=>{state.reads++;return '"F:\\合成测试\\clip.mp4"';}}},
    fetch:async(url,options)=>{state.calls.push({url,options});return {ok:true,json:async()=>({path:'F:/合成测试/clip.mp4',name:'clip.mp4'})};},URL,console};
  context.window=context;context.Preview={};vm.createContext(context);vm.runInContext(fs.readFileSync('MergeStudio/ui/js/media-controls.js','utf8'),context);
  app.renderVideoList=()=>{};app.openVideoBrowser=()=>state.browses++;app.selectVideo=async()=>{state.selects++;return true;};
  return {state,app,context,nodes};
}
test('one click reads once, displays the complete path, auto-opens it and stays visible until first frame',async()=>{
  const f=fixture();let ready;
  f.app.selectVideo=async()=>{f.state.selects++;const token=f.app.beginMediaLoad('正在生成首帧…','clip.mp4');await new Promise(resolve=>ready=resolve);f.app.endMediaLoad(token);return true;};
  const pending=f.app.openFromClipboard();assert.equal(f.nodes.get('empty-import-video').disabled,true);assert.match(f.state.card.label,/剪贴板/);
  await tick();assert.equal(f.state.reads,1);assert.equal(f.state.selects,1);assert.match(f.state.card.clipboardPath,/合成测试.*clip\.mp4/);
  assert.equal(f.state.card.clipboard,true);assert.match(f.state.card.label,/首帧/);assert.equal(f.state.browses,0);
  assert.equal(await f.app.openFromClipboard(),'busy');assert.equal(f.state.reads,1);
  ready();assert.equal(await pending,'video');assert.equal(f.state.card,null);assert.equal(f.nodes.get('empty-import-video').disabled,false);
});
test('permission failure stays visible with retry, without opening an input or submitting a path',async()=>{
  const f=fixture();f.context.navigator.clipboard.readText=async()=>{const e=Error('denied');e.name='NotAllowedError';throw e;};
  assert.equal(await f.app.openFromClipboard(),'error');assert.equal(f.state.card.error,true);assert.match(f.state.card.message,/未允许/);assert.equal(f.state.calls.length,0);assert.equal(f.state.browses,0);
  f.app.closeClipboardStatus();assert.equal(f.state.card,null);
});
test('invalid clipboard text remains an error and retry rereads without confirmation',async()=>{
  const f=fixture();f.context.navigator.clipboard.readText=async()=>'';
  await f.app.openFromClipboard();assert.equal(f.state.card.error,true);assert.equal(f.state.calls.length,0);
  f.context.navigator.clipboard.readText=async()=>'F:/clip.mp4';assert.equal(await f.app.openFromClipboard(),'video');assert.equal(f.state.selects,1);assert.equal(f.state.card,null);
});
test('directory and first-frame failures cannot be mistaken for a successful import',async()=>{
  const f=fixture();f.context.fetch=async()=>({ok:true,json:async()=>({status:'dir'})});
  await f.app.openFromClipboard();assert.equal(f.state.card.error,true);assert.match(f.state.card.message,/文件夹/);assert.equal(f.state.browses,0);
  f.context.fetch=async()=>({ok:true,json:async()=>({path:'F:/clip.mp4',name:'clip.mp4'})});f.app.selectVideo=async()=>false;
  assert.equal(await f.app.openFromClipboard(),'error');assert.match(f.state.card.message,/首帧/);assert.equal(f.state.card.error,true);
});
test('clipboard imports are not started by page startup or a background check',async()=>{
  const f=fixture();await f.app.checkClipboardVideo();assert.equal(f.state.reads,0);assert.equal(f.state.calls.length,0);assert.equal(f.state.card,undefined);
});
test('source path survives nested loading feedback and clears only with its owner',()=>{
  let shown;const loading=create(s=>shown=s),owner=loading.begin({clipboard:true,clipboardPath:'F:/clip.mp4',label:'读取'}),child=loading.begin({label:'首帧',detail:'clip.mp4'});
  assert.equal(shown.clipboardPath,'F:/clip.mp4');loading.end(child);assert.equal(shown.clipboardPath,'F:/clip.mp4');loading.end(owner);assert.equal(shown,null);
});

test('missing preview requests page reload and preserves the path before retry',async()=>{
  const f=fixture();delete f.context.Preview;let saved,reloaded=false;f.context.sessionStorage={setItem:(k,v)=>saved=[k,v]};f.context.location={reload:()=>reloaded=true};
  assert.equal(await f.app.openFromClipboard(),'error');assert.match(f.state.card.message,/页面组件/);assert.equal(f.state.card.retryLabel,'重新加载页面');assert.equal(f.state.calls.length,0);
  f.app.reloadClipboardImport();assert.match(saved[1],/clip\.mp4/);assert.equal(reloaded,true);
});
