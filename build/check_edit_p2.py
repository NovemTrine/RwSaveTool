"""区域地图人工编辑器（P2）回归检查（真实 WebView2 窗口）。

用法：
    set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox   (仅本机渲染器沙箱问题时需要)
    .venv/Scripts/python.exe build/check_edit_p2.py

验的是**数据路径**，不是鼠标手感：
    1. 「编辑地图」入口能进能出，编辑器里**所有**房间都在（含被勾掉的）
    2. 布局单位 ↔ SVG 像素的换算自洽（`nodes[].w × scale == rect.hit 的 width`）
    3. 拖动 → 落盘 → 重画：坐标真的进了 JSON，连线/房间数不变
    4. 勾掉一间 = 只写显隐，**编辑器里仍然可见**（可再次勾回来）
    5. 撤销 / 重做把文件改回去
    6. 退出编辑后普通地图**真的少画那一间**（说明 hide 进了装配层，不是 display:none）
    7. 丢掉用户层后回到算法排布

产物： build/_shots/edit_p2.bmp

两条纪律：
  · **用 `RW_EDITMAP_DIR` 指到临时目录**，绝不写真实的 `region_data/_editmaps/`；
  · 结束时无论如何都清掉临时目录，失败也不留垃圾给下一次运行。
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)

# 必须在 import core 之前设：`editmap.user_dir()` 每次现读环境变量，但先设好更稳。
TMP_EDIT = tempfile.mkdtemp(prefix="rw_editp2_")

"""B1 探针：用**真实鼠标事件**拖一间房，读三样东西。

为什么要真的 dispatch，而不是调 `editMove`：
  · 参考线只存在于拖动过程中（松手就复位），`editMove` 走的是"直接落位"那条路；
  · 连线的临时重算也只在这条路径上（`onMove` 里）。
所以这段 JS 是唯一能覆盖 B1 的入口。它会把房间拖到与另一间**左边对齐**的位置
（多推 1.5px，让 6px 吸附把它拉回来），然后回答：

  · `overlay/pats/patW` —— 网格是否画在 SVG 里、pattern 是否真有尺寸
  · `guideCount/guideSvg` —— 参考线是不是 SVG `<line>`（不是 HTML 覆盖层）
  · `visible/onEdge/bestGap` —— 拖动中出现几条线、线是否落在某个房间边缘上（≤0.6px）
  · `dChanged` —— 相连连线的 `d` 在拖动中变了（连线跟随）

