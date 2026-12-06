"""区域地图人工编辑器（P2）回归检查（真实 WebView2 窗口）。

用法：
    set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox   (仅本机渲染器沙箱问题时需要)
    .venv/Scripts/python.exe build/check_edit_p2.py

验的是**数据路径**，不是鼠标手感（B4 起也验右栏宽度与画布宽高比）：
    1. 「编辑地图」入口能进能出，编辑器里**所有**房间都在（含被勾掉的）
    2. 布局单位 ↔ SVG 像素的换算自洽（`nodes[].w × scale == rect.hit 的 width`）
    3. 拖动 → 落盘 → 重画：坐标真的进了 JSON，连线/房间数不变
    4. 勾掉一间 = 只写显隐，**编辑器里仍然可见**（可再次勾回来）
    5. 撤销 / 重做把文件改回去
    6. 退出编辑后普通地图**真的少画那一间**（说明 hide 进了装配层，不是 display:none）
    7. 丢掉用户层后回到算法排布
    8. （P3）文本框 / 子区域地名：拖动、自动落位、字号字体、锚房间跟着走
    9. （P3）编辑期间只写草稿；退出时问"保存吗"；选「不保存」后磁盘上一个字节都没变
   10. （P5）人工重标可达：只改显示。标了之后图上直接画出来、带 `.rm.reach`、图例对得上，
       而**完成度百分比一位不变**（这条是整批唯一不能妥协的断言）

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
import zipfile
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

"""B3 探针（分步）：编辑器右栏的「颜色和连线」。

为什么要分四步、每步之间 `sleep`：面板是 Vue 渲染的，`input`/`dblclick` 派发之后
DOM 要等 nextTick 才更新 —— 在同一段同步 JS 里读 `.rp-off` 标记，读到的永远是**上一帧**
（踩过：明明改了两项，标记数却是 0，看起来像"改色没生效"）。

四步：
  A. 结构：抽屉默认收起 → 展开后 16 色块 / 6 滑杆 / 背景取色 / 只剩「还原本区配色」；
  B. 改 `c` 与 `sheet` → 两个 CSS 变量当场变、两个「改」标记；
  C. 双击 `sheet` 色块 → 只这一项回自动（变量回默认值、标记剩 1 个，`c` 还在）；
  D. 「还原本区配色」→ 整区清空（`--rg-c` 被移除、标记 0、房间仍有派生 `--rg-cg`）。

变量都从 `#geo-wrap` 读：编辑器是它的子节点，色卡写在 wrap 上再继承进画布 ——
写"编辑器自己的根"会让关掉编辑器后地图页的颜色回到旧值。
"""
B3_STRUCT_JS = """
JSON.stringify((function(){
  var box=document.getElementById('ed-colors');
  var body=document.getElementById('ed-colors-body');
  if(!box||!body) return {err:'no panel'};
  return {open:box.classList.contains('open'),
    items:body.querySelectorAll('#geo-pal-grid .rp-item').length,
    sliders:body.querySelectorAll('#geo-curve input[type=range]').length,
    bgRows:body.querySelectorAll('#geo-bg .gb-row').length,
    presets:[].slice.call(body.querySelectorAll('[data-rgpreset]')).map(function(b){
      return b.textContent.trim();})};
})())
"""

"""B/C/D 共用：读变量 + 「改」标记 + 派生色房间数。"""
B3_READ_JS = """
JSON.stringify((function(){
  var wrap=document.getElementById('geo-wrap');
  var body=document.getElementById('ed-colors-body');
  function gv(k){return getComputedStyle(wrap).getPropertyValue('--rg-'+k).trim();}
  var cg={},n=0;
  [].slice.call(document.querySelectorAll('#geo-edit-stage .rm[data-sub]')).forEach(function(e){
    var v=getComputedStyle(e).getPropertyValue('--rg-cg').trim();
    if(v){cg[v]=1;n++;}
  });
  return {c:gv('c'), sheet:gv('sheet'),
    lit:body?body.querySelectorAll('.rp-off').length:-1, cgRooms:n};
})())
"""

B3_SET_JS = """
JSON.stringify((function(){
  var body=document.getElementById('ed-colors-body');
  function inp(k){return body.querySelector('#geo-pal-grid input[data-rgk="'+k+'"]');}
  function set(el,v){
    el.value=v; v=el.value;
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));
    return v;
  }
  var ci=inp('c'), si=inp('sheet');
  if(!ci||!si) return {err:'no inputs'};
  return {wantC:set(ci,'#3A6B8F'), wantS:set(si,'#5C3A8F')};
})())
"""

B3_DBL_JS = """
JSON.stringify((function(){
  var body=document.getElementById('ed-colors-body');
  var si=body.querySelector('#geo-pal-grid input[data-rgk="sheet"]');
  if(!si) return {err:'no sheet input'};
  si.parentNode.dispatchEvent(new MouseEvent('dblclick',{bubbles:true,cancelable:true}));
  return {ok:true};
})())
"""

B3_RESET_JS = """
JSON.stringify((function(){
  var b=document.getElementById('ed-pal-reset');
  if(!b) return {err:'no reset'};
  b.click();
  return {ok:true};
})())
"""

B3_BG_JS = """
JSON.stringify((function(){
  var svg=document.querySelector('#geo-edit-stage svg.ed-svg');
  if(!svg) return {err:'no svg'};
  svg.__probe=1;
  var rms=[].slice.call(svg.querySelectorAll('.rm[data-sub]'));
  var main=rms.filter(function(e){return (e.getAttribute('data-sub')||'')==='';});
  var sub=rms.filter(function(e){return (e.getAttribute('data-sub')||'')!=='';});
  if(!main.length) return {err:'no main group'};
  function air(e){return getComputedStyle(e).getPropertyValue('--rg-air').trim();}
  function rectOf(){var r=svg.querySelector('.rm rect');return r?r.getAttribute('x')+' '+r.getAttribute('y'):'';}
  var before={air:air(main[0]), sub:sub.length?air(sub[0]):'', rect:rectOf()};
  var bi=document.getElementById('gc-bg');
  if(!bi) return {err:'no bg input'};
  bi.value='#2E7D6B';
  var want=bi.value;
  bi.dispatchEvent(new Event('input',{bubbles:true}));
  bi.dispatchEvent(new Event('change',{bubbles:true}));
  var after={air:air(main[0]), sub:sub.length?air(sub[0]):'', rect:rectOf()};
  var sameSvg=(svg.__probe===1 && document.querySelector('#geo-edit-stage svg')===svg);
  var br=document.getElementById('geo-bg-reset');
  if(br) br.click();
  return {want:want, subN:sub.length, before:before, after:after, sameSvg:sameSvg};
})())
"""

"""P3 探针：读一条文字的状态（id 留空则取列表第一条）。

返回的 `bx/by` 是 `.it-hit` 的**屏幕**左上角 —— 拖动前后比它，才能证明
"画的图形真的挪了"，而不是"数据里的 dx 变了但重画没跟上"。
"""
P3_STATE_JS = """
JSON.stringify((function(){
  var T=window.__rwTest, it=T.editItems();
  var id=__ID__;
  if(!id){ id=((it.list[0]||{}).id||''); }
  var rec={};
  (it.list||[]).forEach(function(x){ if(x.id===id) rec=x; });
  var el=id?document.querySelector('#geo-edit-stage g.it[data-item="'+id+'"]'):null;
  var lb=el?el.querySelector('.it-lb'):null;
  var hit=el?el.querySelector('.it-hit'):null;
  var r=hit?hit.getBoundingClientRect():null;
  var body=document.getElementById('ed-items-body');
  return {n:it.n, dom:document.querySelectorAll('#geo-edit-stage g.it[data-item]').length,
          sel:it.sel, id:id, found:!!el,
          text:lb?lb.textContent:'', fs:lb?lb.getAttribute('font-size'):'',
          bx:r?r.left:null, by:r?r.top:null,
          muted:!!el&&el.classList.contains('is-muted'),
          isSel:!!el&&el.classList.contains('is-sel'),
          dx:('dx' in rec)?rec.dx:null, dy:('dy' in rec)?rec.dy:null,
          anchor:rec.anchor||'', sub:rec.sub||'', size:rec.size,
          kind:rec.kind||'', side:rec.side||'',
          bodyOpen:!!body&&body.offsetParent!==null};
})())
"""

"""P3：一条文字相对它锚房间的屏幕偏移（`dx/dy`）+ 两边的中心/尺寸。

