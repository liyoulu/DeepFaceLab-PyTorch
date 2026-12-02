(function(root){
  'use strict';
  function buildSmoothedSeries(history,column,start,end,pixels){
    var output=[],values=[],alpha=2/16,mean=null;
    // Warm up before a zoomed window so its first point does not reset the EMA.
    for(var i=Math.max(0,start-120);i<=end;i++){
      var raw=Number(history[i][column]);
      if(!Number.isFinite(raw))continue;
      mean=mean===null?raw:mean+alpha*(raw-mean);
      if(i>=start)values.push({index:i,raw:raw,value:mean});
    }
    var bucket=Math.max(1,Math.ceil(values.length/pixels));
    for(var a=0;a<values.length;a+=bucket){
      var chunk=values.slice(a,a+bucket),sum=0,min=Infinity,max=-Infinity;
      chunk.forEach(function(point){sum+=point.value;min=Math.min(min,point.raw);max=Math.max(max,point.raw);});
      output.push({index:(chunk[0].index+chunk[chunk.length-1].index)/2,
                   value:sum/chunk.length,min:min,max:max});
    }
    return output;
  }
  function buildLossSeries(history,column,start,end,pixels,smooth){
    if(smooth)return buildSmoothedSeries(history,column,start,end,pixels);
    var output=[],bucket=Math.max(1,Math.ceil((end-start+1)/pixels));
    for(var a=start;a<=end;a+=bucket){
      var last=Math.min(end,a+bucket-1),min=a,max=a;
      for(var i=a+1;i<=last;i++){
        if(history[i][column]<history[min][column])min=i;
        if(history[i][column]>history[max][column])max=i;
      }
      Array.from(new Set([a,min,max,last])).sort((x,y)=>x-y).forEach(function(index){
        var value=Number(history[index][column]);
        if(Number.isFinite(value))output.push({index:index,value:value});
      });
    }
    return output;
  }
  function lossDomain(history,hidden){
    var min=Infinity,max=-Infinity;
    history.forEach(row=>row.forEach((value,column)=>{
      if(hidden.has(column)||!Number.isFinite(value))return;
      min=Math.min(min,value);max=Math.max(max,value);
    }));
    if(!Number.isFinite(min))return {min:0,max:1};
    var padding=Math.max((max-min)*.08,Math.abs(max)*.005,.0001);
    return {min:min>=0?Math.max(0,min-padding):min-padding,max:max+padding};
  }
  if(typeof module!=='undefined'&&module.exports){module.exports=buildLossSeries;module.exports.domain=lossDomain;}
  else{root.buildLossSeries=buildLossSeries;root.lossDomain=lossDomain;}
})(typeof window==='undefined'?this:window);