`%s` 是房号占位符（脚本里用 `% json.dumps(name)` 传）。
"""
GUIDE_PROBE_JS = """
JSON.stringify((function(){
  var stage=document.getElementById('geo-edit-stage');
  var svg=stage&&stage.querySelector('svg.ed-svg');
  if(!svg) return {noSvg:true};
  var st=window.__rwTest.editState()||{};
  var scale=+st.scale||0;
  var vb=svg.viewBox.baseVal;
  var sr=stage.getBoundingClientRect();
  if(!scale||!vb.width||!sr.width) return {badGeom:true};
  var per=(vb.width/sr.width)/scale;
  function hit(nm){
    var r=svg.querySelector('.rm[data-room="'+nm+'"] rect.hit');
    if(!r) return null;
    return {x:+r.getAttribute('x'),y:+r.getAttribute('y'),
            w:+r.getAttribute('width'),h:+r.getAttribute('height')};
  }
  var names=[].map.call(svg.querySelectorAll('.rm[data-room]'),
                        function(g){return g.getAttribute('data-room');});
  var src=%s, s=hit(src), tgt=null, t=null;
  for(var i=0;i<names.length;i++){
    var h=hit(names[i]);
    if(names[i]!==src && h && s && Math.abs(h.x-s.x)>0.5){ tgt=names[i]; t=h; break; }
  }
  var out={
    overlay:!!svg.querySelector('.ed-overlay'),
    pats:svg.querySelectorAll('defs pattern').length,
    patW:(function(){var p=svg.querySelector('defs pattern');
                     return p?+(p.getAttribute('width')||0):0;})(),
    guideCount:svg.querySelectorAll('.ed-guides line').length,
    guideSvg:(function(){var l=svg.querySelector('.ed-guides line');
      return !!l && l.namespaceURI==='http://www.w3.org/2000/svg';})()
  };
  if(!s||!t){ out.err='no room pair'; return out; }

  var px=(s.x+s.w/2-vb.x)/vb.width*sr.width+sr.left;
  var py=(s.y+s.h/2-vb.y)/vb.height*sr.height+sr.top;
  var dxPx=(t.x-s.x)/per+1.5;
  function fire(type,node,x,y){
    node.dispatchEvent(new MouseEvent(type,{bubbles:true,cancelable:true,
      clientX:x,clientY:y,button:0}));
  }
  function mainPath(){
    var ps=svg.querySelectorAll('path.ln[data-pa]');
    for(var k=0;k<ps.length;k++){
      if(ps[k].getAttribute('data-a')===src||ps[k].getAttribute('data-b')===src) return ps[k];
    }
    return null;
  }
  var m0=mainPath(), d0=m0?m0.getAttribute('d'):'';
  /* ⚠️ 必须派发到房间的命中矩形上，不能派到 stage：
     `onDown` 用 `roomAt(ev.target)` 从 target 往上找 `[data-room]`，
     target 就是 stage 时会立刻停下、被判成"点空白"，拖动根本不会开始。 */
  var hitEl=svg.querySelector('.rm[data-room="'+src+'"] rect.hit');
  if(!hitEl){ out.err='no hit rect'; return out; }

  /* 门点（管道口）相对这间房左上角的偏移。拖动前后这个偏移必须不变 ——
     它是"门点跟着房间一起走"最直接的判据（门点画在独立的 `.doors` 组里，
     不会被房间分组的 transform 带走）。 */
  function relDoor(){
    var dr=svg.querySelector('rect[data-door="'+src+'"]');
    if(!dr) return null;
    var a=dr.getBoundingClientRect(), b=hitEl.getBoundingClientRect();
    if(!a.width||!b.width||!a.height||!b.height) return null;
    return {dx:Math.round((a.left-b.left)*100)/100,
            dy:Math.round((a.top-b.top)*100)/100};
  }
  var door0=relDoor();
  fire('mousedown',hitEl,px,py);
  fire('mousemove',window,px+dxPx,py);
  var door1=relDoor();
  if(door0&&door1){
    out.doorRel=[door0,door1];
    out.doorFollow=(Math.abs(door0.dx-door1.dx)<=0.6 && Math.abs(door0.dy-door1.dy)<=0.6);
  }

  /* 屏幕像素下的"线到最近房间边缘"的距离。
     这是**端到端**的判据：线的位置与房间的位置都由同一个 viewBox 映射，
     而当年那条错位的参考线是 HTML 覆盖层、用 CSS 像素定位 ——
     只要它是 HTML，放大后 gap 会立刻涨到几十 px，这个函数一定抓得住。 */
  function gapPx(){
    var ls=[].filter.call(svg.querySelectorAll('.ed-guides line'),
      function(l){return l.getAttribute('display')!=='none';});
    if(!ls.length) return null;
    var hits=svg.querySelectorAll('.rm[data-room] rect.hit');
    var best=1e9;
    ls.forEach(function(l){
      var lr=l.getBoundingClientRect();
      if(!lr.width&&!lr.height) return;              /* 还没渲染出来 */
      var vertical=lr.width<=lr.height;
      var at=vertical?lr.left:lr.top;
      [].forEach.call(hits,function(r){
        var rb=r.getBoundingClientRect();
        var pool=vertical
          ? [rb.left,rb.left+rb.width/2,rb.right]
          : [rb.top,rb.top+rb.height/2,rb.bottom];
        pool.forEach(function(e){var d=Math.abs(e-at); if(d<best) best=d;});
      });
    });
    return best<1e9?best:null;
  }
  function pct(){
    var el=document.querySelector('#geo-edit-stage .ed-zoom span');
    return el?el.textContent.trim():'?';
  }
  /* ⚠️ 读 `viewBox` 而不是顶栏那个百分比：百分比是 Vue 渲染的文本，
     同步读会拿到上一帧的值（三档全都读成同一个数，断言就变成了空转）。 */
  function vbw(){
    var v=(svg.getAttribute('viewBox')||'').split(/\\s+/);
    return v.length>=4?+v[2]:0;
  }
  function wheelBy(f){
    var r=stage.getBoundingClientRect();
    var dy=-Math.log(f)/Math.log(1.0022);
    stage.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,
      deltaY:dy,clientX:r.left+r.width/2,clientY:r.top+r.height/2}));
  }
  /* 三档缩放：原尺寸 → 1.45 倍 → 约 2.1 倍（zoomAt 有 1.8 倍上限，到不了 3.2 倍） */
  var zooms=[];
  zooms.push({pct:pct(), vbw:vbw(), gap:gapPx()});
  wheelBy(1.45); zooms.push({pct:pct(), vbw:vbw(), gap:gapPx()});
  wheelBy(1.45); zooms.push({pct:pct(), vbw:vbw(), gap:gapPx()});
  out.zooms=zooms;

  var vis=[];
  [].forEach.call(svg.querySelectorAll('.ed-guides line'),function(l){
    if(l.getAttribute('display')==='none') return;
    var v=l.getAttribute('x1')===l.getAttribute('x2');
    vis.push({v:v, at:v?+l.getAttribute('x1'):+l.getAttribute('y1')});
  });
  var m1=mainPath(), d1=m1?m1.getAttribute('d'):'';
  var ex=[], ey=[];
  [].forEach.call(svg.querySelectorAll('.rm[data-room] rect.hit'),function(r){
    var x=+r.getAttribute('x'), y=+r.getAttribute('y');
    var w=+r.getAttribute('width'), h=+r.getAttribute('height');
    ex.push(x,x+w/2,x+w); ey.push(y,y+h/2,y+h);
  });
  var best=1e9;
  vis.forEach(function(g){
    var pool=g.v?ex:ey;
    pool.forEach(function(e){var d=Math.abs(e-g.at); if(d<best) best=d;});
  });
  fire('mouseup',window,px+dxPx,py);
  out.visible=vis.length;
  out.bestGap=Math.round(best*1000)/1000;
  out.onEdge=vis.length>0&&best<=0.6;
  out.dChanged=!!(d0&&d1&&d0!==d1);
  out.d0=(d0||'').slice(0,30); out.d1=(d1||'').slice(0,30);
  out.src=src; out.tgt=tgt;
  return out;
})())
"""

"""B2 探针 A：工具条 + 框选。

框选用**真实鼠标事件**：从两间房的包围盒外扩 4（SVG 用户单位）拉一个框，
然后回答三件事：

  · `tools` —— 左缘工具条上的工具 id 列表（顺序即渲染顺序）
  · `tool` / `toolAfter` —— 默认工具、点一下「选框」之后生效的工具
  · `sel` / `exp` —— 框选结果 vs **按同一条相交规则独立算出来的期望集合**

`exp` 是脚本自己按 `rect.hit` 的 SVG 坐标算的，不复用组件里的逻辑 ——
两边一致才说明"相交即选中"真的成立（不是脚本跟着实现抄一遍）。
"""
B2_SEL_JS = """
JSON.stringify((function(){
  var out={};
  var T=window.__rwTest;
  var btns=[].slice.call(document.querySelectorAll('#ed-tools .ed-tool'));
  out.tools=btns.map(function(b){return b.getAttribute('data-tool')});
  var on=btns.filter(function(b){return b.classList.contains('on')})[0];
  out.tool=on?on.getAttribute('data-tool'):'';
  T.editTool('marquee');
  out.toolAfter=T.editState().tool;

  var stage=document.getElementById('geo-edit-stage');
  var svg=stage.querySelector('svg.ed-svg');
  var vb=svg.getAttribute('viewBox').split(' ').map(Number);
  var box=svg.getBoundingClientRect();
  function toClient(x,y){
    return [box.left+(x-vb[0])/vb[2]*box.width, box.top+(y-vb[1])/vb[3]*box.height];
  }
  function hitRect(nm){
    var el=svg.querySelector('.rm[data-room="'+nm+'"] rect.hit');
    if(!el) return null;
    return {x:Number(el.getAttribute('x')),y:Number(el.getAttribute('y')),
            w:Number(el.getAttribute('width')),h:Number(el.getAttribute('height'))};
  }
  var ra=hitRect("__P__"), rb=hitRect("__Q__");
  if(!ra||!rb){ out.err='no hit rect'; return out; }
  var MX=6;
  var x0=Math.min(ra.x,rb.x)-MX, y0=Math.min(ra.y,rb.y)-MX;
  var x1=Math.max(ra.x+ra.w,rb.x+rb.w)+MX, y1=Math.max(ra.y+ra.h,rb.y+rb.h)+MX;
  var c0=toClient(x0,y0), c1=toClient(x1,y1);

  function fire(type,el,cx,cy){
    var ev=new MouseEvent(type,{bubbles:true,cancelable:true,clientX:cx,clientY:cy,
      button:0,buttons:1,view:window});
    el.dispatchEvent(ev);
  }
  fire('mousedown',stage,c0[0],c0[1]);
  fire('mousemove',window,(c0[0]+c1[0])/2,(c0[1]+c1[1])/2);
  fire('mousemove',window,c1[0],c1[1]);
  out.marquee=T.editState().marquee;
  fire('mouseup',window,c1[0],c1[1]);

  var st=T.editState();
  out.sel=(st.selection||[]).slice().sort();
  var exp=[];
  [].slice.call(svg.querySelectorAll('.rm[data-room]')).forEach(function(g){
    var nm=g.getAttribute('data-room');
    var r=hitRect(nm);
    if(!r) return;
    if(r.x<x1 && x0<r.x+r.w && r.y<y1 && y0<r.y+r.h) exp.push(nm);
  });
  out.exp=exp.sort();
  out.marqueeAfter=T.editState().marquee;
  out.box=Math.round((x1-x0)*10)/10+'x'+Math.round((y1-y0)*10)/10;
  return out;
})())
"""

"""B2 探针 D：框选之后的手感。

