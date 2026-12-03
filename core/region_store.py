"""导入区域的持久化（唯一可写位置）。

写入目标：paths.data_dir() 下的 <CODE>.json

数据结构（schema 3）：一个区域 = 多条「来源层」
    layers[0]  基础层：官方文件（原版 / DLC），没有官方文件时就是模组自己的完整定义
    layers[1:] 附加层：模组对该区域追加/覆盖的房间（典型是 GATE_RF_GW 这种连接房间）

schema 3 相对 2 只多一个字段：rooms[].connections（保序出口表，含 None 空位），
仅对"有 world 文件依据"的房间存在。旧文件没有它也能读。

为什么要分层（2026-10-31 修订）：
    模组可以给原版区域的地图**添加**房间，用来把原版区域和模组区域连起来。
    因此「这个区域有多少房间」有两个答案：
        只看源文件   → base
        加上附加区域 → base ∪ addons
    完成度必须两者都能算，并且能一键切换。

覆盖语义：
    同一 layer id 重复导入 = 该层整条覆盖（另一层的房间不受影响）
    新层房间数 < 旧层 70% → 调用方应二次确认（would_shrink）
    用户手工补充的中文名 / 备注存 _overrides.json，不随覆盖丢失
"""

from __future__ import annotations

import json
import os
import struct
import time
from typing import Any

from . import paths, room_cache, sources

OVERRIDES_FILE = "_overrides.json"
# 区域数据 schema：
#   1 = 单层（rooms 直接在顶层）
#   2 = layers 数组（多来源叠加）
#   3 = 在 2 之上加「保序出口表」rooms[].connections（含 DISCONNECTED 空位 None）
#   4 = 在 3 之上加「出口编号」rooms[].exits（[{x,y,to}]）+ rooms[].exitNumbering
#       （"ok" | "truncated"），并让 source 记录 modify 补丁目录（source.overridePaths）
#   5 = 在 4 之上加「条件改写」layers[].conditionalLinks（CONDITIONAL LINKS 的四列行）：
#       [{actors:[角色], room:房号, exit:槽位下标|null, old:房号|null, to:房号|"DISCONNECTED"}]
#       语义 = 在该角色下，`room` 的第 `exit` 号出口改接到 `to`；`exit` 是 **0 基**，
#       与 rooms[].connections / rooms[].exits 同一槽位。空槽（connections[i] == null）
#       表示"原来没连"，消费侧只加不删。`exit == null` 时用 `old` 现查槽位。
# 注意 3/4/5 都是**纯增字段**：旧文件没有 connections/exits/conditionalLinks 也能读，
# 但**不要**用 neighbors 反推顺序 —— neighbors 在写入时已排序、且去过重，反推会把错编号
# 写进用户数据（P0/P0.5）；条件改写同理，必须按槽位而不是按邻居表落。
SCHEMA = 5


def _region_path(code: str) -> str:
    return os.path.join(paths.data_dir(), f"{code.upper()}.json")


def _read_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path: str, data: Any) -> bool:
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


# --------------------------------------------------------------------------
# 内置对照表
# --------------------------------------------------------------------------
_builtin_cache: dict[str, dict] | None = None


def builtin_regions() -> dict[str, dict]:
    global _builtin_cache
    if _builtin_cache is not None:
        return _builtin_cache
    data = _read_json(paths.builtin_region_map_path()) or {}
    entries = data.get("entries") or []
    out: dict[str, dict] = {}
    for entry in entries:
        abbr = str(entry.get("abbr", "")).upper()
        if abbr:
            out[abbr] = {"zh": entry.get("zh"), "en": entry.get("en")}
    _builtin_cache = out
    return out


# --------------------------------------------------------------------------
# 覆盖文件（用户手工字段）
# --------------------------------------------------------------------------
def overrides() -> dict[str, dict]:
    data = _read_json(os.path.join(paths.data_dir(), OVERRIDES_FILE))
    return data if isinstance(data, dict) else {}


def set_override(code: str, patch: dict) -> dict:
    data = overrides()
    key = code.upper()
    current = dict(data.get(key) or {})
    for name, value in (patch or {}).items():
        if value in (None, ""):
            current.pop(name, None)
        else:
            current[name] = value
    if current:
        data[key] = current
    else:
        data.pop(key, None)
    _write_json(os.path.join(paths.data_dir(), OVERRIDES_FILE), data)
    return data


