"""发版前泄露扫描：包里有没有本机路径、用户名、运行残留。

`verify_release.py` 管"功能对不对"，`strip_local_paths.py` 管"区域数据里的路径抹没抹"，
这个脚本管**其余一切**：exe / dll / pyd 的二进制字符串、界面 HTML、随包文本、
`_internal/data` 的 json，以及"跑过程序留下的 config.json / _roomcache"。

用法：
    .venv/Scripts/python.exe build/check_release_leak.py [发布目录]
    .venv/Scripts/python.exe build/check_release_leak.py --zip      # 直接扫 zip（更接近发布物）

判定：
    命中「本机路径」→ 红（必须清）；
    命中「运行残留文件」→ 红；
    只有「构建设备名」之类弱信号 → 黄（人工看一眼）。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 强信号：盘符开头的路径。**不枚举具体目录名**——枚举就等于把本机目录结构写进仓库，
# 扫描器自己成了泄露源（第一版就这么干过：正则里带着本机的 Steam 目录名）。
# 但"任何盘符路径"只对**文本文件**成立：二进制里满是构建机的临时目录、
# CPython 官方构建机的用户目录，宽规则会刷出 80 多个误报。
# 盘符路径：前面不能紧贴字母（否则 URL scheme 缩写 + 冒号 + 斜杠会中招），
# 冒号后也不能紧跟 `/`（同上，双斜杠是 URL 的标志）。
ANY_DRIVE = re.compile(rb"(?<![A-Za-z])[A-Za-z]:[\\/](?!/)[^\x00-\x20\"'<>|*?]{2,}")
SYSTEM_PREFIX = re.compile(
    rb"^[A-Za-z]:[\\/](?:Windows|Program|ProgramData|Users[\\/]Public|Python\d*|a[\\/]_work)",
    re.I)
APP_DATA = re.compile(rb"AppData[\\/]Local(?:Low)?", re.I)
# UNC：主机名至少 2 个字符。少了这条会把 printf 的转义表（`\+`、`\0`、`\2`…）
# 当成 `\\主机\共享` —— python313.dll 里就有这么一串。
UNC = re.compile(rb"\\\\[A-Za-z0-9_-]{2,}\$?\\[A-Za-z0-9_$.-]+")
# 二进制只查这几条：用户目录 / AppData / UNC。够抓「谁的家目录」，不碰构建机路径。
STRICT = [re.compile(rb"[A-Za-z]:[\\/]{1,2}Users[\\/]", re.I), APP_DATA, UNC]

# 弱信号：**本机用户名**。不在代码里写死，运行时从环境变量取——
# 写死的话这个脚本自己就把用户名带进仓库了（自指）。
_USER = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()
WEAK = [re.compile(re.escape(_USER).encode(), re.I)] if len(_USER) >= 3 else []

# 已知的**第三方**构建路径：CPython / libffi / OpenSSL 的官方二进制里写死了它们构建机的目录，
# 每个 PyInstaller 打包都会带（含 `python-build-` / `libffi-build-` 这类临时目录名）。
# 这些不是本机信息，也不可能靠重新打包清掉 —— 除非自己从源码编译 CPython。
THIRD_PARTY = re.compile(
    rb"(?:python-build-|libffi-build-|openssl-build-|Common Files[\\/]SSL|[\\/]\.\\NUL)")

# 文档里的**占位符**（`C:\Users\<你的用户名>\...`、`<USERPROFILE>/AppData/...`）：
# 这是写给使用者的说明，不是谁的家目录。两种写法都认。
PLACEHOLDER = re.compile(rb"\\<[^\\<>]{1,24}>|<[A-Z][A-Z0-9_]{2,}>")


# 运行时才会生成的东西，不该在包里
FORBIDDEN = ("config.json", "region_data/_roomcache", "_roomcache")

TEXT_EXT = {".json", ".txt", ".md", ".html", ".htm", ".css", ".js", ".py", ".spec",
            ".cfg", ".ini", ".toml", ".yml", ".yaml"}


def looks_text(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in TEXT_EXT


def scan_blob(name: str, data: bytes, hits: dict, weak: dict, text: bool = True):
    """一条命中就记一次（同一个文件不刷屏）。`text=False` 用严格规则（只查用户目录）。"""
    if not text:
        for rx in STRICT:
            m = None
            for cand in rx.finditer(data):
                frag = data[max(0, cand.start() - 30): cand.start() + 60]
                # 二进制里的「路径」必须长在**可读上下文**里。压缩过的 onefile
                # 会把随机字节喂成 `\\EP\3...` 这种模样（2026-12-04 撞到过一次），
                # 判据：这一段里可打印字节占比要够高，否则当噪声丢掉。
                printable = sum(1 for b in frag if 32 <= b < 127 or b in (9, 10, 13))
                if len(frag) and printable / len(frag) < 0.85:
                    continue
                if THIRD_PARTY.search(frag) or PLACEHOLDER.search(frag):
                    continue
                m = cand
                break
            if m is None:
                continue
            frag = data[max(0, m.start() - 30): m.start() + 60]
            hits.setdefault(name, []).append(frag.decode("utf-8", "replace").replace("\n", " "))
            break
    else:
        for m in ANY_DRIVE.finditer(data):
            path = m.group(0)
            # 占位符要看**整段**：`C://Users//<你的用户名>//...` 会被盘符规则截成 `C://Users//`
            # （`<` 是排除字符），所以判据得往后多看一段。
            win = data[m.start(): m.start() + 140]
            if (SYSTEM_PREFIX.match(path) or THIRD_PARTY.search(path)
                    or PLACEHOLDER.search(win)):
                continue
            frag = data[max(0, m.start() - 30): m.start() + 80]
            hits.setdefault(name, []).append(frag.decode("utf-8", "replace").replace("\n", " "))
            break
        m = APP_DATA.search(data)
        if m:
            frag = data[max(0, m.start() - 96): m.start() + 60]
            if not (THIRD_PARTY.search(frag) or PLACEHOLDER.search(frag)):
                hits.setdefault(name, []).append(frag.decode("utf-8", "replace").replace("\n", " "))
        m = UNC.search(data)
        if m:
            frag = data[max(0, m.start() - 20): m.start() + 60]
            if not THIRD_PARTY.search(frag):
                hits.setdefault(name, []).append(frag.decode("utf-8", "replace").replace("\n", " "))
    for rx in WEAK:
        m = rx.search(data)
        if m:
            frag = data[max(0, m.start() - 30): m.start() + 60]
            weak.setdefault(name, []).append(frag.decode("utf-8", "replace").replace("\n", " "))
            break


def scan_dir(base: str):
    hits, weak, bad = {}, {}, []
    n = 0
    for folder, dirs, files in os.walk(base):
        for d in list(dirs):
            rel = os.path.relpath(os.path.join(folder, d), base).replace("\\", "/")
            if any(x in rel for x in FORBIDDEN):
                bad.append(rel + "/")
        for fn in files:
            full = os.path.join(folder, fn)
            rel = os.path.relpath(full, base).replace("\\", "/")
            n += 1
            if any(x in rel for x in FORBIDDEN) or fn in FORBIDDEN:
                bad.append("%s（%d B）" % (rel, os.path.getsize(full)))
                continue
            with open(full, "rb") as fh:
                data = fh.read()
            scan_blob(rel, data, hits, weak, looks_text(rel))
    return n, hits, weak, bad


def scan_zip(path: str):
    hits, weak, bad = {}, {}, []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for name in names:
            short = name.split("/", 1)[1] if "/" in name else name
            if any(x in name for x in FORBIDDEN):
                bad.append(short)
                continue
            if name.endswith("/"):
                continue
            data = z.read(name)
            scan_blob(short, data, hits, weak, looks_text(short))
    return len(names), hits, weak, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", nargs="?")
    ap.add_argument("--zip", action="store_true")
    ap.add_argument("--limit", type=int, default=12, help="每类最多列几条样例")
    args = ap.parse_args(argv)

    if args.zip or (args.target or "").lower().endswith(".zip"):
        path = args.target
        if not path:
            meta = {}
            for line in io.open(os.path.join(ROOT, "VERSION"), encoding="utf-8"):
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    meta[k.strip()] = v.strip()
            path = os.path.join(ROOT, "release", "RwSaveTool-v%s-win64-%s.zip"
                                % (meta["version"], meta["date"].replace("-", "")))
        n, hits, weak, bad = scan_zip(path)
    else:
        if args.target:
            base = args.target
        else:
            # 默认目标跟着 VERSION 走 —— 写死版本号的结果是：新版发布后仍在扫旧包，
            # 「全绿」变成了对上一版的历史评价（2026-12-04 就踩了一次）。
            meta = {}
            for line in io.open(os.path.join(ROOT, "VERSION"), encoding="utf-8"):
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    meta[k.strip()] = v.strip()
            base = os.path.join(ROOT, "release", "RwSaveTool-v%s-win64-%s"
                                % (meta["version"], meta["date"].replace("-", "")))
        n, hits, weak, bad = scan_dir(base)

    print("扫描 %d 个条目" % n)

    def show(title, table, tag):
        if not table:
            print("  %s %s：0" % ("✓", title))
            return 0
        print("  %s %s：%d 个文件" % (tag, title, len(table)))
        for i, (name, items) in enumerate(sorted(table.items())):
            if i >= args.limit:
                print("      … 另有 %d 个文件" % (len(table) - args.limit))
                break
            print("      %-48s %s" % (name[:48], items[0][:90]))
        return len(table)

    red = show("本机路径", hits, "✗")
    red += show("运行残留", {b: ["不该在包里"] for b in bad}, "✗") if bad else 0
    if not bad:
        print("  ✓ 运行残留（config.json / _roomcache）：0")
    yellow = show("设备名等弱信号", weak, "!")

    print()
    if red:
        print("LEAK FOUND")
        return 1
    print("LEAK CLEAN（弱信号 %d 个文件，需人工确认）" % yellow)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
