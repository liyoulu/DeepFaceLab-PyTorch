(function () {
  'use strict';
  const select = document.getElementById('training-model');
  const start = document.getElementById('training-start');
  const message = document.getElementById('training-message');

  async function loadModels() {
    try {
      const response = await fetch('/api/training/models', {cache: 'no-store'});
      if (!response.ok) throw new Error('模型列表读取失败');
      const data = await response.json();
      select.replaceChildren();
      for (const model of data.models) {
        const duplicate = data.models.some(other => other !== model && other.label === model.label);
        select.add(new Option(duplicate ? model.label + ' · ' + model.directory : model.label, model.id));
      }
      if (!data.models.length) select.add(new Option('没有可用的训练模型', ''));
      select.disabled = !data.models.length;
      start.disabled = !data.models.length;
      window.SelectMenu.syncAll();
    } catch (error) {
      message.textContent = error.message;
    }
  }

  start.addEventListener('click', async function () {
    start.disabled = true;
    message.textContent = '正在启动训练…';
    try {
      const response = await fetch('/api/training/start-selected', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({model: select.value})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '启动失败');
      location.assign(start.dataset.boardUrl);
    } catch (error) {
      message.textContent = error.message;
      start.disabled = false;
    }
  });
  loadModels();
})();
