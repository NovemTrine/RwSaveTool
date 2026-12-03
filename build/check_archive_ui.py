"""A-09 归档 + P2 重排在界面上的落地（真实 WebView2，隐藏窗口）。

A-09 的判据与分母由 `check_denom.py` 守；这里只守**用户看得见的那一层**：

    1. 归档房默认**不进布局**：SVG 里根本没有 `<g class="rm" data-room>` 这个节点
       （不是 `display:none`），连接线也跟着少；
    2. 「其他房间」依附「不可达房间显示」按钮 —— 只勾设置不放、只开按钮也不放，
       两条同时亮才放出来；放出来之后节点真的出现在图上，收回去又消失；
    3. 放出来 / 收回去**不改表头百分比**（这些房永远走不到，不能摊薄比例）；
    4. 清单标签顺序 = 全部 / 未探索 / 已探索 / 其他房间 / 不可达，且「其他房间」
       那一栏只列别的角色的房，不混未探索；
    5. 「不可达」栏内按 `世界线不存在` / `这一局走不到` 分组，GW 的 4 间 `*PAST`
       必须落在第一组。

P2 之后「隐藏」是后端按可见集重新排版，所以每次切开关都要等一次布局；
脚本用 `wait_settle()` 轮询，不用固定 sleep。

用法： .venv/Scripts/python.exe build/check_archive_ui.py
"""

from __future__ import annotations

import json
import os
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402

TITLE = "RwSaveTool 归档界面检查"

# SE：5 间 role（写死：这几间来自原版 + Downpour，不依赖模组来源）
SE_ROLE = ["SE_SAINT03", "SE_SAINT2", "SE_SAINT4", "SE_SAINT5", "SE_SSAINT"]
# GW 的 story 房不能写死：它们只存在于 `mod:overgrownfacility` 这一层，
# 来源一关就一间都没有。运行时从 `roomSets().structural` 现取（见 GW 分支）。

STATE = r"""(function(names){
  var st=document.querySelector('#geo-stage');
  if(!st) return JSON.stringify({noStage:1});
  var meta=(document.querySelector('#geo-meta')||{}).textContent||'';
  var stat=(document.querySelector('#map-stat')||{}).textContent||'';
  var m=stat.match(/图上\s*(\d+)\s*间/);
  var p=stat.match(/（([\d.]+)%）/);
  var lk=meta.match(/·\s*(\d+)\s*边/);
  var found={};
  (names||[]).forEach(function(nm){
    found[nm]=!!st.querySelector('.rm[data-room="'+nm+'"]');
  });
  return JSON.stringify({
    tabs:[].map.call(document.querySelectorAll('.mu-tabs .sort-btn'),
         function(b){return b.textContent.replace(/\s+/g,' ').trim();}),
    nodes:st.querySelectorAll('.rm[data-room]').length,
    gates:st.querySelectorAll('.rm.gate[data-room]').length,
    found:found,
    drawn:m?+m[1]:0,
    pct:p?+p[1]:null,
    links:lk?+lk[1]:null,
    meta:meta,
    stat:stat
  });
})"""

LIST = r"""(function(){
  var splits=[].map.call(document.querySelectorAll('.mu-split'),
              function(d){return d.textContent.replace(/\s+/g,' ').trim();});
  var chips=[].map.call(document.querySelectorAll('.mu-chip'), function(b){
    return b.textContent.trim();});
  return JSON.stringify({splits:splits,chips:chips,
    none:((document.querySelector('.mu-none')||{}).textContent||'').trim()});
})()"""

ROOMS = ("(function(){var s=document.querySelector('#geo-stage');"
         "return s?s.querySelectorAll('.rm[data-room]').length:0;})()")

# 只数**最后一版** SVG：双缓冲期间舞台上会同时挂着新旧两版（旧版 220 ms 后摘掉），
# 数整个舞台会把两版加起来（68 → 136）。同时要求只剩一版 = 交叉淡入已经结束。
SETTLED = ("(function(){var m=document.querySelector('#geo-meta');"
           "var s=document.querySelector('#geo-stage');"
           "var ss=s?s.querySelectorAll('svg.geo-svg'):[];"
           "var last=ss.length?ss[ss.length-1]:null;"
           "return JSON.stringify({t:m?m.textContent:'',"
           "svg:ss.length,"
           "n:last?last.querySelectorAll('.rm[data-room]').length:0});})()")


