"""业力 / 分数 / 击杀环形图 / 各战役统计 的回归检查（真实 WebView2，隐藏窗口）。

用法： .venv/Scripts/python.exe build/check_score.py

检查内容：
    1. 业力显示 = 存档 0 基 +1（White 8/10、Saint 2/10、Artificer 1/1、新战役 1/5）
    2. 分数：白猫基础分 / 击杀分 / **无通行证乘数**（v1.3.2 §28 起 total = round(base × saint)）
    3. 击杀页：没有「随身物品」、有环形图与滑块、Top N 合并「其他」
    4. 概览页：已无「收集品」卡片、无「随身物品」字样（收集内容 v1.3.2 整块下线，
       见 `rw_gui.html` 里「原『收集』页的收集品内容已整块下线」那段注释）
    5. 统计页：有「各战役统计」表、有数据行、不再有「数值 A/B」
    6. 标签：只有 4 个（overview / regions / stats / other），旧的 collect / passages /
       global / docs 已下线——`TAB_ALIAS` 只负责把旧配置里的 tab 映射过去
    7. 配置迁移：configVersion / killsTopN / tab 不含 items

**第 2、4、5、6 条会自动判红**（`fails` 列表，非空即 exit 1）；其余各条是把页面读数
打印出来给人看（`karma:` / `overview:` / `kills:` / `stats:` / `config:`），改了外观要自己核对。
"""

from __future__ import annotations

import json
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import webview  # noqa: E402

from core.bridge import Api  # noqa: E402


