"""A-07「不可达房间显示」回归（真实 WebView2，隐藏窗口）。

P2 之后「不可达」的行为从**「换个样式」**变成**「在不在图里」**：

    关 → 这些房间不进布局：SVG 里没有节点、连线也跟着没有，画布按剩下的房间收紧
    开 → 把它们放回布局（按**普通房间**画：不压暗、不加虚线），清单多一个「不可达」标签页

验的是五件事：
    1. 默认关：闭包认出的不可达房间**逐个都不在 SVG 里**；统计与清单留了「另有 N 间未显示」
    2. 点开：逐个都回来了、量得到尺寸、opacity == 1；图例数字对得上；标签页出现
    3. **切开关不动完成度**：`__rwTest.region().pct` 前后逐位相同（改分母是 A-09 的事）
    4. 「图上 N 间」在开与关之间正好差这些房间，不多不少
    5. 换一个「没有不可达」的区域：标签页与图例都不出现

P2 的重排是异步的（debounce 220 ms + 布局 0.6–2.6 s），所以每次切换都用
`#geo-stage[data-vis-seq]` 当发令枪，再等「只剩一版 SVG 且表头不再是正在…」。

用法： .venv/Scripts/python.exe build/check_map_unreach.py
产物： build/_shots/map_unreach_last.json（排查用）
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402
from core.uiload import open_ui  # noqa: E402

TITLE = "RwSaveTool 不可达显示检查"
# White 存档下实测：SB 有 8 间不可达（其中 3 座是门，门不参与隐藏），SK 一间都没有。
GRAY = "SB"
CLEAN = "SK"


def main() -> int:
    api = Api()
    window, _ui = open_ui(TITLE, js_api=api,
                          width=1280, height=900, hidden=True)
    api.attach(window)

    out: dict = {"errors": []}
    results: list[tuple[bool, str, str]] = []

    def js(script, default=None):
        try:
            return window.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{script[:60]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    def check(ok, label, detail=""):
        results.append((bool(ok), label, str(detail)))
        print(("  ✅ " if ok else "  ❌ ") + label + (" — " + str(detail) if detail else ""))

    # 只数当前这一版 SVG（双缓冲期间新旧两份会同时在 DOM 里）
    LAST = "var s=document.querySelectorAll('svg.geo-svg');var g=s[s.length-1];"
    PRESENT = ("(function(names){" + LAST + "if(!g)return null;var o={};"
               "(names||[]).forEach(function(n){o[n]=!!g.querySelector"
               "('.rm[data-room=\"'+n+'\"]');});return JSON.stringify(o);})")
    NODE_N = "(function(){" + LAST + "return g?g.querySelectorAll('.rm[data-room]').length:-1;})()"
    WIDTHS = ("(function(names){" + LAST + "if(!g)return null;var o=[];"
              "(names||[]).forEach(function(n){var e=g.querySelector"
              "('.rm[data-room=\"'+n+'\"]');"
              "o.push(e?Math.round(e.getBoundingClientRect().width):-1);});"
              "return JSON.stringify(o);})")
    OPACITY = ("(function(names){" + LAST + "if(!g)return null;var o=[];"
               "(names||[]).forEach(function(n){var e=g.querySelector"
               "('.rm[data-room=\"'+n+'\"]');"
               "o.push(e?getComputedStyle(e).opacity:'-');});"
               "return JSON.stringify(o);})")

    SEQUENCE = ("(function(){var m=document.querySelector('#geo-meta');"
                "var s=document.querySelector('#geo-stage');"
                "var ss=s?s.querySelectorAll('svg.geo-svg'):[];"
                "return JSON.stringify({t:m?m.textContent:'',svg:ss.length,"
                "seq:s?(+s.getAttribute('data-vis-seq')||0):-1});})()")

    def stat():
        return js("(function(){var e=document.getElementById('map-stat');"
                  "return e?e.textContent:null;})()") or ""

    def stat_total():
        m = re.search(r"图上\s*(\d+)\s*间", stat())
        return int(m.group(1)) if m else -1

    def hint():
        return js("(function(){var e=document.getElementById('mu-hint');"
                  "return e?e.textContent:null;})()") or ""

    def pct_of(code, cat="White"):
        raw = js("(function(){var c=window.__rwTest.campaign(%s);"
                 "if(!c)return null;var r=(c.regions||[]).filter(function(x){"
                 "return String(x.name).toUpperCase()===%s;})[0];"
                 "return r&&r.completion?r.completion.pct:null;})()"
                 % (json.dumps(cat), json.dumps(code.upper())))
        return raw

    def unreach_names(code, cat="White"):
        """闭包认出的不可达房号（去掉门：门永远不参与隐藏，也不算进「图上 N 间」）。"""
        raw = js("(function(code,cat){"
                 "var c=window.__rwTest.campaign(cat)||{},vc={};"
                 "(c.regions||[]).forEach(function(r){"
                 "if((r.roomList||[]).length)vc[String(r.name).toUpperCase()]=1;});"
                 "var r=window.__rwTest.reach(code,cat,null,vc);"
                 "return JSON.stringify({all:(r&&r.unreachableRooms)||[]});})"
                 "(%s,%s)" % (json.dumps(code.upper()), json.dumps(cat)))
        d = loads(raw) or {}
        return [n for n in (d.get("all") or []) if not str(n).upper().startswith("GATE_")]

    def legend():
        return loads(js("(function(){var e=document.getElementById('map-unreach-legend'),"
                        "n=document.getElementById('map-unreach-n');"
                        "if(!e)return null;return JSON.stringify({hidden:!!e.hidden,"
                        "text:(n?n.textContent:'')});})()"))

    def tabs():
        return js("(function(){var o=[];document.querySelectorAll('[data-mu]').forEach("
                  "function(b){o.push(b.getAttribute('data-mu'));});return o.join(',');})()")

    def pressed():
        return js("(function(){var b=document.getElementById('map-unreach');"
                  "return b?b.getAttribute('aria-pressed'):null;})()")

    def vis_seq():
        d = loads(js(SEQUENCE)) or {}
        return d.get("seq", -1), d

    def settle(secs=45):
        """只剩一版 SVG、表头不再是「正在…」、节点数连续两次一致。"""
        last = -1
        for _ in range(int(secs * 2)):
            d = loads(js(SEQUENCE)) or {}
            t = d.get("t") or ""
            n = js(NODE_N) or 0
            if "正在" not in t and n > 0 and (d.get("svg") or 0) == 1 and n == last:
                return n
            last = n
            time.sleep(0.5)
        return last

    def toggle(secs=45):
        """点一下开关，等重排真的跑完。"""
        base, _ = vis_seq()
        js("var b=document.getElementById('map-unreach'); if(b) b.click();")
        for _ in range(24):
            if vis_seq()[0] > base:
                break
            time.sleep(0.25)
        return settle(secs)

    def open_map(code):
        js("window.__rwTest.map(%s);" % json.dumps(code))
        # 50 次 × 0.4 s = 20 s 在 SB（97 间 / 14 层 / 478 边）这种最大区上不够：
        # 冷布局 + 首次 SVG 序列化实测能到 25–35 s，脚本会拿着空舞台继续跑，
        # 后面 4 条断言全变假红（“图上 N 间 = -1”就是这么来的）。给到 45 s。
        for _ in range(110):
            if (js("document.querySelectorAll('.rm[data-room]').length") or 0) > 0:
                return settle()
            time.sleep(0.4)
        return 0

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
            js("window.__rwTest.baselinePin('White');")
            time.sleep(0.6)

            # 先确保开关是关的（会话级内存态，可能被上一轮带过来）
            if (pressed() == "true"):
                toggle()

            names = unreach_names(GRAY)
            out["names"] = names

            # ---------- 默认关 ----------
            rooms0 = open_map(GRAY)
            out["diag"] = {"rooms": rooms0}
            print("   [诊断] %s 图上 .rm =" % GRAY, rooms0, " 闭包不可达 =", len(names))
            present0 = loads(js("%s(%s)" % (PRESENT, json.dumps(names)))) or {}
            st0, tot0, hint0 = stat(), stat_total(), hint()
            lg0, tab0, pr0 = legend(), tabs(), pressed()
            out["default"] = {"unreach": len(names), "present": present0,
                              "stat": st0, "tabs": tab0, "pressed": pr0}
            check(len(names) > 0, "闭包认出不可达房间（门另计）", f"{len(names)} 间：{names[:6]}")
            check(present0 and not any(present0.values()),
                  "默认关：这些房间**逐个都不在 SVG 里**（P2：不进布局，不是 display:none）",
                  f"{sum(1 for v in present0.values() if v)} 间仍在图上")
            check("不可达未显示" in st0, "默认关：统计里交代了「另有 N 间不可达未显示」", st0)
            check("不可达未显示" in hint0, "默认关：清单提示里也留了这笔账", hint0)
            check(bool(lg0 and lg0.get("hidden")), "默认关：右侧图例那一栏不显示", str(lg0))
            check(pr0 in ("false", False), "默认关：按钮未按下", str(pr0))
            check("unreach" not in str(tab0), "默认关：清单里没有「不可达」标签页", str(tab0))

            pct_before = pct_of(GRAY)
            out["pctBefore"] = pct_before

            # ---------- 点开 ----------
            tot1 = toggle()
            present1 = loads(js("%s(%s)" % (PRESENT, json.dumps(names)))) or {}
            w1 = loads(js("%s(%s)" % (WIDTHS, json.dumps(names)))) or []
            op1 = loads(js("%s(%s)" % (OPACITY, json.dumps(names)))) or []
            tot1 = stat_total()
            lg1, tab1, pr1 = legend(), tabs(), pressed()
            out["on"] = {"present": present1, "widths": w1, "opacity": op1,
                         "statTotal": tot1, "legend": lg1, "tabs": tab1, "pressed": pr1}
            check(present1 and all(present1.values()),
                  "点开：逐个都排回图里（重排后的可见集包含它们）",
                  f"{sum(1 for v in present1.values() if not v)} 间缺失")
            check(bool(w1) and all(x > 0 for x in w1),
                  "点开：图上能量到尺寸（真的画出来了）", str(w1))
            check(bool(op1) and all(abs(float(x) - 1) < 0.01 for x in op1),
                  "点开：按普通房间画（不压暗）", str(op1))
            check(tot1 - tot0 == len(names), "「图上 N 间」正好多出这些房间（不多不少）",
                  f"{tot0} → {tot1}，差 {tot1 - tot0}，闭包不可达 {len(names)}")
            check(bool(lg1 and not lg1.get("hidden")), "点开：右侧图例出现不可达那一栏", str(lg1))
            check(str(lg1.get("text")) == str(len(names)),
                  "点开：图例数字 == 图上的间数", f"图例 {lg1.get('text')} / 期望 {len(names)}")
            check(pr1 in ("true", True), "点开：按钮变成按下态", str(pr1))
            check("unreach" in str(tab1), "点开：清单多出「不可达」标签页", str(tab1))

            # ---------- 不动分母 ----------
            pct_after = pct_of(GRAY)
            out["pctAfter"] = pct_after
            check(pct_before == pct_after,
                  "切开关前后完成度百分比逐位不变（A-07 只加显示）",
                  f"{pct_before} → {pct_after}")

            # ---------- 关回去 ----------
            tot2 = toggle()
            present2 = loads(js("%s(%s)" % (PRESENT, json.dumps(names)))) or {}
            tot2 = stat_total()
            lg2, tab2 = legend(), tabs()
            out["off"] = {"present": present2, "statTotal": tot2,
                          "legend": lg2, "tabs": tab2}
            check(present2 and not any(present2.values()),
                  "关回去：又整块从布局里拿掉", f"{sum(1 for v in present2.values() if v)} 间还在")
            check(tot2 == tot0, "关回去：「图上 N 间」回到原值", f"{tot2} / 原 {tot0}")
            check(bool(lg2 and lg2.get("hidden")), "关回去：图例那一栏收起", str(lg2))
            check("unreach" not in str(tab2), "关回去：清单标签页也收起", str(tab2))

            # ---------- 从区域拓扑 / 搜索跳到一间不可达房间 ----------
            # 它此刻不图上；不处理的话点过去会「什么都没发生」
            focus_target = names[0] if names else ""
            base, _ = vis_seq()
            js("window.__rwMapCtx && window.__rwMapCtx.focus(%s);" % json.dumps(focus_target))
            for _ in range(24):
                if vis_seq()[0] > base:
                    break
                time.sleep(0.25)
            settle()
            pr4 = pressed()
            pres4 = loads(js("%s(%s)" % (PRESENT, json.dumps([focus_target])))) or {}
            w4 = loads(js("%s(%s)" % (WIDTHS, json.dumps([focus_target])))) or []
            vbw = js("(function(){var s=document.querySelectorAll('svg.geo-svg');"
                     "var g=s[s.length-1];if(!g)return -1;"
                     "return Math.round(parseFloat(g.getAttribute('viewBox').split(' ')[2]));})()")
            out["focus"] = {"target": focus_target, "pressed": pr4,
                            "present": pres4, "widths": w4, "viewBoxW": vbw}
            check(pr4 in ("true", True),
                  "定位到不可达房间：开关自动打开（否则图上没它）",
                  f"{focus_target} → aria-pressed={pr4}")
            check(pres4.get(focus_target) is True and bool(w4) and (w4[0] > 0),
                  "定位到不可达房间：它已经被排回图上且量得到尺寸",
                  f"present={pres4} widths={w4}")
            check((vbw or 0) > 0, "定位后视口宽度正常（没有缩成一个点）", str(vbw))

            # ---------- 没有不可达的区域 ----------
            if pressed() != "true":
                toggle()
            open_map(CLEAN)
            names3 = unreach_names(CLEAN)
            tab3 = tabs()
            lg3 = legend()
            out["clean"] = {"names": names3, "tabs": tab3, "legend": lg3}
            check(not names3,
                  f"{CLEAN}：这一局没有不可达房间，开关打开也不会藏任何东西", str(len(names3)))
            check("unreach" not in str(tab3),
                  f"{CLEAN}：空栏不出现（宁可不显示，也不给一个空标签）", str(tab3))
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
        finally:
            try:
                with open(os.path.join(SHOTS, "map_unreach_last.json"), "w", encoding="utf-8") as fh:
                    json.dump(out, fh, ensure_ascii=False, indent=1)
            except Exception:  # noqa: BLE001
                pass
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                pass

    import threading
    threading.Thread(target=worker, daemon=True).start()
    webview.start()

    passed = sum(1 for ok, _, _ in results if ok)
    failed = len(results) - passed
    print()
    print(f"合计 {len(results)} 项，失败 {failed} 项")
    for ok, label, detail in results:
        if not ok:
            print(f"  ❌ {label} — {detail}")
    if out["errors"]:
        print("--- 脚本告警 ---")
        for e in out["errors"]:
            print("  " + e)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
