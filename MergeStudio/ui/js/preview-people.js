/* Preview boxes are tied to the frame that was actually painted. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  let frame, menu, enabled = false;
  const colour = id => {
    let hash = 0;
    for (const ch of String(id)) hash = (Math.imul(hash, 31) + ch.codePointAt(0)) >>> 0;
    return hash % 360;
  };
  function close() {
    menu?.remove();
    menu = null;
  }
  function clear() {
    frame = null;
    close();
    window.CutEditor?.highlightPerson?.();
    $('preview-person-boxes')?.replaceChildren();
  }
  function current(value) {
    if (!value || value !== frame || App._frameGen !== value.generation || App._playInterval || App._buffering || window.Heat?.playing || $('app').classList.contains('review-mode') || window.IdentityReview?.opened) return false;
    const location = CutEditor.frameLocation(App.state.currentFrame);
    return App.state.currentFrame === value.sequenceFrame && location?.clipId === value.location.clipId &&
      location?.assetId === value.location.assetId && location?.frame === value.location.frame && location?.path === value.location.path;
  }
  function render() {
    const layer = $('preview-person-boxes');
    if (!layer) return;
    if (!current(frame)) { clear(); return; }
    const canvas = Preview.canvasDetection, fit = canvas?._fit;
    const image = canvas?._lastImg;
    if (!fit || !image) return;
    const bounds = canvas.getBoundingClientRect(), parent = layer.getBoundingClientRect();
    const sx = bounds.width / canvas.width, sy = bounds.height / canvas.height;
    const people = MergeIdentity.people();
    window.CutEditor?.highlightPerson?.();
    layer.replaceChildren();
    for (const row of frame.faces) {
      const face = row.face, rect = face.rect;
      if (!rect || rect.length !== 4 || !rect.every(Number.isFinite) || face.alignment_quality?.ok === false || face.identity?.status === 'manual_ignored') continue;
      const [l, t, r, b] = rect;
      if (l >= r || t >= b) continue;
      const person = personFor(row, people);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = person ? 'preview-person-box is-bound' : 'preview-person-box';
      if (person) button.style.setProperty('--person-hue', colour(person.id));
      button.style.left = (bounds.left - parent.left + (fit.x + l * fit.w / frame.width) * sx) + 'px';
      button.style.top = (bounds.top - parent.top + (fit.y + t * fit.h / frame.height) * sy) + 'px';
      button.style.width = ((r-l) * fit.w / frame.width * sx) + 'px';
      button.style.height = ((b-t) * fit.h / frame.height * sy) + 'px';
      const label = document.createElement('span');
      const model = matchedModel(row);
      label.textContent = person ? person.label + ' · ' + (person.needsBinding ? '待分配' : person.model ? MergeIdentity.modelLabel(person.model) : '忽略')
        : model ? '试换 · ' + MergeIdentity.modelLabel(model) : '分配模型';
      button.setAttribute('aria-label', '人脸 ' + (row.faceIdx + 1) + '，' + label.textContent);
      button.setAttribute('aria-haspopup', 'dialog');
      button.append(label);
      const value = frame;
      if (person) {
        let hovered = false, focused = false;
        const highlight = () => {
          if (current(value)) CutEditor.highlightPerson?.(hovered || focused ? person.id : '');
        };
        button.onpointerenter = () => { hovered = true; highlight(); };
        button.onpointerleave = () => { hovered = false; highlight(); };
        button.onfocus = () => { focused = button.matches(':focus-visible'); highlight(); };
        button.onblur = () => { focused = false; highlight(); };
      }
      button.onclick = () => open(value, row, button);
      layer.append(button);
    }
  }
  function personId(row) {
    const identity = row.face.identity;
    return MergeIdentity.personReferences()[row.key]?.person_id ||
      (['matched', 'original_person'].includes(identity?.status) ? identity.person_id : '') || '';
  }
  /* 已合成的人脸不必再让人手动分配：全片同一人/单人试换时后端只给模型不给人物，
     这里按实际合成的模型回落到唯一绑定该人物的人；配角（未匹配）仍显示「分配模型」。 */
  function matchedModel(row) {
    const identity = row.face.identity;
    return identity?.status === 'matched' ? identity.model || row.face.applied_model || '' : '';
  }
  function personFor(row, people) {
    const direct = people.find(person => person.id === personId(row));
    if (direct) return direct;
    const model = matchedModel(row);
    if (!model) return null;
    const bound = people.filter(person => person.model);
    const same = bound.filter(person => person.model === model);
    if (same.length === 1) return same[0];
    return bound.length === 1 ? bound[0] : null;
  }
  function place(panel, anchor) {
    const box = anchor.getBoundingClientRect();
    const size = panel.getBoundingClientRect();
    panel.style.left = Math.max(8, Math.min(box.left, innerWidth - size.width - 8)) + 'px';
    const below = box.bottom + 4;
    const top = below + size.height <= innerHeight - 8 ? below : box.top - size.height - 4;
    panel.style.top = Math.max(8, top) + 'px';
  }
  async function open(value, row, anchor) {
    if (!current(value)) return;
    close();
    const panel = document.createElement('div');
    panel.className = 'menu sm__menu preview-person-menu';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '选择模型');
    panel.tabIndex = -1;
    panel.textContent = '正在读取模型…';
    document.body.append(panel);
    panel.anchor = anchor;
    menu = panel;
    place(panel, anchor);
    panel.focus();
    try {
      const models = await MergeIdentity.models();
      if (menu !== panel || !current(value)) return;
      const people = MergeIdentity.people();
      const person = personFor(row, people);
      const id = person?.id || '';
      const shortlist = CutEditor.document()?.candidateModelIds || [];
      const choices = window.CandidateModels.options(models, [
        ...shortlist, App.state.modelKey, ...people.map(p => p.model)
      ]);
      const currentModel = person ? (person.needsBinding ? '' : person.model || '') : matchedModel(row);
      const selectedModel = window.CandidateModels.options(models, [currentModel])[0];
      const selectedId = currentModel ? selectedModel?.id || selectedModel?.name || currentModel : '';
      panel.replaceChildren();
      for (const choice of choices) {
        const choiceId = choice.id || choice.name;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'menu__item';
        button.textContent = choice.label || choice.name;
        button.disabled = choiceId === selectedId;
        button.setAttribute('aria-current', String(button.disabled));
        button.onclick = async () => {
          if (!current(value) || menu !== panel || panel.inert) return;
          panel.inert = true;
          App.setPanelLoading('loading-swapped', true, '正在合成…');
          let bindingStarted = false;
          try {
            const model = await MergeIdentity.modelKey(choiceId);
            if (current(value) && menu === panel) {
              bindingStarted = CutEditor.bindPreviewFace(value.location, row, id, model, id);
              if (bindingStarted) {App.rememberModel?.(model);close();}
            }
          } catch (error) { App.setStatus(error.message, 'error'); }
          finally {
            panel.inert = false;
            if (!bindingStarted && (App._frameGen === value.generation || menu === panel)) {
              App.setPanelLoading('loading-swapped', false);
            }
          }
        };
        panel.append(button);
      }
      if (!choices.length) panel.textContent = '请先在模型库加入备选模型';
      place(panel, anchor);
    } catch (error) {
      if (menu === panel) {
        panel.textContent = error.message;
        place(panel, anchor);
      }
    }
  }
  window.PreviewPeople = {
    get enabled() { return enabled; }, colour, clear, render,
    commit(sequenceFrame, generation, image, faces, allowed) {
      clear();
      const location = enabled && allowed && CutEditor.frameLocation(sequenceFrame);
      if (!location || !faces.length) return;
      frame = { sequenceFrame, generation, location, width:image.naturalWidth, height:image.naturalHeight, faces };
      render();
    }
  };
  document.addEventListener('DOMContentLoaded', async () => {
    try {
      const response = await fetch('/api/preview-people/availability');
      enabled = response.ok && (await response.json()).enabled === true;
    } catch (_) { return; }
    if (!enabled) return;
    window.CandidateModels?.refresh();
    document.addEventListener('pointerdown', event => { if (menu && !menu.contains(event.target) && !event.target.closest('.preview-person-box')) close(); });
    document.addEventListener('keydown', event => {
      if (menu && event.key === 'Escape') {
        event.preventDefault();
        const anchor = menu.anchor;
        close();
        anchor.focus();
      }
    });
    const canvas = $('canvas-detection');
    new MutationObserver(() => { close(); render(); }).observe(canvas, { attributes:true, attributeFilter:['style','width','height'] });
    new MutationObserver(() => { if ($('app').classList.contains('review-mode')) clear(); }).observe($('app'), { attributes:true, attributeFilter:['class'] });
    new ResizeObserver(() => { close(); render(); }).observe($('preview-detection'));
    if (App.state.videoPath && !App._playInterval) void App.loadFrame(App.state.currentFrame);
  });
})();
