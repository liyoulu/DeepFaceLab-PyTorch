(function () {
  'use strict';

  const BASE = '/api';
  async function jsonResponse(response){
    let data;
    try{data=await response.json();}catch(_){throw Error('请求失败（HTTP '+response.status+'），请重试');}
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'请求失败（HTTP '+response.status+'）');
    return data;
  }

  window.API = {
    async analyzeFrame() { throw Error('旧预览已退役，请使用项目流'); },
  async remergeFrame() { throw Error('旧预览已退役，请使用项目流'); },

  async alignFrame(data) {
    return jsonResponse(await fetch(BASE + '/preview/align-frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }));
  },

  async openProject(path) {
      return jsonResponse(await fetch(BASE + '/project/open', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      }));
    },

    async selectVideo(path) {
      return jsonResponse(await fetch(BASE + '/select-video', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      }));
    },

    async getFrame(idx, quality, path, sourceOnly, options) {
      var url = BASE + '/preview/frame/' + idx;
      var params = [];
      if (quality) params.push('q=' + quality);
      if (path) params.push('path=' + encodeURIComponent(path));
      if (sourceOnly) params.push('src=original');
      if (options?.readAhead&&!sourceOnly) params.push('ahead=true');
      if (params.length) url += '?' + params.join('&');
      return await fetch(url, options?.signal ? { signal: options.signal } : undefined);
    },






    async noFaceScan(path, jobId, cancel, fingerprint) {
      var response=await fetch(BASE+'/timeline/no-face-scan'+(jobId?'/'+encodeURIComponent(jobId)+(cancel?'/cancel':''):''),
        jobId&&!cancel?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({video_path:path,fingerprint})});
      var data=await response.json();
      if(!response.ok)throw Object.assign(Error(data.detail||'无脸扫描失败'),{
        status:response.status,retryAfter:Number(response.headers.get('Retry-After'))||0
      });
      return data;
    },
    /* 「无法判定」的那一段重试：先丢掉这份扫描证据，再从头扫一遍。 */
    async forgetScan(path, fingerprint) {
      var response=await fetch(BASE+'/timeline/no-face-scan/forget',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({video_path:path,fingerprint})});
      var data=await response.json();
      if(!response.ok)throw Object.assign(Error(data.detail||'无法重新扫描'),{status:response.status});
      return data;
    },
    async backgroundAnalysisProgress() {
      var response=await fetch(BASE+'/timeline/analysis-progress');
      return response.ok?response.json():null;
    },



    async getExportFeatures() {
      var response=await fetch(BASE+'/export/features');
      if(!response.ok||!(response.headers.get('Content-Type')||'').includes('application/json'))return {};
      return response.json();
    },

    async inspectExport(path) {
      var response=await fetch(BASE+'/export/inspect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({video_path:path})});
      var data=await response.json();if(!response.ok)throw Error(data.detail||'无法核对源视频');return data;
    },

    async startExport(data) {
      return jsonResponse(await fetch(BASE + '/export/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      }));
    },

    async getExportProgress(id) {
      const response = await fetch(BASE + '/export/progress/' + id + '?_=' + Date.now());
      const data = await response.json();
      if (!response.ok) { const error = new Error(data.detail || '无法读取导出进度'); error.status = response.status; throw error; }
      return data;
    },

    async cancelExport(id) {
      return jsonResponse(await fetch(BASE + '/export/cancel/' + id, { method: 'POST' }));
    },

    // 强制复位导出状态（清掉卡死的 running 标记 + 杀掉残留 ffmpeg）
    async resetExport() {
      return jsonResponse(await fetch(BASE + '/export/reset', { method: 'POST' }));
    },

    async getModels() {
      return jsonResponse(await fetch(BASE + '/models'));
    },

    async loadModel(name) {
      return jsonResponse(await fetch(BASE + '/models/load', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      }));
    },

    async getStatus(lists) {
      var url = BASE + '/status';
      if (lists) url += '?lists=1';
      return jsonResponse(await fetch(url));
    },


    async computeEmbeddings(data) {
      return jsonResponse(await fetch(BASE + '/face/compute-embeddings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      }));
    },


  };
})();
