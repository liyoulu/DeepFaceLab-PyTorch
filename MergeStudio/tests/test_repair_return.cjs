const test = require('node:test'), assert = require('node:assert/strict');
const { decide } = require('../ui/js/repair-return.js');

const snapshot = (over) => ({
  projectId: 'p1', path: 'C:/a.mp4', clipId: 'clip-3',
  sequenceFrame: 1400, sourceFrame: 24160, revision: 7,
  zoom: 12, scrollLeft: 320, focusId: 'cut-repair',
  ...over,
});

test('an untouched cut returns to the exact sequence frame', () => {
  const plan = decide(snapshot(), { projectId: 'p1', path: 'C:/a.mp4', clipExists: true, revision: 7 });
  assert.deepEqual(plan, { restore: true, frame: 1400, exact: true });
});

test('after a trim the same source frame maps to its new sequence position', () => {
  const plan = decide(snapshot(), { projectId: 'p1', path: 'C:/a.mp4', clipExists: true, revision: 9, movedFrame: 1360 });
  assert.equal(plan.restore, true);
  assert.equal(plan.frame, 1360);
  assert.equal(plan.exact, false);
});

test('a trimmed-away frame falls back to the nearest valid frame inside the same clip', () => {
  const plan = decide(snapshot(), {
    projectId: 'p1', path: 'C:/a.mp4', clipExists: true, revision: 9,
    movedFrame: null, clipStart: 1200, clipEnd: 1330,
  });
  assert.equal(plan.restore, true);
  assert.equal(plan.clamped, true);
  assert.equal(plan.frame, 1330, '夹到剪辑尾部，而不是跳到别处');
});

test('a deleted clip, another project or another asset never pretends to restore', () => {
  assert.equal(decide(snapshot(), { projectId: 'p1', path: 'C:/a.mp4', clipExists: false, revision: 7 }).reason, 'clip');
  assert.equal(decide(snapshot(), { projectId: 'p2', path: 'C:/a.mp4', clipExists: true, revision: 7 }).reason, 'project');
  assert.equal(decide(snapshot(), { projectId: 'p1', path: 'C:/b.mp4', clipExists: true, revision: 7 }).reason, 'asset');
});

test('without a snapshot nothing is restored', () => {
  assert.equal(decide(null, { projectId: 'p1', path: 'C:/a.mp4', clipExists: true }).restore, false);
});

test('the same clip appearing twice is restored by clip instance, not by its first occurrence', () => {
  const twice = decide(snapshot({ clipId: 'clip-9' }), {
    projectId: 'p1', path: 'C:/a.mp4', clipExists: true, revision: 7,
  });
  assert.equal(twice.frame, 1400, '记的是那一段剪辑里的位置');
});
