"""区域地图人工编辑数据（P0）：只读加载 + 合并 + 把坐标套回布局。

为什么单独一个模块
------------------
编辑数据是"呈现偏好"，`region_data/<CODE>.json` 里的 layer 是"来源数据"，两者
生命周期不同：模组重导**不该**把人工排布冲掉。所以编辑文件旁挂在别处，也不进
`region_store.SCHEMA`（升版 = 全量重导，代价太大）。

两层（作者 2026-12-05 定）
--------------------------
* **随包层** `data/editmaps/<CODE>.json`
  —— 进仓库、随发布包分发，制作者是作者本人或贡献者。本项目**没有官方地图**，
  这层只是代号，别理解成游戏官方数据。
* **用户层** `region_data/_editmaps/<CODE>.json`
  —— 本机可写（`region_data` 是唯一可写目录），覆盖随包层的同名字段。
  只需要写"改了的那几间"，不必整份复制。

合并顺序（后者覆盖前者的**显式字段**）
--------------------------------------
  随包 rooms → 随包 roles.<角色> → 用户 rooms → 用户 roles.<角色>

P0 做的是：读、合并、套坐标、把编辑的 hidden 并进筛选。
P1 补上：`pinned()` 锚点与 `settle()`（钉住人工位置、其余房间绕开重排）。
P2 补上：写入（`save` / `drop` / `doc`）与 `room_set_sig()`——编辑器只写**用户层**，
且只写改动过的房间（增量层，整份覆盖会把随包层条目复制下来、以后再也更新不进来）。
P3 补上：`items`（文本框 / 子区域地名）的渲染与编辑 —— 落位在 `regmap/items.py`，
写盘走 `{id: {...} | null}` 的增量（与 rooms 同一套思路）。
P3 还改了**写的时机**：编辑期间只写草稿（`<CODE>.draft.json`，补丁的累积），
正式用户层在"保存 / 退出选保存"时才变 —— 目的是给"手抖改乱精校地图"留一条退路。
草稿参与合并（随包 → 用户 → 草稿），并且进 `digest()`，所以编辑期间图会即时反映改动。
仍不做：`reach` 重标（P5）、导入导出（P6）。
渲染层的地面/房间那部分一行没动：改完 `nodes[].x/y` 重新 `build_svg`，连线会自动重锚；
`items` 是在收尾处**叠加**的一层（`<g class="items">`），不参与房间的布局与连线。

关闭方式（给回归与调试用）
--------------------------
* 环境变量 `RW_EDITMAP=off`（另有 0/no/false）；
* 配置 `config.ui.useAlgoMap = true`；
* 环境变量 `RW_EDITMAP_DIR` 可把"用户层"指到别的目录（P1 的 fixture 用）。
"""
from __future__ import annotations

import hashlib
import json
import os

SCHEMA = 1
BUNDLED_PARTS = ("data", "editmaps")
USER_SUBDIR = "_editmaps"
SPACE = "layout"

# path -> ((mtime_ns, size), data|None)。按 (mtime, size) 失效，不做内容比对。
_cache: dict[str, tuple] = {}
_CACHE_MAX = 64


# ------------------------------------------------------------------ 路径

def _bundled_dir() -> str:
    from . import paths

    return paths.resource(*BUNDLED_PARTS)


def user_dir() -> str:
    """用户层目录。`RW_EDITMAP_DIR` 可覆盖（测试 / fixture 用）。"""
    from . import paths

    env = (os.environ.get("RW_EDITMAP_DIR") or "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(paths.data_dir(), USER_SUBDIR)


# 草稿层（P3 起）：编辑期间**不碰正式文件**，改动先进这里，退出时由用户决定
# "保存 / 不保存"。目的很具体 —— 有人手一抖改乱了精校地图，关掉就再也回不去。
DRAFT_SUFFIX = ".draft.json"


def _path(code: str, user: bool) -> str:
    code = str(code or "").strip().upper()
    if not code:
        return ""
    return os.path.join(user_dir() if user else _bundled_dir(), code + ".json")


def draft_path(code: str) -> str:
    """草稿文件的路径（永远在**用户目录**里，随包层没有草稿）。"""
    code = str(code or "").strip().upper()
    if not code:
        return ""
    return os.path.join(user_dir(), code + DRAFT_SUFFIX)


def disabled() -> bool:
    """编辑层是否被关掉。环境变量优先于配置（回归脚本常用）。"""
    env = (os.environ.get("RW_EDITMAP") or "").strip().lower()
    if env in ("off", "0", "no", "false"):
        return True
    from . import paths

    try:
        ui = (paths.load_config() or {}).get("ui") or {}
    except Exception:          # 配置坏了也不该让地图崩
        return False
    return bool(ui.get("useAlgoMap"))


# ------------------------------------------------------------------ 读

def _read(path: str) -> tuple[dict | None, int, int]:
    """→ (data|None, mtime_ns, size)。schema 不符 / JSON 坏掉一律当不存在。"""
    if not path or not os.path.isfile(path):
        return None, 0, 0
    try:
        st = os.stat(path)
    except OSError:
        return None, 0, 0
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1], st.st_mtime_ns, st.st_size
    data = None
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        if isinstance(raw, dict) and int(raw.get("schema") or 0) == SCHEMA:
            if str(raw.get("space") or SPACE) == SPACE:
                data = raw
    except (OSError, ValueError, TypeError):
        data = None
    if len(_cache) >= _CACHE_MAX:
        _cache.clear()         # 编辑文件最多几十个，清空比 LRU 省事
    _cache[path] = (stamp, data)
    return data, st.st_mtime_ns, st.st_size