def main() -> int:
    api = Api()
    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()
    win = webview.create_window(TITLE, html=html, js_api=api,
                                width=1180, height=860, hidden=True)
    api.attach(win)

    out: dict = {"errors": [], "steps": {}}
    results: list[tuple[bool, str, str]] = []

    def js(script, default=None):
        try:
            return win.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{script[:60]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    def check(ok, label, detail=""):
        results.append((bool(ok), label, str(detail)))
        print(("  ✅ " if ok else "  ❌ ") + label + (" — " + str(detail) if detail else ""))

    def state(names=()):
        return loads(js("%s(%s)" % (STATE, json.dumps(list(names))))) or {}

    def hit(s, names):
        """这组房号在图上有几间**真的画出来了**（按 `data-room` 命中算）。

        以前数的是 `.rm.struct-role` / `.rm.struct-story` 这个展示用 class。P2 之后
        「藏」= 不进布局，图上连节点都没有，class 就只剩一个测试挂钩了 —— 挂钩在，
        生成它的代码与那两条 `.struct-hide` / `.unreach-hide` 规则就永远删不掉。
        观测点改成房号命中：断言的对象回到「用户到底看不看得见这间房」。
        """
        f = s.get("found") or {}
        return sum(1 for n in names if f.get(n))

    def listing():
        return loads(js(LIST)) or {}

    def wait_map(secs=25):
        """等图上真的画出房间：布局异步，固定 sleep 在负载高时会踩空。"""
        for _ in range(int(secs * 2)):
            n = js(ROOMS) or 0
            if n > 0:
                return n
            time.sleep(0.5)
        return 0

    def wait_settle(secs=40):
        """等一次重排落地：只剩一版 SVG、表头不再是「正在…」、节点数连续两次一致。"""
        last = -1
        for _ in range(int(secs * 2)):
            d = loads(js(SETTLED)) or {}
            t = d.get("t") or ""
            n = d.get("n") or 0
            if "正在" not in t and n > 0 and (d.get("svg") or 0) == 1 and n == last:
                return n
            last = n
            time.sleep(0.5)
        return last

    def open_map(code):
        js("window.__rwTest.map(%s);" % json.dumps(code))
        if wait_map(25) > 0:
            wait_settle()
            return True
        # 偶发：上一个区的渲染还没落地就切区。补一次。
        js("window.__rwTest.map(%s);" % json.dumps(code))
        return wait_map(25) > 0

    def vis_seq():
        """`#geo-stage` 上的重排计数器（`runVis` 每次真的开跑就 +1）。"""
        v = js("(function(){var s=document.querySelector('#geo-stage');"
               "return s?(+s.getAttribute('data-vis-seq')||0):-1;})()")
        return v if isinstance(v, int) else -1

    def act(script, secs=45):
        """执行一次会触发重排的操作，然后**等它真的开跑并落地**。

        不能只贴个固定 sleep：debounce 220 ms + 布局 0.6–2.6 s，负载一高就踩空；
        也不能只看节点数——重排还没开始时它本来就没变。所以用计数器当发令枪。
        """
        base = vis_seq()
        js(script)
        for _ in range(24):                    # 最多等 6 s 让 debounce 起来
            if vis_seq() > base:
                break
            time.sleep(0.25)
        return wait_settle(secs)

    def set_check(want):
        flag = "true" if want else "false"
        ok = js("(function(){var e=document.querySelector('#geo-other');if(!e)return false;"
                "if(e.checked===%s)return false;e.checked=%s;"
                "e.dispatchEvent(new Event('change',{bubbles:true}));return true;})()"
                % (flag, flag))
        if not ok:
            return False                   # 状态本来就对，不用等重排
        act("0")
        return True

    def set_button(want, settle=True):
        """按钮是会话级内存态，切区会带过去，所以按 aria-pressed 纠偏。"""
        cur = js("(function(){var e=document.querySelector('#map-unreach');"
                 "return e?(e.getAttribute('aria-pressed')==='true'):null;})()")
        if cur is not None and bool(cur) != bool(want):
            if settle:
                act("(function(){var e=document.querySelector('#map-unreach');"
                    "if(e)e.click();})()")
            else:
                js("(function(){var e=document.querySelector('#map-unreach');if(e)e.click();})()")
        return cur

    def tab(name):
        js("(function(){var b=document.querySelector('.mu-tabs .sort-btn[data-mu=\"%s\"]');"
           "if(b)b.click();})()" % name)
        time.sleep(0.5)

    def worker():
        time.sleep(2.5)
        try:
            for _ in range(40):
                if js("document.querySelectorAll('#slot-list .slot').length > 0"):
                    break
                time.sleep(0.4)
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(80):
                time.sleep(0.5)
                if js("window.__rwTest.ready() && document.querySelectorAll('#camplist .camp').length > 0"):
                    break
            time.sleep(0.8)
            js("window.__rwTest.baselinePin('White');")
            time.sleep(0.6)

            # ---------- SE：role 房默认不进布局 ----------
            set_button(False, settle=False)
            check(open_map("SE"), "SE：地图画出房间（就绪）")
            s0 = state(SE_ROLE)
            out["steps"]["SE_init"] = s0
            check(hit(s0, SE_ROLE) == 0,
                  "SE：5 间 role 房默认**不在 SVG 里**（P2：不进布局，不是 display:none）",
                  f"图上命中={hit(s0, SE_ROLE)} 节点={s0.get('nodes')}")
            miss = [n for n in SE_ROLE if s0.get("found", {}).get(n)]
            check(not miss, "SE：逐个房号也都不在图上", miss)
            check("其他房间" not in " ".join(s0.get("tabs") or []),
                  "SE：没开按钮时清单里没有「其他房间」标签", s0.get("tabs"))

            set_check(True)
            s1 = state(SE_ROLE)
            out["steps"]["SE_checked_only"] = s1
            check(hit(s1, SE_ROLE) == 0,
                  "只勾设置（按钮没开）：仍然不进布局 —— 依附关系成立",
                  f"图上命中={hit(s1, SE_ROLE)}")
            check(s1.get("nodes") == s0.get("nodes"),
                  "只勾设置：节点数不变（没触发多排一块）",
                  f"{s0.get('nodes')} → {s1.get('nodes')}")

            set_check(False)
            set_button(True)
            s2a = state(SE_ROLE)
            out["steps"]["SE_button_only"] = s2a
            check(hit(s2a, SE_ROLE) == 0,
                  "按钮开、勾选关：其他房间仍不进布局（要两条同时亮）",
                  f"图上命中={hit(s2a, SE_ROLE)}")

            check(js("!!document.querySelector('#geo-other')") is True,
                  "设置里的「其他房间同不可达一并显示」勾选框存在")
            set_check(True)
            s2 = state(SE_ROLE)
            out["steps"]["SE_both_on"] = s2
            check(hit(s2, SE_ROLE) == len(SE_ROLE),
                  "按钮开 + 勾选：5 间真的排进图里了",
                  f"图上命中={hit(s2, SE_ROLE)} 节点={s2.get('nodes')}")
            check(all(s2.get("found", {}).get(n) for n in SE_ROLE),
                  "逐个房号都能在图上找到（不是只多出几个节点）", s2.get("found"))
            check(s2.get("nodes") == s2a.get("nodes") + len(SE_ROLE),
                  "勾选那一下正好多 5 间（按钮已经带回了「这一局走不到」的那批）",
                  f"{s2a.get('nodes')} → {s2.get('nodes')}")
            check(s2.get("drawn") == s2a.get("drawn") and s2.get("pct") == s2a.get("pct"),
                  "放出其他房间不改「图上 N 间」与表头百分比",
                  f"{s2a.get('drawn')}/{s2a.get('pct')} → {s2.get('drawn')}/{s2.get('pct')}")
            check((s2.get("links") or 0) > (s2a.get("links") or 0),
                  "放出来之后连线也跟着变多（它们确实接在主图上）",
                  f"{s2a.get('links')} → {s2.get('links')}")

            want_tabs = ["全部", "未探索", "已探索", "其他房间", "不可达"]
            got = [t.split(" ")[0] for t in (s2.get("tabs") or [])]
            check(got == want_tabs, "标签顺序 = 全部 / 未探索 / 已探索 / 其他房间 / 不可达", got)

            tab("other")
            lst = listing()
            out["steps"]["SE_other_tab"] = lst
            check(sorted(lst.get("chips") or []) == sorted(SE_ROLE),
                  "「其他房间」栏只列那 5 间，不混未探索", lst.get("chips"))

            tab("unseen")
            un = listing()
            out["steps"]["SE_unseen_tab"] = un
            check(not (set(un.get("chips") or []) & set(SE_ROLE)),
                  "「未探索」里没有其他房间（不进常规清单）", un.get("chips"))

            set_check(False)
            s3 = state(SE_ROLE)
            out["steps"]["SE_unchecked"] = s3
            check(hit(s3, SE_ROLE) == 0 and s3.get("nodes") == s2a.get("nodes"),
                  "取消勾选：又整块从布局里拿掉（回到「只开按钮」那一版）",
                  f"图上命中={hit(s3, SE_ROLE)} 节点={s3.get('nodes')} / 只开按钮 {s2a.get('nodes')}")
            check(s3.get("drawn") == s2.get("drawn") and s3.get("pct") == s2.get("pct"),
                  "藏回去也不改「图上 N 间」与百分比", f"{s3.get('drawn')}/{s3.get('pct')}")

            # ---------- GW：story 房默认不在图上，打开后连门一起回来 ----------
            # 名单运行时取：这些 story 房来自 `mod:overgrownfacility`，来源一关就一间都没有，
            # 写死房号会把「来源没开」判成代码回归。没有就跳过这一支，并在输出里记一笔。
            gw_sets = loads(js("JSON.stringify(window.__rwTest.roomSets('GW','White'))")) or {}
            gw_story = sorted(k for k, v in (gw_sets.get('structural') or {}).items()
                                 if v == 'story' and not k.startswith('GATE_'))
            out['steps']['GW_story'] = gw_story
            if not gw_story:
                print('   · GW 当前没有 story 归档房（mod:overgrownfacility 未启用），跳过这一支')
                out['steps']['GW_skipped'] = 'no-story-rooms'
            else:
                set_button(False, settle=False)
                check(open_map("GW"), "GW：地图画出房间（就绪）")
                g_off = state(gw_story)
                out["steps"]["GW_off"] = g_off
                check(hit(g_off, gw_story) == 0,
                      "GW：story 房默认不在 SVG 里", f"图上命中={hit(g_off, gw_story)}")
                check(not any(g_off.get("found", {}).values()),
                      "GW：逐个房号也都不在图上", g_off.get("found"))
                check("不可达" not in " ".join(g_off.get("tabs") or []),
                      "GW：按钮没开时没有「不可达」标签", g_off.get("tabs"))

                set_button(True)
                g0 = state(gw_story)
                out["steps"]["GW_on"] = g0
                check(hit(g0, gw_story) == len(gw_story)
                      and (g0.get("gates") or 0) == (g_off.get("gates") or 0) + 1,
                      f"GW：{len(gw_story)} 间 story 房 + 1 座门都排回图里",
                      f"图上命中={hit(g0, gw_story)} 门 {g_off.get('gates')} → {g0.get('gates')}")
                check(all(g0.get("found", {}).get(n) for n in gw_story),
                      "GW：逐个房号都在图上", g0.get("found"))
                check((g0.get("links") or 0) > (g_off.get("links") or 0),
                      "GW：放回来后连线变多（不再留悬空线头）",
                      f"{g_off.get('links')} → {g0.get('links')}")

                tab("unreach")
                lst = listing()
                out["steps"]["GW_unreach_tab"] = lst
                splits = lst.get("splits") or []
                check(any("世界线不存在" in s for s in splits),
                      "「不可达」栏里有「世界线不存在」分组", splits)
                chips = set(lst.get("chips") or [])
                check(set(gw_story) <= chips,
                      "story 房都落在「不可达」栏里", sorted(chips)[:8])

                # ---------- 关回去：GW 也回到初始节点数 ----------
                set_button(False)
                g1 = state(gw_story)
                out["steps"]["GW_off_again"] = g1
                check(g1.get("nodes") == g_off.get("nodes"),
                      "GW：关回去节点数回到初始（可反复切）",
                      f"{g_off.get('nodes')} → {g1.get('nodes')}")
                # 表头那个 % 是「图上可见集里已探索的比例」，开关会把房间放回图上，它当然会变
                # （A-07 起就是这样）。真正不该变的是**区域完成度**，它走 `sets.denom`。
                p_off = (loads(js("JSON.stringify(window.__rwTest.region('GW','White'))")) or {}).get("pct")
                set_button(True)
                p_on = (loads(js("JSON.stringify(window.__rwTest.region('GW','White'))")) or {}).get("pct")
                out["steps"]["GW_pct"] = {"off": p_off, "on": p_on}
                check(p_off == p_on and p_off is not None,
                      "GW：开关来回切，**完成度**一位小数都不动（变的是表头的可见集占比）",
                      f"{p_off} → {p_on}")
                set_button(False)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
            print("  !! worker 异常:", exc)
        finally:
            # 必须在这里销毁：`webview.start()` 不会自己返回，等 start 之后再 destroy
            # 就是死锁（汇总行永远打不出来，退出码也拿不到）。
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    import threading
    threading.Thread(target=worker, daemon=True).start()
    webview.start()

    ok_n = sum(1 for ok, _l, _d in results if ok)
    bad = [r for r in results if not r[0]]
    print()
    print("=" * 62)
    for _ok, label, detail in bad:
        print("  ❌", label, "—", detail)
    if out["errors"]:
        print("  脚本内部错误：")
        for e in out["errors"][:6]:
            print("    -", e)
    print(f"合计 {len(results)} 项：通过 {ok_n}，失败 {len(bad)}")
    with open(os.path.join(ROOT, "build", "_shots", "archive_ui.json"), "w",
              encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
