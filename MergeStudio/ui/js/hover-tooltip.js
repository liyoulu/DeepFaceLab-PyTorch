(function () {
  'use strict';

  // Native title tooltips cannot be styled. Suppress the native tooltip only
  // while its owner is active, so existing controls can still update title.
  if (!HTMLElement.prototype.showPopover) return;
  const tip = document.createElement('div');
  tip.id = 'merge-hover-tooltip';
  tip.setAttribute('popover', 'manual');
  tip.setAttribute('role', 'tooltip');
  document.body.append(tip);

  let owner, title, timer, originalDescription;
  const observer = new MutationObserver(records => {
    if (!owner?.isConnected) { hide(); return; }
    if (!records.some(record => record.target === owner && record.type === 'attributes')) return;
    const next = owner.getAttribute('title');
    if (next === '') return;
    if (!next) { hide(); return; }
    title = next;
    owner.title = '';
    if (tip.matches(':popover-open')) show();
  });

  function hide() {
    clearTimeout(timer);
    observer.disconnect();
    if (tip.matches(':popover-open')) tip.hidePopover();
    if (!owner) return;
    if (owner.getAttribute('title') === '') owner.title = title;
    if (originalDescription === null) owner.removeAttribute('aria-describedby');
    else owner.setAttribute('aria-describedby', originalDescription);
    owner = null;
  }

  function show() {
    if (!owner?.isConnected || !owner.getClientRects().length) { hide(); return; }
    tip.textContent = title;
    if (!tip.matches(':popover-open')) tip.showPopover();
    const anchor = owner.getBoundingClientRect();
    const { width, height } = tip.getBoundingClientRect();
    const above = anchor.top - height - 8;
    const below = anchor.bottom + 8;
    tip.style.left = Math.max(8, Math.min(innerWidth - width - 8, anchor.left + (anchor.width - width) / 2)) + 'px';
    tip.style.top = Math.max(8, Math.min(innerHeight - height - 8, below + height <= innerHeight - 8 ? below : above)) + 'px';
    owner.setAttribute('aria-describedby', [originalDescription, tip.id].filter(Boolean).join(' '));
  }

  function activate(target) {
    const anchor = target instanceof Element ? target.closest('[title]') : null;
    if (anchor === owner) return;
    hide();
    const text = anchor?.getAttribute('title');
    if (!text?.trim()) return;
    owner = anchor;
    title = text;
    originalDescription = owner.getAttribute('aria-describedby');
    owner.title = '';
    observer.observe(owner, { attributes: true, attributeFilter: ['title'] });
    observer.observe(document.body, { childList: true, subtree: true });
    timer = setTimeout(show, 450);
  }

  document.addEventListener('pointerover', event => {
    if (!event.buttons && event.pointerType !== 'touch') activate(event.target);
  });
  document.addEventListener('pointerout', event => {
    if (owner && !owner.contains(event.relatedTarget)) hide();
  });
  document.addEventListener('focusin', event => {
    if (event.target.matches(':focus-visible')) activate(event.target);
  });
  document.addEventListener('focusout', event => {
    if (owner && owner.contains(event.target)) hide();
  });
  document.addEventListener('pointerdown', hide, true);
  document.addEventListener('scroll', hide, true);
  document.addEventListener('keydown', event => { if (event.key === 'Escape') hide(); }, true);
  window.addEventListener('resize', hide);
  window.addEventListener('blur', hide);
})();
