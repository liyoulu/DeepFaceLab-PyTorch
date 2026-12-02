const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('assets/monitor-ui.js','utf8');
const context=vm.createContext({});
vm.runInContext(source.slice(source.indexOf('function choosePreviewLayout('),source.indexOf('function layoutPreviewTools(')),context);
const tools={width:48,height:292,horizontalHeight:40};
let layout=context.choosePreviewLayout(1200,500,1.25,tools);
assert.equal(layout.position,'right');assert.equal(layout.width,625);assert.equal(layout.height,500);
assert.equal(layout.right,0,'tools should use existing horizontal whitespace without shrinking the image');
layout=context.choosePreviewLayout(800,1000,1.25,tools);
assert.equal(layout.position,'bottom');assert.equal(layout.width,800);assert.equal(layout.height,640);
assert.equal(layout.bottom,0,'tools should use existing vertical whitespace without shrinking the image');
layout=context.choosePreviewLayout(800,640,1.25,tools);
assert.equal(layout.position,'right');assert.equal(layout.width,744,'when neither gutter fits, choose the larger image');
layout=context.choosePreviewLayout(350,200,1.25,tools);
assert.equal(layout.position,'bottom','vertical toolbar must not exceed the card height');
for(const width of [240,342,800,1200])for(const height of [160,320,700])for(const ratio of [.6,1.25,3]){
  const result=context.choosePreviewLayout(width,height,ratio,tools);
  assert(result.width<=width-result.right+1e-8&&result.height<=height-result.bottom+1e-8,'image must fit without crop');
}
const html=fs.readFileSync('WebUI/trainer.html','utf8');
assert(!html.includes('id="preview-previous"')&&!html.includes('id="preview-next"'),'remove the old button hit areas');
console.log('Preview layout: full-fit whitespace, adaptive toolbar, bounded height and removed hit areas passed');
vm.runInContext(source.slice(source.indexOf('function chooseChartHeight('),source.indexOf('function balanceWorkspace(')),context);
assert.equal(context.chooseChartHeight(900,1500,1.25,168,260,48),168,'height-limited previews receive spare chart height');
assert.equal(context.chooseChartHeight(1050,380,1.25,168,260,48),260,'width-limited previews allow a taller chart without reducing the image');
assert.equal(context.chooseChartHeight(800,700,1.25,168,260,48),192,'stop shrinking when the preview can reach full width');
console.log('Workspace height: preview priority, readable minimum and width-limited allocation passed');
