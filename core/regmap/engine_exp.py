"""实验引擎（`engine="exp"`）：把 V1.32 报告里「可迁移」的几条塞进一个可选分支。

**这是一个试验台，不是默认路径。** 设计目标是「随时可以整段删掉」：本文件只依赖
`config` / `engine_zq` 的公开入口，不改任何既有数据结构；关掉只需把 `config.PARAMS`
里的 `exp` 选项、`regmap.__init__._run_engine` 的三行分支、前端下拉的一个 `<option>`
去掉，再删本文件。

迁移来源（`Documents/V1.32_落日余晖Sunset_排布算法分析报告.md` §5）：

| 项 | 内容 | 本文件的落点 |
|---|---|---|
| A | 显式「好不好看」目标 + 有预算的局部搜索 | `_Cost` + `_improve()` |
| B | 多起点择优 | `build()` 里跑两个起点再比 |
| C | 只动一间房的「补位」 | `_improve()` 的步进方式本身就是逐房挪 |
| D | 大门最后放、只贴外圈 | `_gates_outward()` |
| F | 弹簧步长按度数归一化 | `engine_zq.force_pass(spring_norm=True)` |

**不做**的两条（报告 §5 已说明理由）：拿作者原始布局当起点（对我们等于用真值当输入）、
照抄它手调的权重（没有标定记录）。

目标函数**只用于本引擎内部排序**，不替代 `build/check_regmap_shape.py` 的 `quad`
——那把尺子量的是「像不像游戏原图」，这里量的是「读起来累不累」，两者并行看。
"""
from __future__ import annotations

import math

from . import config, engine_zq

# 字典序的权重：重叠 >> 穿房 >> 交叉 >> 门距。**必须**满足「前一项压过后一项」：
# 实测第一版按 1e4/1e3/1 排，`d2` 总和动辄 10^5，反过来盖住了穿房，
# 结果局部搜索为了收紧门距把房间挪歪、`quad` 掉 8 分。现在按 1e9/1e6/1e5 排，
# `d2` 只在「穿房和交叉都一样」时当 tie-break 用，和 Sunset 的字典序等价。
# 数值没有做人类标定（报告里明确说过：它那套权重也没标定过，别当真理）。
W_OV = 1000000000.0
W_THRU = 1000000.0
W_CROSS = 100000.0
W_D2 = 1.0

INF = float("inf")
PAD = 0.5              # 判「线压到房间」时把矩形缩一点，免得贴着边框也算穿房
EPS = 1e-9
_NORMAL = engine_zq.NORMAL          # 方位法线（屏幕坐标，y 向下）


# ------------------------------------------------------------------ 几何

def _clip_len(x0, y0, x1, y1, rx0, ry0, rx1, ry1):
    """线段在矩形内的参数长度（0..1）；0 = 不相交。Liang–Barsky。"""
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - rx0), (dx, rx1 - x0), (-dy, y0 - ry0), (dy, ry1 - y0)):
        if abs(p) < 1e-12:
            if q < 0:
                return 0.0
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return 0.0
            if r > t0:
                t0 = r
        else:
            if r < t0:
                return 0.0
            if r < t1:
                t1 = r
    return t1 - t0


def _seg_hits(x0, y0, x1, y1, rect, pad=PAD):
    rx, ry, w, h = rect
    if w <= 2 * pad or h <= 2 * pad:
        return _clip_len(x0, y0, x1, y1, rx, ry, rx + w, ry + h) > EPS
    return _clip_len(x0, y0, x1, y1,
                     rx + pad, ry + pad, rx + w - pad, ry + h - pad) > EPS


def _overlap(a, b, eps=0.5):
    ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return ox > eps and oy > eps