def digest(code: str) -> str:
    """两层编辑文件的指纹（12 位）。`""` = 没有编辑层或已关闭。

    进布局/ SVG 的缓存键：编辑文件一改，键就变，图才会重算。用 (mtime, size)
    足够——编辑器保存一次 mtime 必变；不做内容哈希是为了省掉每次请求的读盘。
    """
    if disabled():
        return ""
    code = str(code or "").strip().upper()
    if not code:
        return ""
    h = hashlib.sha1()
    found = False
    for tag, path in (("b", _path(code, False)), ("u", _path(code, True)),
                      ("d", draft_path(code))):
        if not path:
            continue
        _data, mt, size = _read(path)
        if not mt and not size:
            continue
        found = True
        h.update(("%s|%d|%d\n" % (tag, mt, size)).encode())
    return h.hexdigest()[:12] if found else ""


# ------------------------------------------------------------------ 合并

def _role_key(role: str) -> str:
    try:
        from .regmap import model as _model

        return str(_model.canon_slugcat(role) or "").upper()
    except Exception:
        return str(role or "").upper()


def _merge_rooms(dst: dict, src) -> None:
    if not isinstance(src, dict):
        return
    for name, rec in src.items():
        key = str(name or "").strip().upper()
        if not key or not isinstance(rec, dict):
            continue
        cur = dst.setdefault(key, {})
        for field in ("x", "y", "hidden"):
            if field not in rec:
                continue
            val = rec[field]
            if field == "hidden":
                cur["hidden"] = bool(val)
                continue
            try:
                cur[field] = float(val)
            except (TypeError, ValueError):
                continue


def _merge_items(dst: dict, src) -> None:
    if not isinstance(src, (list, tuple)):
        return
    for i, item in enumerate(src):
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or "").strip() or ("#%d" % i)
        merged = dict(dst.get(key) or {})
        merged.update(item)
        merged["id"] = key
        dst[key] = merged


def _read_draft(code: str) -> dict | None:
    """草稿文件：`{schema, code, patch: {rooms, items, grid}}`。

    `patch` 是**补丁的累积**（不是文件内容）：`rooms[name] = null` 表示"这次编辑里
    把这间房的人工记录作废"，`items[id] = null` 同理。这样退出时把它原样喂给
    `save()` 就是"把这次编辑写进用户层"，不需要再有第二套合并逻辑。
    """
    path = draft_path(code)
    if not path:
        return None
    data, _mt, _size = _read(path)
    if not isinstance(data, dict):
        return None
    patch = data.get("patch")
    if not isinstance(patch, dict):
        return None
    return data


def has_draft(code: str) -> bool:
    path = draft_path(code)
    return bool(path) and os.path.isfile(path)


def _apply_patch(rooms: dict, items: dict, patch: dict, base_rooms: dict,
                 base_items: dict) -> None:
    """把一份编辑器补丁叠到合并层上（就地）。

    `base_*` 是**随包层**（含它的角色覆盖）的副本：补丁里的 `null` 不是"删掉这条"，
    而是"不要本机这条改动" —— 所以要用随包层的值回填，没有才真删。少了这一步，
    用户点「还原」再保存，房间会从"随包层位置"跳到"算法位置"。
    """
    for name, rec in (patch.get("rooms") or {}).items():
        key = str(name or "").strip().upper()
        if not key:
            continue
        if rec is None:
            if key in base_rooms:
                rooms[key] = dict(base_rooms[key])
            else:
                rooms.pop(key, None)
            continue
        clean = _clean_room(rec)
        if clean is None:
            continue
        cur = dict(rooms.get(key) or {})
        cur.update(clean)
        rooms[key] = cur
    for iid, rec in (patch.get("items") or {}).items():
        key = str(iid or "").strip()
        if not key:
            continue
        if rec is None:
            if key in base_items:
                items[key] = dict(base_items[key])
            else:
                items.pop(key, None)
            continue
        clean = _clean_items([dict(rec, id=key)])
        if not clean:
            continue
        cur = dict(items.get(key) or {})
        cur.update(clean[0])
        cur["id"] = key
        items[key] = cur


