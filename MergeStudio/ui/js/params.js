(function () {
  'use strict';

  // 16px 单色线性图标（stroke 1.5，currentColor）
  var ICON = {
    layers: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:layers" aria-hidden="true"><path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z" /> <path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12" /> <path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17" /></svg>',
    eye: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:eye" aria-hidden="true"><path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" /> <circle cx="12" cy="12" r="3" /></svg>',
    split: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:shrink" aria-hidden="true"><path d="m15 15 6 6m-6-6v4.8m0-4.8h4.8" /> <path d="M9 19.8V15m0 0H4.2M9 15l-6 6" /> <path d="M15 4.2V9m0 0h4.8M15 9l6-6" /> <path d="M9 4.2V9m0 0H4.2M9 9 3 3" /></svg>',
    mask: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:paintbrush" aria-hidden="true"><path d="m14.622 17.897l-10.68-2.913" /> <path d="M18.376 2.622a1 1 0 1 1 3.002 3.002L17.36 9.643a.5.5 0 0 0 0 .707l.944.944a2.41 2.41 0 0 1 0 3.408l-.944.944a.5.5 0 0 1-.707 0L8.354 7.348a.5.5 0 0 1 0-.707l.944-.944a2.41 2.41 0 0 1 3.408 0l.944.944a.5.5 0 0 0 .707 0z" /> <path d="M9 8c-1.804 2.71-3.97 3.46-6.583 3.948a.507.507 0 0 0-.302.819l7.32 8.883a1 1 0 0 0 1.185.204C12.735 20.405 16 16.792 16 15" /></svg>',
    blur: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:circle-dashed" aria-hidden="true"><path d="M10.1 2.182a10 10 0 0 1 3.8 0" /> <path d="M13.9 21.818a10 10 0 0 1-3.8 0" /> <path d="M17.609 3.721a10 10 0 0 1 2.69 2.7" /> <path d="M2.182 13.9a10 10 0 0 1 0-3.8" /> <path d="M20.279 17.609a10 10 0 0 1-2.7 2.69" /> <path d="M21.818 10.1a10 10 0 0 1 0 3.8" /> <path d="M3.721 6.391a10 10 0 0 1 2.7-2.69" /> <path d="M6.391 20.279a10 10 0 0 1-2.69-2.7" /></svg>',
    drop: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:palette" aria-hidden="true"><path d="M12 22a1 1 0 0 1 0-20 10 9 0 0 1 10 9 5 5 0 0 1-5 5h-2.25a1.75 1.75 0 0 0-1.4 2.8l.3.4a1.75 1.75 0 0 1-1.4 2.8z" /> <circle cx="13.5" cy="6.5" r=".5" fill="currentColor" /> <circle cx="17.5" cy="10.5" r=".5" fill="currentColor" /> <circle cx="6.5" cy="12.5" r=".5" fill="currentColor" /> <circle cx="8.5" cy="7.5" r=".5" fill="currentColor" /></svg>',
    scale: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:zoom-in" aria-hidden="true"><circle cx="11" cy="11" r="8" /> <line x1="21" x2="16.65" y1="21" y2="16.65" /> <line x1="11" x2="11" y1="8" y2="14" /> <line x1="8" x2="14" y1="11" y2="11" /></svg>',
    sparkle: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:sparkles" aria-hidden="true"><path d="M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z" /> <path d="M20 2v4" /> <path d="M22 4h-4" /> <circle cx="4" cy="20" r="2" /></svg>',
    wand: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:diamond" aria-hidden="true"><path d="M2.7 10.3a2.41 2.41 0 0 0 0 3.41l7.59 7.59a2.41 2.41 0 0 0 3.41 0l7.59-7.59a2.41 2.41 0 0 0 0-3.41l-7.59-7.59a2.41 2.41 0 0 0-3.41 0Z" /></svg>',
    motion: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:gauge" aria-hidden="true"><path d="m12 14 4-4" /> <path d="M3.34 19a10 10 0 1 1 17.32 0" /></svg>',
    wave: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:activity" aria-hidden="true"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" /></svg>',
    export: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:image" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2" ry="2" /> <circle cx="9" cy="9" r="2" /> <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" /></svg>',
    grid: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-icon="lucide:image-down" aria-hidden="true"><path d="M10.3 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10l-3.1-3.1a2 2 0 0 0-2.814.014L6 21" /> <path d="m14 19 3 3v-5.5" /> <path d="m17 22 3-3" /> <circle cx="9" cy="9" r="2" /></svg>'
  };

  var CT_MODES = [
    { v: 'none', label: '不迁移' },
    { v: 'rct', label: 'RCT' },
    { v: 'mt', label: 'MT' },
    { v: 'lut', label: 'LUT' },
    { v: 'lct', label: 'LCT' },
    { v: 'mkl', label: 'MKL' },
    { v: 'idt', label: 'IDT' },
    { v: 'sot-m', label: 'SOT-M' },
    { v: 'mix-m', label: 'MIX-M' }
  ];
  var CT_INT_TO_STR = { 0: 'none', 1: 'rct', 2: 'lct', 3: 'mkl', 4: 'mkl', 5: 'idt', 6: 'idt', 7: 'sot-m', 8: 'mix-m', 9: 'mt', 10: 'lut' };

  function icon(name) {
    if (name === 'none') return '';
    return '<span class="irow__icon" aria-hidden="true">' + (ICON[name] || ICON.layers) + '</span>';
  }

  // 悬停说明跟随当前选择：说明不进选项文本，只在 title 里。
  function syncHint(sel) {
    if (!sel) return;
    var notes = sel._notes || {};
    var base = sel.dataset.hint || '';
    var note = notes[sel.value];
    sel.title = (base ? base + ' · ' : '') + (note ? '当前：' + note : '');
  }

  window.Params = {
    init: function () {
      this.initDetectorDropdowns();
      this.initMergeParams();
      this.initChangeListeners();
      this.refreshUI();
    },

    initDetectorDropdowns: function () {
      // 当前默认在首位，其余按常用场景排列；保留已有选项值和保存的选择。
      // 推荐依据本机权重的抽样结果，不把模型名当作贴边对齐的保证。
      var detectors = [
        { v: 'RetinaFace_10g',  label: 'RetinaFace_10g',  note: '当前默认，精度用作对照' },
        { v: 'TinyMog',         label: 'TinyMog',         note: '整片优先，大脸需抽查' },
        { v: 'YoloV11nFace',    label: 'YoloV11nFace',    note: '近景备选，注意漏脸' },
        { v: 'S3FD',            label: 'S3FD',            note: '疑难补检，较慢' },
        { v: 'RetinaFace_500m', label: 'RetinaFace_500m', note: '轻量备选' },
        { v: 'YoloV5Face',      label: 'YoloV5Face',      note: '兼容备选' },
        { v: 'MogFace',         label: 'MogFace',         note: '人群场景备选，较慢' },
        { v: 'DamoFD',          label: 'DamoFD',          note: '兼容备选' },
        { v: 'CenterFace',      label: 'CenterFace',      note: '兼容备选' },
        { v: 'MTCNN',           label: 'MTCNN',           note: '兼容备选，较慢' },
        { v: 'BlazeFace',       label: 'BlazeFace',       note: '轻量备选' },
        { v: 'YOLOv8',          label: 'YOLOv8',          note: '当前权重需抽查漏脸' },
        { v: 'ULFD',            label: 'ULFD',            note: '非首选，需核对框坐标' },
        { v: 'LightweightFD',   label: 'LightweightFD',   note: '非首选，需核对框坐标' },
      ];
      var landmarkers = [{ v: 'insightface-2d106det', label: '2d106det' }];
      var faceTypes = ['whole_face', 'full_face', 'half_face', 'midfull_face', 'head'];
      this.fillSelect('detector-select', detectors);
      this.fillSelect('landmarker-select', landmarkers);
      this.fillSelect('face-type-select', faceTypes);
    },

    fillSelect: function (id, options) {
      var sel = document.getElementById(id);
      if (!sel) return;
      sel.innerHTML = options.map(function (o) {
        if (o && typeof o === 'object') {
          // 说明不进选项文本：列表只留模型名，取舍写到悬停提示里。
          return '<option value="' + o.v + '"' + (o.note ? ' title="' + o.note + '"' : '') + '>' + o.label + '</option>';
        }
        return '<option value="' + o + '">' + o + '</option>';
      }).join('');
      var notes = {};
      options.forEach(function (o) { if (o && typeof o === 'object' && o.note) notes[o.v] = o.note; });
      if (Object.keys(notes).length) {
        sel._notes = notes;
        if (!sel.dataset.hint) sel.dataset.hint = sel.getAttribute('title') || '';
        sel.addEventListener('change', function () { syncHint(sel); });
        syncHint(sel);
      }
    },

    syncHints: function () {
      document.querySelectorAll('select[data-hint]').forEach(syncHint);
    },

    // 一行：图标 + 标签 + 右侧控件（控件一律右对齐）
    rowHTML: function (iconName, label, controlHTML, rowId) {
      return '<div class="irow"' + (rowId ? ' id="' + rowId + '"' : '') + '>' + icon(iconName) +
        '<span class="irow__label">' + label + '</span>' + controlHTML + '</div>';
    },

    // 下拉：平时只有圆形箭头底座，hover 才出圆角矩形
    selectHTML: function (id, key, items, activeValue) {
      return '<select id="' + id + '" class="select--quiet' +
        '" data-key="' + key + '" aria-label="' + key + '">' +
        items.map(function (it) {
          var v = (it.v !== undefined) ? it.v : it;
          var lb = (it.label !== undefined) ? it.label : it;
          var on = String(v) === String(activeValue) ? ' selected' : '';
          return '<option value="' + v + '"' + on + (it.note ? ' title="' + it.note + '"' : '') + '>' + lb + '</option>';
        }).join('') +
        '</select>';
    },

    // 数值框：左侧复位按钮（与右侧单位对称）+ 可拖动数字 + 单位
    numHTML: function (param, min, max, val, unit, step) {
      return '<span class="field--num param-slider" data-param="' + param + '"' +
        ' data-min="' + min + '" data-max="' + max + '" data-step="' + (step || 1) + '"' +
        ' data-default="' + val + '"' +
        ' title="上下拖动微调，Shift 十倍，Alt 微调">' +
        '<button type="button" class="field__reset" aria-label="复位" title="复位"></button>' +
        '<input class="param-slider__input" type="text" value="' + val + '" aria-label="' + param + '">' +
        '<span class="field__unit">' + (unit || '') + '</span>' +
        '</span>';
    },

    initMergeParams: function () {
      var container = document.getElementById('merge-params');
      if (!container) return;

      container.innerHTML =
        // ---- 合成 ----
        '<div class="kicker">合成</div>' +
        '<div class="igroup">' +
        this.rowHTML('layers', '合成方式',
          this.selectHTML('mode-select', 'mode', [
            { v: 'overlay', label: 'OVERLAY' },
            { v: 'hist-match', label: 'HIST-MATCH' },
            { v: 'seamless', label: 'SEAMLESS' },
            { v: 'raw-rgb', label: 'RAW-RGB' }
          ], 'overlay')) +
        '<div class="irow">' + icon('eye') +
        '<span class="irow__label">调试视图</span>' +
        '<button type="button" class="switch" id="btn-toggle-debug" role="switch" aria-checked="false" aria-label="调试视图"></button>' +
        '</div>' +
        '</div>' +

        // ---- 遮罩：标题行右侧直接给模式下拉 ----
        '<div class="kicker kicker--row">遮罩' +
        this.selectHTML('mask-mode-select', 'mask_mode', [
          { v: 4, label: 'PRD×DST', note: '将预测脸与原片脸的遮罩相乘，保留两者重叠的区域。' },
          { v: 2, label: 'PRD', note: '使用预测脸的遮罩。' },
          { v: 1, label: 'DST', note: '使用原片人脸地标生成的凸包遮罩。' }
        ], 4) +
        '</div>' +
        '<div class="igroup">' +
        this.rowHTML('mask', 'Xseg model',
          this.selectHTML('seg-mode-select', 'seg_mode', [
            { v: 'model', label: 'DFM' },
            { v: 'xseg', label: 'XSeg' },
            { v: 'xseglite', label: 'XSegLite' }
          ], 'model')) +
        this.rowHTML('split', '侵蚀', this.numHTML('erode_mask_modifier', -100, 100, 0, '')) +
        this.rowHTML('blur', '羽化', this.numHTML('blur_mask_modifier', -100, 100, 0, '')) +
        '</div>' +

        // ---- 色彩 ----
        '<div class="kicker">色彩</div>' +
        '<div class="igroup">' +
        this.rowHTML('drop', '色彩迁移', this.selectHTML('color-transfer-select', 'color_transfer_mode', CT_MODES, 'rct')) +
        this.rowHTML('scale', '人脸缩放', this.numHTML('output_face_scale', -50, 50, 0, '%')) +
        '</div>' +

        // ---- 画质 ----
        '<div class="kicker">画质</div>' +
        '<div class="igroup">' +
        this.rowHTML('sparkle', '超分', this.numHTML('super_resolution_power', 0, 100, 0, '%')) +
        this.rowHTML('wand', '锐化', this.selectHTML('sharpen-mode-select', 'sharpen_mode', [
          { v: 0, label: '关闭' },
          { v: 1, label: 'box' },
          { v: 2, label: 'gaussian' }
        ], 0)) +
        this.rowHTML('wand', '锐化强度', this.numHTML('blursharpen_amount', 0, 100, 0, '%'), 'row-sharpen-amount') +
        this.rowHTML('motion', '动态模糊', this.numHTML('motion_blur_power', 0, 100, 0, '%')) +
        this.rowHTML('wave', '降噪', this.numHTML('image_denoise_power', 0, 500, 0, '')) +
        this.rowHTML('grid', '双三次降质', this.numHTML('bicubic_degrade_power', 0, 100, 0, '%')) +
        '</div>' +

        // ---- 导出 ----
        '<div class="kicker">导出</div>' +
        '<div class="igroup">' +
        this.rowHTML('export', '缓存帧格式',
          '<select id="export-format" class="select--quiet" aria-label="缓存帧格式" title="导出中间帧的格式：JPEG 体积小、PNG 无损但占空间">' +
          '<option value="jpg">JPEG</option>' +
          '<option value="png">PNG</option>' +
          '</select>') +
        '</div>';

      // 初值是直接写进 HTML 的，这里按默认值算一次「已改动」状态，复位按钮才会显示
      container.querySelectorAll('.irow').forEach(function(row){
        var label = row.querySelector('.irow__label');
        if(label) row.querySelectorAll('input,select').forEach(function(field){field.setAttribute('aria-label',label.textContent);});
      });
      container.querySelectorAll('.field--num.param-slider').forEach(function (box) {
        var def = parseFloat(box.dataset.default || '0');
        var inp = box.querySelector('.param-slider__input');
        var cur = parseFloat(inp ? inp.value : '0');
        if (!isNaN(cur)) box.classList.toggle('is-dirty', Math.round(cur) !== Math.round(def));
      });

      // 自绘 Apple 式下拉接管（原生 select 只留值与 change 语义）
      if (window.SelectMenu) window.SelectMenu.enhanceAll(container);
      this.syncSharpenAmount();
    },

    initChangeListeners: function () {
      var self = this;

      ['detector-select', 'landmarker-select', 'face-type-select'].forEach(function (id) {
        var node = document.getElementById(id);
        if (!node) return;
        node.addEventListener('change', function () {
          var app = window.App;
          if (!app) return;
          var prevDetector = app.state.detector, prevLandmarker = app.state.landmarker;
          app.state.detector = document.getElementById('detector-select').value;
          app.state.landmarker = document.getElementById('landmarker-select').value;
          app.state.config.face_type = document.getElementById('face-type-select').value;
          // 换检测器/标记器：必须重跑检测，否则会沿用上一套框（预览里看不出来已切换）
          var needsRedetect = (prevDetector !== app.state.detector) || (prevLandmarker !== app.state.landmarker);
          if (needsRedetect) {
            // 与调阈值（秒级重放）不同：检测器进了层签名，改动必然整片重扫，要如实告知代价。
            if (window.WorkspaceProject?.active() || window.AutoIdentity?.asset?.()) {
              app.setStatus('检测器已更改：人物分析将按新检测器整片重扫，完成后预览与导出自动更新', 'live');
            }
            app.loadFrame(app.state.currentFrame, { forceDetect: true });
          } else app.loadFrame(app.state.currentFrame);
        });
      });

      // 锐化关闭时，强度没有作用：整行变灰并停止交互
      var sharpenMode = document.getElementById('sharpen-mode-select');
      if (sharpenMode) sharpenMode.addEventListener('change', function () { self.syncSharpenAmount(); });

      // 所有下拉统一走 data-key：字符串直接写，整型参数转数字
      var INT_KEYS = { mask_mode: 1, sharpen_mode: 1 };
      document.querySelectorAll('#params-panel .select--quiet[data-key]').forEach(function (sel) {
        sel.addEventListener('change', function () {
          var app = window.App;
          if (!app) return;
          var key = this.dataset.key;
          app.state.config[key] = INT_KEYS[key] ? parseInt(this.value, 10) : this.value;
          app.remergeFrame(app.state.currentFrame);
        });
      });

      // 检测模式：改配置要重新检测
      var dm = document.getElementById('detect-mode-select');
      if (dm) {
        if (window.App) dm.value = window.App.state.config.detect_mode || 'skip_dfl';
        dm.addEventListener('change', function () {
          var app = window.App;
          if (app) { app.state.config.detect_mode = this.value; app.loadFrame(app.state.currentFrame); }
        });
      }

      // 人脸留边：config 存 0.0–2.0，界面显示 0–200
      var fm = document.querySelector('.field--num[data-param="face_margin"]');
      if (fm && window.App) {
        var fmInp = fm.querySelector('.param-slider__input');
        if (fmInp) fmInp.value = Math.round(window.App.state.config.face_margin * 100);
      }

      // 调试开关
      var dbg = document.getElementById('btn-toggle-debug');
      if (dbg) {
        dbg.addEventListener('click', function () {
          var on = this.getAttribute('aria-checked') !== 'true';
          this.setAttribute('aria-checked', on ? 'true' : 'false');
          var app = window.App;
          if (app) {
            app.state.config.show_debug = on;
            app.remergeFrame(app.state.currentFrame);
          }
        });
      }
    },

    refreshUI: function () {
      var app = window.App;
      if (!app) return;
      var cfg = app.state.config;

      var detSel = document.getElementById('detector-select');
      if (detSel) detSel.value = app.state.detector;
      var lmSel = document.getElementById('landmarker-select');
      if (lmSel) lmSel.value = app.state.landmarker;
      var ftSel = document.getElementById('face-type-select');
      if (ftSel) ftSel.value = cfg.face_type || 'whole_face';
      var dmSel = document.getElementById('detect-mode-select');
      if (dmSel) dmSel.value = cfg.detect_mode || 'skip_dfl';
      // 上面是程序赋值，不触发 change：手动同步一次悬停说明，别让 title 停在首项。
      this.syncHints();

      // 数值框
      document.querySelectorAll('.param-slider').forEach(function (sl) {
        var param = sl.dataset.param;
        var inp = sl.querySelector('.param-slider__input');
        if (!param || !inp) return;
        var raw = cfg[param];
        if (raw === undefined) return;
        inp.value = param === 'face_margin' ? Math.round(raw * 100) : raw;
        if (window.App && window.App._applySliderVisual) window.App._applySliderVisual(sl, parseFloat(inp.value));
        // 值来自后端配置时也要重算「已改动」，复位按钮才会显形
        var def = parseFloat(sl.dataset.default || '0');
        sl.classList.toggle('is-dirty', Math.round(parseFloat(inp.value)) !== Math.round(def));
      });

      // 下拉
      var modeSel = document.getElementById('mode-select');
      if (modeSel && cfg.mode) modeSel.value = cfg.mode;
      var segSel = document.getElementById('seg-mode-select');
      if (segSel && cfg.seg_mode) segSel.value = cfg.seg_mode;
      var maskSel = document.getElementById('mask-mode-select');
      if (maskSel && cfg.mask_mode !== undefined) maskSel.value = String(cfg.mask_mode);
      var sharpSel = document.getElementById('sharpen-mode-select');
      if (sharpSel) sharpSel.value = String(cfg.sharpen_mode || 0);
      var ctSel = document.getElementById('color-transfer-select');
      if (ctSel) {
        var ct = cfg.color_transfer_mode;
        if (typeof ct === 'number') ct = CT_INT_TO_STR[ct] || 'rct';
        ctSel.value = ct || 'none';
      }

      var dbgBtn = document.getElementById('btn-toggle-debug');
      if (dbgBtn) dbgBtn.setAttribute('aria-checked', cfg.show_debug ? 'true' : 'false');

      // 程序化赋值不会触发 change，这里把自绘下拉的显示同步一次
      if (window.SelectMenu) window.SelectMenu.syncAll();
      if (window.Params) window.Params.syncSharpenAmount();
    },

    syncSharpenAmount: function () {
      var sel = document.getElementById('sharpen-mode-select');
      var row = document.getElementById('row-sharpen-amount');
      if (!sel || !row) return;
      var off = String(sel.value) === '0';
      row.classList.toggle('is-collapsed', off);
      row.setAttribute('aria-hidden', off ? 'true' : 'false');
      row.setAttribute('aria-disabled', off ? 'true' : 'false');
      row.querySelectorAll('input, button').forEach(function (el) { el.disabled = off; });
    }
  };
})();
