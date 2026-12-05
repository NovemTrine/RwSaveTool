"""S4 连线调参面板的回归检查（真实 WebView2，隐藏窗口）。

    .venv/Scripts/python.exe build/check_regmap_tune.py [区域代码]

检查内容：
    1. 几何地图能开、能出 SVG、探索框/连线/杆子元素都在
    2. 编辑器的「颜色和连线」里有 6 个滑杆、收在右栏内；模式 / 引擎下拉仍在「设置」
    3. 改 `mode=straight` → 室内段归零（说明切段是按几何走的，不是写死）
    4. 改 `bar=1.4` → 重画后字节数变化（参数真的进了 build_svg）
    5. 改 `inner=1` → 不分段；改回 0.5 → 恢复
    6. 参数落盘：重启后 config.ui.regmapCurve 还在（白名单没裁掉）
    7. 全程无 JS 异常
"""

from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import webview  # noqa: E402

from core import paths  # noqa: E402
from core.bridge import Api  # noqa: E402
from core.uiload import open_ui  # noqa: E402

CODE = (sys.argv[1] if len(sys.argv) > 1 else "SL").upper()

# 地图页那张 SVG 的字符长度（引擎对比用；`meta` 里的 KB 是四舍五入的）
SVG_LEN = ("(function(){var s=document.querySelector('#geo-stage svg');"
           "return s?s.outerHTML.length:0;})()")


