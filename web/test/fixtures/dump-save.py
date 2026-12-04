# -*- coding: utf-8 -*-
"""导出「存档解析结果」fixture，供 domain 层整链对拍。

为什么需要它：regionRoomSets 那种纯函数只要区域数据就能对拍，但
`calcScore()` 与 `computeCompletions()` 的输入是**一次真实解析的产物**
（kills / totalFood / 每区 roomList …）。自己造一份假存档对拍不出问题，
只会造出一份"两边都同意"的假结论。

所以这里走和 baseline.py 完全相同的路径：点存档槽 → 等 __rwTest.ready() →
把每个战役的原始字段与权威输出一起导出。

用法：python web/test/fixtures/dump-save.py
产物：web/test/fixtures/.cache/save.json（已被 .gitignore 忽略）
"""

from __future__ import annotations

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

# 候选角色名：覆盖原版 11 只 + 常见模组角色键。对不存在的调用返回 null，直接跳过。
CANDIDATES = [
    "White", "Yellow", "Red", "Gourmand", "Artificer", "Rivulet",
    "Spear", "Saint", "Inv", "Watcher", "Void", "Nightcat", "Enot", "Pale",
]

# 只取对拍真正用到的字段：score 用 kills/食物/时间，completion 用 regions[].roomList。
TRIM_JS = """
(function(name){
  var c = window.__rwTest.campaign(name);
  if (!c) return null;
  var regions = (c.regions || []).map(function(r){
    return { name: r.name, roomList: r.roomList || [] };
  });
  return JSON.stringify({
    slugcat: c.slugcat,
    kills: c.kills || {},
    totalFood: c.totalFood, survives: c.survives,
    deaths: c.deaths, quits: c.quits,
    totalTime: c.totalTime, deathTime: c.deathTime,
    karma: c.karma, karmaCap: c.karmaCap,
    regions: regions
  });
})('%s')
"""


def main() -> int:
    api = Api()
    window, server = uiload.open_ui("fixture 导出", js_api=api,
                                    width=1400, height=980, x=60, y=40)
    api.attach(window)
    result: dict = {"campaigns": {}, "score": {}, "summary": None, "labels": {}}

    def work() -> None:
        def js(code, default=None):
            try:
                return window.evaluate_js(code)
            except Exception:
                return default

        for _ in range(120):
            if js("!!document.querySelector('#slot-list .slot')"):
                break
            time.sleep(0.25)
        js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")

        deadline = time.time() + 120
        while time.time() < deadline:
            if js("!!(window.__rwTest && window.__rwTest.ready && window.__rwTest.ready())"):
                break
            time.sleep(0.5)

        for name in CANDIDATES:
            raw = js(TRIM_JS % name)
            if not raw:
                continue
            try:
                result["campaigns"][name] = json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                print("解析失败", name, exc, flush=True)
                continue
            # 权威输出：旧实现的 calcScore（含 groups 数，能覆盖 killGroups 的聚合顺序）
            result["score"][name] = js(
                "(function(){var s=window.__rwTest.score('%s');"
                "return s?JSON.stringify(s):null})()" % name
            )
            # 区域标签：覆盖用户译名后的展示名（names 层的最终产物）
            result["labels"][name] = js(
                "(function(){var c=window.__rwTest.campaign('%s');"
                "if(!c)return null;var m={};"
                "(c.regions||[]).forEach(function(r){"
                "m[r.name]=window.__rwTest.regionLabelOf?window.__rwTest.regionLabelOf(r.name):null});"
                "return JSON.stringify(m)})()" % name
            )

        result["summary"] = js("JSON.stringify(window.__rwTest.summary())")
        result["translations"] = js(
            "(function(){try{return JSON.stringify(window.__rwTest.translations?"
            "window.__rwTest.translations():null)}catch(e){return null}})()"
        )

        dest = os.path.join(HERE, ".cache")
        os.makedirs(dest, exist_ok=True)
        path = os.path.join(dest, "save.json")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, ensure_ascii=False)
        print("RESULT " + json.dumps({
            "path": path,
            "campaigns": len(result["campaigns"]),
            "bytes": os.path.getsize(path),
        }, ensure_ascii=False), flush=True)

        server.stop()
        window.destroy()

    webview.start(work)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
