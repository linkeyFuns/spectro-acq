# -*- coding: utf-8 -*-
r"""图形界面冒烟测试（真的建一次界面，但不连仪器、不启动后端、不弹窗）。

做什么：
  1. 打桩：subprocess.Popen（不拉起 32 位后端）、socket（不碰正在跑的常驻服务）、messagebox（不弹窗）
  2. 用 **无头 Tk 根窗口**（withdraw）把 App 建起来 —— 界面所有控件都真的创建一遍
  3. 走一遍运行时检查：
     - 控件树里出现的字体字号**必须只有 sp_style 允许的档位**（这是"字体大小统一"的实证）
     - 灌一个假 sample 事件，检查读数行是否按物理量更新（cps / CNTS / 单 bin 均·峰 / 窗口）
  4. 关掉窗口，返回码 0 = 通过

必须用**界面同一个解释器**跑（tkinter 只有它带）：
    C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe tools\gui_smoke_test.py
"""
import json
import inspect
import math
import os
import re
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import socket as _realsock          # noqa: E402
import tkinter as tk                # noqa: E402

import sp_style                     # noqa: E402
import sp_uitext                   # noqa: E402  说明文字唯一来源（tooltip 断言用）
import sp_icons                    # noqa: E402  图标字号/灯字形（断言用 lamp_char，
                                   # 这样字体可用与降级两种环境都能通过）

# ★ 2026-10-20：允许档位从 sp_style.FONT_SIZES 导入（唯一来源，不再抄一份）
ALLOWED_SIZE = set(sp_style.FONT_SIZES) if hasattr(sp_style, 'FONT_SIZES') \
    else {8, 9, 10, 12, 20}


class _StubSock:
    """假的常驻服务连接：假装连上，读端立刻结束（不接触真服务）"""
    def __init__(self, *a, **k):
        pass
    def settimeout(self, *a):
        pass
    def setsockopt(self, *a):
        pass
    def connect(self, *a):
        pass
    def sendall(self, *a):
        pass
    def close(self):
        pass
    def makefile(self, *a, **k):
        return iter(())             # 读线程立刻退出


def _patch_socket(mod):
    stub = types.ModuleType('socket_stub')
    for name in dir(_realsock):
        try:
            setattr(stub, name, getattr(_realsock, name))
        except Exception:
            pass
    stub.socket = _StubSock
    mod.socket = stub


TARGET_SCREEN = (1366, 768)     # 工控机分辨率 —— 按它算窗口尺寸，别按开发机


def _padx_of(widget):
    """取 pack 的 padx（可能是 int，也可能是 (左,右) 元组）。"""
    try:
        v = widget.pack_info().get('padx', 0)
    except Exception:                           # noqa: BLE001
        return 0
    s = str(v).strip().strip('()')
    try:
        if ',' in s:
            a, b = s.split(',')
            return int(float(a)) + int(float(b))
        return 2 * int(float(s))                # 单值时左右各一份
    except Exception:                           # noqa: BLE001
        return 0


def _h_children(frame):
    """只取"横排"的子控件（side=left/right）。

    ★ 关键：不能把 side='top'（默认值）的子框架算进同一行 —— 它在**下一行**。
      这个坑踩过：一开始把所有 pack 子控件都累加，把第二行框架（319 px）
      也算进第一行，于是报出"溢出 132 px"的**假警报**。
    """
    out = []
    for ch in frame.winfo_children():
        if ch.winfo_manager() != 'pack':
            continue
        try:
            if ch.pack_info().get('side', 'top') in ('left', 'right'):
                out.append(ch)
        except Exception:                       # noqa: BLE001
            pass
    return out


def find_overfull_rows(widget, default_usable, limits, out, cur=None, rows=None):
    """找出"横向一行、但自然宽度超出可用宽"的容器 —— 这类行会被容器右边缘切掉。

    判据用 winfo_reqwidth（自然宽度），不依赖窗口是否真的显示出来，
    所以无头（withdraw）状态下也能量准。

    limits: {id(容器): 该容器内部的可用宽度} —— 左右分栏后，栏内的行只能按**本栏**宽度判，
            不能按整个窗口宽度判（否则左栏溢出会被漏掉）。
    rows:   传一个 list 进来，会收集**每一行**的 (占用宽, 可用宽, 控件名) ——
            用来报告"最宽的三行还剩多少余量"，光看"通过"不够。
    """
    if cur is None:
        cur = default_usable
    cur = limits.get(id(widget), cur)

    kids = _h_children(widget)
    txts = [c for c in kids
            if c.winfo_class() in ('Tkinter.Checkbutton', 'Checkbutton', 'Button',
                                   'Tkinter.Button', 'Tkinter.Label', 'Label', 'Entry')]
    if len(txts) >= 3:                            # 至少 3 个"带文字"的控件才算一行
        w = sum(c.winfo_reqwidth() + _padx_of(c) for c in kids)
        names = []
        for c in kids:
            try:
                names.append('<输入框>' if c.winfo_class() == 'Entry' else c.cget('text'))
            except Exception:                   # noqa: BLE001
                names.append(c.winfo_class())
        if rows is not None:
            rows.append((w, cur, names))
        if w > cur:
            out.append((str(widget), w, cur, names))
    for c in widget.winfo_children():
        find_overfull_rows(c, default_usable, limits, out, cur, rows)


def walk_fonts(widget, out):
    try:
        f = widget.cget('font')
    except Exception:
        f = None                        # ttk / frame 之类没有 font
    if f:
        out.append((str(widget.winfo_class()), str(f)))
    for ch in widget.winfo_children():
        walk_fonts(ch, out)


