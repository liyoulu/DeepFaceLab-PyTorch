const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('assets/app-shell.js','utf8'),html=fs.readFileSync('WebUI/control_center.html','utf8');
function section(text,a,b){const start=text.indexOf(a),end=text.indexOf(b,start);assert(start>=0&&end>start);return text.slice(start,end);}
const navContext=vm.createContext({});
vm.runInContext(section(source,'var ICON =','var CSS =')+section(source,'function svg(','var serviceNames='),navContext);
const nav=navContext.buildNav({monitorBase:'http://127.0.0.1:6789'});
assert(nav.includes('http://127.0.0.1:6791/Trainer')&&!nav.includes('6789'),'old gallery config must open the independent monitor');
assert.equal((nav.match(/as-dot/g)||[]).length,0,'sidebar has no status dots');
assert(nav.includes('看板')&&!nav.includes('炼得咋样'));
assert(nav.includes('data-icon="lucide:drama"'),'face-swap entry uses the drama (masks) glyph');
assert(nav.includes('data-icon="lucide:venetian-mask"'),'mask editor uses the mask glyph');
assert(nav.includes('data-icon="lucide:book-user"'),'album is renamed to 脸册 with a book+user glyph');
assert(nav.includes('脸册'),'album label is 脸册');
assert(nav.includes('遮罩'),'mask entry is named 遮罩');
assert(nav.includes('/Trainer?autostart=1'),'board entry asks the page to start training');
assert(!nav.includes('服务管理'),'the center is not part of the sidebar at all');

// 侧边栏只跟自己的后端说话：/api/ui-status 看谁在跑，/api/ui-launch 把没跑的拉起来
function fixture(options={}){
 const calls=[],navigations=[],feedback=[],timers=new Map();let serial=0,probes=0;
 const document={hidden:false,createElement(){return {setAttribute(){}}},body:{appendChild(){}},addEventListener(){}};
 const location={href:options.page||'http://127.0.0.1:8104/'};
 const window={location:{assign:url=>navigations.push(url)}};
 async function fetch(url,init){
  init=init||{};
  calls.push({url,init});
  if(init.mode==='no-cors'){           // 探活：先失败，拉起成功后成功
   probes+=1;
   if(options.alwaysDown)throw new Error('down');
   const ready=options.readyAfterLaunch?probes>1:!!options.running;
   if(!ready)throw new Error('down');
   return {};
  }
  if(String(url).indexOf('/api/ui-status')===0){
   return {ok:true,json:async()=>({services:{gallery:{running:!!options.running,url:options.running?'http://127.0.0.1:8104/':''},
    monitor:{running:false,url:''},merge:{running:false,url:''},mask:{running:false,url:''}}})};
  }
  if(String(url).indexOf('/api/ui-launch/')===0){
   if(options.launchError)return {ok:false,json:async()=>({error:options.launchError})};
   return {ok:true,json:async()=>({url:options.launchedUrl||'http://127.0.0.1:8123/',started:true})};
  }
  return {ok:false,json:async()=>({error:'unexpected '+url})};
 }
 const context=vm.createContext({URL,Map,Promise,Date,AbortController,location,window,document,fetch,
  serviceNames:{ready:'已启动',stopped:'未启动',starting:'正在启动',stopping:'正在停止',failed:'启动失败',
   conflict:'端口冲突',unresponsive:'服务未响应',unknown:'状态未知'},
  setTimeout:(fn,ms)=>setTimeout(fn,Math.min(Number(ms)||0,5)),clearTimeout:id=>clearTimeout(id),setInterval(){}});
 vm.runInContext(section(source,'function mountServices(','function contentPosition('),context);
 const dot={dataset:{},setAttribute(){}};
 const link={dataset:{service:'gallery'},href:options.child?'http://127.0.0.1:8104/?root=D%3A%2Ffaces':'http://127.0.0.1:8104/',
  textContent:'相册',querySelector:()=>dot,setAttribute(){},removeAttribute(){},closest(){return this;}};
 const shell={querySelector:()=>({appendChild:node=>feedback.push(node)}),querySelectorAll:()=>[link],
  addEventListener(name,fn){this[name]=fn;}};
 context.mountServices({roots:{dst:{href:'http://127.0.0.1:8104/?root=D%3A%2Ffaces'}}},shell);
 return {click:()=>shell.click({target:link,button:0,preventDefault(){}}),calls,navigations,feedback,dot,link};
}
async function flush(){for(let i=0;i<12;i++)await new Promise(resolve=>setTimeout(resolve,10));}
async function main(){
 // 1) 已经开着的界面：直接跳，不问后端要不要启动
 const live=fixture({running:true,child:true});await flush();
 assert.equal(live.link.title,'已启动','status polling writes the state into the title (no dot anymore)');
 live.click();await flush();
 assert.equal(live.navigations[0],'http://127.0.0.1:8104/?root=D%3A%2Ffaces','direct navigation keeps the SRC/DST root');
 assert.equal(live.calls.filter(c=>c.url.indexOf('/api/ui-launch/')===0).length,0,'no launch for a live target');

 // 2) 没在跑：走自己的后端拉起，然后跳到返回的 URL（保留 root）
 const cold=fixture({readyAfterLaunch:true,child:true});await flush();
 cold.click();cold.click();await flush();
 const launches=cold.calls.filter(c=>String(c.url).indexOf('/api/ui-launch/gallery')===0);
 assert.equal(launches.length,1,'double click must not launch twice');
 assert.equal(JSON.parse(launches[0].init.body).root,'D:/faces','gallery launch passes its root');
 assert.equal(cold.navigations[0],'http://127.0.0.1:8123/?root=D%3A%2Ffaces','cold launch navigates to the returned URL with root');

 // 3) 启动失败：给出原因，不跳
 const failed=fixture({launchError:'相册需要一个存在的目录'});await flush();
 failed.click();await flush();
 assert.equal(failed.navigations.length,0);
 assert.equal(failed.feedback[0].textContent,'相册需要一个存在的目录');

 // 4) 登记表里有真实地址时，导航用它（端口不写死）
 const linked=navContext.buildNav({links:{center:'http://127.0.0.1:6780',monitor:'http://127.0.0.1:6791/Trainer',
  gallery:'http://127.0.0.1:8433/',merge:'http://127.0.0.1:8400/',mask:'http://127.0.0.1:8401/'}});
 for(const url of ['http://127.0.0.1:8433/','http://127.0.0.1:8400/','http://127.0.0.1:8401/','http://127.0.0.1:6791/Trainer'])
  assert(linked.includes(url),'nav must use registry url '+url);
 assert(!linked.includes('服务管理'),'even a running center is reached from the landing page, not the sidebar');
 assert(!linked.includes('8002')&&!linked.includes('8104'),'hardcoded default ports must not leak into the nav');

 // 5) 控制中心页本身不能再依赖 iframe 桥
 const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
 new vm.Script(script);
 assert(!script.includes('sidebarBridge'),'the center page no longer hosts the sidebar bridge');
 console.log('Sidebar services: direct jump, self-launch, root retention, deduplication, error surface, registry URLs and optional center passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
