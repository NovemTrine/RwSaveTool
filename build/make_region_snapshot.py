r"""区域数据快照（A-02 全量重导的回滚点）。

用法：
    .venv\Scripts\python.exe build\make_region_snapshot.py                    # 新建快照
    .venv\Scripts\python.exe build\make_region_snapshot.py --tag before-a02   # 带标签
    .venv\Scripts\python.exe build\make_region_snapshot.py --list             # 看已有快照
    .venv\Scripts\python.exe build\make_region_snapshot.py --verify <包>      # 只校验，不写盘
    .venv\Scripts\python.exe build\make_region_snapshot.py --restore <包> --yes
    .venv\Scripts\python.exe build\make_region_snapshot.py --restore <包> --target <目录>

产物：
    code_backups/region_snapshot_<YYYYMMDD-HHMM>_schema<N>[_tag].tar.gz
    code_backups/region_snapshot_<...>.sha256.txt     校验值 + 逐文件清单

为什么要它：
    `region_data/` 不在 git 里（`.gitignore` 排除了它），而 A-02 要把 SCHEMA 升到 5、**全量重导**。
    重导失败时没有回滚点就只能去翻旧的发布包 zip，而那份的 `source.path` 已被 `strip_local_paths` 抹空，
    反解回来也不能直接用。所以动手前先留一份原样的。

规则：
- 只收 `region_data/` 顶层的 `*.json`；`_roomcache/` 是运行时缓存，**不进快照**。
- 快照里带 `META.json`：时间、版本、schema、区域数、**`_sources.json` 的 enabled 状态**、git HEAD、
  每个文件的 sha256 与字节数、以及当时 `build/baseline/baseline.json` 的 sha256。
  记 enabled 是因为 K-03：GUI 回归会把模组来源悄悄点亮，**只恢复数据不恢复开关，基线照样红**。
- `--restore` 默认拒绝覆盖 `region_data/`，必须加 `--yes`；加 `--yes` 后仍会先自动打一份
  `<tag>=pre-restore` 的当前快照，再覆盖。
- 归档里多出来的文件（目标目录里有、快照里没有）**不删**，只列出来提示。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGION_DIR = os.path.join(ROOT, "region_data")
BACKUP_DIR = os.path.join(ROOT, "code_backups")
BASELINE = os.path.join(ROOT, "build", "baseline", "baseline.json")
PREFIX = "region_snapshot_"


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def digest(path: str, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def human(size: int) -> str:
    if size < 1024:
        return "%d B" % size
    if size < 1024 * 1024:
        return "%.1f KB" % (size / 1024.0)
    return "%.2f MB" % (size / 1048576.0)


def code_version() -> str:
    path = os.path.join(ROOT, "core", "__init__.py")
    if not os.path.isfile(path):
        return ""
    with io.open(path, encoding="utf-8") as fh:
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', fh.read())
    return m.group(1) if m else ""


def schema_version() -> int:
    """从 region_store.py 里读 SCHEMA，不 import（避免拉起整条 core 依赖）。"""
    path = os.path.join(ROOT, "core", "region_store.py")
    if not os.path.isfile(path):
        return 0
    with io.open(path, encoding="utf-8") as fh:
        m = re.search(r"^SCHEMA\s*=\s*(\d+)", fh.read(), re.M)
    return int(m.group(1)) if m else 0


def git_state() -> dict:
    out = {"head": "", "branch": "", "dirty": None}
    try:
        out["head"] = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
            capture_output=True, text=True, timeout=10).stdout.strip()
        out["branch"] = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT,
            capture_output=True, text=True, timeout=10).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT,
            capture_output=True, text=True, timeout=10).stdout.strip()
        out["dirty"] = bool(status)
    except Exception:                                   # noqa: BLE001 - 取不到就当未知
        pass
    return out


# ----------------------------------------------------------------------
# 收集
# ----------------------------------------------------------------------
def collect() -> tuple[list[str], dict]:
    """返回 (文件名列表, 每个文件的 {sha256,size})。只收顶层 *.json。"""
    if not os.path.isdir(REGION_DIR):
        return [], {}
    names = []
    for name in sorted(os.listdir(REGION_DIR)):
        full = os.path.join(REGION_DIR, name)
        if os.path.isfile(full) and name.lower().endswith(".json"):
            names.append(name)
    files = {}
    for name in names:
        full = os.path.join(REGION_DIR, name)
        files[name] = {"sha256": digest(full), "size": os.path.getsize(full)}
    return names, files


def read_sources() -> dict:
    path = os.path.join(REGION_DIR, "_sources.json")
    if not os.path.isfile(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:                                   # noqa: BLE001
        return {}
    items = data.get("sources") or []
    enabled = {s.get("id"): bool(s.get("enabled")) for s in items if s.get("id")}
    return {
        "total": len(items),
        "enabled": sum(1 for v in enabled.values() if v),
        "enabledMap": enabled,
    }


def build_meta(tag: str) -> dict:
    names, files = collect()
    regions = [n[:-5] for n in names if not n.startswith("_")]
    total = sum(v["size"] for v in files.values())
    return {
        "kind": "region_snapshot",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tag": tag,
        "appVersion": code_version(),
        "schema": schema_version(),
        "git": git_state(),
        "fileCount": len(names),
        "totalBytes": total,
        "regions": len(regions),
        "regionCodes": regions,
        "sources": read_sources(),
        "baselineSha256": digest(BASELINE) if os.path.isfile(BASELINE) else "",
        "files": files,
    }


# ----------------------------------------------------------------------
# 建快照
# ----------------------------------------------------------------------
def snapshot(tag: str = "", quiet: bool = False) -> str:
    meta = build_meta(tag)
    names = sorted(meta["files"])
    if not names:
        raise SystemExit("region_data/ 里没有 json，拒绝创建空快照")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    parts = [PREFIX + stamp, "schema%d" % (meta["schema"] or 0)]
    if tag:
        parts.append(re.sub(r"[^0-9A-Za-z_.-]", "-", tag))
    name = "_".join(parts) + ".tar.gz"

    os.makedirs(BACKUP_DIR, exist_ok=True)
    out = os.path.join(BACKUP_DIR, name)
    if os.path.isfile(out):
        raise SystemExit("同名快照已存在（同一分钟内重复执行？）：%s" % out)

    payload = json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    with tarfile.open(out, "w:gz", compresslevel=9) as tf:
        info = tarfile.TarInfo("META.json")
        info.size = len(payload)
        info.mtime = int(time.time())
        tf.addfile(info, io.BytesIO(payload))
        for fname in names:
            tf.add(os.path.join(REGION_DIR, fname), arcname="region_data/" + fname)

    size = os.path.getsize(out)
    sha = digest(out)
    md5 = digest(out, "md5")

    side = [
        "kind region_snapshot",
        "created %s" % meta["created"],
        "tag %s" % (tag or "-"),
        "app_version %s" % meta["appVersion"],
        "schema %d" % (meta["schema"] or 0),
        "regions %d" % meta["regions"],
        "files %d" % meta["fileCount"],
        "raw_bytes %d" % meta["totalBytes"],
        "archive_bytes %d" % size,
        "archive_md5 %s" % md5,
        "archive_sha256 %s" % sha,
        "git_head %s" % (meta["git"].get("head") or "-"),
        "git_dirty %s" % ("yes" if meta["git"].get("dirty") else "no"),
        "sources %d/%d enabled" % (meta["sources"].get("enabled", 0), meta["sources"].get("total", 0)),
        "baseline_sha256 %s" % (meta["baselineSha256"] or "-"),
        "",
        "【文件清单】",
        "%-38s %10s  %s" % ("文件", "字节", "SHA256"),
        "-" * 78,
    ]
    for fname in names:
        rec = meta["files"][fname]
        side.append("%-38s %10d  %s" % (fname, rec["size"], rec["sha256"]))
    with io.open(out[:-7] + ".sha256.txt", "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(side) + "\n")

    if not quiet:
        print("快照      : %s" % out)
        print("压缩后    : %s（原始 %s / %d 个文件 / %d 个区域）"
              % (human(size), human(meta["totalBytes"]), meta["fileCount"], meta["regions"]))
        print("schema    : %d　版本 %s　git %s%s"
              % (meta["schema"] or 0, meta["appVersion"] or "-",
                 meta["git"].get("head") or "-", " (dirty)" if meta["git"].get("dirty") else ""))
        print("来源      : %d/%d 启用"
              % (meta["sources"].get("enabled", 0), meta["sources"].get("total", 0)))
        print("SHA256    : %s" % sha)
        print("清单      : %s" % (out[:-7] + ".sha256.txt"))
    return out


# ----------------------------------------------------------------------
# 校验 / 恢复
# ----------------------------------------------------------------------
def read_meta(archive: str) -> dict:
    with tarfile.open(archive, "r:gz") as tf:
        try:
            member = tf.extractfile("META.json")
        except KeyError:
            raise SystemExit("快照里没有 META.json，不是本脚本生成的包：%s" % archive)
        if member is None:
            raise SystemExit("快照里没有 META.json，不是本脚本生成的包：%s" % archive)
        return json.loads(member.read().decode("utf-8"))


def check_members(archive: str, meta: dict) -> list[str]:
    """逐文件比对 sha256，返回不合格的条目（空列表 = 全过）。"""
    bad = []
    with tarfile.open(archive, "r:gz") as tf:
        members = {m.name: m for m in tf.getmembers() if m.isfile()}
        for fname, rec in (meta.get("files") or {}).items():
            key = "region_data/" + fname
            member = members.get(key)
            if member is None:
                bad.append("%s（归档里缺失）" % fname)
                continue
            fh = tf.extractfile(member)
            h = hashlib.sha256()
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
            if h.hexdigest() != rec.get("sha256"):
                bad.append("%s（哈希不符）" % fname)
    return bad


def verify(archive: str) -> int:
    if not os.path.isfile(archive):
        print("找不到快照：%s" % archive)
        return 1
    meta = read_meta(archive)
    bad = check_members(archive, meta)
    print("快照      : %s" % os.path.basename(archive))
    print("内容      : %d 个文件 / %d 个区域 / schema %d / %s"
          % (meta.get("fileCount", 0), meta.get("regions", 0),
             meta.get("schema", 0), meta.get("created", "?")))
    print("来源      : %d/%d 启用"
          % (meta.get("sources", {}).get("enabled", 0), meta.get("sources", {}).get("total", 0)))
    if bad:
        print("❌ 校验失败 %d 条：" % len(bad))
        for item in bad[:20]:
            print("   -", item)
        return 1
    print("✅ 逐文件 sha256 一致（%d 个）" % meta.get("fileCount", 0))
    return 0


def restore(archive: str, target: str, assume_yes: bool) -> int:
    if not os.path.isfile(archive):
        print("找不到快照：%s" % archive)
        return 1
    meta = read_meta(archive)
    bad = check_members(archive, meta)
    if bad:
        print("❌ 快照自身校验不过（%d 条），拒绝恢复：" % len(bad))
        for item in bad[:10]:
            print("   -", item)
        return 1

    same_as_default = os.path.abspath(target) == os.path.abspath(REGION_DIR)
    if same_as_default and not assume_yes:
        print("目标就是正式的 region_data/，需要显式确认：")
        print("  python build/make_region_snapshot.py --restore \"%s\" --yes" % archive)
        return 1
    if same_as_default and assume_yes:
        keep = snapshot("pre-restore", quiet=True)
        print("已先备份当前数据：%s" % os.path.basename(keep))

    os.makedirs(target, exist_ok=True)
    written = 0
    with tarfile.open(archive, "r:gz") as tf:
        for fname in sorted(meta.get("files") or {}):
            member = tf.getmember("region_data/" + fname)
            fh = tf.extractfile(member)
            dest = os.path.join(target, fname)
            with open(dest, "wb") as out:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    out.write(chunk)
            written += 1

    extra = []
    for name in sorted(os.listdir(target)):
        full = os.path.join(target, name)
        if os.path.isfile(full) and name.lower().endswith(".json") \
                and name not in (meta.get("files") or {}):
            extra.append(name)

    print("已恢复    : %d 个文件 → %s" % (written, target))
    if extra:
        print("⚠️ 目标目录多出 %d 个快照里没有的文件（**没有删除**，自行决定）：" % len(extra))
        for name in extra[:10]:
            print("   -", name)
    old_schema, new_schema = meta.get("schema", 0), schema_version()
    if old_schema and new_schema and old_schema != new_schema:
        print("⚠️ schema 不一致：快照是 %d，当前代码是 %d。"
              % (old_schema, new_schema))
        print("   这是预期的（回滚就是为了回到旧数据），但程序打开时可能会提示「请重新导入」。")
    print("下一步    : 跑 build/baseline.py 确认四节是否回到绿")
    return 0


def list_only() -> int:
    if not os.path.isdir(BACKUP_DIR):
        print("还没有 code_backups/ 目录")
        return 0
    names = [n for n in sorted(os.listdir(BACKUP_DIR))
             if n.startswith(PREFIX) and n.endswith(".tar.gz")]
    if not names:
        print("还没有区域数据快照")
        return 0
    print("%-58s %10s  %s" % ("快照", "大小", "摘要"))
    print("-" * 100)
    for name in names:
        full = os.path.join(BACKUP_DIR, name)
        summary = ""
        side = full[:-7] + ".sha256.txt"
        if os.path.isfile(side):
            info = {}
            with io.open(side, encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("【"):
                        break
                    if " " in line:
                        key, val = line.rstrip("\n").split(" ", 1)
                        info[key.strip()] = val.strip()
            summary = "schema %s · %s 区 · %s · %s" % (
                info.get("schema", "?"), info.get("regions", "?"),
                info.get("created", "?"), info.get("tag", "-"))
        print("%-58s %10s  %s" % (name, human(os.path.getsize(full)), summary))
    return 0


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------
def arg_value(flag: str) -> str:
    idx = sys.argv.index(flag) if flag in sys.argv else -1
    if idx < 0 or idx + 1 >= len(sys.argv):
        return ""
    return sys.argv[idx + 1]


def main() -> int:
    if "--list" in sys.argv:
        return list_only()
    if "--verify" in sys.argv:
        return verify(arg_value("--verify"))
    if "--restore" in sys.argv:
        archive = arg_value("--restore")
        target = arg_value("--target") or REGION_DIR
        return restore(archive, target, "--yes" in sys.argv)

    out = snapshot(arg_value("--tag"))
    print("提示      : 重导/改 schema 之前打一份，失败时用 --restore 回滚")
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())
