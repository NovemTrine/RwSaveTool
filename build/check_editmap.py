#!/usr/bin/env python
"""区域地图人工编辑数据校验（P1 · 纯命令行，不开窗口）。

为什么单独一个脚本
------------------
`baseline.py` 的地图节只认**算法排布**（它把 `RW_EDITMAP` 关掉了），编辑层的合法性
它管不着。而编辑文件是要进仓库、随包分发的**数据资产**，坏一份就会让某个区域开不出图，
所以需要一条能进 CI / 能跑在无 GUI 环境里的检查。

检查什么
--------
1. 文件名与 `code` 一致；`schema` / `space` 认得出；
2. `rooms` 里的房号在本机 `region_data` 里**存在**（不存在只算警告：模组没装 / 版本漂移）；
3. 坐标是有限数值；`hidden` 的房号同样要能对上；
4. `items[]` 的 `kind` 合法、`anchor` 能对上、`dx/dy` 是数值；
5. `roles.<角色>` 只覆盖房号，不新增不存在的字段组合；
6. `grid` 为正数（缺省即可）。

用法
----
    python build/check_editmap.py                  # 校验仓库内 data/editmaps + 本机用户层
    python build/check_editmap.py --repo-only      # 只校验随包层（CI 用）
    python build/check_editmap.py --pkg release/…  # 顺带核对发布包里带了几份
退出码：有 ❌ 才 1；只有警告仍是 0。
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import paths, region_store  # noqa: E402

SCHEMA = 1
KINDS = ("text", "subLabel")
FIELDS_ROOM = ("x", "y", "hidden")


def _room_names(code: str) -> set[str]:
    reg = region_store.get_region(code) or {}
    names: set[str] = set()
    for layer in reg.get("layers") or []:
        for room in layer.get("rooms") or []:
            nm = str(room.get("name") or "").strip().upper()
            if nm:
                names.add(nm)
    return names


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


class Report:
    def __init__(self) -> None:
        self.fail = 0
        self.warn = 0
        self.ok = 0

    def good(self, msg: str) -> None:
        self.ok += 1
        print("  ✅ " + msg)

    def bad(self, msg: str) -> None:
        self.fail += 1
        print("  ❌ " + msg)

    def soft(self, msg: str) -> None:
        self.warn += 1
        print("  ⚠️  " + msg)


def check_file(path: str, rep: Report, known: dict[str, set[str]]) -> None:
    name = os.path.basename(path)
    layer = "用户层" if os.path.basename(os.path.dirname(path)) == "_editmaps" else "随包层"
    print("\n[%s] %s" % (layer, name))

    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        rep.bad("读不了 / JSON 坏掉：%s" % exc)
        return
    if not isinstance(doc, dict):
        rep.bad("顶层不是对象")
        return

    stem = os.path.splitext(name)[0].upper()
    code = str(doc.get("code") or "").strip().upper()
    if code != stem:
        rep.bad("code=%r 与文件名 %r 不一致" % (code, stem))
        return
    rep.good("code = %s" % code)

    schema = doc.get("schema")
    if schema != SCHEMA:
        rep.bad("schema=%r（期望 %d）" % (schema, SCHEMA))
    else:
        rep.good("schema = %d" % SCHEMA)

    space = str(doc.get("space") or "layout")
    if space != "layout":
        rep.bad("space=%r（只认 layout）" % space)

    grid = doc.get("grid")
    if grid is not None and (not _num(grid) or float(grid) <= 0):
        rep.bad("grid=%r 不是正数" % (grid,))

    if code not in known:
        known[code] = _room_names(code)
    rooms_known = known[code]
    if not rooms_known:
        rep.soft("本机没有 %s 的区域数据，跳过房号核对" % code)

    rooms = doc.get("rooms")
    if rooms is not None and not isinstance(rooms, dict):
        rep.bad("rooms 不是对象")
        rooms = {}

    bad_rooms = 0
    coords = 0
    for rname, rec in (rooms or {}).items():
        nm = str(rname or "").strip().upper()
        if not nm:
            rep.bad("rooms 里有空房号")
            bad_rooms += 1
            continue
        if rooms_known and nm not in rooms_known:
            rep.soft("%s 不在本机区域数据里（模组未装 / 版本漂移）" % nm)
            bad_rooms += 1
        if not isinstance(rec, dict):
            rep.bad("%s 的值不是对象" % nm)
            bad_rooms += 1
            continue
        for field in rec:
            if field not in FIELDS_ROOM:
                rep.bad("%s 有未知字段 %r" % (nm, field))
                bad_rooms += 1
        if "x" in rec or "y" in rec:
            if not (_num(rec.get("x")) and _num(rec.get("y"))):
                rep.bad("%s 的 x/y 不是有限数值" % nm)
                bad_rooms += 1
            else:
                coords += 1
        if "hidden" in rec and not isinstance(rec["hidden"], bool):
            rep.bad("%s 的 hidden 不是布尔" % nm)
            bad_rooms += 1

    if rooms is not None:
        if bad_rooms:
            rep.soft("rooms：%d 条有问题的记录（上面已列）" % bad_rooms)
        rep.good("rooms = %d 间（带坐标 %d）" % (len(rooms or {}), coords))

    roles = doc.get("roles")
    if roles is not None:
        if not isinstance(roles, dict):
            rep.bad("roles 不是对象")
        else:
            for role, ov in roles.items():
                if not isinstance(ov, dict):
                    rep.bad("roles.%s 不是对象" % role)
                    continue
                for sub in ov:
                    if sub not in ("rooms", "items", "reach"):
                        rep.bad("roles.%s 有未知键 %r" % (role, sub))
                for rname in (ov.get("rooms") or {}):
                    nm = str(rname or "").strip().upper()
                    if rooms_known and nm not in rooms_known:
                        rep.soft("roles.%s 的 %s 不在本机数据里" % (role, nm))
                for nm in ov.get("reach") or []:
                    if rooms_known and str(nm).upper() not in rooms_known:
                        rep.soft("roles.%s 的 reach %s 不在本机数据里" % (role, nm))
            rep.good("roles = %d 个角色覆盖" % len(roles))

    items = doc.get("items")
    if items is not None:
        if not isinstance(items, list):
            rep.bad("items 不是数组")
        else:
            bad_items = 0
            ids = set()
            for i, item in enumerate(items):
                if not isinstance(item, dict):
                    rep.bad("items[%d] 不是对象" % i)
                    bad_items += 1
                    continue
                iid = str(item.get("id") or "")
                if not iid:
                    rep.bad("items[%d] 缺 id" % i)
                    bad_items += 1
                elif iid in ids:
                    rep.bad("items 里 id=%r 重复" % iid)
                    bad_items += 1
                else:
                    ids.add(iid)
                if item.get("kind") not in KINDS:
                    rep.bad("items[%d] kind=%r 不认识" % (i, item.get("kind")))
                    bad_items += 1
                anchor = item.get("anchor")
                if anchor:
                    nm = str(anchor).strip().upper()
                    if rooms_known and nm not in rooms_known:
                        rep.soft("items[%d] 锚在 %s 上，但本机没这间房" % (i, nm))
                for field in ("dx", "dy"):
                    if field in item and not _num(item[field]):
                        rep.bad("items[%d] 的 %s 不是数值" % (i, field))
                        bad_items += 1
            rep.good("items = %d 个文本框 / 地名" % len(items))
            if bad_items:
                rep.soft("items：%d 条有问题" % bad_items)

    reach = doc.get("reach")
    if reach is not None and not isinstance(reach, list):
        rep.bad("顶层 reach 不是数组")


def _collect(repo_only: bool) -> list[str]:
    """要校验的编辑文件。

    **跳过 `*.draft.json`**（P3）：草稿是"补丁的累积"，不是文件内容 ——
    它没有 `rooms` / `items` 同级字段，拿去当正式文件校验只会误报。
    草稿的合法性由 `check_edit_p2` 在编辑器流程里验证。
    """
    files = sorted(glob.glob(os.path.join(paths.resource("data", "editmaps"), "*.json")))
    if not repo_only:
        from core import editmap

        files += sorted(glob.glob(os.path.join(editmap.user_dir(), "*.json")))
    return [f for f in files if not f.endswith(".draft.json")]


def main() -> int:
    ap = argparse.ArgumentParser(description="区域地图人工编辑数据校验")
    ap.add_argument("--repo-only", action="store_true", help="只校验随包层（不碰本机用户层）")
    ap.add_argument("--pkg", default="", help="顺带核对这个发布目录里带了几份编辑文件")
    args = ap.parse_args()

    files = _collect(args.repo_only)
    rep = Report()
    print("编辑文件 %d 份" % len(files))
    known: dict[str, set[str]] = {}
    for path in files:
        check_file(path, rep, known)

    if args.pkg:
        print("\n[发布包] %s" % args.pkg)
        pkg_dir = os.path.join(args.pkg, "_internal", "data", "editmaps")
        pkg_files = sorted(glob.glob(os.path.join(pkg_dir, "*.json")))
        want = {os.path.basename(p) for p in _collect(True)}
        got = {os.path.basename(p) for p in pkg_files}
        missing = sorted(want - got)
        if missing:
            rep.bad("包里少 %d 份：%s" % (len(missing), ", ".join(missing[:5])))
        else:
            rep.good("包里编辑文件齐全（%d 份）" % len(got))

    print("\n合计 %d 项通过，失败 %d 项，警告 %d 项" % (rep.ok, rep.fail, rep.warn))
    if not files:
        print("（没有任何编辑文件——这是允许的，算法图就是最终图）")
    return 1 if rep.fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