三步，全用真实鼠标事件：
  1. 框选两间 → 应该"举手"（`.ed-arm` 出现）；
  2. 在**框内空白处**按下拖动 → 整组跟着走（不用先点中房间），
     并且**拖动中途**虚线框要跟着选区一起移动（`armDx/armDy` ≈ 0）；
  3. 点**框外** → 举手放下，重新开始框选。
返回 `arm1/arm2/arm3` 与两间房的布局坐标，脚本自己算位移。
"""
B2_ARM_JS = """
JSON.stringify((function(){
  var out={};
  var T=window.__rwTest;
  var stage=document.getElementById('geo-edit-stage');
  var svg=stage.querySelector('svg.ed-svg');
  var vb=svg.getAttribute('viewBox').split(' ').map(Number);
  var box=svg.getBoundingClientRect();
  function toClient(x,y){
    return [box.left+(x-vb[0])/vb[2]*box.width, box.top+(y-vb[1])/vb[3]*box.height];
  }
  function fire(type,el,cx,cy){
    var ev=new MouseEvent(type,{bubbles:true,cancelable:true,clientX:cx,clientY:cy,
      button:0,buttons:1,view:window});
    el.dispatchEvent(ev);
  }
  /* 先把上一步留下的"举手"放下：否则这次按下可能落在旧框里，直接变成拖动 */
  T.editTool('move');
  T.editTool('marquee');
  var P="__P__", Q="__Q__";
  function hitRect(nm){
    var el=svg.querySelector('.rm[data-room="'+nm+'"] rect.hit');
    return el?{x:Number(el.getAttribute('x')),y:Number(el.getAttribute('y')),
               w:Number(el.getAttribute('width')),h:Number(el.getAttribute('height'))}:null;
  }
  var ra=hitRect(P), rb=hitRect(Q);
  if(!ra||!rb){ out.err='no hit'; return out; }
  var MX=6;
  var x0=Math.min(ra.x,rb.x)-MX, y0=Math.min(ra.y,rb.y)-MX;
  var x1=Math.max(ra.x+ra.w,rb.x+rb.w)+MX, y1=Math.max(ra.y+ra.h,rb.y+rb.h)+MX;
  var c0=toClient(x0,y0), c1=toClient(x1,y1);
  fire('mousedown',stage,c0[0],c0[1]);
  fire('mousemove',window,c1[0],c1[1]);
  fire('mouseup',window,c1[0],c1[1]);
  var st=T.editState();
  out.arm1=st.arm; out.sel1=(st.selection||[]).slice().sort();
  out.commits0=st.commits;
  out.before={}; [P,Q].forEach(function(n){ out.before[n]=T.editNode(n); });

  /* 框内**空白处**按下（用包围盒中心，通常落在房间之间）再拖 */
  var a=st.arm;
  if(a){
    var cx=(a.x+a.w/2)/1, cy=(a.y+a.h/2)/1;
    var p=toClient(cx,cy);
    fire('mousedown',stage,p[0],p[1]);
    fire('mousemove',window,p[0]+40,p[1]+40);
    fire('mousemove',window,p[0]+80,p[1]+80);
    /* 拖动**过程中**量一次虚线框：它必须跟着选区走。
       用**屏幕矩形中心**比，不比宽高 —— 框有 3 单位内边距、房间描边也有宽度，
       比外框会把"描边 vs 内边距"算成误差；中心是对称的，两者必然重合。
       比对的是**整个选区**（框选经常顺带套进第三间，只取 P/Q 会把中心算偏）。
       旧版只拿 `nodeMap`（松手才更新）算框，于是房间走了、框留在原地 80px。 */
    var arEl=document.querySelector('#geo-edit-stage .ed-arm');
    if(arEl){
      var ar=arEl.getBoundingClientRect();
      var u={l:Infinity,t:Infinity,r:-Infinity,b:-Infinity};
      (st.selection||[P,Q]).forEach(function(n){
        var g=svg.querySelector('.rm[data-room="'+n+'"] rect.hit');
        if(!g) return;
        var bb=g.getBoundingClientRect();
        u.l=Math.min(u.l,bb.left); u.t=Math.min(u.t,bb.top);
        u.r=Math.max(u.r,bb.right); u.b=Math.max(u.b,bb.bottom);
      });
      out.armDrag=T.editState().arm;
      out.armMoved=Math.abs((out.armDrag||{}).x-a.x)+Math.abs((out.armDrag||{}).y-a.y);
      out.armDx=Math.round(((ar.left+ar.right)-(u.l+u.r))/2*100)/100;
      out.armDy=Math.round(((ar.top+ar.bottom)-(u.t+u.b))/2*100)/100;
      out.armCover=ar.left<=u.l+0.6 && ar.top<=u.t+0.6 &&
                   ar.right>=u.r-0.6 && ar.bottom>=u.b-0.6;
    }
    out.dtag=(document.querySelector('#geo-edit-stage .ed-dragtag')||{}).textContent||'';
    fire('mouseup',window,p[0]+80,p[1]+80);
    out.cUp=T.editState().commits;
  }
  return out;
})())
"""

"""B2 探针 B：批量拖动（真实鼠标）+ 读结果。

