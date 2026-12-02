(function(){
  'use strict';
  var active=null,serial=0;
  function close(restore){
    if(!active)return;
    var previous=active;active=null;previous.menu.remove();previous.btn.setAttribute('aria-expanded','false');
    document.removeEventListener('pointerdown',outside,true);
    if(restore)previous.btn.focus();
  }
  function outside(event){if(active&&!active.menu.contains(event.target)&&!active.btn.contains(event.target))close(false);}
  function syncButton(sel,btn){
    var option=sel.options[sel.selectedIndex];
    btn.textContent=option?.textContent||'';
    btn.title=option?.title||btn.textContent;
    btn.disabled=sel.disabled;
    btn.setAttribute('aria-label',(sel.getAttribute('aria-label')||'选项')+'：'+btn.textContent);
  }
  function show(api){
    if(active&&active.btn===api.btn){close(true);return;}
    close(false);
    var menu=document.createElement('div');menu.className='menu sm__menu';menu.setAttribute('role','listbox');
    var library=api.sel.id==='library-video'||api.sel.id==='library-model'||api.sel.dataset.library==='model';
    if(library)menu.classList.add('sm__menu--library');
    menu.id=api.sel.id+'-options';menu.setAttribute('aria-label',api.sel.getAttribute('aria-label')||'选项');
    api.btn.setAttribute('aria-controls',menu.id);api.btn.setAttribute('aria-expanded','true');
    var index=Math.max(0,api.sel.selectedIndex),items=[];
    function focus(i){index=(i+items.length)%items.length;items[index].focus();}
    function choose(i){if(api.sel.options[i].disabled)return;const selectId=api.sel.id;api.sel.selectedIndex=i;api.sel.dispatchEvent(new Event('change',{bubbles:true}));api.sync();close(false);
      // Editing may rebuild the inspector. Restore focus to the new control.
      const current=document.getElementById(selectId);if(current?.isConnected)(current.closest('.sm')?.querySelector('.sm__btn')||current).focus();}
    Array.from(api.sel.options).forEach(function(option,i){
      var item=document.createElement('div');item.className='menu__item';item.tabIndex=-1;item.setAttribute('role','option');
      item.setAttribute('aria-selected',String(i===api.sel.selectedIndex));item.setAttribute('aria-disabled',String(option.disabled));
      if(option.title)item.title=option.title;
      else if(library)item.title=option.textContent;
      if(library){
        var label=document.createElement('span');
        label.className='ms-menu-label';label.textContent=option.textContent;
        item.append(label);
      }else item.textContent=option.textContent;
      item.onclick=function(){choose(i);};items.push(item);menu.append(item);
    });
    menu.onkeydown=function(event){
      if(event.key==='ArrowDown'){event.preventDefault();focus(index+1);}
      else if(event.key==='ArrowUp'){event.preventDefault();focus(index-1);}
      else if(event.key==='Home'){event.preventDefault();focus(0);}
      else if(event.key==='End'){event.preventDefault();focus(items.length-1);}
      else if(event.key==='Enter'||event.key===' '){event.preventDefault();choose(index);}
      else if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true);}
      else if(event.key==='Tab')close(false);
    };
    var host=api.btn.closest('dialog[open]')||document.body;host.append(menu);
    var rect=api.btn.getBoundingClientRect();
    if(!library)menu.style.minWidth=Math.min(Math.max(rect.width,140),innerWidth-16)+'px';
    var size=menu.getBoundingClientRect();menu.style.left=Math.max(8,Math.min(rect.right-size.width,innerWidth-size.width-8))+'px';
    menu.style.top=Math.max(8,rect.bottom+size.height+4>innerHeight?rect.top-size.height-4:rect.bottom+4)+'px';
    active={menu:menu,btn:api.btn};document.addEventListener('pointerdown',outside,true);if(items.length)focus(index);
  }
  window.SelectMenu={
    close:function(){close(false);},
    enhance:function(sel){
      if(sel.hasAttribute('data-sm'))return;sel.setAttribute('data-sm','1');
      if(!sel.id)sel.id='select-menu-'+(++serial);
      var wrap=document.createElement('span');wrap.className='sm';sel.parentNode.insertBefore(wrap,sel);wrap.append(sel);
      sel.classList.add('sm__native');sel.tabIndex=-1;sel.setAttribute('aria-hidden','true');
      var btn=document.createElement('button');btn.type='button';btn.className='select--quiet sm__btn';btn.setAttribute('aria-haspopup','listbox');btn.setAttribute('aria-expanded','false');wrap.append(btn);
      btn.dataset.focusLabel=sel.getAttribute('aria-label')||'';
      var api={sel:sel,btn:btn,sync:function(){syncButton(sel,btn);}};
      btn.onclick=function(){show(api);};btn.onkeydown=function(e){if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();show(api);}};
      sel.addEventListener('change',api.sync);api.sync();
    },
    enhanceAll:function(root){(root||document).querySelectorAll('select.select--quiet').forEach(this.enhance);},
    syncAll:function(){document.querySelectorAll('select[data-sm]').forEach(function(sel){var btn=sel.closest('.sm').querySelector('.sm__btn');if(btn)syncButton(sel,btn);});}
  };
  document.addEventListener('DOMContentLoaded',function(){SelectMenu.enhanceAll();});
})();
