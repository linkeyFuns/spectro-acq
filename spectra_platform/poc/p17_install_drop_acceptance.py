# -*- coding: utf-8 -*-
"""P17 验收：装到本机 + 拖放到图标（0.20）。

这两件事都属于"做了但看不出做没做对"的类型：

- 拖放：路径没传到程序里，表现是**界面正常打开、清单是空的**——看着没坏。
- 安装：快捷方式建出来了、但目标/参数写错，表现是**双击没反应**（pythonw 无控制台）。
  更隐蔽的是 `.lnk` 本身：`IShellLinkW` 的 vtable 索引写错不会报错，只会把参数
  写给别的方法，建出来一个能双击、但什么都不做的快捷方式。

所以判据不看"文件存不存在"，而是把 `.lnk` **读回来**逐字段对。

**A 拖放参数**：真起子进程（`--check N` 自停），看它自己的日志里有没有
    "加入 N 个 / 已开始运行"。路径带空格与 `&` 是刻意选的：bat 里拼参数最容易
    在这两个字符上断。
**B 启动脚本**：`%*` 必须原样传给 python；bat 必须纯 ASCII + CRLF（UTF-8 中文会被
    cmd 按 GBK 解码成乱码，然后当命令执行）。
**C 安装器**：复制白名单、快捷方式读写一致、已知文件夹、卸载后目录真的消失。
**D 文档**：入口写没写进用户会看的那两份文档。

用法：
    python poc/p17_install_drop_acceptance.py
"""
import ctypes
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

ROWS = []
BAT_APP = os.path.join(PLATFORM, 'dist', 'bin', 'RUN_APP.bat')
BAT_GUI = os.path.join(PLATFORM, 'dist', 'bin', 'RUN_GUI.bat')
INSTALLER = os.path.join(PLATFORM, 'dist', 'install_app.py')


def check(name, ok, detail=''):
    ROWS.append({'name': name, 'ok': bool(ok), 'detail': str(detail)[:400]})
    print(u'[%s] %-46s %s' % (u'PASS' if ok else u'FAIL', name, detail))
    return ok


def note(name, detail=''):
    ROWS.append({'name': name, 'ok': True, 'detail': str(detail)[:400],
                 'record_only': True})
    print(u'[ .. ] %-46s %s' % (name, detail))


def _load_installer():
    spec = importlib.util.spec_from_file_location('install_app_mod', INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_lnk(mod, path):
    """把 .lnk 读回来：目标、参数、工作目录。读不到返回 {}。"""
    ole32 = ctypes.WinDLL('ole32')
    mod._co_init()
    ptr = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(mod.CLSID_ShellLink), None, 1,
                                ctypes.byref(mod.IID_IShellLinkW),
                                ctypes.byref(ptr))
    if hr != 0 or not ptr.value:
        return {}
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    pf = ctypes.c_void_p()
    ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(mod.GUID),
                       ctypes.POINTER(ctypes.c_void_p))(vt[0])(
        ptr, ctypes.byref(mod.IID_IPersistFile), ctypes.byref(pf))
    if not pf.value:
        return {}
    pvt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    load = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_wchar_p,
                              ctypes.c_int)(pvt[5])
    if load(pf, os.path.abspath(path), 0) != 0:
        return {}
    out = {}
    getpath = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, ctypes.c_wchar_p,
                                 ctypes.c_int, ctypes.c_void_p,
                                 ctypes.c_ulong)(vt[3])
    buf = ctypes.create_unicode_buffer(1024)
    if getpath(ptr, buf, 1024, None, 0) == 0:
        out['path'] = buf.value
    getargs = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p,
                                 ctypes.c_wchar_p, ctypes.c_int)(vt[10])
    buf = ctypes.create_unicode_buffer(1024)
    if getargs(ptr, buf, 1024) == 0:
        out['args'] = buf.value
    getwd = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p,
                               ctypes.c_wchar_p, ctypes.c_int)(vt[8])
    buf = ctypes.create_unicode_buffer(1024)
    if getwd(ptr, buf, 1024) == 0:
        out['workdir'] = buf.value
    return out


# ---------------------------------------------------------------- A 拖放参数

def _run_ui(args, cwd, timeout=90):
    return subprocess.run([sys.executable, '-m', 'spectra_ui'] + args,
                          cwd=cwd, capture_output=True, text=True,
                          errors='replace', timeout=timeout)


