/* Model library and saved project shortlist shared by the face menus. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const project = () => window.WorkspaceProject?.active?.() ? window.CutEditor?.document?.() : null;
  const key = row => row.id || row.name;
  const endpoint = row => '/api/library/models/' + encodeURIComponent(key(row));
  const faceIcon = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>';
  const sort = $('model-sort');
  const parameters = new Map();
  const names = new Intl.Collator(undefined, {numeric:true, sensitivity:'base'});
  let catalogue = [], libraryState = 'loading', backendModel = '';
  let scope = 'all', selected = '', signature, applying = false, uploading = false, uploadModel;
  let groupRequest, groupState = 'idle', togglingFavorite = false, catalogueSignature;

  try {
    const saved = localStorage.getItem('ms-model-library-sort');
    if ([...sort.options].some(option => option.value === saved)) sort.value = saved;
  } catch {}

  function options(models, ids) {
    const rows = models || catalogue;
    const out = new Map();
    for (const id of ids || []) {
      if (!id) continue;
      const name = id.split(/[\\/]/).pop().replace(/\.dfm$/i, '');
      const path = id.replaceAll('\\', '/').toLowerCase();
      const row = rows.find(model => key(model) === id)
        || rows.find(model => model.path?.replaceAll('\\', '/').toLowerCase() === path)
        || rows.find(model => model.name === name);
      const resolved = row ? key(row) : id;
      if (!out.has(resolved)) out.set(resolved, row || {id, label:name, missing:true});
    }
    return [...out.values()];
  }

  function getCurrent(doc) {
    const state = App.state;
    return options(catalogue, [state.modelKey || state.loadedModel || (doc ? doc.defaultModel : backendModel)])[0];
  }

  function ordered(rows) {
    const recent = new Map((App.recentModels?.() || []).map((id, index) => [id, index]));
    return rows.sort((a,b) => {
      const order = sort.value === 'recent'
        ? (recent.get(key(a)) ?? Infinity) - (recent.get(key(b)) ?? Infinity)
        : sort.value === 'size' ? (b.size_mb ?? -1) - (a.size_mb ?? -1) : 0;
      return order || names.compare(a.name || a.label, b.name || b.label) || names.compare(key(a), key(b));
    });
  }

  function face(host, row) {
    const url = row.faceRevision ? endpoint(row) + '/face?v=' + encodeURIComponent(row.faceRevision) : '';
    if (host.dataset.face === url) return;
    host.dataset.face = url;
    host.innerHTML = faceIcon;
    if (!url) return;
    const image = document.createElement('img');
    image.alt = '';
    image.loading = 'lazy';
    image.onerror = () => image.remove();
    image.src = url;
    host.append(image);
  }

  function drawList(rows, related, current, host, message) {
    const next = JSON.stringify([rows, related, current, selected, libraryState, message]);
    if (next === signature) return;
    signature = next;
    const focused = host.contains(document.activeElement);
    const children = [];
    for (const row of rows) {
      const id = key(row);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'model-library-row';
      button.setAttribute('aria-pressed', String(id === selected));
      button.dataset.modelId = id;
      const image = document.createElement('span');
      image.className = 'model-library-row__face';
      face(image, row);
      const copy = document.createElement('span');
      copy.className = 'model-library-row__copy';
      const name = document.createElement('strong');
      name.textContent = row.label || row.name;
      button.title = row.label || row.name;
      const state = row.missing ? '模型文件不可用' : id === current ? '使用中' : related.includes(id) ? '当前项目' : '';
      const detail = document.createElement('small');
      detail.textContent = [row.favorite ? '★' : '', row.format === 'dfm' ? 'DFM' : row.format === 'dfl' ? '训练检查点' : '', state].filter(Boolean).join(' · ');
      copy.append(name, detail);
      button.append(image, copy);
      button.onclick = () => {selected = id; render();};
      children.push(button);
    }
    if (message) {
      const line = document.createElement('p');
      line.className = 'project-library__message';
      line.textContent = message;
      children.push(line);
    }
    host.replaceChildren(...children);
    if (focused) (host.querySelector('[aria-pressed="true"]') || $('model-query')).focus({preventScroll:true});
  }

  function readParameters(row) {
    const id = key(row);
    if (row.missing || parameters.has(id)) return;
    const pending = {state:'loading'};
    parameters.set(id, pending);
    fetch(endpoint(row) + '/parameters').then(async response => {
      if (!response.ok) throw Error('读取参数失败');
      return response.json();
    }).then(data => {
      if (parameters.get(id) === pending) parameters.set(id, data);
    }).catch(() => {
      if (parameters.get(id) === pending) parameters.set(id, {state:'error'});
    }).finally(render);
  }

  function setScope(button) {
    scope = button.dataset.modelScope;
    document.querySelectorAll('[data-model-scope]').forEach(item =>
      item.setAttribute('aria-pressed', String(item === button)));
    render();
  }

  function readGroups() {
    if (groupState !== 'idle') return;
    groupState = 'loading';
    const request = groupRequest = fetch('/api/library/model-groups');
    request.then(async response => {
      if (!response.ok) throw Error('读取模型分组失败');
      const data = await response.json();
      if (request !== groupRequest) return;
      for (const [id, info] of Object.entries(data.parameters)) parameters.set(id, info);
      groupState = 'ready';
      const sizes = new Set(Object.values(data.parameters).map(info => info.resolution?.join(' × ')).filter(Boolean));
      const buttons = [...sizes].sort(names.compare).map(size => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'project-collection';
        button.textContent = size;
        button.dataset.modelScope = 'size:' + size;
        button.setAttribute('aria-pressed', String(scope === button.dataset.modelScope));
        button.onclick = () => setScope(button);
        return button;
      });
      $('model-resolution-groups').replaceChildren(...buttons);
      render();
    }).catch(() => {if (request === groupRequest) {groupState = 'error';render();}});
  }

  function inScope(row, group) {
    if (group === 'faces') return Boolean(row.faceRevision);
    if (group === 'favorites') return Boolean(row.favorite);
    const data = parameters.get(key(row));
    if (group.startsWith('size:')) return data?.resolution?.join(' × ') === group.slice(5);
    if (group === 'arch:df') return /\bdf(?=$|[^a-z])/i.test(data?.architecture || '');
    if (group === 'arch:liae') return /\bliae(?:large\b|(?=$|[^a-z]))/i.test(data?.architecture || '');
    return true;
  }

  function drawDetails(row, doc, current, candidateId) {
    const id = key(row);
    const data = parameters.get(id);
    const empty = data?.state === 'loading' ? '读取中…' : data?.state === 'error' ? '读取失败' : '未记录';
    const busy = applying || uploading;
    const multiple = doc?.people.length > 1;
    $('model-detail-name').textContent = row.label || row.name;
    $('model-resolution').textContent = Array.isArray(data?.resolution) ? data.resolution.join(' × ') : empty;
    $('model-architecture').textContent = data?.architecture || empty;
    const label = row.faceRevision ? '更换脸图' : '上传脸图';
    const preview = $('model-face-preview');
    face(preview, row);
    preview.disabled = busy || row.missing === true;
    preview.setAttribute('aria-label', label);
    preview.title = label;
    const upload = $('model-face-upload');
    upload.textContent = uploading ? '正在保存…' : label;
    upload.disabled = preview.disabled;
    const favorite = $('model-favorite');
    favorite.textContent = row.favorite ? '取消收藏' : '收藏';
    favorite.setAttribute('aria-pressed', String(Boolean(row.favorite)));
    favorite.disabled = togglingFavorite || row.missing === true;
    const apply = $('model-apply');
    apply.textContent = applying ? '正在加载…' : row.format === 'dfl' ? '转换并加载'
      : id === current ? '当前使用中' : doc ? '用于当前项目' : '加载模型';
    apply.disabled = busy || Boolean(multiple) || row.missing === true || id === current;
    const shortlist = $('model-shortlist');
    shortlist.hidden = !doc || (!candidateId && (row.format !== 'dfm' || id === current));
    shortlist.textContent = candidateId ? '移出备选' : '加入备选';
    shortlist.disabled = busy;
    const note = $('model-details-note');
    note.hidden = !multiple;
    note.textContent = '多人项目可在人物卡片为各人物选择模型。';
  }

  function render() {
    const browser = $('model-browser');
    if (!browser || browser.hidden) return;
    const doc = project();
    const current = getCurrent(doc);
    const currentKey = current && key(current);
    const candidates = doc?.candidateModelIds || [];
    const candidateByKey = new Map(candidates.map(id => [key(options(catalogue, [id])[0]),id]));
    const relatedRows = options(catalogue, doc ? [currentKey, doc.defaultModel, ...candidates, ...doc.people.map(person => person.model)] : []);
    const related = relatedRows.map(key);
    const search = $('model-query').value.trim().toLocaleLowerCase();
    const visible = scope === 'project' ? relatedRows : catalogue;
    const rows = ordered(visible.filter(row => inScope(row, scope) &&
      [row.label, row.name, row.format].some(value => value?.toLocaleLowerCase().includes(search))));
    const row = rows.find(item => key(item) === selected) || rows.find(item => key(item) === currentKey) || rows[0];
    if (row) selected = key(row);
    const host = $('model-list');
    const filteringGroup = scope.startsWith('arch:') || scope.startsWith('size:');
    const message = libraryState === 'error' ? '模型目录读取失败，请检查全局设置中的目录。'
      : filteringGroup && groupState === 'error' ? '分组读取失败。'
      : !rows.length ? libraryState === 'loading' ? '正在读取模型…'
        : filteringGroup && groupState === 'loading' ? '正在读取分组…'
        : scope === 'project' && !doc ? '打开项目后可查看其模型。' : '没有符合条件的模型。' : '';
    host.setAttribute('aria-busy', String(libraryState === 'loading'));
    $('model-count').value = rows.length + ' 个模型';
    drawList(rows, related, currentKey, host, message);
    $('model-details').hidden = !row;
    if (!row) return;
    readParameters(row);
    drawDetails(row, doc, currentKey, candidateByKey.get(selected));
  }

  function showModels(show) {
    $('project-collections').hidden = $('project-browser').hidden = show;
    $('model-collections').hidden = $('model-browser').hidden = !show;
    $('library-view-models').setAttribute('aria-pressed', String(show));
    $('library-view-assets').setAttribute('aria-pressed', String(!show));
    window.ProjectSidebar?.show(true);
    void window.LibrarySettings?.sync();
    if (show && groupState === 'error') groupState = 'idle';
    if (show) readGroups();
    render();
  }

  $('library-view-models').onclick = () => showModels(true);
  $('library-view-assets').onclick = () => showModels(false);
  const modelDisclosure = $('model-collections-disclosure'), modelChildren = $('model-collections-children');
  if (modelDisclosure && modelChildren) modelDisclosure.onclick = () => {
    modelChildren.hidden = !modelChildren.hidden;
    modelDisclosure.setAttribute('aria-expanded', String(!modelChildren.hidden));
  };
  for (const button of document.querySelectorAll('[data-model-scope]')) {
    button.onclick = () => setScope(button);
  }
  $('model-query').oninput = render;
  sort.onchange = () => {
    try {localStorage.setItem('ms-model-library-sort', sort.value);} catch {}
    render();
  };
  $('model-apply').onclick = async () => {
    applying = true;
    render();
    try {await App.selectModel(selected);}
    finally {applying = false;render();}
  };
  $('model-shortlist').onclick = () => {
    const doc = project();
    if (!doc) return;
    const saved = (doc.candidateModelIds || []).find(id => key(options(catalogue, [id])[0]) === selected);
    if (saved) CutEditor.removeCandidateModels([saved]);
    else CutEditor.addCandidateModels([selected]);
    void window.AutoIdentity?.maybeBindPrimary?.();
    render();
  };

  const input = $('model-face-input');
  $('model-face-preview').onclick = $('model-face-upload').onclick = () => {
    uploadModel = catalogue.find(row => key(row) === selected);
    if (uploadModel) input.click();
  };
  async function saveFace(row, file) {
    if (uploading) throw Error('请等待当前脸图保存完成');
    if (file.size > 12 * 1024 * 1024) throw Error('脸图不能超过 12 MB');
    uploading = true;
    render();
    try {
      const response = await fetch(endpoint(row) + '/face', {method:'PUT', body:file});
      const data = await response.json();
      if (!response.ok || !data.faceRevision) throw Error(data.detail || '脸图未能保存');
      for (const item of [row, ...catalogue.filter(item => key(item) === key(row))]) item.faceRevision = data.faceRevision;
      App.setStatus('已保存「' + row.name + '」的脸图','live');
    } finally {uploading = false;render();}
  }
  input.onchange = async () => {
    const [file] = input.files;
    input.value = '';
    if (!file || !uploadModel) return;
    try {await saveFace(uploadModel, file);}
    catch (error) {App.setStatus(error.message,'error');}
  };
  $('model-favorite').onclick = async () => {
    const row = catalogue.find(item => key(item) === selected);
    if (!row || togglingFavorite) return;
    togglingFavorite = true;
    render();
    try {
      const response = await fetch(endpoint(row) + '/favorite', {
        method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({favorite:!row.favorite})
      });
      const data = await response.json();
      if (!response.ok) throw Error(data.detail || '更新收藏失败');
      for (const item of [row, ...catalogue.filter(item => key(item) === key(row))]) item.favorite = data.favorite;
    } catch (error) {App.setStatus(error.message,'error');}
    finally {togglingFavorite = false;render();}
  };

  window.CandidateModels = {
    render(models, state) {
      catalogue = models;
      libraryState = state;
      if (state === 'ready') {
        const next = JSON.stringify(models.map(row => [key(row),row.size_mb,row.modifiedNs]));
        if (next !== catalogueSignature) {
          catalogueSignature = next;
          groupRequest = null;
          groupState = 'idle';
          parameters.clear();
        }
        if (!$('model-browser').hidden) readGroups();
      }
      render();
    },
    refresh: render,
    available() {
      const doc = project();
      const current = getCurrent(doc);
      return options(catalogue, [current && key(current), ...(doc?.candidateModelIds || [])]);
    },
    setBackendModel(name) {backendModel = name;render();},
    list: () => catalogue,
    saveFace,
    options
  };
})();