# --------------------------------------------------------------------------
# PNG 尺寸（只读文件头 33 字节）
# --------------------------------------------------------------------------
def png_size(path: str | None) -> tuple[int, int] | None:
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            head = fh.read(33)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    try:
        width, height = struct.unpack(">II", head[16:24])
    except struct.error:
        return None
    return int(width), int(height)


# --------------------------------------------------------------------------
# schema 迁移：把 v1（单层）升级成 v2（layers）
# --------------------------------------------------------------------------
def _layer_from_v1(data: dict) -> dict:
    source = data.get("source") or {}
    kind = "official" if source.get("kind") == "official" else "mod"
    layer_id = source.get("packId") or (
        f"mod:{source.get('modId')}" if source.get("modId") else "mod:unknown"
    )
    if kind == "mod" and source.get("modId"):
        layer_id = f"mod:{source['modId']}"
    return {
        "id": layer_id,
        "kind": kind,
        "label": source.get("packLabel") or source.get("modName") or "已导入数据",
        "order": 0 if kind == "official" else 100,
        "displayName": data.get("displayName"),
        "rooms": data.get("rooms") or [],
        "variants": data.get("variants") or {},
        "map": data.get("map") or {},
        "stats": data.get("stats") or {},
        "subregions": data.get("subregions") or [],
        "source": source,
    }


def _normalize(data: dict) -> dict:
    """把任意版本的记录统一成 schema 3（v1 单层 → v2 layers → v3 保序出口表）。"""
    if not isinstance(data, dict):
        return {}
    data = dict(data)
    layers = data.get("layers")
    if not isinstance(layers, list) or not layers:
        v1 = _layer_from_v1(data)
        layers = [v1]
        for key in ("rooms", "map", "stats", "variants", "subregions", "displayName"):
            data.pop(key, None)
        data.pop("source", None)
    data["layers"] = layers
    data["schema"] = SCHEMA
    # v3 的 rooms[].connections：只做类型规整（大写 + None 占位），
    # 缺失就让它继续缺失 —— 绝不拿 neighbors 兜底伪造顺序。
    for layer in layers:
        for room in (layer.get("rooms") or ()):
            if not isinstance(room, dict) or "connections" not in room:
                continue
            conns = room.get("connections")
            if not isinstance(conns, list):
                room.pop("connections", None)
                continue
            room["connections"] = [(str(c).upper() if c else None) for c in conns]
    # v5 的 layers[].conditionalLinks：类型规整（角色/房号大写、exit 转 int、去坏项）。
    # 这里**只清理格式**，不判对错（引用不存在的房号交给消费侧忽略，导入器另记账）。
    for layer in layers:
        links = layer.get("conditionalLinks")
        if not isinstance(links, list):
            layer.pop("conditionalLinks", None)
            continue
        clean = []
        for item in links:
            if not isinstance(item, dict):
                continue
            actors = [str(a).strip().upper() for a in (item.get("actors") or [])
                      if str(a).strip()]
            room = str(item.get("room") or "").strip().upper()
            to = str(item.get("to") or "").strip().upper()
            if not actors or not room or not to:
                continue
            raw_exit = item.get("exit")
            try:
                exit_idx = int(raw_exit) if raw_exit is not None else None
            except (TypeError, ValueError):
                exit_idx = None
            old = str(item.get("old") or "").strip().upper() or None
            entry = {"actors": actors, "room": room, "to": to}
            # `n`（原文的「第几个空口」）必须原样留着：新旧数据的 `exit` 同名不同义，
            # 少了 `n` 就分不清"这条是按新口径算的"还是"旧数据里的绝对下标"。
            raw_n = item.get("n")
            if raw_n is not None:
                try:
                    entry["n"] = int(raw_n)
                except (TypeError, ValueError):
                    pass
            if exit_idx is not None:
                entry["exit"] = exit_idx
            elif old:
                entry["old"] = old
            else:
                continue          # 既没有槽位也没有原目标，无从落地
            clean.append(entry)
        if clean:
            layer["conditionalLinks"] = clean
        else:
            layer.pop("conditionalLinks", None)
        # 导入时因"第 N 个空口不存在"被丢弃的改写：留着给界面/回归看，别悄悄没了
        dropped = layer.get("conditionalLinksDropped")
        if isinstance(dropped, list) and dropped:
            layer["conditionalLinksDropped"] = [
                dict(x) for x in dropped if isinstance(x, dict)
            ]
        else:
            layer.pop("conditionalLinksDropped", None)
    # 排序：official 在前，其余按 order / id
    data["layers"].sort(key=lambda l: (0 if l.get("kind") == "official" else 1,
                                       int(l.get("order") or 0), str(l.get("id") or "")))
    return data