def load(code: str, role: str = "") -> dict | None:
    """三层合并后的编辑数据。`None` = 没有任何可用的编辑文件。

    顺序：**随包 → 用户 → 草稿**。草稿在最上面，所以编辑器里看到的永远是
    "当前这次编辑之后的样子"，而正式文件在整个编辑过程中一个字节都不动。

    返回：`rooms / hidden / items / reach / grid / files / draft / schema`
    """
    if disabled():
        return None
    code = str(code or "").strip().upper()
    if not code:
        return None

    rooms: dict[str, dict] = {}
    items: dict[str, dict] = {}
    reach: list[str] = []
    grid = None
    files: list[str] = []
    role_key = _role_key(role)

    def take(data, tag: str) -> None:
        """把一层数据合进来（rooms / items / reach / grid / 角色覆盖）。"""
        nonlocal grid
        if not isinstance(data, dict):
            return
        files.append(tag + code + ".json")
        _merge_rooms(rooms, data.get("rooms"))
        _merge_items(items, data.get("items"))
        for nm in data.get("reach") or []:
            nm = str(nm or "").strip().upper()
            if nm:
                reach.append(nm)
        if grid is None and data.get("grid") is not None:
            try:
                grid = float(data["grid"])
            except (TypeError, ValueError):
                grid = None
        if role_key:
            ov = (data.get("roles") or {}).get(role_key)
            if isinstance(ov, dict):
                _merge_rooms(rooms, ov.get("rooms"))
                _merge_items(items, ov.get("items"))
                for nm in ov.get("reach") or []:
                    nm = str(nm or "").strip().upper()
                    if nm:
                        reach.append(nm)

    # 1) 随包层（它的结果要留一份当"补丁 null 的回填基准"）
    take(_read(_path(code, False))[0], "bundled:")
    base_rooms = {k: dict(v) for k, v in rooms.items()}
    base_items = {k: dict(v) for k, v in items.items()}
    # 2) 用户层
    take(_read(_path(code, True))[0], "user:")

    # 3) 草稿层（P3）：补丁累积，null = 撤销本机那条
    draft = _read_draft(code)
    if draft:
        patch = draft.get("patch") or {}
        _apply_patch(rooms, items, patch, base_rooms, base_items)
        if grid is None and patch.get("grid") is not None:
            try:
                grid = float(patch["grid"])
            except (TypeError, ValueError):
                grid = None
        files.append("draft:" + code + DRAFT_SUFFIX)

    if not files:
        return None

    hidden = sorted(nm for nm, rec in rooms.items() if rec.get("hidden"))
    for nm in hidden:                     # 隐掉的房间不必再记坐标
        rooms[nm].pop("x", None)
        rooms[nm].pop("y", None)

    return {
        "code": code,
        "rooms": rooms,
        "hidden": hidden,
        "items": list(items.values()),
        "reach": sorted(set(reach)),
        "grid": grid,
        "files": files,
        "draft": bool(draft),
        "schema": SCHEMA,
    }


# ------------------------------------------------------------------ 写（P2）

def room_names(code: str) -> dict[str, dict]:
    """该区域**已导入**的全部房间：`{房号: {map, sub, shelter, gate}}`。

    与 `bridge._room_set_sig()` 的取舍**刻意不同**：那个服务布局缓存键，"切来源必须
    换 key"，所以跳过熄灭的层；这里只回答"导入了什么数据"，必须取所有层的并集 ——
    否则用户一关来源，已有的人工编辑就会被整片判成孤儿。
    """
    from . import region_store

    region = region_store.get_region(code) or {}
    best: dict[str, tuple] = {}
    for layer in region.get("layers") or []:
        if layer.get("mapOnly"):
            continue
        order = int(layer.get("order") or 0)
        for room in layer.get("rooms") or []:
            nm = str(room.get("name") or "").strip().upper()
            if not nm:
                continue
            cur = best.get(nm)
            if cur is not None and order < cur[0]:
                continue
            mr = room.get("map") or {}
            best[nm] = (order, {
                "map": (mr.get("x"), mr.get("y"), mr.get("w"), mr.get("h")),
                "sub": str(room.get("subregion") or ""),
                "shelter": bool(room.get("shelter")),
                "gate": bool(room.get("gate")),
                "exits": tuple(sorted(
                    (round(float(e.get("x") or 0), 2), round(float(e.get("y") or 0), 2),
                     str(e.get("to") or "").upper())
                    for e in (room.get("exits") or []) if isinstance(e, dict))),
            })
    return {nm: rec for nm, (_o, rec) in best.items()}


