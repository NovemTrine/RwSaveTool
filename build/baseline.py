"""行为基线四件套（V1.3.3 · W-09）。

为什么要有这个脚本
------------------
重写的真正风险不是"用 Vue 写不出来"，而是"写出来了，但某个数字悄悄变了"。
本项目没有 CI、没有类型、没有单测；唯一能挡住这种漂移的，是**动手前先把当前行为
固化成可比对的快照**，之后无论怎么重写，都用同一条命令再跑一次，逐项 diff。

四件套与落点（对应文档 §5.4）
----------------------------
1. 黄金数值快照   → `numbers`   ：24 战役 × 严格/宽松 的 score / 完成度 / 房间数 / 庇护所 / 门
2. `__rwTest` 契约 → `contract`  ：每个钩子的存在性、类型、形参个数（少一个就是回归）
3. 地图结构指纹   → `maps`      ：15 个代表区域的房间 / 连线 / 门 / 子区域标注条数
4. 口径公式       → `formula`   ：严格 = 宽松 − 角色专属 − 手工排除 的算术恒等式

用法
----
    python build/baseline.py              # 校验：与基线对比，漂移则 exit 1
    python build/baseline.py --update     # 重写基线（确认是"有意的行为变更"后才用）
    python build/baseline.py --only maps  # 只跑某一节

关于「可比性」
--------------
数值与地图指纹都**依赖本机输入**，而输入有三种，变哪个都不该算代码回归：

    1. 存档（name / size / mtime）—— 变了就跳过数值比对；
    2. 来源开关（`region_data/_sources.json` 的 enabled + 每次现算的等价折叠）
       —— 记在 `meta.enabledSources`，变了就跳过数值比对；
    3. `region_data/*.json` 本身 —— 增减导入的模组会改地图指纹。

所以基线是**这台机器这一刻**的切片，提交进仓库的意义是"同一个作者、同一台机器、
重写前后可比"。跨机器比对请先 `--update`。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 地图指纹必须反映**算法排布**，而不是本机有没有人工编辑层。
# 不给这一行：只要 `data/editmaps/` 或 `region_data/_editmaps/` 里有一份文件，
# `maps` / `3b` 两节就会整体变红，看上去像回归，其实是"你编辑过地图"。
# 要验证编辑层请用 `build/check_editmap.py`（纯命令行，不开窗口）。
os.environ["RW_EDITMAP"] = "off"

import webview  # noqa: E402

from core import sources  # noqa: E402
from core.bridge import Api  # noqa: E402
from core.uiload import open_ui  # noqa: E402

TITLE = "RwSaveTool 行为基线"
FIXTURE_DIR = os.path.join(ROOT, "build", "baseline")
FIXTURE = os.path.join(FIXTURE_DIR, "baseline.json")

# 固定的一批代表区域：覆盖大区 / 多层叠加区 / 带变体区 / 小区 / 模组区。
# 写死而不是"取最大的 15 个"，是为了在存档变化时**指纹仍然可比**。
# P2 起区域地图默认**不画**不可达 / 归档的房间（后端按可见集重排）。
# 上面那批指纹一律在「两档开关都打开」的状态下采（= 全量，几何与 P2 之前逐字节可比），
# 另给这两个区各采一份「默认态」指纹，专门锁"隐藏后确实重排了"这件事。
HIDDEN_CODES = ["GW", "SB"]

FINGERPRINT_CODES = [
    "FT",   # 188 房，单层，最大
    "FR",   # 180 房，3 层
    "MS",   # 149 房，6 层（官方 + 模组叠加）
    "CL",   # 137 房，6 层
    "GW",   # 136 房，11 层，来源最多
    "SD",   # 134 房，3 层
    "TM",   # 123 房，5 层
    "LM",   # 119 房，7 层
    "SB",   # 117 房，14 层，层数最多
    "SU",   # 106 房，带变体
    "CC",   # 8 层，含 4B 跳板
    "HI",   # 8 层，带变体
    "LF",   # 11 层
    "DS",   # 7 层
    "OE",   # 外层空间，多来源
    "T1",   # 8 房，小区（边界情形）
]

# 口径公式的抽样区域（角色用"钉死的那个战役"，见 PIN_SLUG）
FORMULA_SAMPLES = ["SU", "CC", "GW", "MS"]

# 钉死的战役：房间集合随选中战役变化（变体），不钉死两次采集会差几间房。
# 存在的就钉它，不存在的退回存档里第一个战役（`baselinePin` 里实现）。
PIN_SLUG = "White"


# ----------------------------------------------------------------------
# 采集
# ----------------------------------------------------------------------

def collect(window, only: str = "") -> dict:
    """采集四节。`only` 给定节名时跳过其它节，避免为了补一节地图指纹又等 40 秒数值。"""
    want = (lambda name: (not only) or only == name)
    out: dict = {"meta": {}, "numbers": {}, "contract": {}, "maps": {}, "formula": {}}

    def js(code, default=None):
        try:
            return window.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            print("  [js 失败]", code[:60], exc)
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    # 等存档解析完（冷启动 3 s 上下，大存档更久）
    for _ in range(60):
        time.sleep(0.5)
        if js("!!(window.__rwTest && window.__rwTest.ready && window.__rwTest.ready())"):
            break
    if not js("!!(window.__rwTest && window.__rwTest.ready && window.__rwTest.ready())"):
        print("!! 存档没解析出来，基线不可采集")
        return out

    # ---- 钉死采集上下文（选中战役 / 严格口径 / 标注全关）----
    pin = loads(js("JSON.stringify(window.__rwTest.baselinePin(%s))" % json.dumps(PIN_SLUG))) or {}
    out["meta"]["pin"] = pin
    pinned = pin.get("slugcat") or ""
    print("  钉死战役：%s（共 %s 个战役）" % (pinned or "（无）", pin.get("campaigns")))

    # ---- 契约表：钩子的存在性 / 类型 / 形参个数 ----
    if want("contract"):
        out["contract"] = loads(js(
            "JSON.stringify((function(){var t=window.__rwTest,o={};"
            "Object.keys(t).sort().forEach(function(k){var f=t[k];"
            "o[k]={type:typeof f,args:(typeof f==='function'?f.length:null)};});return o;})())"
        )) or {}

    # ---- 数值：先严格（默认），再宽松，最后还原 ----
    if want("numbers"):
        for mode, flag in (("strict", "true"), ("loose", "false")):
            js("window.__rwTest.setStrict(%s)" % flag)
            time.sleep(0.45)                   # setStrict 内部 recompute() 是同步的，留一帧保险
            raw = js("JSON.stringify(window.__rwTest.baselineNumbers())")
            rows = loads(raw)
            if rows is None:
                # 载荷大（24 战役 × 230 余区域，近百 KB），偶发被截断；空着比装错强
                print("  !! baselineNumbers 取回后无法解析（%s，%s 字符）"
                      % (type(raw).__name__, len(raw or "")))
                rows = []
            out["numbers"][mode] = rows
            print("  数值[%s] %d 个战役 / %d 个区域条目"
                  % (mode, len(rows), sum(len(r.get("regions") or []) for r in rows)))

    # ---- 口径公式：抽样区域在两种口径下的房间集合，做集合级验证 ----
    if want("formula"):
        samples = []
        for code in FORMULA_SAMPLES:
            row = {"code": code}
            for mode, flag in (("strict", "true"), ("loose", "false")):
                js("window.__rwTest.setStrict(%s)" % flag)
                time.sleep(0.3)
                sets = loads(js('JSON.stringify(window.__rwTest.roomSets(%s, %s))'
                               % (json.dumps(code), json.dumps(pinned))))
                row[mode] = sets
            samples.append(row)
        out["formula"] = samples

    js("window.__rwTest.setStrict(true)")      # 还原，别把用户配置改掉

    # ---- 地图结构指纹 ----
    if not want("maps"):
        return out

    def settle(secs=40):
        """等一次重排落地：只剩一版 SVG、表头不再是「正在…」。"""
        for _ in range(int(secs * 2)):
            d = loads(js("(function(){var m=document.getElementById('geo-meta');"
                         "var s=document.querySelector('#geo-stage');"
                         "var ss=s?s.querySelectorAll('svg.geo-svg'):[];"
                         "return JSON.stringify({t:m?m.textContent:'',n:ss.length});})()")) or {}
            if "正在" not in (d.get("t") or "") and (d.get("n") or 0) == 1:
                return True
            time.sleep(0.5)
        return False

    def switches(on):
        """把「不可达房间显示」和「其他房间同不可达一并显示」按到期望状态。"""
        if on:
            js("(function(){var b=document.getElementById('map-unreach');"
               "if(b&&b.getAttribute('aria-pressed')!=='true')b.click();})()")
            settle()
            js("(function(){var e=document.getElementById('geo-other');"
               "if(e&&!e.checked){e.checked=true;"
               "e.dispatchEvent(new Event('change',{bubbles:true}));}})()")
            settle()
        else:
            js("(function(){var e=document.getElementById('geo-other');"
               "if(e&&e.checked){e.checked=false;"
               "e.dispatchEvent(new Event('change',{bubbles:true}));}})()")
            settle()
            js("(function(){var b=document.getElementById('map-unreach');"
               "if(b&&b.getAttribute('aria-pressed')==='true')b.click();})()")
            settle()

    def snap(code):
        """打开一个区并读回结构指纹（房间 / 门 / 连线 / 子区域标签）。"""
        js("window.__rwTest.map(%s)" % json.dumps(code))
        ok = False
        t0 = time.time()
        for _ in range(60):                    # 大区（FT/SB 这类 180 房以上）布局能到十几秒
            time.sleep(0.5)
            if js("document.querySelectorAll('#geo-stage .rm').length > 0"):
                ok = True
                break
        if not ok:
            # 分清「根本没打开」与「开了但没算完」，否则"missing"会掩盖真问题
            diag = js(
                "JSON.stringify({modal:!(document.getElementById('modal')||{}).hidden,"
                " stage:!!document.getElementById('geo-stage'),"
                " hold:((document.getElementById('geo-hold')||{}).textContent||'').slice(0,40)})"
            )
            print("  !! %s 地图没画出来（%.1fs）%s" % (code, time.time() - t0, diag))
            return {"missing": True, "seconds": round(time.time() - t0, 1), "diag": diag}
        settle()
        stats = loads(js(
            "JSON.stringify((function(){var st=document.getElementById('geo-stage');"
            "var s=st.querySelectorAll('svg.geo-svg');var svg=s[s.length-1];"
            "return {rooms:st.querySelectorAll('.rm[data-room]:not(.gate)').length,"
            " gates:st.querySelectorAll('.rm.gate').length,"
            " gateFrames:st.querySelectorAll('.rm.gate .gt').length,"
            " links:svg?svg.querySelectorAll('.ln').length:0,"
            " subs:st.querySelectorAll('.an-lb').length};})())"
        )) or {"missing": True}
        stats["seconds"] = round(time.time() - t0, 1)   # 只作参考，不参与比对
        return stats

    # 先让第一个区把两档开关打开（开关是会话级内存态，之后每个区都按全量出图）
    js("window.__rwTest.map(%s)" % json.dumps(FINGERPRINT_CODES[0]))
    time.sleep(2.5)
    switches(True)

    for code in FINGERPRINT_CODES:
        out["maps"][code] = snap(code)
        js("var b=document.getElementById('modal-close'); if(b) b.click();")
        time.sleep(0.25)

    # ---- 默认态（两个开关都关）指纹：锁住"隐藏之后确实重排了" ----
    out["mapsHidden"] = {}
    for code in HIDDEN_CODES:
        js("window.__rwTest.map(%s)" % json.dumps(code))
        time.sleep(2.5)
        switches(False)
        out["mapsHidden"][code] = snap(code)
        js("var b=document.getElementById('modal-close'); if(b) b.click();")
        time.sleep(0.25)
    # 收尾：开关还原成默认（关），别把用户配置带跑
    js("window.__rwTest.map(%s)" % json.dumps(FINGERPRINT_CODES[0]))
    time.sleep(1.5)
    switches(False)
    js("var b=document.getElementById('modal-close'); if(b) b.click();")

    return out


# ----------------------------------------------------------------------
# 比对
# ----------------------------------------------------------------------

def _cmp_flat(path: str, a, b, diffs: list, limit: int = 40, stats: list | None = None) -> None:
    """递归比 dict/list/标量；浮点留 1e-6 容差（pct 已按 3 位取整）。

    `stats` 是单元素列表，记录**真实**差异条数：到 `limit` 后只计数、不再拼文本。
    为什么要有它：早先写的是 `if len(diffs) >= limit: return`，而 diffs 是全节共用的，
    差异一多后面所有战役都被静默跳过 —— 报「漂移 30 处」时其实只查了第一个战役
    （2026-11-30 踩过：Amal 之后一个都没查）。
    """
    def note(text: str) -> None:
        if stats is not None:
            stats[0] += 1
        if len(diffs) < limit:
            diffs.append(text)

    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                note(f"{path}.{k}: 新增 {b[k]!r}")
            elif k not in b:
                note(f"{path}.{k}: 缺失（基线 {a[k]!r}）")
            else:
                _cmp_flat(f"{path}.{k}", a[k], b[k], diffs, limit, stats)
        return
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            note(f"{path}: 长度 {len(a)} → {len(b)}")
        for i in range(min(len(a), len(b))):
            _cmp_flat(f"{path}[{i}]", a[i], b[i], diffs, limit, stats)
        return
    if isinstance(a, float) or isinstance(b, float):
        try:
            if abs(float(a) - float(b)) <= 1e-6:
                return
        except (TypeError, ValueError):
            pass
    elif a == b:
        return
    note(f"{path}: {a!r} → {b!r}")


def diff_sources(fen: dict, cen: dict) -> list[str]:
    """两份「来源 id → 是否启用」的差异 id。单独成函数是为了能离线自测。

    为什么值得单独拦一道：来源开关（`_sources.json` 的 `enabled` + 派生的等价折叠）
    直接决定分母。程序自己会改写这个文件——新增层默认点亮、等价层是否折叠又随注册表变化。
    结果就是"什么都没改，房间数自己多了 2 间"。不拦的话会报成代码漂移，白查半天。
    """
    return [k for k in sorted(set(fen) | set(cen)) if bool(fen.get(k)) != bool(cen.get(k))]


def check_numbers(fix: dict, cur: dict) -> tuple[list[str], list[str], int]:
    """返回 (差异明细, 备注, 真实差异总数)。总数与明细分开，避免"截断到 30 条"被误读成"只有 30 处"。"""
    fails: list[str] = []
    notes: list[str] = []
    stats = [0]
    for mode in ("strict", "loose"):
        f, c = fix.get(mode) or [], cur.get(mode) or []
        fmap = {row["slugcat"]: row for row in f}
        cmap = {row["slugcat"]: row for row in c}
        for slug in sorted(set(fmap) | set(cmap)):
            if slug not in cmap:
                stats[0] += 1
                if len(fails) < 40:
                    fails.append(f"[{mode}] 战役 {slug} 不见了")
                continue
            if slug not in fmap:
                notes.append(f"[{mode}] 战役 {slug} 是新增的（不算漂移，确认是否有意）")
                continue
            _cmp_flat(f"{mode}.{slug}", fmap[slug], cmap[slug], fails, limit=40, stats=stats)
    return fails, notes, stats[0]


def check_contract(fix: dict, cur: dict) -> tuple[list[str], list[str]]:
    fails, notes = [], []
    for key, meta in fix.items():
        if key not in cur:
            fails.append(f"钩子 {key} 不见了（{meta.get('args')} 参）")
            continue
        now = cur[key]
        if now.get("type") != meta.get("type"):
            fails.append(f"钩子 {key} 类型变了：{meta.get('type')} → {now.get('type')}")
        elif meta.get("args") is not None and now.get("args") != meta.get("args"):
            fails.append(f"钩子 {key} 形参个数变了：{meta.get('args')} → {now.get('args')}")
    for key in sorted(set(cur) - set(fix)):
        notes.append(f"新钩子 {key}（不算回归；记得补进 BASELINE.md 契约表）")
    return fails, notes


def check_maps(fix: dict, cur: dict) -> tuple[list[str], list[str]]:
    fails, notes = [], []
    for code, meta in fix.items():
        now = cur.get(code) or {}
        if meta.get("missing"):
            if now.get("rooms"):
                notes.append(f"{code}: 基线里没抓到，这次抓到了（补一下 --update 即可）")
            continue
        if now.get("missing"):
            fails.append(f"{code}: 这次没画出地图（基线 rooms={meta.get('rooms')}）")
            continue
        for field in ("rooms", "gates", "gateFrames", "links", "subs"):
            if meta.get(field) != now.get(field):
                fails.append(f"{code}.{field}: {meta.get(field)} → {now.get(field)}")
    return fails, notes


def check_formula(cur: dict, numbers: dict) -> list[str]:
    """口径公式的算术验证。

    文档口径：严格 = U − |cond ∪ role ∪ manual|，宽松 = U − |cond|。
    由此可推出三条**与 U 无关**的恒等式，直接拿 UI 的数字验，不必重算 U：

      a. 宽松 ≥ 严格                     （后者多剔了 role 与 manual）
      b. 宽松的 role / manual 恒为 0      （宽松不按角色与手工排除剔）
      c. 宽松.cond == 严格.cond           （条件房间两种口径都要剔，与模式无关）

    再用抽样区域的房间集合验一条集合级的：
      d. 严格集合 ⊆ 宽松集合，且差的个数 == 宽松.total − 严格.total
    """
    fails: list[str] = []
    for mode_a, mode_b in (("loose", "strict"),):
        bmap: dict = {}
        for camp in numbers.get(mode_b) or []:
            for reg in camp.get("regions") or []:
                bmap[(camp["slugcat"], reg["code"])] = reg
        for camp in numbers.get(mode_a) or []:
            for reg in camp.get("regions") or []:
                key = (camp["slugcat"], reg["code"])
                other = bmap.get(key)
                if not other or reg.get("total") is None or other.get("total") is None:
                    continue
                if reg["total"] < other["total"]:
                    fails.append(f"{key[0]}/{key[1]}: 宽松 {reg['total']} < 严格 {other['total']}")
                if reg.get("role") or reg.get("manual"):
                    fails.append(f"{key[0]}/{key[1]}: 宽松口径下 role={reg.get('role')} "
                                 f"manual={reg.get('manual')}（应为 0）")
                if (reg.get("cond") or 0) != (other.get("cond") or 0):
                    fails.append(f"{key[0]}/{key[1]}: cond 两口径不一致 "
                                 f"{reg.get('cond')} vs {other.get('cond')}")

    for row in cur or []:
        s, l = row.get("strict") or {}, row.get("loose") or {}
        if s.get("missing") or l.get("missing"):
            fails.append(f"{row.get('code')}: 抽样区域取不到房间集合")
            continue
        sn, ln = set(s.get("names") or []), set(l.get("names") or [])
        if not sn <= ln:
            fails.append(f"{row.get('code')}: 严格集合不是宽松集合的子集（多出 {len(sn - ln)} 个）")
        if len(ln) - len(sn) != (l.get("total") or 0) - (s.get("total") or 0):
            fails.append(f"{row.get('code')}: 集合差 {len(ln) - len(sn)} ≠ 计数差 "
                         f"{(l.get('total') or 0) - (s.get('total') or 0)}")
    return fails


# ----------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="行为基线四件套")
    ap.add_argument("--update", action="store_true", help="重写基线（确认是有意的行为变更）")
    ap.add_argument("--only", default="", help="只处理某一节：numbers / contract / maps / formula")
    args = ap.parse_args()

    api = Api()
    slots = api.list_slots()
    if not slots:
        print("!! 没有可读的存档槽位，先跑一次游戏或指定存档")
        return 2
    slot = slots[0]                       # 与 check_map 一致：默认第一槽

    window, _ui = open_ui(TITLE, js_api=api,
                          width=1400, height=980, x=70, y=40)
    api.attach(window)

    result: dict = {}

    def worker():
        time.sleep(2.6)
        try:
            # 走 UI 那条路加载存档，保证与用户实际看到的完全同一套解析
            window.evaluate_js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
        except Exception as exc:  # noqa: BLE001
            print("!! 点存档槽失败：", exc)
        data = collect(window, args.only)
        data["meta"] = {
            "version": open(os.path.join(ROOT, "VERSION"), encoding="utf-8").read().strip(),
            "save": {"name": slot.get("name"), "size": slot.get("size"),
                     "mtime": slot.get("mtime"), "mtimeText": slot.get("mtimeText")},
            "pin": (data.get("meta") or {}).get("pin"),
            "fingerprintCodes": FINGERPRINT_CODES,
            # 来源开关（`region_data/_sources.json` + 派生折叠）直接决定分母。
            # 它属于**用户数据**，程序自己会改写（新增层默认 enabled、等价折叠随注册表变化），
            # 所以要单独记一份：数值对不上时先看它变没变，避免把"数据变了"误报成"代码漂移"。
            "enabledSources": sources.enabled_map(),
            "takenAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        result.update(data)
        try:
            window.destroy()
        except Exception:  # noqa: BLE001
            pass

    webview.start(worker)

    if not result.get("numbers") and not args.only:
        print("!! 采集失败：numbers 为空")
        return 2
    if args.only and result.get(args.only) in (None, [], {}):
        print("!! 采集失败：%s 为空" % args.only)
        return 2

    # 逐节处理
    sections = ("numbers", "contract", "maps", "formula")
    picked = [args.only] if args.only else list(sections)

    if args.update:
        old = {}
        if os.path.exists(FIXTURE):
            try:
                old = json.load(open(FIXTURE, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                old = {}
        merged = dict(old)
        for name in picked:
            merged[name] = result.get(name)
        merged["meta"] = result.get("meta")
        os.makedirs(FIXTURE_DIR, exist_ok=True)
        with open(FIXTURE, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        print("已写入基线：%s" % FIXTURE)
        print("  存档 %s（%s，%s 字节）"
              % (slot.get("name"), slot.get("mtimeText"), slot.get("size")))
        for name in picked:
            val = merged.get(name) or []
            print("  %-9s %s 项" % (name, len(val) if isinstance(val, (list, dict)) else "-"))
        return 0

    if not os.path.exists(FIXTURE):
        print("没有基线文件：%s" % FIXTURE)
        print("先跑一次  python build/baseline.py --update  生成基线")
        return 2

    fix = json.load(open(FIXTURE, encoding="utf-8"))
    fmeta, cmeta = fix.get("meta") or {}, result.get("meta") or {}
    ok = True

    print("=" * 68)
    print("存档  基线 %s（%s）" % ((fmeta.get("save") or {}).get("name"),
                                  (fmeta.get("save") or {}).get("mtimeText")))
    print("      本次 %s（%s）" % (slot.get("name"), slot.get("mtimeText")))
    same_save = (fmeta.get("save") or {}) == cmeta.get("save")
    if not same_save:
        print("!! 存档不同（mtime / size 变了），数值本来就会变 —— 本次不判数值漂移")
        print("   确认当前存档就是新基线后跑： --update")

    # 来源开关变了 = 数据层变了，不是代码漂移。必须在比数值之前拦住，
    # 否则会报一堆「房间数 55 → 57」，让人以为是算法坏了（2026-11-30 实际发生）。
    fen = fmeta.get("enabledSources") or {}
    cen = cmeta.get("enabledSources") or {}
    flipped = diff_sources(fen, cen)
    if flipped:
        on = [k for k in flipped if cen.get(k)]
        off = [k for k in flipped if not cen.get(k)]
        print("!! 来源启用状态变了（%d 项），分母会跟着变 —— 本次不判数值漂移" % len(flipped))
        if on:
            print("   现在点亮：", "、".join(on[:6]) + ("…" if len(on) > 6 else ""))
        if off:
            print("   现在熄灭：", "、".join(off[:6]) + ("…" if len(off) > 6 else ""))
        print("   这是用户数据（region_data/_sources.json + 等价折叠）的变化。")
        print("   如果就是要这样，跑 --update 重建基线；如果不是，去「区域数据」把开关改回来。")

    if "numbers" in picked and same_save and not flipped:
        fails, notes, total = check_numbers(fix.get("numbers") or {}, result.get("numbers") or {})
        print("-" * 68)
        print("1. 黄金数值快照：%s" % ("OK" if not total else "漂移 %d 处" % total))
        for line in fails[:20]:
            print("   ✗", line)
        if total > len(fails):
            print("   …（共 %d 处，只列前 %d 条）" % (total, len(fails)))
        for line in notes[:5]:
            print("   ·", line)
        ok = ok and not total

    if "contract" in picked:
        fails, notes = check_contract(fix.get("contract") or {}, result.get("contract") or {})
        print("-" * 68)
        print("2. __rwTest 契约：%s" % ("OK" if not fails else "断裂 %d 处" % len(fails)))
        for line in fails[:20]:
            print("   ✗", line)
        for line in notes[:5]:
            print("   ·", line)
        ok = ok and not fails

    if "maps" in picked:
        fails, notes = check_maps(fix.get("maps") or {}, result.get("maps") or {})
        print("-" * 68)
        print("3. 地图结构指纹：%s" % ("OK" if not fails else "漂移 %d 处" % len(fails)))
        for line in fails[:20]:
            print("   ✗", line)
        for line in notes[:5]:
            print("   ·", line)
        ok = ok and not fails

        # 3b. 默认态指纹（P2）：两个开关都关时的几何。它必须**比全量少**，
        #     而且必须与基线一致——不一致说明"隐藏后重排"这件事变了。
        hf, hn = check_maps(fix.get("mapsHidden") or {}, result.get("mapsHidden") or {})
        print("-" * 68)
        print("3b. 隐藏态指纹（默认不画不可达 / 归档）：%s"
              % ("OK" if not hf else "漂移 %d 处" % len(hf)))
        for line in hf[:10]:
            print("   ✗", line)
        for line in hn[:5]:
            print("   ·", line)
        cur_h = result.get("mapsHidden") or {}
        for code, st in sorted(cur_h.items()):
            full = (result.get("maps") or {}).get(code) or {}
            if st.get("missing") or full.get("missing"):
                continue
            if not (st.get("rooms", 0) < full.get("rooms", 0)):
                hf = hf + [f"{code}: 隐藏态房间数没有变少（{st.get('rooms')} vs 全量 {full.get('rooms')}）"]
                print("   ✗ %s：隐藏态没有真的少房间（%s vs 全量 %s）"
                      % (code, st.get("rooms"), full.get("rooms")))
                ok = False
            else:
                print("   · %s：全量 %s 间/ %s 边 → 默认态 %s 间/ %s 边"
                      % (code, full.get("rooms"), full.get("links"),
                         st.get("rooms"), st.get("links")))
        ok = ok and not hf

    if "formula" in picked:
        fails = check_formula(result.get("formula") or {}, result.get("numbers") or {})
        print("-" * 68)
        print("4. 口径公式：%s" % ("OK" if not fails else "不成立 %d 处" % len(fails)))
        for line in fails[:20]:
            print("   ✗", line)
        ok = ok and not fails

    print("=" * 68)
    print("BASELINE", "OK" if ok else "DRIFT")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
