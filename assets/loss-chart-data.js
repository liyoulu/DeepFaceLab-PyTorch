(function(root){
  'use strict';
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  function normalize(record){
    if(!record || !finite(record.step) || record.step < 0 || !Array.isArray(record.loss))return null;
    const loss=record.loss.map(value=>finite(value)?value:null);
    return loss.some(finite)?{step:record.step,loss,ts:finite(record.ts)&&record.ts>0?record.ts:null}:null;
  }
  class Store {
    constructor(){this.records=[];this.legacy=[];this.events=[];this.modelKey='';this.source='';this.limit=10000;}
    replace(payload){
      if(!payload || !Array.isArray(payload.records))return false;
      const key=payload.model_key||'';
      if(this.modelKey && key && this.modelKey!==key){this.records=[];this.legacy=[];}
      if(key)this.modelKey=key;
      const merged=new Map();
      payload.records.forEach(raw=>{const row=normalize(raw);if(row)merged.set(row.step,row);});
      this.records.forEach(row=>{if(row.ts!==null||!merged.has(row.step))merged.set(row.step,row);});
      this.records=Array.from(merged.values()).sort((a,b)=>a.step-b.step).slice(-this.limit);
      this.source=payload.source||'';this.events=(payload.events||[]).filter(row=>finite(row.step));
      return true;
    }
    append(data){
      const row=normalize({step:data.iter,loss:data.loss,ts:data.ts});
      if(!row)return false;
      const at=this.records.findIndex(item=>item.step>=row.step);
      if(at<0)this.records.push(row);
      else if(this.records[at].step===row.step)this.records[at]={...row,ts:row.ts||this.records[at].ts};
      else this.records.splice(at,0,row);
      if(this.records.length>this.limit)this.records.splice(0,this.records.length-this.limit);
      return true;
    }
    rows(axis){
      const rows=this.records.length?this.records:this.legacy;
      return axis==='time'?rows.filter(row=>finite(row.ts)).slice().sort((a,b)=>a.ts-b.ts||a.step-b.step):rows;
    }
    legacyHistory(rows){
      if(Array.isArray(rows))this.legacy=rows.slice(-this.limit).map((loss,i)=>normalize({step:i+1,loss})).filter(Boolean);
    }
  }
  function niceScale(min,max,count=4){
    if(!finite(min)||!finite(max)||max<=min){min=0;max=1;}
    const rough=(max-min)/Math.max(2,count),power=Math.pow(10,Math.floor(Math.log10(rough)));
    const fraction=rough/power;
    const multiple=[1,2,2.5,5,10].reduce((best,n)=>Math.abs(n-fraction)<Math.abs(best-fraction)?n:best,1);
    const step=multiple*power;
    const lo=Math.ceil((min-step*1e-8)/step)*step,hi=Math.floor((max+step*1e-8)/step)*step;
    const ticks=[];
    for(let n=0;n<100&&lo+n*step<=hi+step*1e-6;n++)ticks.push(Number((lo+n*step).toPrecision(12)));
    // Nice labels inside the padded data domain; rounding the domain outward
    // can waste half the vertical space and flatten subtle loss changes.
    return {min,max,step,ticks};
  }
  function tickLabel(value,step){
    if((Math.abs(value)>=1e6||Math.abs(step)<1e-5)&&value!==0)return value.toExponential(2);
    const digits=Math.min(8,Math.max(0,-Math.floor(Math.log10(step))+(Math.abs(step/Math.pow(10,Math.floor(Math.log10(step)))-2.5)<1e-6?1:0)));
    return value.toFixed(digits);
  }
  function gapBetween(a,b){
    return a && b && ((a.ts!==null&&b.ts!==null)?b.ts-a.ts>120:b.step-a.step>32);
  }
  function ema(rows,column,span){
    const alpha=2/(Math.max(1,span)+1),out=[];let mean=null;
    rows.forEach((row,i)=>{
      if(gapBetween(rows[i-1],row))mean=null;
      const value=row.loss[column];
      if(!finite(value)){mean=null;out.push(null);return;}
      mean=mean===null?value:mean+alpha*(value-mean);out.push(span?mean:value);
    });
    return out;
  }
  function nearest(rows,x,valueOf){
    if(!rows.length)return -1;
    let lo=0,hi=rows.length-1;
    while(lo<hi){const mid=(lo+hi)>>1;if(valueOf(rows[mid])<x)lo=mid+1;else hi=mid;}
    return lo>0&&Math.abs(valueOf(rows[lo-1])-x)<Math.abs(valueOf(rows[lo])-x)?lo-1:lo;
  }
  function aggregate(rows,values,column,xOf,min,max,pixels,smooth){
    const segments=[];let segment=[],bucket=[],bucketKey=null;
    function flush(){
      if(!bucket.length)return;
      if(smooth){
        segment.push({x:(bucket[0].x+bucket.at(-1).x)/2,
          value:bucket.reduce((sum,p)=>sum+p.value,0)/bucket.length,
          min:Math.min(...bucket.map(p=>p.raw)),max:Math.max(...bucket.map(p=>p.raw))});
      }else{
        const low=bucket.reduce((a,b)=>b.raw<a.raw?b:a),high=bucket.reduce((a,b)=>b.raw>a.raw?b:a);
        Array.from(new Set([bucket[0],low,high,bucket.at(-1)])).sort((a,b)=>a.x-b.x).forEach(p=>segment.push({x:p.x,value:p.raw}));
      }
      bucket=[];
    }
    function split(){flush();if(segment.length)segments.push(segment);segment=[];bucketKey=null;}
    rows.forEach((row,i)=>{
      if(gapBetween(rows[i-1],row))split();
      const raw=row.loss[column],value=values[i];
      if(!finite(raw)||!finite(value)){split();return;}
      const x=xOf(row),key=Math.floor((x-min)/Math.max(1e-12,max-min)*pixels);
      if(key!==bucketKey){flush();bucketKey=key;}
      bucket.push({x,raw,value});
    });
    split();return segments;
  }
  const api={Store,niceScale,tickLabel,ema,nearest,gapBetween,aggregate};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.LossChartData=api;
})(typeof window==='undefined'?this:window);