def room_set_sig(code: str) -> str:
    """房间集指纹（12 位，`basedOn.roomSet`）。

    回答"这份编辑是针对哪一套房间数据做的"，**忽略 `enabled`**：切来源开关不该让
    编辑文件看起来"过期"。它只做提示（孤儿分类、导入比对、迁移摘要），不拦截。
    """
    names = room_names(code)
    parts = []
    for nm in sorted(names):
        r = names[nm]
        parts.append("%s=%s|%s|%s|%s" % (nm, r["sub"], r["shelter"], r["gate"], r["map"]))
    if not parts:
        return ""
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:12]


def _num(v, lo: float = -1e5, hi: float = 1e5) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")) or not (lo <= f <= hi):
        return None
    return round(f, 3)


def _clean_room(rec) -> dict | None:
    """单条房间记录 → 干净版。`None` = 整条没有可用字段（调用方删掉它）。"""
    if not isinstance(rec, dict):
        return None
    out: dict = {}
    x = _num(rec.get("x"))
    y = _num(rec.get("y"))
    if x is not None and y is not None:
        out["x"] = x
        out["y"] = y
    if "hidden" in rec:
        out["hidden"] = bool(rec.get("hidden"))
    return out or None


def _clean_items(items) -> list:
    """文本框 / 子区域地名（P3 渲染，见 `regmap/items.py`）。

    只留渲染真的会读的字段。三处**收窄**是刻意的：

    * `kind` 只认 `text` / `subLabel` —— 写错的句子会静默变成文本框；
    * `side` 只认四个方位 —— 写错的方位会退回 `top`（而不是把文字扔到画布外）；
    * `size` 夹在 4–96 px —— 手滑写成 4000 会让整张图只剩一个字；
    * `font` 只留字符串（不在这里认名字）：**渲染层**（`regmap/items.py`）会忽略
      不认识的名字，数据层不该知道有哪些字体内置（那是呈现的事）。

    `dx` / `dy` **不强制**：缺省表示"自动落位"（见 items.py 的模块注释），
    写了就按写的位置画（`0` 与"没写"是两种意思，所以这里不许补默认值）。
    """
    out = []
    for i, it in enumerate(items if isinstance(items, (list, tuple)) else []):
        if not isinstance(it, dict):
            continue
        rec = {k: v for k, v in it.items() if k in
               ("id", "kind", "text", "sub", "anchor", "side", "dx", "dy", "size",
                "align", "font", "show")}
        rec["id"] = str(rec.get("id") or "#%d" % i)[:40]
        rec["kind"] = str(rec.get("kind") or "text")
        if rec["kind"] not in ("text", "subLabel"):
            rec["kind"] = "text"
        if rec.get("text") is None:
            rec["text"] = ""
        rec["text"] = str(rec["text"])[:200]
        if rec.get("side") is not None:
            side = str(rec.get("side")).lower()
            if side in ("top", "bottom", "left", "right"):
                rec["side"] = side
            else:
                rec.pop("side", None)
        if rec.get("align") is not None:
            al = str(rec.get("align")).lower()
            if al in ("start", "middle", "end"):
                rec["align"] = al
            else:
                rec.pop("align", None)
        for k in ("dx", "dy", "size"):
            if k in rec:
                v = _num(rec[k])
                if v is None:
                    rec.pop(k)
                else:
                    rec[k] = v
        if "size" in rec:
            rec["size"] = max(4.0, min(96.0, rec["size"]))
        if rec.get("font") is not None:
            ft = str(rec.get("font") or "").strip()[:40]
            if ft:
                rec["font"] = ft
            else:
                rec.pop("font", None)
        if "show" in rec:
            rec["show"] = bool(rec.get("show"))
        out.append(rec)
    return out


