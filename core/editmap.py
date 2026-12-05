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
仍不做：items 渲染、导入导出（P3 / P6）。渲染层（`svg.py`）一行没动：
改完 `nodes[].x/y` 重新 `build_svg`，连线会自动重锚。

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


def _path(code: str, user: bool) -> str:
    code = str(code or "").strip().upper()
    if not code:
        return ""
    return os.path.join(user_dir() if user else _bundled_dir(), code + ".json")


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
    for user in (False, True):
        path = _path(code, user)
        if not path:
            continue
        _data, mt, size = _read(path)
        if not mt and not size:
            continue
        found = True
        h.update(("%s|%d|%d\n" % ("u" if user else "b", mt, size)).encode())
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


def load(code: str, role: str = "") -> dict | None:
    """两层合并后的编辑数据。`None` = 没有任何可用的编辑文件。

    返回：`rooms / hidden / items / reach / grid / files / schema`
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

    for user in (False, True):
        path = _path(code, user)
        data, mt, _size = _read(path)
        if data is None:
            continue
        files.append(("user:" if user else "bundled:") + os.path.basename(path))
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

    role_key = _role_key(role)
    if role_key:
        for user in (False, True):
            data, _mt, _size = _read(_path(code, user))
            if data is None:
                continue
            ov = (data.get("roles") or {}).get(role_key)
            if not isinstance(ov, dict):
                continue
            _merge_rooms(rooms, ov.get("rooms"))
            _merge_items(items, ov.get("items"))
            for nm in ov.get("reach") or []:
                nm = str(nm or "").strip().upper()
                if nm:
                    reach.append(nm)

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
    """文本框 / 子区域地名（P3 才渲染，P2 只保证不被写坏）。"""
    out = []
    for i, it in enumerate(items if isinstance(items, (list, tuple)) else []):
        if not isinstance(it, dict):
            continue
        rec = {k: v for k, v in it.items() if k in
               ("id", "kind", "text", "sub", "anchor", "side", "dx", "dy", "size", "show")}
        rec["id"] = str(rec.get("id") or "#%d" % i)
        rec["kind"] = str(rec.get("kind") or "text")
        if rec.get("text") is None:
            rec["text"] = ""
        rec["text"] = str(rec["text"])[:200]
        for k in ("dx", "dy", "size"):
            if k in rec:
                v = _num(rec[k])
                if v is None:
                    rec.pop(k)
                else:
                    rec[k] = v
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


def save(code: str, payload: dict, role: str = "") -> dict:
    """把编辑结果写进**用户层**（`region_data/_editmaps/<CODE>.json`）。

    `payload` 只带"这次真的改过的房间"，不是整份文档：

        {"rooms": {"GW_A01": {"x": 1.0, "y": 2.0}, "GW_A02": {"hidden": true},
                   "GW_A03": null},          ← null = 删掉本机对它的改动（回到算法/随包层）
         "items": [...],                     ← 省略则不动（P2 编辑器暂不写）
         "grid": 1.0}

    为什么不是整份覆盖：用户层是**增量**层。整份覆盖会把随包层里已有的条目在用户层
    复制一遍，之后随包层更新就再也透不过来（用户层赢）。

    返回 `{ok, path, digest, rooms, hidden, disabled, orphans}`。
    """
    code = str(code or "").strip().upper()
    if not code:
        return {"ok": False, "error": "no_code"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "bad_payload"}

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
        doc["items"] = _clean_items(payload.get("items"))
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
    for user in (False, True):
        data, _mt, _size = _read(_path(code, user))
        per["user" if user else "bundled"] = int(len((data or {}).get("rooms") or {}))
        if user:
            user_rooms = dict((data or {}).get("rooms") or {})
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
        "items": ed.get("items") or [],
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

    布局拿到它就把这些房间钉住，其余房间绕着它们摆（见 `layout.build` 的 `pinned`）。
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
