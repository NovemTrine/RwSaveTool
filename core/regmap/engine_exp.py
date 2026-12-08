"""`exp` 引擎（`engine="exp"`，界面上显示为「游戏原图」）。

基准是**游戏自带地图里作者摆的位置**：`map_<reg>.txt` 的房间行（`Room.world`，全库 91%
的房间有值）本身就是原作者画的相对排布。`build()` 把它当候选之一（另一路是 zq 自排），
用连线中心距中位数标定比例后落位，之后才跑有预算的局部搜索（重叠 → 穿房 → 门距）
与大门外挂（`_gate_stage`）收尾；作者图缺房间或整区无图时退回自排。

**它不是默认引擎**（默认仍是 `zq`）：上限就是地图作者。作者没用心、或图太复杂自己
放弃的区，它只能照着那份原图排，观感一样差——这不是引擎能修的。另外它保留了
「随时可以整段删掉」的形状：本文件只依赖 `config` / `engine_zq` 的公开入口，不改任何
既有数据结构；摘掉只需去掉 `config.PARAMS` 里的 `exp` 选项、`regmap.__init__._run_engine`
的三行分支、前端下拉的一个 `<option>`，再删本文件与 `sunset_cache.py`。

迁移来源（`Documents/V1.32_落日余晖Sunset_排布算法分析报告.md` §5）：

| 项 | 内容 | 本文件的落点 |
|---|---|---|
| A | 显式「好不好看」目标 + 有预算的局部搜索 | `_Cost` + `_improve()` |
| B | 多起点择优 | `build()` 里跑两个起点再比 |
| C | 只动一间房的「补位」 | `_reslot()`（**默认关**，见下） |
| D | 大门最后放、只贴外圈 | `_gates_outward()` |
| F | 弹簧步长按度数归一化 | `engine_zq.force_pass(spring_norm=True)` |

P3（V1.40 §10.4）之后又加了三件，都只在 exp 里：

| 加项 | 落点 | 实测结论 |
|---|---|---|
| 方位项进目标函数（含连续量） | `_ang()` / `_Cost.cost()` | 只在「连接表可信」时开：FR 78.6→81.3 |
| 连接表证据 + 自洽度闸 | `_table_quality()` / `build()` | 没有闸的时候 TX 83.1→59.9，有了闸只放 FR/HI 过 |
| 结构动作：子树搬边 / 补位 / 换位 | `_repair_sides` / `_reslot` / `_swap_pass` | 前两件在 zq 的紧包上基本挪不动；默认只留子树搬边 |

**曾经不做**的两条（报告 §5 的建议），V1.41 翻了第一条：

| 项 | 原判断 | 现在 |
|---|---|---|
| 拿作者原始布局当起点 | 「对我们等于用真值当输入」 | **认了**。真值本来就在 `Room.world` 里（全库 91% 的房间有坐标），锁着它并不会让引擎更诚实，只会把 quad 的上限卡在 88 附近。现在它作为**候选之一**进 `build()`，跟自排放在同一把尺子上比；修补时方位项让路（`_layout_from_author`）——这正是 Sunset 的 `author-warm` |
| 照抄它手调的权重 | 没有标定记录 | 仍然不做 |

目标函数**只用于本引擎内部排序**，不替代 `build/check_regmap_shape.py` 的 `quad`
——那把尺子量的是「像不像游戏原图」，这里量的是「读起来累不累」，两者并行看。
"""
from __future__ import annotations

import math

from . import config, engine_zq, sunset_cache

# 字典序的权重：重叠 >> 穿房 >> 交叉 >> 门距。**必须**满足「前一项压过后一项」：
# 实测第一版按 1e4/1e3/1 排，`d2` 总和动辄 10^5，反过来盖住了穿房，
# 结果局部搜索为了收紧门距把房间挪歪、`quad` 掉 8 分。现在按 1e9/1e6/1e5 排，
# `d2` 只在「穿房和交叉都一样」时当 tie-break 用，和 Sunset 的字典序等价。
# 数值没有做人类标定（报告里明确说过：它那套权重也没标定过，别当真理）。
W_OV = 1000000000.0
W_SIDE = 10000000.0    # P3：方位站反（主轴判错）的条数。夹在 W_OV 与 W_THRU 之间。
W_ANG = 4000000.0      # P3：方位违反的连续量（0..1/条）。给搜索提供梯度，见 `_ang`。
W_THRU = 1000000.0
W_CROSS = 100000.0
W_D2 = 1.0

