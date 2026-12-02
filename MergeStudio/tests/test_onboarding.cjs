const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {step,lessons}=require('../ui/js/onboarding.js');
test('opening methods are explained once and only while the import entry is available',()=>{
  assert.equal(step({path:null,available:{import:true}}),'import');
  assert.equal(step({path:null,available:{import:true},seen:{import:true}}),null);
  assert.equal(step({path:null,available:{model:true}}),null);
});
test('unavailable lessons yield to the next applicable action',()=>{
  const base={path:'synthetic.mp4',available:{person:true,references:true,analysis:true}};
  assert.equal(step(base),'person');
  assert.equal(step({...base,seen:{person:true}}),'references');
  assert.equal(step({...base,available:{timeline:true,model:true}}),null);
  assert.equal(step({...base,available:{analysis:true}}),'analysis');
  assert.equal(step({...base,available:{analysis:true},seen:{analysis:true}}),null);
});
test('only the export lesson can appear over export settings',()=>{
  const base={path:'synthetic.mp4',available:{person:true,export:true},exportStep:2};
  assert.equal(step(base),'export');
  assert.equal(step({...base,seen:{export:true}}),null);
  assert.equal(step({...base,exportStep:3}),null);
  assert.deepEqual(Object.keys(lessons),['import','person','references','analysis','export']);
  assert.ok(Object.values(lessons).every(lesson=>lesson.title&&lesson.text&&lesson.trigger&&lesson.done));
});

test('the onboarding HTML lists the same five lessons and wording as the editor',()=>{
  const html=fs.readFileSync(require.resolve('../../docs/MERGESTUDIO-ONBOARDING.html'),'utf8');
  for(const [key,lesson] of Object.entries(lessons)){
    const section=html.split('<section class="lesson" id="'+key+'">')[1].split('</section>')[0];
    assert.ok(section.includes('<h3>'+lesson.title+'</h3><p>'+lesson.text+'</p>'),key);
    assert.ok(section.includes('<dd>'+lesson.trigger+'</dd>'),key+' trigger');
    assert.ok(section.includes('<dd>'+lesson.done+'</dd>'),key+' completion');
  }
});

test('ending the guide persists dismissal and restarting never edits media or starts work',()=>{
  const store=new Map(),events=[],app={state:{}},context={App:app,document:{getElementById:()=>null,addEventListener:(...e)=>events.push(e)},localStorage:{setItem:(k,v)=>store.set(k,v)}};
  context.window=context;vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/onboarding.js','utf8'),context);
  app.guide.start();assert.equal(app.guide.active,true);assert.equal([...store.values()][0],'active');
  app.guide.stop();assert.equal(app.guide.active,false);assert.equal([...store.values()][0],'dismissed');
  app.guide.start();assert.equal(app.guide.active,true);assert.deepEqual(app.state,{});
});
test('unavailable local storage cannot break basic guide controls',()=>{
  const context={App:{state:{}},document:{getElementById:()=>null,addEventListener(){}},localStorage:{setItem(){throw Error('denied');}}};context.window=context;
  vm.runInNewContext(fs.readFileSync('MergeStudio/ui/js/onboarding.js','utf8'),context);
  assert.doesNotThrow(()=>{context.App.guide.start();context.App.guide.stop();});
});
