# -*- coding: utf-8 -*-
"""新旧界面对拍：同一存档、同一角色，抓同样的 DOM 文本逐字比对。

这是 P2 唯一有说服力的验收方式 —— 单看新界面"显示正常"不算数，
要看它显示的数字与旧界面**一模一样**。

用法（两次，用 RW_UI_DIR 与 RW_UI_ENTRY 切换）：
    RW_UI_DIR=ui/_legacy python web/test/visual/snapshot.py --out /tmp/old.json
    RW_UI_DIR=ui/dist    python web/test/visual/snapshot.py --out /tmp/new.json
    python web/test/visual/compare.py /tmp/old.json /tmp/new.json

抓取范围刻意限定在"两侧都该有"的部分：
  · #meta-grid 的 10 格
  · .hero-stat 的 5 项
  · #detail-body 每个 section 的标题与 .stat 文本
  · #camplist 全部战役卡文本
超出这个范围（击杀环、区域表…）在 P2 尚未迁移，不参与比对。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, ROOT)

import webview  # noqa: E402

from core import uiload  # noqa: E402
from core.bridge import Api  # noqa: E402

# 抓取脚本：只读结构，不触发任何交互。
SNAP_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  var out = {
    meta: Array.prototype.map.call(
      document.querySelectorAll('#meta-grid .meta-cell'),
      function(e){ return txt(e); }),
    hero: Array.prototype.map.call(
      document.querySelectorAll('.hero-stat'),
      function(e){ return txt(e); }),
    sections: Array.prototype.map.call(
      document.querySelectorAll('#detail-body .section'),
      function(sec){
        var t = sec.querySelector('.section-title span');
        return {
          title: txt(t),
          stats: Array.prototype.map.call(sec.querySelectorAll('.stat'), function(st){ return txt(st); })
        };
      }),
    camps: Array.prototype.map.call(
      document.querySelectorAll('#camplist .camp'),
      function(e){ return txt(e); }),
    tabs: Array.prototype.map.call(
      document.querySelectorAll('#tabs .tab'),
      function(e){ return txt(e); })
  };
  return JSON.stringify(out);
})()
"""

# 统计页单独抓：先切到 stats，再取表格行。
# 分成两段的原因：旧界面的 tab 切换是同步重渲染，新界面要过一个 nextTick，
# 所以中间必须让出一次事件循环（Python 侧 sleep）。
STATS_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  var rows = Array.prototype.map.call(
    document.querySelectorAll('#detail-body tbody tr'),
    function(tr){ return Array.prototype.map.call(tr.children, txt).join(' | '); });
  var foot = Array.prototype.map.call(
    document.querySelectorAll('#detail-body tfoot tr'),
    function(tr){ return Array.prototype.map.call(tr.children, txt).join(' | '); });
  var head = Array.prototype.map.call(
    document.querySelectorAll('#detail-body thead th'),
    function(th){ return txt(th); });
  return JSON.stringify({ head: head, rows: rows, foot: foot });
})()
"""


REGIONS_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  var box = document.querySelector('.ov-box');
  var ov = box ? {
    big: txt(box.querySelector('.ov-big')),
    stats: Array.prototype.map.call(box.querySelectorAll('.ov-stat'), txt),
    hint: txt(box.querySelector('.ov-hint')),
    pick: txt(box.querySelector('#ov-pick')),
    toggle: txt(box.querySelector('#ov-toggle')),
    cells: Array.prototype.map.call(box.querySelectorAll('.ov-cell'), function(c){
      return c.getAttribute('data-map') + '=' + txt(c);
    }),
    full: box.querySelectorAll('.ov-cell.full').length,
    zero: box.querySelectorAll('.ov-cell.zero').length
  } : null;
  var un = document.querySelector('.untouched-box');
  var head = Array.prototype.map.call(
    document.querySelectorAll('#detail-body thead th'), txt);
  var rows = Array.prototype.map.call(
    document.querySelectorAll('#detail-body tbody tr'),
    function(tr){ return Array.prototype.map.call(tr.children, txt).join(' | '); });
  return JSON.stringify({
    sortbar: txt(document.querySelector('.sortbar')),
    ov: ov,
    untouched: un ? { summary: txt(un.querySelector('summary')),
                      chips: Array.prototype.map.call(un.querySelectorAll('.mu-chip'), txt) } : null,
    note: txt(document.querySelector('.format-note')),
    head: head,
    rows: rows
  });
})()
"""


