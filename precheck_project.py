# -*- coding: utf-8 -*-
"""工程健康预检 v2：修正 llb 与盘符转换，找出真实缺失"""
import os, re

W = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
LV = r"C:\LabVIEW2011"

MAP = {
    "vilib": os.path.join(LV, "vi.lib"),
    "userlib": os.path.join(LV, "user.lib"),
    "instrlib": os.path.join(LV, "instr.lib"),
    "helpdir": os.path.join(LV, "help"),
    "resource": os.path.join(LV, "resource"),
}

def unesc(s):
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&quot;", '"')

def resolve(u):
    """返回 (kind, path)。kind: llb(库内VI,查llb文件) / file / None"""
    u = u.strip()
    m = re.match(r"^/<(\w+)>/(.+)$", u)
    if m:
        tag, rest = m.group(1), m.group(2)
        if tag not in MAP:
            return None, u
        base = MAP[tag]
        rest = rest.replace("/", "\\")
    elif re.match(r"^/[A-Za-z]/", u):
        # /C/xxx -> C:\xxx
        drive = u[1]
        rest = u[3:].replace("/", "\\") if len(u) > 2 else ""
        path = drive + ":\\" + rest
        return ("llb" if ".llb\\" in path.lower() else "file"), path
    else:
        return None, u
    # 库标签路径
    path = os.path.join(base, rest)
    return ("llb" if ".llb\\" in path.lower() else "file"), path

for proj_rel in [r"LAB_work\LAB\2011andorSR430积分\寿命测量.lvproj",
                 r"LAB_work\LAB\2011andorSR430\寿命测量.lvproj"]:
    proj = os.path.join(W, proj_rel)
    s = open(proj, encoding="utf-8").read()
    urls = [unesc(u) for u in re.findall(r'URL="([^"]+)"', s)]

    missing_real, llb_ok, llb_missing, file_ok, skipped = [], 0, [], 0, 0
    for u in urls:
        kind, path = resolve(u)
        if kind is None:
            skipped += 1; continue
        if kind == "llb":
            # 取 llb 文件本体（第一个 .llb 之前）
            i = path.lower().find(".llb\\")
            llb_file = path[:i+4]
            if os.path.exists(llb_file):
                llb_ok += 1
            else:
                llb_missing.append((u, llb_file))
        else:
            if os.path.exists(path):
                file_ok += 1
            else:
                missing_real.append((u, path))

    print("=" * 72)
    print(os.path.basename(os.path.dirname(proj_rel)), "/ 寿命测量.lvproj")
    print("=" * 72)
    print(f"  引用 {len(urls)} | 库内VI(llb存在) ✓{llb_ok} | 普通文件 ✓{file_ok} | 跳过 {skipped}")
    print(f"  真实缺失: llb 库缺失 {len(llb_missing)} 个, 文件缺失 {len(missing_real)} 个")
    for u, p in llb_missing[:10]:
        print(f"    ✗ LLB 缺失: {u}\n       → {p}")
    for u, p in missing_real[:10]:
        print(f"    ✗ 文件缺失: {u}\n       → {p}")
    if not llb_missing and not missing_real:
        print("  ✓ 全部引用可解析")
    print()