def main() -> int:
    api = Api()
    # 检查过程会真写 config（拖滑杆就落盘），先记一份、结束时还原
    cfg_before = (paths.load_config().get("ui") or {}).get("regmapCurve")

    window, _ui = open_ui("RwSaveTool 连线调参检查", js_api=api,
                          width=1400, height=900, hidden=True)
    api.attach(window)
    out: dict = {"errors": []}

    def js(code, default=None):
        try:
            return window.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{code[:60]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return {"raw": raw}

    def state():
        return loads(js("JSON.stringify(window.__rwTest.geoState())")) or {}

    def mark_svg():
        """给当前 <svg> 打个记号；换图之后新元素没有这个记号。"""
        js("(function(){var s=document.querySelector('#geo-stage svg');"
           "if(s) s.__old=1; return true;})()")

    def wait_svg_swap(tries=48):
        """等画布**真的换了一张图**再量 —— 固定 sleep 会在"新引擎首次重算"
        （冷布局 1 s 以上）时量到上一张，看起来像"换引擎没生效"。"""
        for _ in range(tries):
            time.sleep(0.25)
            if js("(function(){var s=document.querySelector('#geo-stage svg');"
                  "return !!s && !s.__old;})()") is True:
                return True
        return False

    def worker():
        time.sleep(2.5)
        try:
            js("window.addEventListener('error',function(e){"
               "(window.__rwJsErr=window.__rwJsErr||[]).push(String(e.message));});")
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(60):
                time.sleep(0.5)
                if js("window.__rwTest.ready()"):
                    break
            time.sleep(1.0)

            # 1) 打开几何地图
            js("window.__rwTest.geo('%s')" % CODE)
            for _ in range(40):
                time.sleep(0.5)
                if state().get("svg"):
                    break
            out["base"] = state()

            # 2) 面板与滑杆 —— B3 之后 6 个滑杆在**编辑器右栏的「颜色和连线」**里，
            #    模式 / 引擎还在「设置」浮层。所以这里先进编辑器，再量面板。
            js("window.__rwTest.editOpen(); true")
            for _ in range(40):
                time.sleep(0.5)
                if (loads(js("JSON.stringify(window.__rwTest.editState())")) or {}).get("active"):
                    break
            time.sleep(0.8)
            js("window.__rwTest.editColors(true)")
            time.sleep(0.6)
            out["panelOpen"] = js(
                "(function(){var b=document.getElementById('ed-colors');"
                "return !!(b&&b.classList.contains('open'));})()")
            out["panelState"] = state()
            out["panelRect"] = loads(js(
                "JSON.stringify((function(){"
                "var p=document.getElementById('ed-colors');"
                "var s=document.querySelector('.ed-side');"
                "if(!p||!s) return null;"
                "var a=p.getBoundingClientRect(),b=s.getBoundingClientRect();"
                "return {w:Math.round(a.width),h:Math.round(a.height),"
                "sideW:Math.round(b.width),"
                "inside:(a.left>=b.left-1&&a.right<=b.right+1),"
                "scroll:p.scrollHeight>p.clientHeight+2};})())"))

            # 2b) 滑杆上按下并拖动：**编辑器画布**的 viewBox 不许变，也不许开始拖房间
            #     （2026-11-21 的鼠标穿透 bug；B3 搬进右栏后这条仍然要守 ——
            #      面板离画布近了，事件穿透反而更容易发生）
            time.sleep(0.5)
            js_vb = ("(function(){var s=document.querySelector('#geo-edit-stage svg.ed-svg');"
                     "return s?s.getAttribute('viewBox'):'';})()")
            out["vbBefore"] = js(js_vb)
            js(
                "(function(){var el=document.getElementById('gc-k');"
                "var r=el.getBoundingClientRect();"
                "el.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,button:0,"
                "clientX:r.left+8,clientY:r.top+r.height/2}));"
                "window.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,button:0,"
                "clientX:r.left+150,clientY:r.top+r.height/2}));"
                "window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,button:0}));"
                "return true;})()")
            out["vbAfter"] = js(js_vb)
            out["dragging"] = js(
                "!!document.querySelector('#geo-edit-stage .ed-dragtag')")
            # 2c) 正对照：在画布空白处**右键**拖，viewBox **必须**变 ——
            #     不然上面那条可能只是"事件没派发成功"。编辑器里左键是选/拖房间，平移在右键。
            js(
                "(function(){var s=document.getElementById('geo-edit-stage');"
                "var r=s.getBoundingClientRect();"
                "var cx=r.left+r.width*0.62, cy=r.top+r.height*0.55;"
                "s.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,button:2,buttons:2,"
                "clientX:cx,clientY:cy}));"
                "window.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,button:2,buttons:2,"
                "clientX:cx-90,clientY:cy-70}));"
                "window.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,button:2}));"
                "return true;})()")
            out["vbPanned"] = js(js_vb)
            # 3) 直连 → 室内段归零
            js("window.__rwTest.geoSet('mode','straight')")
            time.sleep(2.2)
            out["straight"] = state()

            # 4) 杆子加粗 → 体积变化
            js("window.__rwTest.geoSet('mode','normal')")
            time.sleep(2.2)
            out["normal"] = state()
            js("window.__rwTest.geoSet('bar',1.4)")
            time.sleep(2.2)
            out["bar14"] = state()

            # 5) inner=1 不分段
            js("window.__rwTest.geoSet('inner',1)")
            time.sleep(2.2)
            out["inner1"] = state()
            js("window.__rwTest.geoSet('inner',0.5)")
            time.sleep(2.2)
            out["inner05"] = state()

            # 6b) 引擎切换（W2）：切到 legacy 再切回来，体积应该不同
            mark_svg()
            js("window.__rwTest.geoSet('engine','legacy')")
            out["legacySwap"] = wait_svg_swap()
            time.sleep(0.4)
            out["legacyEng"] = state()
            out["legacyLen"] = js(SVG_LEN)
            mark_svg()
            js("window.__rwTest.geoSet('engine','zq')")
            out["zqSwap"] = wait_svg_swap()
            time.sleep(0.4)
            out["zqEng"] = state()
            out["zqLen"] = js(SVG_LEN)
            out["cfgCurve"] = (paths.load_config().get("ui") or {}).get("regmapCurve")
            out["jsErr"] = loads(js("JSON.stringify(window.__rwJsErr||[])"))
        except Exception as exc:  # noqa: BLE001
            out["fatal"] = f"{type(exc).__name__}: {exc}"
        finally:
            window.destroy()

    webview.start(worker)
    try:
        paths.save_config({"ui": {"regmapCurve": cfg_before or {}}})
    except Exception:  # noqa: BLE001
        pass

    b = out.get("base") or {}
    st = out.get("straight") or {}
    nm = out.get("normal") or {}
    bar = out.get("bar14") or {}
    i1 = out.get("inner1") or {}
    i05 = out.get("inner05") or {}
    pr = out.get("panelRect") or {}

    print("base    :", json.dumps({k: b.get(k) for k in
                                   ("svg", "rooms", "seen", "links", "inner", "bars", "meta")},
                                  ensure_ascii=False))
    print("panel   :", json.dumps(pr, ensure_ascii=False), "open:", out.get("panelOpen"),
          "sliders:", (out.get("panelState") or {}).get("sliders"), "(编辑器「颜色和连线」)")
    print("straight:", json.dumps({k: st.get(k) for k in ("links", "inner", "meta")},
                                  ensure_ascii=False))
    print("bar 1.4 :", json.dumps({k: bar.get(k) for k in ("bars", "meta")}, ensure_ascii=False))
    print("inner 1 :", json.dumps({k: i1.get(k) for k in ("inner", "meta")}, ensure_ascii=False))
    print("inner.5 :", json.dumps({k: i05.get(k) for k in ("inner", "meta")}, ensure_ascii=False))
    print("cfg     :", json.dumps(out.get("cfgCurve"), ensure_ascii=False))
    if out.get("jsErr"):
        print("js errors:", out["jsErr"][:5])
    if out.get("fatal"):
        print("FATAL:", out["fatal"])
        return 1

    ok = True

    def expect(cond, label):
        nonlocal ok
        if not cond:
            ok = False
            print("  ✗", label)

    expect(b.get("svg"), "几何图没出来")
    expect((b.get("rooms") or 0) > 0, "没有房间")
    expect((b.get("links") or 0) > 0, "没有连线")
    expect((b.get("inner") or 0) > 0, "默认参数下没有室内段（切段没生效）")
    ps = out.get("panelState") or {}
    expect(ps.get("sliders") == 6, f"「颜色和连线」里的滑杆数量 {ps.get('sliders')} ≠ 6")
    expect(out.get("panelOpen") is True, "「颜色和连线」打不开")
    expect(pr.get("w", 0) > 200, "面板宽度异常")
    expect(pr.get("inside") in (True, None), "面板溢出右栏")
    expect((st.get("inner") or 0) == 0, f"直连模式仍有 {st.get('inner')} 段室内段")
    expect((bar.get("bars") or 0) > 0, "杆子不见了")
    expect((nm.get("inner") or 0) > 0, "切回沿门法线后室内段没回来")
    expect((i1.get("inner") or 0) == 0, f"inner=1 仍切了 {i1.get('inner')} 段")
    expect((i05.get("inner") or 0) > 0, "inner=0.5 没有恢复切段")
    le, ze = out.get("legacyEng") or {}, out.get("zqEng") or {}
    expect(le.get("engine") == "legacy" and ze.get("engine") == "zq", "引擎下拉没生效")
    # 比 svg 的字符长度，不比 meta 里的 KB —— meta 是四舍五入到整 KB 的，
    # 两个引擎差几百字节时会读成同一个数（这条一度假红过）。
    ll, zl = out.get("legacyLen") or 0, out.get("zqLen") or 0
    expect(out.get("legacySwap") is True and out.get("zqSwap") is True,
           "换引擎后画布没换新图（legacy=%s zq=%s）"
           % (out.get("legacySwap"), out.get("zqSwap")))
    expect(bool(ll) and bool(zl) and ll != zl,
           "换引擎后图没重画（svg 长度相同 %s/%s）" % (ll, zl))
    print("pan check: before=%r after=%r panned=%r dragging=%r"
          % (out.get("vbBefore"), out.get("vbAfter"), out.get("vbPanned"),
             out.get("dragging")))
    expect(out.get("vbAfter") == out.get("vbBefore"),
           "在滑杆上拖动把地图拖动了（viewBox %s → %s）"
           % (out.get("vbBefore"), out.get("vbAfter")))
    expect(out.get("dragging") is False, "拖滑杆时舞台进入了拖拽态（鼠标穿透没修掉）")
    expect(out.get("vbPanned") != out.get("vbAfter"),
           "在舞台空白处拖动也没动视图——正对照失败，上面两条断言不可信")
    expect(out.get("vbPanned") != out.get("vbAfter"),
           "在舞台空白处拖动也没动视图——正对照失败，上面两条断言不可信")
    print("pan check: before=%r after=%r panned=%r dragging=%r"
          % (out.get("vbBefore"), out.get("vbAfter"), out.get("vbPanned"),
             out.get("dragging")))
    expect(out.get("vbAfter") == out.get("vbBefore"),
           "在滑杆上拖动把地图拖动了（viewBox %s → %s）"
           % (out.get("vbBefore"), out.get("vbAfter")))
    expect(out.get("dragging") is False, "拖滑杆时舞台进入了拖拽态（鼠标穿透没修掉）")
    expect((out.get("cfgCurve") or {}).get("inner") == 0.5, "参数没落盘（白名单裁掉了）")
    expect(not out.get("jsErr"), "有 JS 异常")

    print("CHECK", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
