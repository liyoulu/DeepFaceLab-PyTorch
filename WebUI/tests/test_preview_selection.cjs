/* Run the actual page switch/delete handlers against distinct disposable batch identities. */
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync(require('node:path').join(__dirname,'../trainer.html'),'utf8');
function section(a,b){const start=html.indexOf(a),end=html.indexOf(b,start);assert(start>=0&&end>start);return html.slice(start,end);}
function group(id,paths,names){return Object.assign(names.map(name=>({name,data:id})),{batchId:id,labels:{src_fnames:[paths[0]],dst_fnames:[paths[1]]}});}
const A=group('A',['A-src','A-dst'],['原图','遮罩']);
const B=group('B',['B-src','B-dst'],['遮罩','原图']);
const requests=[],toasts=[];
const nodes=new Map();
const context=vm.createContext({
  _batchGroups:[A,B],_curBatch:0,_curIndex:1,_previewLabels:A.labels,
  _selUnits:new Set(['0:src']),_trashedPaths:new Set(),_lastCell:null,_hoverRow:-1,_hoverGroup:null,
  document:{getElementById(id){if(!nodes.has(id))nodes.set(id,{style:{},disabled:false});return nodes.get(id);}},
  Image:class{set src(value){this._src=value;this.onload();}get src(){return this._src;}},
  _renderPreviewTabs(){},fitPreview(){},renderLabels(){},setPreviewLoading(){},repaintCells(){},
  pvToast:(message,error)=>toasts.push({message,error}),requestPreview(){requests.push({refresh:true});},
  fetch:async(path,options)=>{
    const body=JSON.parse(options.body);requests.push({path,body});
    return {ok:true,json:async()=>path.endsWith('/trash')?{moved:1,moved_paths:body.paths,undo_id:'undo-B',trashed_paths:body.paths}:
      {restored:1,restored_paths:['B-dst'],undo_id:null,trashed_paths:[]}};
  },
});
vm.runInContext(section('function switchPreviewBatch','// 键盘：')+
  section('function switchView(b, i)','let _labelRects')+
  section('function _selectedPaths()','(function () {\n  var host'),context);
async function main(){
  context.switchPreviewBatch(1);
  assert.equal(context._curBatch,1);assert.equal(context._curIndex,0,'switch by view name, not array position');
  assert.equal(context._previewLabels,B.labels);
  assert.equal(context._selUnits.size,0,'changing batches clears the old selection');
  context._selUnits.add('0:dst');
  assert.deepEqual(Array.from(context._selectedPaths()),['B-dst']);
  await context.trashSelection(false);
  assert.equal(requests[0].body.batch_id,'B');
  assert.deepEqual(Array.from(requests[0].body.paths),['B-dst']);
  assert(context._trashedPaths.has('B-dst'));assert(!context._trashedPaths.has('A-dst'));
  await context.undoPreviewTrash();
  assert(!context._trashedPaths.has('B-dst'));assert.equal(context._undoId,null);
  context._selUnits.add('0:src');
  context.fetch=async()=>({ok:true,json:async()=>({moved:0,moved_paths:[],errors:[{error:'missing'}],undo_id:null})});
  const count=requests.length;
  await context.trashSelection(true);
  assert.equal(context._selUnits.size,1,'total failure must preserve selection');
  assert.equal(requests.length,count,'total failure must not refresh');
  assert(toasts.at(-1).error);
  console.log('Preview selection: batch/view identity, delete, undo and failure passed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
