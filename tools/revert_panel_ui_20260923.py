# -*- coding: utf-8 -*-
"""回退「SR430 面板状态弹窗」在界面/控制台/客户端里的接线（2026-09-23）。

只做字符串级精确替换：每处都要求**恰好命中 1 次**，否则中止并报告，避免误删其它代码。
保留 py32/sr430_panel.py 本体（离线只读工具，不接界面）。
"""
import pathlib
import sys

ROOT = pathlib.Path(r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24')
report = []


def edit(rel, old, new, label):
    p = ROOT / rel
    s = p.read_text(encoding='utf-8')
    n = s.count(old)
    if n != 1:
        report.append('✗ %-28s 命中 %d 次（应为 1）—— 已中止，未改动' % (label, n))
        return False
    p.write_text(s.replace(old, new), encoding='utf-8')
    report.append('✓ %-28s 已回退' % label)
    return True


def cut_block(rel, start_marker, end_marker, label):
    """删掉 [start_marker, end_marker) 之间的整段（含 start，不含 end）。"""
    p = ROOT / rel
    s = p.read_text(encoding='utf-8')
    if s.count(start_marker) != 1 or s.count(end_marker) != 1:
        report.append('✗ %-28s 起止标记不唯一 —— 已中止，未改动' % label)
        return False
    a = s.index(start_marker)
    b = s.index(end_marker)
    if b <= a:
        report.append('✗ %-28s 标记顺序不对 —— 已中止，未改动' % label)
        return False
    p.write_text(s[:a] + s[b:], encoding='utf-8')
    report.append('✓ %-28s 已删除 %d 字符' % (label, b - a))
    return True


ok = True

# ---- 1) 图形界面：删掉按钮 / 三个方法 / 事件分支 ----
ok &= edit('sp_gui.py',
           """        tk.Button(head, text='读取配置', command=self.do_sr430_read, bg='white',
                  font=('Microsoft YaHei UI', 9)).pack(side='left', padx=(8, 6))
        tk.Button(head, text='面板状态(只读)', command=self.do_sr430_panel, bg='white',
                  font=('Microsoft YaHei UI', 9)).pack(side='left', padx=(0, 6))""",
           """        tk.Button(head, text='读取配置', command=self.do_sr430_read, bg='white',
                  font=('Microsoft YaHei UI', 9)).pack(side='left', padx=(8, 6))""",
           'sp_gui.py 按钮')

ok &= cut_block('sp_gui.py',
                "    def do_sr430_panel(self):",
                "    def _fill_sr430(self, ev):",
                'sp_gui.py 方法(4 个)')

ok &= edit('sp_gui.py',
           """        elif t == 'sr430cfg':
            self._fill_sr430(ev)
        elif t == 'sr430panel':
            self._show_panel(ev)""",
           """        elif t == 'sr430cfg':
            self._fill_sr430(ev)""",
           'sp_gui.py 事件分支')

# ---- 2) 32 位后端：删掉 import / 方法 / 分发 ----
ok &= edit('py32/sp_worker.py',
           """import sp_optics  # noqa: E402  人工登记项（SDK 读不到的，如出口手动狭缝）
import sr430_panel  # noqa: E402  SR430 面板状态只读快照（全是查询命令）""",
           """import sp_optics  # noqa: E402  人工登记项（SDK 读不到的，如出口手动狭缝）""",
           'sp_worker.py import')

ok &= cut_block('py32/sp_worker.py',
                "    def do_sr430_panel(self):",
                "    def do_sr430_set(self, pairs):",
                'sp_worker.py 方法')

ok &= edit('py32/sp_worker.py',
           """    elif cmd == 'sr430:read':
        w.do_sr430_read()
    elif cmd in ('sr430:panel', 'sr430:status', 'panel'):
        w.do_sr430_panel()""",
           """    elif cmd == 'sr430:read':
        w.do_sr430_read()""",
           'sp_worker.py 分发')

# ---- 3) 控制台：删掉 import / 函数 / 菜单项 / 分支 ----
ok &= edit('py32/spectro_console.py',
           """import sp_lock  # noqa: E402  单实例锁：同一台仪器只能被一个程序占用
import sr430_panel  # noqa: E402  SR430 面板状态只读快照（全是查询命令）""",
           """import sp_lock  # noqa: E402  单实例锁：同一台仪器只能被一个程序占用""",
           'spectro_console.py import')

ok &= cut_block('py32/spectro_console.py',
                "def do_panel_status():",
                "MENU_ROWS = [",
                'spectro_console.py 函数')

ok &= edit('py32/spectro_console.py',
           """    ('11', '面板状态快照（只读）', '把 SR430 面板上能读到的**全部**状态读回来（含本地/远程、'
                                 '扫描状态、纵轴刻度、光标、报警开关…），并标出与标准配置不一致的项。'
                                 '全程只有查询命令，不改仪器'),
    ('0', '一键断开并退出', '停采集 → 高压归零 → 释放连接。关电源前必选'),""",
           """    ('0', '一键断开并退出', '停采集 → 高压归零 → 释放连接。关电源前必选'),""",
           'spectro_console.py 菜单项')

ok &= edit('py32/spectro_console.py',
           """            elif cmd == '11':
                do_panel_status()
            elif cmd == '10':
                do_darkbase()""",
           """            elif cmd == '10':
                do_darkbase()""",
           'spectro_console.py 菜单分支')

# ---- 4) 命令行客户端：删掉打印分支与用法行 ----
ok &= edit('py32/sp_client.py',
           """            elif t == 'sr430panel':
                print('%6.1fs  SR430 面板状态（只读）：' % (now - t0))
                for line in (ev.get('text') or '').splitlines():
                    print('            ' + line)
                d = ev.get('diffs') or []
                print('            → %s' % ('⚠ %d 项与标准配置不一致：%s'
                                            % (len(d), '、'.join(str(x[0]) for x in d))
                                            if d else '✅ 全部与标准配置一致'))
            elif t == 'summary':""",
           """            elif t == 'summary':""",
           'sp_client.py 事件分支')

ok &= edit('py32/sp_client.py',
           """    py32\\\\python.exe -u py32\\\\sp_client.py sr430:panel   （只读：面板状态快照 + 与标准配置比对）
""",
           "",
           'sp_client.py 用法行')

print('\n'.join(report))
print('\n结果：%s' % ('全部回退成功 ✅' if ok else '⚠ 有项目未回退（见上）'))
sys.exit(0 if ok else 1)
