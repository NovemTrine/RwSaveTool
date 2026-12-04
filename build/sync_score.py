"""校验 data/creature_score.json（击杀分值表的**唯一真值**）。

v1.3.4 及之前，这张表以 `<script id="creature-score">` 的形式内嵌在单文件界面
`ui/rw_gui.html` 里，本脚本负责把它落成 JSON。P6 之后前端拆成 Vue 模块，
`web/src/stores/session.js` 直接 `import` 这份 JSON —— 方向反过来了：

    data/creature_score.json  ──►  UI（构建时打包）

所以这里不再"导出"，只做**结构与一致性校验**（改表时别把字段写坏）：

    1. 顶层有 `scores`，且非空；
    2. 每条都有 `zh` / `en` / `score`（数值）/ `confidence`；
    3. `confidence` 只用已知取值；
    4. 键名不重复大小写（存档里的击杀键是大小写敏感的）。

用法：
    .venv\\Scripts\\python.exe build\\sync_score.py           # 校验
    .venv\\Scripts\\python.exe build\\sync_score.py --quiet   # 只报错
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data", "creature_score.json")

KNOWN_CONF = {"wiki", "community", "datamined", "inferred", "unknown"}


def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    with open(SRC, encoding="utf-8") as fh:
        data = json.load(fh)

    scores = data.get("scores") or {}
    if not isinstance(scores, dict) or not scores:
        raise SystemExit("分值表为空或结构不对（应为 {scores:{...}}）")

    problems: list[str] = []
    conf: dict[str, int] = {}
    lowered: dict[str, str] = {}

    for key, item in scores.items():
        if not isinstance(item, dict):
            problems.append(f"{key}: 不是对象")
            continue
        for field in ("zh", "en", "score", "confidence"):
            if field not in item:
                problems.append(f"{key}: 缺 {field}")
        if not isinstance(item.get("score"), (int, float)):
            problems.append(f"{key}: score 不是数字（{item.get('score')!r}）")
        c = item.get("confidence", "unknown")
        conf[c] = conf.get(c, 0) + 1
        if c not in KNOWN_CONF:
            problems.append(f"{key}: 未知 confidence {c!r}")
        low = str(key).lower()
        if low in lowered and lowered[low] != key:
            problems.append(f"{key}: 与 {lowered[low]} 只差大小写（存档按键名匹配，会互相覆盖）")
        lowered[low] = key

    if not quiet:
        print(f"物种 {len(scores)} 条 · 置信度分布 {conf}")

    if problems:
        print(f"FAIL：{len(problems)} 处问题")
        for p in problems[:20]:
            print("  -", p)
        return 1

    if not quiet:
        print("结构 OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