def part_a(tmp):
    print(u'\n--- A 拖放参数（真起子进程） ---')
    files = os.path.join(tmp, 'files')
    os.makedirs(files, exist_ok=True)
    odd = os.path.join(files, 'a b&c.csv')          # 空格 + &：bat 拼参数的死穴
    for name in (odd, os.path.join(files, 'second.csv'), os.path.join(files, 'third.csv')):
        with open(name, 'w', encoding='utf-8') as f:
            f.write('wavelength,counts\n')
            for i in range(30):
                f.write('%g,%d\n' % (500 + i * 0.5, 100 + i))

    out = os.path.join(tmp, 'out_a')
    r = _run_ui([odd, '--check', '5', '--no-browser', '--root', tmp, '--out', out],
                PLATFORM)
    ok = r.returncode == 0 and u'加入 1 个' in r.stdout and u'已开始运行' in r.stdout
    check(u'A1 拖入单个文件（路径含空格与 &）', ok,
          u'rc=%d %s' % (r.returncode, (r.stdout or r.stderr).strip().splitlines()[-1:]))

    sub = os.path.join(tmp, 'subdir')
    os.makedirs(sub, exist_ok=True)
    for name in ('x.csv', 'y.csv'):
        with open(os.path.join(sub, name), 'w', encoding='utf-8') as f:
            f.write('wavelength,counts\n500,10\n501,12\n')
    r = _run_ui([sub, '--check', '5', '--no-browser', '--root', tmp,
                 '--out', os.path.join(tmp, 'out_b')], PLATFORM)
    check(u'A2 拖入目录（递归展开）', u'加入 2 个' in r.stdout,
          (r.stdout or r.stderr).strip().splitlines()[-1:] or u'rc=%d' % r.returncode)

    r = _run_ui([os.path.join(tmp, 'nope.csv'), '--check', '3', '--no-browser',
                 '--root', tmp, '--out', os.path.join(tmp, 'out_c')], PLATFORM)
    check(u'A3 不存在的路径只记一条，不中断启动',
          r.returncode == 0 and u'未找到 1 个' in r.stdout,
          u'rc=%d' % r.returncode)

    r = _run_ui(['--not-a-flag', '--check', '3', '--no-browser'], PLATFORM)
    check(u'A4 未知开关仍按错参拒绝（不被当路径吞掉）',
          r.returncode != 0 and 'not-a-flag' in (r.stderr or ''),
          u'rc=%d' % r.returncode)


# ---------------------------------------------------------------- B 启动脚本

def part_b():
    print(u'\n--- B 启动脚本 ---')
    bad = []
    for p in (BAT_APP, BAT_GUI):
        raw = open(p, 'rb').read()
        name = os.path.basename(p)
        if b'%*' not in raw:
            bad.append('%s 没有传 %%*' % name)
        if any(ch > 127 for ch in raw):
            bad.append('%s 含非 ASCII' % name)
        if raw.count(b'\r\n') != raw.count(b'\n'):
            bad.append('%s 行尾不是全 CRLF' % name)
    check(u'B1 两个启动脚本都原样传递参数', not bad, u'；'.join(bad) or u'%* + ASCII + CRLF')

    raw = open(BAT_APP, 'rb').read().decode('ascii', 'replace')
    check(u'B2 启动脚本里写明拖放用法（可发现性）',
          'Drag' in raw and 'icon' in raw)

    # bat 不自己解析路径：一旦它开始按 " 或空格拆分，带空格的文件名就断了。
    check(u'B3 bat 不解析路径（交给 python 的 parse_known_args）',
          'shift' not in raw.lower() and '%~1' not in raw,
          u'no shift / no %~1')


# ---------------------------------------------------------------- C 安装器