# --------------------------------------------------------------------------
# 装饰：底图可用性、漂移、中文名
# --------------------------------------------------------------------------
def _check_drift(layer: dict) -> list[str]:
    source = layer.get("source") or {}
    region_dir = source.get("path")
    if not region_dir:
        return []
    drift: list[str] = []
    for item in source.get("files") or []:
        # schema 4 起每项自带 dir（基准目录与 modify 目录可能混读）
        candidate = os.path.join(item.get("dir") or region_dir, item.get("name", ""))
        try:
            stat = os.stat(candidate)
            if stat.st_size != item.get("size") or int(stat.st_mtime) != item.get("mtime"):
                drift.append(item.get("name"))
        except OSError:
            drift.append(item.get("name"))
    return drift


def _decorate(region: dict, ov: dict | None = None) -> dict:
    region = _normalize(region)
    builtin = builtin_regions()
    code = str(region.get("code", "")).upper()
    region["code"] = code
    override = (ov or {}).get(code) or {}
    info = builtin.get(code) or {}
    region["nameZh"] = override.get("nameZh") or region.get("nameZh") or info.get("zh")
    region["nameEn"] = region.get("displayName") or info.get("en")
    region["note"] = override.get("note")

    has_official = False
    has_world = False
    kept_layers = []
    src_reg = sources.registry_enabled()
    for layer in region["layers"]:
        map_info = layer.get("map") or {}
        image_path = map_info.get("imagePath")
        available = bool(image_path) and os.path.isfile(image_path)
        map_info["available"] = available
        if available and not map_info.get("width"):
            size = png_size(image_path)
            if size:
                map_info["width"], map_info["height"] = size
        layer["map"] = map_info
        layer["driftFiles"] = _check_drift(layer)
        layer["upToDate"] = not layer["driftFiles"]
        stats = layer.get("stats") or {}
        layer["rooms"] = layer.get("rooms") or []
        layer["roomCount"] = len(layer["rooms"])
        layer["shelters"] = sum(1 for r in layer["rooms"] if r.get("shelter"))
        layer["gates"] = sum(1 for r in layer["rooms"] if r.get("gate"))
        layer["hasMap"] = bool(available)
        # 丢掉「既没有房间也没有底图」的空层（早前测试残留 / 误写入）
        if not layer["rooms"] and not available:
            continue
        if layer.get("kind") == "official":
            has_official = True
        if stats.get("hasWorldFile"):
            has_world = True
        # 层 ↔ 来源：一一对应，界面按来源点亮/熄灭
        layer_id = str(layer.get("id") or "")
        entry = src_reg.get(layer_id) or {}
        layer["sourceId"] = layer_id
        layer["sourceKind"] = sources.kind_of(layer_id, layer.get("kind"))
        layer["sourceName"] = (
            entry.get("name")
            or layer.get("label")
            or sources.default_name(layer_id, layer.get("kind"))
        )
        layer["enabled"] = bool(entry.get("enabled", True))
        # №8 折叠：`dupOf` 非空 = 这一层与某个官方层内容重复（被默认熄灭）
        layer["dupOf"] = entry.get("dupOf")
        layer["aka"] = sources.aka_of(layer_id)
        # 层级「仅地图」：有地图但没有 world 文件，房间清单不完整
        layer["mapOnly"] = not bool(stats.get("hasWorldFile"))
        # 该层带的地图变体（圣徒 / 矛大师 / 工匠……）：只存矩形与底图路径
        variants = layer.get("variants") or {}
        layer["variantSuffixes"] = sorted(variants.keys())
        layer["variantCount"] = len(variants)
        kept_layers.append(layer)
    if not kept_layers:
        kept_layers = region["layers"][:1]
    region["layers"] = kept_layers

    # 记录级派生字段
    enabled_layers = [l for l in region["layers"] if l.get("enabled")]
    base = (enabled_layers or region["layers"])[0]
    base_names = {str(r.get("name", "")).upper() for r in base.get("rooms") or []}
    addon_names: set[str] = set()
    for layer in region["layers"]:
        if layer is base:
            continue
        addon_names |= {str(r.get("name", "")).upper() for r in layer.get("rooms") or []}
    region["baseLayerId"] = base.get("id")
    region["baseRooms"] = len(base_names)
    # addonRooms 是其它层的原始条数；addonNewRooms 才是「相对基准层真正新增的房间」
    region["addonRooms"] = sum(
        (l.get("roomCount") or 0) for l in region["layers"] if l is not base
    )
    region["addonNewRooms"] = len(addon_names - base_names)
    region["unionRooms"] = len(base_names | addon_names)
    region["officialAvailable"] = has_official
    # 每个来源一条记录，界面按这个列表纵向排开
    region["sourceList"] = [
        {
            "id": l.get("sourceId") or l.get("id"),
            "name": l.get("sourceName"),
            "kind": l.get("sourceKind"),
            "enabled": bool(l.get("enabled")),
            "rooms": l.get("roomCount"),
            "shelters": l.get("shelters"),
            "gates": l.get("gates"),
            "hasMap": l.get("hasMap"),
            "mapOnly": l.get("mapOnly"),
            "dupOf": l.get("dupOf"),
            "aka": l.get("aka"),
            "mapWidth": (l.get("map") or {}).get("width"),
            "mapHeight": (l.get("map") or {}).get("height"),
            "upToDate": l.get("upToDate"),
        }
        for l in region["layers"]
    ]
    # 点亮且有完整清单的来源并集房间数（真正参与计算的分母）
    active: set[str] = set()
    active_ids = []
    for layer in kept_layers:
        if not layer.get("enabled") or layer.get("mapOnly"):
            continue
        active_ids.append(layer.get("sourceId") or layer.get("id"))
        active |= {str(r.get("name", "")).upper() for r in layer.get("rooms") or []}
    region["activeSources"] = active_ids
    region["activeRooms"] = len(active)
    # 条件房间（EXCLUSIVEROOM / HIDEROOM）：只为某个角色存在、或对某个角色隐藏
    cond_rooms: set[str] = set()
    story_rooms: set[str] = set()
    variant_suffixes: set[str] = set()
    for layer in region["layers"]:
        variant_suffixes |= set((layer.get("variants") or {}).keys())
        for room in layer.get("rooms") or []:
            name = str(room.get("name", "")).upper()
            if room.get("exclusive") or room.get("hidden"):
                cond_rooms.add(name)
            if room.get("conditional"):
                story_rooms.add(name)
    region["conditionalRooms"] = len(cond_rooms | story_rooms)
    region["conditionalList"] = sorted(cond_rooms | story_rooms)[:40]
    region["storyConditionalRooms"] = len(story_rooms)
    region["variants"] = sorted(variant_suffixes)
    # 所有来源都只有地图、没有 world 文件 → 房间清单不完整，不能当分母
    region["partial"] = bool(region["layers"]) and not has_world
    region["map"] = base.get("map") or {}
    region["mapUpToDate"] = base.get("upToDate", True)
    region["driftFiles"] = base.get("driftFiles") or []
    region["stats"] = base.get("stats") or {}
    region["source"] = base.get("source") or {}
    return region