显式偏移的条目在锚房间挪动后 `dx/dy` 必须**不变**（±2px）——
这就是 D3 的"相对样式不变"。
"""
P3_REL_JS = """
JSON.stringify((function(){
  var id=__ID__, room=__ROOM__;
  var g=document.querySelector('#geo-edit-stage g.it[data-item="'+id+'"]');
  var rm=document.querySelector('#geo-edit-stage .rm[data-room="'+room+'"] rect.hit');
  if(!g||!rm) return {err:'missing', g:!!g, rm:!!rm};
  var a=(g.querySelector('.it-hit')||g).getBoundingClientRect();
  var b=rm.getBoundingClientRect();
  var st=window.__rwTest.editState()||{};
  return {dx:a.left-b.left, dy:a.top-b.top, w:a.width, h:a.height,
          cx:(a.left+a.right)/2, cy:(a.top+a.bottom)/2,
          rx:(b.left+b.right)/2, ry:(b.top+b.bottom)/2,
          rw:b.width, rh:b.height, scale:st.scale};
})())
"""

"""P3：用真实鼠标把一条文字拖 80×50 屏幕像素，返回按下点与拖动中的 `transform`。

`transform` 非空 = 拖动期只改 DOM（不回后端），这正是"不每帧重画 300KB"的那条纪律。
"""
P3_DRAG_JS = """
JSON.stringify((function(){
  var id=__ID__;
  var g=document.querySelector('#geo-edit-stage g.it[data-item="'+id+'"]');
  if(!g) return {err:'no el'};
  var h=g.querySelector('.it-hit');
  if(!h) return {err:'no hit'};
  var r=h.getBoundingClientRect();
  var cx=r.left+r.width/2, cy=r.top+r.height/2;
  function fire(t,tg,x,y){
    tg.dispatchEvent(new MouseEvent(t,{bubbles:true,cancelable:true,button:0,
      buttons:(t==='mouseup'?0:1),clientX:x,clientY:y}));
  }
  fire('mousedown',h,cx,cy);
  fire('mousemove',window,cx+40,cy+25);
  fire('mousemove',window,cx+80,cy+50);
  var tf=g.getAttribute('transform')||'';
  fire('mouseup',window,cx+80,cy+50);
  return {x:cx, y:cy, tf:tf};
})())
"""

"""P3：双击一条文字（`onDblClick` 是 async，读焦点要等一帧，脚本自己 sleep）。"""
P3_DBL_JS = """
JSON.stringify((function(){
  var id=__ID__;
  var g=document.querySelector('#geo-edit-stage g.it[data-item="'+id+'"]');
  if(!g) return {err:'no el'};
  g.querySelector('.it-hit').dispatchEvent(
    new MouseEvent('dblclick',{bubbles:true,cancelable:true,button:0}));
  return {ok:true};
})())
"""

"""P3：某个子区域名在图上出现几次（人工地名 `g.it` vs 算法地名 `.an-lb`）。"""
P3_SUB_JS = """
JSON.stringify((function(){
  var sub=__SUB__;
  var its=[].slice.call(document.querySelectorAll('#geo-edit-stage g.it[data-sub]'));
  var n=its.filter(function(e){return e.getAttribute('data-sub')===sub;}).length;
  var a=[].slice.call(document.querySelectorAll('#geo-edit-stage .an-lb'));
  var m=a.filter(function(e){return e.textContent===sub;}).length;
  return {it:n, anno:m, annos:a.length};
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

from core import paths  # noqa: E402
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
    """正式的用户层文件（`<CODE>.json`）。P3 起编辑期间它**不会变**。"""
    try:
        with open(file_path(code), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def read_draft(code: str) -> dict | None:
    """草稿文件（`<CODE>.draft.json`）：编辑期间的改动全在这里。"""
    try:
        with open(file_path(code).replace(".json", ".draft.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def read_patch(code: str) -> dict:
    """编辑期间的"当前改动"：草稿里的补丁（rooms / items / reach / grid）。"""
    d = read_draft(code) or {}
    p = d.get("patch") or {}
    return {"rooms": p.get("rooms") or {}, "items": p.get("items") or {},
            "reach": p.get("reach") or {}, "grid": p.get("grid")}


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
            # 先把两侧宽度复位成"自适应"：那两条断言验的是**默认值**，
            # 上一轮拖到 240 之后被记住，会让「默认落区间」变成在测用户设置。
            try:
                api.save_config({"ui": {"mapSideW": None, "editSideW": None}})
            except Exception:              # noqa: BLE001
                pass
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
            info["sideAtOpen"] = js(
                "(function(){var s=document.querySelector('.ed-side');"
                "return s?(s.style.width||'(auto)'):'(none)';})()")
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
            #
            # ⚠️ 量之前先双击分隔条复原：`editSideW` 会被上一次运行记住（下面那条拖动断言
            #    写的是夹紧后的下界 240），而脚本开头 `save_config(..., null)` 只清磁盘、
            #    清不了**这次进程里**已经加载的配置（前端 store 在开窗时就读了）。
            #    不复原的话，这条会量到上一轮的 240 而假红（实测踩到）。
            js("(function(){var h=document.getElementById('ed-split');"
               "if(h) h.dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));return true;})()")
            time.sleep(0.5)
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
                "sideW:Math.round(s.width), sideInline:sd.style.width||'',"
                "sideLeft:Math.round(s.left),"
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
            # ---- B4：右栏宽度（自适应 → 拖 → 双击复原）+ 画布不露边 ----
            # 原来这条写死 `== 288`。宽度改成"自适应 + 可拖"之后，那个数字本身就是错的判据；
            # 改成四条：默认落区间 / 拖宽跟手 / 双击复原 / 画布宽高比跟着舞台走。
            sw0 = int(geo.get("sideW") or 0)
            check("右栏默认宽度落在 [280, 380] 且不压住舞台",
                  280 <= sw0 <= 380 and
                  int(geo.get("sideLeft") or 0) >= int(geo.get("stageRight") or 0) - 1,
                  f"sideW={sw0} sideLeft={geo.get('sideLeft')} "
                  f"stageRight={geo.get('stageRight')}")

            def side_now():
                return loads(js(
                    "JSON.stringify((function(){"
                    "var s=document.querySelector('.ed-side');"
                    "var st=document.getElementById('geo-edit-stage');"
                    "var svg=st&&st.querySelector('svg.ed-svg');"
                    "if(!s||!st) return {err:'no side'};"
                    "var vb=svg?svg.getAttribute('viewBox').split(' ').map(Number):null;"
                    "return {w:Math.round(s.getBoundingClientRect().width),"
                    "stageW:Math.round(st.getBoundingClientRect().width),"
                    "stageH:Math.round(st.getBoundingClientRect().height),"
                    "vb:vb?[vb[2],vb[3]]:null};})())")) or {}

            # 拖动分隔条：pointerdown → pointermove → pointerup（组件用的就是 pointer 事件）
            js(
                "(function(){var h=document.getElementById('ed-split');"
                "if(!h) return false;"
                "var r=h.getBoundingClientRect();"
                "var x=r.left+2, y=r.top+r.height/2;"
                "h.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,cancelable:true,"
                "button:0,buttons:1,clientX:x,clientY:y,pointerId:1,pointerType:'mouse'}));"
                "window.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,"
                "buttons:1,clientX:x-60,clientY:y,pointerId:1}));"
                "window.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,"
                "button:0,clientX:x-60,clientY:y,pointerId:1}));"
                "return true;})()")
            time.sleep(0.5)
            sw1 = side_now()
            cfgW = (paths.load_config().get("ui") or {}).get("editSideW")
            check("拖分隔条 60px → 右栏宽 +60（±3）并写进 config.ui.editSideW",
                  abs(int(sw1.get("w") or 0) - (sw0 + 60)) <= 3 and cfgW is not None,
                  f"w {sw0} → {sw1.get('w')} cfg={cfgW}")

            # 画布不能露边：viewBox 宽高比要跟舞台宽高比一致（差 ≤ 2%）
            def aspect_ok(d):
                v = d.get("vb") or [1, 1]
                if not d.get("stageW") or not d.get("stageH"):
                    return False
                a1 = float(v[0]) / float(v[1] or 1)
                a2 = float(d["stageW"]) / float(d["stageH"])
                return abs(a1 - a2) / a2 <= 0.02

            check("拖宽右栏后画布没露边（viewBox 宽高比 ≈ 舞台宽高比）",
                  aspect_ok(sw1), f"{sw1}")

            # 双击分隔条复原（写回 null = 自适应）
            js("(function(){var h=document.getElementById('ed-split');"
               "if(h) h.dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));"
               "return true;})()")
            time.sleep(0.5)
            sw2 = side_now()
            cfgW2 = (paths.load_config().get("ui") or {}).get("editSideW")
            check("双击分隔条复原：宽度回到区间内，配置键清空",
                  280 <= int(sw2.get("w") or 0) <= 380 and cfgW2 in (None, 0, ""),
                  f"w={sw2.get('w')} cfg={cfgW2!r}")
            check("复原后画布宽高比仍然对得上",
                  aspect_ok(sw2), f"{sw2}")
            check("顶栏不横向溢出、编辑器不出现横向滚动条",
                  int(geo.get("topOver") or 0) <= 2 and int(geo.get("hScroll") or 0) <= 2,
                  f"topOver={geo.get('topOver')} hScroll={geo.get('hScroll')}")
            check("房间列表行数 = 房间数，单行高度 ≤ 30（没有撑高/挤压）",
                  int(geo.get("rows") or 0) == r0 and 0 < int(geo.get("rowH") or 0) <= 30,
                  f"rows={geo.get('rows')} rowH={geo.get('rowH')}")

            # ---- B3：「颜色和连线」搬进编辑器（原 check_map 的配色 / 背景取色 7 条） ----
            # 控件从地图页「设置」迁到这里，**判据不变**：改色要落到 CSS 变量、要能还原、
            # 改背景色不许重新取图也不许动布局。所以这些条目跟着控件搬过来，不是删掉。
            colOpen0 = js("(function(){var b=document.getElementById('ed-colors');"
                          "return !!(b&&b.classList.contains('open'));})()") is True
            js("window.__rwTest.editColors(true)")
            time.sleep(0.4)
            colSt = loads(js(B3_STRUCT_JS)) or {}
            info["colors"] = {"struct": colSt}
            check("「颜色和连线」默认收起，展开后 16 色块 + 6 滑杆 + 背景取色都在",
                  colOpen0 is False and colSt.get("open") is True and
                  int(colSt.get("items") or 0) == 16 and
                  int(colSt.get("sliders") or 0) == 6 and
                  int(colSt.get("bgRows") or 0) >= 1 and
                  colSt.get("presets") == ["还原本区配色"],
                  "默认收起=%s %s" % (colOpen0, str(colSt)[:150]))

            setv = loads(js(B3_SET_JS)) or {}
            time.sleep(0.4)
            setd = loads(js(B3_READ_JS)) or {}
            info["colors"]["set"] = setd
            wantC = setv.get("wantC") or ""
            wantS = setv.get("wantS") or ""
            check("改色当场落到 CSS 变量（`--rg-c` / `--rg-sheet`），且被标成「改」",
                  bool(wantC) and wantC.lower() != "#000000" and
                  (setd.get("c") or "").upper() == wantC.upper() and
                  (setd.get("sheet") or "").upper() == wantS.upper() and
                  int(setd.get("lit") if setd.get("lit") is not None else -1) == 2,
                  "c=%r/%r sheet=%r/%r lit=%s" % (wantC, setd.get("c"),
                                                  wantS, setd.get("sheet"),
                                                  setd.get("lit")))

            js(B3_DBL_JS)
            time.sleep(0.4)
            dbl = loads(js(B3_READ_JS)) or {}
            info["colors"]["dbl"] = dbl
            check("双击色块只恢复这一项（sheet 回自动、c 仍是自定义）",
                  (dbl.get("sheet") or "").upper() != wantS.upper() and
                  (dbl.get("c") or "").upper() == wantC.upper() and
                  int(dbl.get("lit") if dbl.get("lit") is not None else -1) == 1,
                  "sheet=%r c=%r lit=%s" % (dbl.get("sheet"), dbl.get("c"), dbl.get("lit")))

            js(B3_RESET_JS)
            time.sleep(0.4)
            rst = loads(js(B3_READ_JS)) or {}
            info["colors"]["reset"] = rst
            check("「还原本区配色」清掉整区自定义（`--rg-c` 被移除）",
                  not (rst.get("c") or "") and
                  int(rst.get("lit") if rst.get("lit") is not None else -1) == 0,
                  "c=%r lit=%s" % (rst.get("c"), rst.get("lit")))
            check("房间仍有按子区域派生的 `--rg-cg`（没被固定色抹平）",
                  int(rst.get("cgRooms") or 0) > 0, str(rst.get("cgRooms")))

            bg = loads(js(B3_BG_JS)) or {}
            info["colors"]["bg"] = bg
            bgB = bg.get("before") or {}
            bgA = bg.get("after") or {}
            check("改背景色当场生效（房间底色变了）",
                  (bgA.get("air") or "").upper() == (bg.get("want") or "").upper(),
                  str(bg)[:150])
            check("改背景色不重新取图（编辑器里 <svg> 还是同一份）",
                  bg.get("sameSvg") is True, str(bg.get("err") or ""))
            check("改背景色不改布局（首间房 rect 坐标不动）",
                  bgB.get("rect") == bgA.get("rect"),
                  "%s → %s" % (bgB.get("rect"), bgA.get("rect")))
            check("改背景色不影响别的分组",
                  (bgB.get("sub") or "") == (bgA.get("sub") or ""),
                  "%s → %s" % (bgB.get("sub"), bgA.get("sub")))
            js("window.__rwTest.editColors(false)")
            time.sleep(0.3)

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
            # P3：编辑期间写的是**草稿**，正式文件不动 —— 这里读草稿
            doc = read_patch(code)
            rec = ((doc.get("rooms") or {}).get(a)) or {}
            check("坐标真的写进了草稿 JSON", ("x" in rec and "y" in rec), str(rec))
            info["draft"] = {"file": bool(read_draft(code)), "doc": read_doc(code)}
            check("编辑期间只写草稿，正式编辑文件还没被创建",
                  bool(read_draft(code)) and read_doc(code) is None,
                  str(info["draft"])[:150])
            check("显隐没有被动过（不写多余字段）", "hidden" not in rec, str(rec))
            # 草稿文件也要有身份字段（schema / space / code），否则下次读回来会被当脏数据丢掉；
            # `basedOn.roomSet` 只在**正式**文件里（save 时写），这条断言挪到保存之后。
            dmeta = read_draft(code) or {}
            check("草稿文件里有 schema / space / code 与补丁",
                  int(dmeta.get("schema") or 0) == 1 and dmeta.get("space") == "layout" and
                  dmeta.get("code") == code.upper() and bool(dmeta.get("patch")),
                  str({k: dmeta.get(k) for k in ("schema", "space", "code")}))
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
            doc = read_patch(code)
            hrec = ((doc.get("rooms") or {}).get(b)) or {}
            check("显隐写进草稿 JSON，且不再占坐标字段",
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
            doc = read_patch(code)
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

            # ---- P3：文本框 / 子区域地名 ----
            # 落位公式由 fixture 对拍守着（`dump_item_geom.py` + `item.test.mjs`），
            # 这一段验的是**界面这条路**：真实按钮新建、真实鼠标拖动、重画之后
            # 画出来的东西真的跟着变、数据真的按增量落盘。
            info["p3"] = {}
            p3_state = lambda iid='': loads(js(P3_STATE_JS.replace("__ID__", json.dumps(iid)))) or {}

            def p3_items():
                return loads(js("JSON.stringify(window.__rwTest.editItems())")) or {}

            def p3_by_text(txt):
                for x in (p3_items().get("list") or []):
                    if x.get("text") == txt:
                        return x
                return {}

            def p3_dom():
                return int(js("document.querySelectorAll('#geo-edit-stage g.it[data-item]')"
                              ".length") or 0)

            # 抽屉默认收起，点标题展开（真实点击）
            js("(function(){var b=document.getElementById('ed-items-toggle');"
               "var box=document.getElementById('ed-items');"
               "if(b&&box&&!box.classList.contains('open')) b.click(); return true;})()")
            time.sleep(0.4)
            js("(function(){var b=document.getElementById('ed-item-add-text');"
               "if(b) b.click(); return true;})()")
            wait_until("document.querySelectorAll('#geo-edit-stage g.it[data-item]').length>0", 14)
            time.sleep(1.3)
            it0 = p3_state()
            fid = str(it0.get("id") or "")
            info["p3"]["add"] = it0
            check("「+ 文本框」新建了一条（数据 1 条 / 画布 1 条 / 抽屉展开）",
                  int(it0.get("n") or 0) == 1 and int(it0.get("dom") or 0) == 1 and
                  bool(fid) and it0.get("bodyOpen") is True,
                  str({k: it0.get(k) for k in ("n", "dom", "id", "bodyOpen")})[:170])
            check("新条目是自由文本（无锚房间，带绝对 dx/dy）",
                  not it0.get("anchor") and it0.get("dx") is not None,
                  str({k: it0.get(k) for k in ("anchor", "dx", "dy")}))

            # 真实鼠标拖 80×50 屏幕像素
            dr = loads(js(P3_DRAG_JS.replace("__ID__", json.dumps(fid)))) or {}
            time.sleep(2.3)
            it1 = p3_state(fid)
            info["p3"]["drag"] = {"during": dr, "after": it1}
            dbx = float(it1.get("bx") or 0) - float(it0.get("bx") or 0)
            dby = float(it1.get("by") or 0) - float(it0.get("by") or 0)
            check("拖动期只改 DOM（`<g transform>` 非空，没有每帧重画）",
                  bool(str(dr.get("tf") or "").strip()), repr(dr.get("tf"))[:80])
            check("拖 80×50 屏幕像素 → 重画后位置也挪了这么多（±4px）",
                  abs(dbx - 80) <= 4 and abs(dby - 50) <= 4,
                  f"d=({dbx:.1f},{dby:.1f})")
            mdx = float(it1.get("dx") or 0) - float(it0.get("dx") or 0)
            mdy = float(it1.get("dy") or 0) - float(it0.get("dy") or 0)
            check("拖动写成显式 dx/dy（不再走自动落位）",
                  abs(mdx) > 0.3 and abs(mdy) > 0.3, f"d=({mdx:.2f},{mdy:.2f})")

            # 绑房间：显式偏移的条目在锚房间挪动后，**相对位置**必须不变
            host = bp
            js("window.__rwTest.editItemAdd(%s)" % json.dumps(
                {"kind": "text", "text": "锚定注释", "anchor": host, "side": "top",
                 "dx": 0, "dy": -1.2}))
            time.sleep(2.0)
            itA = p3_by_text("锚定注释")
            aid = str(itA.get("id") or "")
            check("绑房间的条目落盘（anchor + 显式 dx/dy）",
                  bool(aid) and itA.get("anchor") == host and
                  abs(float(itA.get("dy") or 0) + 1.2) < 0.01,
                  str({k: itA.get(k) for k in ("id", "anchor", "dx", "dy")}))
            rel0 = loads(js(P3_REL_JS.replace("__ID__", json.dumps(aid))
                            .replace("__ROOM__", json.dumps(host)))) or {}
            hv = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(host))) or {}
            js("window.__rwTest.editMove(%s, %r, %r)" % (
                json.dumps(host), float(hv.get("x") or 0) + 2.0, float(hv.get("y") or 0) + 1.0))
            time.sleep(2.4)
            rel1 = loads(js(P3_REL_JS.replace("__ID__", json.dumps(aid))
                            .replace("__ROOM__", json.dumps(host)))) or {}
            info["p3"]["rel"] = {"before": rel0, "after": rel1}
            check("锚房间挪 2×1 格 → 文字跟着走（相对位置差 ≤ 2px）",
                  rel0.get("dx") is not None and rel1.get("dx") is not None and
                  abs(float(rel1.get("dx") or 0) - float(rel0.get("dx") or 0)) <= 2 and
                  abs(float(rel1.get("dy") or 0) - float(rel0.get("dy") or 0)) <= 2,
                  "(%s,%s) → (%s,%s)" % (rel0.get("dx"), rel0.get("dy"),
                                         rel1.get("dx"), rel1.get("dy")))

            # 自动落位：没写 dx/dy，落在锚房间附近
            js("window.__rwTest.editItemAdd(%s)" % json.dumps(
                {"kind": "text", "text": "自动落位", "anchor": host, "side": "bottom"}))
            time.sleep(2.0)
            itB = p3_by_text("自动落位")
            bid = str(itB.get("id") or "")
            check("没写 dx/dy 的条目就是自动落位（字段缺省，不是 0）",
                  bool(bid) and itB.get("dx") is None and itB.get("dy") is None,
                  str({k: itB.get(k) for k in ("id", "dx", "dy")}))
            relB = loads(js(P3_REL_JS.replace("__ID__", json.dumps(bid))
                            .replace("__ROOM__", json.dumps(host)))) or {}
            near_room = (abs(float(relB.get("cx") or 0) - float(relB.get("rx") or 0)) <=
                         2.5 * float(relB.get("rw") or 1) + 20 and
                         abs(float(relB.get("cy") or 0) - float(relB.get("ry") or 0)) <=
                         2.5 * float(relB.get("rh") or 1) + 20)
            check("自动落位落在锚房间附近（≤ 2.5 个房间尺寸）", bool(relB.get("dx") is not None) and near_room,
                  f"c=({relB.get('cx')},{relB.get('cy')}) r=({relB.get('rx')},{relB.get('ry')})")

            # 字号：CSS 不许把 `size` 盖回统一值（内嵌样式表里刻意没写 font-size）
            js("window.__rwTest.editItemUpdate(%s, {size: 20})" % json.dumps(aid))
            time.sleep(2.0)
            itS = p3_state(aid)
            check("字号改到 20 → `<text font-size>` 是 20（CSS 没盖回 13）",
                  str(itS.get("fs") or "") in ("20", "20.0"), str(itS.get("fs")))

            # 内置字体（P3）：Rodondo 必须落到 `font-family`，且 SVG 里**内嵌** @font-face ——
            # 导出 PNG 是 canvas 光栅化，页面里的 @font-face 在那条路上不生效。
            js("window.__rwTest.editItemUpdate(%s, {font: 'Rodondo'})" % json.dumps(aid))
            time.sleep(2.0)
            ff = js("(function(){var t=document.querySelector("
                    "'#geo-edit-stage g.it[data-item=\"%s\"] .it-lb');"
                    "return t?(t.getAttribute('font-family')||''):'';})()" % aid) or ""
            check("字体选 Rodondo → `<text font-family>` 是 Rodondo（带 sans-serif 兜底）",
                  str(ff).startswith("Rodondo"), repr(ff))
            role_f = js("(window.__rwTest.editState()||{}).role") or "White"
            sfont = api.regmap_svg(code, role_f, {}, 1400, False, 2, {},
                                   None, None, None, None) or {}
            ssvg = str(sfont.get("svg") or "")
            check("用了内置字体的图会内嵌 @font-face（导出 PNG 才不掉字体）",
                  "@font-face" in ssvg and 'font-family="Rodondo, sans-serif"' in ssvg,
                  f"face={'@font-face' in ssvg} len={len(ssvg)}")

            # 双击 → 右栏「文字」输入框拿到焦点
            js(P3_DBL_JS.replace("__ID__", json.dumps(aid)))
            time.sleep(0.6)
            focus = js("(function(){var a=document.activeElement;"
                       "return a?(a.id||a.tagName):'';})()") or ""
            check("双击画布上的文字 → 右栏「文字」输入框拿到焦点",
                  focus == "ed-item-text", str(focus))

            # 空文字：数据留着，但不画（免得图上出现一个看不见的命中区）
            p3_n0, p3_dom0 = int(p3_items().get("n") or 0), p3_dom()
            js("window.__rwTest.editItemAdd(%s)" % json.dumps(
                {"kind": "text", "text": "   ", "anchor": host}))
            time.sleep(2.0)
            p3_n1, p3_dom1 = int(p3_items().get("n") or 0), p3_dom()
            check("空文字的条目存在但不画（数据 +1、画布 +0）",
                  p3_n1 == p3_n0 + 1 and p3_dom1 == p3_dom0,
                  f"n {p3_n0}→{p3_n1} dom {p3_dom0}→{p3_dom1}")

            # 锚房间被勾掉：编辑器里文字**还在但跟着淡**（要能点回来）；
            # 普通地图（不带 editShowAll）里锚房间不进布局，文字才**真的不画**。
            js("window.__rwTest.editToggle(%s)" % json.dumps(host))
            time.sleep(2.6)
            stH = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            itH = p3_state(aid)
            check("锚房间被勾掉 → 编辑器里文字还在、但淡出（能点回来）",
                  int(stH.get("hidden") or 0) >= 1 and itH.get("found") is True and
                  itH.get("muted") is True,
                  f"hiddenRooms={stH.get('hidden')} found={itH.get('found')} "
                  f"muted={itH.get('muted')}")
            role0 = js("(window.__rwTest.editState()||{}).role") or "White"
            plain = api.regmap_svg(code, role0, {}, 1400, False, 2, {},
                                   None, None, None, None) or {}
            info["p3"]["plain"] = {"items": plain.get("items"),
                                   "hidden": plain.get("itemsHidden"),
                                   "has": ('data-item="%s"' % aid) in str(plain.get("svg") or "")}
            check("普通地图里锚房间不在布局 → 文字不画（itemsHidden 计数、SVG 里没有它）",
                  int(plain.get("itemsHidden") or 0) >= 1 and
                  ('data-item="%s"' % aid) not in str(plain.get("svg") or ""),
                  str(info["p3"]["plain"])[:160])
            js("window.__rwTest.editToggle(%s)" % json.dumps(host))
            time.sleep(2.6)
            itBack = p3_state(aid)
            check("勾回来 → 文字恢复正常（不需要重新放）",
                  itBack.get("found") is True and itBack.get("muted") is False,
                  f"found={itBack.get('found')} muted={itBack.get('muted')}")

            # 子区域地名：人工的顶掉算法的（该区没有自动地名时这条自动成立，detail 说明）
            subs = (loads(js("JSON.stringify(window.__rwTest.editState())")) or {}).get("subs") or []
            sub0 = str((subs or [""])[0])
            sub_before = loads(js(P3_SUB_JS.replace("__SUB__", json.dumps(sub0)))) or {}
            if subs:
                js("window.__rwTest.editItemAdd(%s)" % json.dumps(
                    {"kind": "subLabel", "sub": sub0, "text": sub0,
                     "anchor": host, "side": "top"}))
                time.sleep(2.2)
            sub_after = loads(js(P3_SUB_JS.replace("__SUB__", json.dumps(sub0)))) or {}
            info["p3"]["sub"] = {"sub": sub0, "before": sub_before, "after": sub_after}
            if not subs:
                check("人工地名顶掉算法地名（此区没有子区域数据，跳过）", True,
                      "subs=[]")
            else:
                check("人工地名顶掉同名的算法地名（人工 1 条、算法 0 条）",
                      int(sub_after.get("it") or 0) == 1 and
                      (int(sub_before.get("anno") or 0) == 0 or
                       int(sub_after.get("anno") or 0) == 0),
                      f"sub={sub0} before={sub_before} after={sub_after}")

            # 删除（非随包层）
            js("window.__rwTest.editItemDel(%s)" % json.dumps(bid))
            time.sleep(2.0)
            ids_after = [x.get("id") for x in (p3_items().get("list") or [])]
            check("删除一条 → 数据里没有它，画布上也少一条",
                  bid not in ids_after and p3_dom() < p3_dom1,
                  f"ids={ids_after} dom={p3_dom()}")

            # ---- Ctrl+Z / Ctrl+Y（真实键盘事件走 onKey）----
            nd0 = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            js("window.__rwTest.editMove(%s, %r, %r)" % (
                json.dumps(a), float(nd0.get("x") or 0) + 2.0,
                float(nd0.get("y") or 0) + 1.0))
            time.sleep(1.9)
            nd1 = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            js("document.body.dispatchEvent(new KeyboardEvent('keydown',"
               "{key:'z',ctrlKey:true,bubbles:true})); true")
            time.sleep(2.2)
            nd2 = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            js("document.body.dispatchEvent(new KeyboardEvent('keydown',"
               "{key:'y',ctrlKey:true,bubbles:true})); true")
            time.sleep(2.2)
            nd3 = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            info["undo"] = {"n0": nd0, "n1": nd1, "n2": nd2, "n3": nd3}
            moved = abs(float(nd1.get("x") or 0) - float(nd0.get("x") or 0)) > 0.5
            check("Ctrl+Z 撤销一步（那一间回到移动之前）",
                  moved and abs(float(nd2.get("x") or 0) -
                                float(nd0.get("x") or 0)) <= 0.02,
                  "x %s → %s → %s" % (nd0.get("x"), nd1.get("x"), nd2.get("x")))
            check("Ctrl+Y 重做一步（又回到撤销之前）",
                  abs(float(nd3.get("x") or 0) - float(nd1.get("x") or 0)) <= 0.02,
                  "x %s → %s" % (nd1.get("x"), nd3.get("x")))

            # ---- 保存 ----
            js("window.__rwTest.editSave()")
            time.sleep(1.2)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("保存后没有待写增量（dirty=false）", not st.get("dirty"), str(st.get("dirty")))
            # P3：落盘的 items 必须还是**数组**（与随包层同一格式），且增量只含本机改过的条目
            docp = read_doc(code) or {}
            its = docp.get("items")
            one = None
            if isinstance(its, list):
                one = next((x for x in its if isinstance(x, dict) and x.get("id") == aid), None)
            info["p3"]["doc"] = {"type": type(its).__name__, "n": len(its or []), "one": one}
            check("编辑文件里 items 是数组（与随包层同一格式）",
                  isinstance(its, list), f"{type(its).__name__} {str(its)[:80]}")
            check("正式文件里有 schema / space / code / basedOn.roomSet",
                  isinstance(docp, dict) and int(docp.get("schema") or 0) == 1 and
                  docp.get("space") == "layout" and docp.get("code") == code.upper() and
                  bool((docp.get("basedOn") or {}).get("roomSet")),
                  str({k: docp.get(k) for k in ("schema", "space", "code")}))
            check("落盘的条目带 anchor + 数字 dx/dy",
                  bool(one) and one.get("anchor") == host and
                  isinstance(one.get("dx"), (int, float)) and
                  isinstance(one.get("dy"), (int, float)),
                  str(one)[:170])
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
                doc = read_patch(code)
                recs = doc.get("rooms") or {}
                allhid = all(bool((recs.get(nm) or {}).get("hidden")) for nm in vis)
                check("批量「不显示」把两间一起写进草稿", allhid,
                      str({nm: recs.get(nm) for nm in vis})[:160])
                js("window.__rwTest.editExit('save')")
                wait_until("!document.getElementById('geo-edit')", 12)
                wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
                time.sleep(1.4)
                r15 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
                info["rooms1b"] = r15
                check("批量隐藏后普通地图一次少画 2 间",
                      r15 == r0 - 3, f"before={r0} after={r15}")
            else:
                check("批量「不显示」把两间一起写进 JSON", False, f"只找到 {len(vis)} 间可选")

            # ---- P5：人工重标可达（**只改显示，不改分母**）----
            # 这一批最容易做错的地方不是写盘，是"标了之后百分比跟着变"。
            # 所以除了数据路径，还要逐位比对完成度（`region().pct`）。
            #
            # 挑房间的顺序：本区结构性孤岛 → 本区"这一局走不到" → 换一个有不可达房间的区。
            # ⚠️ 两个坑都踩过：① `reach()` 不传角色就没有种子，闭包会算成"全都可达"，
            #   整段静默跳过；② 当前打开的小区（LH 19 间）本来就全探索过，没有可标的房间。
            role0 = (loads(js("JSON.stringify(window.__rwTest.mapReach())")) or {}).get("role") or ""
            rsets = loads(js("JSON.stringify(window.__rwTest.roomSets(%s))"
                             % json.dumps(code))) or {}
            structs = [k for k in (rsets.get("structural") or {})
                       if not k.startswith("GATE_")]
            if not structs:
                rj = loads(js("JSON.stringify(window.__rwTest.reach(%s, %s))"
                              % (json.dumps(code), json.dumps(role0)))) or {}
                structs = [k for k in (rj.get("unreachableRooms") or [])
                           if not k.startswith("GATE_")]
            rcode = code
            if not structs:
                for alt in ("SB", "GW", "CC", "SU", "HI", "DS", "MS", "LF"):
                    if alt == code:
                        continue
                    rj = loads(js("JSON.stringify(window.__rwTest.reach(%s, %s))"
                                  % (json.dumps(alt), json.dumps(role0)))) or {}
                    if rj.get("missing"):
                        continue
                    rooms = [k for k in (rj.get("unreachableRooms") or [])
                             if not k.startswith("GATE_")]
                    if rooms:
                        structs, rcode = rooms, alt
                        break
            info["p5"] = {"region": rcode, "candidates": structs[:8]}
            if structs and rcode != code:
                js("window.__rwTest.map(%s)" % json.dumps(rcode))
                wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
                time.sleep(1.6)
            if structs:
                js("window.__rwTest.editOpen(); true")
                wait_until("!!document.getElementById('geo-edit')", 20)
                wait_until("document.querySelectorAll('#geo-edit-stage .rm[data-room]').length>0", 40)
                time.sleep(0.8)
                # 只挑**画得出来**的房间：`regmap_map` 的节点表就是"能布局的那些"，
                # 没有地形文件的房号（`SB_E05TE` 这种）图上永远没有 `<g>`，
                # 标了也验不出任何东西（第一版就挑中了它，两条断言假红）。
                structs = [k for k in structs
                           if js("!!window.__rwTest.editNode(%s)" % json.dumps(k))]
                info["p5"]["drawable"] = structs[:8]
            if structs:
                tgt = structs[0]
                info["p5"]["target"] = tgt
                pct0 = (loads(js("JSON.stringify(window.__rwTest.region(%s))"
                                 % json.dumps(rcode))) or {}).get("pct")

                js("window.__rwTest.editReach(%s, true)" % json.dumps(tgt))
                time.sleep(1.6)
                rch = loads(js("JSON.stringify(window.__rwTest.editReachState())")) or {}
                patch0 = read_patch(rcode).get("reach") or {}
                check("标可达立刻进草稿（`{房号: true}`，不落正式文件）",
                      bool(patch0.get(tgt)) and tgt in (rch.get("user") or []),
                      f"patch={patch0} user={rch.get('user')}")
                check("清单行上的「可」变成已标状态",
                      int(rch.get("els") or 0) >= 1, f"on={rch.get('els')}")

                # 再点一次 = 取消（同一个按钮两个方向，不留"只能标不能撤"的坑）
                js("window.__rwTest.editReach(%s, false)" % json.dumps(tgt))
                time.sleep(1.4)
                rch2 = loads(js("JSON.stringify(window.__rwTest.editReachState())")) or {}
                check("再点一次取消标记（本机用户层里没有了）",
                      tgt not in (rch2.get("user") or []),
                      str(rch2.get("user"))[:120])

                # 留着给地图页验：再标一次 → 保存 → 退出
                js("window.__rwTest.editReach(%s, true)" % json.dumps(tgt))
                time.sleep(1.4)
                js("window.__rwTest.editSave()")
                time.sleep(1.4)
                docp5 = read_doc(rcode) or {}
                roles5 = docp5.get("roles") or {}
                inrole = [rn for rn, ov in roles5.items()
                          if isinstance(ov, dict) and tgt in (ov.get("reach") or [])]
                info["p5"]["roles"] = {k: (v or {}).get("reach") for k, v in roles5.items()}
                check("reach 按角色写进 `roles.<角色>.reach`（不是区域级）",
                      len(inrole) == 1, str(roles5)[:170])

                js("window.__rwTest.editExit('save')")
                wait_until("!document.getElementById('geo-edit')", 12)
                time.sleep(0.5)
                sel = "#geo-stage .rm[data-room=%s]" % json.dumps(tgt)
                # 退出后地图是**冷布局**（SB 实测 2–3 s），固定 sleep 会读到上一版 SVG
                # （旧图里这间本来是隐藏的，于是断言假红）。所以按"出现"轮询。
                present = wait_until("!!document.querySelector(%s)" % json.dumps(sel), 25)
                time.sleep(0.8)
                mr = loads(js("JSON.stringify(window.__rwTest.mapReach())")) or {}
                info["p5"]["map"] = mr
                check("退出后普通地图直接画出这间（不必开「不可达房间显示」）",
                      bool(present), f"{tgt} 不在图上 · list={str(mr.get('list'))[:80]}")
                check("画出来的这间带人工可达虚线框（`.rm.reach`）",
                      int(mr.get("els") or 0) >= 1, f"els={mr.get('els')}")
                check("图例多出「人工可达」一栏，数字是这一区的标记数",
                      bool(mr.get("legendShown")) and str(mr.get("n")) in str(mr.get("legend")),
                      str(mr.get("legend")))
                pct1 = (loads(js("JSON.stringify(window.__rwTest.region(%s))"
                                 % json.dumps(rcode))) or {}).get("pct")
                check("完成度百分比一位都没变（只改显示，不改分母）",
                      pct0 == pct1, f"{pct0} → {pct1}")

                # 收尾：取消掉，别把这一区的人工可达带进后面的断言
                js("window.__rwTest.editOpen(); true")
                wait_until("!!document.getElementById('geo-edit')", 20)
                time.sleep(0.8)
                js("window.__rwTest.editReach(%s, false)" % json.dumps(tgt))
                time.sleep(1.4)
                js("window.__rwTest.editExit('save')")
                wait_until("!document.getElementById('geo-edit')", 12)
                time.sleep(1.0)
                if rcode != code:
                    # 换过区：切回来再继续（后面 `r2` 比的是原区的房间数）
                    js("window.__rwTest.map(%s)" % json.dumps(code))
                    wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
                    time.sleep(1.4)
                api.editmap_drop(rcode, "")
            else:
                check("这一区有「算法上不可达」的房间可标可达（没有就跳过）", True,
                      "candidates 为空：" + str(list((rsets or {}).keys()))[:100])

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
            check("临时目录里也没有草稿", read_draft(code) is None, file_path(code))

            # ---- P3：退出时问「保存吗」；选「不保存」= 正式文件一个字节不动 ----
            # 这条守的是这一批最核心的诉求：手一抖改乱了精校地图，退出时有一个
            # "什么都别留下"的出口。所以：改一间 → 退出 → 点「不保存」→ 磁盘上什么都没有。
            js("window.__rwTest.editOpen(); true")
            wait_until("!!document.getElementById('geo-edit')", 20)
            wait_until("document.querySelectorAll('#geo-edit-stage .rm[data-room]').length>0", 40)
            time.sleep(0.8)
            nd = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            js("window.__rwTest.editMove(%s, %r, %r)" % (
                json.dumps(a), float(nd.get("x") or 0) + 1.5, float(nd.get("y") or 0) + 0.8))
            time.sleep(1.8)
            has_draft_before = bool(read_draft(code))
            js("window.__rwTest.editExit()")
            time.sleep(0.6)
            cf = loads(js(
                "JSON.stringify((function(){"
                "var e=document.getElementById('confbox');"
                "if(!e) return {err:'no box'};"
                "var sk=e.querySelector('[data-cf=\"skip\"]');"
                "var no=e.querySelector('[data-cf=\"no\"]');"
                "var yes=e.querySelector('[data-cf=\"yes\"]');"
                "return {open:!e.hidden,"
                " title:(document.getElementById('cf-title')||{}).textContent||'',"
                " skip:!!sk&&!sk.hidden, skipText:sk?sk.textContent:'',"
                " yesText:yes?yes.textContent:'', noText:no?no.textContent:''};})())"
            )) or {}
            info["exitAsk"] = cf
            check("退出编辑器会问「保存吗」，且是三个选择（保存 / 不保存 / 继续编辑）",
                  cf.get("open") is True and cf.get("skip") is True and
                  cf.get("yesText") == "保存" and cf.get("skipText") == "不保存" and
                  cf.get("noText") == "继续编辑", str(cf)[:170])
            check("弹窗出现时编辑器还在、草稿也还在（没提前动磁盘）",
                  has_draft_before and
                  js("!!document.getElementById('geo-edit')") is True,
                  f"draft={has_draft_before}")
            js("(function(){var b=document.querySelector('#confbox [data-cf=\"skip\"]');"
               "if(b) b.click(); return true;})()")
            gone = wait_until("!document.getElementById('geo-edit')", 12)
            check("选「不保存」后编辑器关闭", gone is True, str(gone))
            check("选「不保存」后正式文件仍然不存在（这次改动一点没落地）",
                  read_doc(code) is None and read_draft(code) is None,
                  f"doc={read_doc(code)} draft={read_draft(code)}")

            # ---- 地图页右栏也能拖宽（B4 遗留：ref 绑在组件上，拿不到 DOM）----
            knob = loads(js(
                "JSON.stringify((function(){var h=document.getElementById('geo-split');"
                "if(!h) return {err:'no split'};"
                "var cs=getComputedStyle(h,'::after');"
                "return {w:cs.width,h:cs.height,op:cs.opacity,"
                " cur:getComputedStyle(h).cursor,sw:Math.round(h.getBoundingClientRect().width)};})())"
            )) or {}
            check("分隔条有可见把手（2px 竖条 + col-resize，不是全透明看不出能拖）",
                  knob.get("w") == "2px" and knob.get("cur") == "col-resize" and
                  int(knob.get("sw") or 0) >= 6, str(knob)[:150])
            mw = ("(function(){var s=document.querySelector('.map-side');"
                  "return s?Math.round(s.getBoundingClientRect().width):0;})()")
            mw0 = int(js(mw) or 0)
            js("(function(){var h=document.getElementById('geo-split');if(!h) return false;"
               "var r=h.getBoundingClientRect();var x=r.left+2,y=r.top+r.height/2;"
               "h.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,cancelable:true,"
               "button:0,buttons:1,clientX:x,clientY:y,pointerId:1,pointerType:'mouse'}));"
               "window.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,buttons:1,"
               "clientX:x-50,clientY:y,pointerId:1}));"
               "window.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,button:0,"
               "clientX:x-50,clientY:y,pointerId:1}));return true;})()")
            time.sleep(0.6)
            mw1 = int(js(mw) or 0)
            info["mapSide"] = {"before": mw0, "after": mw1}
            check("地图页右栏拖动 50px 后真的变宽（不是只有编辑器能拖）",
                  mw0 > 0 and mw1 >= mw0 + 40, f"{mw0} → {mw1}")
            js("(function(){var h=document.getElementById('geo-split');"
               "if(h) h.dispatchEvent(new MouseEvent('dblclick',{bubbles:true}));return true;})()")
            time.sleep(0.4)
            check("双击复原（地图页），配置键清空",
                  loads(js("JSON.stringify({w:document.querySelector('.map-side').style.width})"))
                  .get("w") in ("", "clamp(280px, 24%, 380px)"),
                  str(js("(document.querySelector('.map-side')||{}).style.width")))

            # ---- P6：导出 / 导入 / 冲突预览 ----
            # 这一批有两条硬约束，都在这段里守：
            #   ① 导出**不含本机路径**（`C:\...` 随 PR 进仓库就是 R-09 那个风险；
            #      `build/check_release_leak.py` 是第二道，这里守第一道）；
            #   ② 导入只写用户层，**绝不碰随包层**（`data/editmaps/` 一个文件都不能多）。
            def wait_file(path, timeout=15.0):
                end = time.time() + timeout
                while time.time() < end:
                    if os.path.isfile(path):
                        return True
                    time.sleep(0.2)
                return False

            io_dir = os.path.join(TMP_EDIT, "io")
            os.makedirs(io_dir, exist_ok=True)
            bundle_dir = os.path.join(ROOT, "data", "editmaps")
            bundle_before = sorted(os.listdir(bundle_dir)) if os.path.isdir(bundle_dir) else []

            js("window.__rwTest.editOpen(); true")
            wait_until("!!document.getElementById('geo-edit')", 20)
            wait_until("document.querySelectorAll('#geo-edit-stage .rm[data-room]').length>0", 40)
            time.sleep(0.8)
            js("(function(){var t=document.getElementById('ed-share-toggle');if(t) t.click();return true;})()")
            time.sleep(0.5)
            check("右栏有「分享与迁移」抽屉，导出两个 + 导入一个按钮都在（人能点到）",
                  js("(function(){var box=document.getElementById('ed-share');"
                     "return !!(box&&box.classList.contains('open')&&"
                     "document.getElementById('ed-export-json')&&"
                     "document.getElementById('ed-export-zip')&&"
                     "document.getElementById('ed-import-open'));})()"))
            nd6 = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            mx = round(float(nd6.get("x") or 0) + 1.7, 3)
            my = round(float(nd6.get("y") or 0) + 0.9, 3)
            js("window.__rwTest.editMove(%s, %r, %r)" % (json.dumps(a), mx, my))
            time.sleep(1.8)
            patch6 = read_patch(code).get("rooms") or {}
            out_json = os.path.join(io_dir, code + ".editmap.json")
            js("window.__rwTest.editExport('json', %s)" % json.dumps(out_json))
            got_json = wait_file(out_json)
            raw6 = ""
            exp = {}
            try:
                with open(out_json, encoding="utf-8") as fh:
                    raw6 = fh.read()
                exp = json.loads(raw6)
            except (OSError, ValueError):
                pass
            info["p6"] = {"export": {"ok": got_json, "bytes": len(raw6), "keys": sorted(exp)}}
            check("导出这一区：文件真的落地，带 kind / code / basedOn.roomSet",
                  got_json and exp.get("kind") == "rw-savetool-editmap" and
                  exp.get("code") == code and
                  len(str((exp.get("basedOn") or {}).get("roomSet") or "")) == 12,
                  f"{got_json} {str(exp)[:110]}")
            rooms6 = exp.get("rooms") or {}
            check("导出内容含**未保存的草稿**（拖过的那间就在里面，坐标一致）",
                  a in rooms6 and
                  round(float((rooms6.get(a) or {}).get("x") or -1), 3) ==
                  round(float((patch6.get(a) or {}).get("x") or -2), 3),
                  f"{a} in={a in rooms6} exp={rooms6.get(a)} patch={patch6.get(a)}")
            check("导出文件里没有本机路径（盘符 / Users / 用户主目录）",
                  ("C:\\" not in raw6) and ("Users" not in raw6) and ("/home/" not in raw6),
                  raw6[:150])
            check("导出不带时间戳（同一内容反复导出字节相同，PR 里好 diff）",
                  "updatedAt" not in raw6 and "exportedAt" not in raw6, raw6[:120])

            # 退出选「不保存」→ 用户层空着，导入前后对比才干净
            js("window.__rwTest.editExit('discard')")
            wait_until("!document.getElementById('geo-edit')", 12)
            time.sleep(1.0)
            check("丢弃草稿后用户层是空的（导入前的前提）",
                  read_doc(code) is None and read_draft(code) is None,
                  f"doc={read_doc(code)} draft={read_draft(code)}")

            js("window.__rwTest.editOpen(); true")
            wait_until("!!document.getElementById('geo-edit')", 20)
            wait_until("document.querySelectorAll('#geo-edit-stage .rm[data-room]').length>0", 40)
            time.sleep(0.8)
            js("window.__rwTest.editImportOpen(%s)" % json.dumps(out_json))
            got_modal = wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            st = loads(js("JSON.stringify(window.__rwTest.editImportStats())")) or {}
            info["p6"]["preview"] = st
            check("导入弹窗出来，四类计数在 DOM 上与预览数据一致",
                  got_modal and st.get("open") is True and
                  st.get("ui", {}).get("new") == st.get("counts", {}).get("new") and
                  st.get("ui", {}).get("override") == st.get("counts", {}).get("override"),
                  str(st)[:170])
            check("这一条判成「新增」（本机用户层里没有），行也画出来了",
                  st.get("counts", {}).get("new") == 1 and int(st.get("rows") or 0) >= 1,
                  str(st)[:170])
            check("同一套房间数据 → 不报指纹漂移", st.get("drift") is False,
                  f"drift={st.get('drift')}")

            js("window.__rwTest.editImportApply()")
            applied = wait_until("!document.getElementById('imp-apply')", 20)
            time.sleep(1.8)
            doc6 = read_doc(code) or {}
            got6 = (doc6.get("rooms") or {}).get(a) or {}
            check("应用后写进用户层，坐标与导出的一模一样（round-trip 不丢精度）",
                  applied and round(float(got6.get("x") or -1), 3) == mx and
                  round(float(got6.get("y") or -1), 3) == my,
                  f"file={got6} expect=({mx},{my})")
            check("导入后编辑器重读了一遍（清单里这间带上「改」标）",
                  int(js("document.querySelectorAll('#ed-list .ed-row.ed').length") or 0) >= 1,
                  str(js("document.querySelectorAll('#ed-list .ed-row.ed').length")))

            js("window.__rwTest.editImportOpen(%s)" % json.dumps(out_json))
            wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            st2 = loads(js("JSON.stringify(window.__rwTest.editImportStats())")) or {}
            check("同一份文件再导一次 → 全判「相同」（不会把房间又标成改过）",
                  st2.get("counts", {}).get("same") == 1 and
                  st2.get("counts", {}).get("new") == 0, str(st2.get("counts")))
            js("window.__rwTest.editImportApply()")
            wait_until("!document.getElementById('imp-apply')", 20)
            time.sleep(1.0)

            # 手搓一份"指纹不同 + 一个孤儿 + 一间真要改"的文件
            orphan = "ZZ_NOT_A_ROOM"
            craft = os.path.join(io_dir, "craft.json")
            with open(craft, "w", encoding="utf-8") as fh:
                json.dump({"kind": "rw-savetool-editmap", "schema": 1, "code": code,
                           "space": "layout", "basedOn": {"roomSet": "deadbeef0000"},
                           "rooms": {orphan: {"x": 1, "y": 1}, b: {"x": 7.5, "y": 8.5}}},
                          fh, ensure_ascii=False)
            js("window.__rwTest.editImportOpen(%s)" % json.dumps(craft))
            wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            st3 = loads(js("JSON.stringify(window.__rwTest.editImportStats())")) or {}
            info["p6"]["drift"] = st3.get("counts")
            check("指纹不同 → 预览标「这份编辑针对另一套房间数据」",
                  st3.get("drift") is True, str(st3)[:120])
            check("本机没有的房号归「孤儿」，另一间归「新增」",
                  st3.get("counts", {}).get("orphan") == 1 and
                  st3.get("counts", {}).get("new") == 1, str(st3.get("counts")))
            js("window.__rwTest.editImportApply()")
            wait_until("!document.getElementById('imp-apply')", 20)
            time.sleep(1.8)
            rooms7 = (read_doc(code) or {}).get("rooms") or {}
            check("默认跳过孤儿：不存在的房号没有写进用户层，该改的那间进去了",
                  orphan not in rooms7 and b in rooms7,
                  f"orphan={orphan in rooms7} b={b in rooms7}")

            # 本机把这间藏了、别人的文件只给坐标 → 导入后必须**真的显示**
            # （`save()` 对同一条是逐字段合并；不显式写 `hidden:false`，隐藏会留下，
            #   而预览写着「不显示 → (x, y)」，等于骗人 —— 这条就是那个坑的护栏）
            cur = read_doc(code) or {}
            cur.setdefault("rooms", {})[b] = {"hidden": True}
            with open(file_path(code), "w", encoding="utf-8") as fh:
                json.dump(cur, fh, ensure_ascii=False, indent=1)
            unhide = os.path.join(io_dir, "unhide.json")
            with open(unhide, "w", encoding="utf-8") as fh:
                json.dump({"kind": "rw-savetool-editmap", "schema": 1, "code": code,
                           "space": "layout", "rooms": {b: {"x": 2.5, "y": 3.25}}}, fh)
            js("window.__rwTest.editImportOpen(%s)" % json.dumps(unhide))
            wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            js("window.__rwTest.editImportApply()")
            wait_until("!document.getElementById('imp-apply')", 20)
            time.sleep(1.8)
            after6 = ((read_doc(code) or {}).get("rooms") or {}).get(b) or {}
            check("本机藏着的房间，导入坐标后显式写 `hidden:false`（预览说显示就真显示）",
                  after6.get("hidden") is False and
                  round(float(after6.get("x") or -1), 3) == 2.5, str(after6))

            out_zip = os.path.join(io_dir, "pack.zip")
            js("window.__rwTest.editExport('zip', %s)" % json.dumps(out_zip))
            got_zip = wait_file(out_zip)
            names_z = []
            try:
                with zipfile.ZipFile(out_zip) as zf:
                    names_z = zf.namelist()
            except (OSError, zipfile.BadZipFile):
                names_z = []
            check("整包导出 = `editmaps/<CODE>.json` + manifest.json",
                  got_zip and ("editmaps/%s.json" % code) in names_z and
                  "manifest.json" in names_z, str(names_z)[:150])
            js("window.__rwTest.editImportOpen(%s)" % json.dumps(out_zip))
            wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            stz = loads(js("JSON.stringify(window.__rwTest.editImportStats())")) or {}
            check("整包导入认得里面的区域（kind=zip、代号对得上、默认勾选）",
                  stz.get("kind") == "zip" and code in (stz.get("codes") or []) and
                  code in (stz.get("picked") or []), str(stz)[:150])
            js("window.__rwTest.editImportClose()")
            time.sleep(0.6)

            # 有草稿时导入会被拒：草稿与导入都是"本机待生效的值"，叠一起分不清谁赢
            nd6b = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(b))) or {}
            js("window.__rwTest.editMove(%s, %r, %r)" % (
                json.dumps(b), float(nd6b.get("x") or 0) + 2.5, float(nd6b.get("y") or 0)))
            time.sleep(1.8)
            before_txt = ""
            try:
                with open(file_path(code), encoding="utf-8") as fh:
                    before_txt = fh.read()
            except OSError:
                before_txt = ""
            js("window.__rwTest.editImportOpen(%s)" % json.dumps(out_json))
            wait_until("!!document.getElementById('imp-apply')", 20)
            time.sleep(0.5)
            st4 = loads(js("JSON.stringify(window.__rwTest.editImportStats())")) or {}
            check("有草稿时预览就先说一句「先保存再导入」", st4.get("warnDraft") is True,
                  str(st4)[:120])
            js("window.__rwTest.editImportApply()")
            time.sleep(1.8)
            after_txt = ""
            try:
                with open(file_path(code), encoding="utf-8") as fh:
                    after_txt = fh.read()
            except OSError:
                after_txt = ""
            check("草稿在时导入**一个字节都没写**（被后端拒了）",
                  before_txt == after_txt and bool(before_txt),
                  f"{len(before_txt)} → {len(after_txt)}")

            # 收尾：丢弃草稿 + 清掉用户层，别把这一区的文件留给后续
            js("window.__rwTest.editExit('discard')")
            wait_until("!document.getElementById('geo-edit')", 12)
            time.sleep(1.0)
            api.editmap_drop(code, "")
            bundle_after = sorted(os.listdir(bundle_dir)) if os.path.isdir(bundle_dir) else []
            check("全程没有碰随包层（`data/editmaps/` 一个文件都没多）",
                  bundle_before == bundle_after, f"{bundle_before} → {bundle_after}")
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