def part_c(tmp):
    print(u'\n--- C 安装器 ---')
    mod = _load_installer()

    # C1 复制白名单：造一棵假包树，里面塞上应该被跳过的目录
    src = os.path.join(tmp, 'fakepkg')
    os.makedirs(os.path.join(src, 'spectra_ui'), exist_ok=True)
    os.makedirs(os.path.join(src, 'env', 'Scripts'), exist_ok=True)
    os.makedirs(os.path.join(src, '_ui_out'), exist_ok=True)
    os.makedirs(os.path.join(src, 'dist', 'out'), exist_ok=True)
    for rel in ('spectra_ui/app.js', 'env/Scripts/python.exe', '_ui_out/x.png',
                'dist/out/old.zip', 'VERSION', 'install_app.py'):
        p = os.path.join(src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            f.write('x')
    dst = os.path.join(tmp, 'fakedst')
    n = mod.copy_tree(src, dst)
    got = set()
    for root, _d, files in os.walk(dst):
        for name in files:
            got.add(os.path.relpath(os.path.join(root, name), dst).replace('\\', '/'))
    want = set(['spectra_ui/app.js', 'VERSION', 'install_app.py'])
    check(u'C1 复制跳过 env/ 产物目录 dist/ 与 zip', got == want,
          u'%d 个文件 %s' % (n, sorted(got)))

    # C2 快捷方式：写进去的四个字段必须能原样读回来
    lnk = os.path.join(tmp, u'\u5149\u8c31\u540e\u5904\u7406.lnk')
    target = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                          'System32', 'notepad.exe')
    icon = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                        'System32', 'shell32.dll')
    ok, info = mod.make_shortcut(
        lnk, target, args='-m spectra_ui --app --tray --root "D:\\data"',
        workdir=tmp, icon=icon, desc=u'\u5149\u8c31\u6570\u636e\u540e\u5904\u7406')
    back = read_lnk(mod, lnk) if ok else {}
    same = (os.path.normcase(back.get('path', '')) == os.path.normcase(target)
            and '--tray' in back.get('args', '')
            and 'spectra_ui' in back.get('args', '')
            and os.path.normcase(back.get('workdir', '').replace('/', '\\'))
            == os.path.normcase(tmp))
    check(u'C2 快捷方式写读一致（目标/参数/工作目录）', ok and same,
          info if not ok else u'%r' % back)
    check(u'C3 中文文件名与中文描述', ok and os.path.isfile(lnk),
          u'%d bytes' % (os.path.getsize(lnk) if os.path.isfile(lnk) else 0))

    # C4 已知文件夹：桌面可能在 OneDrive 下，不能拼 %USERPROFILE%\Desktop
    desk = mod.known_folder(mod.FOLDERID_Desktop, '')
    prog = mod.known_folder(mod.FOLDERID_Programs, '')
    check(u'C4 桌面与开始菜单路径取自系统', os.path.isdir(desk) and os.path.isdir(prog),
          u'%s | %s' % (desk, prog))

    # C5 真装一次（不建 env、不建快捷方式、不跑自检）到临时目录。
    # SPECTRA_USERDIR 把"安装记录 / 输出目录"也指到临时目录——验收不能往
    # 用户真实的 %LOCALAPPDATA% 里写东西，更不能覆盖已有的安装记录。
    tgt = os.path.join(tmp, 'installed')
    udir = os.path.join(tmp, 'userdir')
    env = dict(os.environ, SPECTRA_USERDIR=udir)
    shutil.copy2(INSTALLER, os.path.join(src, 'install_app.py'))
    r = subprocess.run([sys.executable, os.path.join(src, 'install_app.py'),
                        '--dir', tgt, '--no-env', '--no-shortcut', '--no-test'],
                       capture_output=True, text=True, errors='replace', env=env)
    need = ['install_app.py', 'Uninstall.bat', 'VERSION', 'spectra_ui/app.js']
    miss = [k for k in need if not os.path.isfile(os.path.join(tgt, k.replace('/', os.sep)))]
    rec = os.path.join(udir, 'install.json')
    check(u'C5 装到临时目录：文件齐 + 生成卸载入口 + 安装记录',
          r.returncode == 0 and not miss and os.path.isfile(rec),
          u'缺 %r' % (miss,) if miss else u'rc=0')

    # C6 卸载：解释器在安装目录外时必须真的把目录删掉
    r = subprocess.run([sys.executable, os.path.join(tgt, 'install_app.py'),
                        '--uninstall', '--yes'],
                       capture_output=True, text=True, errors='replace', env=env)
    gone = not os.path.isdir(tgt)
    check(u'C6 卸载后程序目录真的消失', r.returncode == 0 and gone,
          u'rc=%d gone=%s' % (r.returncode, gone))

    # C7 启动参数里的输出目录必须是用户数据目录，不是程序目录
    txt = open(INSTALLER, encoding='utf-8').read()
    check(u'C7 快捷方式的输出目录在用户数据目录下',
          "os.path.join(user_dir(), 'out')" in txt
          and "os.path.join(target, 'out')" not in txt,
          u'user_dir()/out')


# ---------------------------------------------------------------- D 文档

def part_d():
    print(u'\n--- D 文档与版本 ---')
    quick = open(os.path.join(PLATFORM, 'docs', u'快速上手.md'), encoding='utf-8').read()
    check(u'D1 快速上手写了安装入口与拖放',
          'INSTALL_APP' in quick and u'拖到' in quick and u'卸载' in quick)
    dist_doc = open(os.path.join(PLATFORM, 'docs', u'分发与回退说明.md'),
                    encoding='utf-8').read()
    check(u'D2 分发说明写了卸载、拖放与 SmartScreen',
          'Uninstall' in dist_doc and u'拖到' in dist_doc and 'SmartScreen' in dist_doc)
    ver = open(os.path.join(PLATFORM, 'VERSION'), encoding='utf-8').readline().strip()
    check(u'D3 版本号为 0.21.0', ver == '0.21.0', ver)


def main():
    tmp = tempfile.mkdtemp(prefix='p17_')
    try:
        part_a(tmp)
        part_b()
        part_c(tmp)
        part_d()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print('=' * 70)
    ok = sum(1 for c in ROWS if c['ok'])
    n = len(ROWS)
    print(u'P17 安装与拖放：%d/%d 通过（其中 %d 条为记录项）'
          % (ok, n, sum(1 for c in ROWS if c.get('record_only'))))
    for c in ROWS:
        if not c['ok']:
            print(u'  FAIL %s  %s' % (c['name'], c['detail']))
    print('=' * 70)
    with open(os.path.join(HERE, 'p17_result.json'), 'w', encoding='utf-8') as f:
        json.dump({'all_passed': ok == n, 'total': n, 'passed': ok,
                   'checks': ROWS}, f, ensure_ascii=False, indent=1)
    return 0 if ok == n else 1


if __name__ == '__main__':
    sys.exit(main())