def get_region(code: str) -> dict | None:
    data = _read_json(_region_path(code))
    if not isinstance(data, dict):
        return None
    return _decorate(data, overrides())


def all_regions() -> dict[str, dict]:
    out: dict[str, dict] = {}
    directory = paths.data_dir()
    try:
        names = os.listdir(directory)
    except OSError:
        return out
    ov = overrides()
    for name in names:
        if not name.lower().endswith(".json") or name.startswith("_"):
            continue
        data = _read_json(os.path.join(directory, name))
        if not isinstance(data, dict):
            continue
        code = str(data.get("code") or name[:-5]).upper()
        out[code] = _decorate(data, ov)
    return out


# --------------------------------------------------------------------------
# 写入
# --------------------------------------------------------------------------
def would_shrink(region: dict, threshold: float = 0.7) -> dict | None:
    """新层的数据是否明显小于同 id 的已有层。"""
    layer = region.get("layer") or {}
    layer_id = layer.get("id")
    code = str(region.get("code", "")).upper()
    existing = get_region(code)
    if not existing or not layer_id:
        return None
    old_layer = next((l for l in existing["layers"] if l.get("id") == layer_id), None)
    if not old_layer:
        return None
    old = int(old_layer.get("roomCount") or 0)
    new = len(region.get("rooms") or [])
    if old and new and new < old * threshold:
        return {"code": code, "layer": layer_id, "old": old, "new": new, "ratio": round(new / old, 2)}
    return None


