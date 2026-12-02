(function(root){
  'use strict';
  // Prediction is compared against DST, so it shares the DST selection unit.
  function previewColumnGroups(spec){
    var current=null,hasDst=spec.some(function(k){return k==='dst'||k==='dst_loss';});
    return spec.map(function(kind){
      if(kind==='src'||kind==='src_loss'){current='src';return current;}
      if(kind==='dst'||kind==='dst_loss'){current='dst';return current;}
      if(kind==='cast'||kind==='grade')return current||'src';
      if(kind==='pred'||kind==='merge')return hasDst?'dst':current||'out';
      return 'out';
    });
  }
  if(typeof module!=='undefined'&&module.exports)module.exports=previewColumnGroups;
  else root.previewColumnGroups=previewColumnGroups;
})(typeof window==='undefined'?this:window);