def _write(path: str, doc: dict) -> None:
    """原子写：tmp + os.replace。半成品文件会让整份编辑静默失效（`_read` 当不存在）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _cache.pop(path, None)          # 立刻失效：同一秒内写两次也要看到新数据


def save(code: str, payload: dict, role: str = "", draft: bool = False) -> dict:
    """把编辑结果写进**用户层**（`region_data/_editmaps/<CODE>.json`）。

    `payload` 只带"这次真的改过的房间"，不是整份文档：

        {"rooms": {"GW_A01": {"x": 1.0, "y": 2.0}, "GW_A02": {"hidden": true},
                   "GW_A03": null},          ← null = 删掉本机对它的改动（回到算法/随包层）
         "items": {"t1": {...},              ← 省略则不动
                   "t2": null},              ← null = 删掉本机这条
         "grid": 1.0}

    `items` 也支持整份数组（脚本 / 导入用）：给了数组就整份替换用户层的 items。
    编辑器走**增量**那条（`{id: {...} | null}`），理由与 rooms 相同。

    为什么不是整份覆盖：用户层是**增量**层。整份覆盖会把随包层里已有的条目在用户层
    复制一遍，之后随包层更新就再也透不过来（用户层赢）。

    返回 `{ok, path, digest, rooms, hidden, disabled, orphans}`。
    """
    code = str(code or "").strip().upper()
    if not code:
        return {"ok": False, "error": "no_code"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad_payload"}
    if draft:
        return _save_draft(code, payload, role)

    path = _path(code, True)
    old, _mt, _size = _read(path)
    doc = dict(old or {})
    doc["schema"] = SCHEMA
    doc["code"] = code
    doc["space"] = SPACE

    rooms = doc.get("rooms")
    if not isinstance(rooms, dict):
        rooms = {}
    patch_rooms = payload.get("rooms")
    touched = 0
    if isinstance(patch_rooms, dict):
        for name, rec in patch_rooms.items():
            key = str(name or "").strip().upper()
            if not key:
                continue
            if rec is None:
                rooms.pop(key, None)
                touched += 1
                continue
            clean = _clean_room(rec)
            if clean is None:
                continue
            cur = dict(rooms.get(key) or {})
            cur.update(clean)
            rooms[key] = cur
            touched += 1
    # 已经隐掉的房间不必再记坐标（与 `load()` 同一口径，免得两份数据打架）
    for name, rec in list(rooms.items()):
        if rec.get("hidden"):
            rec.pop("x", None)
            rec.pop("y", None)
        if not rec:
            rooms.pop(name, None)
    doc["rooms"] = rooms

    if "items" in payload:
        its = payload.get("items")
        if isinstance(its, dict):
            # **增量**（编辑器走这条）：`{id: {...}}`，`null` = 删掉这条。
            # 用户层只存自己改过的条目 —— 与 rooms 同一条纪律。整份覆盖会把随包层
            # 的条目复制进用户层，之后随包层更新就再也透不过来（用户层赢）。
            cur: dict = {}
            for it in _clean_items(doc.get("items") or []):
                cur[it["id"]] = it
            for iid, rec in its.items():
                key = str(iid or "").strip()
                if not key:
                    continue
                if rec is None:
                    cur.pop(key, None)
                    continue
                # 先合并再清洗：`_clean_items` 会给缺失的 `kind` / `text` 补默认值，
                # 直接清洗一条"只改了 text"的补丁会把 `subLabel` 洗成 `text`。
                base = dict(cur.get(key) or {})
                base.update({k: v for k, v in (rec or {}).items() if k != "id"})
                clean = _clean_items([dict(base, id=key)])
                if clean:
                    cur[key] = clean[0]
            doc["items"] = list(cur.values())
        else:
            # 整份（脚本 / 导入用）：数组，逐条清洗
            doc["items"] = _clean_items(its)
        if not doc["items"]:
            doc.pop("items", None)

    grid = _num(payload.get("grid"), 0.1, 50.0)
    if grid is not None:
        doc["grid"] = grid

    doc["updatedAt"] = _now()
    doc["basedOn"] = {"roomSet": room_set_sig(code)}

    if not rooms and not doc.get("items") and not doc.get("roles"):
        # 什么都没剩下：删文件比留一个空壳干净（空壳会让 `digest()` 非空 → 缓存键变化）
        drop(code)
        return {"ok": True, "path": _rel(path), "digest": digest(code),
                "rooms": 0, "hidden": [], "disabled": disabled(), "orphans": [],
                "removed": True, "touched": touched}

    try:
        _write(path, doc)
    except OSError as exc:
        return {"ok": False, "error": "write_failed", "detail": str(exc)}

    known = room_names(code)
    hidden = sorted(nm for nm, rec in rooms.items() if rec.get("hidden"))
    orphans = sorted(nm for nm in rooms if known and nm not in known)
    return {"ok": True, "path": _rel(path), "digest": digest(code),
            "rooms": len(rooms), "hidden": hidden, "orphans": orphans,
            "disabled": disabled(), "touched": touched}


def _save_draft(code: str, payload: dict, role: str = "") -> dict:
    """把一处改动**累积**进草稿文件（P3）。

    与 `save()` 的区别只有一个：这里不落地，只把补丁叠起来。`null` 在草稿里保留
    原义（"撤销本机这条"），因为正式层这时候还没变 —— 等到 `commit_draft()` 才真的写。
    """
    path = draft_path(code)
    if not path:
        return {"ok": False, "error": "no_code"}
    old = _read_draft(code) or {}
    patch = dict(old.get("patch") or {})
    rooms = dict(patch.get("rooms") or {})
    for name, rec in (payload.get("rooms") or {}).items():
        key = str(name or "").strip().upper()
        if not key:
            continue
        if rec is None:
            rooms[key] = None
            continue
        clean = _clean_room(rec)
        if clean is None:
            continue
        rooms[key] = dict(rooms.get(key) or {}, **clean)
    if rooms:
        patch["rooms"] = rooms
    if "items" in payload:
        its = payload.get("items")
        if isinstance(its, dict):
            cur = dict(patch.get("items") or {})
            for iid, rec in its.items():
                key = str(iid or "").strip()
                if not key:
                    continue
                if rec is None:
                    cur[key] = None
                    continue
                base = dict(cur.get(key) or {})
                base.update({k: v for k, v in (rec or {}).items() if k != "id"})
                clean = _clean_items([dict(base, id=key)])
                if clean:
                    cur[key] = clean[0]
            patch["items"] = cur
        else:
            # 整份数组在草稿里没有意义（草稿是增量），明确拒绝而不是悄悄丢掉
            return {"ok": False, "error": "draft_needs_patch"}
    grid = _num(payload.get("grid"), 0.1, 50.0)
    if grid is not None:
        patch["grid"] = grid

    out = {"schema": SCHEMA, "code": code, "space": SPACE,
           "patch": patch, "updatedAt": _now()}
    try:
        _write(path, out)
    except OSError as exc:
        return {"ok": False, "error": "write_failed", "detail": str(exc)}

    known = room_names(code)
    ed = load(code, role) or {}
    merged_rooms = ed.get("rooms") or {}
    return {"ok": True, "draft": True, "path": _rel(path),
            "digest": digest(code), "rooms": len(merged_rooms),
            "hidden": ed.get("hidden") or [], "disabled": disabled(),
            "orphans": sorted(nm for nm in merged_rooms if known and nm not in known)}


def commit_draft(code: str, role: str = "") -> dict:
    """把草稿写进**正式用户层**，然后删掉草稿（"保存并退出"走这条）。

    实现上就是把累积的补丁原样交给 `save()` —— 补丁的语义与 `save()` 的 payload
    完全一致，所以不需要第二套合并逻辑。
    """
    code = str(code or "").strip().upper()
    if not code:
        return {"ok": False, "error": "no_code"}
    d = _read_draft(code)
    if not d:
        # 没有草稿 = 这次没改任何东西，保存是空操作（不是错误）
        return {"ok": True, "committed": False, "digest": digest(code),
                "rooms": 0, "hidden": [], "disabled": disabled(), "orphans": []}
    patch = d.get("patch") or {}
    try:
        res = save(code, patch, role)
    except Exception as exc:                   # noqa: BLE001
        return {"ok": False, "error": "commit_failed", "detail": str(exc)}
    if not res.get("ok"):
        return res
    drop_draft(code)                           # 正式层已写，草稿没有存在意义
    return dict(res, committed=True, digest=digest(code))


def drop_draft(code: str) -> dict:
    """丢掉草稿（"不保存，退出"走这条）。正式文件一个字节都不动。"""
    code = str(code or "").strip().upper()
    path = draft_path(code)
    if not path:
        return {"ok": False, "error": "no_code"}
    removed = False
    try:
        if os.path.isfile(path):
            os.remove(path)
            removed = True
    except OSError as exc:
        return {"ok": False, "error": "remove_failed", "detail": str(exc)}
    _cache.pop(path, None)
    return {"ok": True, "removed": removed, "digest": digest(code)}


def drop(code: str) -> dict:
    """删掉本机用户层（回到随包层 / 算法排布）。"""
    code = str(code or "").strip().upper()
    if not code:
        return {"ok": False, "error": "no_code"}
    path = _path(code, True)
    removed = False
    try:
        if path and os.path.isfile(path):
            os.remove(path)
            removed = True
    except OSError as exc:
        return {"ok": False, "error": "remove_failed", "detail": str(exc)}
    _cache.pop(path, None)
    # 草稿也一起清：「还原整区」如果留下草稿，重开编辑器会看到"已经被还原过"的旧改动
    dpath = draft_path(code)
    try:
        if dpath and os.path.isfile(dpath):
            os.remove(dpath)
            removed = True
    except OSError:
        pass
    _cache.pop(dpath, None)
    return {"ok": True, "removed": removed, "digest": digest(code)}


def _now() -> str:
    import datetime

    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _rel(path: str) -> str:
    """给界面看的相对路径（不把本机绝对路径漏到前端 / 日志）。"""
    try:
        from . import paths

        return os.path.relpath(path, os.path.dirname(paths.data_dir())).replace("\\", "/")
    except Exception:              # noqa: BLE001
        return os.path.basename(path)


def doc(code: str, role: str = "") -> dict:
    """编辑器读的一份完整快照（`load()` 的热路径版不动，这个只给编辑器用）。"""
    code = str(code or "").strip().upper()
    ed = load(code, role) or {"rooms": {}, "hidden": [], "items": [], "reach": [],
                              "grid": None, "files": [], "code": code}
    known = room_names(code)
    per = {}
    user_rooms: dict = {}
    bundled_items: list = []
    for user in (False, True):
        data, _mt, _size = _read(_path(code, user))
        per["user" if user else "bundled"] = int(len((data or {}).get("rooms") or {}))
        if user:
            user_rooms = dict((data or {}).get("rooms") or {})
        else:
            # 随包层的条目**删不掉**（增量层只能覆盖，没有墓碑）。编辑器据此
            # 把"删除"按钮对它们禁用，而不是让用户点一下没反应。
            bundled_items = [str(it.get("id") or "") for it in
                             ((data or {}).get("items") or []) if isinstance(it, dict)]
    # 草稿存在时，`user` 必须带上草稿的效果 —— 否则重开编辑器（或崩溃后恢复）时
    # 画布显示的是"用户层 + 草稿"，而本地真值 `userRooms` 只有用户层，
    # 下一次提交就会把草稿的改动整片抹掉。
    # 这里**不回填随包层**（与 `load()` 不同）：`user` 的语义是"本机用户层有什么"，
    # 混进随包层的条目会在保存时被复制进用户层。
    draft = _read_draft(code)
    udata, _mt, _size = _read(_path(code, True))
    uitems = {str(it.get("id") or ""): it
              for it in ((udata or {}).get("items") or []) if isinstance(it, dict)}
    if draft:
        patch = draft.get("patch") or {}
        for nm, rec in (patch.get("rooms") or {}).items():
            key = str(nm or "").strip().upper()
            if not key:
                continue
            if rec is None:
                user_rooms.pop(key, None)
                continue
            clean = _clean_room(rec)
            if clean is None:
                continue
            user_rooms[key] = dict(user_rooms.get(key) or {}, **clean)
        for iid, rec in (patch.get("items") or {}).items():
            key = str(iid or "").strip()
            if not key:
                continue
            if rec is None:
                uitems.pop(key, None)
                continue
            base = dict(uitems.get(key) or {})
            base.update({k: v for k, v in (rec or {}).items() if k != "id"})
            clean = _clean_items([dict(base, id=key)])
            if clean:
                uitems[key] = clean[0]
    user_items = list(uitems.values())

    orphans = sorted(nm for nm in (ed.get("rooms") or {}) if known and nm not in known)
    return {
        "ok": True,
        "code": code,
        "role": _role_key(role),
        "schema": SCHEMA,
        "space": SPACE,
        "grid": ed.get("grid") or 1.0,
        "rooms": ed.get("rooms") or {},
        "hidden": ed.get("hidden") or [],
        # `user` = **本机用户层**的原始房间表（未与随包层合并）。
        # 编辑器把它当"本地真值"：保存时按它算增量，绝不把随包层的条目复制进用户层。
        "user": user_rooms,
        # 本机用户层的 items（含草稿效果）：与 `user` 同一用途 —— 编辑器据此算增量。
        "userItems": user_items,
        "items": ed.get("items") or [],
        # 有没有未保存的草稿（编辑器打开时据此提示"恢复上次改动"）
        "draft": bool(ed.get("draft")),
        # 哪些条目来自随包层（`data/editmaps/`）。它们可以改、可以隐藏，但删不掉 ——
        # 增量层没有"删除随包条目"的表达（与房间只能"还原"同一个道理）。
        "bundledItems": bundled_items,
        "files": ed.get("files") or [],
        "layers": per,
        "orphans": orphans,
        "known": len(known),
        "roomSet": room_set_sig(code),
        "disabled": disabled(),
        "digest": digest(code),
        "userPath": _rel(_path(code, True)),
    }


# ------------------------------------------------------------------ 套用

def _overlaps(nodes: list[dict]) -> int:
    """粗算重叠对数（只报数，不修）。房间几十间，O(n²) 足够。"""
    boxes = []
    for n in nodes:
        try:
            boxes.append((float(n["x"]), float(n["y"]),
                          float(n["x"]) + float(n["w"]), float(n["y"]) + float(n["h"])))
        except (KeyError, TypeError, ValueError):
            continue
    eps = 0.02
    count = 0
    for i in range(len(boxes)):
        ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            bx0, by0, bx1, by1 = boxes[j]
            if (min(ax1, bx1) - max(ax0, bx0) > eps) and (min(ay1, by1) - max(ay0, by0) > eps):
                count += 1
    return count


def pinned(code: str, role: str = "") -> dict:
    """给布局用的锚点：`{房号: (x, y)}`。只取显式写了坐标的房间。

    用法是**布局之后**再钉：`settle()` 把这份表交给 `layout._relax(pinned=...)`，
    其余房间绕着它们收一遍（`build()` 本身不接收钉住名单 —— 算法排布那一步
    还不知道人工位置，也不需要知道）。
    """
    ed = load(code, role)
    if not ed:
        return {}
    out = {}
    for name, rec in ed["rooms"].items():
        if "x" in rec and "y" in rec:
            out[name] = (rec["x"], rec["y"])
    return out


def settle(layout: dict, code: str, role: str = "", rounds: int | None = None) -> dict:
    """按人工锚点重排：钉住已编辑的房间，其余房间围绕它们重新落位（P1）。

    与 `apply()` 的分工：
    * `apply` 只把坐标盖上去 —— 快（7 ms），但被挪动的房间可能压到邻居；
    * `settle` 再跑一遍带弹簧的分离 —— 慢，但结果是干净排布。

    为什么不在 `layout.build` 里做：build 末尾会把整图平移到原点，绝对坐标会被
    归一化抹掉（实测整体偏移了 (38, 26)）。所以钉住必须发生在**布局之后**。

    弹簧的目标位移取"当前算法排布里的相对偏移"：锚点被挪远时，邻居会跟着一起走，
    而不是留在原地被拉成长线。
    """
    pin = pinned(code, role)
    if not pin or not isinstance(layout, dict):
        return {"settled": 0, "pinned": 0}

    rect = {}
    for node in layout.get("nodes") or []:
        try:
            rect[str(node.get("name"))] = [float(node["x"]), float(node["y"]),
                                           float(node["w"]), float(node["h"])]
        except (KeyError, TypeError, ValueError):
            continue

    pin_here = {k: v for k, v in pin.items() if k in rect}
    if not pin_here or len(rect) < 2:
        return {"settled": 0, "pinned": len(pin_here)}

    for name, xy in pin_here.items():
        rect[name][0], rect[name][1] = float(xy[0]), float(xy[1])

    from .regmap import config as _config
    from .regmap import layout as _layout

    springs = []
    adj = set()
    deg: dict[str, int] = {}
    for edge in layout.get("edges") or []:
        a, b = str(edge.get("a") or ""), str(edge.get("b") or "")
        if a in rect and b in rect:
            springs.append((a, b, rect[b][0] - rect[a][0], rect[b][1] - rect[a][1], 1.0))
            adj.add((a, b))
            adj.add((b, a))
            deg[a] = deg.get(a, 0) + 1
            deg[b] = deg.get(b, 0) + 1

    order = list(rect)
    root = max(order, key=lambda nm: deg.get(nm, 0))
    opts = dict(_layout.DEFAULTS)
    opts.update(_config.defaults())
    if rounds is not None:
        opts["fit_rounds"] = int(rounds)

    _layout._relax(order, rect, springs, adj, opts, root, pinned=set(pin_here))

    moved = 0
    for node in layout.get("nodes") or []:
        r = rect.get(str(node.get("name")))
        if not r:
            continue
        if abs(r[0] - float(node["x"])) > 1e-9 or abs(r[1] - float(node["y"])) > 1e-9:
            moved += 1
        node["x"], node["y"] = r[0], r[1]

    stats = layout.get("stats")
    if isinstance(stats, dict):
        stats["settled"] = moved
        stats["editOverlaps"] = _overlaps(list(layout.get("nodes") or []))
    return {"settled": moved, "pinned": len(pin_here)}


def apply(layout: dict, code: str, role: str = "") -> dict:
    """把编辑坐标套到 `layout["nodes"]` 上（原地改，返回诊断）。

    只动 `x / y`：`w / h` 由 `effective_size()` 现算，存下来只会在模组更新后过期。
    找不到的房号记进 `orphan`（模组更新 / 来源未启用 / 别人的模组组合），**不删数据**。
    """
    empty = {"moved": 0, "orphan": [], "overlap": 0, "applied": False}
    if not isinstance(layout, dict):
        return empty
    ed = load(code, role)
    if not ed or not ed.get("rooms"):
        return empty

    idx = {}
    for node in layout.get("nodes") or []:
        nm = str(node.get("name") or "").strip().upper()
        if nm:
            idx[nm] = node

    moved = 0
    orphan: list[str] = []
    for name, rec in ed["rooms"].items():
        if "x" not in rec or "y" not in rec:
            continue
        node = idx.get(name)
        if node is None:
            orphan.append(name)
            continue
        node["x"] = rec["x"]
        node["y"] = rec["y"]
        node["edited"] = True
        moved += 1

    overlap = _overlaps(list(idx.values())) if moved else 0
    stats = layout.get("stats")
    if isinstance(stats, dict):
        stats["edited"] = moved
        stats["editOrphans"] = len(orphan)
        stats["editOverlaps"] = overlap
    return {"moved": moved, "orphan": orphan, "overlap": overlap, "applied": True}
