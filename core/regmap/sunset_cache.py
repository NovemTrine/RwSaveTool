"""从 Sunset 模组的排布缓存里读坐标。

**缓存长什么样**（`%LOCALAPPDATA%Low\\Videocult\\Rain World\\Sunset\\<REGION>.layout`）：

    608C133399A46A68BA1FA7D4        ← 首行是签名，Sunset 自己用来判断缓存是否还有效
    -2970,2250                      ← 之后每行 "<X>,<Y>"，是**房间中心**
    ...

单位是 **1/3 格**（`TP26→TP27` 中心距 108 = 24+8+76，V1.39 实证）；y **向上**。

⚠️ **缓存里没有房间名**，只有坐标。所以必须靠 `world_<reg>.txt` 的 `ROOMS` 顺序
对号入座。这是整件事最脆的一环：顺序错一间，后面全部错位。三道校验
（覆盖率 / 矩形重叠 / 连接表一致）就是为了挡住"顺序看起来对、其实张冠李戴"。

⚠️ 缓存只覆盖"Sunset 生成它时的那套房间"。模组后来加房/删房，缓存就整体作废
（GW 就是这个例子：135 间对我们、107 行缓存）。这种情况按不可用处理，不猜。
"""
from __future__ import annotations

import io
import json
import os

from .. import paths

# Unity 的持久化目录是 `%USERPROFILE%\AppData\LocalLow\...`，
# 注意 **LocalLow 与 Local 同级**，不是 `Local\Low`（第一次就写错在这）。
_TAIL = ("Videocult", "Rain World", "Sunset")

_OV_TOL = 0.6          # 矩形重叠判定容差（格）
# 「隐藏占位房」：缓存里没有自己的位置（Sunset 不把它们摆进图）。
# FR 有 6 间 `FR_PASAINT01..06`（Secluded Pass 的灰房），它们和主区大面积重叠——
# 把它们的重叠算进校验分，整个 FR 就会被判"顺序错"。这类房间按"没有坐标"处理，
# 交给调用方补位。判据是名字，因为数据里没有别的标记（`sub` 为空、`kind` 也是普通房）。
_GHOST_TOKENS = ("SAINT", "OFFSCREEN", "GHOST")


def _ghost(name):
    u = str(name).upper()
    return u.startswith("{") or any(t in u for t in _GHOST_TOKENS)
_MIN_COVER = 0.80      # 覆盖率下限（再低就说明缓存与当前房间集不是一套）
_MAX_OVERLAP = 2       # 允许的重叠对数（不可见房共用坐标不算）


def cache_root():
    """Sunset 缓存目录；找不到返回 None。"""
    bases = []
    prof = os.environ.get("USERPROFILE") or ""
    if prof:
        bases.append(os.path.join(prof, "AppData", "LocalLow"))
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        bases.append(os.path.join(os.path.dirname(local), "LocalLow"))
    # 也接受直接把 LocalLow 指过来的情况
    bases.append(os.environ.get("LOCALLOW") or "")
    for b in bases:
        if not b:
            continue
        d = os.path.join(b, *_TAIL)
        if os.path.isdir(d):
            return d
    return None


def available():
    """`{REGION: 坐标行数}`，供界面提示"哪些区有缓存"。"""
    root = cache_root()
    if not root:
        return {}
    out = {}
    for nm in sorted(os.listdir(root)):
        if not nm.lower().endswith(".layout"):
            continue
        p = os.path.join(root, nm)
        try:
            with io.open(p, encoding="utf-8", errors="ignore") as fh:
                n = sum(1 for ln in fh.read().split("\n")[1:] if ln.strip())
        except OSError:
            continue
        out[nm[:-7].upper()] = n
    return out