把两间房整组拖动，回答：
  · `d` —— 两间房各自的布局位移（**必须相同**：组内相对位置不变）
  · `commits` —— 这一次拖动让 store 写了几次盘（**必须是 1**）
  · `before/after` —— 拖动前后的布局坐标，脚本用它们算位移
"""
B2_DRAG_JS = """
JSON.stringify((function(){
  var out={};
  var T=window.__rwTest;
  var stage=document.getElementById('geo-edit-stage');
  var svg=stage.querySelector('svg.ed-svg');
  var vb=svg.getAttribute('viewBox').split(' ').map(Number);
  var box=svg.getBoundingClientRect();
  function toClient(x,y){
    return [box.left+(x-vb[0])/vb[2]*box.width, box.top+(y-vb[1])/vb[3]*box.height];
  }
  T.editTool('move');                 /* 上一段把工具切到了选框，这里切回来 */
  var P="__P__", Q="__Q__";
  out.sel=T.editSelectMany([P,Q],'');
  out.before={}; [P,Q].forEach(function(n){ out.before[n]=T.editNode(n); });
  out.commits0=T.editState().commits;

  var hit=svg.querySelector('.rm[data-room="'+P+'"] rect.hit');
  if(!hit){ out.err='no hit'; return out; }
  var hx=Number(hit.getAttribute('x')), hy=Number(hit.getAttribute('y'));
  var hw=Number(hit.getAttribute('width')), hh=Number(hit.getAttribute('height'));
  var c=toClient(hx+hw/2, hy+hh/2);
  function fire(type,el,cx,cy){
    var ev=new MouseEvent(type,{bubbles:true,cancelable:true,clientX:cx,clientY:cy,
      button:0,buttons:1,view:window});
    el.dispatchEvent(ev);
  }
  var DX=__DX__, DY=__DY__;
  fire('mousedown',hit,c[0],c[1]);
  fire('mousemove',window,c[0]+DX/2,c[1]+DY/2);
  fire('mousemove',window,c[0]+DX,c[1]+DY);
  out.dtag=(document.querySelector('#geo-edit-stage .ed-dragtag')||{}).textContent||'';
  fire('mouseup',window,c[0]+DX,c[1]+DY);
  return out;
})())
"""

"""B2 探针 E：在**框外**点一下 → 举手放下、重新开始框选。"""
B2_ARM_OUT_JS = """
JSON.stringify((function(){
  var out={};
  var T=window.__rwTest;
  var stage=document.getElementById('geo-edit-stage');
  var svg=stage.querySelector('svg.ed-svg');
  var vb=svg.getAttribute('viewBox').split(' ').map(Number);
  var box=svg.getBoundingClientRect();
  function toClient(x,y){
    return [box.left+(x-vb[0])/vb[2]*box.width, box.top+(y-vb[1])/vb[3]*box.height];
  }
  function fire(type,el,cx,cy){
    var ev=new MouseEvent(type,{bubbles:true,cancelable:true,clientX:cx,clientY:cy,
      button:0,buttons:1,view:window});
    el.dispatchEvent(ev);
  }
  var st=T.editState();
  var a=st.arm;
  var cand=[[vb[0]+vb[2]*0.02, vb[1]+vb[3]*0.02],
            [vb[0]+vb[2]*0.98, vb[1]+vb[3]*0.02],
            [vb[0]+vb[2]*0.02, vb[1]+vb[3]*0.98],
            [vb[0]+vb[2]*0.98, vb[1]+vb[3]*0.98]];
  var pick=null;
  for (var i=0;i<cand.length;i++){
    var c=cand[i];
    if(!a || c[0]<a.x-8 || c[0]>a.x+a.w+8 || c[1]<a.y-8 || c[1]>a.y+a.h+8){ pick=c; break; }
  }
  if(!pick){ out.err='no point outside'; return out; }
  var p=toClient(pick[0],pick[1]);
  fire('mousedown',stage,p[0],p[1]);
  var mid=T.editState();
  out.marqueeDuring=mid.marquee;
  out.armDuring=mid.arm;
  fire('mouseup',window,p[0],p[1]);
  var st2=T.editState();
  out.armAfter=st2.arm;
  out.selAfter=(st2.selection||[]).length;
  return out;
})())
"""

"""B2 探针 F：用**真实 mousedown + click** 点批量条上的对齐按钮。

