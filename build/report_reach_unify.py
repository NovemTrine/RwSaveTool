"""P0 · 「旧闭包」与「拓扑图」的差异量化（只读，不写产品代码）。

两张图的差异只有三类，这里把前两类量出来（第三类见文档）：

    1. **结构性孤岛**：拓扑图 `gxBuildData()` 会把 `structural` 剔掉，闭包必须留着分类
       → 节点数差 = 归档房数，边数差 = 触到归档房的边；
    2. **跨区种子**：第 ④ 类只在闭包里补起点，拓扑图没有这个概念。
    3. 已访问语义：`roomSeen`（含手动标记）vs 原始 `roomList` —— 默认无标记时差为 0。

数据来源用前端钩子 `__rwTest.roomSets(code, cat, true)`：它给的是**这张图真正用的那一套**
房间（含变体选择），`nbr` 就是拓扑图建边用的同一份。用后端 `load_region` 会漏掉变体
（GW/Artificer 实测后端 101 间、前端 21 间），结论会失真。

产物： build/_shots/reach_unify.json

用法： .venv/Scripts/python.exe build/report_reach_unify.py
"""

from __future__ import annotations

import json
import os
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402

TITLE = "RwSaveTool 可达性对拍（P0）"

BATCH = r"""(function(cat){
  var T = window.__rwTest;
  var c = T.campaign(cat);
  if (!c) return JSON.stringify({skip: 1});
  var rows = [];
  (c.regions || []).forEach(function (reg) {
    var code = String(reg.name || '').toUpperCase();
    var s = T.roomSets(code, cat, true);
    if (!s || !s.names || !s.names.length) return;

    var names = {}, i;
    for (i = 0; i < s.names.length; i++) names[s.names[i]] = 1;
    var st = s.structural || {};
    var E = 0, EL = 0, EG = 0;
    var seen = {};
    for (i = 0; i < s.names.length; i++) {
      var a = s.names[i], list = (s.nbr || {})[a] || [];
      for (var j = 0; j < list.length; j++) {
        var b = list[j];
        if (b === a || !names[b]) continue;
        var k = a < b ? a + ':' + b : b + ':' + a;
        if (seen[k]) continue;
        seen[k] = 1;
        E++;
        if (st[a] || st[b]) { EL++; if (a.indexOf('GATE_') === 0 || b.indexOf('GATE_') === 0) EG++; }
      }
    }
    /* 第 ④ 类要传「这一档去过哪些区」，否则 hook 里不补跨区种子，数字会比界面偏高 */
    var vcodes = {};
    (c.regions || []).forEach(function (rr) {
      if ((rr.roomList || []).length) vcodes[String(rr.name).toUpperCase()] = 1;
    });
    var r = T.reach(code, cat, null, vcodes);
    var unStruct = 0, unGate = 0, unPast = 0, unOther = 0;
    if (r && r.unreachableRooms) {
      for (var q = 0; q < r.unreachableRooms.length; q++) {
        var k2 = r.unreachableRooms[q];
        if (st[k2]) unStruct++;
        if (k2.indexOf('GATE_') === 0) unGate++;
        else if (/PAST|DREAM|^PV_END/.test(k2)) unPast++;
        else unOther++;
      }
    }
    rows.push({
      code: code, cat: cat,
      variant: s.variant || null,
      rooms: s.names.length, denom: s.denom == null ? s.names.length : s.denom,
      struct: Object.keys(st).length,
      structGate: Object.keys(st).filter(function (k) { return k.indexOf('GATE_') === 0; }).length,
      edges: E, edgesLost: EL, edgesLostGate: EG,
      un: r ? (r.unreachableRooms || []).length : null,
      unStruct: unStruct, unGate: unGate, unPast: unPast, unOther: unOther,
      unList: r ? (r.unreachableRooms || []).slice(0, 60) : null,
      seeds: r ? r.seeds : null,
      crossSeeds: r ? (r.crossSeeds || 0) : null
    });
  });
  return JSON.stringify({rows: rows});
})(%s)"""


