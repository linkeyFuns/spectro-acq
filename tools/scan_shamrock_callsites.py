# -*- coding: utf-8 -*-
"""静态扫描：哪些 VI 文件引用了 Shamrock 系列子 VI（只读，不改任何文件）。

原理：LabVIEW 把被调用 VI 的路径以明文写进调用方 VI 的二进制里。
      本脚本只做字节级正则匹配，不解析 VI 结构。
局限：**出现次数 != 框图上的调用点个数**（同一子 VI 被调用多次通常只存一份路径串）。
      真正的"调用点"个数要在 LabVIEW 里用「右键 → 查找 → 调用者」看。
"""
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
SCAN_DIRS = [ROOT / "LAB_work", ROOT / "LAB_src"]

# Shamrock 系列 VI 名（含 lvlib 成员名）
PAT_NAME = re.compile(rb"Shamrock[ -~]{0,60}?\.vi")
# 完整路径形态（用于判断引用是否带绝对路径 / 是否指向 user.lib）
PAT_PATH = re.compile(rb"[A-Za-z]:[\\/][ -~]{0,160}?Shamrock[ -~]{0,60}?\.vi")
PAT_LIB = re.compile(rb"ShamrockCIF\.lvlib")


def scan_file(p: Path):
    try:
        data = p.read_bytes()
    except OSError:
        return None
    names = {m.group(0).decode("utf-8", "replace") for m in PAT_NAME.finditer(data)}
    paths = {m.group(0).decode("utf-8", "replace") for m in PAT_PATH.finditer(data)}
    has_lib = bool(PAT_LIB.search(data))
    if not names and not has_lib:
        return None
    return {"names": sorted(names), "paths": sorted(paths), "lvlib": has_lib}


def main():
    rows = {}
    for d in SCAN_DIRS:
        if not d.exists():
            print(f"[跳过] 不存在: {d}")
            continue
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() not in (".vi", ".ctl", ".vit", ".ctt"):
                continue
            r = scan_file(p)
            if r:
                rows[p] = r

    # ---- 反查表：每个 Shamrock VI 被哪些文件引用 ----
    reverse = defaultdict(list)
    for p, r in rows.items():
        for n in r["names"]:
            reverse[n].append(p)

    print("=" * 88)
    print("一、按文件看：每个文件引用了哪些 Shamrock 子 VI")
    print("=" * 88)
    for p in sorted(rows, key=lambda x: (str(x).lower())):
        rel = p.relative_to(ROOT)
        r = rows[p]
        names = [n for n in r["names"] if not n.startswith("ShamrockCIF")]
        flag = " [含 lvlib 引用]" if r["lvlib"] else ""
        print(f"\n■ {rel}{flag}")
        print(f"   Shamrock 子 VI 共 {len(names)} 个:")
        for n in names:
            print(f"     - {n}")
        if r["paths"]:
            print("   带绝对路径的引用（判断指向哪个副本）:")
            for s in r["paths"]:
                print(f"     * {s}")

    print()
    print("=" * 88)
    print("二、反查：每个 Shamrock 子 VI 被哪些文件引用")
    print("=" * 88)
    for n in sorted(reverse):
        files = sorted({str(x.relative_to(ROOT)) for x in reverse[n]})
        print(f"\n{n}  ←  {len(files)} 个文件")
        for f in files:
            print(f"     {f}")

    print()
    print("=" * 88)
    print("三、摘要（供核对表 A 对照）")
    print("=" * 88)
    print(f"扫描到引用 Shamrock 的文件总数: {len(rows)}")
    core = {n: len(v) for n, v in reverse.items() if not n.startswith("ShamrockCIF")}
    print("被引用文件数 top:")
    for n, c in sorted(core.items(), key=lambda kv: (-kv[1], kv[0]))[:15]:
        print(f"   {c:>3}  {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
