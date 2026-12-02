/* Frame-inclusive edit decisions. Source media is never modified. */
(function(root){
  'use strict';
  function union(rows,total){
    var sorted=rows.filter(s=>Number.isInteger(s.start)&&Number.isInteger(s.end)&&s.start>=0&&s.end>=s.start&&s.end<total)
      .map(s=>({start:s.start,end:s.end})).sort((a,b)=>a.start-b.start),out=[];
    sorted.forEach(s=>{var last=out[out.length-1];if(last&&s.start<=last.end+1)last.end=Math.max(last.end,s.end);else out.push(s);});
    return out;
  }
  function complement(rows,total){
    var out=[],cursor=0;union(rows,total).forEach(s=>{if(s.start>cursor)out.push({start:cursor,end:s.start-1});cursor=s.end+1;});
    if(cursor<total)out.push({start:cursor,end:total-1});return out;
  }
  function plan(rows,total){
    var valid=rows.filter(s=>Number.isInteger(s.start)&&Number.isInteger(s.end)&&s.start>=0&&s.end>=s.start&&s.end<total);
    var edges=Array.from(new Set(valid.flatMap(s=>[s.start,s.end+1]))).sort((a,b)=>a-b),out=[];
    for(var i=0;i<edges.length-1;i++){
      var start=edges[i],end=edges[i+1]-1,cover=valid.filter(s=>s.start<=start&&s.end>=end);
      if(!cover.length)continue;
      // An explicitly protected original range wins over an overlapping swap.
      var original=cover.some(s=>s.mode==='original'),last=out.at(-1);
      var personMode=['multi','unknown','single'].find(m=>cover.some(s=>s.person_mode===m));
      if(last&&last.end+1===start&&(last.mode==='original')===original&&last.person_mode===personMode)last.end=end;
      else out.push({...{start,end},...(original?{mode:'original'}:{}),...(personMode?{person_mode:personMode}:{})});
    }
    return out;
  }
  class Model{
    constructor(total,rows){
      this.total=Math.max(0,Math.floor(total));this.serial=0;this.past=[];this.future=[];
      this.rows=(rows===undefined?(this.total?[{start:0,end:this.total-1}]:[]):rows)
        .filter(s=>s&&Number.isInteger(s.start)&&s.start>=0&&s.start<this.total&&(s.end===null||Number.isInteger(s.end)&&s.end>=s.start&&s.end<this.total))
        .map(s=>({id:this.id(),start:s.start,end:s.end,mode:s.mode==='original'?'original':'swap',origin:s.origin||(s.mode==='original'?'manual':'default'),scan_version:s.scan_version,
          person_mode:s.person_mode,people_origin:s.people_origin,people_auto:s.people_auto}));
      this.selected=this.rows[0]?.id||null;
      this.peopleAware=this.rows.some(s=>s.person_mode);
    }
    id(){return 'segment-'+(++this.serial);}
    snapshot(){return JSON.stringify({rows:this.rows,selected:this.selected});}
    restore(text){var data=JSON.parse(text);this.rows=data.rows;this.selected=data.selected;}
    commit(rows,selected){
      if(rows.length>256)throw Error('最多支持 256 个片段');
      var before=this.snapshot();this.rows=rows;this.selected=selected;
      if(this.snapshot()!==before){this.past.push(before);this.past=this.past.slice(-100);this.future=[];}
    }
    current(){return this.rows.find(s=>s.id===this.selected);}
    frame(frame){return Math.max(0,Math.min(this.total-1,Math.round(frame)));}
    newPeople(){return this.peopleAware||this.rows.some(s=>s.person_mode)?{person_mode:'unknown',people_origin:'auto'}:{};}
    add(frame){var row={id:this.id(),start:this.frame(frame),end:null,...this.newPeople()};this.commit([...this.rows,row],row.id);}
    boundary(which,frame){
      var row=this.current();if(!row){this.add(frame);row=this.current();if(which==='start')return;}
      frame=this.frame(frame);var next={...row,[which]:frame};
      if(next.end!==null&&next.start>next.end)throw Error('入点不能晚于出点');
      this.commit(this.rows.map(s=>s.id===row.id?next:s),row.id);
    }
    split(frame){
      frame=this.frame(frame);var row=this.current();
      if(!row||row.end===null||frame<=row.start||frame>row.end)row=this.rows.find(s=>s.end!==null&&frame>s.start&&frame<=s.end);
      if(!row)throw Error('请将播放头移到一个片段内部再切分');
      var next={...row,id:this.id(),start:frame,end:row.end,mode:row.mode||'swap'},rows=[];
      this.rows.forEach(s=>{if(s.id===row.id)rows.push({...s,end:frame-1},next);else rows.push(s);});this.commit(rows,next.id);
    }
    remove(){var at=this.rows.findIndex(s=>s.id===this.selected);if(at<0)return;
      var rows=this.rows.filter(s=>s.id!==this.selected);this.commit(rows,rows[Math.min(at,rows.length-1)]?.id||null);}
    setMode(mode){
      if(!['swap','original'].includes(mode))throw Error('未知的片段处理方式');
      var row=this.current();if(!row)return;
      this.commit(this.rows.map(s=>s.id===row.id?{...s,mode,origin:'manual'}:s),row.id);
    }
    setPeople(mode){
      if(!['single','multi','auto'].includes(mode))throw Error('未知人物模式');
      var row=this.current();if(!row)return;
      this.peopleAware=true;
      this.commit(this.rows.map(s=>s.id===row.id?{...s,person_mode:mode==='auto'?(s.people_auto||'unknown'):mode,people_origin:mode==='auto'?'auto':'manual'}:s),row.id);
    }
    // 行内下拉：一个控件表达「自动/单人/多人/原画」，一次提交，只占一步撤销。
    setCombo(value){
      if(!['auto','single','multi','original'].includes(value))throw Error('未知片段模式');
      if(value==='original')return this.setMode('original');
      var row=this.current();if(!row)return;
      this.peopleAware=true;
      this.commit(this.rows.map(s=>s.id===row.id?{...s,mode:'swap',
        person_mode:value==='auto'?(s.people_auto||'unknown'):value,
        people_origin:value==='auto'?'auto':'manual',origin:'manual'}:s),row.id);
    }
    protectRanges(ranges,scanVersion=2){
      // Split only retained swap footage. Deleted gaps, manual originals and
      // unfinished markers survive; the entire operation is one undo step.
      var protection=union(ranges,this.total),out=[],selected=this.selected;
      this.rows.forEach(input=>{
        var row=input.origin==='auto_scan'?{...input,mode:'swap',origin:'default'}:input;
        if(row.end===null||row.mode==='original'||row.origin==='manual'){out.push(row);return;}
        var overlaps=protection.filter(s=>s.start<=row.end&&s.end>=row.start);
        if(!overlaps.length){out.push(row);return;}
        var edges=Array.from(new Set([row.start,row.end+1,...overlaps.flatMap(s=>[Math.max(row.start,s.start),Math.min(row.end,s.end)+1])])).sort((a,b)=>a-b);
        edges.slice(0,-1).forEach((start,i)=>out.push({...row,id:i?this.id():row.id,start,end:edges[i+1]-1,
          mode:overlaps.some(s=>s.start<=start&&s.end>=start)?'original':'swap',
          origin:overlaps.some(s=>s.start<=start&&s.end>=start)?'auto_scan':row.origin,scan_version:scanVersion}));
      });
      this.commit(out,selected);
    }
    invert(){var people=this.newPeople(),rows=complement(this.rows,this.total).map(s=>({...s,id:this.id(),...people}));this.commit(rows,rows[0]?.id||null);}
    update(id,start,end){
      var old=this.rows.find(s=>s.id===id);if(!old)return;
      start=this.frame(start);end=end===null?null:this.frame(end);if(end!==null&&end<start)throw Error('入点不能晚于出点');
      this.commit(this.rows.map(s=>s.id===id?{...s,start,end}:s),id);
    }
    joinedLeft(id){
      var right=this.rows.find(s=>s.id===id);if(!right||right.end===null)return null;
      var matches=this.rows.filter(s=>s.id!==id&&s.end!==null&&s.end+1===right.start);
      if(matches.length!==1)return null;var left=matches[0];
      // Overlapping ranges have no unambiguous shared edit point.
      return this.rows.some(s=>s.id!==left.id&&s.id!==right.id&&s.end!==null&&s.start<=right.end&&s.end>=left.start)?null:left;
    }
    roll(id,frame){
      var left=this.joinedLeft(id),right=this.rows.find(s=>s.id===id);
      if(!left)throw Error('切点两侧必须是首尾相接的片段');
      frame=Math.max(left.start+1,Math.min(right.end,this.frame(frame)));
      this.commit(this.rows.map(s=>s.id===left.id?{...s,end:frame-1}:s.id===id?{...s,start:frame}:s),id);
    }
    undo(){if(!this.past.length)return;this.future.push(this.snapshot());this.restore(this.past.pop());}
    redo(){if(!this.future.length)return;this.past.push(this.snapshot());this.restore(this.future.pop());}
    exportRanges(){var rows=plan(this.rows,this.total);if(!rows.length)throw Error('没有可导出的片段：请设置入点和出点，或撤销删除');return rows;}
  }
  // 把 [start,end] 从片段表里切出来并打补丁（框选/右键菜单用）。
  // 不修改原数组；开放式片段（end=null）保持 open 尾巴。
  function cutRange(rows,start,end,patch,total){
    var lo=Math.min(start,end),hi=Math.max(start,end);
    lo=Math.max(0,Math.floor(lo));hi=Math.min(total-1,Math.floor(hi));
    if(!Number.isInteger(lo)||!Number.isInteger(hi)||hi<lo)return rows;
    var out=[];
    (rows||[]).forEach(function(row){
      var rowEnd=row.end===null?total-1:row.end;
      if(rowEnd<lo||row.start>hi){out.push(row);return;}
      if(row.start<lo)out.push(Object.assign({},row,{end:lo-1}));
      var coverStart=Math.max(row.start,lo),coverEnd=Math.min(rowEnd,hi);
      out.push(Object.assign({},row,{start:coverStart,end:coverEnd===total-1?row.end:coverEnd},patch||{},{_cut:true}));
      if(rowEnd>hi)out.push(Object.assign({},row,{start:hi+1,end:row.end}));
    });
    // 跨片段时会拼出两家相邻且属性相同的片段 → 合并，
    // 否则界面上会多出一条看不出差别的分隔线。
    var merged=[];
    out.forEach(function(row){
      var last=merged[merged.length-1];
      var sameTone=last&&(last.mode||'swap')===(row.mode||'swap')
        &&(last.person_mode||'')===(row.person_mode||'');
      // 只合并“本次切出来的两块”；原有片段之间的边界不能动。
      if(last&&last._cut&&row._cut&&last.end!==null&&last.end+1===row.start&&sameTone){
        merged[merged.length-1]=Object.assign({},last,{end:row.end});
      }else merged.push(row);
    });
    return merged.map(function(row){
      if(!row._cut)return row;
      var copy=Object.assign({},row);delete copy._cut;return copy;
    });
  }

  // 模型上的对外入口
  Model.prototype.setRange=function(start,end,patch){
    return this.commit(cutRange(this.rows,start,end,patch,this.total),this.selected);
  };

  // 把逐帧身份状态合成可渲染的短段（认人结果入轨的核心）。
  // perFrame: [{frame, status, score}]；status ∈ matched/unmatched/ambiguous
  // 返回 [{start,end,status}] —— 与线有片段同一种表示，可直接当短段画。
  function rowsFromIdentity(perFrame,total){
    var frames=[];
    (perFrame||[]).forEach(function(row){
      if(!row||typeof row!=='object')return;
      var frame=Number(row.frame),status=String(row.status||'');
      if(!Number.isInteger(frame)||frame<0||frame>=total)return;
      if(!status||status==='matched')return;      // 正常帧不入轨
      frames.push({frame:frame,status:status});
    });
    frames.sort(function(a,b){return a.frame-b.frame;});
    var out=[];
    frames.forEach(function(item){
      var last=out[out.length-1];
      if(last&&last.end+1===item.frame&&last.status===item.status)last.end=item.frame;
      else out.push({start:item.frame,end:item.frame,status:item.status});
    });
    return out;
  }

  // 将诊断区间展开成逐帧分数（推荐阈值的输入）。
  // 段内每帧用该段最低分（保守：能救回整段才算能救）。
  // 没有分数的段直接跳过——不编造。
  function identityScores(intervals,cap){
    var limit=Number.isFinite(cap)?cap:20000;
    var out=[];
    (intervals||[]).forEach(function(row){
      if(!row||typeof row!=='object')return;
      var status=String(row.status||'');
      if(status!=='identity_unmatched'&&status!=='identity_ambiguous')return;
      var score=Number(row.score);
      if(!Number.isFinite(score))return;
      var start=Number(row.start),end=Number(row.end);
      if(!Number.isInteger(start)||!Number.isInteger(end)||end<start)return;
      for(var frame=start;frame<=end&&out.length<limit;frame++)out.push({frame:frame,score:score,status:status});
    });
    return out;
  }

  var api={Model,union,complement,plan,cutRange,rowsFromIdentity,identityScores};if(typeof module!=='undefined')module.exports=api;else root.CutSegments=api;
})(typeof window==='undefined'?{}:window);