def main() -> int:
    # 战役名从历史对拍里取（含模组），比硬编码全
    audit = os.path.join(SHOTS, "reach_audit.json")
    cats = []
    if os.path.isfile(audit):
        with open(audit, encoding="utf-8") as fh:
            ad = json.load(fh)
        cats = sorted({c["cat"] for c in ad.get("cases") or [] if c.get("cat")})
    if not cats:
        cats = ["White", "Artificer", "Saint"]

    api = Api()
    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()
    win = webview.create_window(TITLE, html=html, js_api=api,
                               width=1180, height=860, hidden=True)
    api.attach(win)

    out: dict = {"errors": [], "rows": [], "cats": cats}

    def js(script, default=None):
        try:
            return win.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{script[:60]}: {exc}")
            return default

    def worker():
        time.sleep(2.5)
        try:
            for _ in range(40):
                if js("document.querySelectorAll('#slot-list .slot').length > 0"):
                    break
                time.sleep(0.4)
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(80):
                time.sleep(0.5)
                if js("window.__rwTest.ready() && document.querySelectorAll('#camplist .camp').length > 0"):
                    break
            time.sleep(0.8)
            hit = 0
            for cat in cats:
                raw = js(BATCH % json.dumps(cat))
                try:
                    d = json.loads(raw) if raw else {}
                except Exception:  # noqa: BLE001
                    d = {"err": "bad-json"}
                if d.get("skip") or d.get("err"):
                    continue
                rows = d.get("rows") or []
                out["rows"].extend(rows)
                hit += 1
                print("  %-14s regions=%d" % (cat, len(rows)))
            print("命中战役 %d / %d" % (hit, len(cats)))
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
            print("  !! worker:", exc)
        finally:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    webview.start(worker, gui=None)

    rows = out["rows"]
    with open(os.path.join(SHOTS, "reach_unify.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)

    print("\n" + "=" * 76)
    if not rows:
        print("没取到数据：", out["errors"][:3])
        return 1

    def s(key):
        return sum((r.get(key) or 0) for r in rows)

    diff = [r for r in rows if r["struct"]]
    print("案例 %d 个（区域 × 战役）· 房间 %d · 分母 %d"
          % (len(rows), s("rooms"), s("denom")))
    print("有归档的案例 %d 个：归档房 %d（%.1f%%），边 %d，触到归档房的边 %d（%.1f%%）"
          % (len(diff), s("struct"), 100.0 * s("struct") / max(1, s("rooms")),
             s("edges"), s("edgesLost"), 100.0 * s("edgesLost") / max(1, s("edges"))))
    print("闭包判出的不可达：%d 间，其中归档房 %d 间（换成拓扑图口径会直接消失）"
          % (s("un"), s("unStruct")))
    print("  其中：大门 %d · 剧情/过去世界 %d · 其他 %d"
          % (s("unGate"), s("unPast"), s("unOther")))
    print("跨区补的起点：%d 个（有补的案例 %d 个）"
          % (s("crossSeeds"), sum(1 for r in rows if (r.get("crossSeeds") or 0) > 0)))

    # 「其他」占比高的案例 = 值得人工复核的样本（剧情子世界与门都不是真问题）
    risky = sorted([r for r in rows if (r.get("unOther") or 0) >= 5],
                   key=lambda x: -(x["unOther"]))
    print("\n值得复核的案例（非门、非剧情，却判不可达 >= 5 间）：%d 个" % len(risky))
    for r in risky[:10]:
        print("    %-5s %-14s 不可达 %3d（门 %2d / 剧情 %2d / 其他 %3d）"
              % (r["code"], r["cat"], r["un"], r["unGate"], r["unPast"], r["unOther"]))

    print("\n%-5s %-14s %5s %5s %6s %6s %6s %s"
          % ("区", "战役", "房间", "归档", "边", "失边", "不可达", "变体"))
    for r in sorted(diff, key=lambda x: (-x["struct"], x["code"]))[:14]:
        print("%-5s %-14s %5d %5d %6d %6d %6d %s"
              % (r["code"], r["cat"], r["rooms"], r["struct"], r["edges"],
                 r["edgesLost"], r["un"] or 0, r["variant"] or ""))

    print("\n产物：build/_shots/reach_unify.json")
    return 0 if not out["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