def main():
    import sp_gui
    # 「采集任务」阶段的序号：后面的用例要操作 tab_scan / tab_tscan，
    # 而默认落在阶段①（仪器模块）⇒ 必须先切过去。
    _ACQ = [i for i, _s in enumerate(sp_gui.STAGES) if _s[0] == 'acquire'][0]

    # ---- 打桩 ----
    class _FakeProc:
        pid = 0
        def poll(self):
            return 0
        def terminate(self):
            pass
        def kill(self):
            pass
    sp_gui.subprocess.Popen = lambda *a, **k: _FakeProc()
    _patch_socket(sp_gui)
    sp_gui.messagebox = types.SimpleNamespace(
        showinfo=lambda *a, **k: None, showwarning=lambda *a, **k: None,
        showerror=lambda *a, **k: None, askokcancel=lambda *a, **k: True)
    # 文件对话框一律"取消"（返回空路径）—— 导出路径的写盘由单元测试单独覆盖，
    # 冒烟测试只保证点了按钮不会崩、不会真弹窗。
    sp_gui.filedialog = types.SimpleNamespace(
        asksaveasfilename=lambda *a, **k: '', askopenfilename=lambda *a, **k: '')

    # ★ 2026-10-10：把 sp_optics 读的「光学条件.json」沙箱到临时目录。
    #   为什么必须：真机上登记的 `hv_mode=local` 会让 Local 分支弹「登记本次实际高压」
    #   对话框 —— 测试会卡死在弹窗上；而且那属于"断言绑了这台机器当时的登记值"
    #   （与 scan_dry_run 的 sp_optics 沙箱同一条纪律：测试不许读真机状态）。
    import tempfile as _tempfile
    import sp_optics as _sp_optics
    _opt_tmp = _tempfile.mkdtemp(prefix='gui_smoke_optics_')
    _opt_real = _sp_optics.FILE
    _sp_optics.FILE = os.path.join(_opt_tmp, '光学条件.json')
    with open(_sp_optics.FILE, 'w', encoding='utf-8') as _f:
        _f.write('{"exit_slit_manual": "25", "trig_mode": "B", "hv_mode": "remote",'
                 ' "updated": "2026-10-10 00:00", "note": ""}')

    # ★ 2026-10-23 P3：CSV_DIR 也沙箱 —— App 启动时会查最新完成凭证（判断"有没有
    #   可导出数据"）。不沙箱就会读到真机历史数据，测试结果随机器变化。
    _csv_tmp = _tempfile.mkdtemp(prefix='gui_smoke_csv_')
    sp_gui.CSV_DIR = _csv_tmp

    # ★ 2026-10-20：Local 手动增压的登记已从「弹框」改成**界面控件** ——
    #   `app.var_hv_manual`（文本框）+ 「确认默认值」按钮。弹框不再存在，
    #   所以这里**不再给 simpledialog 打桩**；用例直接设 app.var_hv_manual 即可。
    #   （真机上这也是更安全的行为：值一直可见，不会填完就消失。）

    print('1) 建无头窗口 + 实例化 App …')
    root = tk.Tk()
    root.withdraw()
    app = sp_gui.App(root)
    print('   ✅ 界面控件全部创建成功（没有异常 = 没有拼错的常量/方法）')

    # ---- 运行时字测试查 ----
    print('\n2) 遍历控件树检查字体 …')
    fonts = []
    walk_fonts(root, fonts)
    used = {}
    for cls, f in fonts:
        m = re.search(r'(\d+)', f)
        size = int(m.group(1)) if m else None
        used.setdefault(size, []).append('%s=%s' % (cls, f))
    print('   控件数：%d，其中带字体的：%d' % (len(fonts), len(fonts)))
    for size in sorted(k for k in used if k is not None):
        print('     字号 %-3s ×%d   例：%s' % (size, len(used[size]), used[size][0][1]))
    bad = [s for s in used if s is not None and s not in ALLOWED_SIZE]
    if bad:
        print('   ✗ 出现越档字号：%s' % bad)
        return 1
    print('   ✅ 字号全部落在允许的 5 档 %s 内' % sorted(ALLOWED_SIZE))

    # ---- 布局宽度检查：窄屏 + 分栏后，有没有会被切掉的一行 ----
    win_w, win_h = sp_gui.calc_window_size(*TARGET_SCREEN)
    usable = win_w - 2 * sp_gui.PAD_X
    print('\n2b) 按工控机 %dx%d → 窗口 %dx%d 检查横向控件行 …'
          % (TARGET_SCREEN[0], TARGET_SCREEN[1], win_w, win_h))
    root.update_idletasks()
    pp = sp_gui.PANE_PAD
    _content_w = sp_gui.LEFT_PANE_W - sp_gui.STAGE_RAIL_W
    limits = {}
    for attr, w, _pad in (('content_area', _content_w, 2 * pp),
                          ('stage_rail', sp_gui.STAGE_RAIL_W, 0),
                          ('pane_right', sp_gui.RIGHT_PANE_W, 2 * pp)):
        f = getattr(app, attr, None)
        if f is not None:
            limits[id(f)] = w - _pad
            print('   %-12s 可用宽 %d px' % (attr, w - _pad))
    # 滚动页的内层宽度再扣滚动条 + 页内 padx（比 content_area 更窄）
    for _k, _inner in getattr(app, '_scroll_inners', {}).items():
        limits[id(_inner)] = (_content_w - 2 * pp - sp_gui.SCROLLBAR_RESERVE)
    print('   窗口整体可用宽 %d px；滚动页内层可用宽 %d px'
          % (usable, _content_w - 2 * pp - sp_gui.SCROLLBAR_RESERVE))
    over = []
    rows = []
    find_overfull_rows(root, usable, limits, over, None, rows)
    layout_ok = not over
    # 光看"通过"不够 —— 把最宽的三行连余量打出来，靠近上限时要提前预警
    if rows:
        rows.sort(key=lambda r: r[0] - r[1], reverse=True)
        print('   最宽的三行（按占上限比例）：')
        for w, lim, names in rows[:3]:
            pct = 100.0 * w / lim if lim else 0
            flag = '⚠ 接近上限' if pct >= 90 else ''
            print('     %4d / %4d px (%3.0f%%) %s  %s'
                  % (w, lim, pct, flag, names[:5]))
    if over:
        for w, need, avail, names in over:
            print('   ✗ 溢出 %d px（需要 %d，可用 %d）：%s'
                  % (need - avail, need, avail, names[:8]))
        print('   ⚠ 这类行会被容器右边缘切掉 —— 缩短标签、拆成两行，或调宽该栏')
    else:
        print('   ✅ 所有横向控件行都在各自容器的可用宽内')

    # ★ 2026-10-23：暗本底提示是**运行时动态文本** —— 静态测量只看到初始的
    #   「不扣」，看不到"扫描基线 + 定波长基线"同时存在时最长的那个说法。
    #   这里灌最长态量一次行宽（只改缓存 + 渲染一次，随后还原）。
    _sb = {'n': 802, 'lo': 200.0, 'hi': 1000.0, 'ts': '2026-10-22 23:17:16'}
    _fb = {'mean': 947.0, 'cv': 8.9, 'n': 30, 'ts': '2026-10-07 10:51:40'}
    _bg_old = (app._bg_scan, app._bg_fixed, app.var_bg.get())
    app._bg_scan, app._bg_fixed = _sb, _fb
    app.var_bg.set('scan')
    app._render_status_region()
    root.update_idletasks()
    _note_w = app.lbl_bg_note.master.winfo_reqwidth()
    _note_ok = _note_w <= _content_w - 2 * pp
    print('   %s 暗本底提示最长态行宽 %d / %d px'
          % ('✅' if _note_ok else '✗', _note_w, _content_w - 2 * pp))
    layout_ok = layout_ok and _note_ok
    app._bg_scan, app._bg_fixed = _bg_old[0], _bg_old[1]
    app.var_bg.set(_bg_old[2])
    app._render_status_region()

    # ---- 垂直高度检查：工控机 678 px 高，装不下就会被底部截掉 ----
    print('\n2c) 垂直方向能不能放下（窗口高 %d px）…' % win_h)
    need_h = root.winfo_reqheight()
    fit_h = need_h <= win_h
    print('   界面自然高度 = %d px，余量 %+d px %s'
          % (need_h, win_h - need_h, '' if fit_h else '← 放不下'))
    if fit_h:
        print('   ✅ 垂直方向放得下')
    else:
        print('   ✗ 垂直方向放不下 —— 会从底部被截掉。最高的几块：')
        for c in sorted(root.winfo_children(),
                        key=lambda x: x.winfo_reqheight(), reverse=True)[:3]:
            print('      %-12s 高 %4d px' % (c.winfo_class(), c.winfo_reqheight()))
    layout_ok = layout_ok and fit_h

    # ---- 结构检查：曲线归位 + 每页框架式分组（R2b 的三条硬约定） ----
    print('\n2d) 结构检查（曲线归位 / 阶段页签 / 每页框架式分组）…')
    struct_ok = True
    cv_h = app.curve_canvas.winfo_reqheight()
    def _stages_ok(app):
        """逐阶段切换，核对显示的页签名与 STAGES 定义一致（顺序也要对）。

        同时确认：所有页的 frame 都**已构建**（哪怕当前阶段没显示它）——
        切阶段只 pack/forget，页里填的参数必须保留，不能是空壳。
        """
        why = []
        ok = True
        for gi, (sname, _hint, pages) in enumerate(
                [(s[1], s[2], s[3]) for s in sp_gui.STAGES]):
            app._switch_stage(gi)
            shown = [app.nb.tab(t, 'text').strip() for t in app.nb.tabs()]
            want = [t for t, _a in pages]
            if shown != want:
                ok = False
                why.append('阶段「%s」页签 %s ≠ 定义 %s' % (sname, shown, want))
            for _t, attr in pages:
                f = getattr(app, attr, None)
                if f is None or not f.winfo_children():
                    ok = False
                    why.append('阶段「%s」的 %s 没构建内容' % (sname, attr))
        n_all = sum(len(s[3]) for s in sp_gui.STAGES)
        # 切到「采集任务」阶段收尾：后面的用例要操作 tab_scan / tab_tscan
        app._switch_stage(_ACQ)
        if ok:
            return True, ('页签按 %d 个阶段分布，共 %d 个页且都已构建'
                          % (len(sp_gui.STAGES), n_all))
        return False, '；'.join(why)

    _stages_res = _stages_ok(app)

    checks2 = [
        (cv_h >= sp_gui.CURVE_MIN_H - 2,
         '曲线画布最小高 = %d px（CURVE_MIN_H=%d，实际高由窗口剩余空间决定）'
         % (cv_h, sp_gui.CURVE_MIN_H)),
        (str(app.curve_box).startswith(str(app.tab_scan)),
         '曲线画在「波长扫描」页内（R2b 由左栏移入，别再挪回去）'),
        # ★ 2026-10-23：页签不再一次全显示 —— 按**现场阶段**分，切阶段换一批页签。
        #   这里逐阶段核对：切到第 i 个阶段时，当前阶段显示的页签名
        #   必须与 STAGES 定义**逐个对齐**（顺序也要对）。
        _stages_res,
        (str(getattr(app, 'tscan_box', '')).startswith(str(app.tab_tscan)),
         '时间曲线画在「时间扫描」页内（与扫描页共用绘制代码，各占各页）'),
        (getattr(app, 'tscan_canvas', None) is not None
         and getattr(app, 'tscan_canvas') is not getattr(app, 'curve_canvas'),
         '时间扫描有独立画布（不是复用扫描页那个）'),
        # ★ 2026-10-23 P2：光路监测从「单色仪与光路」拆成独立页
        (getattr(app, 'mon_box', None) is not None
         and str(app.mon_box).startswith(str(app.tab_mon)),
         '光路监测曲线画在「光路监测」独立页内（P2 拆页）'),
        (getattr(app, 'mon_canvas', None) is not None
         and getattr(app, 'mon_canvas') not in (
             getattr(app, 'curve_canvas', None),
             getattr(app, 'tscan_canvas', None)),
         '监测有独立第三画布（不与扫描 / 时间扫描共用）'),
    ]

    # ★ 2026-11-09 P1：说明页有内容；扫描「更多参数」默认收起且能展开
    _help_txt = app.txt_help.get('1.0', 'end')
    checks2.append(('快速开始' in _help_txt and '本机硬件档案' in _help_txt,
                    '「说明」页含快速开始与本机硬件档案'))
    _more0 = (app.fr_more.winfo_manager() == '')
    app.var_more.set(True)
    app._scan_more_toggled()
    root.update_idletasks()
    _more1 = (app.fr_more.winfo_manager() == 'pack')
    app.var_more.set(False)
    app._scan_more_toggled()
    root.update_idletasks()
    checks2.append((_more0 and _more1 and app.fr_more.winfo_manager() == '',
                    '「更多参数」默认收起且可展开 / 再收起'))

    # ★ 2026-11-12（fun）：备注必须常驻参数区、默认可见 —— 它是每次采集都要填的
    #   实验条件，旧版藏进「更多参数」折叠框会导致漏填。验证两点：
    #   ① 备注输入框不在 fr_more 子树里；② 默认状态下已 pack（可见）。
    def _in_frame(w, frame):
        while w is not None:
            if w is frame:
                return True
            w = w.master
        return False
    _note_entry = None
    for e in app._scan_inputs:
        # ★ tk.Entry.cget('textvariable') 返回的是变量名字符串（'PY_VARn'），
        #   与 StringVar 对象不是同一引用 —— 用 _name 比对。
        if e.cget('textvariable') == app.var_scan_note._name:
            _note_entry = e
            break
    _note_in_more = _in_frame(_note_entry, app.fr_more) if _note_entry else True
    _note_packed = (_note_entry is not None
                    and _note_entry.winfo_manager() == 'pack')
    checks2.append((_note_entry is not None and not _note_in_more and _note_packed,
                    '备注在常驻参数区、默认可见（不藏在「更多参数」折叠框）'))

    # ★ 2026-11-09 P2：阶段列说明入口能定位；工程备注默认隐藏、可显示
    app._switch_stage(0)
    app._select_page(0)                  # 连接与高压
    app._open_help_for_current()
    _jump_ok = (app._selected_page is app.tab_help)
    _dev0 = str(app.txt_help.tag_cget('dev', 'elide')).lower() in ('1', 'true')
    app.var_help_dev.set(True)
    app._toggle_help_dev()
    _dev1 = str(app.txt_help.tag_cget('dev', 'elide')).lower() in ('0', 'false')
    app.var_help_dev.set(False)
    app._toggle_help_dev()
    app._switch_stage(_ACQ)
    checks2.append((_jump_ok and _dev0 and _dev1,
                    '说明入口能定位；工程备注默认隐藏 / 可显示'))

    def _has_labelframe(w):
        for c in w.winfo_children():
            if isinstance(c, tk.LabelFrame):
                return True
            if _has_labelframe(c):
                return True
        return False

    # 每页都必须有 LabelFrame 框架分组 —— 逐阶段切一遍，否则只查得到当前阶段的页
    for _gi in range(len(sp_gui.STAGES)):
        app._switch_stage(_gi)
        for tid in app.nb.tabs():
            title = app.nb.tab(tid, 'text').strip()
            checks2.append((_has_labelframe(app.nb.nametowidget(tid)),
                            '「%s」页内有 LabelFrame 框架分组' % title))
    app._switch_stage(_ACQ)
    for good, what in checks2:
        print('   %s %s' % ('✅' if good else '✗', what))
        struct_ok &= good

    # ---- 2e) 阶段列交互：行数 / **真点击** / 切阶段不丢参数 ----
    #   ★ rc24 的教训：只查源码字符串会漏"点了到底发不发"。这里直接向
    #     阶段行的名字标签 event_generate 一个 <Button-1>，走真实绑定路径。
    print('\n2e) 阶段列交互 …')
    _rail_ok = (len(app._stage_rows) == len(sp_gui.STAGES)
                and all(getattr(app, 'lbl_stg_%s' % s[0], None) is not None
                        for s in sp_gui.STAGES))
    print('   %s 阶段列 %d 行（STAGES %d），每行都有状态灯控件'
          % ('✅' if _rail_ok else '✗', len(app._stage_rows), len(sp_gui.STAGES)))
    struct_ok &= _rail_ok
    app.var_start.set('777')
    app._switch_stage(0)
    # Tk 不会把 <Button-1> 投递给 withdraw 状态的窗口 ⇒ 这一项短暂 deiconify。
    # 只在这里这样做：要测的是**真实点击绑定**，不是直接调 _switch_stage。
    try:
        root.deiconify()
        root.geometry('%dx%d' % (win_w, win_h))
        root.update()
        # ★ 2026-10-23：Notebook 的 height=500 会**掩盖页内超高** ——
        #   根窗口自然高度合格，不代表页内容放得下（工控机 678 下实测
        #   扫描页 828 px vs 页区 541 px）。这里逐页量"自然高 vs 实际页区"。
        _tall = []
        for _gi in range(len(sp_gui.STAGES)):
            app._switch_stage(_gi)
            root.update_idletasks()
            for _tid in app.nb.tabs():
                app.nb.select(_tid)              # 未选中的页不显示，必须先选
                root.update_idletasks()
                _t = app.nb.tab(_tid, 'text').strip()
                _w = app.nb.nametowidget(_tid)
                if _w.winfo_reqheight() > _w.winfo_height() + 2:
                    _tall.append((_t, _w.winfo_reqheight(), _w.winfo_height()))
        if _tall:
            for _t, _rq, _al in _tall:
                print('   ✗ 「%s」自然高 %d > 页区 %d px（页底会被裁，'
                      '且没有滚动容器）' % (_t, _rq, _al))
            print('   ✗ 超高页 %d 个：必须压高度或套 _scroll_region' % len(_tall))
            layout_ok = False
        else:
            print('   ✅ 每页自然高度都在页区内（超高页已套滚动容器）')
        # ★ P1.5：超高页必须真的有可用滚动条，否则"放得下"只是假象
        _scroll_ok = True
        for _k in ('scan',):
            _inner = getattr(app, '_scroll_inners', {}).get(_k)
            if _inner is None:
                print('   ✗ 「%s」应有滚动容器但没有' % _k)
                _scroll_ok = False
                continue
            _cv = _inner.master
            _need = _inner.winfo_reqheight() > _cv.winfo_height() + 1
            _active = _cv.yview()[1] < 1.0
            print('   %s 「%s」滚动容器：内容 %d / 视口 %d（%s）'
                  % ('✅' if (_active or not _need) else '✗', _k,
                     _inner.winfo_reqheight(), _cv.winfo_height(),
                     u'需要滚动且已生效' if (_need and _active) else
                     (u'内容可滚动' if _active else u'无需滚动')))
            _scroll_ok = _scroll_ok and (_active or not _need)
        struct_ok = struct_ok and _scroll_ok
        app._switch_stage(0)
        root.update()
        app._stage_rows[_ACQ]['name'].event_generate('<Button-1>', when='now')
        root.update()
    finally:
        root.withdraw()
    _titles = [app.nb.tab(t, 'text').strip() for t in app.nb.tabs()]
    _click_ok = (_titles[:1] == ['波长扫描'] and app.var_start.get() == '777')
    print('   %s 点「采集任务」行真的切阶段，且扫描参数保留（%s / start=%s）'
          % ('✅' if _click_ok else '✗', _titles, app.var_start.get()))
    struct_ok &= _click_ok
    app.var_start.set('600')

    # ---- 2f) 阶段灯：未连 / 已连 / 断开 / 有数据 ----
    print()
    print('2f) 阶段灯（连接 + 数据可用性）…')
    import sp_uistate as _us2
    _l0 = (app._link_on, app._link_note, app._active_stage_key,
           dict(app._data_avail))
    _s2f = [True]

    def _chk2f(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s2f[0] = _s2f[0] and bool(good)

    try:
        # ① 还没连过：仪器灯 ○ 灰（不能写"未连接"）
        app._set_link_state(None)
        app._stage_region_state = {}
        app._render_stage_region()
        _l = app._stage_region_state
        _chk2f(_l.get('lbl_stg_instruments') == (sp_icons.lamp_char('idle', '○'), _us2.C_IDLE, None),
               '未连过 ⇒ 仪器灯 ○ 灰（不写"未连接"）')
        # ② 已连接：仪器灯 ● 绿
        app._stat_sr430 = True
        app._stat_sham = True
        app._stat_sham_err = ''
        app._set_link_state(True)
        app._render_stage_region()
        _l = app._stage_region_state
        _chk2f(_l.get('lbl_stg_instruments') == (sp_icons.lamp_char('ok', '●'), _us2.C_OK, None),
               'SR430 + 单色仪都连上 ⇒ 仪器灯 ● 绿')
        # ③ 断开：仪器灯 ● 红
        app._set_link_state(False, 'socket EOF')
        app._render_stage_region()
        _l = app._stage_region_state
        _chk2f(_l.get('lbl_stg_instruments') == (sp_icons.lamp_char('bad', '●'), _us2.C_BAD, None),
               '服务断开 ⇒ 仪器灯 ● 红')
        # ④ 有数据：导出灯照实绿（导出是本地操作，不依赖服务）
        app._data_avail['scan'] = True
        app._active_stage_key = 'export'
        app._render_stage_region()
        _l = app._stage_region_state
        _chk2f(_l.get('lbl_stg_export') == (sp_icons.lamp_char('ok', '●'), _us2.C_OK, None)
               and u'可导出' in (_l.get('lbl_stage_detail') or (u'',))[0],
               '有扫描数据 ⇒ 导出灯 ● 绿，明细写"可导出"')
        _chk2f(_l.get('lbl_stg_instruments') == (sp_icons.lamp_char('bad', '●'), _us2.C_BAD, None),
               '服务断开时仪器灯仍红（不被数据灯带绿）')
        # ⑤ 幂等：同一快照再渲染 0 次 configure
        _writes = []
        _old_cfg = app.lbl_stg_export.config
        app.lbl_stg_export.config = lambda *a, **k: _writes.append(1)
        try:
            app._render_stage_region()
        finally:
            app.lbl_stg_export.config = _old_cfg
        _chk2f(not _writes, '阶段灯幂等：同一快照再渲染 0 次 configure')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 阶段灯检查异常：%s' % _e)
        _s2f[0] = False
    finally:
        app._link_on, app._link_note = _l0[0], _l0[1]
        app._active_stage_key = _l0[2]
        app._data_avail.clear()
        app._data_avail.update(_l0[3])
        app._stage_region_state = {}
        app._render_stage_region()
    struct_ok = struct_ok and _s2f[0]

    # ---- 采集模式页：登记值(② reg) 与 后果说明(⑥ note) 必须是分开的两行 ----
    #  ★ 2026-10-09（第五批）：这两件东西原来挤在同一个 Label 里（一种字色装两种来源），
    #    后人很容易"图省事"再合回去 —— 所以在这里钉死：
    #    登记行必须有「登记：」前缀且带登记时间；后果行不得混进登记值。
    #  ⚠ 只调只读的 sp_optics.load()（经 _sync_hv_mode 内部），且 save=False 绝不写盘。
    try:
        app.var_trig.set('B')
        app.var_hvmode.set('local')
        app._sync_hv_mode(save=False)
        _reg = app.lbl_mode_reg.cget('text')
        _note = app.lbl_mode_note.cget('text')
        for good, what in (
                (_reg.startswith('登记：') and '触发 = ' in _reg and '增压 = ' in _reg,
                 '采集模式页登记行走 ② reg（带「登记：」前缀）｜实际 %r' % _reg),
                ('登记于' in _reg,
                 '登记行显示登记时间（来自 光学条件.json）｜实际 %r' % _reg),
                # ★ 2026-10-09 补：原来这里只查"增压 = "在不在，不查**显示的是哪个**。
                #   而改之前 _sync_hv_mode 是拿**盘上的值**拼文本的（sp_optics.*_mode_text()），
                #   不是拿界面刚选的 h ⇒ 界面选了 Local、登记行却显示盘上的值。
                #   这条断言钉死"显示跟着选择走"，否则上面那条永远绿、却什么也没测到。
                ('Local' in _reg and '模式 B' in _reg,
                 '登记行显示的是**当前选中**的 B + Local（不是盘上的旧值）｜实际 %r' % _reg),
                (bool(_note.strip()) and '登记：' not in _note,
                 '采集模式页后果行是独立的 ⑥ note（不混登记值）｜实际 %r' % _note)):
            print('   %s %s' % ('✅' if good else '✗', what))
            struct_ok &= good
    except Exception as e:                            # noqa: BLE001
        print('   ✗ 采集模式页 reg/note 拆分检查失败：%s' % e)
        struct_ok = False
    finally:
        try:
            app.var_trig.set('B')                     # 还原默认，免得影响后面的用例
            app.var_hvmode.set('remote')
            app._sync_hv_mode(save=False)
        except Exception:                             # noqa: BLE001
            pass

    # ---- 读数行与面板对表行 ----
    print('\n3) 灌一个假 sample 事件，检查读数行与面板对表行 …')
    # ★ 2026-10-20：sample 现在必须带 `bwth`（真实档位）—— 界面按它算采集窗。
    #   以前界面把窗口焊死在 BWTH=16 档，默认档 14 时会**错 4 倍**。
    ev = {'t': 'sample', 'elapsed': 1.0, 'cps': 21000, 'total': 28200,
          'peak_bin': 31, 'peak_bin_idx': 47, 'bwth': 16}
    app._handle(ev)
    print('   大数字：%s' % app.lbl_cps.cget('text'))
    print('   副行　：%s' % app.lbl_sub.cget('text'))
    print('   对表行：%s' % app.var_panel.get().strip('　｜ '))
    print('   采集窗：%.5f s（BWTH=%d）' % (app.rec_window, app.cur_bwth))
    checks = [('21000' in app.lbl_cps.cget('text'), 'cps 大数字正确'),
              (u'峰值 21000' in app.lbl_sub.cget('text'), '副行显示峰值（大数字=本轮峰值）'),
              ('峰值 bin #47' in app.var_panel.get(), '峰值 bin 号显示出来了（可对面板）'),
              (abs(app.rec_window - 1.34218) < 1e-4,
               'BWTH=16 → 采集窗 1.34218 s')]
    ok = layout_ok and struct_ok
    for good, what in checks:
        print('   %s %s' % ('✅' if good else '✗', what))
        ok &= good
    # ★ 2026-10-20：再灌一个默认档（14）的 sample，证明窗口跟着**事件里的档位**变
    #   （以前是常量，永远显示 1.342 s —— 与默认档差 4 倍，还会被抄进实验记录）。
    #   ★ 2026-10-24（T6）：物理量小字行已从顶栏删除，回归点移到 app.rec_window
    #   （窗口仍按事件档位算，只是不再常驻顶栏）。
    app._handle({'t': 'sample', 'elapsed': 1.0, 'cps': 21000, 'total': 28200,
                 'peak_bin': 31, 'peak_bin_idx': 47, 'bwth': 14})
    for good, what in [(abs(app.rec_window - 0.33554) < 1e-4,
                        'BWTH=14 时窗口按真实档位算（0.336 s）'),
                       (app.cur_bwth == 14, '当前档位记为 14')]:
        print('   %s %s' % ('✅' if good else '✗', what))
        ok &= good

    # 仪器状态行：灌一个假 sr430cfg，检查 SCAN/LOCL/ERRS/光标 都对上了
    app._handle({'t': 'sr430cfg',
                 'vals': {'BWTH': '16', 'AUX1': '0.0', 'AUX2': '0.0',
                          'SCAN': '3', 'LOCL': '1', 'ERRS': '0', 'MCSS': '0',
                          'STB': '1', 'CURW': '47'},
                 'hv': -1000.0, 'aux2_max': 9.05, 'hv_scale': 138.1,
                 'cursor_cnts': 28, 'peak_bin': 31, 'peak_bin_idx': 47})
    dev, pan = app.var_dev.get(), app.var_panel.get()
    print('   状态行：%s' % dev)
    print('   对表行：%s' % pan.strip('　｜ '))
    for good, what in [('已累加 3 条' in dev, 'SCAN? 已累加记录数'),
                       ('远程' in dev, 'LOCL? 本地/远程'),
                       ('无错误' in dev, 'ERRS? 错误状态'),
                       ('bin #47 = 28 cnts' in pan, '光标 bin 的 cnts（= 面板 Y 值）')]:
        print('   %s %s' % ('✅' if good else '✗', what))
        ok &= good

    # 换算自洽：CNTS ≈ cps × 窗口
    expect = 21000 * (1024 * 1.31072 / 1000.0)
    print('   自洽性：cps×窗口 = %.0f，实际 CNTS = 28200（差 %+.1f%%）'
          % (expect, (28200 - expect) / expect * 100))

    # ---- 监测态：采样间隔（采样率）----
    print('\n3b) 进入监测态，灌 3 个带时间计数的采样，检查采样率 …')
    app.monitoring = True
    app.peak, app.samples, app.last_elapsed, app.intervals = 0.0, [], None, []
    seq = [(3.4, 1000, 1370), (6.7, 1100, 1507), (10.1, 1200, 1645)]
    for el, cps, tot in seq:
        app._handle({'t': 'sample', 'elapsed': el, 'cps': cps, 'total': tot,
                     'peak_bin': 3, 'peak_bin_idx': 5, 'bwth': 16})
    sub = app.lbl_sub.cget('text')
    print('   副行　：%s' % sub)
    # ★ 2026-10-24（T6）：副行删了"用时/采样 N 点"（底部进度条早有），
    #   保留"间隔/采样率"——采集节奏判据，别处没有。
    for good, what in [(u'峰值 1200' in sub, '峰值随采样刷新'),
                       ('间隔' in sub and 's' in sub, '采样间隔'),
                       ('点/s' in sub, '采样率')]:
        print('   %s %s' % ('✅' if good else '✗', what))
        ok &= good
    app.monitoring = False

    # ---- 事件处理全走一遍（防止某个分支引用了不存在的方法/变量）----
    print('\n4) 把所有后端事件都灌一遍（每个分支都真的走一次）…')
    events = [
        {'t': 'ready'},
        {'t': 'log', 'msg': '测试日志'},
        {'t': 'issue', 'msg': '测试告警'},
        {'t': 'field', 'name': '光栅', 'value': '1', 'ok': True},
        {'t': 'field', 'name': '出口摆镜', 'value': '位置 2', 'ok': False},
        {'t': 'summary', 'ok': False, 'n': 1},
        {'t': 'progress', 'what': 'darkbase', 'done': 1, 'total': 30, 'text': 'x'},
        {'t': 'sr430cfg', 'vals': {'BWTH': '16', 'AUX1': '0.0', 'AUX2': '0.0'},
         'hv': -1000.0, 'aux2_max': 9.05, 'hv_scale': 138.1},
        {'t': 'sample', 'elapsed': 2.0, 'cps': 900, 'total': 1200, 'peak_bin': 3},
        {'t': 'baseline', 'mean': 18.0, 'std': 7.0, 'cv': 40.0, 'n': 3, 'file': 'x.csv'},
        {'t': 'wlcal', 'nominal': 253.65, 'peak_nm': 253.70, 'peak_cps': 100,
         'bg': 10, 'delta': 0.05, 'trusted': True, 'file': 'x.csv'},
        {'t': 'status', 'sr430': True, 'sham': False, 'hv': -1000.0,
         'sham_err': 'timeout'},
        # R4 新增两个分支：扫描逐点心跳（结构化 + 只有 msg 的老格式都要能走）
        {'t': 'tick', 'i': 1, 'n': 5, 'nm': 600.0, 'cps': 1200.0, 'cps_net': 1180.0,
         'msg': '1/5  600.00 nm  1180 cps'},
        {'t': 'tick', 'msg': '2/5  601.00 nm  1234 cps'},
        {'t': 'scan_done', 'file': 'x.csv', 'points': 5, 'fail': 0, 'skip': 0,
         'elapsed_s': 12.4, 'peak_nm': 601.0, 'peak_cps': 1234.0, 'bg': 20.0,
         'bins_file': None},
        {'t': 'done', 'cmd': 'quit'},
    ]
    for ev in events:
        try:
            app._handle(dict(ev))
            print('   ✅ %s' % ev['t'])
        except Exception as e:                      # noqa: BLE001
            print('   ✗ %s → %r' % (ev['t'], e))
            ok = False

    # ★ rc45（P1-01）：业务 summary（kind='business'，没有 n 字段）不得按自检
    #   口径处理（旧实现失败分支 ev['n'] → KeyError），质量标记要提示需复核。
    _n_rc45 = len(app.log_lines)
    _old_act_rc45 = app._health_active
    try:
        app._health_active = None
        app._handle({'t': 'summary', 'ok': False, 'why': 'hv_guard_rejected',
                     'kind': 'business'})
        app._handle({'t': 'summary', 'ok': True, 'why': 'scan_complete',
                     'kind': 'business',
                     'quality_flags': {'quality_ok': False, 'all_saturated': True,
                                       'saturated_n': 3}})
    finally:
        app._health_active = _old_act_rc45
    _txt_rc45 = u' | '.join(m for _ts, _lv, m in app.log_lines[_n_rc45:])
    _biz_ok = (u'自检' not in _txt_rc45 and u'需复核' in _txt_rc45
               and u'全部测量点饱和' in _txt_rc45)
    print('   %s rc45 业务 summary 不按自检口径处理、质量标记有提示（%s）'
          % ('✅' if _biz_ok else '✗', _txt_rc45[:90]))
    ok = ok and _biz_ok

    # ★ rc45（P1-01）：重连后按后端快照恢复任务态（不是把界面清零去猜）
    _old_scan_rc45 = app.scan_active
    try:
        app.scan_active = False
        app._handle({'t': 'task_snapshot', 'task_id': 7, 'cmd': 'scan:start=400',
                     'state': 'running', 'task_running': True, 'paused': False,
                     'monitoring': False, 'pending': 0})
        _snap_on = bool(app.scan_active)
        app._handle({'t': 'task_snapshot', 'task_id': None, 'cmd': None,
                     'state': 'idle', 'task_running': False, 'paused': False,
                     'monitoring': False, 'pending': 0})
        _snap_off = not app.scan_active
    finally:
        app.scan_active = _old_scan_rc45
        try:
            app._scan_busy(False)
        except Exception:                          # noqa: BLE001
            pass
    _snap_ok = _snap_on and _snap_off
    print('   %s rc45 task_snapshot 重连恢复：在跑→界面恢复在跑 / 空闲→复位'
          % ('✅' if _snap_ok else '✗'))
    ok = ok and _snap_ok
    # ★ rc46：质量字段键名统一（后端发 partial_nrec_n；旧 GUI 读了 partial_nrec）
    _n_rc46 = len(app.log_lines)
    app._handle({'t': 'summary', 'ok': True, 'why': 'scan_complete',
                 'kind': 'business',
                 'quality_flags': {'quality_ok': False, 'partial_nrec_n': 2}})
    _txt_rc46 = u' | '.join(m for _ts, _lv, m in app.log_lines[_n_rc46:])
    _part_ok = u'累计不足 2 点' in _txt_rc46
    print('   %s rc46 质量字段 partial_nrec_n 统一（%s）'
          % ('✅' if _part_ok else '✗', _txt_rc46[:80]))
    ok = ok and _part_ok

    # ★ rc46：pause 携带目标 task_id；快照恢复实际进度 / 数据文件 / 辅助任务
    _old_scan_rc46 = app.scan_active
    _old_paused_rc46 = app.scan_paused
    _old_send_rc46 = app.send
    _old_tid_rc46 = app._active_task_id
    try:
        app.scan_active = True
        app._scan_busy(True)
        app.scan_paused = False
        app._active_task_id = None
        app._ev_task_state({'t': 'task_state', 'task_id': 9,
                            'cmd': 'scan:start=400', 'req_id': None,
                            'state': 'accepted'})
        _cap46 = []
        app.send = _cap46.append
        app._apply_task_controls()
        app.btn_task_pause.invoke()
        _ctl_ok = _cap46 == ['pause:9'] and app.scan_paused
        app.scan_paused = False
        app._handle({'t': 'task_snapshot', 'task_id': 12,
                     'cmd': 'scan:start=400,stop=410',
                     'state': 'running', 'task_running': True, 'paused': False,
                     'monitoring': False, 'pending': 0,
                     'progress': {'t': 'tick', 'i': 3, 'n': 10, 'nm': 500.0},
                     'data_file': r'C:\data\spectrum_test.csv'})
        _st_txt = app.var_scan_state.get()
        _snap_prog_ok = (app.scan_active and u'3/10' in _st_txt
                         and u'spectrum_test.csv' in _st_txt
                         and app._active_task_id == 12)
        app._handle({'t': 'task_snapshot', 'task_id': None, 'cmd': None,
                     'state': 'idle', 'task_running': False, 'paused': False,
                     'monitoring': False, 'pending': 0})
        app._handle({'t': 'task_snapshot', 'task_id': 13,
                     'cmd': 'wlcal:253.65,2.0,0.1', 'state': 'running',
                     'task_running': True, 'paused': False, 'monitoring': False,
                     'pending': 0})
        _aux_ok = app.aux_task == u'波长标定'
        app._handle({'t': 'task_snapshot', 'task_id': None, 'cmd': None,
                     'state': 'idle', 'task_running': False, 'paused': False,
                     'monitoring': False, 'pending': 0})
        _aux_clr_ok = app.aux_task is None
    finally:
        app.send = _old_send_rc46
        app.scan_active = _old_scan_rc46
        app.scan_paused = _old_paused_rc46
        app._active_task_id = _old_tid_rc46
        try:
            app._scan_busy(False)
        except Exception:                      # noqa: BLE001
            pass
    _rc46_ctl_ok = _ctl_ok and _snap_prog_ok and _aux_ok and _aux_clr_ok
    print('   %s rc46 pause 带 task_id / 快照恢复进度+文件+辅助任务'
          '（ctl=%s prog=%s aux=%s clr=%s）'
          % ('✅' if _rc46_ctl_ok else '✗', _ctl_ok, _snap_prog_ok,
             _aux_ok, _aux_clr_ok))
    ok = ok and _rc46_ctl_ok

    # ★ rc54：底栏进度只报「短任务名 n/N」—— 完整 nm/cps 在状态行/顶栏，
    #   单行 1280 宽放不下两段长文本（长进度文本会把状态行挤出屏幕）。
    app._ev_progress({'what': 'scan', 'done': 26, 'total': 51,
                      'text': '500.00 nm  1234 cps（扣本底 1200）'})
    _prog = app.lbl_prog.cget('text')
    _prog_ok = (_prog.startswith(u'扫描 26/51 · 用 ')
                and u'剩 ~' in _prog and 'nm' not in _prog and 'cps' not in _prog)
    print('   %s 底栏进度压缩为「%s」（不带 nm/cps 长文本）'
          % ('✅' if _prog_ok else '✗', _prog))
    ok = ok and _prog_ok
    # 状态行优先占宽：状态 right、进度 left ⇒ 空间不足时裁进度，不裁状态
    _pack_ok = (str(app.lbl_bottom_state.pack_info().get('side')) == 'right'
                and str(app.lbl_prog.pack_info().get('side')) == 'left')
    print('   %s 底栏状态行优先占宽（status=%s / progress=%s）'
          % ('✅' if _pack_ok else '✗',
             app.lbl_bottom_state.pack_info().get('side'),
             app.lbl_prog.pack_info().get('side')))
    ok = ok and _pack_ok

    # ★ rc55：已用 / 剩余 / 暂停 / 速率外推 / 复位
    app._prog_start('scan', 100.0)
    app._prog_t0 -= 40.0                      # 模拟已跑 40 s
    app._prog_update('scan', 40, 100)
    _t = app.lbl_prog.cget('text')
    _t_ok = (u'扫描 40/100' in _t and u'用 0:40' in _t and u'剩 ~1:00' in _t)
    print('   %s 估算基准：已跑 40 s → 「%s」' % ('✅' if _t_ok else '✗', _t))
    ok = ok and _t_ok

    app._prog_pause()
    # 模拟"墙钟又走了 10 s，但这 10 s 全在暂停里"：起点与暂停起点一起后退
    app._prog_t0 -= 10.0
    app._prog_pause_t0 -= 10.0
    app._prog_render()
    _t = app.lbl_prog.cget('text')
    _p_ok = (u'用 0:40' in _t and u'剩 ~' not in _t and u'已暂停' not in _t)
    print('   %s 暂停不计入已用、且不给剩余：「%s」' % ('✅' if _p_ok else '✗', _t))
    ok = ok and _p_ok
    app._prog_resume()
    _t = app.lbl_prog.cget('text')
    _r_ok = (u'用 0:40' in _t and u'剩 ~1:00' in _t)
    print('   %s 继续后恢复剩余、已用不跳：「%s」' % ('✅' if _r_ok else '✗', _t))
    ok = ok and _r_ok

    app._prog_start('darkbase', 0.0)          # 辅助任务：没有启动估算
    app._prog_t0 -= 20.0
    app._prog_update('darkbase', 10, 30)
    _t = app.lbl_prog.cget('text')
    _x_ok = (u'定基线 10/30' in _t and u'用 0:20' in _t and u'剩 ~0:40' in _t)
    print('   %s 无估算时按速率外推：「%s」' % ('✅' if _x_ok else '✗', _t))
    ok = ok and _x_ok

    # ★ rc57：只按时长的时间扫描 total=0（后端合法值）——
    #   不能 max(1,total) 变成「10/1」；进度条按已用/估算总时长走。
    app._prog_start('tscan', 60.0)
    app._prog_t0 -= 30.0
    app._ev_progress({'what': 'tscan', 'done': 10, 'total': 0, 'text': 'x'})
    _t = app.lbl_prog.cget('text')
    _d_ok = (u'时扫 10 点' in _t and u'10/1' not in _t
             and app._bar_max == 60 and 29 <= app._bar_val <= 31)
    print('   %s 时长模式 total=0 不显示 N/1（「%s」，条 %d/%d）'
          % ('✅' if _d_ok else '✗', _t, app._bar_val, app._bar_max))
    ok = ok and _d_ok
    app._prog_reset()

    # ★ rc57：后端早退（没有 *_done 事件）的 cmd_end 必须停表
    app.scan_active = True
    app._prog_start('scan', 100.0)
    app._on_cmd_end('scan')
    _ce_ok = (app.scan_active is False and app._prog_t0 is None
              and app.lbl_prog.cget('text') == '')
    print('   %s 扫描早退 cmd_end → 状态复位且停表' %
          ('✅' if _ce_ok else '✗'))
    ok = ok and _ce_ok
    app.tscan_active = True
    app._prog_start('tscan', 60.0)
    app._on_cmd_end('tscan')
    _te_ok = (app.tscan_active is False and app._prog_t0 is None
              and app.lbl_prog.cget('text') == '')
    print('   %s 时间扫描早退 cmd_end → 状态复位且停表' %
          ('✅' if _te_ok else '✗'))
    ok = ok and _te_ok

    _c_ok = (sp_gui._fmt_clock(0) == '0:00'
             and sp_gui._fmt_clock(65) == '1:05'
             and sp_gui._fmt_clock(3661) == '1:01:01')
    print('   %s 时钟格式紧凑（0:00 / 1:05 / 1:01:01）' % ('✅' if _c_ok else '✗'))
    ok = ok and _c_ok

    app._prog_reset()
    _z_ok = (app._prog_t0 is None and app.lbl_prog.cget('text') == '')
    print('   %s 复位后停止计时并清空进度文字' % ('✅' if _z_ok else '✗'))
    ok = ok and _z_ok

    # ★ rc56：自绘进度条（数据蓝填充 / 浅灰槽；空闲槽退回底色）
    _bar_ok = isinstance(app.pbar, tk.Canvas)
    app._prog_start('scan', 10.0)
    _bar_ok = _bar_ok and str(app.pbar.cget('bg')) == sp_style.C_LINE
    app._prog_bar_set(3, 4)
    _bar_ok = _bar_ok and app._bar_val == 3 and app._bar_max == 4
    app._prog_reset()
    _bar_ok = (_bar_ok and str(app.pbar.cget('bg')) == sp_style.C_BG
               and app._bar_val == 0)
    print('   %s 自绘进度条：有任务是浅灰槽、空闲退回底色' %
          ('✅' if _bar_ok else '✗'))
    ok = ok and _bar_ok

    # ---- 4b) tick 必须更新顶部 cps（R4 曾漏掉：扫描时曲线在动、顶部 cps 却停在 0）----
    app.peak = 0.0
    app._handle({'t': 'tick', 'i': 3, 'n': 5, 'nm': 603.0, 'cps': 4567.0,
                 'cps_net': 4500.0, 'msg': '3/5  603.00 nm  4500 cps'})
    _tick_cps = '4567' in app.lbl_cps.cget('text')
    print('   %s tick 会更新顶部 cps（当前显示：%s）'
          % ('✅' if _tick_cps else '✗', app.lbl_cps.cget('text')))
    ok = ok and _tick_cps
    # ★ rc55：正常扫描不再复述 当前点/波长/cps（顶栏与底栏进度已有）
    _short_ok = (app.var_scan_state.get() == u'扫描中')
    print('   %s 正常扫描状态行从简（%s）'
          % ('✅' if _short_ok else '✗', app.var_scan_state.get()))
    ok = ok and _short_ok
    app._prog_reset()

    # ---- 5) 扫描链路（R4）：参数校验 / 耗时估算 / 曲线 / 导出 / 常量同源 ----
    print('\n5) 扫描链路（R4）：参数校验 / 估算 / 曲线 / 导出 / 常量同源 …')
    scan_ok = True

    def chk(good, what):
        nonlocal scan_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        scan_ok &= good

    # 5a 参数校验：★ 每条用例都从**合法基线**出发、只破坏一项 ——
    #    否则前一条留下的坏值会先被别的规则拦下，断言就白测了（踩过）。
    def _set(start, stop, step, nrec, bwth):
        app.var_start.set(start)
        app.var_stop.set(stop)
        app.var_step.set(step)
        app.var_nrec.set(nrec)
        app.var_bwth.set(bwth)

    _set('600', '700', '2', '1', '14')
    p, err = app._scan_params()
    chk(err is None and p and p['n'] == 51,
        '合法基线：600→700 / 2 nm 算出 51 点（实际 %s，err=%s）' % (p and p['n'], err))
    _set('700', '600', '2', '1', '14')
    _p, e = app._scan_params()
    chk(e is not None and '终止' in e, '起止反向被拒（%s）' % e)
    _set('600', '700', '0', '1', '14')
    _p, e = app._scan_params()
    chk(e is not None and '步长' in e, '步长 0 被拒（除零防护，%s）' % e)
    _set('600', '700', '2', '0', '14')
    _p, e = app._scan_params()
    chk(e is not None and 'nrec' in e, 'nrec=0 被拒（%s）' % e)
    _set('600', '700', '2', '1', '99')
    _p, e = app._scan_params()
    chk(e is not None and 'BWTH' in e, 'BWTH 超范围被拒（%s）' % e)
    _set('600', '700', 'abc', '1', '14')
    _p, e = app._scan_params()
    chk(e is not None and '数字' in e, '非数字被拒（%s）' % e)
    _set('600', '700', '2', '1', '14')          # 恢复基线给后面的用例用

    # 5b 耗时估算：BWTH=14 / nrec=1 必须复现实测的 1.66 s/点
    #    ★ 2026-10-20：后端 settle 按位移量缩放 + 门控/收尾缩短后的实测值
    #      （旧口径是 2.48 s/点；同一台机同一组波长实测 1.66）
    per = app._scan_estimate(1, 1, 14)
    chk(abs(per - 1.66) < 0.05, 'nrec=1 / BWTH=14 估算 %.3f s/点（实测 1.66）' % per)
    chk(app._scan_estimate(1, 2, 14) > per, 'nrec 加倍 → 估算变慢')
    chk(app._scan_estimate(1, 1, 16) > per, 'BWTH 16（窗口更长）→ 估算变慢')
    chk(app._scan_estimate(1, 1, -1) == per, 'BWTH=-1（自动）按默认档估')
    app._scan_refresh_estimate()
    chk('51' in app.lbl_scan_est.cget('text'),
        '参数行显示点数与耗时：%s' % app.lbl_scan_est.cget('text'))

    # 5c 曲线：点数 / 覆盖 / 逆序 / 悬停
    app._curve_reset(600.0, 700.0)
    for k in range(20):
        app._curve_add(600.0 + k, 1000.0 + k * 50)
    app._curve_redraw('scan')          # ★ P2 限频后：测试里显式补一帧
    chk(len(app.scan_state.pts) == 20, '曲线累计 %d 点' % len(app.scan_state.pts))
    chk(app.scan_state.rendered == 20, '重画标记同步（%d）' % app.scan_state.rendered)
    app._curve_add(619.0, 55555.0)
    chk(len(app.scan_state.pts) == 20 and app.scan_state.pts[-1][1] == 55555.0,
        '同波长重复上报 → 覆盖（%d 点，末值 %.0f）'
        % (len(app.scan_state.pts), app.scan_state.pts[-1][1]))
    app._curve_add(500.0, 1.0)
    chk(len(app.scan_state.pts) == 20, '逆序点被忽略（仍 %d 点）' % len(app.scan_state.pts))

    # 5c-2 步长小 → 点密集：只高亮当前点，不逐点画圆（fun 2026-10-13）
    def _ovals():
        return [i for i in app.curve_canvas.find_all()
                if app.curve_canvas.type(i) == 'oval']
    app._curve_reset(600.0, 700.0)
    app.scan_state.pts = [(600.0 + k * 0.05, (k % 7 - 3) * 100.0)   # 含负值：扣本底可能为负
                    for k in range(2000)]
    app._curve_redraw('scan')
    _ov = _ovals()
    # rc49：亮峰自动标注会在峰顶加 r=2 的小圆点；这里只数 r=3 的
    # "当前点 + 峰值圈"（bbox 宽 ≥5 px），避免把亮峰标记算进来。
    _ov_big = [i for i in _ov
               if (app.curve_canvas.coords(i)[2] - app.curve_canvas.coords(i)[0]) >= 5]
    chk(len(_ov_big) == 2,
        '密集(2000 点)只画 2 个大圆：当前点 + 峰值圈（实际 %d）' % len(_ov_big))
    _cur = [i for i in _ov_big
            if app.curve_canvas.itemcget(i, 'fill') == sp_gui.C_TEXT]
    chk(len(_cur) == 1, '当前点用深色实心圆高亮（实际 %d）' % len(_cur))
    _neg = [app.curve_canvas.itemcget(i, 'text')
            for i in app.curve_canvas.find_all()
            if app.curve_canvas.type(i) == 'text'
            and app.curve_canvas.itemcget(i, 'text').startswith('-')]
    chk(bool(_neg), '负值上屏：出现负 y 刻度（%s）' % (_neg[:3],))
    app._curve_reset(600.0, 700.0)                  # 恢复稀疏场景给后续 SVG 用例
    for k in range(20):
        app._curve_add(600.0 + k, 1000.0 + k * 50)

    # 5c-3 对比上次（rc13 · P0-D）：只画参照，不参与判峰/峰表/导出
    import tempfile as _tf
    _cd = _tf.mkdtemp(prefix='gui_cmp_')
    _cur = os.path.join(_cd, 'spectrum_current.csv')
    _old = os.path.join(_cd, 'spectrum_older.csv')
    with open(_cur, 'w', encoding='utf-8') as _f:
        _f.write('wavelength_nm,cps,cps_bg_sub,total_counts\n'
                 '600.0000,1000.0,900.0,300\n')
    with open(_old, 'w', encoding='utf-8') as _f:
        _f.write('# 旧扫描\nwavelength_nm,cps,cps_bg_sub,total_counts\n')
        for _k in range(20):
            _f.write('%.4f,%.1f,%.1f,%d\n' % (600 + _k, 800 + _k, 750 + _k, 250))
    app.scan_state.file = _cur
    app._curve_redraw('scan')     # ★ 先画一帧再取基准：_curve_add 有限频，不重画
    _n0 = len(app.curve_canvas.find_all())
    _p0 = len(app.scan_state.pts)
    app.var_cmp.set(True)
    app._cmp_toggle()
    _n1 = len(app.curve_canvas.find_all())
    chk(len(app._cmp.get('pts') or []) == 20,
        '对比上次读到 20 点（%d）' % len(app._cmp.get('pts') or []))
    chk(_n1 > _n0, '参照线让画布元素增加（%d → %d）' % (_n0, _n1))
    chk(len(app.scan_state.pts) == _p0,
        '参照线不改本次数据（仍 %d 点）' % len(app.scan_state.pts))
    app.var_cmp.set(False)
    app._cmp_toggle()
    chk(len(app.curve_canvas.find_all()) == _n0,
        '关掉后元素数复原（%d）' % len(app.curve_canvas.find_all()))
    chk(not app._cmp.get('pts'), '关掉后参照数据清空')
    # 坏文件（只有表头、不够 2 点）→ 提示 + 自动取消，不崩
    _bad = os.path.join(_cd, 'spectrum_bad.csv')
    with open(_bad, 'w', encoding='utf-8') as _f:
        _f.write('wavelength_nm,cps,cps_bg_sub\n')
    os.remove(_old)
    app.scan_state.file = _cur
    app.var_cmp.set(True)
    app._cmp_toggle()
    chk(not app.var_cmp.get() and not app._cmp.get('pts'),
        '坏文件：自动取消勾选、不崩')

    class _Ev:
        x, y = 300, 150
    try:
        app._curve_motion(_Ev())
        app._curve_hover_off()
        chk(True, '鼠标悬停取最近点不报错')
    except Exception as e:                      # noqa: BLE001
        chk(False, '悬停报错：%r' % e)

    # 5d SVG 导出：合法且含折线与峰值
    svg = app._curve_plot_svg(900, 420)
    chk(svg.startswith('<svg') and svg.rstrip().endswith('</svg>'), 'SVG 首尾标签完整')
    chk('<polyline' in svg and '峰' in svg, 'SVG 含折线与峰值标注')
    chk(svg.count('<text') >= 8, 'SVG 含坐标轴刻度文字（%d 处）' % svg.count('<text'))
    # 真写盘 + 用 XML 解析器验一遍（临时目录，不污染工作区）——
    # 只看字符串前缀不够，标签不闭合照样"看着像 SVG"。
    import tempfile
    import xml.etree.ElementTree as _ET
    with tempfile.TemporaryDirectory() as td:
        fp = os.path.join(td, 'curve.svg')
        with open(fp, 'w', encoding='utf-8') as f:
            f.write(svg)
        try:
            rt = _ET.parse(fp).getroot()
            chk(rt.tag.endswith('svg'), '导出 SVG 可被 XML 解析（根标签 %s）' % rt.tag)
            chk(len(list(rt)) > 20, 'SVG 元素数 %d（网格+刻度+折线都在）' % len(list(rt)))
        except Exception as e:                  # noqa: BLE001
            chk(False, 'SVG 解析失败：%r' % e)

    # 5e 摘要文本：口径说明与数据来源必须齐全
    app.scan_state.file = 'x.csv'
    txt = app._summary_text({'points': 51, 'fail': 0, 'skip': 0, 'elapsed_s': 126.5,
                             'peak_nm': 660.0, 'peak_cps': 16901.0, 'bg': 18.0})
    for kw in ('扫描参数', '结果', '口径说明', '模式 B', '数据文件'):
        chk(kw in txt, '摘要含「%s」' % kw)

    # ★ rc69：nrec 请求 3 / 实际 1 → 摘要必须点名，不能只写 nrec=3
    _base69 = {'points': 2, 'fail': 0, 'skip': 0, 'elapsed_s': 1.0,
               'peak_nm': 401.0, 'peak_cps': 100.0, 'bg': 0.0,
               'start': 400.0, 'stop': 402.0, 'step': 1.0}
    _t69 = app._summary_text(dict(_base69, nrec=3, nrec_got=[1]))
    chk(u'实际每点 1 条' in _t69 and u'未按请求累加' in _t69,
        '摘要点名 nrec 实际条数（请求 3 / 实际 1）')
    _t69b = app._summary_text(dict(_base69, nrec=3, nrec_got=[3]))
    chk(u'实际每点' not in _t69b, 'nrec 真生效时摘要不画蛇添足')

    # 5f 导出按钮走"取消路径"不崩
    for name, fn in (('曲线图', app.do_export_svg), ('数据', app.do_export_csv),
                     ('摘要', app.do_export_summary)):
        try:
            fn()
            chk(True, '导出%s（用户取消）不报错' % name)
        except Exception as e:                  # noqa: BLE001
            chk(False, '导出%s 报错：%r' % (name, e))

    # 5g 进光预检状态机：喂 5 个稳定值 → 通过；再喂 5 个乱跳值 → 不合格
    app.pre = {'on': True, 'left': 5, 'vals': []}
    app.send = lambda c: None                   # 别真发命令
    for v in (1000.0, 1010.0, 990.0, 1005.0, 995.0):
        app._precheck_feed(v)
    chk(app.pre['on'] is False and app.pre_last_bad is False,
        '预检：5 个稳定值 → 通过（CV 应在 2%% 内）')
    app.pre = {'on': True, 'left': 5, 'vals': []}
    for v in (5000.0, 900.0, 4000.0, 300.0, 2500.0):
        app._precheck_feed(v)
    chk(app.pre_last_bad is True, '预检：数值乱跳 → 判不合格（会拦一次）')

    # 5h BWTH 表与**唯一来源**一致（★ 2026-11-19：界面已直接 import sp_std；
    #    这里仍对源码文本核一遍，防"有人又在别处抄一份"）
    src = open(os.path.join(ROOT, 'sp_std.py'), encoding='utf-8').read()
    m = re.search(r'BIN_WIDTH\s*=\s*\{([^}]+)\}', src)
    if not m:
        chk(False, '读不到 sp_std.BIN_WIDTH 表')
    else:
        pairs = re.findall(r'(\d+)\s*:\s*([0-9.eE+-]+)', m.group(1))
        back = dict((int(k), float(v)) for k, v in pairs)
        same = (len(back) == len(sp_gui.BWTH_BIN_S)
                and all(abs(back.get(i, -1) - sp_gui.BWTH_BIN_S[i]) < 1e-12
                        for i in range(len(sp_gui.BWTH_BIN_S))))
        chk(same, 'GUI 的 BWTH 表与 sp_std.BIN_WIDTH 逐档一致（%d 档）' % len(back))

    # 5i 光栅匹配规则（波段要和闪耀区对上）
    chk(abs(sp_gui.grating_cross_nm() - 575.0) < 0.01,
        '光栅分界 = %.0f nm（两闪耀波长的中值）' % sp_gui.grating_cross_nm())
    n1, why1 = sp_gui.suggest_grating(250, 400)
    chk(n1 == 1 and '300' in why1, '250-400 nm → 建议光栅 1（闪耀 300）')
    n2, why2 = sp_gui.suggest_grating(600, 700)
    chk(n2 == 2 and '850' in why2, '600-700 nm → 建议光栅 2（闪耀 850）')
    n3, _ = sp_gui.suggest_grating(200, 800)
    chk(n3 is None, '200-800 nm 跨分界 → 不给单一建议（提示分段扫）')
    ok1, w1 = sp_gui.grating_fit_note(1, 600, 700)
    chk(ok1 is False and '不匹配' in w1, '手选光栅 1 扫 600-700 → 判不匹配')
    chk(sp_gui.grating_fit_note(2, 600, 700)[0] is True, '手选光栅 2 扫 600-700 → 判匹配')

    # ★ 2026-09-27 改：光栅**选择**统一在「单色仪与光路」模块（转塔的物理归属），
    #   扫描页不再重复下拉，只读它做匹配检查；发给后端的命令 grating=0（沿用那一片）。
    app.var_gr.set('1')
    fit1, g1, why1b = app._scan_grating_check()
    chk(g1 == 1 and not fit1, '单色仪选光栅 1 + 扫 600-700 → 判不匹配（要提醒换片）')
    app.var_gr.set('2')
    fit2, g2, why2b = app._scan_grating_check()
    chk(g2 == 2 and fit2, '单色仪选光栅 2 + 扫 600-700 → 判匹配 ✅')
    app._scan_refresh_grating()
    chk('✅' in app.lbl_gr_note.cget('text'),
        '匹配时扫描页提示 ✅：%s' % app.lbl_gr_note.cget('text')[:60])
    app.var_gr.set('1')
    app._scan_refresh_grating()
    chk('不匹配' in app.lbl_gr_note.cget('text'),
        '不匹配时扫描页黄字提醒去换片：%s' % app.lbl_gr_note.cget('text')[:60])

    # 两处下拉：单色仪模块选光栅、扫描页选步长档位
    chk(list(app.cbo_gr.cget('values')) == ['1', '2'],
        '单色仪模块的光栅是下拉且只有 1/2 两档（实际 %s）'
        % (list(app.cbo_gr.cget('values')),))
    chk(list(app.cbo_step.cget('values')) == list(sp_gui.SCAN_STEPS),
        '扫描页步长是档位下拉（%s）' % (list(app.cbo_step.cget('values')),))
    chk(list(sp_gui.SCAN_STEPS) == ['10', '5', '2', '1', '0.5', '0.2', '0.1', '0.01'],
        '步长档位 = 10/5/2/1/0.5/0.2/0.1/0.01（0.01 为 2026-10-13 新增，实际 %s）'
        % (list(sp_gui.SCAN_STEPS),))
    chk(not hasattr(app, 'cbo_preset'),
        '★ 已去掉「粗扫 / 精扫」类别预设下拉')
    chk(not hasattr(app, 'var_speed'),
        '★ 扫速不作为输入（它是派生量，只显示不填写）')

    # ★ 2026-10-14（fun）：滤光片轮由自由填写改**只读下拉**（转塔 6 个物理位，
    #   手填 0/7/99 时后端 SDK 只返回错误码还被丢掉 ⇒ 假成功）。合法位号与后端
    #   同源（sp_optics），这里比对两边防漂移。
    chk(list(app.cbo_fl.cget('values')) == list(sp_gui.FILTER_POSITIONS),
        '滤光片位是下拉且只有合法位号（实际 %s）'
        % (list(app.cbo_fl.cget('values')),))
    chk(str(app.cbo_fl.cget('state')) == 'readonly',
        '滤光片下拉只读（防止手打非法值），实际 state=%s' % app.cbo_fl.cget('state'))
    chk(list(sp_gui.FILTER_POSITIONS) == ['1', '2', '3', '4', '5', '6'],
        '滤光片合法位号 = 1~6（SDK SHAMROCK_FILTERMAX=6；总检实读各位名称 Filter 1~6）')
    _src_opt = open(os.path.join(ROOT, 'sp_optics.py'), encoding='utf-8').read()
    chk('FILTER_MAX = 6' in _src_opt and 'def filter_validate' in _src_opt,
        '后端 sp_optics 持同一份滤光片量表与校验器（界面/后端同源）')
    # ★ 2026-11-02：出口摆镜补了界面入口（0 直通 / 1 侧出），同样只读下拉 +
    #   同源校验 —— 掉电回落 0 后可在现场就地设回，不必停 daemon 跑脚本。
    chk('FLIPPER_POSITIONS' in _src_opt and 'def flipper_validate' in _src_opt,
        '后端 sp_optics 持摆镜合法值表与校验器（界面/后端同源）')
    chk(list(app.cbo_flip.cget('values')) == list(sp_gui.FLIPPER_POSITIONS),
        '出口摆镜是下拉且只有合法端口（实际 %s）'
        % (list(app.cbo_flip.cget('values')),))
    chk(str(app.cbo_flip.cget('state')) == 'readonly',
        '出口摆镜下拉开只读（防止手打非法值），实际 state=%s'
        % app.cbo_flip.cget('state'))
    _flip_row_w = sum(c.winfo_reqwidth() + _padx_of(c)
                      for c in _h_children(app.cbo_flip.master))
    chk(_flip_row_w <= 618,
        '摆镜行自然宽 %d / 618 px（滚动页内层，不超才不会被右边缘切掉）'
        % _flip_row_w)

    # do_optics：非法值一个字节都不发；合法值照常发
    _sent40 = []
    app.send = _sent40.append
    app.var_wl.set('500'); app.var_slit.set('10')
    app.var_gr.set('2'); app.var_fl.set('3'); app.var_flip.set('1')
    app.do_optics()
    chk(bool(_sent40) and 'optics:' in _sent40[-1]
        and 'filter=3' in _sent40[-1] and 'wl=500' in _sent40[-1]
        and 'flipper=1' in _sent40[-1],
        '合法光学参数照常下发（含出口摆镜）：%s'
        % (_sent40[-1] if _sent40 else '（没发出）'))
    for _bad_flip in ('2', '-1', 'abc', '0.5'):
        _sent40[:] = []
        app.var_flip.set(_bad_flip)
        app.do_optics()
        chk(not _sent40, '出口摆镜填 %r → 被拒，未下发（只有 0/1）' % _bad_flip)
    app.var_flip.set('1')
    # 摆镜状态回填：mono 回报 / caps 快照都能刷到下拉；非法值不写
    app.var_flip.set('1')
    app._sync_mono_fields(flipper=0)
    chk(app.var_flip.get() == '0', '单色仪回报 flipper=0 → 下拉同步为 0')
    app._sync_mono_fields(flipper=7)
    chk(app.var_flip.get() == '0', '非法 flipper 回报被忽略（不把下拉写成 7）')
    app.var_flip.set('1')
    for _bad_wl in ('abc', '-5', '5000'):
        _sent40[:] = []
        app.var_wl.set(_bad_wl)
        app.do_optics()
        chk(not _sent40, '波长填 %r → 被拒，未下发' % _bad_wl)
    for _bad_fl in ('0', '7', 'abc'):
        _sent40[:] = []
        app.var_wl.set('500'); app.var_fl.set(_bad_fl)
        app.do_optics()
        chk(not _sent40, '滤光片位填 %r → 被拒，未下发（下拉双保险）' % _bad_fl)
    for _bad_sl in ('5', '3000'):
        _sent40[:] = []
        app.var_fl.set('3'); app.var_slit.set(_bad_sl)
        app.do_optics()
        chk(not _sent40, '入缝填 %r µm → 被拒，未下发（量程 10~2500）' % _bad_sl)
    for _bad_gr in ('3', '0'):
        _sent40[:] = []
        app.var_slit.set('10'); app.var_gr.set(_bad_gr)
        app.do_optics()
        chk(not _sent40, '光栅填 %r → 被拒，未下发（第 3 位空置，只能 1/2）' % _bad_gr)
    # 还原常用值，别把脏状态留给后面的用例
    app.var_wl.set('500'); app.var_slit.set('10')
    app.var_gr.set('2'); app.var_fl.set('1'); app.var_flip.set('1')

    # ★ rc58：AUX2 的 NaN 与 Local 模式必须在界面就拒（后端同口径）
    _sent_aux = []
    app.send = _sent_aux.append
    app.var_aux2.set('nan')
    app.do_aux2()
    chk(not _sent_aux, 'AUX2 填 nan → 界面拒绝下发')
    _old_hm = app.var_hvmode.get()
    app.var_hvmode.set('local')
    app.var_aux2.set('1.0')
    _sent_aux[:] = []
    app.do_aux2()
    chk(not _sent_aux, 'Local 模式下 AUX2 → 界面拒绝下发')
    app.var_hvmode.set(_old_hm)
    app.var_aux2.set('0')

    # 5b' ★ 2026-10-13（fun）：各步长每步耗时写进面板说明（lbl_step_time）
    _set('600', '700', '2', '1', '14')
    app._scan_refresh_estimate()
    _st_note = app.lbl_step_time.cget('text')
    chk('每点' in _st_note and '0.01' in _st_note,
        '步长说明行含每点耗时与 0.01 档：%s' % _st_note.split('\n')[0][:56])
    _st1 = _st_note
    _set('600', '700', '2', '3', '14')
    app._scan_refresh_estimate()
    _st3 = app.lbl_step_time.cget('text')
    chk(_st1 != _st3 and 'nrec=3' in _st3,
        'nrec 变化 → 每点耗时说明跟着变（派生量不写死）')
    chk('→' in _st3 and u'时' in _st3,
        '说明行给出各步长参考总耗时（含小时档）')
    _cw = sp_gui.LEFT_PANE_W - sp_gui.STAGE_RAIL_W - 2 * sp_gui.PANE_PAD
    chk(app.lbl_step_time.winfo_reqwidth() <= _cw,
        '说明行宽度 %d px 不超内容区可用宽 %d' % (
            app.lbl_step_time.winfo_reqwidth(), _cw))
    _set('600', '700', '2', '1', '14')
    app._scan_refresh_estimate()
    chk('51 点' in app.lbl_scan_est.cget('text'),
        '★ 建界面即填充估算行（原来要动一下键盘才出现）：%s'
        % app.lbl_scan_est.cget('text'))

    # ★ 端到端：光栅由单色仪模块定 ⇒ 命令里 grating=0（沿用），扫描页不再指定 1/2
    app.var_gr.set('2')            # 匹配，避免 do_scan_start 弹确认框把扫描取消掉
    sent = []
    app.send = sent.append
    app.scan_active = False
    app.pre_last_bad = False
    app.do_scan_start()
    chk(bool(sent) and 'grating=0' in sent[-1],
        '开始扫描的命令 grating=0（沿用单色仪模块那片）：%s'
        % (sent[-1][:96] if sent else '（没发出命令）'))
    app.scan_active = False
    app._scan_busy(False)

    # ★ rc67：扫描前预览文件名 + 同一套数据不重复保存
    _pp, _perr = app._scan_params()
    chk(_perr is None, 'rc67 取扫描参数用于预览（%r）' % (_perr,))
    _ok_prev, _pv_stamp, _pv_path = app._scan_preview(_pp, u'复测', False)
    _pv_name = os.path.basename(_pv_path or '')
    chk(_ok_prev and len(_pv_stamp) == 14 and _pv_stamp.isdigit(),
        '扫描前预览：拿到 14 位戳（实际 %r）' % (_pv_stamp,))
    chk(os.path.dirname(_pv_path) == sp_gui.CSV_DIR
        and _pv_name.startswith('spectrum_')
        and '_bwth%d_' % _pp['bwth'] in _pv_name
        and _pv_stamp in _pv_name
        and _pv_name.endswith(u'_复测.csv')
        and '_gr' not in _pv_name,
        '扫描前预览：名字含参数段/戳/备注且在数据目录（%s）' % _pv_name)
    chk(sp_gui.sp_paths is not None and _pv_path == sp_gui.sp_paths.spectrum_target(
            sp_gui.CSV_DIR, _pp['start'], _pp['stop'], _pp['step'],
            gr=None, bwth=_pp['bwth'], nrec=_pp['nrec'],
            trig=app.var_trig.get().strip().upper(),
            note=u'复测', st=_pv_stamp),
        '预览走 sp_paths.spectrum_target（与后端落盘同一份命名实现）')
    # 命令里必须带上预览定的戳 —— 否则后端会另起一个，预览名就不是真名
    _sent2 = []
    app.send = _sent2.append
    app.scan_active = False
    _orig_prev = app._scan_preview
    app._scan_preview = lambda p, note, auto: (True, '20260101000000', '')
    try:
        app.do_scan_start()
    finally:
        app._scan_preview = _orig_prev
    chk(bool(_sent2) and 'stamp=20260101000000' in _sent2[-1],
        '开始扫描的命令带上预览戳：%s'
        % (_sent2[-1][-42:] if _sent2 else '（没发出命令）'))
    app.scan_active = False
    app._scan_busy(False)
    # 同一套数据不重复保存：内容相同（只差"生成时间"）→ 跳过；真变了 → 另存 _2
    _dup = os.path.join(sp_gui.CSV_DIR, 'spectrum_dup_test')
    _s1, _p1 = app._write_derived(
        _dup + u'_摘要.txt', u'生成时间：2026-10-26 10:00:00\n正文\n')
    _s2, _p2 = app._write_derived(
        _dup + u'_摘要.txt', u'生成时间：2026-10-26 10:05:00\n正文\n')
    chk(_s1 == 'new' and _s2 == 'skip' and _p1 == _p2,
        '同一份派生件再导一次 → 跳过，不生成 _2 副本（%r/%r）' % (_s1, _s2))
    _s3, _p3 = app._write_derived(
        _dup + u'_摘要.txt', u'生成时间：x\n正文改过\n')
    chk(_s3 == 'new2' and _p3 != _p2,
        '内容真的变了 → 另存 _2（绝不覆盖）：%s' % os.path.basename(_p3))

    # 5k' ★ 2026-10-07：暗本底分离 + 暂停按钮
    cap = []
    app.send = cap.append
    # ① 暗本底三态：默认「用已存基线」⇒ 命令里 bg_sub=2（不再是写死的 1）
    app.var_gr.set('2')
    app.var_bg.set('none')
    app.do_scan_start()
    chk(any('bg_sub=none' in c for c in cap),
        '★ 默认不扣 → 命令 bg_sub=none（★ 2026-10-07 重构，不再有"现场重采"）：%s'
        % (cap[-1][:96] if cap else '（没发出）'))
    app.scan_active = False
    app._scan_busy(False)
    # ② 切「扣定波长基线」/「扣扫描基线」也能下发
    for mode, want in (('fixed', 'bg_sub=fixed'), ('scan', 'bg_sub=scan'),
                       ('none', 'bg_sub=none')):
        cap[:] = []
        app.var_bg.set(mode)
        app.do_scan_start()
        chk(any(want in c for c in cap),
            '★ 暗本底切「%s」→ 命令 %s' % (mode, want))
        app.scan_active = False
        app._scan_busy(False)
    app.var_bg.set('none')
    # ③ 暂停 / 继续：同一个底部按钮，文案来回切 —— ★ rc45（P1-03）：
    #    暂停发 pause、继续发 resume（幂等目标状态，不再用同一个 pause 翻转）
    #    ★ 2026-10-22（S2）：入口移到底部（btn_task_pause），态与文案由
    #      _apply_task_controls 按占用者渲染；页面上的暂停键已删。
    cap[:] = []
    app.scan_active = True
    app._scan_busy(True)
    app._apply_task_controls()
    app.btn_task_pause.invoke()
    chk(cap == ['pause'] and app.scan_paused,
        '★ 点底部「暂停」→ 发 pause、scan_paused 置位（实际 %s）' % (cap,))
    app._apply_task_controls()
    chk(app.btn_task_pause.cget('text') == '继续',
        '★ 暂停后底部按钮变「继续」（实际 %s）' % app.btn_task_pause.cget('text'))
    cap[:] = []
    app.btn_task_pause.invoke()
    chk(cap == ['resume'] and not app.scan_paused,
        '★ 再点「继续」→ 发 resume（不再发 pause 翻转）、标志复位（实际 %s）' % (cap,))
    app._apply_task_controls()
    chk(app.btn_task_pause.cget('text') == '暂停',
        '★ 继续后底部按钮回「暂停」（实际 %s）' % app.btn_task_pause.cget('text'))
    # ④ 扫描中「暂停」按钮必须可点（不能被 _scan_busy 一起禁掉）
    chk(str(app.btn_task_pause.cget('state')) == 'normal',
        '★ 扫描中底部「暂停」按钮可点（state=%s）' % app.btn_task_pause.cget('state'))
    # ★ rc54：三键都要是**真实控件**且一起亮 —— 以前中止/终止匿名创建，
    #   渲染表里虽写 False，实际控件却永远 normal。
    chk(all(str(getattr(app, _n).cget('state')) == 'normal'
            for _n in ('btn_task_pause', 'btn_task_cancel',
                       'btn_task_terminate')),
        '★ 扫描中底部三键（暂停/中止/终止）实际都可点')
    # ★ rc56：终止是破坏性动作 → 可执行时才用浅红 danger 底
    chk(str(app.btn_task_terminate.cget('bg')) == sp_style.C_DANGER_BG,
        '★ 扫描中「终止」用 danger 底（%s）'
        % app.btn_task_terminate.cget('bg'))
    # ⑤ 未开扫时点暂停要被拒（三键全灰 —— 顺带修掉老问题：底部中止/终止
    #    原来没登记忙置灰，没任务时也亮着，点了后端只静默 abort_seq++）
    app.scan_active = False
    app._scan_busy(False)
    app._apply_task_controls()
    chk(str(app.btn_task_pause.cget('state')) == 'disabled',
        '★ 未扫描时底部「暂停」禁用（state=%s）' % app.btn_task_pause.cget('state'))
    _tc = app._task_controls_spec()
    chk(all(not v[1] for v in _tc.values()),
        '★ idle 时底部三键（暂停/中止/终止）全灰')
    # ★ rc54：不只查渲染表，还要查**实际控件** —— 匿名按钮正是漏在这条缝里
    chk(all(str(getattr(app, _n).cget('state')) == 'disabled'
            for _n in ('btn_task_pause', 'btn_task_cancel',
                       'btn_task_terminate')),
        '★ idle 时底部三键实际控件全灰（渲染表与控件一致）')
    chk(str(app.btn_task_terminate.cget('bg')) == sp_style.C_CARD,
        '★ idle 时「终止」退回普通底（不摆红底）')
    # ⑥ 后端 scan_paused 事件要把状态行说清楚
    app.scan_active = True
    app._scan_busy(True)
    app._handle({'t': 'scan_paused', 'pos': '12/51  620.00 nm'})
    chk('已暂停' in app.var_scan_state.get(),
        '★ scan_paused 事件更新状态行：%s' % app.var_scan_state.get())
    app._handle({'t': 'scan_resumed'})
    chk('已继续' in app.var_scan_state.get(),
        '★ scan_resumed 事件更新状态行：%s' % app.var_scan_state.get())
    # ⑦ 暂停心跳不能被画进曲线（否则出现假点）
    n_before = len(app.scan_state.pts)
    app._handle({'t': 'tick', 'paused': True, 'msg': '已暂停 12/51  620.00 nm',
                  'i': 12, 'n': 51})
    chk(len(app.scan_state.pts) == n_before,
        '★ 暂停心跳不入曲线（点 %d → %d）' % (n_before, len(app.scan_state.pts)))
    app.scan_active = False
    app._scan_busy(False)
    # ⑧ 估时：默认档不再按 BWTH=18 高估
    e14 = app._scan_estimate(151, 1, -1, 2)
    chk(e14 < 151 * 3.0,
        '★ 151 点估时 %.0f s（≤%.0f s 即未按 BWTH=18 高估）'
        % (e14, 151 * 3.0))
    # ★ 2026-10-07 重构：扫描前不再采暗本底 ⇒ 三种模式估时**完全相同**
    e_none = app._scan_estimate(151, 1, -1, 'none')
    e_fix = app._scan_estimate(151, 1, -1, 'fixed')
    e_scn = app._scan_estimate(151, 1, -1, 'scan')
    chk(e_none == e_fix == e_scn,
        '★ 三种基线模式估时相同（不再现场采暗本底）：%.0f / %.0f / %.0f s'
        % (e_none, e_fix, e_scn))
    # ⑨ ★ 扫描收尾把真实波长同步回「单色仪与光路」页（2026-10-07 修）
    #    起因：扫完 700 nm 后那边还显示 500 nm，时间扫描「用当前波长」拿到过期值
    app.var_wl.set('500')
    app._handle({'t': 'scan_done', 'file': 'x.csv', 'points': 5, 'fail': 0, 'skip': 0,
                 'elapsed_s': 12.0, 'wl_nm': 700.0, 'peak_nm': 538.0, 'peak_cps': 1.0,
                 'bg': 0.0})
    chk(app.var_wl.get() == '700',
        '★ scan_done 带 wl_nm=700 → 「单色仪与光路」页波长框同步为 700（实际 %s）'
        % app.var_wl.get())
    # ⑫ ★ 2026-10-13（fun：「两次扫描之间是否先归位」自查）：转塔实际光栅回传同步
    #    「按波长自动换」扫描结束后转塔停在新片上，界面下拉还显示旧片号 ⇒
    #    下一次「不换光栅」扫描的匹配检查拿旧片号去比（该报的可能不报）。
    app.var_gr.set('1')
    app._handle({'t': 'scan_done', 'file': 'x.csv', 'points': 5, 'fail': 0, 'skip': 0,
                 'elapsed_s': 12.0, 'wl_nm': 700.0, 'peak_nm': 538.0, 'peak_cps': 1.0,
                 'bg': 0.0, 'grating': 2})
    chk(app.var_gr.get() == '2',
        '★ scan_done 带回转塔实际光栅 2 → 界面下拉同步为 2（实际 %s）' % app.var_gr.get())
    app.var_gr.set('1')
    app._handle({'t': 'scan_done', 'file': 'x.csv', 'points': 5, 'fail': 0, 'skip': 0,
                 'elapsed_s': 12.0, 'wl_nm': 700.0, 'peak_nm': 538.0, 'peak_cps': 1.0,
                 'bg': 0.0})
    chk(app.var_gr.get() == '1',
        '★ 老事件不带 grating → 不动界面下拉（向后兼容）')
    # ⑨' ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘 ——
    #    后端删完文件发 file=None + discarded=True，界面必须照实说、且不给导出。
    app._exp_scan = 'ok'
    app._handle({'t': 'scan_done', 'file': None, 'points': 0, 'fail': 0,
                 'skip': 0, 'elapsed_s': 3.0, 'terminated': True,
                 'aborted': False, 'discarded': True, 'discarded_points': 2,
                 'peak_nm': None, 'peak_cps': None, 'bg': 0.0})
    chk(app.scan_state.file is None and app._exp_scan == 'insufficient'
        and '作废' in app.var_scan_state.get(),
        '★ 终止 → 界面明确「数据作废、未保留」且不给导出（%s / %s）'
        % (app.var_scan_state.get(), app._exp_scan))
    # ⑩ 页签名已改
    tabs = [app.nb.tab(i, 'text') for i in range(app.nb.index('end'))]
    chk(any('波长扫描' in t for t in tabs),
        '★ 页签名含「波长扫描」（实际 %s）' % tabs)
    chk(not any('扫描模式' in t for t in tabs),
        '★ 旧名「扫描模式」已不再出现在页签上')

    # ⑪ ★ 2026-10-07 终止 vs 中止（fun 要求区分）
    #   中止 = 当前点采完即停、数据保留；终止 = 立即停、当前点作废
    cap[:] = []
    app.scan_active = True
    app._scan_busy(True)
    import tkinter.messagebox as _mb
    _ask = _mb.askokcancel
    _mb.askokcancel = lambda *a, **k: True          # 自动确认
    try:
        app.do_scan_terminate()
        chk(cap == ['terminate'],
            '★ 波长扫描页「终止」发 terminate（与中止的 cancel 不同）：%s' % cap)
        cap[:] = []
        app.do_scan_cancel()
        chk(cap == ['cancel'],
            '★ 波长扫描页「中止」发 cancel：%s' % cap)
        # 按钮文案要自带区别，否则用户点之前分不清
        # ★ 递归收集：控件嵌在 pf→r3→button 多层里，只扫 2 层会漏（我踩过）
        def _all_texts(widget, out=None, depth=0):
            """递归收集容器内所有控件的 text（深度上限 8 防意外）"""
            if out is None:
                out = []
            if depth > 8:
                return out
            try:
                kids = widget.winfo_children()
            except Exception:
                return out
            for c in kids:
                try:
                    out.append(str(c.cget('text')))
                except Exception:
                    pass
                _all_texts(c, out, depth + 1)
            return out
        btns = _all_texts(app.tab_scan)
        # ★ 2026-10-22（S2）：中止/终止按钮已从页面移除 —— 运行中控制唯一入口
        #   在底部状态栏（_task_control 唯一分派）。断言翻转为"新形态"：
        #   页面**不再有**那两个按钮（精确匹配完整文案，别误伤参数标签
        #   「终止 nm」——那是个输入框标签，不是控制按钮）。
        _GONE = ('中止（保留数据）', '终止（作废）')
        chk(not any(t in _GONE for t in btns),
            '★ S2：扫描页已无中止/终止按钮（唯一入口移到底部）：%s'
            % [t for t in btns if t in _GONE])
        # 时间扫描页同样移除（那里的按钮文案是短版「中止」「终止」）
        tbtns = _all_texts(app.tab_tscan)
        chk(not any(t in ('中止', '终止') for t in tbtns),
            '★ S2：时间扫描页也已无中止/终止按钮')
        # 底部三键：文案写明口径（保留数据 / 作废），且走唯一分派
        _bot = _all_texts(app.root)
        chk(any('中止' in t and '保留数据' in t for t in _bot)
            and any('终止' in t and '作废' in t for t in _bot),
            '★ 底部唯一入口：中止写明「保留数据」、终止写明「作废」')
    finally:
        _mb.askokcancel = _ask
        app.scan_active = False
        app._scan_busy(False)

    # ⑫ ★ 底部状态栏在两种模式间同步（fun 指出没同步）
    app.var_scan_state.set('扫描完成：11 点，峰位 538.00 nm')
    app.var_tscan_state.set('时间扫描完成：60 点，CV 2.1%')
    app.nb.select(app.tab_scan)
    app._sync_bottom_state()
    chk('538' in app.lbl_bottom_state.cget('text')
        and app.var_bottom_mode.get() == '波长扫描',
        '★ 切到波长扫描页 → 底部显示波长扫描状态（实际「%s」/ %s）'
        % (app.lbl_bottom_state.cget('text'), app.var_bottom_mode.get()))
    app.nb.select(app.tab_tscan)
    app._sync_bottom_state()
    chk('CV' in app.lbl_bottom_state.cget('text')
        and app.var_bottom_mode.get() == '时间扫描',
        '★ 切到时间扫描页 → 底部换成时间扫描状态（实际「%s」/ %s）'
        % (app.lbl_bottom_state.cget('text'), app.var_bottom_mode.get()))
    # ★ 2026-10-23 P2：监测独立页后，底部不能还写「波长扫描」
    app.nb.select(app.tab_mon)
    app._sync_bottom_state()
    chk(app.var_bottom_mode.get() == '光路监测'
        and u'监测' in app.lbl_bottom_state.cget('text'),
        '★ 切到光路监测页 → 底部换成监测状态（实际「%s」/ %s）'
        % (app.lbl_bottom_state.cget('text'), app.var_bottom_mode.get()))
    app.nb.select(app.tab_scan)
    _EXP = [i for i, s in enumerate(sp_gui.STAGES) if s[0] == 'export'][0]
    app._switch_stage(_EXP)
    app._sync_bottom_state()
    chk(app.var_bottom_mode.get() == ''
        and app.lbl_bottom_state.cget('text') == '',
        '★ 切到导出阶段 → 底部不显示"波长扫描"状态（实际「%s」/ %r）'
        % (app.lbl_bottom_state.cget('text'), app.var_bottom_mode.get()))
    app._switch_stage(_ACQ)
    app.nb.select(app.tab_scan)
    # ★ rc54：扫描/时间扫描状态只在底部出现一次 —— 采集页内不再另挂同一句
    #   （契约「一个事实一个出口」；删掉后曲线多出约 20 px）。
    def _walk_tv(w):
        yield w
        for _k in w.winfo_children():
            for _x in _walk_tv(_k):
                yield _x
    _dup_tv = (str(app.var_scan_state), str(app.var_tscan_state))
    _dups = [w for w in _walk_tv(app.root)
             if isinstance(w, tk.Label)
             and str(w.cget('textvariable')) in _dup_tv]
    chk(not _dups,
        '★ rc54：扫描状态只在底部显示（页面内重复标签 %d 个）' % len(_dups))

    # ⑬ ★ 测基线入口唯一（2026-10-23 UI/UX S2 收口；取代 10-07「跟着用它的模块走」）
    #   测基线是**仪器状态**动作（随高压/增益变）⇒ 收口到「仪器模块 → 连接与高压」页；
    #   采集页只留"用哪条基线"的参数选择 —— 这两件事职责不同，不能一起搬走。
    _MEASURE_BG = ('测定波长基线', '测本波段基线')
    conn_btns = _all_texts(app.tab_conn)
    chk(all(m in conn_btns for m in _MEASURE_BG),
        '★ 测基线两个入口都在「连接与高压」页：%s'
        % [t for t in conn_btns if '基线' in t])
    scan_btns = _all_texts(app.tab_scan)
    tscan_btns = _all_texts(app.tab_tscan)
    chk(not any(m in scan_btns for m in _MEASURE_BG),
        '★ 波长扫描页已不再放"测基线"按钮（已收口到连接页）：%s'
        % [t for t in scan_btns if '基线' in t])
    chk(not any(m in tscan_btns for m in _MEASURE_BG),
        '★ 时间扫描页已不再放"测基线"按钮（已收口到连接页）：%s'
        % [t for t in tscan_btns if '基线' in t])
    # ⚠ 收口最容易被做错的地方：把"用哪条基线"的选择也一起搬走
    chk(any('扣定波长基线' in t for t in scan_btns)
        and any('扣扫描基线' in t for t in scan_btns),
        '★ 波长扫描页仍保留"用哪条基线"的选择：%s'
        % [t for t in scan_btns if '基线' in t])
    chk(any('扣定波长基线' in t for t in tscan_btns),
        '★ 时间扫描页仍保留"用哪条基线"的选择：%s'
        % [t for t in tscan_btns if '基线' in t])
    cal_btns = _all_texts(app.tab_opt)
    chk(not any(m in cal_btns for m in _MEASURE_BG),
        '★ 单色仪与光路页不放测基线按钮：%s' % [t for t in cal_btns if '基线' in t])

    # ⑬c ★ 2026-10-24（测试分层 T3）：测试行为入口唯一 —— 系统测试（hgcheck）
    #   与进光预检都收口到「测试」阶段；采集/光路页不再放入口。
    #   ⚠ 收口最容易被做错的地方：按钮搬走但**档位选择**留在原页（那等于入口还有半个）。
    _test_btns = _all_texts(app.tab_health)
    # ★ rc45：顶部重复的「系统测试（3~7 分钟）」按钮已删，唯一执行入口是
    #   系统测试区里的「▶ 执行快检（N 条 …）」。
    chk(any(t.startswith(u'▶ 执行快检') for t in _test_btns)
        and not any(t.startswith(u'系统测试（') for t in _test_btns),
        '★ 系统测试按钮在「测试」页且只有一个执行入口：%s'
        % [t for t in _test_btns if '快检' in t or '系统测试' in t])
    chk(any('进光预检（连采 5 次）' in t for t in _test_btns),
        '★ 进光预检归位到「测试」页系统测试区：%s'
        % [t for t in _test_btns if '预检' in t])

    def _in(w, tab):
        """控件是否真挂在某个页签下（按 widget 树判，不按文字判）。

        ★ 为什么不能按文字判：收口后别处仍可能提到同一个名字，
          note 一提就会把"按钮没了"误判成"还有"。
        """
        while w is not None:
            if w is tab:
                return True
            w = getattr(w, 'master', None)
        return False

    chk(_in(app.btn_precheck, app.tab_health),
        '★ 进光预检按钮挂在「测试」页下（widget 树判定）')
    chk(not _in(app.btn_precheck, app.tab_scan),
        '★ 波长扫描页已无进光预检按钮（收口到测试页）')
    chk(not any('光路快检' in t for t in _all_texts(app.tab_opt)),
        '★ 单色仪与光路页已无光路快检按钮（收口到测试页）')
    # 档位选择（4 个 radio：hg4/hg6/hg8/ar4）必须跟着按钮一起搬
    chk(len(app._HG_PRESETS) == 4
        and [p['key'] for p in app._HG_PRESETS] == ['hg4', 'hg6', 'hg8', 'ar4']
        and app._hg_var.get() == 'hg4',
        '★ 系统测试四档选择已随按钮搬到测试页（默认 hg4）')
    # ★ 2026-11-09 P0：跨页交叉引用已删 —— 阶段导航本身就是入口
    chk(not any('预检' in t for t in _all_texts(app.tab_scan)),
        '★ 波长扫描页不再放指向测试页的交叉引用：%s'
        % [t for t in _all_texts(app.tab_scan) if '预检' in t])

    # ⑬b ★ 2026-10-23 P5 / 2026-11-12：导出页 = 勾选内容 + 两种保存形式
    _exp_btns = _all_texts(app.tab_export)
    chk(any('保存到默认目录' in t for t in _exp_btns)
        and any('导出到指定目录' in t for t in _exp_btns)
        and any('补导出缺件' in t for t in _exp_btns)
        and any('曲线图 (SVG)' in t for t in _exp_btns)
        and any('摘要 (TXT)' in t for t in _exp_btns)
        and any('数据副本 (CSV)' in t for t in _exp_btns),
        '★ 导出页有 勾选内容 / 默认目录 / 指定目录 / 补导出入口：%s'
        % [t for t in _exp_btns if ('导出' in t or '保存' in t)])
    # 勾选即保存：默认三项全勾；取消一项后该件不再写
    chk(app._export_kinds(silent=True) == {'svg', 'txt', 'csv'},
        '★ 导出默认三项全勾：%r' % (app._export_kinds(silent=True),))
    app.var_exp_txt.set(False)
    chk(app._export_kinds(silent=True) == {'svg', 'csv'},
        '★ 取消「摘要」后不再保存该件：%r'
        % (app._export_kinds(silent=True),))
    app.var_exp_txt.set(True)
    for _nm, _tab in ((u'波长扫描', app.tab_scan), (u'时间扫描', app.tab_tscan),
                      (u'光路监测', app.tab_mon)):
        _tx = _all_texts(_tab)
        chk(not any(('保存到默认目录' in t) or ('导出到指定目录' in t)
                    for t in _tx),
            '★ P5：「%s」页已无手动导出按钮（收拢到导出页）' % _nm)

    # ⑭ ★ 高压提醒（fun 指出自检会"全绿但没高压"）
    app._refresh_hv_warn(0)
    t0 = app.lbl_hv_state.cget('text')
    chk('未开' in t0 or '无增益' in t0,
        '★ 高压 0 V → 明确警告（实际「%s」）' % t0)
    app._refresh_hv_warn(-1000)
    t1 = app.lbl_hv_state.cget('text')
    chk('工作点' in t1, '★ 高压 −1000 V → 报工作点（实际「%s」）' % t1)
    app._refresh_hv_warn(-600)
    t2 = app.lbl_hv_state.cget('text')
    # ★ 2026-10-20：判据收敛成四档（sp_optics.hv_workpoint_state）——
    #   −600 V 属「<800 V 未达工作点」，不再是笼统的「偏离」；
    #   −880 V（偏离 120 V、但已过 800 V 线）才是「偏离」。
    chk('未达工作点' in t2 and '不可比' in t2,
        '★ 高压 −600 V（<800 V）→ 报未达工作点且不可比（实际「%s」）' % t2)
    app._refresh_hv_warn(-880)
    t2b = app.lbl_hv_state.cget('text')
    chk('偏离' in t2b, '★ 高压 −880 V（超过 ±120 容差）→ 报偏离（实际「%s」）' % t2b)

    # 5j 配置解耦（GUI 侧）：三个按钮必须发三条**不同**的命令，别都走全套 setup
    cap = []
    app.send = cap.append
    app.do_setup_sr430()
    app.do_setup_mono()
    app.do_setup()
    chk(cap == ['setup:sr430', 'setup:mono', 'setup'],
        '三个配置按钮分别发 setup:sr430 / setup:mono / setup（实际 %s）' % cap)
    cap[:] = []
    app.do_chain_check()
    chk(cap == ['chain'], '「触发集成测试」发的是 chain（实际 %s）' % cap)

    # 5j-b ★ 2026-10-23（UI/UX S3）：标准配置**按钮入口唯一**（三处收口到连接页一个）
    _MENU = '恢复标准配置…'
    _conn_t = _all_texts(app.tab_conn)
    chk(_MENU in _conn_t,
        '★ 标准配置总入口在「连接与高压」页：%s' % [t for t in _conn_t if '标准' in t])
    _opt_t = _all_texts(app.tab_opt)
    _sr_t = _all_texts(app.tab_sr)
    _OLD_SETUP = ('恢复单色仪标准值', '只恢复 SR430 标准值', '标准配置（全套）')
    chk(not any(t in _OLD_SETUP for t in _opt_t)
        and not any(t in _OLD_SETUP for t in _sr_t),
        '★ 单色仪页 / SR430 页已不再摆标准配置按钮（实际 %s / %s）'
        % ([t for t in _opt_t if '标准' in t], [t for t in _sr_t if '标准' in t]))
    # ⚠ 收口最容易做错的地方：把 reset_optics 也一起收走 —— 它只改界面输入框，不写仪器
    chk(any('填入常用值' in t for t in _opt_t),
        '★ 单色仪页仍保留「填入常用值（不写仪器）」（只改输入框、不写仪器）：%s'
        % [t for t in _opt_t if '常用' in t])

    # ---- 5k 时间扫描链（2026-09-29 新增第 5 页）----
    print('\n5k) 时间扫描链（参数 / 命令 / 曲线 / 收尾 / 互斥）…')
    # ① 停止条件必须给一个：n 与 dur 都为 0 要被拒
    app.var_tn.set('0')
    app.var_tdur.set('0')
    p0, e0 = app._tscan_params()
    chk(p0 is None and '停止条件' in (e0 or ''),
        'n=0 且 dur=0 → 拒绝（会无限跑）：%s' % e0)
    app.var_twl.set('abc')
    chk(app._tscan_params()[0] is None, '波长写 abc → 拒绝（只认 cur 或数字）')
    app.var_twl.set('cur')
    app.var_tn.set('60')
    app.var_tdur.set('0')

    # ② 时间分辨率：波长不动 ⇒ 每点应明显快于波长扫描
    per_t = app._tscan_estimate(1, sp_gui.DEFAULT_BWTH, 0)
    per_s = app._scan_estimate(51, 1, sp_gui.DEFAULT_BWTH) / 51.0
    chk(per_t < per_s,
        '时间扫描每点 %.2f s < 波长扫描每点 %.2f s（不移动单色仪是快的根据）'
        % (per_t, per_s))

    # ③ 启动命令
    t_sent = []
    app.send = t_sent.append
    app.tscan_active = False
    app.scan_active = False
    app.pre = {'on': False, 'left': 0, 'vals': []}
    app.do_tscan_start()
    chk(bool(t_sent) and t_sent[-1].startswith('tscan:'),
        '开始时间扫描发 tscan: 命令：%s' % (t_sent[-1][:96] if t_sent else '（没发）'))
    chk(app.tscan_active is True and app.tscan_state.pts == [],
        '启动后进入扫描态且曲线已清空')

    # ④ 逐点 sample 只进时间曲线，不污染波长曲线
    n_scan_before = len(app.scan_state.pts)
    for i in range(5):
        app._handle({'t': 'sample', 'kind': 'tscan', 'elapsed': i * 1.2,
                     'i': i + 1, 'n': 60, 'wl': 656.3,
                     'cps': 10000.0 + i * 10, 'cps_net': 9000.0 + i * 10,
                     'total': 3355, 'peak_bin': 40, 'peak_bin_idx': 3})
    chk(len(app.tscan_state.pts) == 5, '时间曲线累计 %d 点（应为 5）' % len(app.tscan_state.pts))
    chk(len(app.scan_state.pts) == n_scan_before,
        '时间扫描不会污染波长扫描曲线（仍 %d 点）' % len(app.scan_state.pts))
    chk(app.var_tscan_state.get() == u'时间扫描中',
        '★ rc55：正常时间扫描状态行从简（%s）' % app.var_tscan_state.get())
    svg_t = app._curve_plot_svg(src='tscan')
    # ⚠ 2026-10-11：轴标签改成「时间 (s)」（量/单位分离的学术写法）。
    #   断言**分开**绑"量名"和"单位"，不绑整串 —— 原来写死 '时间 s'，
    #   改成带括号就得回来改测试（同"别把强调记号一起写死"那条教训）。
    chk('<polyline' in svg_t and '时间' in svg_t and '(s)' in svg_t,
        '时间扫描 SVG 含折线且 x 轴标注「时间 (s)」')

    # ⑤ 正常收尾：落盘路径 + 摘要含稳定性指标
    # ★ rc58：事件路径必须限数据目录，测试也用沙箱内的路径
    _ts_file = os.path.join(sp_gui.CSV_DIR, 'x.csv')
    app._handle({'t': 'tscan_done', 'file': _ts_file, 'points': 5, 'fail': 0,
                 'elapsed_s': 6.0, 'wl_nm': 656.3, 'bg': 0.0, 'aborted': False,
                 'discarded': False, 'mean': 9000.0, 'std': 20.0, 'cv': 0.22,
                 'min': 8960.0, 'max': 9040.0, 'first': 8990.0, 'last': 9010.0,
                 'drift_cps': 20.0, 'drift_pct': 0.22, 'slope': 1.7})
    chk(app.tscan_active is False and app.tscan_state.file == _ts_file,
        'tscan_done 收尾：退出扫描态并记录文件')
    s_txt = app._tscan_summary_text(app.tscan_state.meta)
    for kw in ('均值', 'CV', '漂移', '斜率', '模式 B', '数据文件'):
        chk(kw in s_txt, '时间扫描摘要含「%s」' % kw)

    # ⑥ 一个点都没采到：后端**只在这种情况**丢弃文件，界面必须说"没落盘"
    app._handle({'t': 'tscan_done', 'file': None, 'points': 0, 'fail': 0,
                 'elapsed_s': 2.4, 'wl_nm': 656.3, 'bg': 0.0, 'aborted': False,
                 'discarded': True, 'mean': None, 'cv': None, 'slope': None,
                 'drift_pct': None, 'first': None, 'last': None})
    chk(app.tscan_state.file is None
        and '未生成数据文件' in app.var_tscan_state.get(),
        '0 点 → 提示数据未生成：%s' % app.var_tscan_state.get()[:40])
    # ⑥' ★ 2026-11-11（P0）：1~2 点不再删文件（3 点只是"分析价值"门槛，
    #     不是"落盘"门槛）—— 界面按"文件已保留"处理。
    _ts_file2 = os.path.join(sp_gui.CSV_DIR, 'y.csv')
    app._handle({'t': 'tscan_done', 'file': _ts_file2, 'points': 2, 'fail': 0,
                 'elapsed_s': 2.4, 'wl_nm': 656.3, 'bg': 0.0, 'aborted': False,
                 'discarded': False, 'mean': 1000.0, 'std': 0.0, 'cv': 0.0,
                 'min': 1000.0, 'max': 1000.0, 'first': 1000.0,
                 'last': 1000.0, 'drift_cps': 0.0, 'drift_pct': 0.0,
                 'slope': 0.0})
    chk(app.tscan_state.file == _ts_file2,
        '2 点 → 文件保留（不再删文件）')

    # ⑥'' ★ 2026-11-11（P0）：断点续扫入口 —— 从**文件头**还原参数，
    #   不依赖界面当前参数（续扫的意义就是"按原栅格接着测"）。
    import tempfile as _tf
    import shutil as _sh
    _rd = _tf.mkdtemp(prefix='sp_res_')
    _rf = os.path.join(_rd, 'spectrum_500-500.2nm_step0.1nm_bwth14_'
                            '20260101000000_aborted.csv')
    with open(_rf, 'w', encoding='utf-8') as _fh:
        _fh.write('# 触发模式=内部AUX1(模式B)  start=500.0000 stop=500.2000 '
                  'step=0.1000 nrec=1\n')
        _fh.write('# BWTH=14\n')
        _fh.write('wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,'
                  'peak_bin_idx,nrec,elapsed_s,cps_sigma\n')
        _fh.write('500.0000,10.0,10.0,10,7,501,1,0.1,3.2\n'
                  '500.1000,11.0,11.0,11,7,501,1,0.1,3.3\n')
    _old_dir = sp_gui.CSV_DIR
    sp_gui.CSV_DIR = _rd
    try:
        _rok, _rwhy, _rprm = app._resume_probe_one(_rf)
        chk(_rok and _rprm.get('bwth') == 14 and _rprm.get('n_exp') == 3
            and _rprm.get('rows') == 2,
            '续扫探测：可续 / 3 点栅格 / 已有 2 点 / 沿用原 BWTH 14（%s）'
            % _rwhy)
        _rprm2, _ = app._resume_find()
        chk(bool(_rprm2) and _rprm2.get('file') == _rf,
            '续扫探测：能按数据目录找到这份没跑完的数据')
        with open(_rf, 'a', encoding='utf-8') as _fh:
            _fh.write('500.2000,12.0,12.0,12,7,501,1,0.2,3.5\n')
        _rok2, _rwhy2, _ = app._resume_probe_one(_rf)
        chk(not _rok2 and '跑完' in _rwhy2,
            '续扫探测：已经跑完的不再提示续扫（%s）' % _rwhy2)
    finally:
        sp_gui.CSV_DIR = _old_dir
        _sh.rmtree(_rd, ignore_errors=True)

    # ⑦ 互斥：时间扫描在跑时，波长扫描不该启动
    cap[:] = []
    app.send = cap.append
    app.tscan_active = True
    app.scan_active = False
    app.do_scan_start()
    chk(not cap, '时间扫描进行中 → 波长扫描不启动（SR430 独占）')
    app.tscan_active = False

    # 6k) 常驻服务消失：必须检测到并**切换状态**（★ 2026-10-08 fun 反馈）
    #     原来接收线程读到 EOF 只往日志里丢一行 "(与服务断开)"，
    #     状态位一个都不改 ⇒ 顶部照旧显示"已连接 / 高压 −1000 V"、
    #     扫描按钮还亮着，看着像"服务早没了，界面还在装一切正常"。
    app.scan_active = True
    app._scan_busy(True)
    app.sock = _StubSock()
    app._sock_lost = False
    app._reader_th = None
    app._handle({'t': '_link_lost', 'why': '与服务断开（socket EOF）'})
    chk(app.sock is None and app._sock_lost is True,
        '断连事件被收口：socket 已清空、失联状态位已置')
    # ★ 2026-10-23（UI/UX S4）：顶栏 4 盏状态灯已删（与阶段①灯同源重复）⇒
    #   "服务没了"改由 ①阶段①灯转红 ②序号徽标变红 ③读数区整行退场 表达。
    import sp_uistate as _us6k
    chk(not hasattr(app, 'lbl_link') and not hasattr(app, 'lbl_sr430')
        and not hasattr(app, 'lbl_sham') and not hasattr(app, 'lbl_hv'),
        '顶栏已无 4 盏状态灯（连接事实归阶段①灯一个出口）')
    # ⚠ 阶段灯只写符号（●○⚠），断开的原因写在 lbl_stage_detail（当前阶段才是仪器阶段时）
    _ins_fg = app.lbl_stg_instruments.cget('fg')
    chk(app.lbl_stg_instruments.cget('text') == sp_icons.lamp_char('bad', u'●')
        and _ins_fg == _us6k.C_BAD,
        '阶段①灯转红（断开）：%s / %s'
        % (app.lbl_stg_instruments.cget('text'), _ins_fg))
    chk(app.lbl_idx_instruments.cget('fg') == _us6k.C_BAD,
        '阶段①序号徽标同步变红（删灯后的显著性补偿）')
    chk(u'服务已断开' in app.lbl_hv_read.cget('text'),
        '高压读数不再显示历史值：%s' % app.lbl_hv_read.cget('text'))
    chk(app.lbl_cps.cget('fg') == _us6k.C_IDLE
        and app.lbl_sub.cget('fg') == _us6k.C_IDLE
        and app.lbl_wl.cget('fg') == _us6k.C_IDLE,
        '读数区整行退场（断开时置灰，不冒充有效读数）')
    # ★ rc44：服务断了 ⇒ 扫描键必须**置灰**（按设备能力启用：没有仪器就没有扫描）。
    #   复位语义不变：scan_active 仍要清，否则下次连上还会显示"扫描中"。
    chk(app.scan_active is False and str(app.btn_scan.cget('state')) == 'disabled',
        '正在"扫描中"的界面被复位；服务已断 ⇒ 扫描键置灰'
        '（否则点「终止」也没有真任务可终止）')

    # 6l) cmd_end 兜底：后端提前 return（不发 *_done）时界面不能永远停在"扫描中"
    app.scan_active = True
    app._scan_busy(True)
    app._handle({'t': 'cmd_end', 'cmd': 'scan:start=400,stop=410,step=1'})
    chk(app.scan_active is False and str(app.btn_scan.cget('state')) == 'disabled',
        '后端命令已结束却没有 *_done → 界面从「扫描中」复位'
        '（服务仍断着，键保持置灰）')
    # 正常结束（scan_done 先到）时，随后的 cmd_end 不该把它再改一遍
    app._handle({'t': 'scan_done', 'file': 'y.csv', 'points': 3, 'fail': 0, 'skip': 0,
                 'elapsed_s': 1.0, 'wl_nm': 410.0, 'peak_nm': 405.0, 'peak_cps': 100.0,
                 'bg': 0.0, 'bg_mode': 'none', 'aborted': False, 'terminated': False,
                 'bins_file': ''})
    _state_after_done = app.var_scan_state.get()
    app._handle({'t': 'cmd_end', 'cmd': 'scan:start=400,stop=410,step=1'})
    chk(app.var_scan_state.get() == _state_after_done,
        '正常结束时 cmd_end 不覆盖 scan_done 的结论：%s' % app.var_scan_state.get()[:36])

    # 6m) 被"终止"与"被中止"的收尾文案必须能分开（fun 要求区分）
    app.scan_active = True
    app._handle({'t': 'scan_done', 'file': 'z.csv', 'points': 3, 'fail': 0, 'skip': 0,
                 'elapsed_s': 1.0, 'wl_nm': 410.0, 'peak_nm': 405.0, 'peak_cps': 100.0,
                 'bg': 0.0, 'bg_mode': 'none', 'aborted': False, 'terminated': True,
                 'bins_file': ''})
    _tm_txt = '\n'.join(ln[2] for ln in app.log_lines[-6:])
    chk('已终止' in _tm_txt and '作废' in _tm_txt,
        '终止收尾明确写「已终止 · 当前点作废」')

    # 7) 仪器占用互斥：统一门禁（2026-10-09）
    #    这套系统只有**一个 SR430 采样通道 + 一台单色仪**。改之前各入口各查各的，
    #    漏了"预检 / 监测 / 暗本底 / 标定"⇒ 冲突命令只会排到后端队尾（单线程串行），
    #    界面状态却已被改写。这里把判据与各入口**真跑一遍**。
    print('\n7) 仪器占用互斥：统一门禁（波长 / 时间 / 预检 / 监测 / 辅助任务）…')
    # 6) 段把界面切成了"断开"，先恢复成"已连接"，否则门禁以外的东西会先拦下来。
    # ★ rc44：这里测的是**占用互斥**，不是连接能力 —— 必须把两台设备都标成在线，
    #   否则 _need_both/_need_sr430 会先把按钮灰掉，测不到忙态那套逻辑。
    app._sock_lost = False
    app.sock = _StubSock()
    app._send_warned = False
    app._set_link_state(True)
    app._stat_sr430 = True
    app._stat_sham = True
    app._stat_connecting = False
    app._stat_connect_stage = None
    app._stat_sr430_err = None
    app._stat_sham_err = ''
    app._busy_ui_state = None
    app.var_start.set('400'); app.var_stop.set('410'); app.var_step.set('1')
    app.var_nrec.set('1'); app.var_bwth.set('-1'); app.var_bg.set('fixed')
    app.var_gr.set('2')                     # 与 400~410 nm 的"自动匹配"无关，仅避免弹窗

    def _reset_all():
        app.scan_active = False
        app.tscan_active = False
        app.pre = {'on': False, 'left': 0, 'vals': []}
        app.monitoring = False
        app.aux_task = None

    _reset_all()
    chk(app._instr_busy() == (False, ''), '空闲时判据为"不忙"')
    for _attr, _tag in (('scan_active', '波长扫描'), ('tscan_active', '时间扫描'),
                        ('monitoring', '光路监测')):
        _reset_all()
        setattr(app, _attr, True)
        chk(app._instr_busy() == (True, _tag), '判据认得「%s」' % _tag)
    _reset_all()
    app.pre = {'on': True, 'left': 1, 'vals': []}
    chk(app._instr_busy() == (True, '进光预检'), '判据认得「进光预检」')
    _reset_all()
    app.aux_task = '暗本底扫描基线'
    chk(app._instr_busy() == (True, '暗本底扫描基线'), '判据认得辅助任务')

    # 7b 监测在跑时：6 个会独占仪器的入口一个都不能发出命令
    _reset_all()
    app.monitoring = True
    _sent = []
    app.send = _sent.append
    app.do_scan_start()
    app.do_tscan_start()
    app.do_precheck()
    app.do_darkscan()
    app.do_darkbase()
    app.do_wlcal()
    chk(_sent == [], '监测在跑时，6 个启动入口都没发出命令（实际 %r）' % _sent[:2])
    chk(app.scan_active is False and app.tscan_active is False and app.aux_task is None,
        '被拒后没有留下"正在跑"的假状态')

    # 7c 扫描在跑时：暗本底 / 标定 也拒绝
    _reset_all()
    app.scan_active = True
    _sent = []
    app.do_darkscan()
    app.do_darkbase()
    app.do_wlcal()
    chk(_sent == [], '扫描在跑时，暗本底/标定发不出命令')

    # 7d 监测自己跑着时，「停止监测」键必须还能点（own= 语义，否则死锁）
    _reset_all()
    app.monitoring = True
    app._busy_ui_state = None
    app._apply_busy_ui()
    chk(str(app.btn_mon.cget('state')) == 'normal',
        '监测运行中「停止监测」键仍可点（不被自己的忙态灰掉）')

    # 7e 忙时按钮统一置灰（真的去看控件 state）
    _reset_all()
    app.scan_active = True
    app._busy_ui_state = None
    app._apply_busy_ui()
    _gray = [str(b.cget('state')) for b in
             (app.btn_scan, app.btn_tscan, app.btn_precheck,
              app.btn_darkscan, app.btn_wlcal, app.btn_mon)]
    chk(all(s == 'disabled' for s in _gray),
        '扫描中：开始/预检/暗本底/标定/监测 全部置灰（实际 %r）' % _gray)
    _reset_all()
    app._busy_ui_state = None
    app._apply_busy_ui()
    chk(str(app.btn_scan.cget('state')) == 'normal'
        and str(app.btn_darkscan.cget('state')) == 'normal',
        '空闲时按钮恢复可点')

    # 7f 断连时 预检/监测/辅助任务 一并复位（原来漏了 ⇒ 预检 pre['on'] 永久为真）
    _reset_all()
    app.pre = {'on': True, 'left': 2, 'vals': [1.0]}
    app.monitoring = True
    app.aux_task = '波长标定'
    app.sock = _StubSock()
    app._sock_lost = False
    app._handle({'t': '_link_lost', 'why': '测试用断开'})
    chk(app.pre.get('on') is False and app.monitoring is False and app.aux_task is None,
        '断连后 预检 / 监测 / 辅助任务 全部复位')

    # 7g cmd_end 兜底覆盖辅助任务（后端提前 return 不发结果事件时）
    _reset_all()
    app.sock = _StubSock()
    app._sock_lost = False
    app.aux_task = '暗本底扫描基线'
    app._handle({'t': 'cmd_end', 'cmd': 'darkscan:start=400,stop=410,step=1'})
    chk(app.aux_task is None,
        '后端命令结束却没有 baseline_scan 事件 → 辅助任务态复位')

    # 7h 预检期间插「单次读数」会被拒（否则 sample 被预检吃掉、CV 算歪）
    _reset_all()
    app.pre = {'on': True, 'left': 2, 'vals': []}
    _sent = []
    app.send = _sent.append
    app.do_once()
    chk(_sent == [], '预检期间「单次读数」被拒（不污染预检的采样计数）')

    app.send = lambda c: None
    _reset_all()

    # 8) 控件字号档统一（2026-10-09 遗留项一）
    #    规则见 sp_style.py「控件的字号档」：按钮只有两档 ——
    #      主操作 F_BTN_PRIMARY / 次级 F_BTN；**同一个容器里的按钮必须同档**；
    #      复选框 / 单选钮一律次级档；顶层导航条用加粗档 F_BODY_B。
    #    为什么要**遍历真控件树**：光看源码看不出"参差" —— 同一行里 8pt 和 10pt
    #    混着，单独读每一处都"合理"。上一版就是靠人眼漏掉的。
    print('\n8) 控件字号档：按钮 / 复选框 / 单选钮（同容器必须同档）…')
    import sp_style as _st

    def _t(cfg):
        """把字体元组/字符串归一成 (family, size, bold)。"""
        if isinstance(cfg, (tuple, list)):
            return (str(cfg[0]), int(float(cfg[1])),
                    len(cfg) > 2 and str(cfg[2]) == 'bold')
        s = str(cfg).strip()
        if s.startswith('{'):
            fam, _, rest = s[1:].partition('}')
        else:
            parts = s.split()
            fam, rest = parts[0], ' '.join(parts[1:])
        toks = rest.split()
        try:
            size = int(float(toks[0]))
        except Exception:                    # noqa: BLE001
            size = 0
        return (fam.strip(), size, 'bold' in toks)

    _allow = {_t(_st.F_BTN), _t(_st.F_BTN_PRIMARY), _t(_st.F_BODY_B)}
    _ctrl = (tk.Button, tk.Checkbutton, tk.Radiobutton)

    def _walk(w):
        yield w
        try:
            kids = w.winfo_children()
        except Exception:                    # noqa: BLE001
            kids = []
        for k in kids:
            for x in _walk(k):
                yield x

    _n_ctrl, _bad_font, _mixed = 0, [], []
    for _w in _walk(app.root):
        if not isinstance(_w, _ctrl):
            continue
        _n_ctrl += 1
        _f = _t(_w.cget('font'))
        if _f not in _allow:
            _bad_font.append((_f, str(_w.cget('text'))[:16]))
        # 同容器（同一父 Frame 的直接子控件）内必须同档
        _sibs = [c for c in _w.master.winfo_children() if isinstance(c, _ctrl)]
        if len(_sibs) > 1:
            _fs = {_t(c.cget('font')) for c in _sibs}
            if len(_fs) > 1 and _w not in [x[0] for x in _mixed]:
                _mixed.append((_w, sorted(str(x[1]) + 'pt' + ('B' if x[2] else '')
                                          for x in _fs)))

    chk(_n_ctrl >= 35, '找齐按钮类控件（预期 ≥35，实际 %d）' % _n_ctrl)
    chk(not _bad_font,
        '没有按钮/复选框/单选钮用白名单以外的字号%s'
        % ('' if not _bad_font else ' —— 越界：%s' % _bad_font[:4]))
    chk(not _mixed,
        '同一行里的按钮字号档一致%s'
        % ('' if not _mixed else ' —— 参差：%s' % _mixed[:3]))
    _legacy_cap = [w for w in _walk(app.root) if isinstance(w, _ctrl)
                   and 'F_CAPTION' in str(w.cget('font'))]
    chk(not _legacy_cap, '没有控件还挂在 F_CAPTION(8pt) 档（原遗留）')

    # ★ 2026-10-23：按钮固定 width 会**把超长中文裁掉** —— 真机上踩过
    #   「波长标定」只剩"长标定"、hgcheck 的「▶ 执」被切。这里逐颗量：
    #   请求宽 < 文字宽 + 4 ⇒ 判定裁字（不依赖肉眼）。
    import tkinter.font as _tkfont
    _clipped = []
    for _w in _walk(app.root):
        if not isinstance(_w, (tk.Button, tk.Checkbutton, tk.Radiobutton)):
            continue
        try:
            _txt = _w.cget('text')
            if not _txt:
                continue
            _f = _tkfont.Font(root=root, font=_w.cget('font'))
            _need = _f.measure(_txt)
            if _w.winfo_reqwidth() < _need + 4:
                _clipped.append((_txt, _w.winfo_reqwidth(), _need))
        except Exception:                        # noqa: BLE001
            continue
    chk(not _clipped,
        '按钮文字没有被固定宽度裁掉%s'
        % ('' if not _clipped else ' —— 裁字：%s' % _clipped[:4]))
    # 判据自检：造一颗"故意太窄"的按钮，必须被同一条判据抓到
    _bad = tk.Button(root, text=u'波长标定（Hg 253.65）', width=8,
                     font=_tkfont.Font(root=root, size=9).name)
    _bad.pack()
    root.update_idletasks()
    _bf = _tkfont.Font(root=root, font=_bad.cget('font'))
    _bneed = _bf.measure(_bad.cget('text'))
    chk(_bad.winfo_reqwidth() < _bneed + 4,
        '裁字判据本身有效（合成窄按钮 req=%d < 文字 %d）'
        % (_bad.winfo_reqwidth(), _bneed))
    _bad.destroy()

    # ---- 9) Local 手动增压：每次采集登记「本次实际高压」（★ 2026-10-10 fun）----
    print('\n9) Local 手动增压：每次采集登记「本次实际高压」…')
    import json as _json

    def _set_sandbox_hvmode(mode):
        with open(_sp_optics.FILE, 'r', encoding='utf-8') as _f:
            _d = _json.loads(_f.read())
        _d['hv_mode'] = mode
        with open(_sp_optics.FILE, 'w', encoding='utf-8') as _f:
            _f.write(_json.dumps(_d, ensure_ascii=False))

    _hv_sent = []
    app.send = _hv_sent.append
    app.scan_active = False
    app.tscan_active = False
    app.aux_task = ''
    app.pre_last_bad = False
    app.var_gr.set('2')                 # 光栅匹配，避免弹"不匹配"确认框
    try:
        # ① Remote：不登记（命令里 hv_manual=0）
        _set_sandbox_hvmode('remote')
        app.var_hv_manual.set('-1000')
        del _hv_sent[:]
        app.do_scan_start()
        _c1 = _hv_sent[-1] if _hv_sent else ''
        chk('hv_manual=0' in _c1,
            'Remote 模式：不登记（命令 hv_manual=0）｜%s' % (_c1[:92] or '（没发出）'))
        app.scan_active = False
        app._scan_busy(False)

        # ② Local + 界面登记值 → 命令带 hv_manual=-1000
        _set_sandbox_hvmode('local')
        app.var_hv_manual.set('-1000')
        del _hv_sent[:]
        app.do_scan_start()
        _c2 = _hv_sent[-1] if _hv_sent else ''
        chk('hv_manual=-1000' in _c2,
            'Local 模式：界面登记值 → 命令带 hv_manual=-1000｜%s' % (_c2[:92] or '（没发出）'))
        app.scan_active = False
        app._scan_busy(False)

        # ③ Local + 文本框为空 → 一个命令都不发（宁可不跑，也不写假数进数据头）
        app.var_hv_manual.set('')
        del _hv_sent[:]
        app.do_scan_start()
        chk(not _hv_sent, 'Local 模式：文本框为空 → 不发任何命令')

        # ④ Local + 填了非数字 → 同样不发命令
        app.var_hv_manual.set('abc')
        del _hv_sent[:]
        app.do_scan_start()
        chk(not _hv_sent, 'Local 模式：填的不是数字 → 不发命令')

        # ⑤ 时间扫描页同样取界面登记值
        _set_sandbox_hvmode('local')
        app.var_hv_manual.set('-950')
        del _hv_sent[:]
        app.do_tscan_start()
        _c5 = _hv_sent[-1] if _hv_sent else ''
        chk('hv_manual=-950' in _c5,
            '时间扫描页同样登记（命令带 hv_manual=-950）｜%s' % (_c5[:92] or '（没发出）'))
        app.tscan_active = False
        app._tscan_busy(False)

        # ⑥ 暗本底两个入口也登记（基线也要同高压口径才可相减）
        app.var_hv_manual.set('-1000')
        app.aux_task = ''
        del _hv_sent[:]
        app.do_darkbase()
        _c6 = _hv_sent[-1] if _hv_sent else ''
        chk(_c6.startswith('darkbase:') and 'hv_manual=-1000' in _c6,
            '暗本底基线入口登记｜%s' % (_c6[:92] or '（没发出）'))
        app.aux_task = ''
        del _hv_sent[:]
        app.do_darkscan()
        _c7 = _hv_sent[-1] if _hv_sent else ''
        chk(_c7.startswith('darkscan:') and 'hv_manual=-1000' in _c7,
            '暗本底扫描入口登记｜%s' % (_c7[:92] or '（没发出）'))
        app.aux_task = ''

        # ---- ⑧ 新控件确实建出来了（★ 2026-10-20 fun：弹框 → 界面文本框 + 按钮）----
        chk(all(hasattr(app, _a) for _a in
                ('var_hv_manual', 'ent_hv_manual', 'btn_hv_manual', 'lbl_hv_manual')),
            '界面控件：面板实际高压文本框 + 确认默认值按钮 已建出')

        # ---- ⑨ Remote 下置灰（填了也不生效）、Local 下启用 ----
        app.var_hvmode.set('remote')
        app._sync_hv_mode(save=False)
        _st_r = str(app.ent_hv_manual.cget('state'))
        app.var_hvmode.set('local')
        app._sync_hv_mode(save=False)
        _st_l = str(app.ent_hv_manual.cget('state'))
        chk(_st_r == 'disabled' and _st_l == 'normal',
            'Remote 下输入框置灰（%s）、Local 下启用（%s）' % (_st_r, _st_l))

        # ---- ⑩ 「确认默认值」按钮：合法值落盘、超 PMT 上限被拒 ----
        app.var_hv_manual.set('-1000')
        chk(app._do_confirm_hv_manual() is True,
            '确认默认值：合法值 -1000 → 落盘成功')
        _got = _sp_optics.get_hv_manual()
        chk(_got is not None and abs(_got - (-1000.0)) < 1e-6,
            '确认默认值后盘上 hv_manual = %s' % (_got,))
        app.var_hv_manual.set('-99999')
        chk(app._do_confirm_hv_manual() is False,
            '确认默认值：超出 PMT 上限 → 被拒')
        _got2 = _sp_optics.get_hv_manual()
        chk(_got2 is not None and abs(_got2 - (-1000.0)) < 1e-6,
            '超限被拒后盘上仍是 -1000（没被写坏）｜实际 %s' % (_got2,))
        app.var_hv_manual.set('-1000')

        # ---- ⑪ ★ Local 下显示口径：AUX2 与实际高压无关 ⇒ 必须显示**登记值** ----
        #   修前 bug：照 AUX2 换算显示 ⇒ 面板 −1000 V 会显示成"高压 0 V"，
        #   并误报「高压未开，现在测到的全是暗噪声」。
        app.var_hvmode.set('local')
        app._sync_hv_mode(save=False)
        app._fill_sr430({'vals': {'AUX2': '0.000'}, 'hv': 0})
        _aux_txt = str(app.lbl_aux2.cget('text'))
        chk(u'登记值' in _aux_txt and u'-1000' in _aux_txt,
            'Local 下显示登记值而非 AUX2 换算｜%s' % (_aux_txt,))
        _warn_txt = str(app.lbl_hv_state.cget('text'))
        chk(u'Local' in _warn_txt and u'登记值' in _warn_txt,
            'Local 下告警改报登记值（不再误判"高压未开"）｜%s' % (_warn_txt[:56],))
        # Remote 下仍按 AUX2 实测换算显示（不能把这条也改坏）
        app.var_hvmode.set('remote')
        app._sync_hv_mode(save=False)
        app._fill_sr430({'vals': {'AUX2': '7.244'}, 'hv': -1000})
        _aux_txt2 = str(app.lbl_aux2.cget('text'))
        chk(u'高压' in _aux_txt2 and u'-1000' in _aux_txt2,
            'Remote 下仍按 AUX2 换算显示｜%s' % (_aux_txt2,))
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 9 节执行异常：%s' % _e)
        scan_ok = False
    finally:
        # 还原沙箱 mode 与真实路径（本机真实文件一个字节没动过）
        try:
            _set_sandbox_hvmode('remote')
            _sp_optics.FILE = _opt_real
        except Exception:                              # noqa: BLE001
            pass

    # ================= 10) 显示口径收敛：sp_uistate 纯函数单测 =================
    # ★ 2026-10-21：显示口径收进纯函数后的**最大好处** —— 口径可以脱离 Tk 直接断言，
    #   不用真建一个窗口、也不用真的去点按钮。下面这几条正是历史上真坏过、
    #   或最容易被后人改坏的不变式。
    print('\n10) 显示口径（sp_uistate 纯函数，不建窗口即可断言）…')
    _s10 = [True]

    def chk10(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s10[0] = _s10[0] and bool(good)

    try:
        import sp_uistate

        # ① Local 下 AUX2 完全不参与显示（修前 bug：面板 −1000 V 被显示成"高压 0 V"）
        _r = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='local', hv_disk=-1000.0,
                               aux2='0.000', hv_meas=0))
        chk10(u'登记值 -1000 V' in _r['lbl_aux2'][0],
              'Local：AUX2=0 时仍显示登记值｜%s' % (_r['lbl_aux2'][0],))
        chk10(u'未开' not in _r['lbl_hv_state'][0],
              'Local：不因 AUX2=0 误报「高压未开」｜%s' % (_r['lbl_hv_state'][0][:40],))

        # ② Remote 下按 AUX2 实测换算（不能把这条也改坏）
        _r2 = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='remote', aux2='7.244', hv_meas=-1000.0))
        chk10(u'-1000' in _r2['lbl_aux2'][0],
              'Remote：按 AUX2 换算显示｜%s' % (_r2['lbl_aux2'][0],))

        # ③ 还没读过（hv_meas=None）⇒ 不置评："没数据"不等于"高压是 0 V"
        _r3 = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='remote', hv_meas=None))
        chk10(u'未读取' in _r3['lbl_hv_state'][0]
              and u'未开' not in _r3['lbl_hv_state'][0],
              'Remote 未读回 ⇒ 中性"—（未读取）"（不误报未开、也不留空行）｜%r'
              % (_r3['lbl_hv_state'][0],))

        # ④ 校验规则唯一来源（空 / 非数字 / 超限 / 高压恒为负）
        chk10(sp_uistate.hv_field_check('')[0] is False, '校验：空 → 拒')
        chk10(sp_uistate.hv_field_check('abc')[0] is False, '校验：非数字 → 拒')
        chk10(sp_uistate.hv_field_check('-2000')[0] is False, '校验：超 PMT 上限 → 拒')
        _ok4, _v4, _e4 = sp_uistate.hv_field_check('1000')
        chk10(_ok4 and abs(_v4 + 1000.0) < 1e-6,
              '校验：填 1000 也按 −1000 记（高压恒为负）｜%s' % (_v4,))

        # ⑤ 文本框改了但没确认 ⇒ 必须说"尚未确认"（写进数据头的是盘上那个）
        _r5 = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='local', hv_disk=-1000.0,
                               hv_field_raw='-950'))
        chk10(u'尚未确认' in _r5['lbl_hv_manual'][0],
              '文本框 −950 与盘上 −1000 不一致 ⇒ 提示尚未确认｜%s'
              % (_r5['lbl_hv_manual'][0][:46],))

        # ⑥ 渲染结果是**可比较的标量** ⇒ 能直接当差异缓存的签名（幂等的前提）
        _a = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='local', hv_disk=-1000.0))
        _b = sp_uistate.render_hv_mode_region(
            sp_uistate.UiState(hv_mode='local', hv_disk=-1000.0))
        chk10(_a == _b, '同事实 ⇒ 渲染结果可比较（差异缓存靠它省掉重复写控件）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10 节执行异常：%s' % _e)
        _s10[0] = False

    # ---- 10b) P2「单色仪与光路」+ 扫描页光栅提示（render_optics_region）----
    print('\n10b) 光学件区口径（sp_uistate.render_optics_region）…')
    try:
        import sp_uistate as _us
        _ro = _us.render_optics_region
        # ① 光栅匹配：选 2 扫 600~700 → ✅；选 1 → 黄字提醒换片
        _g_ok = _ro(_us.UiState(gr_raw='2', scan_start=600.0, scan_stop=700.0))
        chk10('✅' in _g_ok['lbl_gr_note'][0],
              '光栅 2 扫 600~700 → 匹配 ✅')
        _g_bad = _ro(_us.UiState(gr_raw='1', scan_start=600.0, scan_stop=700.0))
        chk10(_g_bad['lbl_gr_note'][1] == _us.C_WARN
              and '换片' in _g_bad['lbl_gr_note'][0],
              '光栅 1 扫 600~700 → 黄字提醒换片（不硬拦）')
        # ② 「按波长自动换」跨分界 ⇒ 说清"切一次、跨段不可当连续谱"
        _g_sw = _ro(_us.UiState(gr_raw='1', scan_start=300.0, scan_stop=800.0,
                                gr_switch=575.0))
        chk10('自动换' in _g_sw['lbl_gr_note'][0]
              and '不可当一条连续谱' in _g_sw['lbl_gr_note'][0]
              and _g_sw['lbl_gr_note'][1] == _us.C_WARN,
              '自动换跨分界 → 黄字说明代价（切 1 次 + 分界处有台阶）')
        # ③ 不跨分界 ⇒ 绿字说明"均落在光栅 N 高效区"
        _g_ns = _ro(_us.UiState(gr_raw='1', scan_start=600.0, scan_stop=700.0,
                                gr_switch=575.0))
        chk10(_g_ns['lbl_gr_note'][1] == _us.C_OK
              and '不跨分界' in _g_ns['lbl_gr_note'][0],
              '自动换不跨分界 → 绿字（落在光栅 2 高效区）')
        # ④ 光栅没选 / 参数没填好 ⇒ 不置评（空文本，不误报不匹配）
        _g_none = _ro(_us.UiState(gr_raw='', scan_start=None, scan_stop=None))
        chk10(_g_none['lbl_gr_note'][0] == '',
              '光栅未选/参数没填好 ⇒ 空文本不置评')
        # ⑤ var_gr 从 1 改成 2 ⇒ 提示跟着翻盘（★ 轮询修掉的漏刷）
        _g_a = _ro(_us.UiState(gr_raw='1', scan_start=600.0, scan_stop=700.0))
        _g_b = _ro(_us.UiState(gr_raw='2', scan_start=600.0, scan_stop=700.0))
        chk10(_g_a != _g_b, '同一波段换光栅 ⇒ 渲染结果不同（差异缓存能感知）')
        # ⑥ 波长标定三态
        _w_off = _ro(_us.UiState(wl_cal_state={'enabled': False}))
        chk10('未启用' in _w_off['lbl_wl_cal'][0]
              and _w_off['lbl_wl_cal'][1] == _us.C_WARN,
              '波长标定未启用 → 黄字（设波长按标称原值下发）')
        _w_on = _ro(_us.UiState(wl_cal_state={
            'enabled': True, 'updated': '2026-10-19 10:00',
            'grating1': [(1, 0.0), (2, 0.5)], 'grating2': [(1, 0.0)]}))
        chk10('已启用' in _w_on['lbl_wl_cal'][0]
              and '+0.500' in _w_on['lbl_wl_cal'][0],
              '波长标定已启用 → 显示 Δ 范围')
        _w_err = _ro(_us.UiState(wl_cal_err='FileNotFoundError()'))
        chk10('读取失败' in _w_err['lbl_wl_cal'][0]
              and _w_err['lbl_wl_cal'][1] == _us.C_BAD,
              '波长标定读失败 → 红字（不是静默显示旧值）')
        # ⑦ 出口缝三态（不显示 µm 换算，只显示刻度/满量程 + 登记时间）
        _e_empty = _ro(_us.UiState(exit_raw=''))
        chk10(_e_empty['lbl_exit_calc'][0] == '未登记'
              and _e_empty['lbl_exit_calc'][1] == _us.C_WARN,
              '出口缝未登记 → 黄字')
        _e_out = _ro(_us.UiState(exit_raw='999'))
        chk10('超出满量程' in _e_out['lbl_exit_calc'][0]
              and _e_out['lbl_exit_calc'][1] == _us.C_BAD,
              '出口缝刻度超范围 → 红字（请核对旋钮读数）')
        _e_ok = _ro(_us.UiState(exit_raw='150', exit_reg_ts='2026-10-21 09:00'))
        chk10('刻度' in _e_ok['lbl_exit_calc'][0]
              and '150' in _e_ok['lbl_exit_calc'][0]
              and '上次登记' in _e_ok['lbl_exit_calc'][0]
              and 'µm' not in _e_ok['lbl_exit_calc'][0],
              '出口缝正常登记 → 只显示刻度/满量程 + 登记时间（不换算 µm）')
        # ⑧ 判据已搬家：sp_gui 的 grating_fit_note 是 sp_uistate 的转发
        chk10(sp_gui.grating_fit_note is _us.grating_fit_note,
              'sp_gui.grating_fit_note 按名转发自 sp_uistate（无副本）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10b 节执行异常：%s' % _e)
        _s10[0] = False

    # ---- 10c) P3 状态区口径（render_status_region）----
    print('\n10c) 状态区口径（sp_uistate.render_status_region）…')
    try:
        _rs = _us.render_status_region
        _FB = {'mean': 1234.0, 'cv': 2.5, 'n': 30, 'ts': '2026-10-20 22:00'}
        _SB = {'n': 151, 'lo': 400.0, 'hi': 700.0, 'ts': '2026-10-20 22:30'}
        # ① 暗本底三态
        _n = _rs(_us.UiState(bg_sub='none'))
        chk10('不扣' in _n['lbl_bg_note'][0],
              '暗本底 none → 说明写 0（原始计数率）')
        _f = _rs(_us.UiState(bg_sub='fixed', bg_fixed=_FB))
        chk10('1234' in _f['lbl_bg_note'][0] and 'CV 2.5%' in _f['lbl_bg_note'][0]
              and '30' in _f['lbl_bg_note'][0],
              '暗本底 fixed + 有基线 → 显示均值/CV/点数/登记时间')
        _fe = _rs(_us.UiState(bg_sub='fixed', bg_fixed=None))
        chk10('还没有定波长基线' in _fe['lbl_bg_note'][0]
              and _fe['lbl_bg_note'][1] == _us.C_WARN,
              '暗本底 fixed + 无基线 → 黄字引导去测')
        _s = _rs(_us.UiState(bg_sub='scan', bg_scan=_SB, bg_fixed=_FB))
        chk10('151' in _s['lbl_bg_note'][0] and '400~700' in _s['lbl_bg_note'][0]
              and '1234' in _s['lbl_bg_note'][0],
              '暗本底 scan + 有扫描基线 → 附量程与定波长均值')
        _se = _rs(_us.UiState(bg_sub='scan', bg_scan=None))
        chk10('还没有扫描基线' in _se['lbl_bg_note'][0]
              and _se['lbl_bg_note'][1] == _us.C_WARN,
              '暗本底 scan + 无扫描基线 → 黄字（并说明会退回定波长）')
        # ② 底部状态行：跟当前页签对应的流水 + 兜底默认值
        _b1 = _rs(_us.UiState(scan_state_text='波长扫描完成', bottom_tab='scan'))
        chk10(_b1['lbl_bottom_state'][0] == '波长扫描完成'
              and _b1['var_bottom_mode'][0] == '波长扫描',
              '底部行：波长扫描页 → 显示 scan 流水')
        _b2 = _rs(_us.UiState(tscan_state_text='时间扫描中', bottom_tab='tscan'))
        chk10(_b2['lbl_bottom_state'][0] == '时间扫描中'
              and _b2['var_bottom_mode'][0] == '时间扫描',
              '底部行：时间扫描页 → 显示 tscan 流水（切页不串台）')
        _b3 = _rs(_us.UiState(scan_state_text='', bottom_tab='scan'))
        chk10(_b3['lbl_bottom_state'][0] == '未扫描',
              '底部行：波长扫描还没跑过 → 兜底"未扫描"')
        _b4 = _rs(_us.UiState(tscan_state_text='', bottom_tab='tscan'))
        chk10(_b4['lbl_bottom_state'][0] == '未开始',
              '底部行：时间扫描还没跑过 → 兜底"未开始"')
        _b6 = _rs(_us.UiState(bottom_tab='none', scan_state_text='扫到 500 nm'))
        chk10(_b6['lbl_bottom_state'][0] == ''
              and _b6['var_bottom_mode'][0] == '',
              '底部行：非采集页（仪器/工作模式/导出/维护）→ 不显示波长扫描状态')
        # ★ rc56：状态行按严重程度着色（正常灰 / 暂停橙 / 失联失败红）
        _lv = (_us.state_level(u'★ 与常驻服务失联'),
               _us.state_level(u'已暂停'), _us.state_level(u'扫描中'),
               _us.state_level(u''))
        chk10(_lv == ('err', 'warn', 'ok', 'idle'),
              '状态分级纯函数：失联 err / 暂停 warn / 扫描中 ok / 空 idle')
        # ★ rc57：「已请求继续」是正常动作，不能因"已请求"被染成警告色；
        #   「已请求暂停」仍要橙（靠"暂停"命中）。
        _lv2 = (_us.state_level(u'已请求继续'), _us.state_level(u'已请求暂停'))
        chk10(_lv2 == ('ok', 'warn'),
              '状态分级：已请求继续 ok / 已请求暂停 warn')
        _ce = _rs(_us.UiState(scan_state_text=u'★ 与常驻服务失联', bottom_tab='scan'))
        chk10(_ce['lbl_bottom_state'][1] == _us.C_BAD,
              '底部行：失联 → 红字')
        _cw = _rs(_us.UiState(scan_state_text=u'已暂停', bottom_tab='scan'))
        chk10(_cw['lbl_bottom_state'][1] == _us.C_WARN,
              '底部行：暂停 → 橙字')
        _cn = _rs(_us.UiState(scan_state_text=u'扫描中', bottom_tab='scan'))
        chk10(_cn['lbl_bottom_state'][1] == _us.C_SUB,
              '底部行：正常扫描 → 灰字（不抢眼）')
        # ③ 同页签下流水变化 ⇒ 渲染结果可比较（diff 缓存前提）
        _b5 = _rs(_us.UiState(scan_state_text='扫到 500 nm', bottom_tab='scan'))
        chk10(_b1 != _b5, '同页签流水变化 ⇒ 渲染结果不同（diff 能感知）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10c 节执行异常：%s' % _e)
        _s10[0] = False

    # ---- 10d) SR430 同步灯 + 顶栏读数区 + 导出回执灯口径 ----
    # ★ 2026-10-23（UI/UX S4）：顶栏 4 盏状态灯（服务/SR430/单色仪/高压）已删 ——
    #   它们与阶段①灯同源。连接三态改由**阶段①灯**表达，高压数值改由**顶栏读数区**
    #   表达 ⇒ 本节断言对象同步换过去，事实覆盖一条不减。
    print('\n10d) SR430 同步灯/顶栏读数区/导出回执灯口径'
          '（render_sr_state_region / render_topbar_region / render_export_region）…')
    try:
        _rl = _us.render_sr_state_region
        _rt = _us.render_topbar_region
        _rg = _us.render_stage_region
        _re = _us.render_export_region
        # ① 启动阶段（link_on=None）⇒ 两张表都空，一个控件都不写（保持初始文案）
        chk10(_rl(_us.UiState()) == {} and _rt(_us.UiState()) == {},
              'link_on=None（还没连过）→ 两张表都为空，不动任何控件')
        # ② 连接中：只剩 SR430 同步灯（顶栏 4 盏已删）
        _on = _rl(_us.UiState(link_on=True, sr430_on=True, sham_on=True,
                              hv_live=-1000.0, sr_synced=True))
        chk10(_on['lbl_sr_state'][0] == '● 已与仪器同步',
              '读取过且无改动 → 同步灯"已与仪器同步"')
        chk10(sorted(_on) == ['lbl_sr_state'],
              '同步灯表只剩一个键（顶栏 4 盏已删，不留死键）｜%s' % sorted(_on))
        # ③ 顶栏读数区：高压四态（原"高压灯"的事实，改成读数）
        _t1 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_live=-1000.0))
        chk10(_t1['lbl_hv_read'][0] == '高压 -1000 V'
              and _t1['lbl_hv_read'][1] == _us.C_TEXT2,
              '高压读数：|hv|≥20 → 显示伏特数（次一级文字色）')
        _t2 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_live=-5.0))
        chk10(_t2['lbl_hv_read'][0] == '高压 已归零'
              and _t2['lbl_hv_read'][1] == _us.C_IDLE,
              '高压读数：|hv|<20 → "已归零"（未知/空闲色）')
        _t3 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_live=None))
        chk10(_t3['lbl_hv_read'][0] == u'高压 —（未读取）'
              and _t3['lbl_hv_read'][1] == _us.C_IDLE,
              '高压还没推过 ⇒ 中性"—（未读取）"（不留旧值、也不当 0 V）')
        # ③b ★ 2026-10-22：AUX2? 读失败（hv_known=True 而 hv_live=None）
        #   ⇒ 显示"读数失败"黄字。绝不能显示"已归零"——读不到 ≠ 归零。
        _t4 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_live=None,
                              hv_known=True))
        chk10(_t4['lbl_hv_read'][0] == '高压 —（AUX2? 读数失败）'
              and _t4['lbl_hv_read'][1] == _us.C_WARN,
              'AUX2? 读失败 ⇒ "—（读数失败）"黄字（不是"已归零"）')
        _t5 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_live=None,
                              hv_known=False))
        chk10(_t5['lbl_hv_read'][0] == u'高压 —（未读取）',
              '没推过（hv_known=False）⇒ 中性"—（未读取）"（与"读失败"区分开）')
        # ③c ★ Local（面板手动）：不许拿 AUX2 换算，只报登记值并注明"非在线"
        _t6 = _rt(_us.UiState(link_on=True, sr430_on=True, hv_mode='local',
                              hv_disk=-1005.0, hv_live=0.0))
        chk10(u'登记 -1005 V' in _t6['lbl_hv_read'][0]
              and u'非在线' in _t6['lbl_hv_read'][0],
              'Local 下高压读数报登记值并注明"非在线"（不看 AUX2）｜%s'
              % (_t6['lbl_hv_read'][0],))
        # ④ 单色仪 USB 假死单独一档 —— 改由**阶段①灯**表达（顶栏灯已删）
        _tw = _rg(_us.UiState(link_on=True, sham_on=False, sham_err='timeout',
                              active_stage='instruments'))
        chk10(_tw['lbl_stg_instruments'][0] == sp_icons.lamp_char('bad', u'●')
              and _tw['lbl_stg_instruments'][1] == _us.C_BAD
              and u'USB 假死' in _tw['lbl_stage_detail'][0],
              '单色仪未连且原因 timeout → 阶段①灯红 + 明细写"USB 假死（重插 USB）"')
        _tn = _rg(_us.UiState(link_on=True, sham_on=False, sham_err='',
                              active_stage='instruments'))
        chk10(_tn['lbl_stg_instruments'][1] == _us.C_BAD
              and u'USB 假死' not in _tn['lbl_stage_detail'][0]
              and u'单色仪' in _tn['lbl_stage_detail'][0],
              '单色仪未连但无 timeout 原因 → 普通"未连接"（不谎报 USB 假死）')
        # ④b ★ S4：阶段灯 bad ⇒ 序号徽标也变红（顶栏删灯后的显著性补偿）
        chk10(_tw['lbl_idx_instruments'][1] == _us.C_BAD,
              '阶段① bad ⇒ 序号徽标同步变红')
        _okg = _rg(_us.UiState(link_on=True, sr430_on=True, sham_on=True,
                               active_stage='health'))
        chk10(_okg['lbl_idx_health'][1] == _us.C_TEXT
              and _okg['lbl_idx_instruments'][1] == _us.C_MUTED,
              '序号徽标常态色：当前阶段主文字色、其它灰（不抢视线）')
        # ⑤ 断开：同步灯作废 + 读数区整行退场（不擦掉会让人以为服务还在）
        _off = _rl(_us.UiState(link_on=False, link_note='服务已退出',
                               sr430_on=True, sham_on=True,
                               hv_live=-1000.0, sr_synced=True))
        chk10(_off['lbl_sr_state'][0] == u'● 未连接（服务已断开）'
              and _off['lbl_sr_state'][1] == _us.C_BAD,
              '断开 → 同步灯作废（不再显示上次连接时的历史值）')
        _offt = _rt(_us.UiState(link_on=False, link_note='服务已退出',
                                hv_live=-1000.0))
        chk10(u'服务已断开' in _offt['lbl_hv_read'][0]
              and _offt['lbl_hv_read'][0] != u'高压 -1000 V',
              '断开 → 高压读数不显示历史值｜%s' % (_offt['lbl_hv_read'][0],))
        chk10(_offt['lbl_cps'][1] == _us.C_IDLE
              and _offt['lbl_sub'][1] == _us.C_IDLE
              and _offt['lbl_wl'][1] == _us.C_IDLE,
              '断开 → 读数区整行退场（灰字），不冒充有效读数')
        chk10('lbl_read' not in _offt,
              '断开表里没有已删除的 lbl_read（不留死键）')
        # ⑥ SR430 同步灯三态
        _dy = _rl(_us.UiState(link_on=True, sr_dirty=True, sr_synced=True))
        chk10(_dy['lbl_sr_state'][0] == '● 有改动（未应用）'
              and _dy['lbl_sr_state'][1] == _us.C_WARN,
              '有改动未应用 → 同步灯黄字（优先于"已同步"）')
        _nr = _rl(_us.UiState(link_on=True))
        chk10(_nr['lbl_sr_state'][0] == '● 未读取',
              '还没读取过 → 同步灯"未读取"')
        # ⑦ 导出回执灯：状态三态 + 初始 None
        # ★ 2026-10-23（UI/UX S6）：三页各自的灯已删，同一批事实改按 hub 灯断言
        #   （hub 按 export_src 选源 ⇒ 每种类型要显式指定 export_src，覆盖不减）
        _e0 = _re(_us.UiState())
        chk10(_e0['lbl_export_hub'] == (None, None, None),
              '还没跑过 ⇒ 不写控件（保持页面初始文案）')
        _er1 = _re(_us.UiState(export_src='scan', exp_scan='run'))
        _er2 = _re(_us.UiState(export_src='tscan', exp_tscan='ok'))
        chk10(_er1['lbl_export_hub'][0] == '扫描中…'
              and _er2['lbl_export_hub'][0] == '可导出（曲线图 / 数据 / 摘要）',
              '扫描中/完成 ⇒ 导出灯分别显示"扫描中…"/"可导出…"')
        _ei = _re(_us.UiState(export_src='tscan', exp_tscan='insufficient'))
        chk10(_ei['lbl_export_hub'][0] == '数据不足，未生成文件'
              and _ei['lbl_export_hub'][1] == _us.C_WARN,
              '时间扫描有效点不足 ⇒ 黄字"数据不足，未生成文件"')
        # ⑧ 瞬时回执优先，被状态推进覆盖
        _ef = _re(_us.UiState(export_src='scan', exp_scan='ok',
                              exp_flash_scan='已导出曲线图'))
        chk10(_ef['lbl_export_hub'] == ('已导出曲线图', _us.C_OK, None),
              '点过导出 ⇒ 回执优先显示（绿色）')
        chk10(_re(_us.UiState(export_src='scan', exp_scan='ok')) != _ef,
              '回执被下一次状态推进覆盖 ⇒ diff 能感知')
        # ⑧b ★ 2026-10-23 P5：导出页一盏合并灯 = 选中类型的那条事实
        _h1 = _re(_us.UiState(export_src='tscan', exp_tscan='ok'))
        chk10(_h1['lbl_export_hub'][0] == '可导出（曲线图 / 数据 / 摘要）',
              '导出页选中时间扫描 ⇒ 合并灯取 exp_tscan')
        _h2 = _re(_us.UiState(export_src='mon', exp_mon='run'))
        chk10(_h2['lbl_export_hub'][0] == '监测中…',
              '导出页选中光路监测 ⇒ 合并灯取 exp_mon')
        _h3 = _re(_us.UiState(export_src='bogus', exp_scan='ok'))
        chk10(_h3['lbl_export_hub'][0].startswith('可导出'),
              '非法类型（bogus）⇒ 合并灯回落 scan（不抛错）')
        _h4 = _re(_us.UiState(export_src='scan', data_avail={'scan': True}))
        chk10(_h4['lbl_export_hub'][0].startswith('可导出')
              and _h4['lbl_export_hub'][1] == _us.C_OK,
              '没有导出事件但有数据 ⇒ 回执照照样亮"可导出"（与阶段灯同口径）')
        # ⑨ 事实与显示分离：key() 仍是 P1 七元组（新区字段不进签名）
        chk10(len(_us.UiState().key()) == 7,
              'UiState.key() 仍是 P1 七元组（P4 字段不影响签名）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10d 节执行异常：%s' % _e)
        _s10[0] = False

    # ================= 10e) 光路监测全链路（★ 2026-10-21）=================
    # 这一节钉的是 fun 现场反馈的 bug："光路监测开了关不了"。
    # 根因：daemon 的 runner 对**每条**命令都在 finally 发 cmd_end，而 GUI 老判据
    # 把 cmd_end 一律当"启动失败" ⇒ mon:start **成功后**的 cmd_end 把 monitoring
    # 假复位（后端线程还在跑、按钮回开始态，再点只会收到"监测已在运行"）。
    # 修法：后端发明确的状态事件 {'t':'mon'}，GUI 用 _mon_pending 三态区分
    # "启动失败"与"启动成功后的 cmd_end"。
    # ⇒ 下面 ① 就是这条根因的回归守卫：**确认事件到达后，cmd_end 不得复位**。
    print('\n10e) 光路监测全链路（启动确认 / 曲线 / 停止收场 / 预检结账）…')
    _s10e = [True]

    def chk10e(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s10e[0] = _s10e[0] and bool(good)

    try:
        # 复位到"什么都没在跑"（前面各节会留 busy 态），并保证 send 不发真命令
        app.sock = _StubSock()
        app.scan_active = app.tscan_active = False
        app.aux_task = None
        app.pre = {'on': False, 'left': 0, 'vals': []}
        app.monitoring = False
        app._mon_pending = False
        app._exp_mon = None

        # ① 核心回归：mon:start 成功后的 cmd_end **不得**假复位
        #    （顺序保证：同一 socket 顺序 emit ⇒ GUI 必先收到 mon 确认、后收到 cmd_end）
        app.toggle_monitor()
        chk10e(app.monitoring is True and app._mon_pending is True,
               '点「▶ 光路监测」⇒ 本地立即进监测态 + 等后端确认')
        app._handle({'t': 'mon', 'on': True, 'csv': 'gui_monitor_x.csv'})
        app._ev_cmd_end({'cmd': 'mon:start'})
        chk10e(app.monitoring is True and app._mon_pending is False,
               '确认事件后收到 cmd_end ⇒ 仍是监测态（"开了关不了"的守卫）')
        chk10e(app.btn_mon.cget('text') == '■ 停止监测',
               '按钮切到停止态｜%s' % app.btn_mon.cget('text'))

        # ② 读数进曲线：mon_rows 与曲线是同一份数据
        app._handle({'t': 'sample', 'elapsed': 2.5, 'cps': 1000.0,
                     'total': 3000, 'peak_bin': 5, 'peak_bin_idx': 9,
                     'bwth': 14})
        app._handle({'t': 'sample', 'elapsed': 5.0, 'cps': 1200.0,
                     'total': 3600, 'peak_bin': 6, 'peak_bin_idx': 9,
                     'bwth': 14})
        chk10e(app.mon_state.pts == [(2.5, 1000.0), (5.0, 1200.0)],
               '监测读数进 mon 曲线｜%s' % (app.mon_state.pts,))
        chk10e(len(app.mon_rows) == 2
               and app.mon_rows[0][1:] == (1000.0, 3000, 5),
               'mon_rows 与曲线同源（elapsed/cps/total/peak_bin）')

        # ③ x 轴自适应：超出 60 s 就放宽到 max(1.25×, +30 s)
        app._handle({'t': 'sample', 'elapsed': 100.0, 'cps': 1100.0,
                     'total': 3300, 'peak_bin': 5, 'peak_bin_idx': 9,
                     'bwth': 14})
        chk10e(app.mon_state.range == (0.0, 130.0),
               'elapsed=100 ⇒ x 轴放宽到 (0, 130)｜%s' % (app.mon_state.range,))

        # ④ 点停止：本地**立即**回开始态（按钮要立刻回应），曲线保留供导出
        app.toggle_monitor()
        chk10e(app.monitoring is False and app._mon_pending is False
               and app.btn_mon.cget('text') == '▶ 光路监测',
               '点「■ 停止监测」⇒ 本地立即回开始态')
        chk10e(len(app.mon_state.pts) == 3,
               '停止不清曲线（供停止后导出）｜%d 点' % len(app.mon_state.pts))

        # ⑤ 后端停止确认：不走幂等早退 —— 波长/导出灯这些收场信息必须收
        app._handle({'t': 'mon', 'on': False, 'rows': 3, 'peak': 1200.0,
                     'wl': 546.07})
        chk10e(app._mon_wl == 546.07, '停止确认带回波长（摘要用）｜%s' % app._mon_wl)
        chk10e(app._exp_mon == 'ok',
               '有效点 ≥3 ⇒ ok｜%s' % app._exp_mon)

        # ⑤b insufficient 分支：再跑一次但只采 2 点就停（与时间扫描同口径）
        app.toggle_monitor()
        app._handle({'t': 'mon', 'on': True, 'csv': 'gui_monitor_z.csv'})
        for _el, _c in [(1.0, 900.0), (2.0, 950.0)]:
            app._handle({'t': 'sample', 'elapsed': _el, 'cps': _c,
                         'total': int(_c * 3), 'peak_bin': 4, 'peak_bin_idx': 8,
                         'bwth': 14})
        app.toggle_monitor()
        app._handle({'t': 'mon', 'on': False, 'rows': 2, 'peak': 950.0})
        chk10e(app._exp_mon == 'insufficient' and len(app.mon_rows) == 2,
               '有效点不足 3 ⇒ insufficient｜%s' % app._exp_mon)

        # ⑥ 重新监测、采满 3 点再停 ⇒ 可导出
        app.toggle_monitor()
        app._handle({'t': 'mon', 'on': True, 'csv': 'gui_monitor_y.csv'})
        for _i, (_el, _c) in enumerate([(1.0, 900.0), (2.0, 950.0), (3.0, 980.0)]):
            app._handle({'t': 'sample', 'elapsed': _el, 'cps': _c,
                         'total': int(_c * 3), 'peak_bin': 4, 'peak_bin_idx': 8,
                         'bwth': 14})
        app.toggle_monitor()
        app._handle({'t': 'mon', 'on': False, 'rows': 3, 'peak': 980.0,
                     'wl': 546.07})
        chk10e(len(app.mon_rows) == 3 and app._exp_mon == 'ok',
               '满 3 点停止 ⇒ ok｜rows=%d exp=%s'
               % (len(app.mon_rows), app._exp_mon))

        # ⑦ 导出上下文与摘要文本（口径与 tscan 摘要同公式）
        _ctx = app._export_ctx('mon')
        chk10e(_ctx['rows'] is app.mon_rows and _ctx['file'] is None,
               'mon 导出：数据现生成（无落盘文件前提）')
        _txt = app._mon_summary_text(app.mon_rows)
        chk10e(u'光路监测摘要' in _txt and u'546.07' in _txt
               and u'未扣暗本底' in _txt and u'CV' in _txt,
               '摘要含波长/口径说明/CV｜%d 行' % len(_txt.splitlines()))

        # ⑧ 曲线源表：mon 是独立一份（不与扫描/时间扫描共画布）
        _S = app._curve_src('mon')
        chk10e(_S['cv'] is not None and _S['xlabel'] == '时间 (s)'
               and _S['st'] is app.mon_state,
               'mon 曲线源表独立（x=时间，CanvasState 独立）')

        # ⑨ 导出灯三态（sp_uistate 纯函数）
        # ★ 2026-10-23（UI/UX S6）：监测页那盏灯已删 ⇒ 改按 hub 灯断言（export_src='mon'）
        _rm = _us.render_export_region(
            _us.UiState(export_src='mon', exp_mon='run'))
        chk10e(_rm['lbl_export_hub'][0] == u'监测中…',
               '监测中 ⇒ 灯显"监测中…"｜%s' % (_rm['lbl_export_hub'][0],))
        _ri = _us.render_export_region(
            _us.UiState(export_src='mon', exp_mon='insufficient'))
        chk10e(_ri['lbl_export_hub'][0] == u'数据不足，未生成文件'
               and _ri['lbl_export_hub'][1] == _us.C_WARN,
               '数据不足 ⇒ 黄字')
        _rn = _us.render_export_region(_us.UiState(export_src='mon'))
        chk10e(_rn['lbl_export_hub'] == (None, None, None),
               '没跑过 ⇒ 不写控件（保持页面初始文案）')

        # ⑩ 预检修复（同一次改的存量 bug）：once 的 cmd_end 用 _pre_live 结账
        app.pre = {'on': True, 'left': 5, 'vals': []}
        app._pre_live = 0
        app._handle({'t': 'sample', 'elapsed': 1.0, 'cps': 100.0,
                     'total': 130, 'peak_bin': 3, 'peak_bin_idx': 5, 'bwth': 14})
        app._ev_cmd_end({'cmd': 'once'})
        chk10e(app.pre['on'] is True and app._pre_live == 0,
               '第 1 次读数的 cmd_end 只结账，不打断预检（_pre_live）')
        app._ev_cmd_end({'cmd': 'once'})
        chk10e(app.pre['on'] is False,
               '没有新读数却来的 cmd_end ⇒ 才判失败复位')

        # ⑪ 兜底方向：后端**没发**确认（启动失败/老后端）⇒ cmd_end 必须能复位
        app.toggle_monitor()
        chk10e(app.monitoring is True and app._mon_pending is True,
               '再次启动 ⇒ _mon_pending 置位')
        app._ev_cmd_end({'cmd': 'mon:start'})
        chk10e(app.monitoring is False and app._mon_pending is False
               and app.btn_mon.cget('text') == '▶ 光路监测',
               '没等到确认 ⇒ cmd_end 兜底复位（不卡在"监测中"）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10e 节执行异常：%r' % _e)
        _s10e[0] = False

    # ---- 10f：完成凭证 fallback（★ 2026-10-22 P2，方案 6.4）----
    #     overnight 场景：GUI 关着扫完 ⇒ 内存无记录 ⇒ 重开后「导出全套」
    #     _export_ctx 先读最近的 _done.json + 主 CSV 重建，然后才判"没有数据"。
    print('\n10f) 完成凭证 fallback：GUI 重启后 overnight 数据可导出 …')
    _s10f = [True]

    def chk10f(cond, msg):
        if cond:
            print('   ✅ %s' % msg)
        else:
            print('   ✗ %s' % msg)
            _s10f[0] = False
    try:
        import tempfile as _tf
        import sp_curve as _spc
        _d = _tf.mkdtemp(prefix='gui_smoke_done_')
        _csv = os.path.join(_d, 'spectrum_200-204nm_step2nm_bwth14_20261022093000.csv')
        with open(_csv, 'w', encoding='utf-8') as _f:
            _f.write('# 波长扫描  2026-10-22  HV=-1005V\n')
            _f.write('wavelength,cps,cps_bg_sub\n')
            for _i, _wl in enumerate((200.0, 202.0, 204.0)):
                _f.write('%.4f,%.1f,%.1f\n' % (_wl, 100.0 + 10 * _i, 100.0 + 10 * _i))
        with open(os.path.splitext(_csv)[0] + '_done.json', 'w',
                  encoding='utf-8') as _f:
            json.dump({'file': _csv, 'points': 3, 'fail': 0, 'peak_nm': 204.0,
                       'peak_cps': 120.0, 'written_at': '2026-10-22 09:35:00'},
                      _f, ensure_ascii=False)
        _real_csvdir = sp_gui.CSV_DIR
        sp_gui.CSV_DIR = _d
        app.scan_state = _spc.CurveState()          # 模拟 GUI 重启（内存无记录）
        _ctx = app._export_ctx('scan')
        chk10f(_ctx['file'] == _csv,
               'fallback 定位到凭证指向的主 CSV｜%s' % (_ctx['file'],))
        chk10f(len(_ctx['pts']) == 3 and _ctx['pts'][0] == (200.0, 100.0),
               '曲线点从主 CSV 重建（3 点，首点值对）｜%d 点'
               % len(_ctx['pts']))
        chk10f(_ctx['meta'].get('points') == 3 and _ctx['meta'].get('peak_nm') == 204.0,
               'meta 从凭证读取（points/peak_nm）')
        # 空目录（没有凭证）⇒ 不炸、file=None（调用方按"没有数据"处理）
        _d2 = _tf.mkdtemp(prefix='gui_smoke_nodone_')
        sp_gui.CSV_DIR = _d2
        app.scan_state = _spc.CurveState()
        _ctx2 = app._export_ctx('scan')
        chk10f(_ctx2['file'] is None and _ctx2['pts'] == [],
               '无凭证时不炸、按"没有数据"处理')
        sp_gui.CSV_DIR = _real_csvdir
        app.scan_state = _spc.CurveState()
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10f 节执行异常：%r' % _e)
        _s10f[0] = False

    # ---- 10g：批量补导出（★ 2026-10-22 P3）：缺件补上、已有不碰 ----
    print('\n10g) 批量补导出：缺件补齐，已有件一律不覆盖 …')
    _s10g = [True]

    def chk10g(cond, msg):
        if cond:
            print('   ✅ %s' % msg)
        else:
            print('   ✗ %s' % msg)
            _s10g[0] = False
    try:
        import tempfile as _tf
        import sp_curve as _spc
        _d3 = _tf.mkdtemp(prefix='gui_smoke_backfill_')

        def _mk_csv(name, wls):
            p = os.path.join(_d3, name)
            with open(p, 'w', encoding='utf-8') as _f:
                _f.write('# 波长扫描  2026-10-22  HV=-1005V  BWTH=14\n')
                _f.write('# 触发模式=内部AUX1(模式B)  start=200.0000 '
                         'stop=204.0000 step=2.0000 nrec=1\n')
                _f.write('# bg_mode=none bg_at_start=12.0\n')
                _f.write('wavelength,cps,cps_bg_sub\n')
                for _wl in wls:
                    _f.write('%.4f,%.1f,%.1f\n' % (_wl, 100.0, 88.0))
            return p
        _a = _mk_csv('spectrum_200-204nm_step2nm_bwth14_20261022093000.csv',
                     (200.0, 202.0, 204.0))                 # 缺全部三件
        _b = _mk_csv('spectrum_400-404nm_step2nm_bwth14_20261022100000.csv',
                     (400.0, 402.0, 404.0))                 # 三件齐全
        _b_stem = os.path.splitext(_b)[0]
        for _suf, _mk in ((u'_曲线.svg', 'EXISTING-SVG'),
                          (u'_摘要.txt', 'EXISTING-TXT'),
                          (u'_excel.csv', 'EXISTING-CSV')):
            with open(_b_stem + _suf, 'w', encoding='utf-8') as _f:
                _f.write(_mk)                            # 三件齐全，全打标记
        _a_stem = os.path.splitext(_a)[0]
        with open(_a_stem + '_done.json', 'w', encoding='utf-8') as _f:
            json.dump({'file': _a, 'points': 3, 'fail': 0, 'skip': 0,
                       'elapsed_s': 4.8, 'peak_nm': 204.0, 'peak_cps': 100.0,
                       'written_at': '2026-10-22 09:35:00'}, _f)
        _real_csvdir = sp_gui.CSV_DIR
        sp_gui.CSV_DIR = _d3
        app.scan_state = _spc.CurveState()
        app.do_backfill_exports()
        chk10g(os.path.exists(_a_stem + u'_曲线.svg')
               and os.path.exists(_a_stem + u'_摘要.txt')
               and os.path.exists(_a_stem + u'_excel.csv'),
               '缺三件的主数据补齐（曲线/摘要/Excel）')
        with open(_b_stem + u'_曲线.svg', encoding='utf-8') as _f:
            chk10g(_f.read() == 'EXISTING-SVG',
                   '已有一套的 SVG 未被覆盖（内容原样）')
        with open(_b_stem + u'_摘要.txt', encoding='utf-8') as _f:
            _tb = _f.read()
        with open(_b_stem + u'_excel.csv', encoding='utf-8') as _f:
            _eb = _f.read()
        chk10g(_tb == 'EXISTING-TXT' and _eb == 'EXISTING-CSV',
               '已有一套的摘要/Excel 也原样未动')
        # 摘要里 bwth/bg 从 CSV 条件头补上（凭证没带的字段）
        with open(_a_stem + u'_摘要.txt', encoding='utf-8') as _f:
            _t = _f.read()
        chk10g('BWTH    ：14' in _t and '12' in _t,
               '摘要 meta 从 CSV 条件头补 bwth/bg')
        # 再点一次：没有缺件 ⇒ 不动任何文件
        app.do_backfill_exports()
        chk10g(os.path.exists(_a_stem + u'_曲线.svg')
               and not os.path.exists(_a_stem + u'_曲线_2.svg'),
               '无缺件时再点不产生副本（unique_path 不触发）')
        sp_gui.CSV_DIR = _real_csvdir
        app.scan_state = _spc.CurveState()
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10g 节执行异常：%r' % _e)
        _s10g[0] = False

    # ---- 10h：单一占用者 + 唯一控制分派（★ 2026-10-22 S1，方案第三章）----
    #     _acquirer()：五状态位单一归约；_task_control(action)：运行中控制唯一
    #     分派（页面按钮/底部按钮全走它，一条迁移一份代码）。
    print('\n10h) 单一占用者 _acquirer + 唯一分派 _task_control …')
    _s10h = [True]

    def chk10h(cond, msg):
        if cond:
            print('   ✅ %s' % msg)
        else:
            print('   ✗ %s' % msg)
            _s10h[0] = False
    try:
        import sp_curve as _spc
        app.scan_state = _spc.CurveState()
        app.tscan_state = _spc.CurveState()
        # ① 六态归约（每个标志单独置位，互斥由启动闸门保证）
        app.scan_active = app.tscan_active = app.monitoring = False
        app.pre = {'on': False, 'left': 0, 'vals': []}
        app.aux_task = None
        chk10h(app._acquirer() == 'idle', '全清 ⇒ idle')
        app.scan_active = True
        chk10h(app._acquirer() == 'scan', 'scan_active ⇒ scan')
        app.scan_active = False
        app.tscan_active = True
        chk10h(app._acquirer() == 'tscan', 'tscan_active ⇒ tscan')
        app.tscan_active = False
        app.monitoring = True
        chk10h(app._acquirer() == 'mon', 'monitoring ⇒ mon')
        app.monitoring = False
        app.pre['on'] = True
        chk10h(app._acquirer() == 'pre', 'pre.on ⇒ pre')
        app.pre['on'] = False
        app.aux_task = u'波长标定'
        chk10h(app._acquirer() == 'aux', 'aux_task ⇒ aux')
        # ② _instr_busy 基于占用者（中文名 + exclude 语义不变）
        _b, _w = app._instr_busy()
        chk10h(_b is True and _w == u'波长标定', '_instr_busy aux ⇒ (True, 波长标定)')
        _b2, _w2 = app._instr_busy(exclude=('aux',))
        chk10h(_b2 is False and _w2 == '', '_instr_busy(exclude=aux) ⇒ 不忙')
        app.aux_task = None
        _b3, _w3 = app._instr_busy()
        chk10h(_b3 is False, 'idle ⇒ _instr_busy 不忙')
        # ③ _task_control 三动作分派目标（替换动作实现方法记录调用）
        app.scan_active = True
        _hits = []
        _orig_pause, _orig_cancel, _orig_term = (app.do_scan_pause,
                                                 app.do_scan_cancel,
                                                 app.do_scan_terminate)
        app.do_scan_pause = lambda: _hits.append('scan:pause')
        app.do_scan_cancel = lambda: _hits.append('scan:cancel')
        app.do_scan_terminate = lambda: _hits.append('scan:terminate')
        app._task_control('pause')
        app._task_control('cancel')
        app._task_control('terminate')
        chk10h(_hits == ['scan:pause', 'scan:cancel', 'scan:terminate'],
               'scan 占用时三动作全分派到 scan 的实现｜%r' % (_hits,))
        app.do_scan_pause, app.do_scan_cancel = _orig_pause, _orig_cancel
        app.do_scan_terminate = _orig_term
        # tscan 占用 ⇒ 分派到 tscan 实现
        app.scan_active = False
        app.tscan_active = True
        _hits2 = []
        app.do_tscan_pause = lambda: _hits2.append('tscan:pause')
        app.do_tscan_cancel = lambda: _hits2.append('tscan:cancel')
        app.do_tscan_terminate = lambda: _hits2.append('tscan:terminate')
        app._task_control('cancel')
        chk10h(_hits2 == ['tscan:cancel'], 'tscan 占用时 cancel 分派到 tscan 实现')
        # idle ⇒ 不调任何动作实现（只 warn），不炸
        app.tscan_active = False
        _hits3 = []
        app.do_scan_cancel = lambda: _hits3.append('x')
        app.do_tscan_cancel = lambda: _hits3.append('y')
        app._task_control('cancel')
        app._task_control('pause')
        app._task_control('terminate')
        chk10h(_hits3 == [], 'idle 时三动作都不分派（只记 warn，不炸）')
        app.do_scan_cancel = _orig_cancel
        app.scan_active = app.tscan_active = app.monitoring = False
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10h 节执行异常：%r' % _e)
        _s10h[0] = False

    # ---- 10i：hgcheck 命令串（★ 2026-10-23 真机 bug 回归）----
    #     真机实测：`lines=` 用逗号会被后端 parse_kv 当 kv 分隔符，8 条线被
    #     吃成 1 条且无任何报错。现在抽成纯函数 hgcheck_cmd() 并在此钉死：
    #     ① 分隔符必须是分号；② 条数不能少；③ hv_manual 可选拼接。
    print('\n10i) hgcheck 命令串：分号分隔 + 条数不减 + hv_manual …')
    _s10i = [True]

    def chk10i(cond, msg):
        print('   %s %s' % ('✅' if cond else '❌', msg))
        if not cond:
            _s10i[0] = False
    try:
        _L8 = ('253.652,313.155,365.015,404.656,435.833,546.074,'
               '576.960,579.066')
        _c8 = sp_gui.hgcheck_cmd(_L8, hv_manual=-1005)
        chk10i(_c8.startswith('hgcheck:lines=253.652;313.155;365.015;'
                              '404.656;435.833;546.074;576.960;579.066,'),
               '8 条线全部用分号拼进命令（逗号会被后端吃掉）')
        chk10i('span=0.8,step=0.05,nrec=1' in _c8 and 'hv_manual=-1005' in _c8,
               '默认参数与 hv_manual 都在命令里')
        chk10i(',' not in _c8.split('lines=', 1)[1].rsplit(',span=', 1)[0],
               'lines 值内部不含逗号（这是被吃的根源）')
        _c2 = sp_gui.hgcheck_cmd('253.652;546.074')
        chk10i(_c2 == 'hgcheck:lines=253.652;546.074,span=0.8,step=0.05,'
                      'nrec=1', '不给 hv_manual 时不拼该项')
        chk10i(sp_gui.hgcheck_cmd('') == 'hgcheck:lines=,span=0.8,step=0.05,'
                                          'nrec=1', '空线表不炸（后端会报"没给目标谱线"）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10i 节执行异常：%r' % _e)
        _s10i[0] = False

    # ---- 10i2：accept 命令串（★ 2026-10-24 L4 验收测试）----
    #     钉三件事：① 界面当前值原样下发（验收的意义就是"按现在这套设置判"）；
    #     ② 没填的项**不发键**（后端据此判"未判定"，不猜数）；
    #     ③ 可选参数只在有值时出现。
    print('\n10i2) accept 命令串：当前设置原样下发 + 缺项不发键')
    _s10i2 = [True]

    def chk10i2(cond, msg):
        print('   %s %s' % ('✅' if cond else '❌', msg))
        if not cond:
            _s10i2[0] = False
    try:
        _ca = sp_gui.accept_cmd(600, 700, 0.1, nrec=1, bwth=-1, bg='scan')
        chk10i2(_ca == 'accept:lo=600,hi=700,step=0.1,nrec=1,bwth=-1,bg=scan',
                '必发项一个不少：%s' % _ca)
        chk10i2('last_cps' not in _ca and 'fwhm_ref' not in _ca
                and 'gr_switch' not in _ca,
                '没给的可选项一律不发键（后端据此判"未判定"）')
        _cb = sp_gui.accept_cmd(400, 800, 2, nrec=3, bwth=14, bg='fixed',
                               gr_switch=575, last_cps=81234.0,
                               fwhm_ref=0.34)
        chk10i2('gr_switch=575' in _cb and 'last_cps=81234' in _cb
                and 'fwhm_ref=0.34' in _cb and 'nrec=3' in _cb
                and 'bwth=14' in _cb,
                '有值的可选项都拼上：%s' % _cb)
        _cc = sp_gui.accept_cmd(None, None, None, bg='none')
        chk10i2(_cc == 'accept:nrec=1,bwth=-1,bg=none',
                '起止/步长都没填 ⇒ 只发必发项，让后端判"没填好"：%s' % _cc)
        # gr_switch=0（不自动换栅）与 None 同口径：不发
        chk10i2('gr_switch' not in sp_gui.accept_cmd(600, 700, 0.1,
                                                     gr_switch=0.0),
                'gr_switch=0 视为"不自动换"，不发键')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10i2 节执行异常：%r' % _e)
        _s10i2[0] = False

    # ---- 10i3：顶栏「当前 nm」四路收口（★ 2026-10-24 T6）----
    #     顶栏 nm 必须是**仪器实际波长**（不是界面输入框的值）。钉四件事：
    #     ① 时间扫描 sample.wl / 手动设波长 log / wl:state 轮询回报都更新它；
    #     ② 这些回报**不碰**「单色仪与光路」页输入框（轮询会每 2.5 s 来一次，
    #        用户正在波长框里打字，被冲掉一次就罢了）；
    #     ③ 拿不到合理数值时不写假数（None/'' 原样返回）；
    #     ④ 格式 %.4g（487.3 nm，不是 487.30000001 nm）。
    print('\n10i3) 顶栏当前 nm：四路喂入 + 不碰输入框 + 不写假数')
    _s10i3 = [True]

    def chk10i3(cond, msg):
        print('   %s %s' % ('✅' if cond else '❌', msg))
        if not cond:
            _s10i3[0] = False
    try:
        app.var_wl.set('500')              # 输入框里的旧值（等着被冲的受害者）
        app._handle({'t': 'sample', 'kind': 'tscan', 'elapsed': 1.0, 'i': 1,
                     'n': 5, 'wl': 487.3, 'cps': 1000, 'cps_net': 900,
                     'total': 1370, 'bwth': 14})
        chk10i3(app.lbl_wl.cget('text') == u'当前 487.3 nm',
                '时间扫描 sample.wl → 顶栏 nm｜%s' % app.lbl_wl.cget('text'))
        chk10i3(app.var_wl.get() == '500',
                '采样回报不碰单色仪页波长输入框（用户打字不被冲）')
        app._handle({'t': 'log', 'msg': u'波长 → 253.7 nm'})
        chk10i3(app.lbl_wl.cget('text') == u'当前 253.7 nm',
                '手动设波长 log → 顶栏 nm（不等下一轮轮询）')
        app._handle({'t': 'wl', 'wl': 700.5})
        chk10i3(app.lbl_wl.cget('text') == u'当前 700.5 nm',
                'wl:state 轮询回报 → 顶栏 nm｜%s' % app.lbl_wl.cget('text'))
        chk10i3(app.var_wl.get() == '500',
                '轮询回报同样不碰输入框')
        app._handle({'t': 'wl', 'wl': None})
        chk10i3(app.lbl_wl.cget('text') == u'当前 700.5 nm',
                '拿不到数值时保持上次值（不写 0 nm 假数）')
        # ★ rc78：任务忙时不发 wl:state（否则长扫描会把它塞满 daemon 队列）
        _old_send_i3 = app.send
        _old_after_i3 = app.root.after
        _old_sock_i3 = app.sock
        _old_lost_i3 = app._sock_lost
        _old_sham_i3 = app._stat_sham
        _old_busy_i3 = app._instr_busy
        _sent_i3 = []
        app.send = _sent_i3.append
        app.root.after = lambda *a, **k: None   # 不续排轮询链
        app.sock = object()
        app._sock_lost = False
        app._stat_sham = True
        try:
            app._instr_busy = lambda *a, **k: (True, u'扫描')
            app._wl_poll_tick()
            _busy_sent = list(_sent_i3)
            app._instr_busy = lambda *a, **k: (False, u'')
            app._wl_poll_tick()
            _idle_sent = list(_sent_i3)
        finally:
            app.send = _old_send_i3
            app.root.after = _old_after_i3
            app.sock = _old_sock_i3
            app._sock_lost = _old_lost_i3
            app._stat_sham = _old_sham_i3
            app._instr_busy = _old_busy_i3
        chk10i3(not _busy_sent and _idle_sent == ['wl:state'],
                '任务忙时不发 wl:state，空闲时恢复轮询（%r / %r）'
                % (_busy_sent, _idle_sent))
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10i3 节执行异常：%r' % _e)
        _s10i3[0] = False

    # ---- 10j：hgcheck 红外扩展档（★ 2026-10-23 fun：增线到红外区）----
    #     预置第四档是 Ar I 线（763.511/794.818/811.531/840.821），不是 Hg 线。
    #     这里钉死三件事：① 档位存在且 group='ar'；② 命令串仍是分号；
    #     ③ 波长全部落在 700~900 nm（R928 可用区间，超出就是白扫）。
    print('\n10j) hgcheck 红外扩展档：Ar 线预置 + 分号 + 波长区间 …')
    _s10j = [True]

    def chk10j(cond, msg):
        print('   %s %s' % ('✅' if cond else '❌', msg))
        if not cond:
            _s10j[0] = False
    try:
        # ★ 2026-10-23 fun 报「红外扩展点了没反应」⇒ 这里改成**真实点击路径**
        #   回归：造 App 实例 → 选档 → 点按钮 → 看命令有没有发出去。
        #   （旧版只查源码字符串，恰恰没查"点了到底发不发"。）
        _sent = []
        app.send = lambda c: _sent.append(c)
        _mb = sp_gui.messagebox
        _mb.askokcancel = lambda *a, **k: True
        app._ask_hv_manual = lambda *a, **k: (True, -1005.0)
        _pres = app._HG_PRESETS
        chk10j(len(_pres) == 4, '预置四档都在（4/6/8 线 + 红外扩展）')
        for _p in _pres:
            chk10j(all(_k in _p for _k in
                       ('key', 'label', 'group', 'lines', 'note', 'mins')),
                   '档位「%s」结构完整（key/label/group/lines/note/mins）'
                   % _p.get('label'))
        _ar = [p for p in _pres if p.get('group') == 'ar']
        chk10j(len(_ar) == 1 and len(_ar[0]['lines']) == 4,
               '红外扩展档存在且 4 条 Ar 线')
        if _ar:
            chk10j(all(700 < float(w) < 900 for w in _ar[0]['lines']),
                   '4 条波长全部落在 700~900 nm（R928 响应可用区间）')
        # 逐档真实点击
        for _p in _pres:
            app._hg_var.set(_p['key'])
            app._on_hg_preset()
            _n0 = len(_sent)
            try:
                app.do_hgcheck()
            except Exception as _e:                # noqa: BLE001
                chk10j(False, '档位「%s」点按钮抛异常：%r' % (_p.get('label'), _e))
                app.aux_task = None
                continue
            app.aux_task = None       # 清掉"仪器忙"，下一档才跑得起来
            if len(_sent) == _n0:
                chk10j(False, '档位「%s」点了没下发命令' % _p.get('label'))
                continue
            _cmd = _sent[-1]
            _want = 'hgcheck:lines=' + ';'.join(_p['lines'])
            chk10j(_cmd.startswith(_want),
                   '档位「%s」下发的线表与所选一致' % _p.get('label'))
        # 明细区：逐条列出名称 + 将要下发的指令
        app._hg_var.set('ar4')
        app._on_hg_preset()
        _det = app.txt_hg_detail.get('1.0', 'end')
        chk10j(u'840.821 nm' in _det and u'Ar I' in _det,
               '明细区逐条列出近红外线名与来源')
        chk10j(u'将下发：' in _det and u'763.511;794.818' in _det,
               '明细区显示将要下发的命令原文（参数是否传对一眼可见）')
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10j 节执行异常：%r' % _e)
        _s10j[0] = False

    # ---- 10k) P3 阶段灯口径（★ 2026-10-23）----
    print()
    print('10k) 阶段灯口径（render_stage_region）…')
    _s10k = [True]

    def chk10k(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s10k[0] = _s10k[0] and bool(good)

    try:
        _rsg = _us.render_stage_region
        # ① 启动未连过：仪器灯 ○ 灰，明细说"还没连过"
        _g = _rsg(_us.UiState(active_stage='instruments'))
        chk10k(_g['lbl_stg_instruments'] == (sp_icons.lamp_char('idle', '○'), _us.C_IDLE, None)
               and u'还没连过' in _g['lbl_stage_detail'][0],
               '未连过 ⇒ 仪器灯 ○ 灰 + "还没连过"')
        # ② 两机都连上：● 绿
        _g = _rsg(_us.UiState(link_on=True, sr430_on=True, sham_on=True,
                              active_stage='instruments'))
        chk10k(_g['lbl_stg_instruments'] == (sp_icons.lamp_char('ok', '●'), _us.C_OK, None)
               and u'均已连接' in _g['lbl_stage_detail'][0],
               'SR430 + 单色仪都连上 ⇒ ● 绿')
        # ③ 单色仪 USB 假死：● 红 + 重插提示
        _g = _rsg(_us.UiState(link_on=True, sr430_on=True, sham_on=False,
                              sham_err='timeout'))
        chk10k(_g['lbl_stg_instruments'] == (sp_icons.lamp_char('bad', '●'), _us.C_BAD, None)
               and u'USB 假死' in _g['lbl_stage_detail'][0],
               '单色仪 timeout ⇒ ● 红 + "USB 假死"')
        # ④ 工作模式三态
        _g = _rsg(_us.UiState(active_stage='workmode'))
        chk10k(_g['lbl_stg_workmode'] == (sp_icons.lamp_char('idle', '○'), _us.C_IDLE, None),
               '工作模式未登记 ⇒ ○ 灰')
        _g = _rsg(_us.UiState(active_stage='workmode',
                              reg_ts='2026-10-23 10:00'))
        chk10k(_g['lbl_stg_workmode'] == (sp_icons.lamp_char('ok', '●'), _us.C_OK, None)
               and u'已登记' in _g['lbl_stage_detail'][0],
               '工作模式已登记 ⇒ ● 绿')
        _g = _rsg(_us.UiState(active_stage='workmode', hv_mode='local'))
        chk10k(_g['lbl_stg_workmode'] == (sp_icons.lamp_char('warn', '⚠'), _us.C_WARN, None),
               'Local 未登记实际高压 ⇒ ⚠ 橙')
        # ⑤ 采集：进行中 > 有数据 > 暂无
        _g = _rsg(_us.UiState(link_on=True, scan_active=True,
                              active_stage='acquire'))
        chk10k(_g['lbl_stg_acquire'] == (sp_icons.lamp_char('ok', '●'), _us.C_OK, None)
               and u'进行中' in _g['lbl_stage_detail'][0],
               '采集进行中 ⇒ ● 绿 + "进行中"')
        _g = _rsg(_us.UiState(link_on=True, active_stage='acquire',
                              data_avail={'scan': True, 'mon': True}))
        chk10k(u'有数据' in _g['lbl_stage_detail'][0]
               and u'波长扫描' in _g['lbl_stage_detail'][0],
               '有数据 ⇒ 明细列出数据类型')
        _g = _rsg(_us.UiState(link_on=True, active_stage='acquire'))
        chk10k(_g['lbl_stg_acquire'] == (sp_icons.lamp_char('idle', '○'), _us.C_IDLE, None),
               '没跑过也没有数据 ⇒ ○ 灰')
        # ⑥ 断开 + 有数据：仪器红、导出绿（导出不依赖服务）
        _g = _rsg(_us.UiState(link_on=False, link_note='socket EOF',
                              data_avail={'scan': True},
                              active_stage='export'))
        chk10k(_g['lbl_stg_instruments'] == (sp_icons.lamp_char('bad', '●'), _us.C_BAD, None)
               and _g['lbl_stg_export'] == (sp_icons.lamp_char('ok', '●'), _us.C_OK, None),
               '断开 + 有数据 ⇒ 仪器红 / 导出绿')
        # ⑦ 维护阶段不装灯
        _g = _rsg(_us.UiState(active_stage='maintain'))
        chk10k(_g['lbl_stg_maintain'] == (sp_icons.lamp_char('none', '—'), _us.C_IDLE, None)
               and u'常驻' in _g['lbl_stage_detail'][0],
               '维护阶段 ⇒ — 灰 + "常驻"')
        # ⑧ 明细跟随当前阶段
        _g1 = _rsg(_us.UiState(active_stage='instruments', link_on=True,
                               sr430_on=True, sham_on=True))
        _g2 = _rsg(_us.UiState(active_stage='export', link_on=True,
                               sr430_on=True, sham_on=True,
                               data_avail={'scan': True}))
        chk10k(_g1['lbl_stage_detail'][0] != _g2['lbl_stage_detail'][0],
               '当前阶段的明细随 active_stage 变')
        # ⑨ 启动数据可用性：完成凭证（隔离目录，避免读到别的测试文件）
        _av_tmp = _tempfile.mkdtemp(prefix='gui_smoke_avail_')
        _csv_old = sp_gui.CSV_DIR
        sp_gui.CSV_DIR = _av_tmp
        try:
            _fake_csv = os.path.join(_av_tmp, 'spectrum_smoke.csv')
            _fake_done = os.path.join(_av_tmp, 'spectrum_smoke_done.json')
            with open(_fake_csv, 'w', encoding='utf-8') as _f:
                _f.write('wavelength_nm,cps')
                _f.write(chr(10))
                _f.write('500.0,1')
                _f.write(chr(10))
            with open(_fake_done, 'w', encoding='utf-8') as _f:
                json.dump({'file': _fake_csv,
                           'written_at': '2099-01-01 00:00:00'}, _f)
            app._data_avail['scan'] = False
            app._refresh_data_avail()
            chk10k(app._data_avail['scan'] is True,
                   '完成凭证在 ⇒ 启动时判定有数据')
            os.remove(_fake_csv)
            os.remove(_fake_done)
            app._refresh_data_avail()
            chk10k(app._data_avail['scan'] is False,
                   '凭证/主文件不在 ⇒ 判定无数据')
        finally:
            sp_gui.CSV_DIR = _csv_old
            app._data_avail['scan'] = False
            app._render_stage_region()
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10k 节执行异常：%r' % _e)
        _s10k[0] = False

    # ---- 10l) P4 测试口径（check_item / 四维 / 报告 / 阶段灯）----
    print()
    print('10l) 测试口径（check_item / 四维 / 报告 / 阶段灯）…')
    _s10l = [True]

    def chk10l(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s10l[0] = _s10l[0] and bool(good)

    try:
        _ci = _us.check_item
        # ① 维度归属 / 高压与 BWTH 的判定口径
        chk10l(_ci(u'光栅', u'1', True)['dimension'] == 'optics',
               '光栅归"光路"维度')
        chk10l(_ci(u'鉴别器阈值', u'-0.002', True)['dimension'] == 'control',
               'SR430 参数归"控制"维度')
        _hv0 = _ci(u'高压', u'0 V [已归零]', True)
        chk10l(_hv0['ok'] is False and _hv0['severity'] == 'warn',
               '高压 0 V（后端判安全）⇒ 测试记异常但不阻断')
        _bw = _ci(u'Bin 宽度档', u'14 ← 扫描默认用 14（提速配置）属正常', False)
        chk10l(_bw['ok'] is True and u'默认档' in _bw['note'],
               'BWTH=14（后端注明属正常）⇒ 不记异常')
        # ② 校准维度：启用 / 未启用 / 缺基线
        _cal = {'enabled': True, 'updated': '2026-10-19',
                'grating1': [[253.65, -0.003]], 'grating2': [[576.96, 0.091]]}
        _c1 = _us.calibration_items(_us.UiState(wl_cal_state=_cal,
                                                 bg_sub='none'))
        chk10l(len(_c1) == 2 and all(x['ok'] is True for x in _c1),
               '校准：标定已启用 + 不扣本底 ⇒ 2 项全通过')
        _c2 = _us.calibration_items(_us.UiState(
            wl_cal_state={'enabled': False, 'updated': 'x'},
            bg_sub='fixed', bg_fixed=None))
        chk10l(len(_c2) == 2 and all(x['ok'] is False for x in _c2),
               '校准：标定未启用 + 缺定波长基线 ⇒ 2 项异常')
        # ③ 报告计数
        _items = [_ci(u'鉴别器阈值', u'-0.002', True),
                  _ci(u'触发电平', u'-0.1', False)] + _c1
        _rep = _us.build_health_report(_items)
        chk10l(_rep['counts']['control']['n'] == 2
               and _rep['counts']['control']['bad'] == 1
               and _rep['counts']['calibration']['n'] == 2,
               '报告按维度分组计数（控制 2 / 异常 1，校准 2）')
        # ④ 四维汇总 + 总判定 + 报告文本
        _hr = _us.render_health_region(_us.UiState(
            health_items=[_ci(u'触发电平', u'-0.1', False)],
            health_ts={'check': '2026-10-23 15:00:00'},
            wl_cal_state=_cal, bg_sub='none'))
        chk10l(u'异常' in _hr['lbl_hlt_control'][0]
               and _hr['lbl_hlt_control'][1] == _us.C_WARN,
               '控制有异常 ⇒ 汇总橙字')
        chk10l(u'1 项异常' in _hr['lbl_hlt_sum'][0]
               and _hr['lbl_hlt_sum'][1] == _us.C_WARN,
               '总判定写"1 项异常（不阻断）"')
        chk10l(u'触发电平' in _hr['txt_health'][0]
               and u'不阻断' in _hr['txt_health'][0],
               '报告文本含逐项明细与"不阻断"声明')
        # ⑤ 未判定 ≠ 通过
        _hu = _us.render_health_region(_us.UiState(bg_sub='none'))
        chk10l(u'未判定' in _hu['lbl_hlt_calibration'][0]
               and _hu['lbl_hlt_calibration'][1] == _us.C_WARN,
               '标定未读取 ⇒ 校准"未判定"橙字（不冒充通过）')
        # ⑥ 阶段灯：未跑灰 / 全通过绿 / 有异常橙
        _g0 = _us.render_stage_region(_us.UiState(wl_cal_state=_cal,
                                                  bg_sub='none'))
        chk10l(_g0['lbl_stg_health'] == (sp_icons.lamp_char('idle', '○'), _us.C_IDLE, None),
               '测试没跑过 ⇒ 阶段灯 ○ 灰')
        _g1 = _us.render_stage_region(_us.UiState(
            health_items=[_ci(u'鉴别器阈值', u'-0.002', True)],
            health_ts={'check': '2026-10-23 15:00:00'},
            wl_cal_state=_cal, bg_sub='none'))
        chk10l(_g1['lbl_stg_health'] == (sp_icons.lamp_char('ok', '●'), _us.C_OK, None),
               '测试跑过且全通过 ⇒ 阶段灯 ● 绿')
        _g2 = _us.render_stage_region(_us.UiState(
            health_chain={'ok': False, 'n': 2},
            health_ts={'chain': '2026-10-23 15:01:00'},
            wl_cal_state=_cal, bg_sub='none'))
        chk10l(_g2['lbl_stg_health'] == (sp_icons.lamp_char('warn', '⚠'), _us.C_WARN, None),
               '集成测试有异常 ⇒ 阶段灯 ⚠ 橙（不阻断）')
        # ⑦ 跑前两层队列：check → chain 串行
        _old_send = app.send
        _sent = []
        app.send = _sent.append
        try:
            app._health_start(['check', 'chain'])
            chk10l(_sent == ['check'], '跑前两层先发自检')
            app._ev_field({'name': u'鉴别器阈值', 'value': u'-0.002',
                           'ok': True})
            app._ev_summary({'ok': True, 'n': 0})
            chk10l(_sent == ['check', 'chain'], '自检汇总后自动接着发链路')
            app._ev_summary({'ok': True, 'n': 0})
            chk10l(app._health_chain is not None
                   and app._health_chain['ok'] is True
                   and app._health_active is None,
                   '链路汇总收下、测试队列结束')
            # 链路异常时，App 的阶段灯也要立刻变橙（不只是纯函数）
            app._health_chain = {'ok': False, 'n': 2}
            app._health_ts['chain'] = '2026-10-23 15:02:00'
            app._render_stage_region()
            chk10l(app._stage_region_state.get('lbl_stg_health')
                   == (sp_icons.lamp_char('warn', '⚠'), _us.C_WARN, None),
                   'App 阶段灯：链路异常 ⇒ 测试灯 ⚠ 橙')
            app._health_chain = {'ok': True, 'n': 0}
            app._render_stage_region()
        finally:
            app.send = _old_send
        # ⑧ hgcheck 结果进光路维度
        _old_show = app._show_hgcheck
        app._show_hgcheck = lambda ev: None
        try:
            app._ev_hgcheck({'verdict': u'光路正常：8 条 Hg 特征线全部检出',
                             'detail': [], 'pre': [],
                             'lines': [{'peak_nm': 253.65}] * 8,
                             'file': 'x.csv', 'report': 'y.txt'})
        finally:
            app._show_hgcheck = _old_show
        _log10l = [m for _ts, _lv, m in app.log_lines]
        chk10l(any(u'8 条 Hg' in m for m in _log10l),
               '快检结论写进日志（含检出线数）')
        # ⑧b 链路异常原因（后端 summary.why）进报告
        _hr2 = _us.render_health_region(_us.UiState(
            health_chain={'ok': False, 'n': 1,
                          'why': u'MCS 忙碌/扫描中（解卡失败）'},
            health_ts={'chain': '2026-10-23 16:20:00'},
            wl_cal_state=_cal, bg_sub='none'))
        chk10l(u'MCS 忙碌' in _hr2['txt_health'][0],
               '链路异常原因（MCSS 忙碌）进测试报告')
        # ⑧b2 单元测试全通 ≠ 链路全通 —— 报告里必须分开写，
        #     否则读者会看到"全通"和"4 项异常"互相打架（2026-10-23 17:02 现场）
        _hr3 = _us.render_health_region(_us.UiState(
            health_check={'ok': True, 'n': 0},
            health_chain={'ok': False, 'n': 4, 'why': u'触发未被接受'},
            health_ts={'check': '2026-10-23 17:02:00',
                       'chain': '2026-10-23 17:02:00'},
            wl_cal_state=_cal, bg_sub='none'))
        _t3 = _hr3['txt_health'][0]
        chk10l(u'单元测试（只读）：全通' in _t3
               and u'集成测试（触发链路）见【数据】' in _t3,
               '报告区分"单元测试"与"集成测试（触发链路）"')
        chk10l(u'后端自检' not in _t3,
               '不再用容易误解的"后端自检"字样')
        # ⑧b3 高压按增压方式判（2026-10-23 fun）：Local 不能拿 AUX2 说 0 V
        _hi = _us.check_item(u'高压', u'Local 手动增压 · 未登记（程序读不到）',
                             False, state='local_unregistered')
        chk10l(_hi['ok'] is False and u'未登记' in _hi['note'],
               '测试：Local 未登记 → 异常且说明原因')
        _hi = _us.check_item(u'高压', u'-0 V [已归零]', True,
                             state='local_registered_ok')
        chk10l(_hi['ok'] is True and u'人工登记' in _hi['note'],
               '测试：Local 已登记在工作点 → 通过（非在线读取）')
        _hi = _us.check_item(u'高压', u'-0 V [已归零]', True, state='off')
        chk10l(_hi['ok'] is False and u'0 V' in _hi['note'],
               '测试：Remote 0 V 仍是异常（不阻断）')
        _hi = _us.check_item(u'高压', u'—（AUX2 读失败）', None,
                             state='remote_unreadable')
        chk10l(_hi['ok'] is None, '测试：Remote 读不到 → 未判定（不冒充 0 V）')

        # 顶部高压灯：Local 只报登记值，忽略 AUX2
        _lamp = _us._render_hv_lamp(_us.UiState(
            hv_mode='local', hv_disk=-1005, hv_live=0.0, hv_known=True))
        chk10l(u'手动' in _lamp[0] and u'登记 -1005 V' in _lamp[0]
               and u'非在线' in _lamp[0],
               '顶部灯：Local 报登记值（忽略 AUX2 的 0 V）｜%s' % (_lamp[0],))
        _lamp = _us._render_hv_lamp(_us.UiState(hv_mode='local', hv_disk=None))
        chk10l(u'未登记' in _lamp[0], '顶部灯：Local 未登记 → 明说未登记')

        # 报告头：工作模式一行（高压来源可追溯）
        _hr4 = _us.render_health_region(_us.UiState(
            hv_mode='local', hv_disk=-1005, trig_mode='B',
            health_ts={'check': '2026-10-23 18:00:00'},
            wl_cal_state=_cal, bg_sub='none'))
        _t4 = _hr4['txt_health'][0]
        chk10l(u'工作模式' in _t4 and u'Local' in _t4 and u'人工输入' in _t4,
               '报告头说明工作模式与高压来源')

        # 一键自检：未判定项（ok=None）不进红/绿，但要单独记下来（日志汇总用）
        _old_ok, _old_bad = app._chk_ok, app._chk_bad
        _old_unk = app._chk_unk
        app._chk_ok, app._chk_bad, app._chk_unk = [], [], []
        app._chk_items = []
        app._health_active = 'check'
        try:
            app._ev_field({'name': u'高压', 'value': u'—（AUX2 读失败）',
                           'ok': None, 'state': 'remote_unreadable'})
        finally:
            app._health_active = None
            app._chk_ok, app._chk_bad = _old_ok, _old_bad
        chk10l(len(app._chk_items) == 1
               and app._chk_items[0]['ok'] is None
               and not app._chk_bad
               and app._chk_unk == [u'高压'],
               '一键自检：未判定项既不算通过也不算异常，单独进未判定清单')
        app._chk_unk = _old_unk
        # 后端 ok=True 但存在未判定项 ⇒ 汇总不能写"全绿"
        app._chk_unk = [u'高压']
        _n0_u = len(app.log_lines)
        app._health_active = 'check'
        app._ev_summary({'ok': True, 'n': 0})
        _u10l = [m for _ts, _lv, m in app.log_lines[_n0_u:]]
        chk10l(any(u'未判定' in m for m in _u10l)
               and not any(u'全绿' in m for m in _u10l),
               'ok=True 但有未判定项 → 汇总不写"全绿"（%r）' % (_u10l,))
        _n0_10l = len(app.log_lines)
        app._health_active = 'chain'
        app._ev_summary({'ok': False, 'n': 1,
                         'why': u'MCS 忙碌/扫描中（解卡失败）'})
        _new10l = [m for _ts, _lv, m in app.log_lines[_n0_10l:]]
        chk10l(any(u'集成测试发现' in m for m in _new10l)
               and not any(u'单元测试发现' in m for m in _new10l)
               and any(u'原因：MCS 忙碌' in m for m in _new10l),
               '链路汇总按"集成测试"写日志，且带上后端原因（MCS 忙碌）')

        # ★ 2026-10-23：集成测试的 ok 是**三态**（True/False/None=未判定）。
        #   模式 A（外部 TTL）等不到外部触发时判"未判定" —— 那是"没测到"，
        #   不是"测出坏"。bool(None)=False 会把它变成"异常"，用户去查错方向。
        _ci = _us._chain_item(_us.UiState(
            health_chain={'ok': None, 'n': 0,
                          'why': u'未判定：外部触发未到达（请给一次外部触发后重跑）'}))
        chk10l(_ci is not None and _ci['ok'] is None
               and u'未判定' in _ci['actual'],
               '测试：集成测试未判定 → 显示"未判定"（不折叠成异常）｜%s' % (_ci,))
        _ci2 = _us._chain_item(_us.UiState(
            health_chain={'ok': False, 'n': 2, 'why': u'触发未被接受'}))
        chk10l(_ci2['ok'] is False and u'异常' in _ci2['actual'],
               '测试：集成测试真异常 → 仍显示"N 项异常"')
        _old_hc = app._health_chain
        try:
            app._health_active = 'chain'
            app._ev_summary({'ok': None, 'n': 0,
                             'why': u'未判定：外部触发未到达'})
            chk10l(app._health_chain.get('ok') is None,
                   'App 保留 summary.ok=None（不 bool() 掉未判定）')
        finally:
            app._health_chain = _old_hc

        # ⑨ 测试不拦：扫描按钮状态前后不变
        _st0 = str(app.btn_scan.cget('state'))
        app._ev_summary({'ok': False, 'n': 3})
        _st1 = str(app.btn_scan.cget('state'))
        chk10l(_st0 == _st1,
               '测试结果不改变采集按钮可用态（不拦截）')

        # ⑩ ★ 2026-10-24（测试分层 T2）：层（流程轴）与维度（报告切面）两轴并存
        #   ⚠ 这两条是防止"加了层就把维度顶掉"或反过来 —— 两个轴都要在。
        chk10l(_us.CheckItem('a', 'control', 'n', source='check').layer == 'unit'
               and _us.CheckItem('b', 'data', 'n',
                                 source='chain').layer == 'integration'
               and _us.CheckItem('c', 'optics', 'n',
                                 source='hgcheck').layer == 'system',
               '来源→层：check=单元 / chain=集成 / hgcheck=系统（一对一登记）')
        chk10l(_us.CheckItem('a', 'control', 'n',
                             source='check').dimension == 'control',
               '层字段**不顶掉**维度字段（两轴并存，不是替换）')
        _l0 = _us.render_health_region(_us.UiState())['lbl_hlt_layers'][0]
        chk10l(u'L1 单元 —' in _l0 and u'L4 验收 —' in _l0,
               '没跑过 ⇒ 四层都写"—"（不冒充通过）｜%s' % _l0)
        _unit_ok = [{'id': 'check:高压', 'dimension': 'control', 'name': '高压',
                     'expect': '', 'actual': '-1000 V', 'ok': True,
                     'severity': 'info', 'note': '', 'source': 'check'}]
        _l1 = _us.render_health_region(_us.UiState(
            health_items=_unit_ok,
            health_chain={'ok': False, 'n': 2, 'why': u'触发未被接受'},
            health_ts={'check': '2026-10-24 00:00:00',
                       'chain': '2026-10-24 00:00:00'},
            wl_cal_state=_cal, bg_sub='none'))
        chk10l(u'L1 单元 ✅' in _l1['lbl_hlt_layers'][0]
               and u'L2 集成 ⚠' in _l1['lbl_hlt_layers'][0],
               '单元通过 + 集成异常 ⇒ 层进度分别 ✅ / ⚠｜%s'
               % (_l1['lbl_hlt_layers'][0],))
        chk10l(_l1['lbl_hlt_control'][0] or _l1['lbl_hlt_data'][0],
               '加了层进度后，按**维度**的四格明细仍然在（没被顶掉）')

        # ⑪ ★ 2026-10-24（T4）：L4 验收层接进来
        chk10l(_us.CheckItem('a', 'control', 'n',
                             source='accept').layer == 'acceptance',
               '来源→层：accept=验收（四层齐全）')
        _old_acc = app._health_accept
        _old_acc_ts = app._health_ts.get('accept')
        _old_hg = app._health_hg
        try:
            _n0_acc = len(app.log_lines)
            app._ev_accept({
                'verdict': u'先改 2 项再开工：扫描波段 vs 光栅、步长 vs 谱线宽度',
                'items': [{'id': 'accept.range', 'dimension': 'optics',
                           'name': u'扫描波段 vs 光栅', 'expect': u'',
                           'actual': u'400~800 nm 跨 575 nm 分界',
                           'ok': False, 'severity': 'warn', 'note': u'',
                           'source': 'accept', 'layer': 'acceptance'}],
                'n_bad': 1, 'n_unk': 0, 'ts': '2026-10-24 10:00:00'})
            _acc_log = [m for _ts, _lv, m in app.log_lines[_n0_acc:]]
            chk10l(any(u'验收测试：' in m for m in _acc_log)
                   and any(u'扫描波段 vs 光栅' in m and u'异常' in m
                           for m in _acc_log),
                   '验收逐项结果写进日志（不只是 verdict）')
            _l4 = _us.render_health_region(app._ui_state())
            chk10l(u'L4 验收 ⚠' in _l4['lbl_hlt_layers'][0],
                   '验收有异常 ⇒ 层进度 L4 记 ⚠｜%s' % _l4['lbl_hlt_layers'][0])
            chk10l(app._health_ts.get('accept') == '2026-10-24 10:00:00',
                   '验收跑过 ⇒ 记时间戳（层进度据此判"跑没跑过"，不按有没有条目）')
            chk10l(any(u'验收' in t for t in _all_texts(app.tab_health)),
                   '测试页有验收测试入口：%s'
                   % [t for t in _all_texts(app.tab_health) if u'验收' in t][:2])
            # 后端没带 layer/source 时也要能归组（透传补默认字段）
            _l4b = _us.render_health_region(_us.UiState(
                health_accept={'verdict': u'可以开工', 'ts': '2026-10-24 10:00:00',
                               'items': [{'id': 'accept.mode',
                                          'dimension': 'control',
                                          'name': u'采集模式登记',
                                          'expect': u'', 'actual': u'已登记',
                                          'ok': True, 'severity': 'info',
                                          'note': u''}]},
                health_ts={'accept': '2026-10-24 10:00:00'}))
            chk10l(u'L4 验收 ✅' in _l4b['lbl_hlt_layers'][0],
                   '后端只给事实不给 layer ⇒ 渲染层补默认值后仍归到 L4｜%s'
                   % _l4b['lbl_hlt_layers'][0])
            # FWHM 参考值：中位数（拿不到就不给，不猜）
            app._health_hg = {'lines': [{'fwhm_nm': 0.31}, {'fwhm_nm': 0.35},
                                        {'fwhm_nm': 0.37}]}
            chk10l(app._hg_fwhm_ref() == 0.35, 'FWHM 中位数（奇数个取中间）')
            app._health_hg = {'lines': [{'fwhm_nm': 0.31}, {'fwhm_nm': 0.37}]}
            chk10l(abs(app._hg_fwhm_ref() - 0.34) < 1e-9,
                   'FWHM 中位数（偶数个取均值；浮点比用容差）')
            app._health_hg = {'lines': []}
            chk10l(app._hg_fwhm_ref() is None,
                   '没跑过系统测试 ⇒ None（后端按标称判，不猜数）')
        finally:
            app._health_accept = _old_acc
            app._health_hg = _old_hg
            app._health_ts['accept'] = _old_acc_ts or ''
        app._render_health_region()
        app._render_stage_region()
    except Exception as _e:                            # noqa: BLE001
        print('   ✗ 第 10l 节执行异常：%r' % _e)
        _s10l[0] = False

    # ---- 11) P0（2026-10-24）：命令单行化 + SR430 值白名单 ----
    print('\n11) P0：命令单行化 + SR430 值白名单 …')
    _p0_ok = True

    def chk11(good, what):
        nonlocal _p0_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p0_ok &= good

    chk11(not sp_gui.NUM_TEXT_RE.match('1\nhv:0')
          and not sp_gui.NUM_TEXT_RE.match('1,DCLV=5')
          and not sp_gui.NUM_TEXT_RE.match('1 2')
          and bool(sp_gui.NUM_TEXT_RE.match('-1.5e-3')),
          'SR430 值白名单：换行/逗号/空格拒绝，科学计数法接受')

    class _CapSock:
        def __init__(self):
            self.lines = []

        def sendall(self, b):
            self.lines.append(b)

    _old_sock11 = app.sock
    _old_warn11 = app._send_warned
    _cap11 = _CapSock()
    app.sock = _cap11
    app._send_warned = False
    try:
        # ★ 前面的用例可能把 app.send 换成了桩，这里直接调用**真方法**
        _real_send11 = sp_gui.App.send
        _bad11 = _real_send11(app, 'sr430:set:TRLV=1\nhv:0')
        _crlf11 = _real_send11(app, 'ping\r\nshutdown')
        _good11 = _real_send11(app, 'ping')
        chk11(_bad11 is False and _crlf11 is False and _good11 is True,
              'send() 拒绝换行命令，正常命令照发')
        chk11(_cap11.lines == [b'ping\n'],
              '被拒命令一个字节都没发出去（实际 %r）' % (_cap11.lines,))
    finally:
        app.sock = _old_sock11
        app._send_warned = _old_warn11

    # SR430 面板：非纯数字（逗号注入）→ 整批不写入
    _sv11 = app.sr_vars.get('TRLV')
    if _sv11 is not None:
        _oldv11 = _sv11.get()
        _oldsh11 = app.sr_shown.get('TRLV')
        _old_send11 = app.send
        _sent11 = []
        app.send = _sent11.append
        try:
            _sv11.set('1,hv:0')
            app.sr_shown['TRLV'] = '0'
            app.do_sr430_set()
            chk11(not _sent11, 'SR430 非纯数字值 → 不发送任何命令')
        finally:
            app.send = _old_send11
            _sv11.set(_oldv11)
            if _oldsh11 is None:
                app.sr_shown.pop('TRLV', None)
            else:
                app.sr_shown['TRLV'] = _oldsh11

    # ---- 12) P1（2026-10-24）：导出路径收口 ----
    print('\n12) P1：done.json 里的路径必须在数据目录内 …')
    _p1_ok = True

    def chk12(good, what):
        nonlocal _p1_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p1_ok &= good

    _old_csv12 = sp_gui.CSV_DIR
    _tmp12 = _tempfile.mkdtemp(prefix='gui_smoke_p1_')
    _outside12 = None
    sp_gui.CSV_DIR = _tmp12
    try:
        _outside12 = os.path.join(os.path.dirname(_tmp12), 'outside_should_not_read.csv')
        with open(_outside12, 'w', encoding='utf-8') as f:
            f.write('wavelength_nm,cps\n500,1\n')
        _inside12 = os.path.join(_tmp12, 'spectrum_500-500.1nm_step0.1nm_20260101_000000.csv')
        with open(_inside12, 'w', encoding='utf-8') as f:
            f.write('wavelength_nm,cps\n500,1\n')
        with open(os.path.join(_tmp12, 'a_done.json'), 'w', encoding='utf-8') as f:
            json.dump({'file': _outside12, 'written_at': '2026-01-01 00:00:00'}, f)
        _bad12 = app._load_latest_done()
        chk12(_bad12 == (None, {}) and sp_gui._is_within(_outside12, _tmp12) is False,
              '指向数据目录外的凭证被忽略')
        with open(os.path.join(_tmp12, 'b_done.json'), 'w', encoding='utf-8') as f:
            json.dump({'file': _inside12, 'written_at': '2026-01-01 00:00:01'}, f)
        _good12 = app._load_latest_done()
        chk12(_good12 and os.path.abspath(_good12[0]) == os.path.abspath(_inside12)
              and sp_gui._is_within(_inside12, _tmp12) is True,
              '数据目录内的凭证正常识别')
    finally:
        sp_gui.CSV_DIR = _old_csv12
        try:
            if _outside12 and os.path.isfile(_outside12):
                os.remove(_outside12)
        except OSError:
            pass

    # ---- 13) P2（2026-10-24）：输入上限 / 日志降噪 / 抽稀 / 写超时 ----
    print('\n13) P2：输入上限 / 日志降噪 / 折线抽稀 …')
    _p2_ok = True

    def chk13(good, what):
        nonlocal _p2_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p2_ok &= good

    _set('600', '700', '2', '101', '14')
    _p, _e = app._scan_params()
    chk13(_p is None and 'nrec' in (_e or ''), '扫描 nrec>100 → 界面先拒')
    _set('600', '700', 'nan', '1', '14')
    _p, _e = app._scan_params()
    chk13(_p is None, '步长 nan → 拒绝（不崩在 round(nan)）')
    _set('600', '700', '1e-320', '1', '14')
    _p, _e = app._scan_params()
    chk13(_p is None, '步长小到点数溢出 → 拒绝')
    _set('600', '700', '0.000001', '1', '14')
    _p, _e = app._scan_params()
    chk13(_p is None and '上限' in (_e or ''), '点数超上限 → 界面先拒')
    _set('600', '700', '2', '1', '14')          # 恢复合法基线

    app.var_tn.set('100001')
    _p, _e = app._tscan_params()
    chk13(_p is None and '上限' in (_e or ''), '时间扫描点数超上限 → 拒绝')
    app.var_tn.set('10')
    app.var_tdur.set('1e999')
    _p, _e = app._tscan_params()
    chk13(_p is None, '时长 inf → 拒绝')
    app.var_tdur.set('0')

    _old_write13 = sp_gui.sp_log.write
    _old_started13 = app._log_started
    _w13 = []
    sp_gui.sp_log.write = lambda tag, msg, **kw: _w13.append(msg)
    app._log_started = True
    try:
        app._session_log({'t': 'sample', 'elapsed': 1.0, 'cps': 10})
        app._session_log({'t': 'tick', 'i': 1})
        app._session_log({'t': 'log', 'msg': 'keep me'})
    finally:
        sp_gui.sp_log.write = _old_write13
        app._log_started = _old_started13
    chk13(len(_w13) == 1 and 'keep me' in _w13[0],
          'sample/tick 不写会话日志，普通事件照写（%d 条）' % len(_w13))

    _pts13 = [(float(i), float(i % 13)) for i in range(20000)]
    _ds13 = sp_gui.sp_curve.decimate_minmax(_pts13, 4000)
    chk13(len(_ds13) <= 4002 and _ds13[0] == _pts13[0] and _ds13[-1] == _pts13[-1],
          '折线抽稀有上限且保留首末点（%d → %d）' % (len(_pts13), len(_ds13)))

    app._curve_reset(600.0, 700.0)
    app._curve_last_draw['scan'] = 1e18          # 强制进入限频分支（确定性）
    app._curve_add(600.0, 1.0)
    app._curve_add(601.0, 2.0)
    chk13(app._curve_draw_pending.get('scan') is True,
          '快速连追两点 → 第二帧进入待画队列（限频生效）')
    app._curve_flush('scan')
    chk13(app.scan_state.rendered == 2,
          '补帧后末点画出来（rendered=%s）' % app.scan_state.rendered)

    chk13('SO_SNDTIMEO' in inspect.getsource(sp_gui.App._tcp_connect),
          '连接设置了发送超时（接收线程不受影响）')
    chk13('auth:' in inspect.getsource(sp_gui.App._connect_daemon_inner),
          '连上后会携带会话 token（P3，默认不强制）')

    # ★ rc41：峰值必须带"它出现的波长"，且与"当前波长"语义分开
    app._curve_reset(600.0, 700.0)
    app.peak = 0.0
    app.peak_nm = None
    app._topbar_wl_val = None
    app._handle({'t': 'tick', 'i': 1, 'n': 3, 'nm': 546.07, 'cps': 352.0,
                 'cps_net': 350.0, 'msg': '1/3'})
    _sub_peak1 = app.lbl_sub.cget('text')
    _wl_cur1 = app.lbl_wl.cget('text')
    app._handle({'t': 'tick', 'i': 2, 'n': 3, 'nm': 600.0, 'cps': 200.0,
                 'cps_net': 198.0, 'msg': '2/3'})
    _sub_peak2 = app.lbl_sub.cget('text')
    _wl_cur2 = app.lbl_wl.cget('text')
    chk13(_sub_peak1 == u'峰值 352 cps @ 546.1 nm'
          and _wl_cur1 == u'当前 546.1 nm',
          '峰值带出现波长（%s ｜ %s）' % (_sub_peak1, _wl_cur1))
    chk13(_sub_peak2 == _sub_peak1 and _wl_cur2 == u'当前 600 nm',
          '当前波长变、峰值波长不变（%s ｜ %s）' % (_sub_peak2, _wl_cur2))

    # ★ rc41：四组之间应有 3 个 | 分隔（强度 | 峰值/峰位 | 当前位置 | 高压）
    _seps = []
    for _w in app.lbl_cps.master.winfo_children():
        try:
            if str(_w.cget('text')) == '|':
                _seps.append(_w)
        except Exception:                       # noqa: BLE001
            pass
    chk13(len(_seps) == 3, '顶栏四组用 | 分隔（%d 个）' % len(_seps))

    # ---- 14) P2：仪器连接开关 ----
    print('\n14) P2：仪器连接开关（默认 OFF / 连接中 / 已连接 / 断开提示）…')
    _p2c_ok = True

    def chk14(good, what):
        nonlocal _p2c_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p2c_ok &= good

    app._set_link_state(True)
    app._handle({'t': 'status', 'sr430': False, 'sham': False, 'hv': None,
                 'connecting': False, 'hv_at_disconnect': None,
                 'disconnected': False, 'sham_err': ''})
    chk14(app.var_instr_on.get() is False
          and u'未连接' in app.lbl_instr_state.cget('text'),
          '启动/未连接 → 开关 OFF（%s）' % app.lbl_instr_state.cget('text'))

    app._handle({'t': 'status', 'sr430': False, 'sham': False, 'hv': None,
                 'connecting': True, 'hv_at_disconnect': None,
                 'disconnected': False, 'sham_err': ''})
    chk14(app.var_instr_on.get() is True
          and u'连接中' in app.lbl_instr_state.cget('text'),
          '连接中 → 开关 ON + "连接中…"（%s）' % app.lbl_instr_state.cget('text'))

    app._handle({'t': 'status', 'sr430': True, 'sham': True, 'hv': -1000.0,
                 'connecting': False, 'hv_at_disconnect': None,
                 'disconnected': False, 'sham_err': ''})
    chk14(app.var_instr_on.get() is True
          and u'已连接' in app.lbl_instr_state.cget('text'),
          '双设备在线 → 开关 ON + 已连接')

    app._handle({'t': 'status', 'sr430': False, 'sham': False, 'hv': None,
                 'connecting': False, 'hv_at_disconnect': -1000.0,
                 'disconnected': True, 'sham_err': ''})
    chk14(app.var_instr_on.get() is False
          and u'未归零' in app.lbl_instr_hv_note.cget('text')
          and u'断开前' in app.lbl_hv_read.cget('text'),
          '断开 → 开关 OFF + 高压未归零提示（%s）'
          % app.lbl_instr_hv_note.cget('text'))

    _sent14 = []
    _old_send14 = app.send
    app.send = _sent14.append
    app._sr_hv = -1000.0
    app.var_instr_on.set(False)
    try:
        app._on_instr_toggle()
    finally:
        app.send = _old_send14
    chk14(_sent14 == ['disconnect'],
          '点 OFF → 确认后发 disconnect（%r）' % (_sent14,))

    app.scan_active = True
    app._apply_busy_ui()
    _state14 = str(app.chk_instr.cget('state'))
    app.scan_active = False
    app._apply_busy_ui()
    chk14(_state14 == 'disabled'
          and str(app.chk_instr.cget('state')) == 'normal',
          '仪器忙 → 开关置灰；空闲恢复（%s）' % _state14)

    # ---- 15) rc44：按设备能力启用 + 「重试缺失」+ 连接阶段 ----
    #    真机不在时最容易错的事：把"服务在"当成"仪器在"，按钮全亮；
    #    或反过来缺一台就把整套功能锁死。这里逐个能力组合去看**真控件** state。
    print('\n15) rc44：按设备能力启用（双设备 / 仅 SR430 / 仅单色仪 / 连接中）…')
    _p3_ok = True

    def chk15(good, what):
        nonlocal _p3_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p3_ok &= good

    def _set_conn(sr430, sham, connecting=False, stage=None):
        app._set_link_state(True)
        app._handle({'t': 'status', 'sr430': sr430, 'sham': sham, 'hv': None,
                     'connecting': connecting, 'connect_stage': stage,
                     'hv_at_disconnect': None, 'disconnected': False,
                     'sham_err': '', 'sr430_err': None})
        app._busy_ui_state = None
        app._apply_busy_ui()

    def _st15(w):
        return str(w.cget('state'))

    # ① 服务在、两台都没连（开关 OFF）
    _set_conn(False, False)
    chk15(all(_st15(w) == 'disabled' for w in
              (app.btn_once, app.btn_scan, app.btn_tscan, app.btn_precheck,
               app.btn_darkbase, app.btn_darkscan, app.btn_mon, app.btn_optics,
               app.btn_wlcal, app.btn_hgcheck, app.btn_setup)),
          '两台都未连接 → 计数/扫描/预检/暗/监测/光学/标定/检查/标准配置 全部置灰')
    chk15(_st15(app.btn_retry) == 'disabled' and _st15(app.chk_instr) == 'normal',
          '两台都未连接 → 「重试缺失」不亮（该用开关）；开关仍可点（用来连接）')

    # ② 仅 SR430：计数链可用，带单色仪的一律置灰
    _set_conn(True, False)
    chk15(all(_st15(w) == 'normal' for w in
              (app.btn_once, app.btn_mon, app.btn_darkbase, app.btn_precheck,
               app.btn_health_all, app.btn_check, app.btn_chain,
               app.btn_sr_read, app.btn_sr_apply)),
          '仅 SR430 → 单次/监测/暗本底/预检/健康检查/SR430 参数 可用')
    chk15(all(_st15(w) == 'disabled' for w in
              (app.btn_scan, app.btn_tscan, app.btn_wlcal, app.btn_optics,
               app.btn_hgcheck)),
          '仅 SR430 → 波长/时间扫描、标定、光学、汞氩检查 置灰')
    chk15(_st15(app.btn_retry) == 'normal'
          and u'部分连接' in app.lbl_instr_state.cget('text'),
          '仅 SR430 → 「重试缺失」可点；状态行写"部分连接"（%s）'
          % app.lbl_instr_state.cget('text'))
    _sent15 = []
    _old15 = app.send
    app.send = _sent15.append
    try:
        app._on_retry_missing()
    finally:
        app.send = _old15
    chk15(_sent15 == ['connect:mono'],
          '仅 SR430 点「重试缺失」→ 只发 connect:mono（%r）' % (_sent15,))

    # ③ 仅单色仪：光学可用，计数链全灰
    _set_conn(False, True)
    chk15(_st15(app.btn_optics) == 'normal',
          '仅单色仪 → 「应用光学参数」可用')
    chk15(all(_st15(w) == 'disabled' for w in
              (app.btn_once, app.btn_scan, app.btn_tscan, app.btn_precheck,
               app.btn_darkbase, app.btn_darkscan, app.btn_mon,
               app.btn_wlcal, app.btn_hgcheck, app.btn_sr_read)),
          '仅单色仪 → 计数类（单次/扫描/预检/暗/监测/标定/汞氩/SR430 参数）置灰')
    _sent15 = []
    app.send = _sent15.append
    try:
        app._on_retry_missing()
    finally:
        app.send = _old15
    chk15(_sent15 == ['connect:sr430'],
          '仅单色仪点「重试缺失」→ 只发 connect:sr430（%r）' % (_sent15,))

    # ④ 双设备在线：全开，「重试缺失」退场
    _set_conn(True, True)
    chk15(all(_st15(w) == 'normal' for w in
              (app.btn_once, app.btn_scan, app.btn_tscan, app.btn_wlcal,
               app.btn_optics, app.btn_hgcheck)),
          '双设备在线 → 扫描/标定/光学/检查 全部可用')
    chk15(_st15(app.btn_retry) == 'disabled'
          and u'已连接' in app.lbl_instr_state.cget('text'),
          '双设备在线 → 「重试缺失」置灰、状态行写"已连接"')

    # ⑤ 连接中：所有仪器动作（含开关）置灰，状态行说在等哪台
    _set_conn(False, False, connecting=True, stage='mono')
    chk15(all(_st15(w) == 'disabled' for w in
              (app.btn_once, app.btn_scan, app.btn_optics, app.btn_retry)),
          '连接中 → 仪器动作全部置灰（含「重试缺失」）')
    chk15(_st15(app.chk_instr) == 'disabled',
          '连接中 → 开关也置灰（SDK 阻塞，不能半路关）')
    chk15(u'连接中' in app.lbl_instr_state.cget('text')
          and u'单色仪' in app.lbl_instr_state.cget('text'),
          '连接中（stage=mono）→ 状态行指明在等单色仪（%s）'
          % app.lbl_instr_state.cget('text'))

    # ⑥ 失败原因分别点名（不能只写"未连接"——人得知道查哪根线）
    _set_conn(True, False)
    app._handle({'t': 'status', 'sr430': True, 'sham': False, 'hv': None,
                 'connecting': False, 'connect_stage': None,
                 'hv_at_disconnect': None, 'disconnected': False,
                 'sham_err': 'timeout', 'sr430_err': None})
    chk15(u'部分连接' in app.lbl_instr_state.cget('text')
          and u'USB 假死' in app.lbl_instr_state.cget('text'),
          '部分连接 + sham_err=timeout → 状态行点名"USB 假死"（%s）'
          % app.lbl_instr_state.cget('text'))
    _set_conn(False, False)
    app._handle({'t': 'status', 'sr430': False, 'sham': False, 'hv': None,
                 'connecting': False, 'connect_stage': None,
                 'hv_at_disconnect': None, 'disconnected': False,
                 'sham_err': 'no_device', 'sr430_err': 'no_response'})
    _txt15 = app.lbl_instr_state.cget('text')
    chk15(u'无响应' in _txt15 and u'未枚举到设备' in _txt15,
          '两台都未连 → 分别给出 SR430 / 单色仪的失败原因（%s）' % _txt15)

    # ---- 16) 测试页排版收口 + 五个动作真的能发出命令 ----
    print('\n16) 测试页排版（快速 → 系统，结果写日志）与动作接线…')
    _p4_ok = True

    def chk16(good, what):
        nonlocal _p4_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p4_ok &= good

    _box16 = app.tab_health.winfo_children()[0]
    _titles16 = [str(w.cget('text')).strip() for w in _box16.pack_slaves()
                 if w.winfo_class() == 'Labelframe']
    chk16(len(_titles16) == 2 and _titles16[0].startswith(u'快速测试')
          and _titles16[1].startswith(u'系统测试'),
          '分区顺序：快速测试 → 系统测试（%s）' % _titles16)
    chk16(not hasattr(app, 'txt_health') and not hasattr(app, 'lbl_hlt_sum')
          and not hasattr(app, 'lbl_hlt_layers'),
          '「测试结果」分区已删（结果不再在页面重复排一遍）')
    # ★ 2026-11-10（说明文字分层）：这句「结果见右侧日志」已从段底移进
    #   「跑前两层」按钮的 tooltip（L3），断言跟着改成"tooltip 已挂上 + 文案仍指向日志"。
    #   绑 <Enter> 才算真挂 —— 只查注册表会漏掉"登记了但没挂"的情况。
    _tip16 = sp_uitext.help('test.result.help')
    chk16(u'日志' in _tip16 and bool(app.btn_health_all.bind('<Enter>')),
          '测试页结果去向说明挂在「跑前两层」tooltip 上：%s' % _tip16[:30])
    chk16(not hasattr(app, 'btn_sys'),
          '“系统测试”只有一个入口（顶部重复按钮已删）')
    _p16 = app._hg_preset_by_key.get(app._hg_var.get()) or {}
    _n16 = len(_p16.get('lines') or ())
    _grp16 = u'Ar 线' if _p16.get('group') == 'ar' else u'Hg 线'
    chk16((u'%d 条' % _n16) in app.btn_hgcheck.cget('text')
          and _grp16 in app.btn_hgcheck.cget('text'),
          '快检按钮建好时就按当前档位显示条数（初始化顺序）：%s'
          % app.btn_hgcheck.cget('text'))
    _sides16 = [str(getattr(app, n).pack_info().get('side'))
                for n in ('btn_health_all', 'btn_accept',
                          'btn_hgcheck', 'btn_precheck')]
    chk16(all(s == 'left' for s in _sides16),
          '动作按钮一律左对齐（不再混用右对齐）：%r' % (_sides16,))

    # 五个动作逐个 invoke，确认命令真的发得出去（不依赖真仪器）
    # ★ 计数类按钮按能力门禁：先标两台在线，否则按钮是 disabled、invoke 不触发
    _set_conn(True, True)
    _reset_all()
    app._health_queue, app._health_active = [], None
    _old16 = app.send
    _sent16 = []
    app.send = _sent16.append
    try:
        app.btn_health_all.invoke()
        chk16(_sent16 == ['check'] and app._health_queue == ['chain'],
              '「跑前两层」→ 先发 check，chain 排队（%r）' % (_sent16,))
        app._health_queue, app._health_active = [], None
        _sent16[:] = []
        app.btn_check.invoke()
        chk16(_sent16 == ['check'], '「单元测试」→ check（%r）' % (_sent16,))
        _sent16[:] = []
        app.btn_chain.invoke()
        chk16(_sent16 == ['chain'], '「集成测试」→ chain（%r）' % (_sent16,))
        _sent16[:] = []
        app.btn_accept.invoke()
        chk16(len(_sent16) == 1 and _sent16[0].startswith('accept'),
              '「验收测试」→ accept 命令（%r）' % (_sent16,))
        _sent16[:] = []
        app.btn_hgcheck.invoke()
        chk16(len(_sent16) == 1 and _sent16[0].startswith('hgcheck'),
              '「执行快检」→ hgcheck 命令（%r）' % (_sent16,))
        app.aux_task = None
        _sent16[:] = []
        app.btn_precheck.invoke()
        chk16(_sent16 == ['once'] and app.pre.get('on') is True,
              '「进光预检」→ 发 once 并进入预检态（%r）' % (_sent16,))
    finally:
        app.send = _old16
        app.pre = {'on': False, 'left': 0, 'vals': []}
        app.aux_task = None
        app._health_queue, app._health_active = [], None

    # 验收测试是"离线也要能跑"的：两台都没连仍应可点
    _set_conn(False, False)
    app._busy_ui_state = None
    app._apply_busy_ui()
    chk16(_st15(app.btn_accept) == 'normal',
          '两台都未连接 → 「验收测试」仍可点（按设置核对，不依赖仪器）')

    # ---- 17) rc46：采集任务三页排版统一（参数 → 启动与状态 → 曲线）----
    print('\n17) rc46：采集任务三页（参数 → 启动与状态 → 曲线）…')
    _p5_ok = True

    def chk17(good, what):
        nonlocal _p5_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p5_ok &= good

    def _sec_titles(widget, out=None):
        if out is None:
            out = []
        for c in widget.winfo_children():
            try:
                if c.winfo_class() == 'Labelframe':
                    out.append(str(c.cget('text')).strip())
            except Exception:                    # noqa: BLE001
                pass
            _sec_titles(c, out)
        return out

    _s17 = _sec_titles(app.tab_scan)
    _t17 = _sec_titles(app.tab_tscan)
    _m17 = _sec_titles(app.tab_mon)
    chk17(_s17 == [u'扫描参数', u'启动与状态', u'扫描曲线'],
          '波长扫描页分区：参数 → 启动与状态 → 曲线（%s）' % _s17)
    chk17(_t17 == [u'时间扫描参数', u'启动与状态', u'时间扫描曲线'],
          '时间扫描页分区：参数 → 启动与状态 → 曲线（%s）' % _t17)
    chk17(_m17 == [u'启动与状态', u'光路监测曲线'],
          '监测页分区：启动与状态 → 曲线（%s）' % _m17)

    # 光栅匹配提示必须换行：曾经一行 785 px，在工控机上被右边缘切掉
    root.update_idletasks()
    _wr17 = int(float(app.lbl_gr_note.cget('wraplength')))
    chk17(_wr17 > 0 and app.lbl_gr_note.winfo_reqwidth() <= 600,
          '光栅匹配提示已换行（wraplength=%d，自然宽 %d）'
          % (_wr17, app.lbl_gr_note.winfo_reqwidth()))

    def _in_run_section(btn):
        w = btn.master
        while w is not None:
            try:
                if (w.winfo_class() == 'Labelframe'
                        and str(w.cget('text')).strip() == u'启动与状态'):
                    return True
            except Exception:                    # noqa: BLE001
                pass
            w = getattr(w, 'master', None)
        return False

    chk17(all(_in_run_section(b) for b in
              (app.btn_scan, app.btn_tscan, app.btn_mon)),
          '三页的启动按钮都在「启动与状态」分区（不再是裸行）')

    # rc47：波长扫描的参数区定高、曲线吃掉剩余空间
    _pcv17 = app._scroll_inners['scan'].master
    chk17(int(_pcv17.cget('height')) <= sp_gui.SCAN_PARAMS_MAX_H
          and int(app.curve_box.pack_info().get('expand') or 0) == 1,
          '波长扫描：参数区定高（%s ≤ %d）且曲线 expand=1（余量给曲线）'
          % (_pcv17.cget('height'), sp_gui.SCAN_PARAMS_MAX_H))

    class _E17:
        def __init__(self, h):
            self.height = h

    app._scan_fit_params(_E17(900))
    _h_tall = int(_pcv17.cget('height'))
    app._scan_fit_params(_E17(300))
    _h_short = int(_pcv17.cget('height'))
    chk17(_h_tall == sp_gui.SCAN_PARAMS_MAX_H
          and _h_short == sp_gui.SCAN_PARAMS_MIN_H,
          '参数区高度随窗口夹取：高窗 %d / 矮窗 %d（%d~%d）'
          % (_h_tall, _h_short, sp_gui.SCAN_PARAMS_MIN_H,
             sp_gui.SCAN_PARAMS_MAX_H))
    app._scan_fit_params()

    # 「取当前波长」是动作，不是参数 —— 移到启动行后必须仍能用
    _wl_bak = app.var_wl.get()
    app.var_wl.set('632.8')
    app.var_twl.set('cur')
    app.btn_tscan_current.invoke()
    chk17(app.var_twl.get() == '632.8',
          '时间扫描「取当前波长」仍可用（%s）' % app.var_twl.get())
    app.var_wl.set(_wl_bak)

    # 监测状态行随启停切换
    app._mon_ui(True)
    _mon_on = app.lbl_mon_state.cget('text')
    app._mon_ui(False)
    _mon_off = app.lbl_mon_state.cget('text')
    chk17(u'监测中' in _mon_on and u'未运行' in _mon_off,
          '监测状态行随启停切换（%s / %s）' % (_mon_on[:6], _mon_off[:6]))

    # ---- 18) rc50：亮峰表（表格 / 高亮 / 复制 / 刷新）----
    print('\n18) rc50：亮峰表（表格 / 高亮 / 复制 / 刷新）…')
    _p7_ok = True

    def chk18(good, what):
        nonlocal _p7_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p7_ok &= good

    _pts18 = []
    for _i in range(1000):
        _x = 400.0 + _i * 0.1
        _y = 10.0
        for _c, _h in ((410.0, 100.0), (440.0, 70.0),
                       (470.0, 40.0), (495.0, 12.0)):
            _y += _h * math.exp(-4 * math.log(2) * ((_x - _c) / 0.35) ** 2)
        _pts18.append((_x, _y))
    app._curve_reset(400.0, 500.0)
    app.scan_state.pts = _pts18
    app.scan_state.file = r'X:\数据\spectrum_demo.csv'
    app._curve_redraw('scan')
    app._open_peak_table()
    root.update_idletasks()
    chk18(app._peak_win is not None and len(app._peak_rows) == 4,
          '亮峰表打开并列出 4 个亮峰（%d 行）' % len(app._peak_rows))
    _t18 = app.txt_peaks.get('1.0', 'end')
    chk18(u'波长(nm)' in _t18 and u'410.00' in _t18 and u'100.0%' in _t18,
          '表格含表头 / 波长 / 占比（%s）' % _t18.splitlines()[0][:26])
    chk18(all(k in app._peak_tsv() for k in
              (u'序号', u'波长(nm)', u'计数(cps)')),
          '复制文本是 TSV（可直接粘到 Excel）')
    chk18(app._peak_csv_text().startswith(u'# 亮峰表')
          and 'wavelength_nm' in app._peak_csv_text(),
          'CSV 正文含注释头 + 机器可读列名')

    app._peak_select(1)
    _hl18 = app.scan_state.highlight
    _dash18 = []
    for _i in app.curve_canvas.find_all():
        if app.curve_canvas.type(_i) != 'line':
            continue
        _d = str(app.curve_canvas.itemcget(_i, 'dash')).strip()
        if _d and _d not in ('None', '()'):
            _dash18.append(_i)
    chk18(_hl18 is not None and app._peak_sel == 1 and len(_dash18) >= 1,
          '点表格一行 → 曲线竖虚线高亮（%r）' % (_hl18,))
    app._peak_select(1)
    chk18(app.scan_state.highlight is None and app._peak_sel is None,
          '再点一次取消高亮')

    app._peak_select(0)
    app._refresh_peak_table()
    chk18(app._peak_sel == 0, '内容没变时刷新不打断选中')
    app.scan_state.pts = [
        (x, y + 80.0 * math.exp(-4 * math.log(2) * ((x - 420.0) / 0.35) ** 2))
        for x, y in _pts18]
    app._refresh_peak_table()
    chk18(len(app._peak_rows) == 5 and app._peak_sel is not None,
          '扫描中新增亮峰 → 表格多一行且选中不丢（%d 行）'
          % len(app._peak_rows))

    _n18 = len(app.log_lines)
    app._peak_copy()
    chk18(any(u'亮峰表已复制' in ln[2] for ln in app.log_lines[_n18:]),
          '复制按钮写回执日志')

    app._close_peak_table()
    chk18(app._peak_win is None and app.txt_peaks is None,
          '关闭后窗口 / 文本框引用清空')
    app.scan_state.highlight = None
    app._curve_redraw('scan')

    # ---- 19) rc51：框选放大 ----
    print('\n19) rc51：曲线框选放大（横轴缩放 / 纵轴自适应 / 复位）…')
    _p8_ok = True

    def chk19(good, what):
        nonlocal _p8_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p8_ok &= good

    class _E19:
        def __init__(self, x, y):
            self.x, self.y = x, y

    app.scan_state.view = None
    app._curve_title_update('scan')
    app._curve_redraw('scan')
    root.update_idletasks()
    _L19 = app._curve_layout(src='scan')
    _x19a = int(round(_L19['sx'](415.0)))
    _x19b = int(round(_L19['sx'](455.0)))
    _y19 = int((_L19['y0'] + _L19['y1']) // 2)

    app._zoom_press(_E19(_x19a, _y19), 'scan')
    app._zoom_drag(_E19(_x19b, _y19), 'scan')
    _rects19 = [i for i in app.curve_canvas.find_all()
                if app.curve_canvas.type(i) == 'rectangle']
    chk19(len(_rects19) >= 1, '拖动时出现框选竖带（%d 个）' % len(_rects19))
    app._zoom_release(_E19(_x19b, _y19), 'scan')
    _v19 = app.scan_state.view
    chk19(_v19 is not None and abs(_v19[0] - 415.0) < 1.0
          and abs(_v19[1] - 455.0) < 1.0,
          '松开后视野 ≈ 415–455 nm（%r）' % (_v19,))
    chk19(u'双击复位' in app.curve_box.cget('text'),
          '曲线标题写明放大范围与复位方式（%s）'
          % app.curve_box.cget('text').strip())
    _L19b = app._curve_layout(src='scan')
    chk19(abs(_L19b['nm0'] - 415.0) < 1.0
          and abs(_L19b['nm1'] - 455.0) < 1.0
          and 2 <= len(_L19b['pts']) < len(app.scan_state.pts),
          '几何只含视野内点（%d / %d）'
          % (len(_L19b['pts']), len(app.scan_state.pts)))
    chk19(_L19b['vtop'] < _L19['vtop'],
          '纵轴按可见数据重算（%g < %g）' % (_L19b['vtop'], _L19['vtop']))
    _rects19 = [i for i in app.curve_canvas.find_all()
                if app.curve_canvas.type(i) == 'rectangle']
    chk19(not _rects19, '松开后框选竖带消失')

    app._zoom_reset(None, 'scan')
    chk19(app.scan_state.view is None
          and u'双击复位' not in app.curve_box.cget('text'),
          '双击 / 右键复位 → 回到全范围')

    app._zoom_press(_E19(_x19a, _y19), 'scan')
    app._zoom_drag(_E19(_x19a + 5, _y19), 'scan')
    app._zoom_release(_E19(_x19a + 5, _y19), 'scan')
    chk19(app.scan_state.view is None, '拖动 <12 px 不放大（按误触处理）')

    # 亮峰表选视野外的峰 → 自动回全范围，保证高亮看得见
    app._open_peak_table()
    root.update_idletasks()
    app._zoom_press(_E19(_x19a, _y19), 'scan')
    app._zoom_drag(_E19(_x19b, _y19), 'scan')
    app._zoom_release(_E19(_x19b, _y19), 'scan')
    app._peak_select(0)              # 第 1 行 = 410 nm（在 415–455 视野外）
    chk19(app.scan_state.view is None and app.scan_state.highlight is not None,
          '表格选视野外的峰 → 自动回全范围并高亮')
    app._close_peak_table()
    app.scan_state.highlight = None
    app.scan_state.view = None
    app._curve_title_update('scan')
    app._curve_redraw('scan')

    # ---- 20) rc52：单色仪能力快照（渲染 / 事件 / 断开作废）----
    print('\n20) rc52：单色仪能力快照（连接页摘要 / 断开作废）…')
    _p9_ok = True

    def chk20(good, what):
        nonlocal _p9_ok
        print('   %s %s' % ('✅' if good else '✗', what))
        _p9_ok &= good

    import sp_uistate as _us20
    _t20, _f20 = _us20.render_mono_caps(None)
    chk20(u'未读取' in _t20 and _f20 == _us20.C_IDLE,
          '没快照 → "未读取"中性提示（%s）' % _t20)

    _caps20_ok = {
        'serial': 'SR-2357', 'focal_m': 0.4965,
        'gratings': [{'n': 1, 'lines': 1200, 'blaze': '300 nm'},
                     {'n': 2, 'lines': 1200, 'blaze': '850 nm'}],
        'slits': {'1': {'present': True, 'width': 10.0},
                  '2': {'present': None}},
        'flippers': {'2': {'present': True, 'port': 1}},
        'filter': {'present': True, 'count': 6},
        'shutter': False, 'issues': [],
    }
    _t20, _f20 = _us20.render_mono_caps(_caps20_ok)
    chk20(all(k in _t20 for k in
              (u'SR-2357', u'光栅 2 片', u'狭缝 #1', u'出口摆镜',
               u'滤光片轮 6 位', u'快门未装'))
          and _f20 == _us20.sem_fg('note'),
          '能力摘要含身份/光栅/部件（%s）' % _t20)
    _caps20_bad = dict(_caps20_ok, issues=[u'光栅 2 不在位'])
    _t20b, _f20b = _us20.render_mono_caps(_caps20_bad)
    chk20(_f20b == _us20.C_WARN and u'⚠' in _t20b
          and u'1 项不符' in _t20b,
          '有不符 → 黄字 + 短提示（%s）' % _t20b)
    _caps20_straight = dict(_caps20_ok,
                            flippers={'2': {'present': True, 'port': 0}})
    _t20s, _f20s = _us20.render_mono_caps(_caps20_straight)
    chk20(u'出口摆镜 0（直通）' in _t20s,
          '摆镜 port=0 → 摘要明示「直通」（%s）' % _t20s)
    chk20('\n' not in _t20 and '\n' not in _t20b,
          '能力摘要保持一行（连接页高度不变）')

    app.var_flip.set('0')
    app._handle({'t': 'mono_caps', 'caps': _caps20_ok})
    chk20(app._mono_caps is not None
          and u'SR-2357' in app.lbl_caps_summary.cget('text')
          and app.lbl_caps_summary.cget('fg') == _us20.sem_fg('note'),
          'mono_caps 事件 → 连接页摘要更新（%s）'
          % app.lbl_caps_summary.cget('text').splitlines()[0])
    chk20(app.var_flip.get() == '1',
          'mono_caps 里的摆镜实测 port=1 → 单色仪页下拉同步为 1（实际 %s）'
          % app.var_flip.get())
    app._handle({'t': 'mono_caps', 'caps': _caps20_bad})
    chk20(app.lbl_caps_summary.cget('fg') == _us20.C_WARN,
          '有不符 → 摘要转黄字')

    app._handle({'t': 'status', 'sr430': False, 'sham': False, 'hv': None,
                 'connecting': False, 'hv_at_disconnect': None,
                 'disconnected': False, 'sham_err': ''})
    chk20(app._mono_caps is None
          and u'未读取' in app.lbl_caps_summary.cget('text')
          and app.lbl_caps_summary.cget('fg') == _us20.C_IDLE,
          '单色仪断开 / status 报未连 → 能力快照作废（不拿旧快照说在位）')

    # ★ rc62：高压慢升入口（归零仍立即）
    app.scan_active = app.tscan_active = False
    app.aux_task = None
    app.monitoring = False
    app.pre = {'on': False, 'left': 0, 'vals': []}
    app.var_hvmode.set('remote')
    _hv_sent = []
    app.send = _hv_sent.append
    app.var_hv_rate.set('100')
    app.do_hv(-1000)
    chk(_hv_sent == ['hv:-1000,ramp=100'],
        '高压慢升发 ramp 参数（实际 %r）' % (_hv_sent,))
    _hv_sent[:] = []
    app.do_hv(0)
    chk(_hv_sent == ['hv:0'], '高压归零仍立即（实际 %r）' % (_hv_sent,))
    _hv_sent[:] = []
    app.var_hv_rate.set('5')
    app.do_hv(-1000)
    chk(not _hv_sent, '升压速率 5 V/s（越界）→ 拒绝下发')
    app.var_hv_rate.set('100')

    # ★ rc61：鉴别器阈值扫描入口与事件已接上
    chk(app.btn_discscan.cget('text') == u'鉴别器阈值扫描…',
        'SR430 页有「鉴别器阈值扫描…」按钮')
    chk('discscan_done' in sp_gui.App._EVENT_HANDLERS,
        'discscan_done 事件已登记分派')
    # ★ rc68：阈值扫描的 state 段要在界面上说清"为什么没跑完"
    app._ev_discscan_done({'rows': [[-0.002, 100.0, 10, 1]],
                           'file': 'discscan_demo.csv', 'start': -0.002,
                           'stop': -0.010, 'step': 0.002, 'nrec': 2,
                           'aborted': False, 'terminated': False,
                           'state': 'fail2'})
    chk(u'2 点读数失败' in app.var_scan_state.get(),
        'state=fail2 → 界面点名失败点数（%s）' % app.var_scan_state.get())
    app._ev_discscan_done({'rows': [[-0.002, 100.0, 10, 1]],
                           'file': 'discscan_demo.csv', 'start': -0.002,
                           'stop': -0.010, 'step': 0.002, 'nrec': 2,
                           'aborted': False, 'terminated': False,
                           'state': 'incomplete'})
    chk(u'未完成' in app.var_scan_state.get(),
        'state=incomplete → 界面说"未完成"（%s）' % app.var_scan_state.get())
    chk(app.btn_dispsync.cget('text') == u'面板同步…',
        'SR430 页有「面板同步…」按钮（打开画面）')
    app._handle({'t': 'sr430cfg', 'vals': {
        'HSCL': '0', 'VSCL': '1', 'CURS': '1', 'CURW': '123',
        'CURM': '0', 'GRID': '1', 'KCLK': '0', 'ALRM': '1',
        'OUTP': '1', 'TRLV': '-0.2', 'TRSL': '1', 'DCLV': '-0.004',
        'DCSL': '1', 'BCLK': '0', 'BWTH': '14', 'BREC': '1',
        'RSCN': '1', 'BOFF': '0', 'ACMD': '0', 'AUX1': '0',
        'AUX2': '7.24'}})
    chk(u'网格 开' in app.lbl_display.cget('text')
        and u'按键音 关' in app.lbl_display.cget('text'),
        'sr430cfg 的面板显示摘要已渲染（%s）' % app.lbl_display.cget('text'))
    # ★ rc64：面板同步按钮打开画面（不是“点一下直接发固定值”）
    app._link_on = True
    app._stat_sr430 = True
    app.do_sr430_display()
    _panel_tops = [w for w in app.root.winfo_children()
                   if isinstance(w, tk.Toplevel)
                   and w.title() == u'SR430 面板显示同步']
    chk(bool(_panel_tops), '「面板同步…」打开面板同步画面')
    for _w in _panel_tops:
        try:
            _w.destroy()
        except tk.TclError:
            pass

    # ★ rc65：AUX 只读诊断（按钮 + 事件 + 异常红字 + 画面）
    chk(app.btn_auxdiag.cget('text') == u'AUX 诊断…',
        'SR430 页有「AUX 诊断…」按钮')
    chk('auxstat' in sp_gui.App._EVENT_HANDLERS,
        'auxstat 事件已登记分派')
    app._handle({'t': 'auxstat', 'trig_mode': 'A', 'hv_mode': 'remote',
                 'busy': False,
                 'vals': {'AUX1': '5.000000', 'AUX2': '-7.240000',
                          'MCSS': '0', 'SCAN': '0', 'LOCL': '0'}})
    _a1t = app.lbl_aux1_note.cget('text')
    chk(app.lbl_aux1_note.cget('fg') == sp_style.C_ERR
        and u'模式 A' in _a1t,
        '模式 A 下 AUX1≠0 → AUX1 行红字点名原因（%s）' % _a1t)
    app._handle({'t': 'auxstat', 'trig_mode': 'B', 'hv_mode': 'remote',
                 'busy': False,
                 'vals': {'AUX1': '0.000000', 'AUX2': '-7.240000',
                          'MCSS': '0', 'SCAN': '0', 'LOCL': '0'}})
    chk(app.lbl_aux1_note.cget('fg') != sp_style.C_ERR
        and app.lbl_aux1_note.cget('text') == u'V'
        and u'只读' in sp_uitext.help('sr430.aux1.help'),
        '恢复正常电平 → AUX1 行只留单位 V（"只读"说明已收进 tooltip）')
    _aux_sent = []
    app.send = _aux_sent.append
    app.do_aux_diag()
    _aux_tops = [w for w in app.root.winfo_children()
                 if isinstance(w, tk.Toplevel)
                 and w.title() == u'SR430 AUX 诊断（只读）']
    chk(bool(_aux_tops), '「AUX 诊断…」打开只读诊断画面')
    chk(_aux_sent == ['auxstat'],
        '诊断画面只发 auxstat（只读，不写 AUX 电平；实际 %r）' % (_aux_sent,))
    _aux_actual = app._aux_diag_rows['AUX2'][0].cget('text')
    chk(u'-7.240 V' in _aux_actual and u'-1000 V' in _aux_actual,
        '诊断画面显示 AUX2 实测与换算高压（%s）' % _aux_actual)
    chk(app._aux_diag_status.cget('fg') == sp_style.C_OK,
        '两项都正常 → 诊断总状态为绿色（%s）'
        % app._aux_diag_status.cget('text'))
    for _w in _aux_tops:
        try:
            _w.destroy()
        except tk.TclError:
            pass

    # ★ rc59：send 失败（sock=None）时启动类命令的忙态必须回滚
    app.sock = None
    app._sock_lost = False
    app.scan_active = True
    _send_fail_ok = (sp_gui.App.send(app, 'scan:x') is False
                     and app.scan_active is False)
    chk(_send_fail_ok, 'send 失败（sock=None）→ 扫描忙态回滚')

    # ★ rc58：daemon 事件里的路径必须限数据目录（假服务端可伪造）
    _before_path58 = app.scan_state.file
    app._handle({'t': 'scan_done', 'file': r'C:\Windows\win.ini',
                 'points': 5, 'peak_nm': 500})
    chk(app.scan_state.file is None,
        'daemon 事件文件路径越界 → 不采纳（实际 %r）' % app.scan_state.file)
    app.scan_state.file = _before_path58

    # ★ 2026-11-07：分段扫描（段表 / 参数解析 / 升序 / 重叠拒绝 / 忙时禁用 /
    #   曲线段间断线）。结束时切回单段，避免影响后续断言。
    _set('600', '610', '0.1', '1', '14')
    app.var_segmode.set(True)
    app._scan_mode_changed()
    chk(app.fr_segs.winfo_manager() == 'pack',
        '切到分段 → 段表显示（manager=%r）' % app.fr_segs.winfo_manager())
    chk(app._scan_r1.winfo_manager() == '',
        '切到分段 → 单段起止行隐藏（manager=%r）'
        % app._scan_r1.winfo_manager())
    chk(bool(app.seg_rows) and app.seg_rows[0]['vars'][0].get() == '600'
        and app.seg_rows[0]['vars'][1].get() == '610',
        '首段由单段参数预填（%s→%s）'
        % (app.seg_rows[0]['vars'][0].get(),
           app.seg_rows[0]['vars'][1].get()))
    app.seg_rows[0]['vars'][3].set('')
    app._seg_add_row('540', '550', '0.05', '3')
    _p, _e = app._scan_params()
    _rows_dbg = [[v.get() for v in r['vars']] for r in app.seg_rows]
    chk(_e is None and _p and _p.get('multi')
        and len(_p['segs']) == 2
        and _p['segs'][0]['start'] == 540.0
        and _p['segs'][1]['start'] == 600.0,
        '分段参数：两段升序解析（err=%s，rows=%s，segs=%s）'
        % (_e, _rows_dbg,
           _p and [(x['start'], x['stop'], x['step'], x['nrec'])
                   for x in _p['segs']]))
    chk(_p and sum(x['n'] for x in _p['segs']) == _p['n'],
        '分段点数 = 各段点数之和（%s；rows=%s）'
        % (_p and _p['n'], _rows_dbg))
    app.seg_rows[1]['vars'][0].set('609')
    app.seg_rows[1]['vars'][1].set('615')
    _p, _e = app._scan_params()
    chk(_e is not None and u'重叠' in _e,
        '段重叠被拒（%s）' % _e)
    app.seg_rows[1]['vars'][0].set('540')
    app.seg_rows[1]['vars'][1].set('550')
    app._scan_busy(True)
    chk(str(app.seg_rows[0]['entries'][0].cget('state')) == 'disabled'
        and str(app.btn_seg_add.cget('state')) == 'disabled',
        '扫描中 → 段表输入与添加键置灰')
    app._scan_busy(False)
    chk(str(app.seg_rows[0]['entries'][0].cget('state')) == 'normal',
        '扫描结束 → 段表输入恢复')
    app._curve_reset(400.0, 550.0)
    app._curve_add(400.0, 1.0, seg=1)
    app._curve_add(401.0, 2.0, seg=1)
    app._curve_add(540.0, 3.0, seg=2)
    app._curve_add(541.0, 4.0, seg=2)
    _Lseg = app._curve_layout(src='scan')
    chk(_Lseg.get('breaks') == [2],
        '曲线按段断开：breaks=%r（段间空隙不连线）' % _Lseg.get('breaks'))
    app.var_segmode.set(False)
    app._scan_mode_changed()
    _p, _e = app._scan_params()
    chk(app.fr_segs.winfo_manager() == '' and _p and not _p.get('multi')
        and _e is None,
        '切回单段 → 段表隐藏且参数恢复单段（err=%s）' % _e)

    # ★ 2026-11-09：段视图 / 跟随当前段 / 逐段判峰
    app._scan_segs = [{'start': 400.0, 'stop': 401.0},
                      {'start': 540.0, 'stop': 550.0}]
    app._scan_seg_refresh()
    chk(len(app.cbo_segview.cget('values')) == 3,
        '段视图下拉 = 总览 + 2 段（%s）'
        % (app.cbo_segview.cget('values'),))
    app.var_segfollow.set(True)
    app._scan_seg_follow(2)
    chk(app.scan_state.view == (540.0, 550.0)
        and app.cbo_segview.current() == 2,
        '跟随当前段 → 横轴收到第 2 段（view=%s）' % (app.scan_state.view,))
    app.cbo_segview.current(0)
    app._scan_seg_view_changed()
    chk(app.scan_state.view is None,
        '选「总览」→ 横轴复位（view=%s）' % (app.scan_state.view,))

    def _bump(v):
        _v = [10.0] * 11
        _v[5] = v
        return _v
    _pts9 = ([(400.0 + i * 0.1, v) for i, v in enumerate(_bump(100.0))]
             + [(540.0 + i * 0.1, v) for i, v in enumerate(_bump(60.0))])
    _ids9 = [1] * 11 + [2] * 11
    _rows9 = sp_gui.sp_curve.peak_table_segments(_pts9, _ids9)
    chk(bool(_rows9) and {r[0] for r in _rows9} == {1, 2},
        '逐段判峰：两段都出峰且带段号（%s）'
        % ([(r[0], r[2]) for r in _rows9][:4],))

    # ================= 21) 说明文字分层（rc4）=================
    #  ★ 2026-11-10：静态守卫（check_gui_style ⑩–⑫）只能看源码里写了什么；
    #    下面三条**遍历真控件树**，查的是"屏幕上到底长什么样" —— 上一版按钮字号
    #    参差就是靠人眼漏掉的（同为 §六 的教训）。
    print('\n21) 说明文字分层：tooltip / L2 唯一 / 控件行长度 …')
    _s21 = [True]

    def chk21(good, what):
        print('   %s %s' % ('✅' if good else '✗', what))
        _s21[0] = _s21[0] and bool(good)

    def _cjk(s):
        return sum(1 for ch in s if u'\u4e00' <= ch <= u'\u9fff')

    _CTRLS = ('Button', 'TButton', 'Entry', 'TEntry', 'TCombobox',
              'Radiobutton', 'Checkbutton')

    def _row_notes(w):
        """遍历控件树：同一容器里既有控件又有说明 Label 时，Label 的字数。

        ⚠ 只查**行级**容器（Frame）。分区本身（Labelframe）里也会有控件，但那里
          放的是 L2 状态行（如 `lbl_hv_state`），不是"控件旁边的说明"。
        """
        out = []
        kids = list(w.winfo_children())
        if not kids:
            return out
        ctrl_n = sum(1 for c in kids if c.winfo_class() in _CTRLS)
        if ctrl_n and w.winfo_class() != 'Labelframe':
            for c in kids:
                if c.winfo_class() != 'Label' or not c.cget('text'):
                    continue
                out.append((str(c.cget('text')), _cjk(str(c.cget('text')))))
        for c in kids:
            out.extend(_row_notes(c))
        return out

    try:
        # ① tooltip：挂上 → 出现（不等 500 ms 延迟，直接触发内部 _show）
        #   ⚠ 探针窗口必须**可见**（放到屏幕外即可）——Tk 不给 withdraw 的控件
        #     投递 <Enter>；冒烟前面把主窗 withdraw 了，这里临时显示回来。
        root.deiconify()
        root.update()
        _w = tk.Toplevel(root)
        _w.geometry('+4000+4000')
        _lbl = tk.Label(_w, text='x')
        _lbl.pack()
        app._tip(_lbl, 'hv.section.help')
        root.update()                       # 先让探针真的映射出来（viewable）
        _lbl.event_generate('<Enter>', when='now')
        # ⚠ tooltip 的父窗口是 app.root（主窗 Toplevel，不是 Tk root）；
        #   按**内部标题**认，别把前面测试残留的
        #   对话框算进来（那会让"没弹窗"恒为假）。
        def _tip_wins():
            out = []
            for w in app.root.winfo_children():
                if w.winfo_class() != 'Toplevel':
                    continue
                try:
                    if str(w.title()) == 'spectro-tip':
                        out.append(w)
                except Exception:                   # noqa: BLE001
                    pass
            return out

        _tips0 = _tip_wins()
        # 延迟未到 ⇒ 还不该出现（"划过不弹窗"）
        chk21(not _tips0, 'tooltip 悬停未满 500 ms 不弹窗（%d 个）' % len(_tips0))
        _t_end = time.time() + 0.9
        while time.time() < _t_end:                 # 让 after(500) 真正跑到
            root.update()
            time.sleep(0.02)
        _tips1 = _tip_wins()
        chk21(len(_tips1) == 1, 'tooltip 悬停后弹出（%d 个）' % len(_tips1))
        _lbl.event_generate('<Leave>', when='now')
        root.update()
        _tips2 = _tip_wins()
        chk21(not _tips2, 'tooltip 离开即销毁（%d 个）' % len(_tips2))
        _w.destroy()

        # ② 每个分区里 L2 状态标签（名字以 _state 结尾）≤1
        _name_of = {}
        for _k, _v in list(app.__dict__.items()):
            if _k.startswith('lbl_'):
                _name_of[id(_v)] = _k
        _dup = []
        for _page in (app.tab_conn, app.tab_opt, app.tab_sr, app.tab_mode,
                      app.tab_health, app.tab_scan, app.tab_tscan,
                      app.tab_mon, app.tab_export):
            for _sec in _page.winfo_children()[0].winfo_children() \
                    if _page.winfo_children() else ():
                if _sec.winfo_class() != 'Labelframe':
                    continue
                _names = [_name_of.get(id(c), '') for c in _sec.winfo_children()]
                _sts = [n for n in _names if n.endswith('_state')]
                if len(_sts) > 1:
                    _dup.append((str(_sec.cget('text')).strip(), _sts))
        chk21(not _dup, '每个分区最多一条 L2 状态标签（重复：%s）' % (_dup or '无'))

        # ③ 控件行里的说明 Label ≤12 汉字（真控件树）
        _long = []
        for _page in (app.tab_conn, app.tab_opt, app.tab_sr, app.tab_mode,
                      app.tab_health, app.tab_scan, app.tab_tscan,
                      app.tab_mon, app.tab_export):
            for _txt, _n in _row_notes(_page):
                if _n > 12:
                    _long.append((_n, _txt[:26]))
        chk21(not _long, '控件行说明 ≤12 汉字（超长：%s）' % (_long[:3] or '无'))

        # ④ 说明页的 durable 长文来自注册表（不是又抄了一份）
        _help_txt = str(app.txt_help.get('1.0', 'end'))
        _pick = sp_uitext.help('hv.section.help').split(u'。')[0]
        chk21(_pick[:18] in _help_txt,
              '说明页的长文取自 sp_uitext（%r）' % _pick[:18])

        # ⑤ 阶段页序：维护在前、说明在后（rc4 · fun）——
        #   `_open_help_for_current()` 曾经写死 `_select_page(0)`，改序后会切到维护页，
        #   所以这条既查顺序也查"打开说明"仍落在说明页。
        _mp = [p[1] for _s in sp_gui.STAGES if _s[0] == 'maintain' for p in _s[3]]
        chk21(_mp == ['tab_maint', 'tab_help'],
              '「维护与说明」阶段页序 = 维护 → 说明（%s）' % (_mp,))
        app._open_help_for_current()
        chk21(app._selected_page is app.tab_help,
              '「打开说明」仍落在说明页（按页名定位，不写死 index）')
    except Exception as _e:                          # noqa: BLE001
        print('   ✗ 21) 执行异常：%s' % _e)
        _s21[0] = False
    finally:
        try:
            root.withdraw()                          # 恢复"不显示主窗"的默认
        except Exception:                            # noqa: BLE001
            pass

    # ================================================================
    # 22) 耗时模型与真机实测对账（★ 2026-11-20，A 档 S4 §9）
    #   这一节存在的理由：模型错不会报错，只会让人盯着"剩 ~18:00"干等。
    #   2026-11-20 之前 A 档 nrec>1 高估 40~95%，就是没有这类对账。
    # ================================================================
    print('\n22) 耗时模型与真机实测对账（A/B 分模型）…')
    _s22 = [True]

    def chk22(cond, what):
        print('   %s %s' % ('✅' if cond else '✗', what))
        if not cond:
            _s22[0] = False

    try:
        _P = sp_gui.App._point_seconds
        # (nrec, bwth, mode, hz, 实测 s/点, 允许偏差)
        # ★ 2026-11-20：H1/H3/H4 那三组是**旧口径（每条固定睡 0.2 s）**下测的，
        #   自适应间隔上线后它们不再是目标值 —— 留在这里会变成"越改越错"的
        #   反向指标。改用下面「新模型必须比旧式快」的守卫来盯这件事。
        _cases = [
            (1, 14, 'B', 0.0, 1.66, 0.05),     # B 档锚点（2026-10-20 实测）
            (1, 14, 'A', 1.0, 2.02, 0.15),     # P1
            (5, 14, 'A', 1.0, 5.95, 0.25),     # P2
            (1, 11, 'A', 10.0, 1.17, 0.15),    # H2（nrec=1，无记录间隔参与）
            (1, 14, 'A', 10.0, 1.50, 0.15),    # 今天 15:57 的 101 点扫描
            (10, 11, 'A', 10.0, 2.00, 0.15),   # 17:22 弱线 30 点（间隔 0）
            (10, 12, 'A', 10.0, 2.10, 0.15),   # 17:23 弱线 5 点（间隔 0.034）
        ]
        _bad = []
        for _nr, _bw, _tg, _hz, _real, _tol in _cases:
            _est = _P(None, _nr, _bw, _tg, _hz)
            if abs(_est - _real) > _tol:
                _bad.append('%s/%d/%d 估 %.2f 实测 %.2f'
                            % (_tg, _bw, _nr, _est, _real))
        chk22(not _bad, '七组真机实测全部落在容差内（超差：%s）'
                        % ('；'.join(_bad) or '无'))

        # 反向守卫：A 档 nrec>1 曾被高估 40~95%，不能回潮
        chk22(_P(None, 5, 14, 'A', 1.0) < 6.2,
              'A/1Hz/BWTH14/nrec5 不再高估（旧式 8.3 s，今 %.2f s）'
              % _P(None, 5, 14, 'A', 1.0))

        # ★ 2026-11-20：记录间隔改成"按 Tbusy 与 1/f 补差额"后，10 Hz 下
        #   nrec>1 必须明显快于旧口径（旧：每条固定 0.2 s 死等）。
        _h1_new = _P(None, 5, 11, 'A', 10.0)
        _h4_new = _P(None, 10, 9, 'A', 10.0)
        chk22(_h1_new <= 1.75, 'H1（10Hz/BWTH11/nrec5）从旧 2.23 s 降到 %.2f s'
                               % _h1_new)
        chk22(_h4_new <= 2.40, 'H4（10Hz/BWTH9/nrec10）从旧 3.50 s 降到 %.2f s'
                               % _h4_new)
        chk22(abs(_P(None, 10, 9, 'B', 0.0) - 7.72) < 0.3,
              '模式 B 的 nrec=10 不受影响（仍 %.2f s，仍是固定 0.2 s 间隔）'
              % _P(None, 10, 9, 'B', 0.0))

        # 间隔的判据只有一处（sp_std.nrec_gap_s）：B 固定、A 补差额、未登记退回
        import sp_std as _std
        _g = _std.nrec_gap_s
        chk22(abs(_g(9, 'B', 10.0) - 0.2) < 1e-9, 'B 档间隔恒为 0.2 s（与频率无关）')
        chk22(_g(9, 'A', 10.0) == 0.0,
              'A 档 10 Hz + BWTH9：1/f 已够 ⇒ 间隔 0（不必再睡）')
        chk22(abs(_g(14, 'A', 10.0) - 0.236) < 0.005,
              'A 档 10 Hz + BWTH14：Tbusy 0.336 > 1/f ⇒ 补 0.236 s')
        chk22(_g(14, 'A', 1.0) == 0.0, 'A 档 1 Hz：1/f 远大于 Tbusy ⇒ 间隔 0')
        chk22(abs(_g(14, 'A', 0.0) - 0.2) < 1e-9,
              'A 档频率未登记：判不了周期 ⇒ 退回 0.2 s')

        # 模式 B 不受影响：nrec=1 仍等于 10-20 实测锚点
        chk22(abs(_P(None, 1, 14, 'B', 0.0) - 1.66) < 0.02,
              '模式 B 每点仍 = 1.66 s（未把 A 的模型套到 B 上）')

        # 时间扫描两个模式各用自己的固定成本
        class _Stub(object):
            _point_seconds = sp_gui.App._point_seconds

        _ta = sp_gui.App._tscan_estimate(_Stub(), 1, 14, 0.0, 'A', 10.0)
        _tb = sp_gui.App._tscan_estimate(_Stub(), 1, 14, 0.0, 'B', 0.0)
        chk22(0.78 <= _ta <= 1.02, 'tscan A/10Hz/BWTH14 = %.2f s（实测 0.90~1.00）'
                                  % _ta)
        chk22(abs(_tb - 0.96) < 0.05, 'tscan B/BWTH14 = %.2f s（实测 0.96）' % _tb)

        # 剩余时间的融合：前几点信估算、8 点后信实测
        class _Pr(object):
            _prog_pause_t0 = None
            _prog_done = 0
            _prog_total = 20
            _prog_est_s = 33.2

        _pr = _Pr()
        chk22(abs(sp_gui.App._prog_remain(_pr, 0.0) - 33.2) < 0.01,
              '0 点时剩余 = 启动估算（不拿第 1 点外推）')
        _pr._prog_done = 4
        _r4 = sp_gui.App._prog_remain(_pr, 6.0)
        chk22(24.0 <= _r4 <= 27.2, '4 点时剩余 %.1f 落在「实测 24.0」与「估算 27.2」之间'
                                  % _r4)
        _pr._prog_done = 16
        _r16 = sp_gui.App._prog_remain(_pr, 24.0)
        chk22(abs(_r16 - 6.0) < 0.6, '16 点时剩余收敛到实测外推（%.2f ≈ 6.00）' % _r16)
        _pr._prog_pause_t0 = 1.0
        chk22(sp_gui.App._prog_remain(_pr, 24.0) is None, '暂停中不给剩余（会误导）')

        # 唯一来源：后端不能再抄一份公式（只查源码，不 import 32 位后端 ——
        # 它 import 时就会碰 ctypes/GPIB，64 位解释器跑不了）
        _wksrc = open(os.path.join(ROOT, 'py32', 'sp_worker.py'),
                      'r', encoding='utf-8').read()
        chk22('tbusy_s = sp_std.tbusy_s' in _wksrc
              and 'def tbusy_s(' not in _wksrc,
              'Tbusy 的实现只有一份（sp_std），后端只是别名')
        # ★ 2026-11-20：记录间隔也必须走后端同一处 —— 若有人把它改回
        #   `time.sleep(NREC_RECORD_GAP_S)`，A 档就又会每条白睡 0.2 s。
        chk22('sp_std.nrec_gap_s(' in _wksrc
              and 'time.sleep(NREC_RECORD_GAP_S)' not in _wksrc,
              '后端记录间隔走 sp_std.nrec_gap_s（不再固定 sleep 0.2 s）')
        # ★ 2026-11-20：任务外（once / 监测）必须按**登记模式**执行。
        #   现场实测过：修之前 `once` 用的是 daemon 启动时的默认 B，
        #   A 档下仍写 AUX1 ±5 V 并按 B 档文案解释 bit6；监测的 A 档间隔提示
        #   同样被整段跳过。判据收在 `_refresh_mode_if_idle()` 一处。
        # ★ rc45（P0-01）：改为严格读取（配置不可用 → 模式未知并拒绝执行），
        #   不再回退默认 B。
        chk22('t, h, bad = sp_optics.acq_mode_strict()' in _wksrc
              and _wksrc.count('self._refresh_mode_if_idle()') >= 2,
              '任务外读数/监测按登记模式刷新（严格读取；未知则拒绝执行）')
    except Exception as _e:                          # noqa: BLE001
        print('   ✗ 22) 执行异常：%s' % _e)
        _s22[0] = False

    ok = ok and scan_ok and _s10[0] and _s10e[0] and _s10f[0] and _s10g[0] and _s10h[0] and _s10i[0] and _s10i2[0] and _s10i3[0] and _s10j[0] and _s10k[0] and _s10l[0] and _p0_ok and _p1_ok and _p2_ok and _p2c_ok and _p3_ok and _p4_ok and _p5_ok and _p7_ok and _p8_ok and _p9_ok and _s21[0] and _s22[0]
    root.destroy()
    print('\n%s' % ('✅ 冒烟测试全部通过' if ok else '✗ 有检查未通过'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