def save_region(region: dict, force: bool = False) -> dict:
    """写入一个层。region 里必须带 layer={id,kind,label,order}。"""
    sources.invalidate_duplicates()      # 层变了，№8 的等价层判定要重算
    code = str(region.get("code", "")).upper()
    if not code:
        return {"ok": False, "error": "区域代码为空"}
    layer_meta = dict(region.get("layer") or {})
    if not layer_meta.get("id"):
        return {"ok": False, "error": f"{code}: 缺少 layer.id"}
    layer_meta.setdefault("kind", "mod")
    layer_meta.setdefault("label", "已导入数据")
    layer_meta.setdefault("order", 0 if layer_meta["kind"] == "official" else 100)
    # 导入时填写的来源名优先；但「Mod」这类占位名不用，保留数据自带的原始名（模组名）
    if layer_meta.get("sourceName"):
        if sources.is_generic(layer_meta["sourceName"]):
            layer_meta.pop("sourceName", None)
        else:
            layer_meta["label"] = layer_meta["sourceName"]

    shrink = None if force else would_shrink(region)
    if shrink:
        return {
            "ok": False,
            "needConfirm": True,
            "shrink": shrink,
            "error": f"{code}: 新数据 {shrink['new']} 间 < 已有 {shrink['old']} 间，需确认覆盖",
        }

    new_layer = {
        "id": layer_meta["id"],
        "kind": layer_meta["kind"],
        "label": layer_meta["label"],
        "order": layer_meta["order"],
        "displayName": region.get("displayName"),
        "rooms": region.get("rooms") or [],
        "variants": region.get("variants") or {},
        "map": region.get("map") or {},
        "stats": region.get("stats") or {},
        "subregions": region.get("subregions") or [],
        "source": dict(region.get("source") or {}),
    }
    # schema 5：条件改写（CONDITIONAL LINKS 四列行）。空列表不落盘，省得旧区多一串 []。
    links = region.get("conditionalLinks")
    if links:
        new_layer["conditionalLinks"] = links
    new_layer["source"]["importedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    existing = _normalize(_read_json(_region_path(code)) or {"code": code})
    layers = [l for l in existing.get("layers") or [] if l.get("id") != new_layer["id"]]
    layers.append(new_layer)
    # 条件改写的落点：**在这里换算**，因为到这一步该区域的所有层才齐
    # （改写引用的房间常常住在别的层：`GW_PA01` 就不在 far_shore 那一层里）。
    resolve_links_in_layers(layers)

    record = {
        "schema": SCHEMA,
        "code": code,
        "displayName": region.get("displayName") or existing.get("displayName"),
        "nameZh": existing.get("nameZh"),
        "layers": layers,
    }
    record = _normalize(record)

    ok = _write_json(_region_path(code), record)
    if not ok:
        return {"ok": False, "error": f"{code}: 写入失败（目录不可写）"}
    # 数据变了，这区所有房间渲染图都必须作废：房间文件的 mtime 只能发现几何变化，
    # 而调色板/设置模板是另一份文件，改了不会动房间文件的 mtime。
    room_cache.purge_region(code)
    # 层写入成功 → 保证来源注册表里也有它
    src = sources.ensure(new_layer["id"], new_layer["kind"], new_layer.get("label"))
    return {
        "ok": True,
        "code": code,
        "layer": new_layer["id"],
        "label": new_layer.get("label"),
        "kind": new_layer.get("kind"),
        "rooms": len(new_layer.get("rooms") or []),
        "stats": new_layer.get("stats"),
        "path": _region_path(code),
    }

def merged_connections(layers: list[dict]) -> dict[str, list]:
    """按层序合并出每间房**最终生效**的 `connections`（高 order 的非空值覆盖低层）。

    口径必须和 `regmap.model._merge_layers()` 一致：同一个房号在多层出现时，
    后装配的那层说了算。条件改写的"第 N 个空口"只能对着这张表数，
    对着单层的半张表数会数错（门房尤其明显：槽位是跨区域合并出来的）。
    """
    out: dict[str, list] = {}
    for layer in sorted(layers or [], key=lambda L: int(L.get("order") or 0)):
        for room in layer.get("rooms") or []:
            if not isinstance(room, dict):
                continue
            conns = room.get("connections")
            if conns:
                out[str(room.get("name") or "").strip().upper()] = list(conns)
    return out


def resolve_links_in_layers(layers: list[dict]) -> int:
    """把各层 `conditionalLinks` 的 `n`（第几个空口）换算成真实槽位下标。

    只在**该区域所有层都拼好之后**调用（`save_region` 的落盘前一步），返回丢弃条数。
    幂等：已经有 `exit` 的（旧数据 / 上次算过的）原样跳过，重复调用不会漂移。
    """
    from .mod_importer import resolve_conditional_slots   # 避免顶层循环依赖

    merged = merged_connections(layers)
    rooms = [{"name": name, "connections": conns} for name, conns in merged.items()]
    dropped = 0
    for layer in layers or []:
        links = layer.get("conditionalLinks") or []
        if not links:
            layer.pop("conditionalLinksDropped", None)
            continue
        bad = resolve_conditional_slots(links, rooms)
        if bad:
            layer["conditionalLinksDropped"] = bad
            dropped += len(bad)
        else:
            layer.pop("conditionalLinksDropped", None)
    return dropped


def save_regions(regions: list[dict], force: bool = False) -> dict:
    saved, failed, needs = [], [], []
    for region in regions or []:
        result = save_region(region, force=force)
        if result.get("ok"):
            saved.append(result)
        elif result.get("needConfirm"):
            needs.append(result)
        else:
            failed.append(result)
    return {"ok": not failed, "saved": saved, "failed": failed, "needsConfirm": needs}


def delete_region(code: str) -> dict:
    sources.invalidate_duplicates()
    path = _region_path(code)
    try:
        if os.path.isfile(path):
            os.remove(path)
            room_cache.purge_region(code)
            return {"ok": True, "code": code.upper()}
        return {"ok": False, "error": "该区域没有导入数据"}
    except OSError as exc:
        return {"ok": False, "error": str(exc)}


def delete_layer(code: str, layer_id: str) -> dict:
    """只删某一层；删空了就删文件。"""
    sources.invalidate_duplicates()
    code = code.upper()
    data = _read_json(_region_path(code))
    if not isinstance(data, dict):
        return {"ok": False, "error": "该区域没有导入数据"}
    record = _normalize(data)
    remaining = [l for l in record["layers"] if l.get("id") != layer_id]
    if len(remaining) == len(record["layers"]):
        return {"ok": False, "error": f"没有这一层：{layer_id}"}
    if not remaining:
        return delete_region(code)
    record["layers"] = remaining
    _write_json(_region_path(code), _normalize(record))
    room_cache.purge_region(code)      # 少了一层，房间的来源/调色板都可能变
    return {"ok": True, "code": code, "layer": layer_id}


# --------------------------------------------------------------------------
# 按来源删除（S3）
#
# 模组的数据是按「区域」存的：SB.json 里躺着 14 个不同来源的层。所以「删掉某个模组」
# 不能只删一个文件 —— District4B 实测分布在 35 个层里，只删 SB 那一层，地图上到处
# 都还留着 SB_4B 这种残影。
#
# 匹配口径：前端传的是注册表 id（`mod:District4B`），层里的 source.modId 是裸的
# `District4B`，两种都认；`official:base` 这类没有 modId，直接比 layer.id。
# --------------------------------------------------------------------------

def _layer_source_id(layer: dict) -> str:
    src = layer.get("source") or {}
    mod_id = str(src.get("modId") or "").strip()
    return mod_id


def _source_match(layer: dict, source_id: str) -> bool:
    sid = str(source_id or "").strip()
    if not sid:
        return False
    lid = str(layer.get("id") or "").strip()
    if lid and lid.lower() == sid.lower():
        return True
    mod_id = _layer_source_id(layer)
    if not mod_id:
        return False
    bare = sid.split(":", 1)[-1]
    return mod_id.lower() in {sid.lower(), bare.lower()}


def _plan_source_delete(source_id: str) -> dict:
    """只算不删：这个来源出现在哪些区域 / 哪些层 / 多少间房，删完哪些区域会变空。"""
    hits: list[dict] = []
    layer_count = 0
    room_count = 0
    empty_after: list[str] = []
    for code, region in all_regions().items():
        layers = region.get("layers") or []
        mine = [l for l in layers if _source_match(l, source_id)]
        if not mine:
            continue
        rooms = [str((r or {}).get("name") or "").upper()
                 for l in mine for r in (l.get("rooms") or [])]
        hits.append({
            "code": code,
            "layers": [l.get("id") for l in mine],
            "layerNames": [l.get("label") or l.get("id") for l in mine],
            "rooms": len([r for r in rooms if r]),
            "roomNames": [r for r in rooms if r],
        })
        layer_count += len(mine)
        room_count += len([r for r in rooms if r])
        if len(mine) == len(layers):
            empty_after.append(code)
    return {
        "sourceId": source_id,
        "regions": hits,
        "layerCount": layer_count,
        "roomCount": room_count,
        "emptyRegions": sorted(empty_after),
    }


def preview_source_delete(source_id: str) -> dict:
    sources.invalidate_duplicates()
    plan = _plan_source_delete(source_id)
    if not plan["layerCount"]:
        return {"ok": False, "error": "没有找到这个来源的数据", **plan}
    return {"ok": True, **plan}


def delete_source(source_id: str, clean_refs: bool = True) -> dict:
    """删掉某个来源在**所有区域**里的层，并清掉指向「被删房间」的引用。

    引用清理只针对「删完之后全库都不存在的房间名」（`removed`），不是「所有解析不到
    目标的引用」—— 后者会在「只导入了一部分模组」时误伤：SB 里指向 GW 的连接本来
    合法，只是 GW 还没导入，一扫就删干净了，补导也回不来。

    `_sources.json` 里的注册项**保留**（主人 20:17 拍板）：重导时若模组目录还在，
    它会自己回来；想彻底消失要手动清注册项。
    """
    plan = _plan_source_delete(source_id)
    if not plan["layerCount"]:
        return {"ok": False, "error": "没有找到这个来源的数据", **plan}

    regions = all_regions()
    # 删完之后还剩哪些房间（跨区域全局判断，避免误删别的来源也定义了的同名房间）
    remaining: set[str] = set()
    for code, region in regions.items():
        for layer in region.get("layers") or []:
            if _source_match(layer, source_id):
                continue
            for room in layer.get("rooms") or []:
                name = str((room or {}).get("name") or "").upper()
                if name:
                    remaining.add(name)

    removed: set[str] = set()
    for code, region in regions.items():
        for layer in region.get("layers") or []:
            if not _source_match(layer, source_id):
                continue
            for room in layer.get("rooms") or []:
                name = str((room or {}).get("name") or "").upper()
                if name and name not in remaining:
                    removed.add(name)

    written = 0
    dropped_regions: list[str] = []
    refs = 0
    for code, region in regions.items():
        layers = region.get("layers") or []
        keep = [l for l in layers if not _source_match(l, source_id)]
        if len(keep) == len(layers):
            continue
        if not keep:
            path = _region_path(code)
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass
            room_cache.purge_region(code)
            dropped_regions.append(code)
            continue
        if clean_refs and removed:
            for layer in keep:
                refs += _strip_refs(layer, removed)
        region["layers"] = keep
        _write_json(_region_path(code), _normalize(region))
        room_cache.purge_region(code)     # 这一区少了一个来源，房间与引用都变了
        written += 1

    return {
        "ok": True,
        "sourceId": source_id,
        "layers": plan["layerCount"],
        "rooms": plan["roomCount"],
        "regions": written,
        "droppedRegions": dropped_regions,
        "refs": refs,
        "removedRooms": len(removed),
    }


def _strip_refs(layer: dict, removed: set[str]) -> int:
    """把这一层里指向 removed 的邻居 / 连接 / 出口去向清掉。

    `connections` 里 None 是 DISCONNECTED 的占位（出口编号要留），只删字符串命中项；
    `exits[].to` 置 None 而不是删元素，编号位置必须保留。
    """
    n = 0
    for room in layer.get("rooms") or []:
        if not isinstance(room, dict):
            continue
        nb = room.get("neighbors")
        if isinstance(nb, list):
            kept = [x for x in nb if str(x).upper() not in removed]
            n += len(nb) - len(kept)
            room["neighbors"] = kept
        conn = room.get("connections")
        if isinstance(conn, list):
            kept = []
            for x in conn:
                if x is None:
                    kept.append(None)
                elif str(x).upper() in removed:
                    n += 1
                else:
                    kept.append(x)
            room["connections"] = kept
        for ex in room.get("exits") or []:
            if not isinstance(ex, dict):
                continue
            to = ex.get("to")
            if to is not None and str(to).upper() in removed:
                ex["to"] = None
                n += 1
    return n


# --------------------------------------------------------------------------
# 给前端用的精简列表
# --------------------------------------------------------------------------
def summary() -> list[dict]:
    out = []
    for code, region in sorted(all_regions().items()):
        layers = []
        for layer in region["layers"]:
            layers.append(
                {
                    "id": layer.get("id"),
                    "kind": layer.get("kind"),
                    "label": layer.get("label"),
                    "sourceId": layer.get("sourceId") or layer.get("id"),
                    "sourceName": layer.get("sourceName") or layer.get("label"),
                    "sourceKind": layer.get("sourceKind") or layer.get("kind"),
                    "enabled": bool(layer.get("enabled", True)),
                    "mapOnly": bool(layer.get("mapOnly")),
                    # №8：区域数据弹窗要显示「重复·已折叠」徽标
                    "dupOf": layer.get("dupOf"),
                    "aka": layer.get("aka"),
                    # №8：区域数据弹窗要显示「重复·已折叠」徽标
                    "dupOf": layer.get("dupOf"),
                    "aka": layer.get("aka"),
                    "rooms": layer.get("roomCount"),
                    "shelters": layer.get("shelters"),
                    "gates": layer.get("gates"),
                    "hasMap": layer.get("hasMap"),
                    "mapWidth": (layer.get("map") or {}).get("width"),
                    "mapHeight": (layer.get("map") or {}).get("height"),
                    "hasWorldFile": bool((layer.get("stats") or {}).get("hasWorldFile")),
                    "upToDate": layer.get("upToDate"),
                    "unlistedRoomFiles": (layer.get("stats") or {}).get("unlistedRoomFiles"),
                }
            )
        base = region["layers"][0]
        out.append(
            {
                "code": code,
                "nameZh": region.get("nameZh"),
                "nameEn": region.get("nameEn"),
                "layers": layers,
                "sourceList": region.get("sourceList") or [],
                "activeSources": region.get("activeSources") or [],
                "activeRooms": region.get("activeRooms"),
                "baseRooms": region.get("baseRooms"),
                "addonRooms": region.get("addonRooms"),
                "addonNewRooms": region.get("addonNewRooms"),
                "unionRooms": region.get("unionRooms"),
                "officialAvailable": region.get("officialAvailable"),
                "partial": region.get("partial"),
                # 兼容旧界面字段
                "rooms": base.get("roomCount"),
                "shelters": base.get("shelters"),
                "gates": base.get("gates"),
                "hasMap": base.get("hasMap"),
                "mapWidth": (base.get("map") or {}).get("width"),
                "mapHeight": (base.get("map") or {}).get("height"),
                "modName": (base.get("source") or {}).get("modName")
                or (base.get("source") or {}).get("packLabel"),
                "modVersion": (base.get("source") or {}).get("modVersion"),
                "importedAt": (base.get("source") or {}).get("importedAt"),
                "upToDate": base.get("upToDate"),
                "driftFiles": base.get("driftFiles"),
                "path": (base.get("source") or {}).get("path"),
            }
        )
    return out
