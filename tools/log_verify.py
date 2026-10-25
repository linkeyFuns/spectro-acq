# -*- coding: utf-8 -*-
r"""日志增强验收（R1）：分级推断 / 时间戳 / 过滤 / 搜索 / 行数上限 / 导出。

无头运行：不连仪器、不拉起后端、不弹窗（与 gui_smoke_test.py 同款打桩）。
必须用界面同一个解释器（tkinter 只有它带）：
    C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe tools\log_verify.py

返回码 0 = 全部通过。
"""
import os
import re
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import socket as _realsock          # noqa: E402
import tkinter as tk                # noqa: E402

FAILS = []


def check(what, good, detail=''):
    print('   %s %s%s' % ('✅' if good else '✗', what,
                          ('  (%s)' % detail) if detail else ''))
    if not good:
        FAILS.append(what)


class _StubSock:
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
        return iter(())


def _patch_socket(mod):
    stub = types.ModuleType('socket_stub')
    for name in dir(_realsock):
        try:
            setattr(stub, name, getattr(_realsock, name))
        except Exception:
            pass
    stub.socket = _StubSock
    mod.socket = stub


def main():
    import sp_gui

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
        showerror=lambda *a, **k: None, askokcancel=lambda *a, **k: False)

    tmpdir = tempfile.mkdtemp(prefix='logverify_')
    out_path = os.path.join(tmpdir, 'out.txt')
    sp_gui.filedialog = types.SimpleNamespace(
        asksaveasfilename=lambda *a, **k: out_path)

    print('1) 建无头窗口 + 实例化 App …')
    root = tk.Tk()
    root.withdraw()
    app = sp_gui.App(root)
    print('   ✅ 界面已建立（%d 个控件）'
          % len(list(iter_children(root))))

    # ---------- 2) 分级推断 ----------
    print('\n2) 日志分级推断（内容/显式 tag → 级别）…')
    # ★ 2026-10-07 fun 定的三档语义：
    #   绿 ok=成功｜橙 warn=警告但不影响正常使用｜红 err=影响正确结果或有危险
    cases = [
        ('普通信息', None, 'info'),
        ('✅ 自检全绿，可以开工', None, 'ok'),
        ('⚠ 单色仪保活失败', None, 'warn'),# 运维提示，不必当红
        ('✗ 读数失败', None, 'err'),
        ('▶ 1/51 660.00 nm 16901 cps', None, 'scan'),
        ('  光栅        1', 'dev', 'dev'),          # 模拟 field 明细
        ('旧调用写法', 'issue', 'err'),              # 向后兼容
        ('旧调用写法2', 'ok', 'ok'),                 # 向后兼容
        # ---- 以下是 fun 语义的分档回归（2026-10-07）----
        # 红：数据不可信 / 结论不成立 / 丢数据 / 超限
        ('★ 遮光基线**不平**，拿去扣减不可靠', None, 'err'),
        ('遮光基线无法用于扣减', None, 'err'),
        ('高压偏离工作点 —— 计数率与其他次不可比', None, 'err'),
        ('连续 10 次读不到计数 → 停止', None, 'err'),
        ('有效点不足 3 个，数据不足已丢弃文件', None, 'err'),
        ('已终止：当前采到的那一点作废、未落盘。', None, 'err'),
        ('数据不足，未生成文件', None, 'err'),
        ('超过平台区上限', None, 'err'),
        # 橙：操作/运维提示，不影响判读
        ('当前没有扫描在跑', None, 'warn'),
        ('建议重测对应基线', None, 'warn'),
        ('基线已 13.0 小时前测的', None, 'warn'),
        # 绿：成功
        ('扫描完成：151 点', None, 'ok'),
        ('进光预检通过', None, 'ok'),
    ]
    app._log_clear()
    for msg, tag, _want in cases:
        app._log(msg, tag)
    got = [lv for _ts, lv, _m in app.log_lines]
    want = [c[2] for c in cases]
    check('%d 种输入全部判到期望级别（绿/橙/红三档语义）' % len(cases), got == want,
          '得到 %s' % got)

    # ---------- 3) 时间戳格式 ----------
    print('\n3) 时间戳格式 `[HH:MM:SS]` …')
    ts_list = [ts for ts, _lv, _m in app.log_lines]
    ok_ts = all(re.match(r'^\d{2}:\d{2}:\d{2}$', t) for t in ts_list)
    check('时间戳全部为 HH:MM:SS', ok_ts, '例：%s' % (ts_list[0] if ts_list else '—'))
    txt = app.text.get('1.0', 'end-1c')
    check('正文行以 [时间戳] 开头', txt.startswith('[%s]' % ts_list[0]),
          repr(txt.splitlines()[0][:24]))
    check('时间戳有独立的 ts 标签（浅灰，与正文分开）',
          bool(app.text.tag_cget('ts', 'foreground')),
          'ts 前景色 = %s' % app.text.tag_cget('ts', 'foreground'))

    # ---------- 4) 级别过滤 ----------
    print('\n4) 级别过滤（取消勾选即隐藏）…')
    dev_lines = [m for _ts, lv, m in app.log_lines if lv == 'dev']
    app.log_filter['dev'].set(False)
    app._log_apply_filter()
    shown = app.text.get('1.0', 'end-1c')
    check('取消「细节」后该行不上屏',
          dev_lines and dev_lines[0] not in shown,
          '隐藏了 %d 行 dev' % len(dev_lines))
    check('其它级别不受影响（ok 行仍在）',
          '自检全绿' in app.text.get('1.0', 'end-1c'))
    app.log_filter['dev'].set(True)
    app._log_apply_filter()
    check('重新勾选「细节」后行恢复',
          dev_lines[0] in app.text.get('1.0', 'end-1c'))

    # ---------- 5) 自检报错自动展开 dev ----------
    print('\n5) 自检报错 → dev 自动展开（否则红字看不见）…')
    app._log_clear()
    app.log_filter['dev'].set(False)
    app._log_apply_filter()
    app._handle({'t': 'field', 'name': '出口摆镜', 'value': '位置 0', 'ok': False})
    app._handle({'t': 'summary', 'ok': False, 'n': 1})
    after = app.text.get('1.0', 'end-1c')
    check('summary 报错后 dev 被自动勾上', bool(app.log_filter['dev'].get()))
    check('异常明细行已可见', '出口摆镜' in after)

    # ---------- 6) 行数上限 ----------
    print('\n6) 行数上限（防长时间运行卡顿）…')
    app._log_clear()
    for i in range(sp_gui.LOG_MAX_LINES + 120):
        app._log('填充行 %d' % i)
    check('缓冲被裁剪到上限 %d' % sp_gui.LOG_MAX_LINES,
          len(app.log_lines) == sp_gui.LOG_MAX_LINES,
          '实际 %d 行' % len(app.log_lines))
    check('保留的是最新的行（最旧的已丢弃）',
          app.log_lines[-1][2] == '填充行 %d' % (sp_gui.LOG_MAX_LINES + 119),
          '末行 = %s' % app.log_lines[-1][2])

    # ---------- 7) 搜索高亮 ----------
    print('\n7) 关键字搜索高亮…')
    app._log_clear()
    app._log('扫描开始 600 → 700 nm')
    app._log('目标波长 660.0 nm')
    app._log('扫描结束')
    app.var_search.set('660')
    app._log_search()
    hl = app.text.tag_ranges('hl')
    check('命中处加上了 hl 标签', len(hl) >= 2, '命中 %d 处' % (len(hl) // 2))
    check('hl 有背景色（可辨识）',
          bool(app.text.tag_cget('hl', 'background')),
          '背景 = %s' % app.text.tag_cget('hl', 'background'))
    app.var_search.set('')
    app._log_search()
    check('清空搜索词后高亮消失', len(app.text.tag_ranges('hl')) == 0)

    # ---------- 8) 目录下无异常 ----------
    print('\n8) 导出日志…')
    app._log_clear()
    app._log('普通信息')
    app._log('⚠ 警告信息')
    app._log('✗ 错误信息')
    app.log_filter['warn'].set(False)          # 故意隐藏一级，看导出是否仍完整
    app._log_apply_filter()
    app._log_export()
    ok_file = os.path.isfile(out_path)
    check('导出文件已生成', ok_file, out_path)
    if ok_file:
        with open(out_path, encoding='utf-8') as f:
            content = f.read()
        check('导出内容含全部级别（含被隐藏的 warn）',
              '⚠ 警告信息' in content and '✗ 错误信息' in content)
        check('导出内容带级别标签',
              '] warn' in content and '] err' in content,
              repr([ln for ln in content.splitlines() if 'warn' in ln][:1]))
    app.log_filter['warn'].set(True)

    # ---------- 9) 颜色 tag 与 sp_style 一致 ----------
    print('\n9) 各字符级的前景色与 sp_style 常量一致…')
    # ★ rc53：扫描日志改用「数据色」C_DATA（深蓝），不再与主操作品牌蓝同色；
    #   守卫跟着常量走 —— 不要把颜色值写死在测试里。
    expect = {'info': sp_gui.C_TEXT, 'ok': sp_gui.C_OK, 'warn': sp_gui.C_WARN,
              'err': sp_gui.C_BAD, 'scan': sp_gui.C_DATA, 'dev': sp_gui.C_MUTED}
    for lv, want_c in expect.items():
        got_c = app.text.tag_cget(lv, 'foreground')
        check('%-5s → %s' % (lv, want_c), str(got_c).lower() == want_c.lower(),
              '实际 %s' % got_c)

    root.destroy()
    try:
        os.remove(out_path)
        os.rmdir(tmpdir)
    except OSError:
        pass

    print()
    print('=' * 60)
    if FAILS:
        print(' ✗ 失败 %d 项：%s' % (len(FAILS), ' / '.join(FAILS)))
        print('=' * 60)
        return 1
    print(' ✅ 日志增强验收全部通过')
    print('=' * 60)
    return 0


def iter_children(w):
    for c in w.winfo_children():
        yield c
        for g in iter_children(c):
            yield g


if __name__ == '__main__':
    sys.exit(main())
