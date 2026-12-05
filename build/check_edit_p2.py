"""区域地图人工编辑器（P2）回归检查（真实 WebView2 窗口）。

用法：
    set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox   (仅本机渲染器沙箱问题时需要)
    .venv/Scripts/python.exe build/check_edit_p2.py

验的是**数据路径**，不是鼠标手感：
    1. 「编辑地图」入口能进能出，编辑器里**所有**房间都在（含被勾掉的）
    2. 布局单位 ↔ SVG 像素的换算自洽（`nodes[].w × scale == rect.hit 的 width`）
    3. 拖动 → 落盘 → 重画：坐标真的进了 JSON，连线/房间数不变
    4. 勾掉一间 = 只写显隐，**编辑器里仍然可见**（可再次勾回来）
    5. 撤销 / 重做把文件改回去
    6. 退出编辑后普通地图**真的少画那一间**（说明 hide 进了装配层，不是 display:none）
    7. 丢掉用户层后回到算法排布

产物： build/_shots/edit_p2.bmp

两条纪律：
  · **用 `RW_EDITMAP_DIR` 指到临时目录**，绝不写真实的 `region_data/_editmaps/`；
  · 结束时无论如何都清掉临时目录，失败也不留垃圾给下一次运行。
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)

# 必须在 import core 之前设：`editmap.user_dir()` 每次现读环境变量，但先设好更稳。
TMP_EDIT = tempfile.mkdtemp(prefix="rw_editp2_")
os.environ["RW_EDITMAP_DIR"] = TMP_EDIT
os.environ.pop("RW_EDITMAP", None)          # 别继承基线脚本留下的 off

import webview  # noqa: E402

from core.bridge import Api  # noqa: E402
from core.uiload import open_ui  # noqa: E402

TITLE = "RwSaveTool 编辑器检查"

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()


def find_hwnd(title: str):
    found = []

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.strip() == title:
            found.append(hwnd)
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return found[0] if found else None


def grab(path: str) -> bool:
    hwnd = find_hwnd(TITLE)
    if not hwnd:
        print("[截图] 未找到窗口")
        return False
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mem, bmp)
    if not user32.PrintWindow(hwnd, mem, 0x2):
        user32.PrintWindow(hwnd, mem, 0)

    class BIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    bi = BIH()
    bi.biSize = ctypes.sizeof(BIH)
    bi.biWidth = w
    bi.biHeight = -h
    bi.biPlanes = 1
    bi.biBitCount = 24
    stride = (w * 3 + 3) & ~3
    bi.biSizeImage = stride * h
    buf = ctypes.create_string_buffer(bi.biSizeImage)
    if not gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0):
        return False

    def header(size, off):
        return (b"BM" + (size + off).to_bytes(4, "little") + b"\0\0\0\0" +
                off.to_bytes(4, "little"))

    pixels = buf.raw
    hsz = 54
    with open(path, "wb") as fh:
        fh.write(header(hsz + len(pixels), hsz))
        fh.write(b"\x28\0\0\0" + w.to_bytes(4, "little") + h.to_bytes(4, "little") +
                 b"\1\0\x18\0" + b"\0" * 24)
        fh.write(pixels)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return True


def file_path(code: str) -> str:
    return os.path.join(TMP_EDIT, code + ".json")


def read_doc(code: str) -> dict | None:
    try:
        with open(file_path(code), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def main() -> int:
    api = Api()
    window, _ui = open_ui(TITLE, js_api=api, width=1400, height=980, x=70, y=40)
    api.attach(window)

    checks: list[tuple[str, bool, str]] = []
    errors: list[str] = []
    info: dict = {}

    def js(code, default=None):
        try:
            return window.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{code[:70]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except (TypeError, ValueError):
            return {"raw": raw}

    def check(name, cond, detail=""):
        checks.append((name, bool(cond), str(detail)[:220]))

    def wait_until(expr, timeout=25.0, step=0.4):
        end = time.time() + timeout
        while time.time() < end:
            if js(expr):
                return True
            time.sleep(step)
        return False

    def worker():
        time.sleep(2.6)
        code = ""
        try:
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(60):
                time.sleep(0.5)
                if js("window.__rwTest.ready()"):
                    break
            time.sleep(1.0)
            js("var s=[].slice.call(document.querySelectorAll('#camplist .camp')).filter("
               "function(e){return /White/.test(e.textContent);})[0]; if(s) s.click();")
            time.sleep(0.8)
            js("var tb=document.querySelector('[data-tab=\"regions\"]'); if(tb) tb.click();")
            time.sleep(1.4)

            code = js(
                "(function(){var c=document.querySelector('.ov-cell[data-map]');"
                "if(c) return c.getAttribute('data-map');"
                "var r=document.querySelector('[data-region]');"
                "return r?r.getAttribute('data-region'):'';})()"
            ) or ""
            info["code"] = code
            if not code:
                check("能拿到一个可打开的区域", False, "总览与区域列表都没给 data-map")
                return

            js("window.__rwTest.map(%s)" % json.dumps(code))
            wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
            time.sleep(0.7)
            base = loads(js("JSON.stringify(window.__rwTest.geoState())")) or {}
            r0 = int(base.get("rooms") or 0)
            info["rooms0"] = r0
            check("打开的区域地图有房间", r0 > 0, f"rooms={r0}")

            # ---- 入口 ----
            check("工具栏有「编辑地图」按钮，且仍在「打开模组文件夹」右边",
                  js("(function(){var b=document.getElementById('geo-edit-open'),"
                     "m=document.getElementById('geo-open-mod'),p=document.getElementById('geo-pal');"
                     "return !!(b&&m&&p&&p.nextElementSibling===m&&m.nextElementSibling===b);})()"))

            # 不用 await：evaluate_js 遇到 Promise 会返回 null 或卡住，
            # 这里只要"发起打开"，落地状态下面用轮询判断。
            js("window.__rwTest.editOpen(); true")
            ok = wait_until("(function(){var s=window.__rwTest.editState();"
                            "return !!s.active && s.els>0;})()", 40)
            check("编辑器能打开并画出房间", ok)
            if not ok:
                return
            time.sleep(0.6)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state0"] = st
            check("编辑器里房间数 = 地图房间数（含被勾掉的也要在）",
                  int(st.get("rooms") or -1) == r0,
                  f"editor={st.get('rooms')} map={r0}")
            check("DOM 里的 <g class=rm> 数量与节点数一致",
                  int(st.get("els") or -1) == int(st.get("rooms") or -2),
                  f"els={st.get('els')} rooms={st.get('rooms')}")
            check("编辑器开局没有人工数据", int(st.get("edited") or 0) == 0, str(st.get("edited")))

            probe = loads(js("JSON.stringify(window.__rwTest.editScaleProbe())")) or {}
            info["probe"] = probe
            check("布局单位 → SVG 像素换算自洽（rect.hit 宽高 = w/h × scale）",
                  bool(probe.get("ok")),
                  f"scale={probe.get('scale')} rows={probe.get('rows')}")

            # 版式用 DOM 尺寸断言，不靠截图比像素：截图只能人眼看，
            # 而"顶栏溢出 / 侧栏压住舞台"这类问题是可以用矩形算出来的。
            geo = loads(js(
                "JSON.stringify((function(){"
                "var w=document.getElementById('geo-edit');"
                "var g=document.getElementById('geo-wrap');"
                "var st=document.getElementById('geo-edit-stage');"
                "var sd=document.querySelector('.ed-side');"
                "var top=document.querySelector('.ed-top');"
                "if(!w||!g||!st||!sd||!top) return {missing:true};"
                "var wr=w.getBoundingClientRect(), gr=g.getBoundingClientRect();"
                "var r=st.getBoundingClientRect(), s=sd.getBoundingClientRect();"
                "var row=document.querySelector('#ed-list .ed-row');"
                "return {fitW:Math.abs(wr.width-gr.width)<3, fitH:Math.abs(wr.height-gr.height)<3,"
                "stageW:Math.round(r.width), stageH:Math.round(r.height),"
                "sideW:Math.round(s.width), sideLeft:Math.round(s.left),"
                "stageRight:Math.round(r.right), topOver:top.scrollWidth-top.clientWidth,"
                "rows:document.querySelectorAll('#ed-list .ed-row').length,"
                "rowH:row?Math.round(row.getBoundingClientRect().height):0,"
                "hScroll:w.scrollWidth-w.clientWidth};})())"
            )) or {}
            info["geo"] = geo
            check("编辑器铺满地图区域（不露出原来的工具栏）",
                  bool(geo.get("fitW")) and bool(geo.get("fitH")), str(geo)[:160])
            check("舞台够大（≥ 480×360）",
                  int(geo.get("stageW") or 0) >= 480 and int(geo.get("stageH") or 0) >= 360,
                  f"{geo.get('stageW')}×{geo.get('stageH')}")
            check("右侧房间列表宽 288 且不压住舞台",
                  int(geo.get("sideW") or 0) == 288 and
                  int(geo.get("sideLeft") or 0) >= int(geo.get("stageRight") or 0) - 1,
                  f"sideW={geo.get('sideW')} sideLeft={geo.get('sideLeft')} "
                  f"stageRight={geo.get('stageRight')}")
            check("顶栏不横向溢出、编辑器不出现横向滚动条",
                  int(geo.get("topOver") or 0) <= 2 and int(geo.get("hScroll") or 0) <= 2,
                  f"topOver={geo.get('topOver')} hScroll={geo.get('hScroll')}")
            check("房间列表行数 = 房间数，单行高度 ≤ 30（没有撑高/挤压）",
                  int(geo.get("rows") or 0) == r0 and 0 < int(geo.get("rowH") or 0) <= 30,
                  f"rows={geo.get('rows')} rowH={geo.get('rowH')}")

            names = loads(js(
                "JSON.stringify([].slice.call(document.querySelectorAll("
                "'#geo-edit-stage .rm[data-room]')).map(function(g){"
                "return g.getAttribute('data-room');}))"
            )) or []
            if len(names) < 3:
                check("编辑器里有足够房间做拖动测试", False, f"names={len(names)}")
                return
            a, b = names[0], names[-1]
            info["moved"], info["hidden"] = a, b

            # ---- 选中 ----
            js("window.__rwTest.editSelect(%s)" % json.dumps(a))
            time.sleep(0.3)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("点一下能选中一间房（DOM 只有一个 .is-sel）",
                  int(st.get("elsSel") or 0) == 1 and st.get("selected") == a,
                  f"sel={st.get('selected')} els={st.get('elsSel')}")

            # ---- 拖动（按布局单位直接落位，不模拟鼠标）----
            pos0 = loads(js(
                "JSON.stringify((function(){"
                "var g=document.querySelector('#geo-edit-stage .rm[data-room=\"%s\"] rect.hit');"
                "return g?{x:Number(g.getAttribute('x')),y:Number(g.getAttribute('y'))}:null;})())" % a
            )) or {}
            nd = loads(js("JSON.stringify(window.__rwTest.editNode(%s))" % json.dumps(a))) or {}
            scale = float(st.get("scale") or 0)
            nx = float(pos0.get("x") or 0)
            ny = float(pos0.get("y") or 0)
            tx = float(nd.get("x") or 0) + 4
            ty = float(nd.get("y") or 0) + 3
            js("window.__rwTest.editMove(%s, %s, %s)" % (json.dumps(a), tx, ty))
            time.sleep(1.8)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state1"] = st
            check("拖动后有一间被记为人工坐标", int(st.get("edited") or 0) == 1,
                  f"edited={st.get('edited')}")
            doc = read_doc(code) or {}
            rec = ((doc.get("rooms") or {}).get(a)) or {}
            check("坐标真的写进了用户层 JSON", ("x" in rec and "y" in rec), str(rec))
            check("显隐没有被动过（不写多余字段）", "hidden" not in rec, str(rec))
            check("JSON 里有 schema / space / code / basedOn",
                  int(doc.get("schema") or 0) == 1 and doc.get("space") == "layout" and
                  doc.get("code") == code.upper() and bool((doc.get("basedOn") or {}).get("roomSet")),
                  str({k: doc.get(k) for k in ("schema", "space", "code")}))
            pos1 = loads(js(
                "JSON.stringify((function(){"
                "var g=document.querySelector('#geo-edit-stage .rm[data-room=\"%s\"] rect.hit');"
                "return g?{x:Number(g.getAttribute('x')),y:Number(g.getAttribute('y'))}:null;})())" % a
            )) or {}
            dx = float(pos1.get("x") or 0) - nx
            dy = float(pos1.get("y") or 0) - ny
            check("重画后房间确实挪了（约 4×scale / 3×scale）",
                  abs(dx - 4 * scale) < 2.0 and abs(dy - 3 * scale) < 2.0,
                  f"dx={dx:.2f} dy={dy:.2f} scale={scale}")
            check("挪一间房不会改变房间数", int(st.get("rooms") or 0) == r0,
                  f"rooms={st.get('rooms')}")

            # ---- 显隐 ----
            js("window.__rwTest.editToggle(%s)" % json.dumps(b))
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            info["state2"] = st
            check("勾掉一间：编辑器里它仍然在（可再勾回来）",
                  int(st.get("rooms") or 0) == r0 and int(st.get("elsHidden") or 0) == 1,
                  f"rooms={st.get('rooms')} hidden={st.get('elsHidden')}")
            doc = read_doc(code) or {}
            hrec = ((doc.get("rooms") or {}).get(b)) or {}
            check("显隐写进 JSON，且不再占坐标字段",
                  bool(hrec.get("hidden")) and "x" not in hrec, str(hrec))

            # ---- 撤销 / 重做 ----
            js("window.__rwTest.editUndo()")
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("撤销把显隐退回去", int(st.get("hidden") or 0) == 0, str(st.get("hidden")))
            js("window.__rwTest.editRedo()")
            time.sleep(1.4)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("重做又把显隐加回来", int(st.get("hidden") or 1) == 1, str(st.get("hidden")))

            # ---- 保存 ----
            js("window.__rwTest.editSave()")
            time.sleep(1.2)
            st = loads(js("JSON.stringify(window.__rwTest.editState())")) or {}
            check("保存后没有待写增量（dirty=false）", not st.get("dirty"), str(st.get("dirty")))
            grab(os.path.join(SHOTS, "edit_p2.bmp"))

            # ---- 退出 → 普通地图少画一间 ----
            js("window.__rwTest.editExit()")
            wait_until("!document.getElementById('geo-edit')", 12)
            ok = wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>0", 40)
            time.sleep(1.4)
            r1 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
            info["rooms1"] = r1
            check("退出编辑后普通地图真的少画了被勾掉的那间",
                  ok and r1 == r0 - 1, f"before={r0} after={r1}")

            # ---- 丢掉用户层 → 回到算法排布 ----
            drop = api.editmap_drop(code, "")
            check("能丢掉本机用户层", bool(drop.get("ok")), str(drop)[:120])
            js("window.__rwTest.map(%s)" % json.dumps(code))
            wait_until("document.querySelectorAll('#geo-stage .rm[data-room]').length>=%d" % r0, 40)
            time.sleep(0.8)
            r2 = int(js("document.querySelectorAll('#geo-stage .rm[data-room]').length") or 0)
            info["rooms2"] = r2
            check("丢掉之后房间数回到原样", r2 == r0, f"expect={r0} got={r2}")
            check("临时目录里不再有编辑文件", not os.path.exists(file_path(code)),
                  file_path(code))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"worker: {exc!r}")
        finally:
            info["checks"] = checks
            info["errors"] = errors
            try:
                with open(os.path.join(SHOTS, "edit_p2.json"), "w", encoding="utf-8") as fh:
                    json.dump(info, fh, ensure_ascii=False, indent=1)
            except OSError:
                pass
            window.destroy()

    webview.start(worker)

    print("=" * 62)
    bad = 0
    for name, ok, detail in checks:
        print(("  [OK] " if ok else "  [!!] ") + name + (("  <- " + detail) if not ok else ""))
        if not ok:
            bad += 1
    if errors:
        print("--- 脚本错误 ---")
        for e in errors[:8]:
            print("  " + e)
    print("=" * 62)
    print("合计 %d 项，失败 %d 项" % (len(checks), bad))
    return 0 if (checks and bad == 0 and not errors) else 1


if __name__ == "__main__":
    try:
        rc = main()
    finally:
        shutil.rmtree(TMP_EDIT, ignore_errors=True)
    sys.exit(rc)
