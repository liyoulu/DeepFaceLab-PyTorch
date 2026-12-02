/* Directory settings, read-only discovery status and generated-cache controls. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const panel = $('global-settings-dialog');
  const editor = $('settings-directory-editor');
  const confirm = $('settings-cache-confirm');
  const labels = {models:'DFM 模型', videos:'视频'};
  const stateLabels = {scan:'扫描中…', ready:'扫描完成', missing:'目录不可用',
    partial:'部分内容无法读取', error:'读取失败', off:'已停用'};
  const scopes = {models:'settings-model-directories',videos:'settings-video-directories'};
  const tabs = [...panel.querySelectorAll('[data-settings-tab]')];
  const cacheInputs = [...panel.querySelectorAll('[data-cache-kind]')];
  const directoryButtons = [...panel.querySelectorAll('[data-add-directory]')];
  let directories, request, timer, editing, saving = false, cache, clearing = false, confirmKinds = [];
  let directoryError = '';
  const drawn = {}, observed = {};

  async function api(path, method = 'GET', body) {
    const response = await fetch('/api/library/' + path, {
      method, ...(method === 'GET' && {signal:AbortSignal.timeout(8000)}),
      ...(body && {headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    });
    if (response.status === 404 || !response.headers.get('content-type')?.includes('application/json')) {
      throw Error('当前服务未加载设置接口，请重启 MergeStudio 服务后刷新。');
    }
    const data = await response.json();
    if (!response.ok) {
      const error = Error(typeof data.detail === 'string' ? data.detail : '请求失败（HTTP ' + response.status + '）');
      error.status = response.status;
      throw error;
    }
    return data;
  }
  function button(label, run, css = 'btn btn--quiet') {
    const node = document.createElement('button');
    node.type = 'button';
    node.className = css;
    node.textContent = label;
    node.onclick = run;
    return node;
  }
  function drawDirectories() {
    for (const control of directoryButtons) control.disabled = !directories || saving;
    for (const [kind, id] of Object.entries(scopes)) {
      const host = $(id);
      const rows = directories?.[kind] || [];
      const signature = JSON.stringify([saving,Boolean(directories),directoryError,rows.map(({scan,...row}) => row)]);
      if (signature === drawn[kind]) continue;
      drawn[kind] = signature;
      const focusPath = host.contains(document.activeElement) && document.activeElement.dataset.directoryPath;
      const nodes = rows.map((entry, index) => {
        const row = document.createElement('div');
        row.className = 'settings-directory-row';
        const info = document.createElement('div');
        const path = document.createElement('strong');
        path.textContent = entry.path;
        const meta = document.createElement('div');
        meta.className = 'settings-directory-meta';
        const count = document.createElement('span');
        count.textContent = entry.count == null ? '已发现 —' : '已发现 ' + entry.count + (kind === 'models' ? ' 个模型' : ' 段视频');
        const status = document.createElement('span');
        status.className = 'settings-directory-state';
        status.dataset.state = entry.status;
        status.textContent = stateLabels[entry.status];
        meta.append(count,status);
        info.append(path,meta);
        const actions = document.createElement('div');
        actions.className = 'settings-directory-actions';
        const toggle = button('', async () => {
          await saveDirectory(kind, rows.map((item,i) => i === index ? {...item,enabled:!item.enabled} : item));
          [...host.querySelectorAll('[role=switch]')].find(item => item.dataset.directoryPath === entry.path)?.focus();
        }, 'settings-directory-switch');
        toggle.dataset.directoryPath = entry.path;
        toggle.setAttribute('role','switch');
        toggle.setAttribute('aria-label','扫描 ' + entry.path);
        toggle.setAttribute('aria-checked',String(entry.enabled));
        const edit = button('编辑', () => openEditor(kind, index));
        const remove = button('移除', () => void saveDirectory(kind, rows.filter((_,i) => i !== index)));
        for (const control of [toggle,edit,remove]) control.disabled = saving;
        actions.append(toggle,edit,remove);
        row.append(info,actions);
        return row;
      });
      if (!nodes.length) {
        const empty = document.createElement('p');
        empty.className = 'settings-storage-empty';
        empty.textContent = directories ? '还没有添加目录。'
          : directoryError ? '目录配置暂不可用。' : '正在读取目录设置…';
        nodes.push(empty);
      }
      host.replaceChildren(...nodes);
      if (focusPath) [...host.querySelectorAll('[role=switch]')].find(item => item.dataset.directoryPath === focusPath)?.focus();
    }
  }
  function accept(data) {
    if (directories && data.revision < directories.revision) return;
    if (directoryError) {
      directoryError = '';
      $('settings-directory-feedback').textContent = '';
    }
    directories = data;
    drawDirectories();
    for (const [kind, rows] of Object.entries({models:data.models,videos:data.videos})) {
      const settled = rows.every(row => row.status !== 'scan');
      const signature = JSON.stringify(rows.map(row => [row.path,row.enabled,row.scan]));
      if (!settled || observed[kind] === signature) continue;
      if (observed[kind] !== undefined || rows.some(row => row.enabled)) {
        if (kind === 'models') void window.App?.refreshModelLibrary(true);
        else void window.ProjectSidebar?.refresh();
      }
      observed[kind] = signature;
    }
    clearTimeout(timer);
    if (Object.keys(scopes).some(kind => data[kind].some(row => row.status === 'scan'))) {
      timer = setTimeout(sync,1100);
    }
  }
  function sync() {
    if (request || saving) return request;
    clearTimeout(timer);
    request = api('directories').then(accept).catch(error => {
      directoryError = error.name === 'TimeoutError' ? '读取目录配置超时。重新打开设置时会再试。' : error.message;
      $('settings-directory-feedback').textContent = directoryError;
      drawDirectories();
    }).finally(() => {request = null;});
    return request;
  }
  function openEditor(kind,index = -1) {
    editing = {kind,path:directories[kind][index]?.path};
    $('settings-directory-editor-title').textContent = (index < 0 ? '添加' : '编辑') + labels[kind] + '目录';
    $('settings-directory-path').value = directories[kind][index]?.path || '';
    $('settings-directory-error').textContent = '';
    editor.showModal();
  }
  async function saveDirectory(kind, rows, fromEditor = false) {
    if (saving) return false;
    saving = true;
    const message = $(fromEditor ? 'settings-directory-error' : 'settings-directory-feedback');
    $('settings-directory-save').disabled = true;
    drawDirectories();
    try {
      const data = await api('directories/' + kind, 'PUT', {revision:directories.revision,
        rows:rows.map(({path,enabled}) => ({path,enabled}))});
      accept(data);
      $('settings-directory-feedback').textContent = '已保存目录设置。';
      return true;
    } catch (error) {
      message.textContent = error.message;
      if (error.status === 409) void api('directories').then(accept).catch(() => {});
      return false;
    } finally {
      saving = false;
      $('settings-directory-save').disabled = false;
      drawDirectories();
    }
  }
  for (const control of directoryButtons) control.onclick = () => openEditor(control.dataset.addDirectory);
  $('settings-directory-cancel').onclick = () => editor.close();
  $('settings-directory-form').onsubmit = async event => {
    event.preventDefault();
    const {kind,path} = editing;
    const rows = directories[kind].slice();
    const index = rows.findIndex(row => row.path === path);
    if (path && index < 0) {
      $('settings-directory-error').textContent = '这个目录已从读取列表移除。';
      return;
    }
    const entry = {path:$('settings-directory-path').value.trim(),enabled:index < 0 || rows[index].enabled};
    if (index < 0) rows.push(entry);
    else rows[index] = entry;
    if (await saveDirectory(kind,rows,true)) editor.close();
  };

  function format(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024**2) return (bytes/1024).toFixed(1) + ' KB';
    return (bytes/1024**2).toFixed(1) + ' MB';
  }
  const selected = () => cacheInputs.filter(input => input.checked && !input.disabled).map(input => input.dataset.cacheKind);
  function total(kinds, source = cache) {
    return kinds.reduce((sum,kind) => sum + source[kind].diskBytes + source[kind].memoryBytes, 0);
  }
  function drawCache() {
    cacheInputs.forEach(input => {
      const kind = input.dataset.cacheKind;
      const entry = cache?.[kind];
      input.disabled = clearing || !entry?.count;
      const text = entry ? [entry.diskBytes ? format(entry.diskBytes) + ' 磁盘' : '',
        entry.memoryBytes ? format(entry.memoryBytes) + ' 内存' : ''].filter(Boolean).join(' · ') || '0 B' : '—';
      $('settings-cache-' + kind + '-usage').value = text;
    });
    const kinds = selected();
    $('settings-cache-estimate').value = cache && kinds.length ? '预计释放 ' + format(total(kinds)) : '';
    $('settings-cache-clear').disabled = clearing || !kinds.length;
  }
  async function readCache() {
    try {cache = await api('cache');drawCache();}
    catch (error) {$('settings-cache-feedback').textContent = error.message;}
  }
  cacheInputs.forEach(input => input.onchange = drawCache);
  $('settings-cache-clear').onclick = () => {
    confirmKinds = selected();
    if (!confirmKinds.length) return;
    $('settings-cache-confirm-summary').textContent = '预计释放 ' + format(total(confirmKinds)) + '。清理后会按需重新生成。';
    confirm.returnValue = '';
    confirm.showModal();
  };
  confirm.addEventListener('close', async () => {
    if (confirm.returnValue !== 'clear' || clearing) return;
    clearing = true;
    drawCache();
    try {
      const result = await api('cache/clear','POST',{kinds:confirmKinds});
      cache = result.remaining;
      const skipped = Object.values(result.cleared).reduce((sum,entry) => sum+entry.skipped,0);
      $('settings-cache-feedback').textContent = '已释放 ' + format(total(confirmKinds,result.cleared)) +
        (skipped ? '，' + skipped + ' 个正在使用的文件已跳过。' : '。');
    } catch (error) {$('settings-cache-feedback').textContent = error.message;}
    finally {clearing = false;drawCache();}
  });
  tabs.forEach(tab => tab.onclick = () => {
    for (const item of tabs) {
      item.setAttribute('aria-pressed',String(item === tab));
      $('settings-' + item.dataset.settingsTab).hidden = item !== tab;
    }
    if (tab.dataset.settingsTab === 'directories') void sync();
    if (tab.dataset.settingsTab === 'cache') void readCache();
  });
  window.LibrarySettings = {sync, open() {
    const active = tabs.find(tab => tab.getAttribute('aria-pressed') === 'true');
    active?.click();
  }};
  window.addEventListener('focus',sync);
  document.addEventListener('DOMContentLoaded',() => {drawDirectories();void sync();});
})();