def read_layout(code):
    """读出坐标数组 `[(X, Y), ...]`（1/3 格，y 向上）；没有缓存返回 None。"""
    root = cache_root()
    if not root:
        return None
    p = os.path.join(root, "%s.layout" % str(code).upper())
    if not os.path.isfile(p):
        # 有些区文件名是小写
        for nm in os.listdir(root):
            if nm.lower() == ("%s.layout" % code).lower():
                p = os.path.join(root, nm)
                break
        else:
            return None
    try:
        with io.open(p, encoding="utf-8", errors="ignore") as fh:
            lines = [ln for ln in fh.read().split("\n") if ln.strip()]
    except OSError:
        return None
    out = []
    for ln in lines[1:]:
        f = ln.split(",")
        if len(f) < 2:
            continue
        try:
            out.append((float(f[0]), float(f[1])))
        except ValueError:
            pass
    return out or None


# ------------------------------------------------------------------ 顺序候选

def _world_order(path):
    """`world_<reg>.txt` 里 `ROOMS` 段的房间顺序。"""
    out, inside = [], False
    try:
        with io.open(path, encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                s = ln.strip()
                if not s:
                    continue
                up = s.upper()
                if up == "ROOMS":
                    inside = True
                    continue
                if up.startswith("END ROOMS"):
                    inside = False
                    continue
                if inside:
                    nm = s.split(":")[0].strip().upper()
                    if nm and nm not in out:
                        out.append(nm)
    except OSError:
        return []
    return out


def _merge(lists):
    out, seen = [], set()
    for L in lists:
        for nm in L:
            if nm not in seen:
                seen.add(nm)
                out.append(nm)
    return out


def _region_json(code):
    p = os.path.join(paths.data_dir(), "%s.json" % str(code).upper())
    if not os.path.isfile(p):
        return None
    try:
        with io.open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def order_candidates(code, rooms, data):
    """所有可能的"缓存下标 → 房间名"映射顺序。"""
    reg = str(code).lower()
    cands = []
    seen = []
    for layer in (data or {}).get("layers") or []:
        for d in ((layer.get("source") or {}).get("worldDirs") or []):
            for nm in ("world_%s.txt" % reg, "world_%s.txt" % str(code).upper()):
                p = os.path.join(str(d), reg, nm)
                if os.path.isfile(p) and p not in seen:
                    seen.append(p)
                    cands.append(("world%d" % (len(cands) + 1), _world_order(p)))
    if len(cands) > 1:
        # 多个模组各带一份 world：游戏是"按加载序叠加"，两种叠加法都试
        cands.append(("merge", _merge([c[1] for c in cands])))
        cands.append(("merge-rev", _merge([c[1] for c in reversed(cands)])))
    cands.append(("rooms", [str(r.name).upper() for r in rooms]))
    return [c for c in cands if c[1]]


# ------------------------------------------------------------------ 连接表校验

def _table_sides(code, data, size):
    """`map_<reg>.txt` 的 `Connection` 行 → 每条边的侧向（四假设，y 向上）。"""
    if not data:
        return {}
    rows = []
    for layer in data.get("layers") or []:
        for f in (layer.get("source") or {}).get("files") or []:
            nm = str(f.get("name") or "").lower()
            if not nm.startswith("map_") or nm.startswith("map_image_"):
                continue
            fp = os.path.join(str(f.get("dir") or ""), str(f.get("name") or ""))
            if not os.path.isfile(fp):
                continue
            try:
                with io.open(fp, encoding="utf-8", errors="ignore") as fh:
                    for ln in fh:
                        s = ln.strip()
                        if s.startswith("Connection"):
                            p = [x.strip() for x in s.partition(":")[2].split(",")]
                            if len(p) == 8:
                                rows.append(p)
            except OSError:
                continue
    opp = {"L": "R", "R": "L", "U": "D", "D": "U"}
    out = {}
    for p in rows:
        a, b = p[0].upper(), p[1].upper()
        sa, sb = size.get(a), size.get(b)
        if not sa or not sb:
            continue
        try:
            ux, uy = float(p[2]), float(p[3])
            vx, vy = float(p[4]), float(p[5])
        except ValueError:
            continue
        r = [ux + sb[0] - vx, sa[0] - ux + vx, sa[1] - uy + vy, uy + sb[1] - vy]
        side = "LRUD"[r.index(min(r))]
        out[(a, b)] = side
        out[(b, a)] = opp[side]
    return out


def _side_of(rect, a, b):
    ra, rb = rect.get(a), rect.get(b)
    if not ra or not rb:
        return None
    ax, ay, aw, ah = ra[0], ra[1], ra[2], ra[3]
    bx, by, bw, bh = rb[0], rb[1], rb[2], rb[3]
    dx = (bx + bw * 0.5) - (ax + aw * 0.5)
    dy = (by + bh * 0.5) - (ay + ah * 0.5)
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return None
    if abs(dx) >= abs(dy):
        return "R" if dx > 0 else "L"
    return "D" if dy > 0 else "U"


def _overlaps(rect):
    ks = list(rect)
    n = 0
    for i in range(len(ks)):
        a = rect[ks[i]]
        for j in range(i + 1, len(ks)):
            b = rect[ks[j]]
            # 不可见房（OffScreenDen / *SAINT）在缓存里共用一个坐标，那是设计如此
            if abs(a[4] - b[4]) < 1e-6 and abs(a[5] - b[5]) < 1e-6:
                continue
            if (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > _OV_TOL and
                    min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > _OV_TOL):
                n += 1
    return n


# ------------------------------------------------------------------ 主入口

def resolve(code, rooms, data=None):
    """把缓存解成 `{NAME: (中心x, 中心y)}`（**屏幕坐标，y 向下，单位格**）。

    返回 dict，含 `pos` / `cov` / `ov` / `agree` / `order` / `flip`；不可用时返回 None。
    三道校验任一不过就返回 None —— 宁可让调用方退回正常排布，也不要悄悄错位。
    """
    pos = read_layout(code)
    if not pos or not rooms:
        return None
    if data is None:
        data = _region_json(code)

    # 尺寸优先取**区域 JSON** 里的（它带 `map.w/h` 兜底，和 `Connection` 的 u/v 同源）；
    # 只拿 `rooms` 的 `r.w/r.h` 会漏掉那些"分层补丁只改了名字没写尺寸"的房间，
    # 少一处尺寸就可能让整区判成错位（SH/LM 就是这么从 0 重叠变成 26 处的）。
    size = {}
    for layer in (data or {}).get("layers") or []:
        for r in layer.get("rooms") or []:
            nm = str(r.get("name") or "").upper()
            m = r.get("map") or {}
            w = r.get("w") or m.get("w") or 0
            h = r.get("h") or m.get("h") or 0
            if nm and w and h:
                size.setdefault(nm, (float(w), float(h)))
    for r in rooms:
        nm = str(r.name).upper()
        w = getattr(r, "w", 0) or 0
        h = getattr(r, "h", 0) or 0
        if nm and w and h:
            size.setdefault(nm, (float(w), float(h)))

    table = _table_sides(code, data, size)
    cands = order_candidates(code, rooms, data)

    best = None
    for tag, names in cands:
        for sign in (-1.0, 1.0):        # y 向上 → 屏幕要取负；用连接表一致率自动判定
            rect = {}
            for i, (X, Y) in enumerate(pos):
                if i >= len(names):
                    break
                nm = names[i]
                if _ghost(nm):
                    continue
                wh = size.get(nm)
                if not wh:
                    continue
                w, h = wh
                cx = X / 3.0
                cy = sign * Y / 3.0
                rect[nm] = (cx - w / 2.0, cy - h / 2.0, w, h, X, Y)
            if not rect:
                continue
            ov = _overlaps(rect)
            cov = len(rect) / float(len(pos))
            hit = n = 0
            for (a, b), ts in table.items():
                s = _side_of(rect, a, b)
                if s:
                    n += 1
                    hit += (s == ts)
            agree = (float(hit) / n) if n else 0.0
            key = (ov > _MAX_OVERLAP, cov < _MIN_COVER, -agree, ov)
            if best is None or key < best[0]:
                best = (key, {"pos": {k: (v[0] + v[2] / 2.0, v[1] + v[3] / 2.0)
                                      for k, v in rect.items()},
                              "cov": round(cov, 3), "ov": ov,
                              "agree": round(agree, 3), "order": tag,
                              "flip": sign > 0, "rows": len(pos)})
    if best is None:
        return None
    got = best[1]
    if got["ov"] > _MAX_OVERLAP or got["cov"] < _MIN_COVER:
        return None
    return got