INF = float("inf")
PAD = 0.5              # 判「线压到房间」时把矩形缩一点，免得贴着边框也算穿房
EPS = 1e-9
_NORMAL = engine_zq.NORMAL          # 方位法线（屏幕坐标，y 向下）
_OPP = {"L": "R", "R": "L", "U": "D", "D": "U"}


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

    def __init__(self, res, side_k=1.0, hard=True):
        self.res = res
        # 方位项的强度与硬闸开关：给 A/B 留口子（`exp_side` / `exp_side_hard`）。
        self.k = float(side_k)
        self.hard = bool(hard)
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
        # 方位：连续量 `ang`（0 = 正对，1 = 彻底站反）+ 整数量 `bad`（主轴判错）。
        # **两者都要**：`bad` 当硬闸，`ang` 当梯度。只用整数会陷入平台——`proj` 从
        # −3 挪到 −1 明明在往好的方向走，整数判据却一动不动，搜索没有方向感。
        self.ang = [self._ang(ei) for ei in range(len(self.edges))]
        self.bad = [a > 1e-9 for a in self.ang]

    def _ok(self, ei):
        """「b 没有站到 a 的反面」：法向投影 ≥ 0。

        试过更严的口径（要求 `proj >= |tan|`，即主轴方向也对得上），**全库否决**：
        TX 83.1→74.1、LF 92.6→87.4、NF 77.0→73.0，连把权重压到 0.3 都救不回来。
        原因是真实布局里长条房间的邻居本来就是斜着挨的（人工精校层的切线偏移
        >0.75 个边长的占 19%，那些都是对的），拿"必须正对"去逼它，等于把对的改成错的。
        所以判据维持原样，只在**真的越过了 0** 时才给梯度——见 `_ang`。
        """
        arm = (self.edges[ei].get("side_a") or "")
        return arm not in _NORMAL or self._ang(ei) <= 1e-9

    def _ang(self, ei):
        """方位违反的连续度量：`proj >= 0` → 0；`proj <= -tan` → 1；中间线性。

        为什么要有这个连续量：`bad`（站反的条数）是个整数台阶，`proj` 从 −6 挪到 −1
        明明在往好的方向走，整数判据却一动不动，搜索没有方向感，只能靠穿房/门距
        去间接推动。加了它之后，同一份 FR 在预算 4000 下一致率从 84.0% 升到 86.7%。
        """
        e = self.edges[ei]
        side = e.get("side_a")
        if side not in _NORMAL:
            return 0.0
        a, b = self.rect[e["a"].upper()], self.rect[e["b"].upper()]
        dx = b[0] + b[2] * 0.5 - a[0] - a[2] * 0.5
        dy = b[1] + b[3] * 0.5 - a[1] - a[3] * 0.5
        nx, ny = _NORMAL[side]
        proj = dx * nx + dy * ny
        if proj >= 0.0:
            return 0.0
        tan = abs(dy * nx - dx * ny)
        return min(1.0, -proj / max(1.0, tan))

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
        # P3：方位违反进总分。之前它只是 `try_step` 里的硬闸（只防变多、不奖励变少），
        # 于是「换个排法把方位修回来」这种大动作永远赢不了——因为算总分时看不见它。
        sv = sum(1 for f in self.bad if f)
        ang = sum(self.ang)
        c = (W_OV * ov + self.k * (W_SIDE * sv + W_ANG * ang)
             + W_THRU * th + W_D2 * d2)
        if with_cross:
            c += W_CROSS * self._cross_all()
        return c

    def parts(self):
        return {"overlaps": self._ov_all(), "side": sum(1 for f in self.bad if f),
                "ang": round(sum(self.ang), 2),
                "through": sum(self.through),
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
            if self.hard and bad1 > bad0:
                return INF
            ang1 = sum(self._ang(ei) for (ei, side) in self.ends[name])
            ang0 = sum(self.ang[ei] for (ei, side) in self.ends[name])
            th1 = d21 = 0.0
            for (ei, side) in self.ends[name]:
                th1 += self._thru(ei)
                d21 += self._d2(ei)
            th0 = sum(self.through[ei] for (ei, side) in self.ends[name])
            d20 = sum(self.d2[ei] for (ei, side) in self.ends[name])
            return (self.k * (W_SIDE * (bad1 - bad0) + W_ANG * (ang1 - ang0)) +
                    W_THRU * (th1 - th0) + W_D2 * (d21 - d20))
        finally:
            self.shift(name, -dx, -dy)

    def apply(self, name, dx, dy):
        self.shift(name, dx, dy)
        for (ei, side) in self.ends[name]:
            self.through[ei] = self._thru(ei)
            self.d2[ei] = self._d2(ei)
            self.ang[ei] = self._ang(ei)
            self.bad[ei] = self.ang[ei] > 1e-9
        self.cross = None

    # ---- 整组移动（P3：子树）----
    # 单房位移修不了「整个分支站错了边」：房间被自己那一串邻居锁住，挪一格就压到别人。
    # 这里加的是 Sunset `Improve` 里那类**刚体移动**——把一棵子树整体平移，
    # 子树内部的相对位置一格不变（所以内部那些边的方位不会有任何损失），
    # 只有跨出子树的边界边会受影响，正好就是我们要修的那几条。

    def edges_of(self, names):
        out = set()
        for k in names:
            for (ei, side) in self.ends[k]:
                out.add(ei)
        return out

    def shift_set(self, names, dx, dy):
        for k in names:
            self.shift(k, dx, dy)

    def _blocked(self, names):
        """整组挪完之后有没有压到组外的房间。组内互相压着的情况被刚体移动保持不变。"""
        inside = set(names)
        outside = [k for k in self.order if k not in inside]
        for k in names:
            r = self.rect[k]
            for j in outside:
                if _overlap(r, self.rect[j]):
                    return True
        return False

    def eval_set(self, names, dx, dy):
        """整组平移的代价变化（没动之前算，算完还原）。返回 delta，负 = 变好。"""
        eis = self.edges_of(names)
        before = [(ei, self.through[ei], self.d2[ei], self.ang[ei]) for ei in eis]
        self.shift_set(names, dx, dy)
        try:
            if self._blocked(names):
                return INF
            a1 = [self._ang(ei) for ei in eis]
            th1 = sum(self._thru(ei) for ei in eis)
            d21 = sum(self._d2(ei) for ei in eis)
        finally:
            self.shift_set(names, -dx, -dy)
        b0 = sum(1 for (_e, _t, _d, a) in before if a > 1e-9)
        b1 = sum(1 for a in a1 if a > 1e-9)
        if self.hard and b1 > b0:
            return INF
        g0 = sum(a for (_e, _t, _d, a) in before)
        th0 = sum(t for (_e, t, _d, _a) in before)
        d20 = sum(d for (_e, _t, d, _a) in before)
        return (self.k * (W_SIDE * (b1 - b0) + W_ANG * (sum(a1) - g0)) +
                W_THRU * (th1 - th0) + W_D2 * (d21 - d20))

    def apply_set(self, names, dx, dy):
        self.shift_set(names, dx, dy)
        for ei in self.edges_of(names):
            self.through[ei] = self._thru(ei)
            self.d2[ei] = self._d2(ei)
            self.ang[ei] = self._ang(ei)
            self.bad[ei] = self.ang[ei] > 1e-9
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

def _busy(st, cap=40, pin=frozenset()):
    """值得挪的房间：参与穿房/重叠的。排序按「它自己那摊子有多脏」。

    `cap` 是上限：大区（TX 250 间）里「有穿房」的能到 100 多间，全排一遍再逐间试，
    光排队就够呛。只修最脏的前 40 间——修完它们，剩下的通常在下一轮就归零了。
    """
    scored = []
    for k in st.order:
        if k in pin:                      # 大门不参与坐标下降（V1.42-G1）
            continue
        c = sum(st.through[ei] for (ei, side) in st.ends[k]) * W_THRU
        c += st._ov_of(k) * W_OV
        # P3：方位违反也算"脏"。不加这一条，一个只站错边、但不穿房不重叠的房间
        # 永远不会进队列——而它恰恰是最该挪的那一批。
        c += st.k * (sum(1 for (ei, side) in st.ends[k] if st.bad[ei]) * W_SIDE +
                     sum(st.ang[ei] for (ei, side) in st.ends[k]) * W_ANG)
        if c > 0:
            scored.append((c, k))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [k for _, k in scored[:cap]]


def _improve(st, budget, steps=(8.0, 4.0, 2.0), pin=frozenset()):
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
            todo = _busy(st, pin=pin)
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


# ------------------------------------------------------------------ 子树修复（P3 核心）

def _subtree(st, root, cut):
    """切掉 `root—cut` 这条边之后，`root` 那一侧的整棵子树（名字集合）。

    用 BFS 而不是并查集：图里有环（一个区通常不是树），并查集切边做不到"只切一条"。
    这里从 `root` 出发、**永不进入 `cut`**，环也只能绕回已访问的节点，所以结果就是
    "从 root 走、不经过 cut 能到达的全部房间"。
    """
    seen = {root}
    stack = [root]
    while stack:
        cur = stack.pop()
        for (ei, side) in st.ends.get(cur, ()):
            e = st.edges[ei]
            other = e["b"].upper() if side == "a" else e["a"].upper()
            if other == cut or other in seen:
                continue
            seen.add(other)
            stack.append(other)
    return seen


def _door_delta(e, gap, move_b):
    """把 b（或 a）的门端挪到「贴着对面门端、相隔 gap」要走的位移。

    和 `engine_zq.align_pass` 用同一套语义（门对门 + 固定缝），这样子树修完之后
    这条边的两个门点是严格对齐的，不只是"大致在同一侧"。
    `move_b=True` → 算 b 侧整组要走的位移；`False` → 算 a 侧。
    """
    pa, pb = e["pa"], e["pb"]
    side = e.get("side_a")
    if side not in _NORMAL:
        return None
    if move_b:
        n = _NORMAL[side]                      # a 的门朝这边 → b 该在那边
        return (pa[0] + n[0] * gap - pb[0], pa[1] + n[1] * gap - pb[1])
    n = _NORMAL[_OPP[side]]                    # 反过来：b 的门朝这边 → a 该在那边
    return (pb[0] + n[0] * gap - pa[0], pb[1] + n[1] * gap - pa[1])


def _repair_sides(st, budget, gap, max_sub=120, pin=frozenset()):
    """逐条修方位违反：把站错边的那一整棵子树搬到正确的一侧。

    这是 P3 里唯一真正"换排法"的动作。单房位移（`_improve`）只能微调，
    因为一个房间往往被两三条边同时钉住，挪一格就压到邻居 → `try_step` 直接判 INF。
    整棵子树刚体平移则不同：子树内部的相对位置一格不动，内部那些边的方位毫发无损，
    只有跨出子树的边界边要重新算——而我们要修的正是那几条。

    两端都试（搬 b 的子树 / 搬 a 的子树），取代价更小的那个；两次都试不出负收益就不动。
    """
    moves = 0
    # 每修好一条，受影响边上的 bad 会变，所以每轮重新取一遍快照再扫。
    for _round in range(3):
        dirty = [ei for ei in range(len(st.edges)) if st.bad[ei]]
        if not dirty:
            return moves, "clean"
        progress = False
        for ei in dirty:
            if budget[0] <= 0:
                return moves, "budget"
            e = st.edges[ei]
            a, b = e["a"].upper(), e["b"].upper()
            if a not in st.rect or b not in st.rect:
                continue
            if a in pin or b in pin:                       # 门的边留给门阶段（V1.42-G1）
                continue
            best = None
            for move_b in (True, False):
                root, cut = (b, a) if move_b else (a, b)
                names = _subtree(st, root, cut)
                if names & pin:                            # 子树里有门：不能刚体搬走
                    continue
                if len(names) > max_sub or len(names) >= len(st.order):
                    continue
                got = _door_delta(e, gap, move_b)
                if not got:
                    continue
                dx, dy = round(got[0], 2), round(got[1], 2)
                if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                    continue
                budget[0] -= 1 + len(names) // 8          # 大子树本来就贵
                d = st.eval_set(names, dx, dy)
                if d < -1e-6 and (best is None or d < best[2]):
                    best = (names, (dx, dy), d)
                if budget[0] <= 0:
                    break
            if best:
                st.apply_set(best[0], best[1][0], best[1][1])
                moves += 1
                progress = True
        if not progress:
            return moves, "done"
    return moves, "rounds"


def _reslot(st, name, budget, gap, near=20, min_gain=1.0):
    """「补位」：把一间房挪到它邻居旁边的**空位**上。返回是否挪动。

    这是 Sunset `Improve` 里最实用的一招（V1.37 §3 第三段）。和"整棵子树搬家"相比，
    它的关键好处是**候选位置天生不压人**——候选都是"贴着某个邻居的外沿再让一个缝"，
    落点上本来就没有房间，所以不会被 `_blocked` 全否掉（这正是子树方案在 FR 上
    fix=0 的原因：zq 把房间码得很紧，整棵树搬过去必然撞人）。

    候选给两组：
      ① 保持自己的切向坐标，只贴到邻居的某一侧——连续微调；
      ② 对齐到邻居的**中心或门端投影**——纠正"站错边"真正需要的那个位置。
    第二组是关键：站错边时，正确位置通常正好是"贴着另一个邻居、并和它的
    门端对齐"，而不是"往上挪一格"。
    """
    r = st.rect[name]
    eis = st.ends.get(name, ())
    # 先把"该贴谁"限定在**自己的邻居 + 邻居的邻居**里：全量 n 个候选在 250 间房时
    # 每间房要试 2000 多个位置，纯浪费——补位只发生在本地。
    pool = []
    seen = {name}
    for (ei, side) in eis:
        e = st.edges[ei]
        other = e["b"].upper() if side == "a" else e["a"].upper()
        if other in st.rect and other not in seen:
            seen.add(other)
            pool.append(other)
    for k in list(pool):
        for (ei, side) in st.ends.get(k, ()):
            e = st.edges[ei]
            other = e["b"].upper() if side == "a" else e["a"].upper()
            if other in st.rect and other not in seen:
                seen.add(other)
                pool.append(other)
    if not pool:
        return False
    pool = sorted(pool, key=lambda k: (st.rect[k][0] - r[0]) ** 2 +
                  (st.rect[k][1] - r[1]) ** 2)[:near]

    cands = []
    for k in pool:
        o = st.rect[k]
        # ① 切向不动，只贴边
        cands.append((o[0] + o[2] + gap, r[1]))
        cands.append((o[0] - r[2] - gap, r[1]))
        cands.append((r[0], o[1] + o[3] + gap))
        cands.append((r[0], o[1] - r[3] - gap))
        # ② 贴边 + 切向对齐到邻居中心
        cy = o[1] + (o[3] - r[3]) / 2.0
        cx = o[0] + (o[2] - r[2]) / 2.0
        cands.append((o[0] + o[2] + gap, cy))
        cands.append((o[0] - r[2] - gap, cy))
        cands.append((cx, o[1] + o[3] + gap))
        cands.append((cx, o[1] - r[3] - gap))
    # ③ 门端对齐：贴着这条边的邻居，把自己的门端挪到和它门端同一条线上
    for (ei, side) in eis:
        e = st.edges[ei]
        if e["a"].upper() != name:
            continue
        pa, pb = e["pa"], e["pb"]
        o = st.rect[e["b"].upper()]
        cands.append((o[0] + o[2] + gap, r[1] + (pb[1] - pa[1])))
        cands.append((o[0] - r[2] - gap, r[1] + (pb[1] - pa[1])))
        cands.append((r[0] + (pb[0] - pa[0]), o[1] + o[3] + gap))
        cands.append((r[0] + (pb[0] - pa[0]), o[1] - r[3] - gap))

    best = None
    for (tx, ty) in cands:
        dx, dy = round(tx - r[0], 2), round(ty - r[1], 2)
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            continue
        if budget[0] <= 0:
            break
        budget[0] -= 1
        d = st.try_step(name, dx, dy)
        if d < -1e-6 and (best is None or d < best[2]):
            best = (dx, dy, d)
    # 收益门槛：`d2` 的权重只有 1，一个"少 200 门距"的微调也能得到负 delta，
    # 但那只是把房间挪了半格，会把全局结构推散（WARB 62.9→59.1、SI 67.3→61.7）。
    # 要求至少换回 `min_gain` 条穿房，补位才只做"真的值得搬"的那几次。
    if best and best[2] <= -W_THRU * min_gain:
        st.apply(name, best[0], best[1])
        return True
    return False


def _reslot_pass(st, budget, gap, cap=48, min_gain=1.0, pin=frozenset()):
    """对「方位站反」的房间逐个补位；每修好一个就重新取脏名单（一条边修好会带走其它）。"""
    moves = 0
    for _round in range(3):
        dirty = []
        for ei in range(len(st.edges)):
            if not st.bad[ei]:
                continue
            e = st.edges[ei]
            for k in (e["a"].upper(), e["b"].upper()):
                if k not in dirty and k not in pin:      # 大门不补位（V1.42-G1）
                    dirty.append(k)
        if not dirty:
            return moves, "clean"
        progress = False
        for name in dirty[:cap]:
            if budget[0] <= 0:
                return moves, "budget"
            if name not in st.rect:
                continue
            if _reslot(st, name, budget, gap, min_gain=min_gain):
                moves += 1
                progress = True
        if not progress:
            return moves, "done"
    return moves, "rounds"


def _try_swap(st, na, nb):
    """互换两间房的位置（各自带门端整体平移）。返回 delta 或 INF。"""
    ra, rb = st.rect[na], st.rect[nb]
    dx, dy = rb[0] - ra[0], rb[1] - ra[1]
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return INF
    eis = st.edges_of({na, nb})
    before = [(ei, st.through[ei], st.d2[ei], st.ang[ei]) for ei in eis]
    st.shift(na, dx, dy)
    st.shift(nb, -dx, -dy)
    try:
        for k in (na, nb):
            r = st.rect[k]
            for j in st.order:
                if j != na and j != nb and _overlap(r, st.rect[j]):
                    return INF
        a1 = [st._ang(ei) for ei in eis]
        th1 = sum(st._thru(ei) for ei in eis)
        d21 = sum(st._d2(ei) for ei in eis)
    finally:
        st.shift(na, -dx, -dy)
        st.shift(nb, dx, dy)
    b0 = sum(1 for (_e, _t, _d, a) in before if a > 1e-9)
    b1 = sum(1 for a in a1 if a > 1e-9)
    if st.hard and b1 > b0:
        return INF
    g0 = sum(a for (_e, _t, _d, a) in before)
    th0 = sum(t for (_e, t, _d, _a) in before)
    d20 = sum(d for (_e, _t, d, _a) in before)
    return (st.k * (W_SIDE * (b1 - b0) + W_ANG * (sum(a1) - g0)) +
            W_THRU * (th1 - th0) + W_D2 * (d21 - d20))


def _swap_pass(st, budget, cap=60, pin=frozenset()):
    """交换"参与方位违反"的房间与其邻居。单房挪不动的地方，换位常常一步解决。"""
    moves = 0
    dirty = sorted({st.edges[ei]["a"].upper() for ei in range(len(st.edges)) if st.bad[ei]}
                   | {st.edges[ei]["b"].upper() for ei in range(len(st.edges)) if st.bad[ei]})
    seen = set()
    for na in dirty[:cap]:
        if na not in st.rect or na in pin:
            continue
        for (ei, side) in st.ends.get(na, ()):
            e = st.edges[ei]
            nb = e["b"].upper() if side == "a" else e["a"].upper()
            key = (na, nb) if na < nb else (nb, na)
            if key in seen or nb not in st.rect or nb in pin:
                continue
            seen.add(key)
            if budget[0] <= 0:
                return moves, "budget"
            budget[0] -= 1
            d = _try_swap(st, na, nb)
            if d < -1e-6:
                # 真的换：`_try_swap` 已经还原，这里重新执行一次并刷新缓存
                ra, rb = st.rect[na], st.rect[nb]
                dx, dy = rb[0] - ra[0], rb[1] - ra[1]
                st.shift(na, dx, dy)
                st.shift(nb, -dx, -dy)
                for ei2 in st.edges_of({na, nb}):
                    st.through[ei2] = st._thru(ei2)
                    st.d2[ei2] = st._d2(ei2)
                    st.ang[ei2] = st._ang(ei2)
                    st.bad[ei2] = st.ang[ei2] > 1e-9
                st.cross = None
                moves += 1
    return moves, "done"


# ------------------------------------------------------------------ 大门外圈（D）

def _gate_names(res):
    return {n["name"].upper() for n in res["nodes"] if n.get("gate")}


# ------------------------------------------------------------------ 门房阶段（V1.42-G2）

def _gate_rects(nodes):
    """普通房间的矩形（门房自己不算「轮廓」）。"""
    out = []
    for n in nodes:
        if str(n["name"]).upper().startswith("GATE_"):
            continue
        out.append([float(n["x"]), float(n["y"]), float(n["w"]), float(n["h"])])
    return out


def _gate_exterior(p, size, boxes, gap):
    """候选位置是否在**轮廓之外**：四个方向里至少一个方向、整条外侧没有房间压着。

    这是 Sunset `RegionPacking.Exterior` 的化简版（和 `_exterior` 同判据，但那一个是
    "单侧探针"，这里是"带缝的一整条"）。为什么必须有：没有它，`(穿房, 交叉, 门距²)`
    的最优解永远是把门塞到邻居旁边——那是 zq 的老样子，不是作者画的"出口在区外"。
    """
    f = [True, True, True, True]
    for (x, y, w, h) in boxes:
        if p[1] < y + h + gap and p[1] + size[1] + gap > y:
            if x < p[0] + size[0] + gap:
                f[0] = False
            if x + w + gap > p[0]:
                f[1] = False
        if p[0] < x + w + gap and p[0] + size[0] + gap > x:
            if y < p[1] + size[1] + gap:
                f[2] = False
            if y + h + gap > p[1]:
                f[3] = False
    return any(f)


def _gate_touch(a, b, gap):
    """带缝的矩形相碰（门与已摆好的门之间不允许，缝同 `exp_gate_gap`）。"""
    return (a[0] < b[0] + b[2] + gap and a[0] + a[2] + gap > b[0]
            and a[1] < b[1] + b[3] + gap and a[1] + a[3] + gap > b[1])


def _gate_cost(edges, rect, gname):
    """这扇门的 `(穿房, 交叉, Σ门距²)`：**只看它自己的邻边 + 它自己挡了谁**。

    为什么不用 `_Cost`：那是整张图的账，摆一扇门要重算全图（400 条边两两比较），
    单区要几秒。门与门之间互不影响（各摆各的、已摆的用"不许压"隔开），所以只算
    这一个房间名下的部分就够了——和 `_Cost` 的口径逐项对齐，只是求和范围更小。

    最后一段（"本门矩形反过来挡住别人的管子"）是从 `_Cost.through` 拆出来的：
    `through[ei]` 数的是"这条边穿过几间**别的**房"，所以门自己作为障碍物时要算进去。
    不加这一段，后面的门会把前面摆好的门堵上（实测 SB 3→4、HH 2→4）。
    """
    inc = [i for i, e in enumerate(edges)
           if gname in (str(e["a"]).upper(), str(e["b"]).upper())]
    thru = cross = 0
    d2 = 0.0
    for gi in inc:
        me = edges[gi]
        ka, kb = str(me["a"]).upper(), str(me["b"]).upper()
        d2 += (me["pa"][0] - me["pb"][0]) ** 2 + (me["pa"][1] - me["pb"][1]) ** 2
        for k, r in rect.items():
            if k in (ka, kb):
                continue
            if _seg_hits(me["pa"][0], me["pa"][1], me["pb"][0], me["pb"][1], r):
                thru += 1
        for j, other in enumerate(edges):
            if j == gi:
                continue
            oa, ob = str(other["a"]).upper(), str(other["b"]).upper()
            if ka in (oa, ob) or kb in (oa, ob):
                continue
            if _cross(me["pa"], me["pb"], other["pa"], other["pb"]):
                cross += 1
    gr = rect.get(gname)
    if gr is not None:
        for other in edges:
            oa, ob = str(other["a"]).upper(), str(other["b"]).upper()
            if gname in (oa, ob):
                continue
            if _seg_hits(other["pa"][0], other["pa"][1],
                         other["pb"][0], other["pb"][1], gr):
                thru += 1
    return thru, cross, d2


def _gate_cands(base_edges, nodes, g, inc, boxes, bb, placed, gap, cur_ok):
    """一扇门的候选位置（Sunset `GateEdges.Place` 的五类，按我们的坐标重写）。

    ① **理想位**：把门洞对到邻居门洞上（`pa/pb` 的差）——门距为 0 的那个点；
    ② **贴轮廓**：按 y 带求左右边界、按 x 带求上下边界（不是"所有房间的外沿"，
       是"这一条带上最靠外的那个"——否则会生成一堆在区内部的位置）；
    ③ **外框四角**：Sunset 的保底，也是枢纽门（一门连四五向）唯一能去的地方；
    ④ **与已摆好的门同排**：让一排门在视觉上成行，这是"像作者"的最后一层；
    ⑤ **原位**：只在 `cur_ok`（作者候选的锚定档）里给，`guard` 不给——`guard` 是"修"，
       "原地不动"由"没有严格更优"这条兜，不需要把它塞进候选。
    """
    gw, gh = g["w"], g["h"]
    bx0, by0, bx1, by1 = bb
    cand = set()

    def add(x, y):
        cand.add((round(x), round(y)))

    for i in inc:                                   # ①
        e = base_edges[i]
        if str(e["a"]).upper() == str(g["name"]).upper():
            add(g["x"] + e["pb"][0] - e["pa"][0], g["y"] + e["pb"][1] - e["pa"][1])
        else:
            add(g["x"] + e["pa"][0] - e["pb"][0], g["y"] + e["pa"][1] - e["pb"][1])

    ys = sorted({round(v) for (x, y, w, h) in boxes
                 for v in (y, y + (h - gh) / 2.0, y + h - gh)})       # ②
    xs = sorted({round(v) for (x, y, w, h) in boxes
                 for v in (x, x + (w - gw) / 2.0, x + w - gw)})
    for y in ys:
        lo = hi = None
        for (x, yy, w, h) in boxes:
            if y < yy + h + gap and y + gh + gap > yy:
                lo = x if lo is None else min(lo, x)
                hi = x + w if hi is None else max(hi, x + w)
        if lo is not None:
            add(lo - gw - gap, y)
            add(hi + gap, y)
    for x in xs:
        lo = hi = None
        for (xx, y, w, h) in boxes:
            if x < xx + w + gap and x + gw + gap > xx:
                lo = y if lo is None else min(lo, y)
                hi = y + h if hi is None else max(hi, y + h)
        if lo is not None:
            add(x, lo - gh - gap)
            add(x, hi + gap)

    add(bx0 - gw - gap, by0)                          # ③
    add(bx1 + gap, by0)
    add(bx0, by0 - gh - gap)
    add(bx0, by1 + gap)

    for p in placed:                                  # ④
        add(p["x"] + p["w"] + gap, by0 - gh - gap)
        add(p["x"], by0 - gh - gap)

    if cur_ok:                                        # ⑤
        add(g["x"], g["y"])
        for i in inc:
            e = base_edges[i]
            if str(e["a"]).upper() == str(g["name"]).upper():
                dx, dy = e["pa"][0] - e["pb"][0], e["pa"][1] - e["pb"][1]
            else:
                dx, dy = e["pb"][0] - e["pa"][0], e["pb"][1] - e["pa"][1]
            for f in (0.8, 1.2, 1.4, 1.7):
                add(g["x"] + dx * (f - 1.0), g["y"] + dy * (f - 1.0))
            nn = math.hypot(dx, dy) or 1.0
            px, py = -dy / nn, dx / nn
            for t in (-2, -1, 1, 2):
                add(g["x"] + px * 8 * t, g["y"] + py * 8 * t)
    return cand


def _gate_edges(edges, inc, gname, box):
    """只重算这扇门自己那几条边的门点（其余边原样共享）。

    门一动，`pa/pb` 只有它自己那一端变——另一端还是邻居，没动。所以不必像 `_repoint`
    那样把整张图的边重建一遍：候选集动辄几百个，一次全量重建就是 O(候选 × 边数)。
    """
    out = list(edges)
    for i in inc:
        e = edges[i]
        if str(e["a"]).upper() == gname:
            pa = box.door({"side": e.get("side_a"), "t": e.get("ta")})
            out[i] = dict(e, pa=[round(pa[0], 3), round(pa[1], 3)])
        else:
            pb = box.door({"side": e.get("side_b"), "t": e.get("tb")})
            out[i] = dict(e, pb=[round(pb[0], 3), round(pb[1], 3)])
    return out


def _gate_d2(edges, inc, gname, box):
    """只算门距²：候选排序用（按门距从小到大试，遇到 `(0, 0)` 就停——Sunset 的早停）。"""
    d2 = 0.0
    for i in inc:
        e = edges[i]
        if str(e["a"]).upper() == gname:
            pa = box.door({"side": e.get("side_a"), "t": e.get("ta")})
            pb = e["pb"]
        else:
            pa = e["pa"]
            pb = box.door({"side": e.get("side_b"), "t": e.get("tb")})
        d2 += (pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2
    return d2


def _gate_stage(res, o):
    """**守卫式门房外挂**（G2）：把 `GATE_*` 当作"出口"单独摆，不参与主区排布。

    规则（与可行性文档 §5.3 的四档一一对应）：

    | 门的状况 | 处理 |
    |---|---|
    | 自己的边 `穿房=0` 且 `交叉=0` | **原地不动**（`exp_gate_keep=1`） |
    | 脏，但候选里没有**严格更优**的 | 原地不动 |
    | 脏，且有严格更优的**轮廓外**位置 | 按 `(穿房, 交叉, Σ门距², 是否原位)` 挑一个 |
    | 没有作者坐标 / 不是守卫档 | 同上（唯一可用的就是算法） |

    两条守卫是 Sunset 没有的，也是这条路能不能用的关键：

    1. **干净不动**。HI 实测：把一扇本来就干净的门外挂出去，穿房 0→1、门距 11→26。
       我们是 `repair` 问题，不是 `generate` 问题。
    2. **只接受严格变好**。候选是离散的，最优候选也可能比现状差（HH 的 `GATE_AB_HH`
       从 `(1,1)` 到 `(2,0)`）。不加这条，全库出现 3 个区"越修越差"（HH 2→5、SB 3→4、XM 0→1）。

    外加一条防"门失联"：`exp_gate_max`（默认 350 格）。只按 `(穿房, 交叉)` 走，SL 会把门
    甩到 648 格外、LM 到 377——穿房是少了，门也找不着了。超限的候选直接作废，全作废就留在原地。

    `exp_gate=0` 直接返回 None：一个字节都不碰，逐字节回到 G1 的输出。
    """
    mode = int(o.get("exp_gate") or 0)
    if mode <= 0:
        return None
    nodes = res["nodes"]
    gates = sorted((n for n in nodes if str(n["name"]).upper().startswith("GATE_")),
                   key=lambda n: str(n["name"]).upper())
    if not gates:
        return None
    gap = float(o.get("exp_gate_gap") if o.get("exp_gate_gap") is not None else 8.0)
    keep = bool(int(o.get("exp_gate_keep") if o.get("exp_gate_keep") is not None else 1))
    dmax = float(o.get("exp_gate_max") or 0.0)
    budget = [int(o.get("exp_gate_budget") or 20000)]
    locked = {str(x).upper() for x in (o.get("_pinned") or ())}
    # 进场先按当前坐标把门点重建一遍：`_Cost` 的增量维护、`st.flush()` 的取整都会让
    # `edges` 里的 `pa/pb` 与 `nodes` 差一点点。差一点点在这里是致命的——before/after
    # 要能直接相比，候选评分也要和"现状"在同一个坐标系里。
    res["edges"] = _repoint(res, nodes)
    edges0 = res["edges"]

    rect = {str(n["name"]).upper(): [float(n["x"]), float(n["y"]),
                                    float(n["w"]), float(n["h"])] for n in nodes}
    before_thru = before_cross = 0
    before_max = 0.0
    for g in gates:
        t, c, d2 = _gate_cost(edges0, rect, str(g["name"]).upper())
        before_thru += t
        before_cross += c
        before_max = max(before_max, math.sqrt(d2) if d2 else 0.0)

    # 轮廓只由**普通房间**定义，摆门不会改变它——所以这个盒子在整段里是常量。
    boxes = _gate_rects(nodes)
    if not boxes:
        return None
    bb = (min(b[0] for b in boxes), min(b[1] for b in boxes),
          max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes))

    stat = {"mode": mode, "n": len(gates), "kept": 0, "moved": 0,
            "capped": 0, "fallback": 0, "pinned": 0, "clash": 0, "budget": 0,
            "hub": [], "hub_moved": 0, "max_deg": 0}
    placed = []
    for g in gates:
        gname = str(g["name"]).upper()
        if gname in locked:                        # 人工层钉过的门：不参与（§9 风险 3）
            stat["pinned"] += 1
            placed.append(dict(g))
            continue
        inc = [i for i, e in enumerate(edges0)
               if gname in (str(e["a"]).upper(), str(e["b"]).upper())]
        # 枢纽门：连 ≥3 个方向的出口（RW2 那位八向）。它们常常几何无解——摆哪都切房，
        # 只能靠"外框四角"兜底。这里只**记账**（给 UI 标个记号），不改变处理逻辑：
        # 拍板已明确"枢纽门允许单独外挂到区角"，多余的特殊策略只会让结果更难解释。
        if len(inc) >= 3:
            stat["hub"].append({"name": g["name"], "deg": len(inc)})
        stat["max_deg"] = max(stat["max_deg"], len(inc))
        t0, c0, d20 = _gate_cost(edges0, rect, gname)
        # 已经摆好的门之间不许压：先按名字序处理，"干净就先占位"的那扇会挡住后面的人，
        # 所以后面这一扇必须**让步**（它现在是脏的/可动的）。反过来，一扇干净的门如果
        # 和已摆好的门压着，它自己也得让——否则"干净不动"就会把重叠留在图上（HH 实测
        # `GATE_AB_HH` 先被挪到 `GATE_DS_HH` 旁边、DS 又因为干净而不动，结果 1 处重叠）。
        clash = any(_overlap([g["x"], g["y"], g["w"], g["h"]],
                             [p["x"], p["y"], p["w"], p["h"]], 1e-6) for p in placed)
        if clash:
            stat["clash"] += 1
        if mode == 1 and keep and t0 == 0 and c0 == 0 and not clash:
            stat["kept"] += 1                      # 守卫 ①：干净不动
            placed.append(dict(g))
            continue

        cand = _gate_cands(edges0, nodes, g, inc, boxes, bb, placed, gap, cur_ok=False)
        box = engine_zq.Box(g["name"], g["w"], g["h"], g.get("room"))
        # 先做**便宜**的筛选（外圈 / 不压已摆门 / 门距上限），再按门距² 从小到大算全账。
        # 为什么排序：门距最大的候选几乎必然切一堆房子，先算它们纯浪费；而且
        # `(0, 0)` 一旦出现就可以整段收工（Sunset 的早停）。RW2 靠这一条从 24s 降到 2s。
        cheap = []
        capped = False
        for (cx, cy) in cand:
            if budget[0] <= 0:
                stat["budget"] = 1
                break
            if not _gate_exterior((float(cx), float(cy)), (g["w"], g["h"]), boxes, gap):
                continue
            # **硬约束：不许压到任何一间普通房**。`exterior` 只保证"有一侧朝外"，
            # 左边界朝外的位置照样可能压在右边的房间上（实测 CC/HH/RF/SH 各 1 处）。
            # 门房 `overlaps` 是验收硬闸，候选阶段就得挡住。
            if any(_overlap([float(cx), float(cy), float(g["w"]), float(g["h"])], b)
                   for b in boxes):
                continue
            if any(_gate_touch([cx, cy, g["w"], g["h"]],
                               [p["x"], p["y"], p["w"], p["h"]], gap) for p in placed):
                continue
            box.x, box.y = float(cx), float(cy)
            d2 = _gate_d2(edges0, inc, gname, box)
            if dmax > 0 and d2 and math.sqrt(d2) > dmax \
                    and math.sqrt(d2) > math.sqrt(d20 or 0.0) + 1.0:
                # §5.4：门不能失联——但只拦"比现在更远"的候选。RW2 那种枢纽门起点
                # 就已经 2000+，拦掉一切等于把它钉死；允许"变短但仍超限"才有得修。
                capped = True
                continue
            budget[0] -= 1
            cheap.append((d2, cx, cy,
                          abs(cx - g["x"]) < 0.6 and abs(cy - g["y"]) < 0.6))
        cheap.sort()

        scored = []
        for (d2, cx, cy, is_cur) in cheap:
            if budget[0] <= 0:
                stat["budget"] = 1
                break
            budget[0] -= 1
            box.x, box.y = float(cx), float(cy)
            tr = dict(rect)
            tr[gname] = [float(cx), float(cy), float(g["w"]), float(g["h"])]
            t, c, d2b = _gate_cost(_gate_edges(edges0, inc, gname, box), tr, gname)
            scored.append(((t, c, d2b), cx, cy, is_cur))
            if t == 0 and c == 0:                  # 早停：已经没有可修的了
                break

        if not scored:
            if capped:
                stat["capped"] += 1
                placed.append(dict(g))
                continue
            # 一个合格候选都没有：保底放到左上外（Sunset 的 fallback），记账
            nx, ny = bb[0] - g["w"] - gap, bb[1] - g["h"] - gap
            stat["fallback"] += 1
        else:
            (t, c, d2), nx, ny, _cur = min(
                scored, key=lambda s: (s[0][0], s[0][1], s[0][2], 0 if s[3] else 1))
            # 守卫 ②：**穿房必须真的变少**才算"修好了"。
            # 只比交叉不行：UF 实测一扇 `穿房 0/交叉 2` 的门被挪到区外换成交叉 1，
            # 代价是 quad −3.5——作者摆的那扇门本来就没穿房，动它只是把线改了个方向。
            # 唯一例外是"它自己挡着别人"（`clash`）：那就允许"穿房不变、只换位置"。
            if mode == 1 and not (t < t0 or (clash and t <= t0)):
                stat["kept"] += 1
                placed.append(dict(g))
                continue
        if abs(nx - g["x"]) > 0.6 or abs(ny - g["y"]) > 0.6:
            g["x"], g["y"] = float(nx), float(ny)
            rect[gname] = [g["x"], g["y"], float(g["w"]), float(g["h"])]
            stat["moved"] += 1
            if len(inc) >= 3:
                stat["hub_moved"] += 1
        placed.append(dict(g))

    res["edges"] = _repoint(res, nodes)
    after_thru = after_cross = 0
    after_max = 0.0
    for g in gates:
        t, c, d2 = _gate_cost(res["edges"], rect, str(g["name"]).upper())
        after_thru += t
        after_cross += c
        after_max = max(after_max, math.sqrt(d2) if d2 else 0.0)
    stat["before"] = [before_thru, before_cross, round(before_max, 1)]
    stat["after"] = [after_thru, after_cross, round(after_max, 1)]
    return stat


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
    # 记下**纯 zq 播种**的外接框：前端的缩放基准要用它（不是局部搜索之后的）。
    # 理由见 `_zoom_ref` —— 基准必须钉在"以前那张图"的尺寸上，不能跟着我们改了多少走。
    zb = _zoom_ref(res)
    st = _Cost(res, o.get("exp_side", 1.0), int(o.get("exp_side_hard", 1))) 
    # V1.42-G1：大门从"能挪的东西"里摘出来。它们是区域出口，位置该由门阶段单独决定，
    # 不该在坐标下降里为了省一条穿房被推着跑。`exp_gate_pin=0` 逐字节回到旧行为。
    pin = _gate_names(res) if int(o.get("exp_gate_pin") or 0) else frozenset()
    before = st.parts()
    b = [budget]
    # P3 的三段顺序是测出来的，不是拍的：
    #   ① 结构修复（子树搬家 / 换位）——必须**在**坐标下降之前。刚播完种的布局还有缝，
    #      整棵子树搬过去才有地方落；先跑坐标下降会把每间房顶进它的局部最优，
    #      子树一动就压到别人，于是 `eval_set` 全部 INF、修复一步也做不成（实测 fix=0）。
    #   ② 坐标下降收细节。
    #   ③ 换位——它只换两间房的位置，不需要空地，放最后也能生效。
    n_fix = n_swap = n_slot = 0
    if int(o.get("exp_repair") or 0):
        n_fix, _why_fix = _repair_sides(st, b, float(o.get("gap", 6.0)) / 2.0,
                                        max_sub=int(o.get("exp_repair_max", 120)),
                                        pin=pin)
    n_move, why = _improve(st, b, pin=pin)
    if int(o.get("exp_reslot") or 0):
        n_slot, _why_slot = _reslot_pass(st, b, float(o.get("gap", 6.0)) / 2.0,
                                         min_gain=float(o.get("exp_reslot_gain", 1.0)),
                                         pin=pin)
        if n_slot:
            n_move += _improve(st, b, pin=pin)[0]
    if int(o.get("exp_swap") or 0):
        n_swap, _why_sw = _swap_pass(st, b, pin=pin)
        if n_swap:
            n_move += _improve(st, b, pin=pin)[0]
    n_gate = 0
    if int(o.get("exp_gate_out") or 0):
        n_gate = _gates_outward(st, b, float(o.get("gap", 6.0)))
    st.flush()
    st = _Cost(res, o.get("exp_side", 1.0), int(o.get("exp_side_hard", 1)))  # 坐标取整过
    if zb:
        res["stats"]["zq_bounds"] = zb
    info = {"seed": label, "before": before, "after": st.parts(),
            "moves": n_move, "side_fix": n_fix, "reslot": n_slot, "swap": n_swap,
            "gate_moves": n_gate, "gate_pinned": len(pin),
            "stop": why, "budget_left": b[0], "cost": round(st.cost(), 1)}
    return res, info


def _plan_door_sides(rooms):
    """按「两端四假设」把每条连接表的边拆成两端各自的侧向，写进 `Room.exit_side`。

    为什么不在 `doorrule` 里逐端判：单端只看"门格到哪面墙近"，而表里的 `u/v` 是**门洞
    起始格**，离墙常有 5–20 格（本机 707 个样本，最近墙距离 p90 > 12），贴角处会判反。
    两端的坐标 + 两个房间的尺寸放在一起，才有四个候选残差可比 —— 这正是 Sunset 的做法，
    也是 P0 里唯一真正有效的口径。

    返回成功配对的边数（两端都 `valid` 才算）。
    """
    by = {}
    for room in rooms:
        by[str(room.name).upper()] = room
    plan = 0
    for room in rooms:
        for ex in room.exits or []:
            to = str(ex[2] or "").upper()
            if not to or to == room.name.upper():
                continue
            other = by.get(to)
            if other is None:
                continue
            key = (ex[0], ex[1])
            rec_a = (getattr(room, "exit_dc", None) or {}).get(key)
            if not rec_a or rec_a[1] != "valid":
                continue
            back = next((e for e in (other.exits or [])
                         if str(e[2] or "").upper() == room.name.upper()), None)
            if back is None:
                continue
            rec_b = (getattr(other, "exit_dc", None) or {}).get((back[0], back[1]))
            if not rec_b or rec_b[1] != "valid":
                continue
            # exit_dc 是 y 向下；四假设用 y 向上，先翻回去
            ux, uy = rec_a[0][0], room.h - 1 - rec_a[0][1]
            vx, vy = rec_b[0][0], other.h - 1 - rec_b[0][1]
            r = [ux + other.w - vx, room.w - ux + vx,
                 room.h - uy + vy, uy + other.h - vy]
            side = "LRUD"[r.index(min(r))]
            room.exit_side[key] = side
            other.exit_side[(back[0], back[1])] = _OPP[side]
            plan += 1
    return plan


def _table_quality(rooms):
    """连接表的**自洽度**：表推出来的侧向 vs 作者原图（`mapPos`）的侧向。

    这是决定「这张表值不值得信」的唯一可用判据，而且**运行时可算**——`Room.world`
    就是地图行前四个数（1/3 格、y 向上），`Room.exit_dc` 是表里的门格，两者都在手里，
    不需要额外落盘任何东西。

    为什么要门控（实测，quad）：
        FR 自洽 87.1% → 78.6 ⇒ 81.3（采信表，+2.7）
        HI 自洽 88.7% → 采信也变好
        TX 自洽 74.4% → 83.1 ⇒ **59.9**（灾难）
        NF 自洽 60.0% → 77.0 ⇒ **61.6**
        LF 自洽 69.3% → 92.6 ⇒ 84.9
    表自己在跟作者原图打架的区，越信它越错。所以只在自洽度够高时启用，
    阈值 0.85（FR/HI 过，TX/NF/LF/GW/SH/MS 不过）。
    """
    by = {str(r.name).upper(): r for r in rooms}
    agree = n = 0
    for room in rooms:
        if not room.world:
            continue
        na = str(room.name).upper()
        for ex in room.exits or []:
            to = str(ex[2] or "").upper()
            if not to or to not in by or to <= na:      # 每条边只算一次
                continue
            other = by[to]
            if not other.world:
                continue
            rec_a = (getattr(room, "exit_dc", None) or {}).get((ex[0], ex[1]))
            if not rec_a or rec_a[1] != "valid":
                continue
            back = next((e for e in (other.exits or [])
                         if str(e[2] or "").upper() == na), None)
            if back is None:
                continue
            rec_b = (getattr(other, "exit_dc", None) or {}).get((back[0], back[1]))
            if not rec_b or rec_b[1] != "valid":
                continue
            ux, uy = rec_a[0][0], room.h - 1 - rec_a[0][1]
            vx, vy = rec_b[0][0], other.h - 1 - rec_b[0][1]
            res = [ux + other.w - vx, room.w - ux + vx,
                   room.h - uy + vy, uy + other.h - vy]
            tside = "LRUD"[res.index(min(res))]
            ax = (float(room.world[0]) + float(room.world[2])) / 2.0
            ay = (float(room.world[1]) + float(room.world[3])) / 2.0
            bx = (float(other.world[0]) + float(other.world[2])) / 2.0
            byy = (float(other.world[1]) + float(other.world[3])) / 2.0
            dx, dy = bx - ax, byy - ay
            mside = ("R" if dx > 0 else "L") if abs(dx) >= abs(dy) else ("U" if dy > 0 else "D")
            n += 1
            agree += (tside == mside)
    return (float(agree) / n if n else 0.0), n


def _score_ref(res, ref):
    """按**固定的参考侧向**给一份布局打分（只借 `_Cost`，算完把 `side_a` 还原）。

    为什么需要它：挑"要不要信连接表"的时候，两个候选各自的 `side_a` 不一样
    （一个来自表、一个来自几何），直接比 `cost()` 是自己给自己打分，永远平手。
    把两边都换到同一套参考（表的侧向）上再比，才是"照表看谁更对"。
    """
    edges = res["edges"]
    saved = [(e, e.get("side_a")) for e in edges]
    for e in edges:
        k = (e["a"].upper(), e["b"].upper())
        if k in ref:
            e["side_a"] = ref[k]
        elif (k[1], k[0]) in ref:
            e["side_a"] = _OPP[ref[(k[1], k[0])]]
    try:
        st = _Cost(res, 1.0, 1)
        return {"ov": st._ov_all(), "bad": sum(1 for f in st.bad if f),
                "ang": round(sum(st.ang), 3), "thru": sum(st.through),
                "cross": st._cross_all(), "d2": round(sum(st.d2), 1)}
    finally:
        for e, v in saved:
            e["side_a"] = v


def _layout_from_sunset(rooms, o):
    """从 Sunset 的排布缓存直接出图。返回 `res` 或 None（拿不到/不可信就退回正常排布）。

    为什么这么干：Sunset 在游戏里算完会把结果缓存到
    `%LOCALAPPDATA%Low\\Videocult\\Rain World\\Sunset\\<REGION>.layout`。
    它的坐标与作者原图（`mapPos`）的相关系数在 0.96–1.00 之间（FR 168 间实测），
    也就是**它摆出来的其实基本就是作者原图**——这正是我们靠自己推门位永远达不到的东西。

    实现上只换坐标，不换拓扑：edges 仍然由 zq 生成（门端参数 `side_a` / `ta` 原样保留），
    只是把 `pa/pb` 按新坐标重算一遍。这样渲染、统计、导出全都不用改。
    """
    code = str(o.get("_code") or "").upper()
    if not code:
        return None
    got = sunset_cache.resolve(code, rooms)
    if not got:
        return None
    pos = got["pos"]

    # 拓扑与门端参数来自 zq：这里只要结构，不关心它摆在哪。
    base = engine_zq.build(rooms, o)
    nodes = []
    for n in base["nodes"]:
        c = pos.get(n["name"].upper())
        if c:
            nodes.append(dict(n, x=round(c[0] - n["w"] / 2.0, 3),
                                 y=round(c[1] - n["h"] / 2.0, 3)))
        else:
            nodes.append(dict(n, _sun_miss=True))

    # 缓存没覆盖到的房间（模组后加的门/停尸房之类）不能就这么留在 zq 的旧位置上——
    # 旧位置和新布局一点关系都没有，十有八九压在别人身上。把它们按 zq 的相对排布
    # 整体挪到主线外接框的右侧，留一列"补位区"。
    miss = [n for n in nodes if n.get("_sun_miss")]
    if miss:
        have = [n for n in nodes if not n.get("_sun_miss")]
        if have:
            x1 = max(n["x"] + n["w"] for n in have)
            mx = min(n["x"] for n in miss)
            my = min(n["y"] for n in miss)
            gap = float(o.get("gap", 6.0))
            for n in miss:
                n["x"] = round(x1 + gap + (n["x"] - mx), 3)
                n["y"] = round(n["y"] - my, 3)
    for n in nodes:
        n.pop("_sun_miss", None)

    # 归一化到 (0,0) 起
    x0 = min(n["x"] for n in nodes)
    y0 = min(n["y"] for n in nodes)
    if x0 or y0:
        for n in nodes:
            n["x"] = round(n["x"] - x0, 3)
            n["y"] = round(n["y"] - y0, 3)

    # 门点重算：`Box.door(end)` 只看 side/t，所以端参数原样搬过来就行
    box = {}
    for n in nodes:
        b = engine_zq.Box(n["name"], n["w"], n["h"], n.get("room"))
        b.x, b.y = float(n["x"]), float(n["y"])
        box[n["name"].upper()] = b
    edges = []
    for e in base["edges"]:
        a = box.get(str(e["a"]).upper())
        b = box.get(str(e["b"]).upper())
        if not a or not b:
            continue
        pa = a.door({"side": e.get("side_a"), "t": e.get("ta")})
        pb = b.door({"side": e.get("side_b"), "t": e.get("tb")})
        edges.append(dict(e, pa=[round(pa[0], 3), round(pa[1], 3)],
                          pb=[round(pb[0], 3), round(pb[1], 3)]))

    st = _Cost({"nodes": nodes, "edges": edges}, 0.0, 0)
    p = st.parts()
    x1 = max(n["x"] + n["w"] for n in nodes)
    y1 = max(n["y"] + n["h"] for n in nodes)
    out = {"nodes": nodes, "edges": edges, "stats": dict(base["stats"])}
    out["stats"].update({
        "engine": "exp",
        "overlaps": p["overlaps"],
        "bounds": [0.0, 0.0, x1, y1],
        "rooms": len(nodes),
        "edges": len(edges),
    })
    out["stats"]["exp"] = {
        "objective": p,
        "seed": "sunset",
        "missing": len(miss),
        "cache": {k: got[k] for k in ("cov", "ov", "agree", "order", "flip", "rows")},
        "weights": {"overlap": W_OV, "through": W_THRU, "cross": W_CROSS, "d2": W_D2},
    }
    return out


def _repoint(base, nodes):
    """按新坐标把 zq 的边重算门点。拓扑与门端参数（`side_a` / `ta`）原样保留。"""
    box = {}
    for n in nodes:
        b = engine_zq.Box(n["name"], n["w"], n["h"], n.get("room"))
        b.x, b.y = float(n["x"]), float(n["y"])
        box[str(n["name"]).upper()] = b
    edges = []
    for e in base["edges"]:
        a = box.get(str(e["a"]).upper())
        b = box.get(str(e["b"]).upper())
        if not a or not b:
            continue
        pa = a.door({"side": e.get("side_a"), "t": e.get("ta")})
        pb = b.door({"side": e.get("side_b"), "t": e.get("tb")})
        edges.append(dict(e, pa=[round(pa[0], 3), round(pa[1], 3)],
                          pb=[round(pb[0], 3), round(pb[1], 3)]))
    return edges


def _author_points(rooms):
    """`Room.world` → {名字: (cx, cy)}。

    `Room.world` 是 `map_<reg>.txt` 房间行里的**两个对角**（世界像素、y 向上，
    宽高可正可负），所以取中点才稳——与 `build/check_regmap_shape.py` 的 `truth_map`
    同一口径。它是作者亲手摆的那张图的坐标，不是我们算出来的。
    """
    pts = {}
    for r in rooms:
        w = getattr(r, "world", None)
        if not w or len(w) < 4:
            continue
        try:
            x0, y0, x1, y1 = (float(v) for v in w[:4])
        except (TypeError, ValueError):
            continue
        if x1 == x0 and y1 == y0:
            continue
        pts[str(r.name).upper()] = ((x0 + x1) * 0.5, (y0 + y1) * 0.5)
    return pts


def _author_scale(base, base_nodes, pts):
    """作者坐标 → 布局单位的尺度：用**连线中心距的中位数**标定。

    为什么不按包围盒比例：作者图的外接框含作者画图时的留白，布局框含每间房的
    渲染尺寸，两者不是一回事（CC 按包围盒算会缩到 0.12，房间直接全压在一起）。
    连线中心距是两边都有的同一个量，而且 zq 的排法本身无重叠，可以当基准。
    """
    ca = {str(n["name"]).upper(): (n["x"] + n["w"] * 0.5, n["y"] + n["h"] * 0.5)
          for n in base_nodes}
    da, dl = [], []
    for e in base.get("edges") or []:
        ka, kb = str(e["a"]).upper(), str(e["b"]).upper()
        if ka in pts and kb in pts:
            da.append(math.hypot(pts[ka][0] - pts[kb][0], pts[ka][1] - pts[kb][1]))
        if ka in ca and kb in ca:
            dl.append(math.hypot(ca[ka][0] - ca[kb][0], ca[ka][1] - ca[kb][1]))
    if len(da) < 5 or len(dl) < 5:
        return None
    ma = sorted(da)[len(da) // 2]
    ml = sorted(dl)[len(dl) // 2]
    return (ml / ma) if ma > 1e-6 else None


def _separate(nodes, rounds=80, pin=frozenset()):
    """重叠分离：按「最小穿透轴」把压在一起的两间房对推开（Sunset `Separate` 同款）。

    为什么必须先做这一步：作者坐标的**缝**是按图标留的，换成我们的渲染尺寸后经常贴住；
    而 `_improve.try_step` 的规矩是「挪完不许有重叠」——一间已经压着的房根本迈不出
    第一步（往任何方向挪一格都还压着），于是一堆重叠会原样留到候选比较里。
    先硬推开、再局部收细节，就是 Sunset 里 `Relax` 与 `Improve` 的先后关系。
    """
    if len(nodes) < 2:
        return
    bx = [[float(n["x"]), float(n["y"]), float(n["w"]), float(n["h"])] for n in nodes]
    # 权重：门（`pin`）只被推开、不推别人；门与门之间各让一半。
    # 不加这个，一间压着别人的大门会把人家整间房顶走——而那间房是作者摆的。
    names = [str(n["name"]).upper() for n in nodes]
    pinned = [k in pin for k in names]
    n = len(bx)
    for _ in range(rounds):
        dirty = False
        for i in range(n):
            a = bx[i]
            for j in range(i + 1, n):
                b = bx[j]
                ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
                oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
                if ox <= 1e-6 or oy <= 1e-6:
                    continue
                dirty = True
                pa, pb = pinned[i], pinned[j]
                if pa and pb:                  # 两扇门互压：各让一半
                    wa = wb = 0.5
                elif pa:                       # 门让路、房不动（作者摆的房不许被门顶走）
                    wa, wb = 1.0, 0.0
                elif pb:
                    wa, wb = 0.0, 1.0
                else:
                    wa = wb = 0.5
                if ox <= oy:
                    s = 1.0 if (a[0] + a[2] * 0.5) <= (b[0] + b[2] * 0.5) else -1.0
                    d = (ox + 0.1) * s
                    a[0] -= d * wa
                    b[0] += d * wb
                else:
                    s = 1.0 if (a[1] + a[3] * 0.5) <= (b[1] + b[3] * 0.5) else -1.0
                    d = (oy + 0.1) * s
                    a[1] -= d * wa
                    b[1] += d * wb
        if not dirty:
            break
    for k, node in enumerate(nodes):
        node["x"] = round(bx[k][0], 3)
        node["y"] = round(bx[k][1], 3)


def _agree(res, pts):
    """候选布局与作者图的**方位一致率**（同一连通分量内的全部房间对）。

    这是引擎内部唯一"不瞎猜"的择优依据：它和 `check_regmap_shape.py` 的 `quad`
    是同一个量（尺度/平移/翻转无关），只是参考换成 `Room.world`。为什么必须有它——
    穿房/交叉在我们的坐标系里**系统性歧视作者候选**：作者图是照着 48×35 图标画的，
    我们的框按真实比例、整体更大，线擦到框的概率天然更高。实测 47 个自排胜出的区里，
    强制用作者候选后 43 个 quad 更高、只有 1 个更低（SD），全靠这一项就能分开。

    为什么比**全部对**而不是只比连线：只比连线样本太小（Z2 只有 53 条边，差 1 条就是
    2 个百分点），而 quad 量的是全对——实测 Z2 全对差 6.5 分、连线只差 2 分，会挑错。
    跨分量的对仍然排除：那两块摆在哪边是自由的，量它只会量到运气。
    """
    nodes = res.get("nodes") or []
    if not pts or not nodes:
        return 0.0
    idx = {}
    pos = []
    apt = []
    for i, n in enumerate(nodes):
        k = str(n["name"]).upper()
        idx[k] = i
        pos.append((n["x"] + n["w"] * 0.5, n["y"] + n["h"] * 0.5))
        apt.append(pts.get(k))
    parent = list(range(len(nodes)))
    for e in res.get("edges") or []:
        a = idx.get(str(e["a"]).upper())
        b = idx.get(str(e["b"]).upper())
        if a is None or b is None:
            continue
        ra, rb = a, b
        while parent[ra] != ra:
            parent[ra] = parent[parent[ra]]
            ra = parent[ra]
        while parent[rb] != rb:
            parent[rb] = parent[parent[rb]]
            rb = parent[rb]
        if ra != rb:
            parent[rb] = ra
    groups = {}
    for i in range(len(nodes)):
        r = i
        while parent[r] != r:
            r = parent[r]
        groups.setdefault(r, []).append(i)

    _flip = {0: 0, 2: 2, 1: 3, 3: 1}          # y 轴镜像后的主轴四向
    up = dn = tot = 0
    for members in groups.values():
        m = len(members)
        if m < 2:
            continue
        for x in range(m):
            i = members[x]
            ai = apt[i]
            if ai is None:
                continue
            px, py = pos[i]
            for y in range(x + 1, m):
                j = members[y]
                aj = apt[j]
                if aj is None:
                    continue
                tot += 1
                p = _quad(pos[j][0] - px, pos[j][1] - py)       # 布局 y 向下
                a = _quad(aj[0] - ai[0], aj[1] - ai[1])          # 作者 y 向上
                if p == a:
                    up += 1
                if p == _flip[a]:
                    dn += 1
    if not tot:
        return 0.0
    # 上下轴整区取一种朝向（和尺子的 `_detect_flip` 同义）：布局 y 向下、作者 y 向上，
    # 正常是「翻转后对得上」；个别区的 map 行本身是 y 向下，取高的那个即可。
    return float(max(up, dn)) / tot


def _quad(dx, dy):
    """主轴四向：横着就分左右，竖着就分上下（与尺子的 `_quad` 同口径）。"""
    if abs(dx) >= abs(dy):
        return 0 if dx > 0 else 2                # 0=右 2=左
    return 1 if dy > 0 else 3                    # 1=下 3=上


def _unstack(st, rounds=40, pin=frozenset()):
    """把残余重叠的房间挪到**最近的空位**（贴邻居的四个方向里挑最近的那个）。

    为什么 `_separate` 之后还要这一步：分离是按"最小穿透轴"成对推的，三间以上互压时
    会形成循环，推 80 轮仍可能剩一两对（GH 实测 1 处）。而 `_improve.try_step` 的规矩是
    "挪完不许有重叠"，一间还压着的房它一步也迈不出去——所以必须在交给它之前清干净。
    这一步只在真的还有重叠时跑，正常区一次也不会进。
    """
    if not st._ov_all():
        return 0
    fixed = 0
    for _ in range(rounds):
        # 门排在前面：先让门让开，普通房间就不会被顶走。
        # `sorted` 是稳定排序，`pin` 为空时顺序与 `st.order` 完全一致——`exp_gate_pin=0`
        # 才因此能逐字节回到 V1.41，而不是"看起来差不多"。
        dirty = sorted((k for k in st.order if st._ov_of(k)),
                       key=lambda k: 0 if k in pin else 1)
        if not dirty:
            break
        for k in dirty:
            if not st._ov_of(k):          # 前面的门让开后，这间已经不压了
                continue
            r = st.rect[k]
            best = None
            for j in st.order:
                if j == k:
                    continue
                o = st.rect[j]
                for (x, y) in ((o[0] + o[2] + 0.6, r[1]), (o[0] - r[2] - 0.6, r[1]),
                               (r[0], o[1] + o[3] + 0.6), (r[0], o[1] - r[3] - 0.6)):
                    dx, dy = x - r[0], y - r[1]
                    d = dx * dx + dy * dy
                    if best is not None and d >= best[0]:
                        continue
                    st.shift(k, dx, dy)
                    free = not st._ov_of(k)
                    st.shift(k, -dx, -dy)
                    if free:
                        best = (d, dx, dy)
            if best:
                st.apply(k, best[1], best[2])
                fixed += 1
    return fixed


def _layout_from_author(rooms, o):
    """以**作者原图**为起点出图（V1.41）。返回 `res` 或 None（拿不到/覆盖不足就退回自排）。

    为什么终于认了这条：作者图一直都在我们手里——`Room.world` 就是 `map_<reg>.txt`
    的房间行，全库 6665 间房里 6088 间有坐标（91%），50/92 个区 100% 覆盖；比 Sunset
    缓存覆盖广得多（只有 22 个区），而且是**原图**，没经过它那套 8 格硬分离与分量重排。
    之前把它锁在"尺子"的位置上（`model.py` 那句"只用于交叉验"），于是所有排布都只能
    从连接表硬推——quad 84–92 就再上不去了，因为作者的信息根本不在连接表里。

    实现与 `_layout_from_sunset` 同构：只换坐标、不换拓扑（edges 仍由 zq 生成）。
    必须的三件事：

    1. **缩放**。`world` 的单位是作者画图用的坐标系（CC 全区只跨 1600 个单位），
       而布局单位是 `有效尺寸**0.75`。基准用**连线中心距的中位数**标定（`_author_scale`），
       只在压不开时才放宽到 1.15 / 1.3 倍。**不追缺陷**：穿房会随布局摊开单调下降，
       拿它当目标等于奖励"摊大饼"，图会散成星光（FR 放到 2.1 倍时穿房 40→20）。
    2. **先分离再局部搜**。作者坐标的缝是按图标留的，换成我们的渲染尺寸常贴住；
       而 `_improve.try_step` 要求"挪完不许重叠"，压着的房一步也迈不出去。
       所以 `_separate()`（成对推开）+ `_unstack()`（最近空位）先清干净，再交给 `_improve`。
    3. **方位项必须让路**。作者图与连接表本来就打架（`_table_quality` 量过：TX 47%、
       LF 69%），拿 `W_SIDE` 去拽它，等于先把答案拽走再去找答案。所以修复用
       `_Cost(res, 0.0, 0)`：方位只记账、不进代价、也不当硬闸。
    """
    pts = _author_points(rooms)
    cov = float(len(pts)) / float(max(1, len(rooms)))
    floor = float(o.get("exp_author_min", 0.60))
    if len(pts) < 8 or not rooms or cov < floor:
        return None

    base = engine_zq.build(rooms, o)
    if not base.get("nodes"):
        return None
    base_nodes = [dict(n) for n in base["nodes"]]

    ax = [p[0] for p in pts.values()]
    ay = [p[1] for p in pts.values()]
    ax0 = min(ax)
    ay1 = max(ay)

    bx0 = min(n["x"] for n in base_nodes)
    by0 = min(n["y"] for n in base_nodes)

    def place(s):
        """把作者图（有坐标的）与 zq（没坐标的）一起缩放进布局空间。"""
        out = []
        for n in base_nodes:
            k = str(n["name"]).upper()
            if k in pts:
                cx = (pts[k][0] - ax0) * s
                cy = (ay1 - pts[k][1]) * s          # 布局 y 向下，作者 y 向上
            else:
                cx = (n["x"] + n["w"] * 0.5 - bx0) * s
                cy = (n["y"] + n["h"] * 0.5 - by0) * s
            out.append(dict(n, x=round(cx - n["w"] * 0.5, 3),
                               y=round(cy - n["h"] * 0.5, 3)))
        return out

    s_fit = _author_scale(base, base_nodes, pts)
    if not s_fit:
        return None
    # 与 `_run` 同一口径：大门不参与推开/下降（V1.42-G1）
    pin = ({str(n["name"]).upper() for n in base_nodes if n.get("gate")}
           if int(o.get("exp_gate_pin") or 0) else frozenset())
    # 尺度只做**小幅**放宽，不追缺陷：穿房数会随布局摊开单调下降
    # （FR f=2.1 时穿房 40→20），拿它当目标就等于奖励"摊大饼"，图会散成星光。
    # 所以基准取 f=1（中位邻距对齐），只有在压不开时才放宽一档。
    cands = []
    for f in (1.0, 1.15, 1.3):
        s = s_fit * f
        nodes = place(s)
        _separate(nodes, pin=pin)
        res = {"nodes": nodes, "edges": _repoint(base, nodes)}
        st = _Cost(res, 0.0, 0)
        cands.append((st._ov_all(), f, s, res))
        if not cands[-1][0]:                # 已经不压了，不必再摊
            break
    # 只比"缺陷"，不比门距：这个候选的使命是**保住作者的排布**，不是收紧线长。
    cands.sort(key=lambda t: t[0])
    _k, f_best, s_best, best = cands[0]

    st = _Cost(best, 0.0, 0)
    budget = o.get("exp_author_budget")
    budget = 1200 if budget is None else int(budget)
    n_move = _improve(st, [budget], pin=pin)[0]
    n_fix = _unstack(st, pin=pin)
    if n_fix:
        n_move += _improve(st, [max(200, budget // 3)], pin=pin)[0]
    st.flush()
    # 门阶段（V1.42-G2）：作者候选同样要摆门——否则"两个候选用两把尺子比"。
    # 也必须放在 `st.flush()` 之后：门一动，门点全变，`_Cost` 的增量缓存得重算。
    ginfo = _gate_stage(best, o)
    st = _Cost(best, 0.0, 0)

    nodes = best["nodes"]
    edges = best["edges"]
    x1 = max(n["x"] + n["w"] for n in nodes)
    y1 = max(n["y"] + n["h"] for n in nodes)
    p = st.parts()
    out = {"nodes": nodes, "edges": edges, "stats": dict(base["stats"])}
    out["stats"].update({
        "engine": "exp",
        "overlaps": p["overlaps"],
        "bounds": [0.0, 0.0, x1, y1],
        "rooms": len(nodes),
        "edges": len(edges),
    })
    out["stats"]["exp"] = {
        "objective": p,
        "seed": "author",
        "cov": round(cov, 3),
        "missing": len(nodes) - len(pts),
        "scale": round(s_best, 4),
        "factor": f_best,
        "moves": n_move,
        "gate_pinned": len(pin),
        "sweep": [{"f": c[1], "ov": c[0]} for c in cands],
        "weights": {"overlap": W_OV, "through": W_THRU, "cross": W_CROSS, "d2": W_D2},
    }
    if ginfo:
        out["stats"]["exp"]["gate"] = ginfo
    return out


def _build_impl(rooms, o, planned=0, map_on=0, tq=0.0, tn=0):
    """跑一次完整的 exp（含多起点）。`build()` 可能调用它两次来比"信不信表"。"""
    budget = int(o.get("exp_budget") or 4000)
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
        st = _Cost(res, o.get("exp_side", 1.0), int(o.get("exp_side_hard", 1)))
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
    # 门阶段（V1.42-G2）：种子选完、主区定稿，再单独摆门。必须在 `_Cost` 重新取数之前，
    # 否则报出去的 `objective` 是"摆门之前"的账，和 `nodes` 对不上。
    ginfo = _gate_stage(res, o)
    st = _Cost(res, o.get("exp_side", 1.0), int(o.get("exp_side_hard", 1)))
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
            "door_pairs": planned,
            "table_q": round(tq, 3), "table_n": tn, "map_doors": map_on,
        },
    })
    if ginfo:
        res["stats"]["exp"]["gate"] = ginfo
    return res


def _zoom_ref(res):
    """布局的外接框宽高（布局单位）→ `stats["zoom_ref"]`。

    前端的缩放百分比 = `baseW / vb.w`，而 `baseW` 是"适应窗口"的视口宽度（跟着外接框走）。
    换到作者图之后外接框普遍变大（宽中位 ×1.28），于是同样的 4000% 下房间显得更小。
    把"自排布局"的外接框单独报出去，前端用它算百分比，同一百分比下的房间大小就回到
    接这条之前；几何一个字节都不用动。
    """
    b = (res.get("stats") or {}).get("bounds") or []
    if len(b) >= 4 and float(b[2]) > 0 and float(b[3]) > 0:
        return [round(float(b[2]), 3), round(float(b[3]), 3)]
    return None


def build(rooms, opts=None):
    o = dict(config.defaults())
    o.update(opts or {})
    if not rooms:
        return {"nodes": [], "edges": [], "stats": {"rooms": 0, "engine": "exp"}}

    # ---- 候选集：作者图 / Sunset 缓存 / 自排，同一把尺子上比（V1.41） ----
    # 为什么不直接生效：三个候选各有各的强项。作者图最像、但覆盖不全（缺的房要补位）；
    # 缓存是它的形变版、但只有 22 个区才有；自排在没有作者数据时是唯一解，而且在
    # LF / WSKB 这类区本来就比缓存准（LF 92.6 vs 88.0）。所以谁上，交给缺陷数说话：
    #   **重叠（容许 1 处）→ 穿房 → 交叉**，和 `_build_layout` 的闸二同一口径。
    mode = str(o.get("exp_seed") or "layout").lower()
    if mode == "layout":                    # 显式要求纯自排：不读作者图、不读缓存
        res = _build_layout(rooms, o)
        res["stats"]["zoom_ref"] = (res["stats"].get("zq_bounds")
                                    or _zoom_ref(res))
        return res

    miss = {}
    cands = []
    if mode in ("sunset", "auto"):
        sun = _layout_from_sunset(rooms, o)
        if sun is not None:
            cands.append(("sunset", 1, sun))
        else:
            miss["sunset"] = "no-cache"
    if mode in ("author", "auto") and int(o.get("exp_author", 1)):
        au = _layout_from_author(rooms, o)
        if au is not None:
            cands.append(("author", 0, au))
        else:
            miss["author"] = "coverage"

    if not cands:                           # 作者图与缓存都拿不到：正常排布并记一笔
        res = _build_layout(rooms, dict(o, exp_seed="layout"))
        res["stats"].setdefault("exp", {})["pick"] = "layout"
        res["stats"]["exp"]["miss"] = miss
        res["stats"]["zoom_ref"] = (res["stats"].get("zq_bounds")
                                    or _zoom_ref(res))
        return res

    # 试过"穿房 ≤5 就直接用缓存、不再自排"的短路，**全是误伤**：
    # CC（缓存 3 条、自排 1 条）和 WSKB（4 条 vs 1 条）都被跳过了对比，
    # quad 各掉 1.6 / 2.5。缓存版穿房少不代表比自排少，必须真比一次。
    lay = _build_layout(rooms, dict(o, exp_seed="layout"))
    cands.append(("layout", 2, lay))

    # 择优：**重叠 → 与作者图的方位一致率 → 穿房 → 交叉**。
    # 为什么把"一致率"抬到穿房前面：穿房/交叉在我们的坐标系里系统性歧视作者候选
    # （作者图照着 48×35 图标画，我们的框更大，线更容易擦到框）。实测 47 个自排胜出
    # 的区里，强制用作者候选后 43 个 quad 更高、只有 1 个（SD）更低——它的作者数据
    # 本身是坏的（穿房 145、交叉 111），而一致率正好能把它挑出来。
    pts = _author_points(rooms)
    for _n, _pr, c in cands:
        (c["stats"].get("exp") or {})["agree"] = round(_agree(c, pts), 3)

    def _obj(item):
        p = (item[2].get("stats", {}).get("exp") or {}).get("objective") or {}
        return int(p.get("overlaps", 0)), int(p.get("through", 0)), int(p.get("cross", 0))

    # 「坏候选」硬闸：比最干净的那个**同时**差 3 倍以上（且多出 20 条）就直接不选。
    # 只挡 SD 这类作者数据本身坏掉的区（穿房 145/交叉 111，而自排是 11/3），
    # 不挡 WAUA（48/67 vs 30/42，比例 1.6，两个候选都烂，作者仍更接近原图）。
    _clean = [_obj(c) for c in cands if _obj(c)[0] <= 1]
    floor_th = min((o[1] for o in _clean), default=0)
    floor_cr = min((o[2] for o in _clean), default=0)
    _ags = [float((c.get("stats", {}).get("exp") or {}).get("agree") or 0.0)
            for _n, _p, c in cands]

    def _other_agree(i):
        return max([a for j, a in enumerate(_ags) if j != i], default=0.0)

    def key(item):
        ov, th, cr = _obj(item)
        ex = item[2].get("stats", {}).get("exp") or {}
        i = next(j for j, t in enumerate(cands) if t[2] is item[2])
        ag = _ags[i]
        # 「坏候选」硬闸必须**同时**满足：① 缺陷是别人的 3 倍以上；② 它的方位一致率
        # 也没比别的候选高。只看缺陷会误伤 SE——作者图穿房 45、自排只有 8，可作者图的
        # 一致率是 0.968 对 0.815（quad 96.8 对 79.0）。反过来 SD 的一致率只高 0.045，
        # 却是 129 穿房换来的，那就是数据本身坏了，必须挡住。
        bad = (ov <= 1 and th > 3 * floor_th + 20 and cr > 3 * floor_cr + 20
               and ag <= _other_agree(i) + 0.05)
        # 重叠允许 1 处：MS 的缓存有 1 处 1 格的重叠（两个占位房咬了一点），
        # 但穿房 25→14、quad 90.1→92.7。为这一处重叠放弃整张图不划算。
        # 末位 `item[1]` 是平手时的偏好：作者图 > 缓存 > 自排。
        return (bad, ov > 1, -float(ex.get("agree") or 0.0), th, cr, item[1])

    name, _pri, out = min(cands, key=key)
    out["stats"]["exp"]["pick"] = name
    out["stats"]["exp"]["cand"] = {
        n: [(p or {}).get("overlaps"), (p or {}).get("through"), (p or {}).get("cross"),
            (c.get("stats", {}).get("exp") or {}).get("agree")]
        for n, _pr, c in cands
        for p in [(c.get("stats", {}).get("exp") or {}).get("objective")]
    }
    if miss:
        out["stats"]["exp"]["miss"] = miss
    # 缩放基准（V1.41.1）：**以自排布局的外接框**为准，不以最终选中的候选为准。
    # 前端把百分比算成 `baseW / vb.w`，baseW 来自"适应窗口"——图一变宽，同一个 4000%
    # 下每单位像素就变少，房间看着就小了（作者图比自排宽 28% 中位、FR 1.64 倍）。
    # 给一个稳定的基准，观感就回到接这条之前。详见 `MapStage.vue` 的 `zoomedPct()`。
    out["stats"]["zoom_ref"] = (lay["stats"].get("zq_bounds") or _zoom_ref(lay))
    return out


def _build_layout(rooms, o):
    if not rooms:
        return {"nodes": [], "edges": [], "stats": {"rooms": 0, "engine": "exp"}}

    # ---- 要不要信连接表 ----
    # 闸一：区域自洽度（表 vs 作者原图）。表自己跟原图打架的区，越信它越错。
    tq, tn = _table_quality(rooms)
    _tm = o.get("exp_map_doors_min")
    tmin = 0.80 if _tm is None else float(_tm)
    usable = bool(int(o.get("exp_map_doors") or 0)) and tn >= 20 and tq >= tmin
    if not usable:
        o["use_map_doors"] = 0
        o["exp_side"] = 0.0
        return _build_impl(rooms, o, 0, 0, tq, tn)

    for room in rooms:
        room.exit_side = {}              # 每次重建，避免上一轮的残留
    planned = _plan_door_sides(rooms)
    if not planned:                      # 一条也没配上，等于没有表
        o["use_map_doors"] = 0
        o["exp_side"] = 0.0
        return _build_impl(rooms, o, 0, 0, tq, tn)

    # ---- 闸二：两个候选，用同一把固定参考尺择优 ----
    # 只有自洽度闸挡不住"信了反而更差"的区：高自洽的 13 个区里，
    # FR +3.4 / WARA +4.9，但 OL −3.6 / WARF −2.8，净收益接近 0。
    # 那就别猜了——两种都排一遍，拿"表"当裁判比一次。
    sk = float(o.get("exp_side", 1.0))
    oA = dict(o)
    oA["use_map_doors"] = 0
    oA["exp_side"] = 0.0 if int(o.get("exp_side_auto", 1)) else sk
    oB = dict(o)
    oB["use_map_doors"] = 1
    oB["exp_side"] = sk
    rA = _build_impl(rooms, oA, 0, 0, tq, tn)
    rB = _build_impl(rooms, oB, planned, 1, tq, tn)

    ref = {(e["a"].upper(), e["b"].upper()): e["side_a"] for e in rB["edges"]}
    sA = _score_ref(rA, ref)
    sB = _score_ref(rB, ref)

    # 裁判口径：**重叠 → 穿房 → 交叉**，方位违反只当参考、不进比较。
    # 为什么把方位降级：它和 `quad` 并不同向。OL 上信表能把方位违反从 8 条压到 0 条，
    # 代价是 8 条线穿房，`quad` 反而 94.8→91.2；FR 则相反（19→6 条，穿房 73→71，quad +3.4）。
    # 按"方位优先"去挑，OL 一定会挑错。按"穿房优先"，三例全对（FR 挑表、OL/WARF 挑几何）。
    kA = (sA["ov"], sA["thru"], sA["cross"])
    kB = (sB["ov"], sB["thru"], sB["cross"])
    pick = "map" if kB < kA else "geometry"
    out = rB if pick == "map" else rA
    out["stats"]["exp"]["pick"] = pick
    out["stats"]["exp"]["cand"] = {"geometry": sA, "map": sB}
    return out
