/* 预览图圆角必须和卡片同心，且只在"真的贴着卡片角"的四角上生效。 */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(require('node:path').join(__dirname,'../trainer.html'),'utf8');
function section(a,b){const s=html.indexOf(a),e=html.indexOf(b,s);assert(s>=0&&e>s,`section ${a} missing`);return html.slice(s,e);}

function stub(rect){const el={style:{},naturalWidth:640,getBoundingClientRect:()=>rect,parentElement:null,closest(){return this;}};return el;}

function corners(imgRect,cardRect){
  const img=stub(Object.assign({width:imgRect.width,height:imgRect.height},imgRect));
  img.style.display='block';
  const card=stub(Object.assign({width:1000,height:600},cardRect));
  const context=vm.createContext({
    document:{getElementById:id=>id==='preview-img'?img:null,querySelector:sel=>sel==='.preview-content'?card:null},
    getComputedStyle:()=>({borderTopLeftRadius:'18px'})
  });
  vm.runInContext(section('function applyPreviewCorners','function fitPreview'),context);
  context.applyPreviewCorners();
  return img.style.borderRadius;
}

// 卡片 0..1000 x 0..600，圆角 18，内边距 12
// 1) 内边距盒正好撑满：四角同心 = 18 - 12 = 6
assert.equal(corners({left:12,top:12,width:976,height:576,right:988,bottom:588},{left:0,top:0,right:1000,bottom:600}),
  '6px 6px 6px 6px','flush in the padding box must be concentric 18-12');

// 2) 贴左上、右侧离得远：只有左边两角圆，右边两角保持直角
assert.equal(corners({left:12,top:12,width:688,height:576,right:700,bottom:588},{left:0,top:0,right:1000,bottom:600}),
  '6px 0px 0px 6px','corners far from the card corner stay square');

// 3) 上下留白（居中 letterbox）：没有角贴近卡片角，保持直角
assert.equal(corners({left:200,top:100,width:600,height:400,right:800,bottom:500},{left:0,top:0,right:1000,bottom:600}),
  '0px 0px 0px 0px','letterboxed image keeps square corners');

// 4) 只差 2px（几乎贴边）：圆角跟着变小，仍然是同心关系
assert.equal(corners({left:14,top:14,width:972,height:572,right:986,bottom:586},{left:0,top:0,right:1000,bottom:600}),
  '4px 4px 4px 4px','a 2px gap shrinks the radius by 2px');

// 5) 图比卡片还大：不超过短边一半，也不超过卡片圆角
assert.equal(corners({left:0,top:0,width:1000,height:600,right:1000,bottom:600},{left:0,top:0,right:1000,bottom:600}),
  '18px 18px 18px 18px','full-bleed image matches the card radius');

// 6) 提示条对齐预览图中轴，而不是卡片中轴
{
  const img=stub({left:100,top:0,width:200,height:200,right:300,bottom:200});
  img.style.display='block';
  const card=stub({left:0,top:0,width:600,height:500,right:600,bottom:790});
  const context=vm.createContext({
    document:{getElementById:id=>id==='preview-img'?img:null,querySelector:()=>card},
    innerHeight:800
  });
  vm.runInContext(section('function _anchorToast','function pvToast'),context);
  const toast={style:{}};
  context._anchorToast(toast);
  assert.equal(toast.style.left,'200px','toast sits on the preview image axis');
  assert.equal(toast.style.bottom,'22px','toast clears the card bottom by the same gap everywhere');
}

console.log('Preview corners: concentric radius, square when letterboxed, toast on image axis passed');