def _cross(p1, p2, p3, p4):
    """两条线段是否真交叉（共享端点不算）。"""
    def sgn(v):
        return (v > EPS) - (v < -EPS)

    def ori(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    d1 = sgn(ori(p3, p4, p1))
    d2 = sgn(ori(p3, p4, p2))
    d3 = sgn(ori(p1, p2, p3))
    d4 = sgn(ori(p1, p2, p4))
    return d1 * d2 < 0 and d3 * d4 < 0


# ------------------------------------------------------------------ 布局状态

class _Cost(object):
    """一份布局的「好看程度」。**所有量都可增量维护**，这是局部搜索能跑起来的前提。"""

    def __init__(self, res):
        self.res = res
        self.nodes = res["nodes"]
        self.edges = res["edges"]
        self.rect = {}
        self.order = []
        for n in self.nodes:
            k = n["name"].upper()
            self.rect[k] = [float(n["x"]), float(n["y"]), float(n["w"]), float(n["h"])]
            self.order.append(k)
        self.ends = {k: [] for k in self.order}
        for ei, e in enumerate(self.edges):
            self.ends[e["a"].upper()].append((ei, "a"))
            self.ends[e["b"].upper()].append((ei, "b"))
        self.through = [self._thru(ei) for ei in range(len(self.edges))]
        self.cross = None                      # 交叉是两两的，惰性算（见 _cross_all）
        self.d2 = [self._d2(ei) for ei in range(len(self.edges))]
        # 方位违反：两端门各自指的方向对不上（`side_a` 说 b 在右边，实际 b 在左边）。
        # **这是硬约束**：局部搜索不许让它变多——见 `try_step`。
        self.bad = [not self._ok(ei) for ei in range(len(self.edges))]

    def _ok(self, ei):
        e = self.edges[ei]
        side = e.get("side_a")
        if side not in _NORMAL:
            return True
        a, b = self.rect[e["a"].upper()], self.rect[e["b"].upper()]
        nx, ny = _NORMAL[side]
        return (b[0] + b[2] * 0.5 - a[0] - a[2] * 0.5) * nx + \
               (b[1] + b[3] * 0.5 - a[1] - a[3] * 0.5) * ny >= 0

    # ---- 单项 ----
    def _thru(self, ei):
        e = self.edges[ei]
        a, b = e["a"].upper(), e["b"].upper()
        pa, pb = e["pa"], e["pb"]
        lx, hx = (pa[0], pb[0]) if pa[0] <= pb[0] else (pb[0], pa[0])
        ly, hy = (pa[1], pb[1]) if pa[1] <= pb[1] else (pb[1], pa[1])
        cnt = 0
        for k, r in self.rect.items():
            if k == a or k == b:
                continue
            # 包围盒预筛：这一步把 90% 的房间挡在外面，`_clip_len` 才真跑。
            # 局部队列里每次移动要调 deg 次 `_thru`，不预筛的话大区会慢到十几秒。
            if r[0] > hx or r[0] + r[2] < lx or r[1] > hy or r[1] + r[3] < ly:
                continue
            if _seg_hits(pa[0], pa[1], pb[0], pb[1], r):
                cnt += 1
        return cnt

    def _d2(self, ei):
        e = self.edges[ei]
        return (e["pa"][0] - e["pb"][0]) ** 2 + (e["pa"][1] - e["pb"][1]) ** 2

    def _cross_all(self):
        """交叉数：O(E²)，只算一次缓存。局部搜索不动它（见 _improve 的说明）。"""
        if self.cross is not None:
            return self.cross
        n = len(self.edges)
        cnt = 0
        for i in range(n):
            a = self.edges[i]
            for j in range(i + 1, n):
                b = self.edges[j]
                if a["a"] == b["a"] or a["a"] == b["b"] or a["b"] == b["a"] or a["b"] == b["b"]:
                    continue
                if _cross(a["pa"], a["pb"], b["pa"], b["pb"]):
                    cnt += 1
        self.cross = cnt
        return cnt

    def _ov_of(self, name):
        r = self.rect[name]
        n = 0
        for k, o in self.rect.items():
            if k != name and _overlap(r, o):
                n += 1
        return n

    def _ov_all(self):
        ks = self.order
        n = 0
        for i in range(len(ks)):
            a = self.rect[ks[i]]
            for j in range(i + 1, len(ks)):
                if _overlap(a, self.rect[ks[j]]):
                    n += 1
        return n

    # ---- 总分 ----
    def cost(self, with_cross=True):
        ov = self._ov_all()
        th = sum(self.through)
        d2 = sum(self.d2)
        c = W_OV * ov + W_THRU * th + W_D2 * d2
        if with_cross:
            c += W_CROSS * self._cross_all()
        return c

    def parts(self):
        return {"overlaps": self._ov_all(), "through": sum(self.through),
                "cross": self._cross_all(), "d2": round(sum(self.d2), 1)}

    # ---- 移动 ----
    def shift(self, name, dx, dy):
        r = self.rect[name]
        r[0] += dx
        r[1] += dy
        for (ei, side) in self.ends[name]:
            p = self.edges[ei]["pa"] if side == "a" else self.edges[ei]["pb"]
            p[0] += dx
            p[1] += dy

    def try_step(self, name, dx, dy):
        """挪一下、算局部代价变化、再挪回去。返回 delta（负 = 变好）。

        **方位是硬约束**：挪完如果「门指向哪边」的违反数变多，直接判死（INF）。
        不加这一条时，搜索会为了少一条穿房线把房间挪到门的背后——`through` 降了，
        `quad` 掉 8 分（TX 83.3→74.3）。方位一破，图形就从「像原图」变成「随便排」。
        """
        self.shift(name, dx, dy)
        try:
            if self._ov_of(name):
                return INF
            bad1 = sum(1 for (ei, side) in self.ends[name] if not self._ok(ei))
            bad0 = sum(1 for (ei, side) in self.ends[name] if self.bad[ei])
            if bad1 > bad0:
                return INF
            th1 = d21 = 0.0
            for (ei, side) in self.ends[name]:
                th1 += self._thru(ei)
                d21 += self._d2(ei)
            th0 = sum(self.through[ei] for (ei, side) in self.ends[name])
            d20 = sum(self.d2[ei] for (ei, side) in self.ends[name])
            return W_THRU * (th1 - th0) + W_D2 * (d21 - d20)
        finally:
            self.shift(name, -dx, -dy)

    def apply(self, name, dx, dy):
        self.shift(name, dx, dy)
        for (ei, side) in self.ends[name]:
            self.through[ei] = self._thru(ei)
            self.d2[ei] = self._d2(ei)
            self.bad[ei] = not self._ok(ei)
        self.cross = None

    # ---- 写回 ----
    def flush(self):
        """坐标回写到 nodes / edges，并整体平移回 (0,0) 起。"""
        xs = [r[0] for r in self.rect.values()]
        ys = [r[1] for r in self.rect.values()]
        x0, y0 = min(xs), min(ys)
        for n in self.nodes:
            r = self.rect[n["name"].upper()]
            n["x"] = round(r[0] - x0, 3)
            n["y"] = round(r[1] - y0, 3)
        if x0 or y0:
            for e in self.edges:
                e["pa"][0] -= x0
                e["pa"][1] -= y0
                e["pb"][0] -= x0
                e["pb"][1] -= y0


# ------------------------------------------------------------------ 局部搜索（A/C）

def _busy(st, cap=40):
    """值得挪的房间：参与穿房/重叠的。排序按「它自己那摊子有多脏」。

    `cap` 是上限：大区（TX 250 间）里「有穿房」的能到 100 多间，全排一遍再逐间试，
    光排队就够呛。只修最脏的前 40 间——修完它们，剩下的通常在下一轮就归零了。
    """
    scored = []
    for k in st.order:
        c = sum(st.through[ei] for (ei, side) in st.ends[k]) * W_THRU
        c += st._ov_of(k) * W_OV
        if c > 0:
            scored.append((c, k))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [k for _, k in scored[:cap]]


def _improve(st, budget, steps=(8.0, 4.0, 2.0)):
    """坐标下降：步长 8→4→2（默认），每档最多两轮，只接受**严格变好**的移动。

    步长没有用 Sunset 的 16 起手：我们的房间宽十几格，16 一步就跨过一整间房，
    实测那样第一轮就把方位撞坏、`quad` 掉 8 分。也没有用 1 收尾：1 个布局单位
    在画面上是半个像素，收益为 0、却要多跑一轮全量评估。

    为什么每档两轮：第一轮挪完，邻居的穿房情况跟着变，第二轮才有机会修；
    第三轮起收益几乎为 0（Sunset 也是每档两轮）。

    为什么只动「有问题的房间」：全量遍历 250 间 × 4 档 × 4 向，全库要几分钟；
    实测有问题的通常只有十几到几十间，省掉 90% 的评估。

    ⚠️ 交叉数不进 delta：它是两两的，单房移动要重算 O(E²)，
    而穿房数是它的 10 倍权重、先修完穿房之后再谈交叉。**交叉只在候选之间比总账时用。**
    """
    moves = 0
    for step in steps:
        for _round in range(2):
            todo = _busy(st)
            if not todo:
                return moves, "clean"
            improved = False
            for name in todo:
                if budget[0] <= 0:
                    return moves, "budget"
                best = None
                for (dx, dy) in ((step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)):
                    budget[0] -= 1
                    d = st.try_step(name, dx, dy)
                    if d < -1e-6 and (best is None or d < best[2]):
                        best = (dx, dy, d)
                if best:
                    st.apply(name, best[0], best[1])
                    moves += 1
                    improved = True
            if not improved:
                break
    return moves, "done"


# ------------------------------------------------------------------ 大门外圈（D）

def _gate_names(res):
    return {n["name"].upper() for n in res["nodes"] if n.get("gate")}


def _exterior(st, name, dx, dy):
    """候选位置是否「在外圈」：四个方向里至少一个方向、外侧一整条没有房间压着。

    这是 Sunset 对「大门」的约束（`RegionPacking.Exterior`）的化简版：
    它要求的是「这个房间在整片区域的边界带上」，这里退一步——**只要有一侧朝外**
    就算合格。原因是我们的门是房间而不是拼装单元，要求整片边界带太苛刻，
    试跑时大半个门都过不了。
    """
    r = st.rect[name]
    x0, y0, w, h = r[0] + dx, r[1] + dy, r[2], r[3]
    probes = (
        (x0 - 1.0, y0, 1.0, h),          # 左
        (x0 + w, y0, 1.0, h),            # 右
        (x0, y0 - 1.0, w, 1.0),          # 上
        (x0, y0 + h, w, 1.0),            # 下
    )
    for p in probes:
        if not any(k != name and _overlap(p, st.rect[k], eps=1e-6) for k in st.order):
            return True
    return False


def _gates_outward(st, budget, gap):
    """把每扇门往「外圈」挪：候选 = 贴着别的房间外沿的四个方向，取代价最小的。

    只有比现在更好才接受——不强行搬（搬不动就留着，别把布局搞散）。
    """
    moves = 0
    for name in sorted(_gate_names(st.res)):
        if name not in st.rect or budget[0] <= 0:
            continue
        r = st.rect[name]
        # 候选只取「离得最近的 24 间」的四个方向：全量 4×(n−1) 个候选 × O(n) 判外圈，
        # 250 间房时要 25 万次矩形测试/每扇门，纯浪费——大门只会贴最近的邻居。
        near = sorted((k for k in st.order if k != name),
                      key=lambda k: (st.rect[k][0] - r[0]) ** 2 + (st.rect[k][1] - r[1]) ** 2)[:24]
        cands = []
        for k in near:
            o = st.rect[k]
            cands.append((o[0] + o[2] + gap, r[1]))
            cands.append((o[0] - r[2] - gap, r[1]))
            cands.append((r[0], o[1] + o[3] + gap))
            cands.append((r[0], o[1] - r[3] - gap))
        best = None
        for (tx, ty) in cands:
            dx, dy = round(tx - r[0], 2), round(ty - r[1], 2)
            if not dx and not dy:
                continue
            if not _exterior(st, name, dx, dy):
                continue
            budget[0] -= 1
            d = st.try_step(name, dx, dy)
            if d < -1e-6 and (best is None or d < best[2]):
                best = (dx, dy, d)
            if budget[0] <= 0:
                break
        if best:
            st.apply(name, best[0], best[1])
            moves += 1
    return moves


# ------------------------------------------------------------------ 主入口

def _run(rooms, o, label, budget):
    """跑一个起点：zq 出布局 → 局部搜索 → （可选）大门外圈。"""
    p = dict(o)
    p.pop("engine", None)
    if label == "push1":
        p["align_push"] = 1               # W-08 之前的老排法，当第二个起点
    if label == "spring":
        p["spring_norm"] = 1              # F：弹簧步长按度数归一化
    try:
        res = engine_zq.build(rooms, p)
    except Exception as exc:                       # noqa: BLE001
        return None, {"seed": label, "error": str(exc)}
    st = _Cost(res)
    before = st.parts()
    b = [budget]
    n_move, why = _improve(st, b)
    n_gate = 0
    if int(o.get("exp_gate_out") or 0):
        n_gate = _gates_outward(st, b, float(o.get("gap", 6.0)))
    st.flush()
    st = _Cost(res)                    # 回写后重建缓存（坐标取整 + 整体平移过了）
    info = {"seed": label, "before": before, "after": st.parts(),
            "moves": n_move, "gate_moves": n_gate, "stop": why,
            "budget_left": b[0], "cost": round(st.cost(), 1)}
    return res, info


def build(rooms, opts=None):
    o = dict(config.defaults())
    o.update(opts or {})
    if not rooms:
        return {"nodes": [], "edges": [], "stats": {"rooms": 0, "engine": "exp"}}

    budget = int(o.get("exp_budget") or 1200)
    seeds = ["zq"]
    if int(o.get("exp_multi") or 0):
        seeds.append("push1")
    if int(o.get("exp_spring") or 0):
        seeds.append("spring")

    best = None
    tried = []
    for i, label in enumerate(seeds):
        share = budget if i == 0 else max(400, budget // 2)
        res, info = _run(rooms, o, label, share)
        tried.append(info)
        if res is None:
            continue
        st = _Cost(res)
        ov = st._ov_all()
        bad = sum(1 for f in st.bad if f)
        thr = sum(st.through)
        key = (ov, bad, thr, st._cross_all(), st.cost())
        if best is None:
            best = (key, res)
        else:
            k0 = best[0]
            # **换排法的止损线**：重叠变少一定要换；否则要求「方位违反不增 + 穿房至少降 10%」。
            # 不设这条时，第二个起点常为了少一条线把整张图换一套排法，
            # 全库实测 SH 89.8→84.3、HI 84.2→78.9——穿房是少了，但 `quad` 掉 5 分不值。
            gain = (k0[2] - thr) / float(max(1, k0[2]))
            if ov < k0[0] or (ov == k0[0] and bad <= k0[1] and gain >= 0.10):
                best = (key, res)
        # 起点 1 已经很干净时（零重叠零穿房），多起点没有意义，直接收工
        if i == 0 and ov == 0 and thr == 0:
            break

    res = best[1]
    st = _Cost(res)
    p = st.parts()
    x1 = max(n["x"] + n["w"] for n in res["nodes"])
    y1 = max(n["y"] + n["h"] for n in res["nodes"])
    res["stats"].update({
        "engine": "exp",
        "overlaps": p["overlaps"],
        "bounds": [0.0, 0.0, x1, y1],
        "exp": {
            "objective": p,
            "seeds": tried,
            "budget": budget,
            "weights": {"overlap": W_OV, "through": W_THRU, "cross": W_CROSS, "d2": W_D2},
        },
    })
    return res
