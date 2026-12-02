const test = require('node:test'), assert = require('node:assert/strict');
const { decide, newPersonId } = require('../ui/js/confirm-primary.js');

const face = key => ({ key, rect: [0, 0, 10, 10] });

test('a bound project never shows the confirm bar', () => {
  assert.equal(decide({ trial: false, frame: 12, faces: [face('a')] }).show, false);
});

test('one usable face can be confirmed with a single action', () => {
  const plan = decide({ trial: true, frame: 12, faces: [face('12_0')] });
  assert.equal(plan.show, true);
  assert.equal(plan.mode, 'single');
  assert.equal(plan.picked, '12_0');
  assert.equal(plan.canConfirm, true);
});

test('several faces wait for a pick on the original frame', () => {
  const plan = decide({ trial: true, frame: 12, faces: [face('12_0'), face('12_1')] });
  assert.equal(plan.mode, 'multi');
  assert.equal(plan.canConfirm, false, '没点人之前不能确认');
  assert.equal(plan.picked, '');
  const picked = decide({ trial: true, frame: 12, picked: '12_1', faces: [face('12_0'), face('12_1')] });
  assert.equal(picked.canConfirm, true);
  assert.equal(picked.picked, '12_1');
});

test('a pick that no longer exists on this frame is forgotten', () => {
  const plan = decide({ trial: true, frame: 40, picked: '12_1', faces: [face('40_0'), face('40_1')] });
  assert.equal(plan.picked, '');
  assert.equal(plan.canConfirm, false);
});

test('playback, a skipped frame and a frame without faces stay quiet', () => {
  assert.equal(decide({ trial: true, frame: 12, playing: true, faces: [face('a')] }).show, false);
  assert.equal(decide({ trial: true, frame: 12, dismissedFrame: 12, faces: [face('a')] }).show, false);
  assert.equal(decide({ trial: true, frame: 13, dismissedFrame: 12, faces: [face('a')] }).show, true, '换一帧就重新问');
  assert.equal(decide({ trial: true, frame: 12, faces: [] }).show, false);
});

test('a person id still exists when the page is opened from a LAN address', () => {
  const real = newPersonId({ randomUUID: () => 'uuid-from-secure-context' });
  assert.equal(real, 'uuid-from-secure-context');
  const fallback = newPersonId(undefined);
  assert.match(fallback, /^person-[a-z0-9]+-[a-z0-9]+$/);
  const throwing = newPersonId({ get randomUUID() { throw new Error('insecure'); } });
  assert.match(throwing, /^person-/);
  assert.notEqual(fallback, newPersonId(undefined), '两次不能撞同一个 id');
});
