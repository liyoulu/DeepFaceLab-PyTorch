const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../../tools/faceid_browser.py'), 'utf8');
const code = source.slice(source.indexOf('let albumTransition = null;'),
  source.indexOf('// ── 组内视图：全部脸图 ──'));

async function check({reduced = false, fail = false, priorFaces = false, slowDecode = false, windowed = false,
  zoom = 0, sameAlbum = false, cancel = false} = {}) {
  let removed = 0, frames = 0, animations = [], reveals = [], opened = [], flashes = [], decoded = 0, resolveFlight;
  const warmSources = [];
  const flightFinished = new Promise(resolve => { resolveFlight = resolve; });
  let releaseDecode;
  const imageReady = new Promise(resolve => { releaseDecode = resolve; });
  const flight = {style: {}, isConnected: true, removeAttribute() {}, setAttribute() {},
    remove() { removed++; this.isConnected = false; },
    animate(keys, opts) {
      animations.push({keys, opts});
      return {finished: animations.length === 1 ? flightFinished : Promise.resolve(), cancel() {}};
    }};
  const cover = {complete: true, naturalWidth: 200, decode: () => Promise.resolve(),
    getBoundingClientRect: () => ({left: 20, top: 100, width: 200, height: 200}),
    cloneNode: () => flight};
  const card = {dataset: {cover: 'a.jpg'}, querySelector: () => cover};
  const gridImages = [0, 1].map(i => ({loading: 'lazy',
    getBoundingClientRect: () => ({top: 60 + i * 125, bottom: 180 + i * 125}),
    decode: () => {decoded++;return slowDecode ? imageReady : Promise.resolve();}}));
  const grid = {style: {}, querySelector: () => priorFaces ? {} : null,
    querySelectorAll: () => gridImages,
    animate(keys, opts) {reveals.push({keys, opts});return {finished:Promise.resolve(),cancel(){}};},
    getBoundingClientRect: () => ({left: 0, top: 40, width: 800, height: 600})};
  const scroll = {scrollTop: 0,
    getBoundingClientRect: () => ({left: 0, top: 40, bottom: 640, width: 800, height: 600})};
  const actualImage = {getBoundingClientRect: () => ({left: 10, top: windowed ? 42 : 46,
    width: 120, height: 120})};
  const ctx = vm.createContext({currentGroup: null, GRID_WINDOW_THRESHOLD: 1200,
    sliderGroup: sameAlbum ? 'album' : 'other',
    allGroups: [{name: 'album', count: windowed ? 2000 : 100}],
    document: {getElementById: id => id === 'grid' ? grid : scroll,
      body: {appendChild() {}}, querySelector: () => actualImage},
    getComputedStyle: () => ({paddingTop: '4px', paddingLeft: '4px',
      paddingRight: '4px', columnGap: '4px', getPropertyValue: () => zoom ? `${zoom}px` : ''}),
    matchMedia: () => ({matches: reduced}),
    Image: class {set src(url) {warmSources.push(url);} decode() {return Promise.resolve();}},
    requestAnimationFrame: fn => {frames++; fn();},
    setTimeout,clearTimeout,
    fetchGroup: async () => ({faces: ['a.jpg']}),
    flashStatus: message => flashes.push(message),
    openGroup: async (name, opts) => {
      opened.push({name, opts});
      if (opts?.holdGrid) grid.style.opacity = '0';
      ctx.currentGroup = name;
      if (fail) throw Error('network');
    }});
  vm.runInContext(code, ctx);
  const pending = ctx.openGroupAnimated('album', card);
  await new Promise(setImmediate);
  if (!reduced) {
    assert.ok(frames >= 1, 'cover flight starts after a compositor frame');
    assert.ok(animations.length >= 1, 'flight animation exists right after the first frame');
    // 网格在飞行期间就建好（但保持 opacity:0），这样淡入才能和飞行尾段重叠
    assert.ok(opened.length <= 1, 'grid is built at most once during the flight');
    assert.equal(warmSources.length, 1, 'target photos start decoding during the flight');
    assert.equal(warmSources[0], '/api/face/album/a.jpg?t=1');
    // 两个关键帧 + 贝塞尔：交给合成器插值，不再采 41 帧（那样会一顿一顿）
    assert.equal(animations[0].keys.length, 2, 'only start/end keyframes');
    assert.match(String(animations[0].opts.easing), /^linear\(/, 'spring easing compiles to CSS linear()');
    const stops = String(animations[0].opts.easing).slice(7, -1).split(',').map(Number);
    assert.ok(stops.length > 40, 'spring is sampled densely: ' + stops.length);
    assert.ok(Math.max.apply(null, stops) > 1.0, 'spring overshoots before settling');
    assert.ok(Math.abs(stops[stops.length - 1] - 1) < 0.01, 'ends exactly at rest');
    assert.ok(animations[0].opts.duration >= 460 && animations[0].opts.duration <= 760,
      'duration comes from the spring settle time: ' + animations[0].opts.duration);
    assert.equal(animations[0].keys[0].opacity, 1, 'flight stays opaque');
    assert.match(animations[0].keys[1].transform, /^translate\(/, 'ends as a transform matrix');
    const destination = ctx.predictedFirstCellRect('album');
    const cols = sameAlbum && zoom === 250 ? 3 : 6;
    assert.equal(destination.width, (792 - 4 * (cols - 1)) / cols - 4,
      'landing size follows the same retained/reset zoom rule as initSlider');
    assert.match(animations[0].keys.at(-1).transform, windowed ? /,-58px\)/ : /,-54px\)/,
      'windowed grids remove the normal 4px top padding');
    if (cancel) vm.runInContext('if (albumTransition) albumTransition.cancel()', ctx);
    resolveFlight();
    if (slowDecode) {
      await new Promise(setImmediate);
      assert.equal(reveals.length, 0, 'grid stays hidden until visible photos decode');
      releaseDecode();
    }
  }
  await pending;
  if (cancel) {
    // 网格可能在飞行期间就建好了（为了淡入重叠），但取消后不能把相册留在屏幕上
    assert.ok(opened.length <= 1, 'cancelled navigation builds at most one hidden grid');
    assert.equal(grid.style.opacity, '', 'cancelled navigation restores grid opacity');
    assert(removed > 0, 'flight element is cleaned up');
    return;
  }
  assert.equal(opened.length, 1);
  if (!reduced) {
    assert.equal(animations.length, fail ? 1 : 2, 'new grid is revealed with a short crossfade');
    assert.equal(reveals.length, fail ? 0 : 1, 'all visible photos fade in together');
    assert.equal(decoded, fail ? 0 : 2, 'visible photos decode before reveal');
    if (!fail) {
      // 淡入只做透明度；位移不再二次补动画（"先停住再挪一下"就是断裂感的来源）
      // 淡入与飞行尾段重叠：时长 = 飞行剩余 + 60ms，不再是固定小值
      assert.ok(reveals[0].opts.duration >= 120 && reveals[0].opts.duration <= 820,
        'grid fades in overlapping the flight tail: ' + reveals[0].opts.duration);
      assert.equal(reveals[0].opts.easing, 'linear', 'opacity fade needs no curve');
      assert(animations[1].keys.every(key => key.opacity === 1), 'cover stays opaque while the grid fades in');
    }
    if (!fail) {
      // 预测落点与真实落点有偏差时才补一小段：从当前位置接着走，时长 160ms
      assert.equal(animations[1].opts.duration, 160, 'alignment nudge is short');
      assert.match(animations[1].keys[1].transform, /translate\(-10px,/,
        'cover aligns to the rendered first image before disappearing');
      assert.equal(animations[1].keys[0].transform, animations[0].keys[1].transform,
        'nudge starts where the spring ended - no jump back to an old endpoint');
    }
    assert.equal(grid.style.opacity, '', 'hidden grid state is cleaned up');
    assert(removed > 0);
  }
  assert.equal(flashes.length, fail ? 1 : 0);
}

(async () => {
  await check();
  await check({priorFaces: true});
  await check({windowed: true});
  await check({zoom: 250, sameAlbum: true});
  await check({zoom: 250});
  await check({cancel: true});
  await check({slowDecode: true});
  await check({reduced: true});
  await check({fail: true});
  console.log('Album cover: first/second timing, visible-photo preload and fade, reduced motion and cleanup passed');
})().catch(err => {console.error(err); process.exitCode = 1;});
