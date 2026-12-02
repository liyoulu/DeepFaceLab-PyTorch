const assert=require('node:assert/strict');
const {Model,union,complement}=require('../../MergeStudio/ui/js/cut-segments.js');
let model=new Model(100);
assert.deepEqual(model.exportRanges(),[{start:0,end:99}]);
model.split(30);model.split(70);model.selected=model.rows[1].id;model.remove();
assert.deepEqual(model.exportRanges(),[{start:0,end:29},{start:70,end:99}]);
model.undo();assert.deepEqual(model.exportRanges(),[{start:0,end:99}]);
model.redo();assert.equal(model.exportRanges().reduce((n,s)=>n+s.end-s.start+1,0),60);
model.invert();assert.deepEqual(model.exportRanges(),[{start:30,end:69}]);
model.update(model.selected,35,65);assert.deepEqual(model.exportRanges(),[{start:35,end:65}]);
model.boundary('start',40);model.boundary('end',60);
assert.deepEqual(model.exportRanges(),[{start:40,end:60}]);
assert.throws(()=>model.boundary('start',70),/入点/);
model.remove();assert.throws(()=>model.exportRanges(),/没有可导出/);
model.add(0);assert.equal(model.current().end,null);assert.throws(()=>model.exportRanges(),/没有可导出/);
model.boundary('end',0);assert.deepEqual(model.exportRanges(),[{start:0,end:0}]);
assert.throws(()=>model.split(0),/片段内部/);
model=new Model(1);assert.deepEqual(model.exportRanges(),[{start:0,end:0}]);model.invert();assert.throws(()=>model.exportRanges());
assert.deepEqual(union([{start:5,end:9},{start:0,end:5},{start:12,end:null}],20),[{start:0,end:9}]);
assert.deepEqual(complement([{start:0,end:9},{start:15,end:19}],20),[{start:10,end:14}]);
// Exhaustively check split/delete boundaries, including the final single frame.
for(let a=1;a<24;a++)for(let b=a+1;b<25;b++){
  let m=new Model(25);m.split(a);m.split(b);m.selected=m.rows[1].id;m.remove();
  let frames=m.exportRanges().flatMap(s=>Array.from({length:s.end-s.start+1},(_,i)=>s.start+i));
  assert.deepEqual(frames,Array.from({length:25},(_,i)=>i).filter(i=>i<a||i>=b));
}
console.log('Cut editor: I/O, split/delete, inverse, markers, single frames, undo/redo and 276 boundary cases passed');

model=new Model(40);model.split(10);model.split(20);model.selected=model.rows[1].id;model.setMode('original');
assert.deepEqual(model.exportRanges(),[{start:0,end:9},{start:10,end:19,mode:'original'},{start:20,end:39}]);
model.split(15);assert.equal(model.current().mode,'original','split keeps protection');
model.undo();model.undo();assert.deepEqual(model.exportRanges(),[{start:0,end:39}]);
model.redo();assert.equal(model.exportRanges()[1].mode,'original');
let saved=JSON.parse(JSON.stringify(model.rows)),restored=new Model(40,saved);
assert.deepEqual(restored.exportRanges(),model.exportRanges(),'reload retains processing modes');
restored.rows.push({id:'overlap',start:0,end:39,mode:'swap'});
assert.equal(restored.exportRanges()[1].mode,'original','overlapping swap cannot erase explicit original protection');
console.log('Original segments: split, undo/redo, reload and overlap protection passed');

model=new Model(100,[{start:0,end:39},{start:50,end:59,mode:'original'},{start:60,end:99},{start:45,end:null}]);
let beforeAuto=model.snapshot();model.protectRanges([{start:10,end:69}]);
assert.deepEqual(model.exportRanges(),[{start:0,end:9},{start:10,end:39,mode:'original'},
  {start:50,end:69,mode:'original'},{start:70,end:99}]);
assert.equal(model.rows.at(-1).end,null,'unfinished markers survive automation');
model.undo();assert.equal(model.snapshot(),beforeAuto,'one undo restores all manual cuts and modes');
model.redo();assert.equal(model.exportRanges()[1].mode,'original');
let many=new Model(1000);let unchanged=many.snapshot();
assert.throws(()=>many.protectRanges(Array.from({length:130},(_,i)=>({start:i*4+1,end:i*4+2}))),/256/);
assert.equal(many.snapshot(),unchanged,'fragment limit rejects atomically');
console.log('Automatic protection: deleted gaps, manual originals, markers, one-step undo and atomic limits passed');

// Shared cut edits preserve every frame and each side's policy, in one undo step.
model=new Model(100,[{start:0,end:39,person_mode:'single',people_origin:'manual'},
  {start:40,end:99,person_mode:'multi',mode:'original',people_origin:'auto'}]);
let right=model.rows[1].id,left=model.rows[0].id,beforeRoll=model.snapshot();
assert.equal(model.joinedLeft(right).id,left);
model.roll(right,65);
assert.deepEqual(model.rows.map(s=>[s.start,s.end]),[[0,64],[65,99]]);
assert.equal(model.rows[0].person_mode,'single');assert.equal(model.rows[1].person_mode,'multi');
assert.equal(model.rows[1].mode,'original');assert.equal(model.rows[0].people_origin,'manual');
assert.equal(model.past.length,1);model.undo();assert.equal(model.snapshot(),beforeRoll);model.redo();
model.roll(right,-100);assert.deepEqual(model.rows.map(s=>[s.start,s.end]),[[0,0],[1,99]]);
model.roll(right,1000);assert.deepEqual(model.rows.map(s=>[s.start,s.end]),[[0,98],[99,99]]);
const noOpHistory=model.past.length;model.roll(right,99);assert.equal(model.past.length,noOpHistory);
for(let cut=1;cut<25;cut++){
  let m=new Model(25);m.split(cut);let id=m.rows[1].id;
  for(let frame=0;frame<=25;frame++){
    m.roll(id,frame);assert.equal(m.rows[0].end+1,m.rows[1].start);
    assert(m.rows.every(s=>s.end>=s.start));assert.deepEqual(m.exportRanges(),[{start:0,end:24}]);
  }
}
let gap=new Model(100,[{start:0,end:39},{start:50,end:99}]),unchangedGap=gap.snapshot();
assert.equal(gap.joinedLeft(gap.rows[1].id),null);assert.throws(()=>gap.roll(gap.rows[1].id,45),/首尾/);
assert.equal(gap.snapshot(),unchangedGap);
let overlap=new Model(100,[{start:0,end:39},{start:40,end:99},{start:20,end:50}]);
assert.equal(overlap.joinedLeft(overlap.rows[1].id),null);
let unsorted=new Model(100,[{start:40,end:99},{start:10,end:null},{start:0,end:39}]);
assert.equal(unsorted.joinedLeft(unsorted.rows[0].id).id,unsorted.rows[2].id);
console.log('Shared cuts: 624 rolls, frame conservation, policy retention, clamp, undo/redo, gaps and overlaps passed');