# 交互对拍：排序 + 来源开关。
#
# 为什么要单独抓这一段：静态快照只能证明"默认状态下数字对"。而这两条交互
# 会**改变分母**（点来源 = 该来源退出/加入计算），是新架构里唯一"改完必须重算
# 全表"的路径。旧界面靠显式 renderDetail()，新界面靠 rev 计数器，
# 一旦失效，表现是"按钮亮了但数字没动"——静态快照完全看不出来。
#
# **每一次"点"和"读"都必须分成两次 evaluate_js。**
# 旧界面是同步重渲染（innerHTML 立刻生效），Vue 是异步的（nextTick 之后 DOM 才更新）。
# 写在同一个 IIFE 里"点完立刻读"，新界面读到的是**点击前**的 DOM ——
# 第一版就是这么写的，于是报出一堆假 diff。两次独立调用之间微任务已清空，才是安全的。
INTERACT_BASE_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  return JSON.stringify({
    order: Array.prototype.map.call(
      document.querySelectorAll('#detail-body tbody tr'),
      function(tr){ return txt(tr.children[0]).split(' ')[0]; }).join(','),
    comp: Array.prototype.map.call(
      document.querySelectorAll('#detail-body tbody tr'),
      function(tr){ return txt(tr.children[2]); }).slice(0, 6),
    ovBig: txt(document.querySelector('.ov-big')),
    metaData: (function(){var m=document.querySelectorAll('#meta-grid .meta-cell');
      return m.length>8?txt(m[8]):'';})(),
    ovCells: document.querySelectorAll('.ov-cell').length
  });
})()
"""


OTHER_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  var sl = document.getElementById('kill-topn');
  var body = document.getElementById('detail-body');
  return JSON.stringify({
    kh: txt(document.querySelector('.kh-note')),
    slider: sl ? { max: +sl.max, value: +sl.value } : null,
    now: txt(document.getElementById('kill-topn-now')),
    slices: document.querySelectorAll('#donut .slice').length,
    legend: document.querySelectorAll('#donut-legend .dl-row').length,
    center: txt(document.getElementById('dc-main')),
    legendRows: Array.prototype.map.call(
      document.querySelectorAll('#donut-legend .dl-row'), txt),
    killTable: !!document.querySelector('[data-killtable]'),
    notes: Array.prototype.map.call(
      document.querySelectorAll('#detail-body .format-note'), txt),
    comms: Array.prototype.map.call(document.querySelectorAll('.comm'), txt),
    hasOther: /其他 \d+ 种/.test(body.textContent)
  });
})()
"""


