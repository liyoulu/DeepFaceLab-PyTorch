/* =============================================================================
   assets/app-shell.js —— 深变三端共用侧边栏（唯一实现）
   -----------------------------------------------------------------------------
   monitor（看板，6791）与 相册（faceid_browser，8104）加载同一份文件，
   侧边栏的结构、样式、交互只在这里维护，页面侧只调一次 AppShell.mount()。

   颜色一律走 ui-kit.css 的 var(--*)，本文件不出现任何颜色字面量。
   ========================================================================== */
(function () {
  'use strict';

  var ICON = {
    trainer: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:layout-dashboard\"><rect width=\"7\" height=\"9\" x=\"3\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"5\" x=\"14\" y=\"3\" rx=\"1\" /> <rect width=\"7\" height=\"9\" x=\"14\" y=\"12\" rx=\"1\" /> <rect width=\"7\" height=\"5\" x=\"3\" y=\"16\" rx=\"1\" /></g>",
    gallery: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:book-user\"><path d=\"M15 13a3 3 0 1 0-6 0\"/><path d=\"M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20\"/><circle cx=\"12\" cy=\"8\" r=\"2\"/></g>",
    merge: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:drama\"><path d=\"M10 11h.01M14 6h.01M18 6h.01M6.5 13.1h.01M22 5c0 9-4 12-6 12s-6-3-6-12q0-3 6-3c6 0 6 1 6 3\"/><path d=\"M17.4 9.9c-.8.8-2 .8-2.8 0m-4.5-2.8C9 7.2 7.7 7.7 6 8.6c-3.5 2-4.7 3.9-3.7 5.6c4.5 7.8 9.5 8.4 11.2 7.4c.9-.5 1.9-2.1 1.9-4.7\"/><path d=\"M9.1 16.5c.3-1.1 1.4-1.7 2.4-1.4\"/></g>",
    mask: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:venetian-mask\"><path d=\"M18 11c-1.5 0-2.5.5-3 2\"/><path d=\"M4 6a2 2 0 0 0-2 2v4a5 5 0 0 0 5 5a8 8 0 0 1 5 2a8 8 0 0 1 5-2a5 5 0 0 0 5-5V8a2 2 0 0 0-2-2h-3a8 8 0 0 0-5 2a8 8 0 0 0-5-2z\"/><path d=\"M6 11c1.5 0 2.5.5 3 2\"/></g>",
    settings: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:sliders-horizontal\"><path d=\"M10 5H3\" /> <path d=\"M12 19H3\" /> <path d=\"M14 3v4\" /> <path d=\"M16 17v4\" /> <path d=\"M21 12h-9\" /> <path d=\"M21 19h-5\" /> <path d=\"M21 5h-7\" /> <path d=\"M8 10v4\" /> <path d=\"M8 12H3\" /></g>",
    faceset: "<g fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" data-icon=\"lucide:folder\"><path d=\"M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z\" /></g>",
    // 分布图（训练样本预览）的柱状图图标
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>',
    dist: '<path d="M4 20V10M9 20V5M14 20v-6M19 20V8"/>',
  };

  var CSS = [
    '#app-shell{position:fixed;top:0;left:0;bottom:0;width:232px;z-index:600;',
    'background:var(--card);border-right:1px solid var(--hairline);',
    'transform:translateX(-100%);transition:transform var(--t-sheet) var(--ease-out);',
    'display:flex;flex-direction:column;overflow:hidden}',
    '#app-shell.as-open{transform:translateX(0)}',
    // 换页面时让侧边栏行动：浏览器把它当同一个元素衔接（Chrome）。
    '.as-caption--toggle{display:flex;align-items:center;gap:6px;width:100%;background:none;border:0;cursor:pointer;font:inherit;color:inherit;padding:6px 10px;}',
    '.as-caption--toggle .as-chev{margin-left:auto;transition:transform .2s var(--ease-out);}',
    '.as-caption--toggle[aria-expanded="false"] .as-chev{transform:rotate(-90deg);}',
    '.as-recents[hidden]{display:none;}',
    '@view-transition{navigation:auto}',
    '#app-shell{view-transition-name:app-shell}',
    '::view-transition-group(app-shell){animation-duration:.22s}',
    '#app-shell .as-inner{width:232px;padding:8px var(--sp-2) var(--sp-4);overflow-y:auto;flex:1;min-height:0}',
    '#app-shell .as-head{height:48px;min-height:48px;flex:none;box-sizing:border-box;padding:0 36px 0 var(--sp-4);border-bottom:1px solid var(--hairline);display:flex;align-items:center}',
    '#app-shell .as-head h2{font-size:var(--fs-2);font-weight:600;color:var(--ink);line-height:1.3;margin:0}',
    '#app-shell .as-head h2{overflow-wrap:anywhere;min-width:0}',
    '#app-shell .as-sub{font-size:var(--fs-1);color:var(--ink-2);margin-top:var(--sp-1);font-variant-numeric:tabular-nums}',
    '#app-shell .as-sub span{color:var(--ink)}',
    '#app-shell .as-group{font-size:var(--fs-1);font-weight:500;color:var(--ink-3);padding:var(--sp-3) var(--sp-2) var(--sp-1)}',
    '#app-shell .as-nav{display:flex;flex-direction:column;gap:1px}',
    '#app-shell .as-item{display:flex;align-items:center;gap:var(--sp-2);height:32px;padding:0 var(--sp-2);',
    'border-radius:var(--r-1);color:var(--ink);text-decoration:none;font-size:var(--fs-2);font-weight:400;',
    'transition:background var(--t-hover) var(--ease-out)}',
    '#app-shell .as-item svg{flex:0 0 auto;color:var(--accent);transition:color var(--t-hover) var(--ease-out)}',
    '#app-shell .as-item:hover{background:var(--hover)}',
    '#app-shell .as-item:hover svg{color:var(--ink)}',
    '#app-shell .as-item.as-active{background:var(--hover-strong)}',
    '#app-shell .as-item.as-active svg{color:var(--accent)}',
    '#app-shell .as-feedback{font-size:var(--fs-1);line-height:1.5;color:var(--ink-2);padding:var(--sp-2);overflow-wrap:anywhere}',
    '#app-shell .as-caption{padding:var(--sp-2) var(--sp-2) 2px 30px;font-size:var(--fs-dense);color:var(--ink-3);letter-spacing:.02em}',
    '#app-shell .as-child{display:flex;align-items:center;gap:var(--sp-2);height:28px;',
    'padding:0 var(--sp-2) 0 30px;margin-left:var(--sp-2);border-radius:var(--r-1);',
    'color:var(--ink-2);text-decoration:none;font-size:var(--fs-1);transition:background var(--t-hover) var(--ease-out),color var(--t-hover) var(--ease-out)}',
    '#app-shell .as-child svg{flex:0 0 auto;color:var(--ink-3)}',
    '#app-shell .as-child:hover{background:var(--hover);color:var(--ink)}',
    '#app-shell .as-child.as-active{background:var(--hover);color:var(--ink)}',
    '#app-shell .as-child.as-active svg{color:var(--accent)}',
    '#app-shell .as-child > .as-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
    '#app-shell .as-child .as-cnt{margin-left:auto;flex:0 0 auto;color:var(--ink-3);font-variant-numeric:tabular-nums}',
    '#app-shell-scrim{position:fixed;inset:0;z-index:590;background:var(--scrim);',
    'opacity:0;pointer-events:none;transition:opacity var(--t-sheet) var(--ease-out)}',
    '#app-shell-scrim.as-open{opacity:1;pointer-events:auto}',
    /* push 模式：内容整体让位，侧边栏不盖住页面 */
    'body.as-push #viewport,body.as-push #topbar,body.as-push #grid,body.as-push #grid-pad{transition:none}',
    'body.as-push.as-open #viewport,body.as-push.as-open #topbar,body.as-push.as-open #grid,body.as-push.as-open #grid-pad{margin-left:232px}',
    'body.as-merge.as-push.as-open #app{margin-left:232px}',
    'body #topbar{height:48px;padding:0 var(--sp-4);gap:var(--sp-2);border-bottom:1px solid var(--hairline)}',
    '#app-shell-btn{display:inline-flex;align-items:center;justify-content:center;width:28px;height:28px;',
    'padding:0;border:0;border-radius:var(--r-1);background:transparent;color:var(--ink-2);cursor:pointer;',
    'flex:0 0 auto;transition:background var(--t-hover) var(--ease-out),color var(--t-hover) var(--ease-out)}',
    '#app-shell-btn:hover{background:var(--hover);color:var(--ink)}',
    '#app-shell-btn{z-index:610}',
    '.as-toggle-slot{display:inline-flex;width:28px;height:28px;flex:none}',
    'body.as-open .as-toggle-slot{display:none}',
    'body.as-push #topbar #title,body.as-overlay #topbar #title{visibility:hidden}',
    '#topbar .iconbtn svg{color:var(--accent)}',
    '#topbar .iconbtn:hover:not(:disabled) svg{color:var(--ink)}',
    '#topbar .iconbtn.active svg{color:var(--accent-ink)}',
    '#topbar .iconbtn:disabled svg{color:var(--ink-3)}',
    /* Hot-loaded shared chrome also upgrades an already running gallery. */
    'body:has(#btn-landmarks) #status,body:has(#btn-landmarks) .iconbtn::after{background:var(--panel);color:var(--ink);border:1px solid var(--hairline-strong);box-shadow:var(--shadow-float);text-shadow:none}',
    'body:has(#btn-landmarks) #status{border-radius:var(--r-pill);padding:10px 18px;line-height:1.5;max-width:calc(100vw - 24px);overflow-wrap:anywhere;box-sizing:border-box;z-index:350}',
    'body:has(#btn-landmarks) .iconbtn::after{padding:8px 12px;line-height:1.4;font-weight:500}',
    'body:has(#btn-landmarks) .iconbtn:focus-visible::after{opacity:1}',
    'body:has(#btn-landmarks) #btn-del::after{left:auto;right:0;transform:none}',
    '@supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){body:has(#btn-landmarks) #status,body:has(#btn-landmarks) .iconbtn::after{background:var(--popover);backdrop-filter:blur(24px) saturate(1.3);-webkit-backdrop-filter:blur(24px) saturate(1.3)}}',
    '@media(prefers-reduced-transparency:reduce),(prefers-contrast:more){body:has(#btn-landmarks) #status,body:has(#btn-landmarks) .iconbtn::after{background:var(--panel);backdrop-filter:none;-webkit-backdrop-filter:none;border-color:var(--ink-2)}}'
  ].join('');

  var mounted = null;

  function injectCss() {
    if (document.getElementById('app-shell-style')) return;
    var st = document.createElement('style');
    st.id = 'app-shell-style';
    st.textContent = CSS + '@media(prefers-reduced-motion:reduce){#app-shell,#app-shell-scrim{transition:none}}';
    document.head.appendChild(st);
  }

  function el(html) {
    var t = document.createElement('template');
    t.innerHTML = html.trim();
    return t.content.firstElementChild;
  }

  function svg(inner) {
    return '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">' + inner + '</svg>';
  }

  function buildNav(cfg) {
    var links = cfg.links || {};
    // 登记表/网关给的地址可能带尾部斜杠；统一去掉，免得拼出 //Trainer 这种路径
    function base(url){ return String(url || '').replace(/\/+$/, ''); }
    // 没有 links（换脸/遮罩页没接 /app-shell.json）时按"当前页面的主机名 + 默认端口"拼：
    // 本机是 127.0.0.1，局域网里是 192.168.x.y，同一份代码两边都对。
    var host = (typeof location !== 'undefined' && location.hostname) || '127.0.0.1';
    var C = base(links.center || cfg.controlBase || ('http://' + host + ':6780'));
    // Old gallery processes still pass 6789. Navigation always opens the
    // independent UI, never the trainer-owned HTTP listener.
    var M = base(links.monitor || ('http://' + host + ':6791'));
    var G = base(links.gallery || cfg.galleryBase || ('http://' + host + ':8104'));
    var MG = base(links.merge || ('http://' + host + ':8002'));
    var MK = base(links.mask || ('http://' + host + ':8000'));
    var roots = cfg.roots || {};
    var parts = [];
    // 看板 = 打开看板 + 接着上次配置启动训练（autostart=1 由看板页自己处理：
    // 训练已经在跑时什么都不做，所以这个链接两边都对）。
    parts.push(
      '<a class="as-item" data-key="trainer" data-service="monitor" data-status="trainer" href="' + M + '/Trainer?autostart=1">' + svg(ICON.trainer) +
      '<span>看板</span></a>'
    );
    parts.push(
      '<a class="as-item" data-key="gallery" data-service="gallery" href="' + G + '/">' + svg(ICON.gallery) +
      '<span>脸册</span></a>'
    );
    if (roots.src && roots.src.href) {
      parts.push(
        '<a class="as-child" data-key="gallery-src" data-service="gallery" href="' + roots.src.href + '">' + svg(ICON.faceset) +
        '<span class="as-label">' + (roots.src.label || 'src') + '</span>' +
        (roots.src.count ? '<span class="as-cnt">' + roots.src.count + '</span>' : '') + '</a>'
      );
    }
    if (roots.dst && roots.dst.href) {
      parts.push(
        '<a class="as-child" data-key="gallery-dst" data-service="gallery" href="' + roots.dst.href + '">' + svg(ICON.faceset) +
        '<span class="as-label">' + (roots.dst.label || 'dst') + '</span>' +
        (roots.dst.count ? '<span class="as-cnt">' + roots.dst.count + '</span>' : '') + '</a>'
      );
    }
    parts.push('<a class="as-item" data-key="merge" data-service="merge" href="' + MG + '/">'+svg(ICON.merge)+'<span>换脸</span></a>');
    parts.push('<a class="as-item" data-key="mask" data-service="mask" href="' + MK + '/">'+svg(ICON.mask)+'<span>遮罩</span></a>');
    // 控制中心不在这里：「日常入口」是这四个界面，集中管理页只从单端口入口页进（可选）
    // 放最后：训练样本分布图（/SampleViz 在看服务根路径下）
    return parts.join('');
  }

  // 「最近」子项：list=[{label, path, href}]；纯字符串拼装，方便单测直接切出去跑。
  function recentsHtml(list, galleryBase) {
    var items = (list || []).filter(function (r) { return r && (r.href || r.path); });
    if (!items.length) return '';
    // 「最近」可折叠：带文件夹图标 + 数量，状态记在 localStorage
    var open = true;
    try { open = localStorage.getItem('as-recents-open') !== '0'; } catch (e) {}
    var out = '<button type="button" class="as-caption as-caption--toggle" data-key="recent-head"'
      + ' aria-expanded="' + (open ? 'true' : 'false') + '" title="最近使用的目录">'
      + '<span style="display:inline-flex;flex:0 0 auto">' + svg(ICON.folder) + '</span>'
      + '<span>最近打开</span><span class="as-cnt">' + items.length + '</span>'
      + '<svg class="as-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" data-icon="lucide:chevron-down"'
      + ' stroke-width="2.5" stroke-linecap="round"><path d="m6 9 6 6 6-6"/></svg></button>';
    out += '<div class="as-recents" data-key="recent-list"' + (open ? '' : ' hidden') + '>';
    items.forEach(function (r) {
      var href = r.href || (galleryBase.replace(/\/+$/, '') + '/?root=' + encodeURIComponent(r.path));
      var label = r.label || r.path;
      out += '<a class="as-child" data-key="recent" data-service="gallery" href="' + href + '" title="' + (r.path || '') + '">' +
        svg(ICON.faceset) + '<span class="as-label">' + label + '</span></a>';
    });
    out += '</div>';
    return out;
  }

  var serviceNames={ready:'已启动',stopped:'未启动',starting:'正在启动',stopping:'正在停止',failed:'启动失败',conflict:'端口冲突',unresponsive:'服务未响应',unknown:'状态未知'};
  // 侧边栏只跟「自己的后端」说话：/api/ui-status 看谁在跑，/api/ui-launch 把没跑的拉起来。
  // 跨端口、跨进程都留在 Python 那边，所以不需要控制中心、不需要 iframe 桥、也不跨域。
  function mountServices(cfg,shell){
    var feedback=document.createElement('p');feedback.className='as-feedback';feedback.setAttribute('role','status');feedback.hidden=true;
    shell.querySelector('.as-inner').appendChild(feedback);
    var starting=null;
    function show(message){feedback.textContent=message;feedback.hidden=!message;}
    function paint(services){shell.querySelectorAll('.as-item[data-service]').forEach(function(link){
      // 侧边栏不挂状态点（用户 2026-10-21：没必要）；状态只留在 title 里，鼠标悬停能看到
      var row=services&&services[link.dataset.status||link.dataset.service],state=row&&row.running?'ready':'stopped';
      var statusLabel=serviceNames[state]||serviceNames.unknown;
      link.title=cfg.railHost?link.textContent.trim()+' · '+statusLabel:statusLabel;
      // 拿到真实地址后把 href 对齐：右键/新标签页也不会落到旧端口（SRC/DST 的 ?root= 保留）
      if(row&&row.running&&row.url)link.href=withRoot(link,row.url);
    });}
    async function status(){
      if(typeof fetch!=='function')return {};
      try{
        var response=await fetch('/api/ui-status',{cache:'no-store'});
        if(!response.ok)return {};
        var data=await response.json();
        return (data&&data.services)||{};
      }catch(_){return {};}
    }
    async function launchService(link){
      var response=await fetch('/api/ui-launch/'+encodeURIComponent(link.dataset.service),{
        method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',
        body:JSON.stringify({root:galleryRoot(link)})});
      var result={};
      try{result=await response.json();}catch(_){result={};}
      if(!response.ok)throw new Error(result.error||'启动失败');
      if(result.url)link.href=withRoot(link,result.url);
      return result.url||link.href;
    }
    function galleryRoot(link){
      var url=new URL(link.href,location.href),root=url.searchParams.get('root');
      if(!root){var roots=cfg.roots||{},entry=roots.dst||roots.src;if(entry&&entry.href)root=new URL(entry.href,location.href).searchParams.get('root');}
      return root||'';
    }
    function withRoot(link,url){
      // 跳转时保留链接自己的意图参数：
      //   ?root=      相册的 SRC/DST 子项
      //   ?autostart=1 看板 = 打开看板并接着上次配置启动训练
      var wanted=new URL(link.href,location.href), target=new URL(url,location.href);
      ['root','autostart'].forEach(function(key){
        if(wanted.searchParams.has(key)&&!target.searchParams.has(key))
          target.searchParams.set(key,wanted.searchParams.get(key));
      });
      return target.href;
    }
    function reachable(url){
      // 已经在跑就直接跳，不必先问后端要不要启动
      return new Promise(function(resolve){
        if(!url||typeof fetch!=='function'){resolve(false);return;}
        var done=false,ctrl=window.AbortController?new AbortController():null;
        var timer=setTimeout(function(){if(!done){done=true;resolve(false);}},900);
        fetch(url,{mode:'no-cors',cache:'no-store',signal:ctrl?ctrl.signal:undefined})
          .then(function(){if(!done){done=true;clearTimeout(timer);resolve(true);}})
          .catch(function(){if(!done){done=true;clearTimeout(timer);resolve(false);}});
      });
    }
    async function launch(link){
      if(starting)return;starting=link;link.setAttribute('aria-busy','true');
      try{
        var direct=withRoot(link,link.href);
        if(await reachable(direct)){window.location.assign(direct);return;}
        show('正在启动'+link.textContent.trim()+'…');
        var url=await launchService(link);
        var deadline=Date.now()+90000;
        while(!(await reachable(url))){
          if(Date.now()>deadline)throw new Error('服务启动较慢，稍后再点一次');
          await new Promise(resolve=>setTimeout(resolve,700));
        }
        window.location.assign(withRoot(link,url));
      }catch(error){show(error.message);}finally{link.removeAttribute('aria-busy');starting=null;}
    }
    shell.addEventListener('click',function(event){
      var link=event.target.closest('a[data-service]');
      if(event.defaultPrevented||!link||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
      event.preventDefault();launch(link);
    });
    function refresh(){if(document.hidden)return;return status().then(paint);}
    refresh();document.addEventListener('visibilitychange',refresh);setInterval(refresh,4000);
    return {refresh:refresh};
  }

  function applyLinks(shell, links) {
    // 键名与 sidecar 登记表一致：monitor/gallery/merge/mask（值是完整 URL）
    [['trainer', 'monitor'], ['gallery', 'gallery'], ['merge', 'merge'], ['mask', 'mask']].forEach(function (pair) {
      var url = links[pair[1]];
      var node = shell.querySelector('[data-key="' + pair[0] + '"]');
      if (url && node) node.href = url;
    });
  }

  function contentPosition(){
    var node=document.querySelector('#viewport')||document.querySelector('#topbar')||document.querySelector('body.as-merge #app');
    return node?{node:node,left:node.getBoundingClientRect().left}:null;
  }
  function transitionContent(before){
    if(!before||mounted.mode!=='push'||matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    before.node.getAnimations().forEach(function(a){a.cancel();});
    var dx=before.left-before.node.getBoundingClientRect().left;
    var tokens=getComputedStyle(document.documentElement);
    var duration=tokens.getPropertyValue('--t-sheet').trim();
    var milliseconds=parseFloat(duration)*(duration.endsWith('ms')?1:1000);
    if(dx)before.node.animate([{transform:'translateX('+dx+'px)',opacity:.7},{transform:'none',opacity:1}],{duration:milliseconds||200,easing:tokens.getPropertyValue('--ease-out').trim()||'ease-out'});
  }
  function placeToggle(animate){
    if(!mounted||!mounted.btn||!mounted.slot)return;
    var button=mounted.btn,before=button.getBoundingClientRect(),target=mounted.slot.getBoundingClientRect();
    var isOpen=mounted.shell.classList.contains('as-open');
    var x=isOpen?196:target.left,y=isOpen?8:target.top;
    button.getAnimations().forEach(a=>a.cancel());
    button.style.position='fixed';button.style.left=x+'px';button.style.top=y+'px';
    if(!animate||matchMedia('(prefers-reduced-motion: reduce)').matches)return;
    var tokens=getComputedStyle(document.documentElement),duration=tokens.getPropertyValue('--t-sheet').trim();
    var ms=parseFloat(duration)*(duration.endsWith('ms')?1:1000);
    button.animate([{transform:'translate('+(before.left-x)+'px,'+(before.top-y)+'px)'},{transform:'none'}],
      {duration:ms||200,easing:tokens.getPropertyValue('--ease-out').trim()||'ease-out'});
  }
  function open() {
    if (!mounted) return;
    var before=contentPosition();
    if(before)before.node.getAnimations().forEach(a=>a.cancel());
    mounted.shell.inert = false;
    mounted.shell.classList.add('as-open');
    document.body.classList.add('as-open');
    if (mounted.mode === 'overlay' && mounted.scrim) mounted.scrim.classList.add('as-open');
    if (mounted.btn) mounted.btn.setAttribute('aria-expanded', 'true');
    placeToggle(true);transitionContent(before);
    try { localStorage.setItem('as-open', '1'); } catch (e) {}
  }

  function close() {
    if (!mounted) return;
    var before=contentPosition();
    if(before)before.node.getAnimations().forEach(a=>a.cancel());
    mounted.shell.inert = true;
    mounted.shell.classList.remove('as-open');
    document.body.classList.remove('as-open');
    if (mounted.scrim) mounted.scrim.classList.remove('as-open');
    if (mounted.btn) mounted.btn.setAttribute('aria-expanded', 'false');
    placeToggle(true);transitionContent(before);
    try { localStorage.setItem('as-open', '0'); } catch (e) {}
  }

  function toggle() {
    if (!mounted) return;
    if (mounted.shell.classList.contains('as-open')) close(); else open();
  }

  window.AppShell = {
    /** 挂载侧边栏。
     * @param {object} cfg
     *   active     : 'trainer' | 'gallery' | 'gallery-src' | 'gallery-dst' | 'settings'
     *   mode       : 'push' | 'overlay'
     *   monitorBase: 形如 '' 或 'http://127.0.0.1:6789'
     *   galleryBase: 形如 '' 或 'http://127.0.0.1:8104'
     *   buttonHost : CSS 选择器，汉堡按钮插到哪个元素里
     *   infoEl     : 头部信息（迭代/模型）的文本，可选
     */
    mount: function (cfg) {
      cfg = cfg || {};
      injectCss();
      if (mounted) return mounted;

      var body = document.body;
      var railHost = cfg.railHost && document.querySelector(cfg.railHost);
      var mode = cfg.mode === 'overlay' || innerWidth < 900 ? 'overlay' : 'push';
      if (!railHost) body.classList.add('as-' + mode);

      var shell = el(
        '<div id="app-shell" role="navigation" aria-label="主导航">' +
        '<div class="as-head"><h2></h2></div>' +
        '<div class="as-inner">' +
        '<nav class="as-nav">' + buildNav(cfg) + '</nav>' +
        '</div></div>'
      );
      shell.inert = !railHost;
      (railHost || body).appendChild(shell);
      if(railHost){
        shell.classList.add('as-open');
        shell.querySelectorAll('.as-item').forEach(function(link){
          link.setAttribute('aria-label',link.textContent.trim());
          link.title=link.textContent.trim();
          if(link.dataset.key===cfg.active){link.classList.add('as-active');link.setAttribute('aria-current','page');}
        });
        mounted={shell:shell,mode:'rail',cfg:cfg};
        mounted.services=mountServices(cfg,shell);
        return mounted;
      }
      if(cfg.contentHost){
        var content=document.querySelector(cfg.contentHost);
        var after=cfg.contentAfter&&shell.querySelector('[data-key="'+cfg.contentAfter+'"]');
        if(content){if(after)after.insertAdjacentElement('afterend',content);else shell.querySelector('.as-inner').appendChild(content);}
      }

      var scrim = el('<div id="app-shell-scrim"></div>');
      body.appendChild(scrim);
      scrim.addEventListener('click', close);

      // 汉堡按钮
      var host = cfg.buttonHost ? document.querySelector(cfg.buttonHost) : null;
      var btn = null;
      var slot = null;
      if (host) {
        btn = el(
          '<button id="app-shell-btn" type="button" title="菜单" aria-label="打开菜单" aria-expanded="false">' +
          '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:panel-left" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2" /> <path d="M9 3v18" /></svg></button>'
        );
        slot=document.createElement('span');slot.className='as-toggle-slot';slot.setAttribute('aria-hidden','true');
        host.insertBefore(slot, host.firstChild);body.appendChild(btn);
        btn.setAttribute('aria-controls','app-shell');
        btn.addEventListener('click', toggle);
      }

      // 当前页高亮
      var act = cfg.active || '';
      shell.querySelectorAll('[data-key]').forEach(function (a) {
        if (a.dataset.key === act) { a.classList.add('as-active'); a.setAttribute('aria-current','page'); }
      });

      mounted = { shell: shell, scrim: scrim, btn: btn, slot:slot, mode: mode, cfg: cfg };
      window.AppShell.setTitle(cfg.title || '');
      async function refreshContext(){
        if(document.hidden||cfg.contextEndpoint===false)return;
        try{
          var response=await fetch('/api/sidebar-context');
          if(!response.ok)return;
          var context=await response.json();
          if(context.title)window.AppShell.setTitle(context.title);
        }catch(_){}
      }
      refreshContext();setInterval(refreshContext,5000);
      placeToggle(false);
      mounted.services=mountServices(cfg,shell);

      window.addEventListener('resize', function(){
        var next = cfg.mode === 'overlay' || innerWidth < 900 ? 'overlay' : 'push';
        body.classList.remove('as-push','as-overlay');body.classList.add('as-'+next);mounted.mode=next;
        if(scrim)scrim.classList.toggle('as-open',next==='overlay'&&shell.classList.contains('as-open'));
        placeToggle(false);
      });
      // Esc 关闭
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && shell.classList.contains('as-open')) close();
      });

      // 记得上次的开合状态
      try {
        if (localStorage.getItem('as-open') === '1') open();
      } catch (e) {}

      // 记得侧边栏的滚动位置（切页面回来不跳到顶部）
      try {
        shell.scrollTop = parseInt(localStorage.getItem('as-scroll') || '0', 10) || 0;
        shell.addEventListener('scroll', function () {
          try { localStorage.setItem('as-scroll', String(shell.scrollTop)); } catch (e) {}
        });
      } catch (e) {}

      return mounted;
    },

    open: open,
    close: close,
    toggle: toggle,

    /** 更新头部信息（迭代/speed 这类会变的内容） */
    setInfo: function (html) {
      if (!mounted) return;
      var n = mounted.shell.querySelector('.as-head .as-sub');
      if (n) n.innerHTML = html;
    },

    /** 更新头部标题（模型摘要） */
    setTitle: function (text) {
      if (!mounted) return;
      var n = mounted.shell.querySelector('.as-head h2');
      if (n) { n.textContent = text || ''; n.title = text || ''; }
    },

    /** 更新各界面地址（端口由各页后端从登记表给，不是写死的常量）。值是完整 URL。 */
    setLinks: function (links) {
      if (!mounted || !links) return;
      mounted.cfg.links = Object.assign({}, mounted.cfg.links, links);
      applyLinks(mounted.shell, mounted.cfg.links);
    },

    /** 更新相册子项（拿到 src/dst 目录后调用一次） */
    setRoots: function (roots) {
      if (!mounted) return;
      mounted.cfg.roots=roots;
      var nav = mounted.shell.querySelector('.as-nav');
      if (!nav) return;
      var gallery = nav.querySelector('[data-key="gallery"]');
      if (!gallery) return;
      // 删掉旧的子项
      nav.querySelectorAll('.as-child[data-key^="gallery-"],[data-key="gallery-caption"]').forEach(function (n) { n.remove(); });
      // 两种形状都吃：{items:[{key,label,href,count,active}]}（新，按序渲染）
      // 或旧的 {src,dst}
      var list = [];
      if (roots && Array.isArray(roots.items)) {
        list = roots.items.filter(function (r) { return r && r.href; });
      } else {
        list = ['src', 'dst'].map(function (k) {
          var r = roots && roots[k];
          return r && r.href ? { key: 'gallery-' + k, label: r.label, href: r.href, count: r.count } : null;
        }).filter(Boolean);
      }
      var after = gallery;
      var lastCaption = '';
      list.forEach(function (r) {
        // 小标题（模型名）只在变化时插一条，条目本身只写 src/dst，避免「身份B_SAEHD · dst」撑成两行
        if (r.caption && r.caption !== lastCaption) {
          var cap = el('<div class="as-caption" data-key="gallery-caption">' + r.caption + '</div>');
          after.insertAdjacentElement('afterend', cap);
          after = cap;
          lastCaption = r.caption;
        }
        var node = el(
          '<a class="as-child" data-key="' + (r.key || 'gallery-item') + '" data-service="gallery" href="' + r.href + '" title="' + (r.title || r.label || '') + '">' + svg(ICON.faceset) +
          '<span class="as-label">' + (r.label || '') + '</span>' +
          (r.count ? '<span class="as-cnt">' + r.count + '</span>' : '') + '</a>'
        );
        if (r.active || mounted.cfg.active === r.key) node.classList.add('as-active');
        after.insertAdjacentElement('afterend', node);
        after = node;
      });
    },

    /** 更新「最近用过的目录」（相册页拿到 /api/shell-dirs 的 recents 后调用一次） */
    setRecents: function (list) {
      if (!mounted) return;
      mounted.cfg.recents = list || [];
      var nav = mounted.shell.querySelector('.as-nav');
      if (!nav) return;
      nav.querySelectorAll('[data-key="recent"],[data-key="recent-head"]').forEach(function (n) { n.remove(); });
      var gallery = nav.querySelector('[data-key="gallery"]');
      if (!gallery) return;
      var html = recentsHtml(mounted.cfg.recents, mounted.cfg.links && mounted.cfg.links.gallery);
      if (!html) return;
      // 接在相册那一组子项的末尾（src/dst 之后），不要插到它们中间
      var anchor = gallery;
      while (anchor.nextElementSibling && anchor.nextElementSibling.classList.contains('as-child')) {
        anchor = anchor.nextElementSibling;
      }
      var wrap = document.createElement('div');
      wrap.innerHTML = html.trim();
      var nodes = Array.prototype.slice.call(wrap.children);
      // 折叠交互：点头部就展开/收起，并记住
      nodes.forEach(function (node) {
        if (node.getAttribute && node.getAttribute('data-key') === 'recent-head') {
          node.addEventListener('click', function () {
            var list = nav.querySelector('[data-key="recent-list"]');
            if (!list) return;
            var willOpen = list.hidden;
            list.hidden = !willOpen;
            node.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            try { localStorage.setItem('as-recents-open', willOpen ? '1' : '0'); } catch (e) {}
          });
        }
      });
      var after = anchor;
      nodes.forEach(function (n) {
        after.insertAdjacentElement('afterend', n);
        after = n;
      });
    }
  };
})();