def main() -> int:
    api = Api()
    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()

    window = webview.create_window("RwSaveTool 分数检查", html=html, js_api=api,
                                   width=1400, height=900, hidden=True)
    api.attach(window)
    out: dict = {}

    def js(code, default=None):
        try:
            return window.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            out.setdefault("errors", []).append(f"{code[:40]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return {"raw": raw}

    def worker():
        time.sleep(2.5)
        try:
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            # 大存档解析 + 区域数据装饰，等到 state.result 就绪为止（最多 25 秒）
            for _ in range(50):
                time.sleep(0.5)
                if js("window.__rwTest.ready()"):
                    break
            time.sleep(1.2)

            out["karma"] = loads(js(
                "JSON.stringify(['White','Saint','Artificer','Gourmand','Yellow','Void']"
                ".reduce(function(m,n){m[n]=window.__rwTest.karma(n);return m;},{}))"
            ))
            out["score"] = loads(js(
                "JSON.stringify(['White','Saint','Artificer'].reduce(function(m,n){"
                "var s=window.__rwTest.score(n); if(s){delete s.unknownNames;} m[n]=s; return m;},{}))"
            ))
            out["tabs"] = loads(js("JSON.stringify(window.__rwTest.tabKeys())"))

            # ---- 概览页：收集品（White 本存档没有重要珍珠，用 Artificer） ----
            js("var s=[].slice.call(document.querySelectorAll('#camplist .camp')).filter("
               "function(e){return /Artificer/.test(e.textContent);})[0]; if(s) s.click();")
            time.sleep(1.0)
            out["overview"] = loads(js(
                "JSON.stringify({hasPearlCard: /收集品/.test(document.getElementById('detail-body').textContent),"
                "chips: document.querySelectorAll('#detail-body .chips .chip').length,"
                "noItemWord: !/随身物品/.test(document.getElementById('detail-body').textContent)})"
            ))

            # ---- 击杀页（回到 White，物种最多）----
            js("var s=[].slice.call(document.querySelectorAll('#camplist .camp')).filter("
               "function(e){return /White/.test(e.textContent);})[0]; if(s) s.click();")
            time.sleep(0.9)
            js("var tb=document.querySelector('[data-tab=\"other\"]'); if(tb) tb.click();")
            time.sleep(1.2)
            out["kills"] = loads(js(
                "JSON.stringify((function(){"
                "var body=document.getElementById('detail-body');"
                "var sl=document.getElementById('kill-topn');"
                "return {hasSlider: !!sl, max: sl?+sl.max:0, value: sl?+sl.value:0,"
                "slices: document.querySelectorAll('#donut .slice').length,"
                "legend: document.querySelectorAll('#donut-legend .dl-row').length,"
                "other: /其他 \\d+ 种/.test(body.textContent),"
                "noItem: !/随身物品/.test(body.textContent),"
                "noPearl: !/重要珍珠/.test(body.textContent),"
                "center: (document.getElementById('dc-main')||{}).textContent||''};})())"
            ))

            # 拖到 Top N：应无「其他」
            js("var sl=document.getElementById('kill-topn');"
               "if(sl){sl.value=sl.max;"
               "sl.dispatchEvent(new Event('input',{bubbles:true}));}")
            time.sleep(0.8)
            out["killsAll"] = loads(js(
                "JSON.stringify({slices: document.querySelectorAll('#donut .slice').length,"
                "legend: document.querySelectorAll('#donut-legend .dl-row').length,"
                "other: /其他 \\d+ 种/.test(document.getElementById('detail-body').textContent),"
                "now: (document.getElementById('kill-topn-now')||{}).textContent||''})"
            ))

            # 拖回 Top 8
            js("var sl=document.getElementById('kill-topn');"
               "if(sl){sl.value=8;"
               "sl.dispatchEvent(new Event('input',{bubbles:true}));}")
            time.sleep(0.6)

            # ---- 统计页（v1.3.2：「收集页」「全局解锁页」都并入这里） ----
            js("var tb=document.querySelector('[data-tab=\"stats\"]'); if(tb) tb.click();")
            time.sleep(1.2)
            out["stats"] = loads(js(
                "JSON.stringify((function(){"
                "var body=document.getElementById('detail-body');"
                "var txt=body.textContent;"
                "var tr=[].slice.call(body.querySelectorAll('tbody tr')).filter("
                "function(t){return (t.cells[0]||{}).textContent && t.cells[0].textContent.indexOf('White')===0;})[0];"
                "return {hasTable: /各战役统计/.test(txt), rows: body.querySelectorAll('tbody tr').length,"
                "white: tr?[].slice.call(tr.cells).map(function(c){return c.textContent.trim();}):null,"
                "noRawAB: !/数值 A/.test(txt)};})())"
            ))

            out["config"] = None
        except Exception as exc:  # noqa: BLE001
            out["fatal"] = f"{type(exc).__name__}: {exc}"
        finally:
            window.destroy()

    webview.start(worker)

    # 配置走 Python 侧读，避免和异步桥接较劲
    try:
        from core import paths as _paths

        cfg = _paths.load_config()
        out["config"] = {
            "ver": cfg.get("configVersion"),
            "tab": (cfg.get("ui") or {}).get("tab"),
            "topN": (cfg.get("ui") or {}).get("killsTopN"),
            "noCompletionMode": "completionMode" not in (cfg.get("ui") or {}),
            "path": _paths.config_path(),
        }
    except Exception as exc:  # noqa: BLE001
        out["config"] = {"error": str(exc)}

    print("tabs:", out.get("tabs"))
    print("karma:", json.dumps(out.get("karma"), ensure_ascii=False))
    sc = out.get("score") or {}
    for name in ("White", "Saint", "Artificer"):
        s = sc.get(name) or {}
        print(f"score[{name}]:", {k: s.get(k) for k in
              ("base", "killScore", "saint", "total", "unknownKinds", "groups", "karma", "karmaCap")})

    # ---- 分数口径（§28）：没有通行证乘数，total 只能是 base × saint ----
    # 用 floor(x+0.5) 而不是内置 round()：JS 的 Math.round 是「.5 向上」，Python 是银行家舍入。
    fails = []
    for name in ("White", "Saint", "Artificer"):
        s = sc.get(name) or {}
        base, saint, total = s.get("base"), s.get("saint"), s.get("total")
        if base is None or saint is None or total is None:
            fails.append(f"{name}: 缺 base/saint/total")
            continue
        want = int(math.floor(base * saint + 0.5))
        if total != want:
            fails.append(f"{name}: total={total} 应为 {want}（{base} × {saint}）")
        if "multiplier" in s:
            fails.append(f"{name}: 仍有 multiplier 字段（§28 应删）")

    # ---- 概览页：收集内容已整块下线，不该再冒出「收集品」卡片 ----
    ov = out.get("overview") or {}
    if ov.get("hasPearlCard"):
        fails.append("概览页又出现了「收集品」卡片（收集内容应已下线）")
    if not ov.get("noItemWord"):
        fails.append("概览页又出现了「随身物品」")

    # ---- 界面结构：标签只剩 4 个（旧的 collect / passages / global / docs 已下线）----
    want_tabs = ["overview", "regions", "stats", "other"]
    tabs = out.get("tabs") or []
    if tabs != want_tabs:
        fails.append(f"标签应为 {want_tabs}，实际 {tabs}")

    # ---- 统计页：表格在、有行、没有「数值 A/B」（这一条以前只打印不断言）----
    st = out.get("stats") or {}
    if not st.get("hasTable"):
        fails.append("统计页没找到「各战役统计」表（标签没切过去？）")
    if not st.get("rows"):
        fails.append(f"统计页统计表没有数据行（rows={st.get('rows')}）")
    if not st.get("noRawAB"):
        fails.append("统计页又出现了「数值 A/B」")

    if fails:
        print("check_score FAIL:")
        for line in fails:
            print("  ✗", line)
        return 1
    print("分数口径 OK：total = round(base × saint)，已无通行证乘数")
    print("overview:", json.dumps(out.get("overview"), ensure_ascii=False))
    print("kills:", json.dumps(out.get("kills"), ensure_ascii=False))
    print("killsAll:", json.dumps(out.get("killsAll"), ensure_ascii=False))
    print("stats:", json.dumps(out.get("stats"), ensure_ascii=False)[:400])
    print("config:", json.dumps(out.get("config"), ensure_ascii=False))
    if out.get("errors"):
        print("js errors:", out["errors"][:3])
    if out.get("fatal"):
        print("FATAL:", out["fatal"])
        return 1
    print("CHECK DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