# 地图：结构 + 清单 + 统计。
#
# 这一段是整个 P3 的验收主体：地图的"对不对"不是看截图，而是看
#   · 图上画了几间/几座门/几条边（分母与拓扑）；
#   · 右侧清单的标签计数与条目（口径）；
#   · `#geo-meta` / `#map-stat` 两句人话（它们把口径说给用户听）。
# 这三样任何一处漂了，界面上都不会报错，只会「数字看着怪」。
MAP_JS = r"""
(function(){
  function txt(el){ return (el && el.textContent || '').replace(/\s+/g, ' ').trim(); }
  var st = document.getElementById('geo-stage');
  var svgs = st ? st.querySelectorAll('svg.geo-svg') : [];
  var svg = svgs.length ? svgs[svgs.length - 1] : null;
  var chips = [].slice.call(document.querySelectorAll('#mu-body .mu-chip'));
  var tabs = [].slice.call(document.querySelectorAll('#map-list [data-mu]'));
  var srcs = [].slice.call(document.querySelectorAll('#map-src-bar [data-msrc]'));
  var pal = document.getElementById('geo-pal');
  var mod = document.getElementById('geo-open-mod');
  return JSON.stringify({
    title: (document.getElementById('modal-title') || {}).textContent || '',
    sub: txt(document.getElementById('modal-sub')),
    meta: txt(document.getElementById('geo-meta')),
    stat: txt(document.getElementById('map-stat')),
    pct: txt(document.getElementById('geo-pct')),
    rooms: st ? st.querySelectorAll('.rm[data-room]').length : 0,
    gates: st ? st.querySelectorAll('.rm.gate').length : 0,
    gateFrames: st ? st.querySelectorAll('.rm.gate .gt').length : 0,
    links: svg ? svg.querySelectorAll('.ln').length : 0,
    seen: st ? st.querySelectorAll('.rm.seen').length : 0,
    hasSvg: !!svg,
    hasCanvas: !!document.querySelector('#modal-body canvas'),
    tabs: tabs.map(function(b){ return txt(b); }),
    chips: chips.map(function(b){ return txt(b); }),
    nofile: document.querySelectorAll('#mu-body [data-nofile]').length,
    splits: [].slice.call(document.querySelectorAll('#mu-body .mu-split')).map(txt),
    hint: txt(document.getElementById('mu-hint')),
    srcs: srcs.map(function(b){ return txt(b); }),
    legendUnreach: txt(document.getElementById('map-unreach-n')),
    legendOther: txt(document.getElementById('map-other-n')),
    unreachHidden: (document.getElementById('map-unreach-legend') || {}).hidden,
    otherHidden: (document.getElementById('map-other-legend') || {}).hidden,
    toolOrder: !!(pal && mod && pal.nextElementSibling === mod),
    exportPng: !!document.getElementById('geo-exp-png'),
    exportSvgBtn: !!document.getElementById('geo-exp-svg'),
    gcSubs: [].slice.call(document.querySelectorAll('#gc-bg-subs input[data-sbg]'))
      .map(function(e){ return e.getAttribute('data-sbg'); }),
    marker: !!document.getElementById('map-mark-reset')
  });
})()
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--slug", default="White", help="要点开的角色卡（默认 White）")
    ap.add_argument("--wait", type=float, default=120.0)
    args = ap.parse_args()

    api = Api()
    window, server = uiload.open_ui("snapshot", js_api=api,
                                    width=1400, height=980, x=40, y=30, hidden=True)
    api.attach(window)
    payload: dict = {"root": server.root, "slug": args.slug, "snapshot": None,
                     "error": None}

    def work() -> None:
        def js(code, default=None):
            try:
                return window.evaluate_js(code)
            except Exception:
                return default

        # 等槽位
        for _ in range(120):
            if js("!!document.querySelector('#slot-list .slot')"):
                break
            time.sleep(0.25)
        js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")

        # 等结果区出现
        deadline = time.time() + args.wait
        ok = False
        while time.time() < deadline:
            if js("!!document.querySelector('#result') && !document.querySelector('#result').hidden"):
                ok = True
                break
            time.sleep(0.4)
        if not ok:
            payload["error"] = "结果区没有出现（存档没打开成功）"
            print("RESULT " + json.dumps(payload, ensure_ascii=False), flush=True)
            server.stop()
            window.destroy()
            return

        # 点目标角色（旧界面点完会切回 overview）
        clicked = js(
            "(function(){var b=document.querySelector('#camplist .camp[data-slug=\"%s\"]');"
            "if(!b) return false; b.click(); return true})()" % args.slug)
        payload["clicked"] = bool(clicked)
        time.sleep(0.6)
        # 确保在概览页（旧界面点角色会重置 tab，新界面同）
        js("var t=document.querySelector('#tabs .tab[data-tab=\"overview\"]'); if(t) t.click();")
        time.sleep(0.4)

        # 顺序很重要：先把两个"数据依赖最重"的页面走完，最后再回概览抓 SNAP_JS。
        #
        # 原因：区域数据是 120 次 RPC（约 2.5 MB），而槽位列表在它之前就出现了。
        # 如果点开存档后立刻抓 meta，会读到"区域数据 0 / 232 有分母"这个**瞬时值**
        # （等区域到齐会自己纠正）。两侧抓取时机不同就会得到假的 diff ——
        # 第一版就是这么骗了我一次。改为最后抓，两边都必然是稳定态。

        # 统计页
        js("var t=document.querySelector('#tabs .tab[data-tab=\"stats\"]'); if(t) t.click();")
        time.sleep(0.6)
        raw_stats = js(STATS_JS)
        try:
            payload["stats"] = json.loads(raw_stats) if raw_stats else None
        except Exception:  # noqa: BLE001
            payload["stats"] = None

        # 区域页：整页最大的一块，也是 .ov-cell 的来源
        js("var t=document.querySelector('#tabs .tab[data-tab=\"regions\"]'); if(t) t.click();")
        # 区域数据可能还没到齐（120 次 RPC）：等格子数连续两次读数相同再抓。
        prev, stable, deadline2 = -1, 0, time.time() + 30
        while time.time() < deadline2:
            time.sleep(0.5)
            n = js("document.querySelectorAll('.ov-cell').length") or 0
            if n and n == prev:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            prev = n
        time.sleep(0.4)
        raw_regions = js(REGIONS_JS)
        try:
            payload["regions"] = json.loads(raw_regions) if raw_regions else None
        except Exception:  # noqa: BLE001
            payload["regions"] = None

        # 回概览，抓总快照（此时区域数据一定已到齐）
        js("var t=document.querySelector('#tabs .tab[data-tab=\"overview\"]'); if(t) t.click();")
        time.sleep(0.5)

        raw = js(SNAP_JS)
        try:
            payload["snapshot"] = json.loads(raw) if raw else None
        except Exception as exc:  # noqa: BLE001
            payload["error"] = "快照解析失败: %s" % exc

        # 交互对拍（排序 + 来源开关），最后做：会改 state，做完已自行恢复
        js("var t=document.querySelector('#tabs .tab[data-tab=\"regions\"]'); if(t) t.click();")
        time.sleep(0.6)

        def snap():
            raw = js(INTERACT_BASE_JS)
            try:
                return json.loads(raw) if raw else None
            except Exception:  # noqa: BLE001
                return None

        act = {"base": snap()}
        js("document.querySelector('[data-sort=\"completion\"]').click()")
        time.sleep(0.45)
        act["byCompletionDesc"] = snap()
        js("document.querySelector('[data-sort=\"completion\"]').click()")
        time.sleep(0.45)
        act["byCompletionAsc"] = snap()
        js("document.querySelector('[data-sort=\"code\"]').click()")
        time.sleep(0.45)

        act["chipName"] = js(
            "(function(){var c=document.querySelector('#detail-body tbody tr [data-src]');"
            "return c?c.getAttribute('data-src'):null})()")
        if act["chipName"]:
            js("document.querySelector('#detail-body tbody tr [data-src]').click()")
            time.sleep(1.0)      # 开关会落盘 + 重算全表
            act["afterOff"] = snap()
            js("document.querySelector('#detail-body tbody tr [data-src]').click()")
            time.sleep(1.0)
            act["afterRestore"] = snap()
        payload["interact"] = act
        time.sleep(0.3)

        # 其他页：击杀分布 + 好感度。滑块要单独驱动（原生 input range）
        js("var t=document.querySelector('#tabs .tab[data-tab=\"other\"]'); if(t) t.click();")
        time.sleep(0.7)

        def other():
            raw = js(OTHER_JS)
            try:
                return json.loads(raw) if raw else None
            except Exception:  # noqa: BLE001
                return None

        oth = {"base": other()}
        js("var s=document.getElementById('kill-topn');"
           "if(s){s.value=s.max;s.dispatchEvent(new Event('input',{bubbles:true}));}")
        time.sleep(0.7)
        oth["all"] = other()
        js("var s=document.getElementById('kill-topn');"
           "if(s){s.value=8;s.dispatchEvent(new Event('input',{bubbles:true}));}")
        time.sleep(0.5)
        # 明细表展开
        js("var b=document.querySelector('[data-killtable]'); if(b) b.click();")
        time.sleep(0.5)
        oth["withTable"] = other()
        js("var b=document.querySelector('[data-killtable]'); if(b) b.click();")
        time.sleep(0.3)
        payload["other"] = oth

        # 地图：从区域页的总览格子点进去（真实路径，不走钩子）
        js("var t=document.querySelector('#tabs .tab[data-tab=\"regions\"]'); if(t) t.click();")
        time.sleep(0.8)
        payload["mapOpen"] = js(
            "(function(){var b=document.querySelector('[data-map=\"GW\"]')||document.querySelector('.ov-cell[data-map]')||document.querySelector('[data-map]');"
            "if(!b) return null; var c=b.getAttribute('data-map'); b.click(); return c;})()")
        # 冷算能到十几秒（大区 + 多来源），轮询而不是死等
        for _ in range(120):
            time.sleep(0.5)
            if js("document.querySelectorAll('#geo-stage .rm[data-room]').length > 0"):
                break
        time.sleep(1.2)
        raw_map = js(MAP_JS)
        try:
            payload["map"] = json.loads(raw_map) if raw_map else None
        except Exception:  # noqa: BLE001
            payload["map"] = None
        payload["mapErr"] = js("JSON.stringify(window.__mapErr||[])" )
        js("var b=document.getElementById('modal-close'); if(b) b.click();")
        time.sleep(0.4)

        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        print("RESULT " + json.dumps({
            "out": args.out,
            "sections": len((payload.get("snapshot") or {}).get("sections") or []),
            "camps": len((payload.get("snapshot") or {}).get("camps") or []),
            "error": payload["error"],
            "map": (payload.get("map") or {}).get("rooms"),
        }, ensure_ascii=False), flush=True)

        server.stop()
        window.destroy()

    webview.start(work)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
