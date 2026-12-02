/* 局部阈值修复：纯数据模块（阈值推荐计算 + 区间存取）。
 *
 * 弹层 UI 已随顶栏按钮一起退役（2026-11-07 P3）：身份问题的修法现在
 * 是待检查面板的确认/保留原画/忽略误检，阈值推荐计算留给诊断流程。
 * 本文件只保留：
 *  - 纯逻辑（describeState/recommend/…，可被测试直接调用）
 *  - 已应用区间的存取（ranges/setRanges/…，随项目文档持久化，
 *    workspace-project/export-flow/auto-identity 都在消费）
 * 局部阈值区间由后端在消费期直接生效
 * （identity_threshold_ranges → identity_plan.faces_at）。
 */
(function () {
  'use strict';

  var MIN = 0.30, MAX = 0.90, STEP = 0.02;

  // ── 纯逻辑：可被测试直接调用 ───────────────────────────────────────────
  function cleanScores(scores) {
    var out = [];
    (scores || []).forEach(function (row) {
      if (!row || typeof row !== 'object') return;
      var frame = Number(row.frame), score = Number(row.score);
      if (!Number.isFinite(frame) || !Number.isFinite(score)) return;
      out.push({ frame: frame, score: score });
    });
    out.sort(function (a, b) { return a.frame - b.frame; });
    return out;
  }

  function breaksAt(scores, threshold) {
    var t = Number(threshold);
    if (!Number.isFinite(t)) return [];
    return cleanScores(scores).filter(function (r) { return r.score < t; })
      .map(function (r) { return r.frame; });
  }

  function rangesFromFrames(frames, gap) {
    var step = gap == null ? 1 : gap;
    var sorted = Array.from(new Set((frames || []).map(Number).filter(Number.isFinite))).sort(function (a, b) { return a - b; });
    var out = [];
    sorted.forEach(function (frame) {
      if (out.length && frame - out[out.length - 1].end <= step) out[out.length - 1].end = frame;
      else out.push({ start: frame, end: frame });
    });
    return out;
  }

  function recommend(scores, base) {
    var b = Number.isFinite(Number(base)) ? Number(base) : 0.5;
    var before = breaksAt(scores, b);
    if (!cleanScores(scores).length || !before.length) {
      return { status: 'no-breaks', base: b, before: [], recommended: null, ranges: [], after: [] };
    }
    var recommended = null;
    for (var candidate = MAX; candidate >= MIN; candidate = Math.round((candidate - STEP) * 1000) / 1000) {
      if (!breaksAt(scores, candidate).length) { recommended = Math.round(candidate * 100) / 100; break; }
    }
    if (recommended === null) {
      return { status: 'unfixable', base: b, before: before, recommended: null, ranges: [], after: before };
    }
    return { status: 'ok', base: b, before: before, recommended: recommended,
             ranges: rangesFromFrames(before), after: [] };
  }

  // 五种状态 -> 文案与可用的动作。没有 DOM，方便单测。
  function describeState(input) {
    var settings = (input && input.settings) || {};
    var base = Number.isFinite(Number(settings.threshold)) ? Number(settings.threshold) : 0.5;
    var scores = (input && input.scores) || null;
    if (input && input.busy) {
      return { kind: 'busy', headline: '正在重认', detail: '可以继续操作，随时取消',
               actions: ['cancel'], ranges: [] };
    }
    if (input && input.error) {
      return { kind: 'error', headline: '重认失败', detail: String(input.error),
               actions: ['retry'], ranges: [] };
    }
    if (!scores || !cleanScores(scores).length) {
      return { kind: 'no-data', headline: '还没有身份数据', detail: '运行一次诊断，才能算出推荐阈值',
               actions: ['diagnose'], ranges: [] };
    }
    var result = recommend(scores, base);
    if (result.status === 'no-breaks') {
      return { kind: 'no-breaks', headline: '未发现身份断裂', detail: '当前阈值 ' + base.toFixed(2) + ' 下没有掉帧',
               actions: [], ranges: [] };
    }
    if (result.status === 'unfixable') {
      return { kind: 'unfixable', headline: '阈值降到底也救不回',
               detail: '这 ' + result.before.length + ' 帧可能不是同一人，建议手工处理',
               actions: [], ranges: rangesFromFrames(result.before) };
    }
    return {
      kind: 'ok',
      headline: '当前 ' + base.toFixed(2) + ' · 断裂 ' + result.before.length + ' 帧',
      detail: '推荐 ' + result.recommended.toFixed(2) + '（只作用于断裂帧）',
      actions: ['apply'],
      recommended: result.recommended,
      ranges: result.ranges,
    };
  }

  function parseRanges(text) {
    // "1204-1206, 3200-3218" -> [{start,end}]
    return String(text || '').split(/[,，;；\s]+/).reduce(function (acc, chunk) {
      var m = chunk.match(/^(\d+)\s*[-~–]\s*(\d+)$/);
      if (m) {
        var a = Number(m[1]), b = Number(m[2]);
        acc.push({ start: Math.min(a, b), end: Math.max(a, b) });
      } else if (/^\d+$/.test(chunk)) {
        acc.push({ start: Number(chunk), end: Number(chunk) });
      }
      return acc;
    }, []);
  }

  function state() {
    return {
      settings: (window.MergeIdentity && window.MergeIdentity.settings) ? window.MergeIdentity.settings() : { threshold: 0.5 },
      scores: (window.MergeIdentityFixScores && typeof window.MergeIdentityFixScores === 'function')
        ? window.MergeIdentityFixScores() : window.MergeIdentityFixScores || null,
    };
  }

  // 已应用的局部阈值（导出时会带上）
  var applied = [];

  var ui = {
    describeState: describeState,
    recommend: recommend,
    breaksAt: breaksAt,
    rangesFromFrames: rangesFromFrames,
    parseRanges: parseRanges,
    state: state,
  };

  ui.ranges = function () { return applied.slice(); };
  ui.clearRanges = function () { applied = []; };
  ui.setRanges = function (ranges) { applied = (ranges||[]).map(range=>({...range})); };

  window.MergeIdentityFixApply = function (ranges, threshold) {
    var value = Number(threshold);
    if (!Number.isFinite(value)) return [];
    applied = (ranges || []).map(function (range) {
      return { start: Number(range.start), end: Number(range.end), threshold: value };
    }).filter(function (range) {
      return Number.isInteger(range.start) && Number.isInteger(range.end) && range.end >= range.start;
    });
    if (window.App && window.App.setStatus) {
      window.App.setStatus(applied.length
        ? ('已应用局部阈值 ' + value.toFixed(2) + ' · ' + applied.length + ' 段')
        : '已清除局部阈值', 'ok');
    }
    return applied;
  };

  window.MergeIdentityFix = ui;
})();