这一条专门验"事件穿透"：`.ed-batch` 在 `.ed-stage` 里面，按钮的 mousedown 会冒泡到舞台，
所以组件必须在 `onDown` 里把覆盖层挡掉；否则点一下按钮先把选区清空，click 时已无物可对齐。
"""
B2_BTN_JS = """
JSON.stringify((function(){
  var out={};
  var T=window.__rwTest;
  var btn=document.getElementById('ed-align-top');
  if(!btn){ out.err='no batch button'; return out; }
  out.shown=!!document.querySelector('#ed-batch');
  out.before=(T.editState().selection||[]).length;
  var r=btn.getBoundingClientRect();
  var ev=new MouseEvent('mousedown',{bubbles:true,cancelable:true,
    clientX:r.left+r.width/2, clientY:r.top+r.height/2, button:0, buttons:1, view:window});
  btn.dispatchEvent(ev);
  out.afterDown=(T.editState().selection||[]).length;
  btn.click();
  return out;
})())
"""

"""B2 探针 C：读批量拖动落地后的结果（写盘 + 重画都已完成）。"""
B2_AFTER_JS = """
JSON.stringify((function(){
  var T=window.__rwTest;
  var st=T.editState();
  var P="__P__", Q="__Q__";
  var out={sel:(st.selection||[]).slice(), commits:st.commits, dirty:!!st.dirty,
           after:{}, tool:st.tool};
  [P,Q].forEach(function(n){ out.after[n]=T.editNode(n); });
  return out;
})())
"""

os.environ["RW_EDITMAP_DIR"] = TMP_EDIT
os.environ.pop("RW_EDITMAP", None)          # 别继承基线脚本留下的 off

import webview  # noqa: E402

from core.bridge import Api  # noqa: E402
from core.uiload import open_ui  # noqa: E402

TITLE = "RwSaveTool 编辑器检查"

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()


def find_hwnd(title: str):
    found = []

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.strip() == title:
            found.append(hwnd)
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return found[0] if found else None


def grab(path: str) -> bool:
    hwnd = find_hwnd(TITLE)
    if not hwnd:
        print("[截图] 未找到窗口")
        return False
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    if not user32.PrintWindow(hwnd, mem, 0x2):
        user32.PrintWindow(hwnd, mem, 0)

    class BIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    bi = BIH()
    bi.biSize = ctypes.sizeof(BIH)
    bi.biWidth = w
    bi.biHeight = -h
    bi.biPlanes = 1
    bi.biBitCount = 24
    stride = (w * 3 + 3) & ~3
    bi.biSizeImage = stride * h
    buf = ctypes.create_string_buffer(bi.biSizeImage)
    if not gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0):
        return False

    def header(size, off):
        return (b"BM" + (size + off).to_bytes(4, "little") + b"\0\0\0\0" +
                off.to_bytes(4, "little"))

    pixels = buf.raw
    hsz = 54
    with open(path, "wb") as fh:
        fh.write(header(hsz + len(pixels), hsz))
        fh.write(b"\x28\0\0\0" + w.to_bytes(4, "little") + h.to_bytes(4, "little") +
                 b"\1\0\x18\0" + b"\0" * 24)
        fh.write(pixels)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return True


def file_path(code: str) -> str:
    return os.path.join(TMP_EDIT, code + ".json")


def read_doc(code: str) -> dict | None:
    try:
        with open(file_path(code), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def main() -> int:
    api = Api()
    window, _ui = open_ui(TITLE, js_api=api, width=1400, height=980, x=70, y=40)
    api.attach(window)

    checks: list[tuple[str, bool, str]] = []
    errors: list[str] = []
    info: dict = {}

    def js(code, default=None):
        try:
            return window.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{code[:70]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except (TypeError, ValueError):
            return {"raw": raw}

    def check(name, cond, detail=""):
        checks.append((name, bool(cond), str(detail)[:220]))

    def wait_until(expr, timeout=25.0, step=0.4):
        end = time.time() + timeout
        while time.time() < end:
            if js(expr):
                return True
            time.sleep(step)
        return False

    def worker():
        time.sleep(2.6)
        code = ""
        try:
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(60):
                time.sleep(0.5)
                if js("window.__rwTest.ready()"):
                    break
            time.sleep(1.0)
            js("var s=[].slice.call(document.querySelectorAll('#camplist .camp')).filter("
               "function(e){return /White/.test(e.textContent);})[0]; if(s) s.click();")
            time.sleep(0.8)
            js("var tb=document.querySelector('[data-tab=\"regions\"]'); if(tb) tb.click();")
            time.sleep(1.4)

            code = js(
                "(function(){var c=document.querySelector('.ov-cell[data-map]');"
                "if(c) return c.getAttribute('data-map');"
                "var r=document.querySelector('[data-region]');"
                "return r?r.getAttribute('data-region'):'';})()"
            ) or ""
            info["code"] = code
            if not code:
                check("能拿到一个可打开的区域", False, "总览与区域列表都没给 data-map")
                return

            js("window.__rwTest.map(%s)" % json.dumps(code))
            wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
            time.sleep(0.7)
            base = loads(js("JSON.stringify(window.__rwTest.geoState())")) or {}
            r0 = int(base.get("rooms") or 0)
            info["rooms0"] = r0
            check("打开的区域地图有房间", r0 > 0, f"rooms={r0}")

            # ---- 入口 ----
            check("工具栏有「编辑地图」按钮，且仍在「打开模组文件夹」右边",
                  js("(function(){var b=document.getElementById('geo-edit-open'),"
                     "m=document.getElementById('geo-open-mod'),p=document.getElementById('geo-pal');"
                     "return !!(b&&m&&p&&p.nextElementSibling===m&&m.nextElementSibling===b);})()"))

            # 不用 await：evaluate_js 遇到 Promise 会返回 null 或卡住，
            # 这里只要"发起打开"，落地状态下面用轮询判断。
            js("window.__rwTest.editOpen(); true")
            ok = wait_until("(function(){var s=window.__rwTest.editState();"
                            "return !!s.active && s.els>0;})()", 40)
            check("编辑器能打开并画出房间", ok)
            if not ok:
                return
            time.sleep(0.6)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state0"] = st
            check("编辑器里房间数 = 地图房间数（含被勾掉的也要在）",
                  int(st.get("rooms") or -1) == r0,
                  f"editor={st.get('rooms')} map={r0}")
            check("DOM 里的 <g class=rm> 数量与节点数一致",
                  int(st.get("els") or -1) == int(st.get("rooms") or -2),
                  f"els={st.get('els')} rooms={st.get('rooms')}")
            check("编辑器开局没有人工数据", int(st.get("edited") or 0) == 0, str(st.get("edited")))

            probe = loads(js("JSON.stringify(window.__rwTest.editScaleProbe())")) or {}
            info["probe"] = probe
            check("布局单位 → SVG 像素换算自洽（rect.hit 宽高 = w/h × scale）",
                  bool(probe.get("ok")),
                  f"scale={probe.get('scale')} rows={probe.get('rows')}")

            # 版式用 DOM 尺寸断言，不靠截图比像素：截图只能人眼看，
            # 而"顶栏溢出 / 侧栏压住舞台"这类问题是可以用矩形算出来的。
            geo = loads(js(
                "JSON.stringify((function(){"
                "var w=document.getElementById('geo-edit');"
                "var g=document.getElementById('geo-wrap');"
                "var st=document.getElementById('geo-edit-stage');"
                "var sd=document.querySelector('.ed-side');"
                "var top=document.querySelector('.ed-top');"
                "if(!w||!g||!st||!sd||!top) return {missing:true};"
                "var wr=w.getBoundingClientRect(), gr=g.getBoundingClientRect();"
                "var r=st.getBoundingClientRect(), s=sd.getBoundingClientRect();"
                "var row=document.querySelector('#ed-list .ed-row');"
                "return {fitW:Math.abs(wr.width-gr.width)<3, fitH:Math.abs(wr.height-gr.height)<3,"
                "stageW:Math.round(r.width), stageH:Math.round(r.height),"
                "sideW:Math.round(s.width), sideLeft:Math.round(s.left),"
                "stageRight:Math.round(r.right), topOver:top.scrollWidth-top.clientWidth,"
                "rows:document.querySelectorAll('#ed-list .ed-row').length,"
                "rowH:row?Math.round(row.getBoundingClientRect().height):0,"
                "hScroll:w.scrollWidth-w.clientWidth};})())"
            )) or {}
            info["geo"] = geo
            check("编辑器铺满地图区域（不露出原来的工具栏）",
                  bool(geo.get("fitW")) and bool(geo.get("fitH")), str(geo)[:160])
            check("舞台够大（≥ 480×360）",
                  int(geo.get("stageW") or 0) >= 480 and int(geo.get("stageH") or 0) >= 360,
                  f"{geo.get('stageW')}×{geo.get('stageH')}")
            check("右侧房间列表宽 288 且不压住舞台",
                  int(geo.get("sideW") or 0) == 288 and
                  int(geo.get("sideLeft") or 0) >= int(geo.get("stageRight") or 0) - 1,
                  f"sideW={geo.get('sideW')} sideLeft={geo.get('sideLeft')} "
                  f"stageRight={geo.get('stageRight')}")
            check("顶栏不横向溢出、编辑器不出现横向滚动条",
                  int(geo.get("topOver") or 0) <= 2 and int(geo.get("hScroll") or 0) <= 2,
                  f"topOver={geo.get('topOver')} hScroll={geo.get('hScroll')}")
            check("房间列表行数 = 房间数，单行高度 ≤ 30（没有撑高/挤压）",
                  int(geo.get("rows") or 0) == r0 and 0 < int(geo.get("rowH") or 0) <= 30,
                  f"rows={geo.get('rows')} rowH={geo.get('rowH')}")

            names = loads(js(
                "JSON.stringify([].slice.call(document.querySelectorAll("
                "'#geo-edit-stage .rm[data-room]')).map(function(g){"
                "return g.getAttribute('data-room');}))"
            )) or []
            if len(names) < 3:
                check("编辑器里有足够房间做拖动测试", False, f"names={len(names)}")
                return
            a, b = names[0], names[-1]
            info["moved"], info["hidden"] = a, b

            # ---- 选中 ----
            js("window.__rwTest.editSelect(%s)" % json.dumps(a))
            time.sleep(0.3)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("点一下能选中一间房（DOM 只有一个 .is-sel）",
                  int(st.get("elsSel") or 0) == 1 and st.get("selected") == a,
                  f"sel={st.get('selected')} els={st.get('elsSel')}")

            # ---- 拖动（按布局单位直接落位，不模拟鼠标）----
            pos0 = loads(js(
                "JSON.stringify((function(){"
                "var g=document.querySelector('#geo-edit-stage .rm[data-room=\"%s\"] rect.hit');"
                "return g?{x:Number(g.getAttribute('x')),y:Number(g.getAttribute('y'))}:null;})())" % a
            )) or {}
            nd = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            scale = float(st.get("scale") or 0)
            nx = float(pos0.get("x") or 0)
            ny = float(pos0.get("y") or 0)
            tx = float(nd.get("x") or 0) + 4
            ty = float(nd.get("y") or 0) + 3
            js("window.__rwTest.editMove(%s, %s, %s)" % (json.dumps(a), tx, ty))
            time.sleep(1.8)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state1"] = st
            check("拖动后有一间被记为人工坐标", int(st.get("edited") or 0) == 1,
                  f"edited={st.get('edited')}")
            doc = read_doc(code) or {}
            rec = ((doc.get("rooms") or {}).get(a)) or {}
            check("坐标真的写进了用户层 JSON", ("x" in rec and "y" in rec), str(rec))
            check("显隐没有被动过（不写多余字段）", "hidden" not in rec, str(rec))
            check("JSON 里有 schema / space / code / basedOn",
                  int(doc.get("schema") or 0) == 1 and doc.get("space") == "layout" and
                  doc.get("code") == code.upper() and bool((doc.get("basedOn") or {}).get("roomSet")),
                  str({k: doc.get(k) for k in ("schema", "space", "code")}))
            pos1 = loads(js(
                "JSON.stringify((function(){"
                "var g=document.querySelector('#geo-edit-stage .rm[data-room=\"%s\"] rect.hit');"
                "return g?{x:Number(g.getAttribute('x')),y:Number(g.getAttribute('y'))}:null;})())" % a
            )) or {}
            dx = float(pos1.get("x") or 0) - nx
            dy = float(pos1.get("y") or 0) - ny
            check("重画后房间确实挪了（约 4×scale / 3×scale）",
                  abs(dx - 4 * scale) < 2.0 and abs(dy - 3 * scale) < 2.0,
                  f"dx={dx:.2f} dy={dy:.2f} scale={scale}")
            check("挪一间房不会改变房间数", int(st.get("rooms") or 0) == r0,
                  f"rooms={st.get('rooms')}")

            # ---- 显隐 ----
            js("window.__rwTest.editToggle(%s)" % json.dumps(b))
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state2"] = st
            check("勾掉一间：编辑器里它仍然在（可再勾回来）",
                  int(st.get("rooms") or 0) == r0 and int(st.get("elsHidden") or 0) == 1,
                  f"rooms={st.get('rooms')} hidden={st.get('elsHidden')}")
            doc = read_doc(code) or {}
            hrec = ((doc.get("rooms") or {}).get(b)) or {}
            check("显隐写进 JSON，且不再占坐标字段",
                  bool(hrec.get("hidden")) and "x" not in hrec, str(hrec))

            # ---- 撤销 / 重做 ----
            js("window.__rwTest.editUndo()")
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("撤销把显隐退回去", int(st.get("hidden") or 0) == 0, str(st.get("hidden")))
            js("window.__rwTest.editRedo()")
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("重做又把显隐加回来", int(st.get("hidden") or 1) == 1, str(st.get("hidden")))

            # ---- B1：网格可见 / 参考线在 SVG 里 / 拖动时连线跟随 ----
            time.sleep(0.6)
            b1 = loads(js(GUIDE_PROBE_JS % json.dumps(a))) or {}
            info["b1"] = b1
            check("背景网格画在 SVG 里（.ed-overlay + 两层 pattern，且 pattern 有尺寸）",
                  bool(b1.get("overlay")) and int(b1.get("pats") or 0) >= 2
                  and float(b1.get("patW") or 0) > 0,
                  str({k: b1.get(k) for k in ("overlay", "pats", "patW", "err")}))
            check("参考线是 SVG <line>（不再是 HTML 覆盖层）",
                  int(b1.get("guideCount") or 0) == 2 and bool(b1.get("guideSvg")),
                  f"guides={b1.get('guideCount')} svg={b1.get('guideSvg')}")
            check("拖动中出现至少一条参考线",
                  int(b1.get("visible") or 0) >= 1,
                  f"visible={b1.get('visible')} src={b1.get('src')} tgt={b1.get('tgt')}")
            check("参考线落在某个房间边缘上（误差 ≤ 0.6px，不错位）",
                  bool(b1.get("onEdge")), f"bestGap={b1.get('bestGap')}px")
            zs = b1.get("zooms") or []
            zoomed = (len(zs) == 3 and
                      float(zs[0].get("vbw") or 0) > float(zs[1].get("vbw") or 0) > float(zs[2].get("vbw") or 0))
            bad_z = [z for z in zs if z.get("gap") is None or float(z["gap"]) > 0.6]
            check("三档缩放下参考线仍贴着房间边缘（屏幕误差 ≤ 0.6px）",
                  len(zs) == 3 and zoomed and not bad_z,
                  ("没真的放大 " if not zoomed else "") +
                  " ".join(f"{z.get('pct')}:{z.get('gap')}(vbw={z.get('vbw')})" for z in zs))
            check("拖动中相连连线的 d 跟着变了（连线跟随）",
                  bool(b1.get("dChanged")),
                  f"{b1.get('d0')} -> {b1.get('d1')}")
            check("拖动中管道口跟着房间一起走（相对偏移不变）",
                  b1.get("doorFollow") is True,
                  f"rel={b1.get('doorRel')}")
            # 松手会触发一次写盘 + 重画，等它落地再做后续断言
            time.sleep(1.8)

            # ---- B2：功能区 / 框选 / 批量拖动 ----
            plain = [nm for nm in names if not nm.startswith("GATE_")]
            if len(plain) < 2:
                check("有足够的普通房间做批量测试", False, str(names))
                return
            bp, bq = plain[0], plain[1]
            info["b2"] = {"p": bp, "q": bq}
            b2a = loads(js(B2_SEL_JS.replace("__P__", bp).replace("__Q__", bq))) or {}
            info["b2"]["sel"] = b2a
            check("左缘工具条有 4 个工具，默认是「移动」",
                  b2a.get("tools") == ["move", "marquee", "text", "hand"]
                  and b2a.get("tool") == "move",
                  f"tools={b2a.get('tools')} on={b2a.get('tool')}")
            check("点「选框」能切到框选工具",
                  b2a.get("toolAfter") == "marquee", str(b2a.get("toolAfter")))
            check("框选矩形画在 SVG 里，松手后不留残影",
                  int(b2a.get("marquee") or 0) == 1 and int(b2a.get("marqueeAfter") or 0) == 0,
                  f"during={b2a.get('marquee')} after={b2a.get('marqueeAfter')}")
            check("框选 = 相交即选中（与独立算出的集合一致）",
                  bool(b2a.get("sel")) and b2a.get("sel") == b2a.get("exp"),
                  f"box={b2a.get('box')} sel={b2a.get('sel')} exp={b2a.get('exp')}")

            # ---- 框选后的手感：框内左键=继续拖动，框外=重新框选 ----
            armd = loads(js(B2_ARM_JS.replace("__P__", bp).replace("__Q__", bq))) or {}
            info["b2"]["arm"] = armd
            check("框选后举手：出现可拖动区域的虚线框",
                  bool(armd.get("arm1")) and len(armd.get("sel1") or []) >= 2,
                  str({k: armd.get(k) for k in ("arm1", "sel1", "err")})[:150])
            time.sleep(1.8)
            abefore = armd.get("before") or {}
            aafter = {}
            for nm in (bp, bq):
                aafter[nm] = loads(js("JSON.stringify(window.__rwTest.editNode(%s))"
                                      % json.dumps(nm))) or {}
            ad = []
            for nm in (bp, bq):
                q0 = abefore.get(nm) or {}
                q1 = aafter.get(nm) or {}
                ad.append([round(float(q1.get("x") or 0) - float(q0.get("x") or 0), 3),
                           round(float(q1.get("y") or 0) - float(q0.get("y") or 0), 3)])
            a_moved = bool(ad) and abs(ad[0][0]) + abs(ad[0][1]) > 0.5
            a_same = len(ad) == 2 and all(abs(ad[0][i] - ad[1][i]) <= 0.02 for i in (0, 1))
            check("框内空白处按下就能整组拖动（不用先点中房间）",
                  a_moved and a_same, f"d={ad} dtag={armd.get('dtag')!r}")
            # 虚线框必须跟着走：框心与选区屏幕中心的偏差 ≤ 1px（容差给到 1.5 防取整）
            # 注意别写 `d or 99`：偏差正好是 0 时会被当成"没读到"（0 是假值）。
            adx = abs(float(armd["armDx"])) if armd.get("armDx") is not None else 99.0
            ady = abs(float(armd["armDy"])) if armd.get("armDy") is not None else 99.0
            check("拖动中虚线框跟着选区一起走（框心与房间中心重合）",
                  float(armd.get("armMoved") or 0) > 5 and armd.get("armCover") is True
                  and adx <= 1.5 and ady <= 1.5,
                  f"moved={armd.get('armMoved')} dx={armd.get('armDx')} "
                  f"dy={armd.get('armDy')} cover={armd.get('armCover')}")
            for _i in range(6):
                time.sleep(0.3)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("框内拖动也只写一次盘",
                  int(st.get("commits") or 0) == int(armd.get("commits0") or -99) + 1,
                  f"commits {armd.get('commits0')} -> up={armd.get('cUp')} -> "
                  f"now={st.get('commits')}")

            # ---- 批量条按钮不能被画板抢走事件 ----
            bt = loads(js(B2_BTN_JS)) or {}
            info["b2"]["btn"] = bt
            time.sleep(1.8)
            bsel = loads(js("JSON.stringify(window.__rwTest.editState().selection)")) or []
            bys = []
            for nm in bsel[:2]:
                nd = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(nm))) or {}
                bys.append(round(float(nd.get("y") or 0), 3))
            check("点批量条的按钮不会先把选区清掉（事件没穿透到画板）",
                  bt.get("shown") and int(bt.get("afterDown") or 0) == int(bt.get("before") or -1)
                  and len(bsel) >= 2,
                  f"before={bt.get('before')} afterDown={bt.get('afterDown')} sel={len(bsel)}")
            check("「上对齐」真的生效（两间顶边对齐）",
                  len(bys) == 2 and abs(bys[0] - bys[1]) <= 0.02, f"y={bys}")

            # ---- 点框外：举手放下、重新框选 ----
            ao = loads(js(B2_ARM_OUT_JS)) or {}
            info["b2"]["armOut"] = ao
            check("点框外退回框选（虚线框消失、重新开始框选）",
                  ao.get("armDuring") is None and int(ao.get("marqueeDuring") or 0) == 1
                  and ao.get("armAfter") is None,
                  str({k: ao.get(k) for k in ("armDuring", "marqueeDuring", "armAfter", "err")}))

            b2d = loads(js(B2_DRAG_JS.replace("__P__", bp).replace("__Q__", bq)
                            .replace("__DX__", "46").replace("__DY__", "34"))) or {}
            time.sleep(1.8)
            b2b = loads(js(B2_AFTER_JS.replace("__P__", bp).replace("__Q__", bq))) or {}
            info["b2"]["drag"] = {"before": b2d, "after": b2b}
            bef = b2d.get("before") or {}
            aft = b2b.get("after") or {}
            dxy = []
            for nm in (bp, bq):
                p0 = bef.get(nm) or {}
                p1 = aft.get(nm) or {}
                dxy.append([
                    round(float(p1.get("x") or 0) - float(p0.get("x") or 0), 4),
                    round(float(p1.get("y") or 0) - float(p0.get("y") or 0), 4)])
            moved = abs(dxy[0][0]) + abs(dxy[0][1]) > 0.5 if dxy else False
            # 坐标落盘时按 3 位小数取整（r3），所以两间的位移会差在 1e-3 量级 ——
            # 用 0.02 布局单位当容差（约 1 px），仍远小于"没跟着动"的偏差。
            same = len(dxy) == 2 and all(abs(dxy[0][i] - dxy[1][i]) <= 0.02 for i in (0, 1))
            check("批量拖动时整组一起动（组内相对位置不变）",
                  len(dxy) == 2 and moved and same,
                  f"d={dxy} before={bef} after={aft}")
            check("一次拖动只写一次盘（批量不是每间一次）",
                  int(b2b.get("commits") or 0) == int(b2d.get("commits0") or -99) + 1,
                  f"commits {b2d.get('commits0')} -> {b2b.get('commits')}")
            doc = read_doc(code) or {}
            rooms_json = doc.get("rooms") or {}
            both = all(nm in rooms_json and "x" in (rooms_json[nm] or {}) for nm in (bp, bq))
            check("两条新坐标在同一次补丁里（JSON 都有 x/y）", both,
                  str({nm: rooms_json.get(nm) for nm in (bp, bq)})[:160])

            # 批量对齐（对的是选区包围盒的左边，不是画布）
            js("window.__rwTest.editSelectMany(%s,'')" % json.dumps([bp, bq]))
            js("window.__rwTest.editAlign('left')")
            time.sleep(1.8)
            ax = []
            for nm in (bp, bq):
                nd = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(nm))) or {}
                ax.append(round(float(nd.get("x") or 0), 3))
            check("批量左对齐把两间的左边对到同一条线（误差 ≤ 0.02）",
                  len(ax) == 2 and abs(ax[0] - ax[1]) <= 0.02, f"x={ax}")

            # ---- 保存 ----
            js("window.__rwTest.editSave()")
            time.sleep(1.2)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("保存后没有待写增量（dirty=false）", not st.get("dirty"), str(st.get("dirty")))
            grab(os.path.join(SHOTS, "edit_p2.bmp"))

            # ---- 退出 → 普通地图少画一间 ----
            js("window.__rwTest.editExit()")
            wait_until("!document.getElementById('geo-edit')", 12)
            ok = wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
            time.sleep(1.4)
            r1 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
            info["rooms1"] = r1
            check("退出编辑后普通地图真的少画了被勾掉的那间",
                  ok and r1 == r0 - 1, f"before={r0} after={r1}")

            # ---- B2：批量「不显示」→ 普通地图一次少画 N 间 ----
            js("window.__rwTest.editOpen(); true")
            wait_until("!!document.getElementById('geo-edit')", 20)
            wait_until("document.querySelectorAll('#geo-edit-stage .rm[data-room]').length>0", 40)
            time.sleep(0.6)
            vis = loads(js(
                "JSON.stringify([].slice.call(document.querySelectorAll("
                "'#ed-list .ed-row[data-room]')).filter(function(r){"
                "var nm=r.getAttribute('data-room');"
                "return nm.indexOf('GATE_')!==0 && !r.querySelector('.ed-badge.hid');})"
                ".slice(0,2)"
                ".map(function(r){return r.getAttribute('data-room');}))"
            )) or []
            info["b2"]["hide"] = vis
            if len(vis) == 2:
                js("window.__rwTest.editSelectMany(%s,'')" % json.dumps(vis))
                time.sleep(0.2)
                js("window.__rwTest.editBatchHidden(true)")
                time.sleep(1.8)
                doc = read_doc(code) or {}
                recs = doc.get("rooms") or {}
                allhid = all(bool((recs.get(nm) or {}).get("hidden")) for nm in vis)
                check("批量「不显示」把两间一起写进 JSON", allhid,
                      str({nm: recs.get(nm) for nm in vis})[:160])
                js("window.__rwTest.editExit()")
                wait_until("!document.getElementById('geo-edit')", 12)
                wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
                time.sleep(1.4)
                r15 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
                info["rooms1b"] = r15
                check("批量隐藏后普通地图一次少画 2 间",
                      r15 == r0 - 3, f"before={r0} after={r15}")
            else:
                check("批量「不显示」把两间一起写进 JSON", False, f"只找到 {len(vis)} 间可选")

            # ---- 丢掉用户层 → 回到算法排布 ----
            drop = api.editmap_drop(code, "")
            check("能丢掉本机用户层", bool(drop.get("ok")), str(drop)[:120])
            js("window.__rwTest.map(%s)" % json.dumps(code))
            wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>=%d" % r0, 40)
            time.sleep(0.8)
            r2 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
            info["rooms2"] = r2
            check("丢掉之后房间数回到原样", r2 == r0, f"expect={r0} got={r2}")
            check("临时目录里不再有编辑文件", not os.path.exists(file_path(code)),
                  file_path(code))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"worker: {exc!r}")
        finally:
            info["checks"] = checks
            info["errors"] = errors
            try:
                with open(os.path.join(SHOTS, "edit_p2.json"), "w", encoding="utf-8") as fh:
                    json.dump(info, fh, ensure_ascii=False, indent=1)
            except OSError:
                pass
            window.destroy()

    webview.start(worker)

    print("=" * 62)
    bad = 0
    for name, ok, detail in checks:
        print(("  [OK] " if ok else "  [!!] ") + name + (("  <- " + detail) if not ok else ""))
        if not ok:
            bad += 1
    if errors:
        print("--- 脚本错误 ---")
        for e in errors[:8]:
            print("  " + e)
    print("=" * 62)
    print("合计 %d 项，失败 %d 项" % (len(checks), bad))
    return 0 if (checks and bad == 0 and not errors) else 1


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        shutil.rmtree(TMP_EDIT, ignore_errors=True)
    sys.exit(rc)
