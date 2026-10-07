# -*- coding: utf-8 -*-
"""静态扫描：LabVIEW 程序里到底发了哪些仪器命令字符串（只读，不改文件）。

原理：VISA Write / 串口 Write 的字符串常量，LabVIEW 会以明文写进 VI 二进制，
      所以可以直接字节级扫出来 —— 不用打开界面就知道程序会发什么命令。

用途：改程序前先确认"现状"，例如：
  · 原程序到底会不会写 AUX1/AUX2（决定"内部触发"要新增哪些 VI/命令）
  · 它怎么启动扫描（SSCN？还是等外部触发？有没有 PAUS/CLRS）
输出：每个 VI 命中的命令集合 + 全工程命令覆盖率。
"""
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
SCAN_DIRS = [ROOT / "LAB_work" / "LAB", ROOT / "LAB_src" / "LAB"]

# SR430 远程命令（手册 p.11-12 全表里与本任务相关的部分）
SR430 = [
    "OUTP", "TRLV", "TRSL", "DCLV", "DCSL", "BCLK", "BWTH", "BREC", "RSCN", "BOFF",
    "ACMD", "TCNT", "PTOG", "ROFF", "AUX1", "AUX2", "CLRS", "SSCN", "PAUS", "REAC",
    "BINA", "BINB", "SCAN", "LOCL", "KCLK", "ALRM", "ERRS", "ERRE", "MCSS", "MCSE",
    "ESR", "STB", "SRE", "ESE", "PSC", "CLS", "IDN", "LEFT", "BOTM", "HSCL", "VSCL",
    "CURS", "CURW", "CURM", "GRID", "THRS", "TMIN", "TSEC", "FNAM", "FTYP",
]
# 触发/同步相关的"人话"关键词（面板按键或接线标注）
WORDS = ["START", "STOP", "TRIGGER", "TRIG", "SYNC", "BUSY", "RESET", "CLEAR", "EXTERNAL"]

PAT_SR430 = re.compile(rb"\b(?:%s)\??\b" % "|".join(SR430).encode())
PAT_WORD = re.compile(rb"\b(?:%s)\b" % "|".join(WORDS).encode())


def scan(path):
    data = path.read_bytes()
    cmds = {m.group(0).decode("latin1").rstrip("?") for m in PAT_SR430.finditer(data)}
    words = {m.group(0).decode("latin1") for m in PAT_WORD.finditer(data)}
    return cmds, words


def main():
    rows = {}
    for d in SCAN_DIRS:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() not in (".vi", ".ctl"):
                continue
            cmds, words = scan(p)
            if cmds or words:
                rows[p] = (cmds, words)

    print("=" * 96)
    print("一、按文件：命中的命令/关键词（只看和 SR430 打交道的那些文件）")
    print("=" * 96)
    for p in sorted(rows, key=lambda x: str(x).lower()):
        cmds, words = rows[p]
        if not any(k in p.name for k in ("SR430", "寿命", "数据测试", "硬件配置")):
            continue
        print("\n■ %s" % p.relative_to(ROOT))
        print("   命令: %s" % (" ".join(sorted(cmds)) or "（无）"))
        if words:
            print("   词:   %s" % " ".join(sorted(words)))

    print()
    print("=" * 96)
    print("二、命令覆盖：谁在用某条命令（跨文件反查）")
    print("=" * 96)
    rev = defaultdict(list)
    for p, (cmds, _w) in rows.items():
        for c in cmds:
            rev[c].append(p.name)
    for c in SR430:
        if c in rev:
            names = sorted(set(rev[c]))
            print("  %-6s ← %d 个文件: %s" % (c, len(names), ", ".join(names[:6])
                                             + (" …" if len(names) > 6 else "")))

    print()
    print("=" * 96)
    print("三、结论速读")
    print("=" * 96)
    for key in ("SSCN", "PAUS", "CLRS", "AUX1", "AUX2", "TRLV", "TRSL", "BOFF", "RSCN"):
        print("  %-6s %s" % (key, "有" if key in rev else "✗ 全工程都没有"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
