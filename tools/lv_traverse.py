# -*- coding: utf-8 -*-
"""
【重要】本工具在当前环境**取不到块图对象**——这是已证实的 LabVIEW ActiveX 限制，不是 bug。
原因：LabVIEW 的 ActiveX（COM）接口 `_IVI` 只有 88 个属性（前面板/运行选项类），
**没有 `BlockDiagram` / `Open` / `AllObjects`**；块图又以压缩形式存于 .vi，所以命令常量
既 grep 不到、也 COM 抽不出。运行本脚本会得到 "[无法取得 BlockDiagram: ...]" 属正常。

正确取证路径（见 .workbuddy/skills/labview-vi-forensics/SKILL.md）：
  1) 用 tools/lv_export_diagram.py 调 PrintVIToHTML 把块图渲染成 PNG（能看结构，但模型读不了 PNG）；
  2) 子 VI 调用关系用"二进制 grep .vi 的 *.vi 引用"或"导出 HTML 的层次结构文本"确认；
  3) 想程序化抽块图里的命令常量，只能走 LabVIEW VI Server **TCP 协议**（端口 3363 + Scripting 权限）。

保留本脚本作为"验证 ActiveX 不暴露块图"的最小探针。
"""
import os
import sys
import time
import subprocess

REQUIRED = 'LabVIEW.Application'


def get_app():
    import win32com.client
    last = None
    for attempt in (1, 2):
        try:
            return win32com.client.Dispatch(REQUIRED)
        except Exception as e:
            last = e
            if attempt == 1:
                subprocess.run(['taskkill', '/F', '/IM', 'LabVIEW.exe'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(2.0)
    raise RuntimeError('无法启动 LabVIEW COM: %r' % (last,))


def safe(obj, attr):
    try:
        return getattr(obj, attr)
    except Exception:
        return None


def children(d):
    """取 Diagram 的顶层对象（LabVIEW 集合 1-based）。"""
    res = []
    try:
        n = d.AllObjects.Count
        for i in range(1, n + 1):
            try:
                res.append(d.AllObjects.Item(i))
            except Exception:
                pass
        if res:
            return res
    except Exception:
        pass
    try:
        for o in d.AllObjects:
            res.append(o)
    except Exception:
        pass
    return res


def walk(obj, depth, out):
    cls = safe(obj, 'ClassName') or '?'
    name = safe(obj, 'Name')
    val = None
    try:
        val = obj.Value
    except Exception:
        val = None
    out.append((depth, cls, name, val))

    # 递归进入结构：单 Diagram（While/For/Sequence/Case 当前帧）
    d = safe(obj, 'Diagram')
    if d is not None:
        for ch in children(d):
            walk(ch, depth + 1, out)
    # 多帧结构（Case / Event / 平铺序列）：Frames[].Diagram
    fr = safe(obj, 'Frames')
    if fr is not None:
        try:
            cnt = fr.Count
            for i in range(1, cnt + 1):
                frm = fr.Item(i)
                fd = safe(frm, 'Diagram')
                if fd is not None:
                    for ch in children(fd):
                        walk(ch, depth + 1, out)
        except Exception:
            pass


def traverse_vi(app, vi_path, out):
    name = os.path.splitext(os.path.basename(vi_path))[0]
    out.append('========================================')
    out.append('VI: %s' % vi_path)
    try:
        vi = app.GetVIReference(vi_path)
    except Exception as e:
        out.append('  [无法取得 VI 引用: %r]' % (e,))
        return
    try:
        bd = vi.BlockDiagram
    except Exception as e:
        out.append('  [无法取得 BlockDiagram: %r]' % (e,))
        return
    for o in children(bd):
        walk(o, 0, out)
    # 汇总：所有字符串常量
    strs = sorted({str(v) for (_, c, n, v) in
                  [(dd, cc, nn, vv) for (dd, cc, nn, vv) in out if isinstance(vv, str)]})
    out.append('---- 字符串常量汇总 (%d) ----' % len(strs))
    for s in strs:
        out.append('  %r' % s)


def main():
    args = sys.argv[1:]
    if not args:
        print('用法: python lv_traverse.py <VI> [更多VI...] [-o <输出txt>]')
        return
    out_path = None
    vis = []
    for a in args:
        if a == '-o' or a == '--out':
            continue
        elif out_path is None and (args[args.index(a) - 1] in ('-o', '--out')):
            out_path = a
        else:
            if not (a in ('-o', '--out')):
                vis.append(a)
    # 简单解析 -o（支持把 -o 放在任意位置）
    if '-o' in args:
        i = args.index('-o')
        if i + 1 < len(args):
            out_path = args[i + 1]
            vis = [a for a in args[:i] + args[i + 2:] if a]

    app = get_app()
    out = []
    for vp in vis:
        traverse_vi(app, os.path.abspath(vp), out)
    text = '\n'.join(out)
    if out_path:
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(text)
        print('已写入 %s (%d 行)' % (out_path, len(out)))
    else:
        print(text)


if __name__ == '__main__':
    main()
