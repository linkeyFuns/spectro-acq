# -*- coding: utf-8 -*-
"""用 LabVIEW COM 自动化，把一个或多个 VI 的块图导出成 HTML + PNG。

用法（必须用系统 64 位 Python，隔离环境无 pywin32）:
    python lv_export_diagram.py <VI路径> [更多VI路径...] [-o 输出根目录]

输出:
    <输出根目录>/<VI名>/bd.html  +  images/  (含 块图分页 d*.png / 前面板 p*.png 等)

原理（实测于 LabVIEW 11.0.1）:
    LabVIEW.exe 注册了 ProgID `LabVIEW.Application`（进程外 EXE 服务器），
    64 位 Python 也能驱动；VI 对象方法 `PrintVIToHTML` 等价于
    File > Print > Destination: HTML。
        format 参数: 0=Custom(默认不含块图)  1=Standard  4=Complete(含块图, 用它)
    只读操作：打开 VI、导出文档，不修改 VI。
"""
import os
import subprocess
import sys
import time

FMT_COMPLETE = 4


def get_app():
    """拿到 LabVIEW 的 COM 对象。

    坑：LabVIEW 2011 的对象**没有可用的 Quit 方法**（`app.Quit` 是 None），
    所以调用方退出后 LabVIEW 进程会残留；残留实例会让下一次 Dispatch 报
    `ClassFactory 无法供应请求的类`（0x80040111）。此时先 taskkill 再重试。
    """
    import win32com.client
    last = None
    for attempt in (1, 2):
        try:
            return win32com.client.Dispatch('LabVIEW.Application')
        except Exception as e:
            last = e
            print('[warn] Dispatch failed (attempt %d): %r' % (attempt, e))
            if attempt == 1:
                subprocess.run(['taskkill', '/F', '/IM', 'LabVIEW.exe'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(2.0)
    raise RuntimeError('cannot start LabVIEW: %r' % (last,))


def export(app, vi_path, out_root):
    name = os.path.splitext(os.path.basename(vi_path))[0]
    out_dir = os.path.join(out_root, name)
    img_dir = os.path.join(out_dir, 'images')
    os.makedirs(img_dir, exist_ok=True)
    html = os.path.join(out_dir, 'bd.html')

    t0 = time.time()
    try:
        vi = app.GetVIReference(vi_path)
    except Exception as e:
        print('[err] open failed: %s -> %r' % (os.path.basename(vi_path), e))
        return None
    t_open = time.time() - t0

    # 坑：LabVIEW 的 PrintVIToHTML 在会话内**首次调用必然报**
    # `LabVIEW: 必须的参数丢失`（6538），紧接着用同样参数再调就成功。
    # 怀疑是首次调用才去加载块图/初始化打印模块。故先打一次哑调用并忽略。
    try:
        vi.PrintVIToHTML(html)
    except Exception:
        pass

    last = None
    for fmt in (FMT_COMPLETE, 1):
        try:
            vi.PrintVIToHTML(html, False, fmt, 0, 24, img_dir)
            last = None
            break
        except Exception as e:
            last = e
    if last is not None:
        print('[err] export failed: %s -> %r' % (name, last))
        return None

    n_png = len([f for f in os.listdir(img_dir) if f.endswith('.png')])
    print('[ok] %-42s open=%.1fs export=%.1fs html=%dB imgs=%d'
          % (name, t_open, time.time() - t0 - t_open, os.path.getsize(html), n_png))
    return out_dir


def main():
    args = [a for a in sys.argv[1:]]
    out_root = 'VI块图导出'
    if '-o' in args:
        i = args.index('-o')
        out_root = args[i + 1]
        del args[i:i + 2]
    # 必须绝对路径：相对路径会被 LabVIEW 按它自己的 cwd 解析 ->
    # 报 `5618 LabVIEW: 提供的文件夹路径不存在`
    out_root = os.path.abspath(out_root)
    vis = [os.path.abspath(p) for p in args]
    if not vis:
        print(__doc__)
        return 2

    try:
        import win32com.client
    except Exception as e:
        print('[err] pywin32 unavailable:', e)
        return 3

    t0 = time.time()
    app = get_app()
    print('[lv] version %s (%.1fs)' % (app.Version, time.time() - t0))

    n_ok = 0
    for v in vis:
        if not os.path.exists(v):
            print('[err] not found:', v)
            continue
        if export(app, v, out_root):
            n_ok += 1
    print('[done] %d/%d exported -> %s' % (n_ok, len(vis), os.path.abspath(out_root)))
    return 0 if n_ok else 4


if __name__ == '__main__':
    sys.exit(main())
