/* Review decisions are ordinary edit commands: saved with the project, undone and redone with it. */
const test=require('node:test');
const assert=require('node:assert/strict');
const {Model}=require('../ui/js/cut-sequence.js');
const fresh=()=>new Model('sample.mp4',300,30);

test('keeping the original takes effect at once and undoes with everything else',()=>{
  const m=fresh(),before=m.snapshot();
  m.decideReviewItem({id:'k1',kind:'noface',start:90,end:110},'original');
  assert(m.isOriginal(100));assert(!m.isOriginal(89));assert(!m.isOriginal(111));
  assert.deepEqual(m.doc.assets[0].originalRanges,[{start:90,end:110}]);
  const [row]=m.reviewDecisions();
  assert.equal(row.id,'k1');assert.equal(row.decision,'original');assert.equal(row.state,'applied');assert.equal(row.fingerprint,'');
  assert.deepEqual(m.exportRanges().find(r=>r.start===90&&r.end===110).mode,'original');
  m.undo();assert.equal(m.snapshot(),before);assert(!m.isOriginal(100));assert.deepEqual(m.reviewDecisions(),[]);
  m.redo();assert(m.isOriginal(100));assert.equal(m.reviewDecisions().length,1);
});

test('completion queues, later stays pending, and neither touches the footage',()=>{
  const m=fresh();
  m.decideReviewItem({id:'q1',kind:'noface',start:40,end:44},'complete');
  m.decideReviewItem({id:'l1',kind:'unknown',start:60,end:61},'deferred');
  assert.deepEqual(m.doc.assets[0].originalRanges,[]);assert(!m.isOriginal(42));
  assert.deepEqual(m.reviewDecisions().map(r=>[r.id,r.decision,r.state]),[['q1','complete','queued'],['l1','deferred','deferred']]);
});

test('deciding the same stretch again replaces the earlier answer',()=>{
  const m=fresh();
  m.decideReviewItem({id:'s1',kind:'noface',start:20,end:29},'deferred');
  m.decideReviewItem({id:'s1',kind:'noface',start:20,end:29},'original');
  assert.deepEqual(m.reviewDecisions().map(r=>r.state),['applied']);
  assert(m.isOriginal(25));
});

test('a stretch marked by hand gets an id of its own and keeps its label',()=>{
  const m=fresh();
  m.decideReviewItem({start:10,end:20,label:'flash'},'complete');
  const [row]=m.reviewDecisions();
  assert.equal(row.kind,'manual');assert.equal(row.label,'flash');assert.match(row.id,/^[0-9a-f]{32}$/);assert.equal(row.state,'queued');
});

test('a grouped event keeps original per member, not the whole span',()=>{
  const m=fresh();
  m.keepReviewOriginal([{id:'g1',kind:'identity',start:50,end:60,members:[[50,52],[58,60]]}]);
  assert.deepEqual(m.doc.assets[0].identityOriginalRanges,[{start:50,end:52},{start:58,end:60}]);
  assert(!m.isOriginal(55));                    // 组内的正常帧不受影响
  assert(m.isOriginal(51)&&m.isOriginal(59));
  m.undo();assert.deepEqual(m.doc.assets[0].identityOriginalRanges||[],[]);   // 撤销回到键尚不存在的初始文档
  m.keepReviewOriginal([{id:'g2',kind:'identity',start:10,end:12}]);   // 没有成员的旧事件沿用整段
  assert.deepEqual(m.doc.assets[0].identityOriginalRanges,[{start:10,end:12}]);
});

test('answers survive a save and reload, and a bad one changes nothing',()=>{
  const m=fresh();m.decideReviewItem({id:'p1',kind:'noface',start:5,end:6},'original');
  const again=Model.fromDocument(JSON.parse(m.snapshot()).document);
  assert.deepEqual(again.reviewDecisions().map(r=>r.id),['p1']);assert(again.isOriginal(5));
  const before=again.snapshot();
  assert.throws(()=>again.decideReviewItem({id:'x',kind:'noface',start:5,end:6},'retry'),/未知的审阅决定/);
  assert.throws(()=>again.decideReviewItem({id:'x',kind:'noface',start:5,end:300},'original'),/审阅范围无效/);
  assert.equal(again.snapshot(),before);
});
