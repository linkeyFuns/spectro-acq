# -*- coding: utf-8 -*-
"""一键安装 / 卸载：把绿色包放到固定位置，并在桌面与开始菜单建入口。

用法（双击 `bin\\INSTALL_APP.bat` 等价于第一条）：

    python install_app.py                # 装到 %LOCALAPPDATA%\\Programs\\SpectraPlatform
    python install_app.py --no-env       # 只放文件，不建 venv
    python install_app.py --no-shortcut  # 不建快捷方式
    python install_app.py --uninstall    # 卸载（默认保留输出目录）
    python install_app.py --uninstall --purge   # 连输出目录一起删

**为什么不做 PyInstaller**：离线 wheelhouse 里没有它，装它就得联网；而它把
numpy + matplotlib 打进单文件是 200 MB 起，还要处理一堆 hidden import。
绿色包 + venv 已经能做到"解压即用"，安装脚本真正要补的只有两件事：
**放对位置**（别留在下载目录里等被清理）和**有入口**（桌面/开始菜单）。

**为什么快捷方式不指向 .bat**：cmd 会先弹一个黑窗再 `start` 出去，闪一下。
双击安装就是奔着"像个软件"去的，这一下闪窗把答案写成"不是"。
所以快捷方式直接指向 `env\\Scripts\\pythonw.exe`，参数固定。

**为什么不调 cscript/PowerShell 建快捷方式**：脚本宿主是杀软重点照顾的对象
（本机策略里 cscript 直接被判为 LOLBin）。IShellLink 是 Windows 自己的
COM 接口，用 ctypes 调它不引入任何依赖，也不会被杀软当成"脚本执行"。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP_NAME = 'SpectraPlatform'
LNK_NAME = u'光谱后处理'

# 路径白名单：这些目录不复制。env 由安装脚本自己重建；产物目录属于用户数据。
SKIP_DIRS = set(['env', '__pycache__', '_ui_out', '_pkgcheck', '_st', '_selftest_tmp',
                 '.git', '.idea', '.vscode', 'dist'])
SKIP_SUFFIX = ('.pyc', '.zip')


# ------------------------------------------------------------------ 基础工具

class GUID(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_ulong), ('Data2', ctypes.c_ushort),
                ('Data3', ctypes.c_ushort), ('Data4', ctypes.c_ubyte * 8)]


CLSID_ShellLink = GUID(0x00021401, 0, 0, (ctypes.c_ubyte * 8)(0xC0, 0, 0, 0, 0, 0, 0, 0x46))
IID_IShellLinkW = GUID(0x000214F9, 0, 0, (ctypes.c_ubyte * 8)(0xC0, 0, 0, 0, 0, 0, 0, 0x46))
IID_IPersistFile = GUID(0x0000010b, 0, 0, (ctypes.c_ubyte * 8)(0xC0, 0, 0, 0, 0, 0, 0, 0x46))
FOLDERID_Desktop = GUID(0xB4BFCC3A, 0xDB2C, 0x424C,
                        (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
FOLDERID_Programs = GUID(0xA77F5D77, 0x2E2B, 0x44C3,
                         (ctypes.c_ubyte * 8)(0xA6, 0xA2, 0xAB, 0xA6, 0x01, 0x05, 0x4A, 0x51))

# IShellLinkW 的 vtable 顺序不能猜：IUnknown 占 0–2，接着 GetPath(3) … SetPath(20)。
# 写错索引不会报错，只会把参数写给别的方法——快捷方式建出来是空的。
_VT_SET_PATH = 20
_VT_SET_DESC = 7
_VT_SET_WORKDIR = 9
_VT_SET_ARGS = 11
_VT_SET_ICON = 17


def _co_init():
    try:
        ctypes.WinDLL('ole32').CoInitialize(None)
    except OSError:
        pass


def known_folder(fid, fallback):
    """SHGetKnownFolderPath。桌面可能被 OneDrive 重定向，不能拼 %USERPROFILE%\\Desktop。"""
    try:
        shell32 = ctypes.WinDLL('shell32')
        ole32 = ctypes.WinDLL('ole32')
        buf = ctypes.c_wchar_p()
        shell32.SHGetKnownFolderPath.restype = ctypes.HRESULT
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wt.DWORD, wt.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p)]
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None,
                                          ctypes.byref(buf))
        if hr != 0:
            raise OSError('SHGetKnownFolderPath 0x%08x' % (hr & 0xffffffff))
        path = buf.value
        ole32.CoTaskMemFree(buf)
        return path
    except (OSError, AttributeError):
        return fallback


def make_shortcut(lnk_path, target, args='', workdir='', icon='', desc=''):
    """建一个 .lnk。返回 (ok, 说明)。失败不抛异常——安装不能因为入口失败而回滚。"""
    _co_init()
    ole32 = ctypes.WinDLL('ole32')
    ptr = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(CLSID_ShellLink), None, 1,
                                ctypes.byref(IID_IShellLinkW), ctypes.byref(ptr))
    if hr != 0 or not ptr.value:
        return False, 'CoCreateInstance 0x%08x' % (hr & 0xffffffff)
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

    def call(idx, *argtypes):
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vt[idx])

    try:
        call(_VT_SET_PATH, ctypes.c_wchar_p)(ptr, target)
        if args:
            call(_VT_SET_ARGS, ctypes.c_wchar_p)(ptr, args)
        if workdir:
            call(_VT_SET_WORKDIR, ctypes.c_wchar_p)(ptr, workdir)
        if icon:
            call(_VT_SET_ICON, ctypes.c_wchar_p, ctypes.c_int)(ptr, icon, 0)
        if desc:
            call(_VT_SET_DESC, ctypes.c_wchar_p)(ptr, desc)
        pf = ctypes.c_void_p()
        call(0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
            ptr, ctypes.byref(IID_IPersistFile), ctypes.byref(pf))
        if not pf.value:
            return False, 'QueryInterface(IPersistFile) 失败'
        pvt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        save = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p,
                                  ctypes.c_wchar_p, ctypes.c_int)(pvt[6])
        hr = save(pf, os.path.abspath(lnk_path), 1)
        if hr != 0:
            return False, 'Save 0x%08x' % (hr & 0xffffffff)
        return True, lnk_path
    finally:
        try:
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])
            release(ptr)
        except (OSError, ValueError):
            pass


def find_python313():
    """找一个 3.13 64 位解释器。wheelhouse 只有 cp313-win_amd64。"""
    cand = []
    try:
        r = subprocess.run(['py', '-3.13', '-c',
                            'import sys,struct;print(sys.executable,'
                            'struct.calcsize("P")*8)'],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            cand.append(r.stdout.strip().split(' ', 1)[0])
    except (OSError, subprocess.SubprocessError):
        pass
    cand.append(sys.executable)
    for exe in cand:
        if not exe:
            continue
        try:
            r = subprocess.run([exe, '-c',
                                'import sys,struct;print(sys.version_info[:2],'
                                'struct.calcsize("P")*8)'],
                               capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode != 0:
            continue
        if '(3, 13) 8' in r.stdout:
            return exe
    return None


def copy_tree(src, dst):
    """复制包内容。返回 (文件数, 跳过目录)。"""
    n = 0
    os.makedirs(dst, exist_ok=True)
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if rel == '.':
            rel = ''
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        target = os.path.join(dst, rel) if rel else dst
        os.makedirs(target, exist_ok=True)
        for name in sorted(files):
            if name.endswith(SKIP_SUFFIX):
                continue
            s = os.path.join(root, name)
            shutil.copy2(s, os.path.join(target, name))
            n += 1
    return n


def user_dir():
    """用户数据目录（安装记录与输出目录都在这里）。

    `SPECTRA_USERDIR` 是给测试和便携部署用的覆盖口：不设它就是标准位置，
    设了它，验收脚本才能在不碰真实桌面/真实输出的前提下跑完整流程。
    """
    p = os.environ.get('SPECTRA_USERDIR')
    if p:
        return p
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
                        APP_NAME)


def read_version(root):
    try:
        with open(os.path.join(root, 'VERSION'), 'r', encoding='utf-8') as f:
            return f.readline().strip()
    except OSError:
        return '?'


# ------------------------------------------------------------------ 安装

def install(args):
    _co_init()
    # 开发树里这个脚本在 dist/ 下，包里在根目录。两种位置都要能装：
    # 找"含 spectra_ui/ 的那一层"，而不是假设脚本就在包根。
    src = HERE
    if not os.path.isdir(os.path.join(src, 'spectra_ui')):
        up = os.path.dirname(HERE)
        if os.path.isdir(os.path.join(up, 'spectra_ui')):
            src = up
    target = os.path.abspath(args.dir or os.path.join(
        os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
        'Programs', APP_NAME))
    if not os.path.isdir(os.path.join(src, 'spectra_ui')):
        print('[FAIL] 这个脚本必须放在包根目录（和 spectra_ui/ 同级）。')
        return 2
    if os.path.abspath(src) == target:
        print('[SKIP] 已经在安装目录里，不复制。')

    print('安装到：%s' % target)
    if os.path.abspath(src) != target:
        n = copy_tree(src, target)
        print('  复制 %d 个文件（跳过 env/、产物目录、*.zip）' % n)

    pyw = os.path.join(target, 'env', 'Scripts', 'pythonw.exe')
    py = os.path.join(target, 'env', 'Scripts', 'python.exe')
    if not os.path.isfile(py) and not args.no_env:
        base = find_python313()
        if base is None:
            print('[WARN] 找不到 Python 3.13 64 位，跳过建环境。')
            print('       核心功能不需要它；只有出图需要。')
            print('       装好 Python 后跑 bin\\INSTALL_OFFLINE.bat 即可补上。')
        else:
            print('  建 env（离线安装 wheelhouse）…')
            r = subprocess.run([base, '-m', 'venv', os.path.join(target, 'env')],
                               cwd=target)
            if r.returncode == 0:
                r = subprocess.run(
                    [py, '-m', 'pip', 'install', '--no-index',
                     '--find-links', os.path.join(target, 'wheelhouse'),
                     '-r', os.path.join(target, 'requirements.lock.txt')],
                    cwd=target)
            if r.returncode != 0:
                print('[WARN] 环境没装成，快捷方式会退回 RUN_APP.bat（会闪黑窗）。')

    made = []
    if not args.no_shortcut:
        desktop = known_folder(FOLDERID_Desktop,
                               os.path.join(os.path.expanduser('~'), 'Desktop'))
        programs = known_folder(FOLDERID_Programs, os.path.join(
            os.environ.get('APPDATA') or '', r'Microsoft\Windows\Start Menu\Programs'))
        icon = os.path.join(target, 'spectra_ui', 'assets', 'app.ico')
        out = os.path.join(user_dir(), 'out')
        # 快捷方式的参数里**不写 %USERPROFILE%**：.lnk 存的是字面串，环境变量
        # 能不能展开取决于启动方（资源管理器/开始菜单/第三方启动器各不相同）。
        # 装的时候一次性解析成真实路径，三种入口行为一致。
        home = os.path.expanduser('~')
        ver = read_version(target)
        launch = ('-m spectra_ui --app --tray --root "%s" --out "%s"' % (home, out))
        if os.path.isfile(pyw):
            spec = [
                (os.path.join(desktop, LNK_NAME + '.lnk'), dict(
                    target=pyw, args=launch, workdir=target, icon=icon,
                    desc=u'光谱数据后处理 v%s' % ver)),
                (os.path.join(programs, LNK_NAME + '.lnk'), dict(
                    target=pyw, args=launch, workdir=target, icon=icon,
                    desc=u'光谱数据后处理 v%s' % ver))]
        else:
            spec = [(os.path.join(desktop, LNK_NAME + '.lnk'), dict(
                target=os.path.join(target, 'bin', 'RUN_APP.bat'),
                workdir=target, icon=icon, desc=u'光谱数据后处理'))]
        for lnk, kw in spec:
            ok, info = make_shortcut(lnk, **kw)
            print('  %s %s' % ('[OK]  ' if ok else '[WARN]', info))
            if ok:
                made.append(lnk)

    # 卸载入口：装到哪里就写到哪里，不用用户记路径。
    un_bat = os.path.join(target, 'Uninstall.bat')
    with open(un_bat, 'w', encoding='ascii', newline='\r\n') as f:
        f.write('@echo off\n'
                'REM Remove shortcuts, then this folder. Output files are kept\n'
                'REM unless you pass --purge.\n'
                'setlocal\n'
                'cd /d "%~dp0"\n'
                'set "PY=env\\Scripts\\python.exe"\n'
                'if not exist "%PY%" set "PY=python"\n'
                '"%PY%" install_app.py --uninstall\n')
    print('  [OK]   Uninstall.bat')

    rec = {'app': APP_NAME, 'version': read_version(target), 'target': target,
           'installed': time.strftime('%Y-%m-%d %H:%M:%S'),
           'shortcuts': made, 'pythonw': pyw if os.path.isfile(pyw) else ''}
    rec_dir = user_dir()
    try:
        os.makedirs(rec_dir, exist_ok=True)
        with open(os.path.join(rec_dir, 'install.json'), 'w', encoding='utf-8') as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print('  [WARN] 记录安装信息失败：%s' % e)

    if not args.no_test and os.path.isfile(py):
        print('  自检…')
        r = subprocess.run([py, 'selftest.py'], cwd=target, capture_output=True,
                           text=True, errors='replace')
        tail = [l for l in (r.stdout or '').strip().splitlines() if l.strip()]
        print('  %s' % (tail[-1] if tail else '（无输出，rc=%d）' % r.returncode))

    print('')
    if made:
        print('装好了。桌面和开始菜单里都有「%s」。' % LNK_NAME)
    else:
        print('装好了（没建快捷方式）。启动：%s' % target)
    print('卸载：%s' % un_bat)
    return 0


# ------------------------------------------------------------------ 卸载

def _remove_quiet(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def uninstall(args):
    target = os.path.abspath(os.path.dirname(HERE)) if os.path.basename(HERE) == 'bin' \
        else os.path.abspath(HERE)
    rec_path = os.path.join(user_dir(), 'install.json')
    shortcuts = []
    try:
        with open(rec_path, 'r', encoding='utf-8') as f:
            rec = json.load(f)
        shortcuts = rec.get('shortcuts') or []
        target = rec.get('target') or target
    except (OSError, ValueError):
        pass

    if not args.yes:
        print('将删除：%s' % target)
        print('（输出目录 %s 保留）' % os.path.join(user_dir(), 'out'))
        ans = input('确认卸载？输入 y 回车：').strip().lower()
        if ans != 'y':
            print('已取消。')
            return 1

    for lnk in shortcuts:
        if _remove_quiet(lnk):
            print('  删除 %s' % lnk)

    if args.purge:
        out = os.path.join(user_dir(), 'out')
        shutil.rmtree(out, ignore_errors=True)
        print('  删除输出目录 %s' % out)
    _remove_quiet(rec_path)

    # 两种情形分开处理，不能用一套：
    #  - 解释器就在安装目录里（env\Scripts\python.exe）：运行中的 exe 删不掉自己
    #    所在的目录，必须交给一个脱离的子进程，等本进程退出后再删；
    #  - 解释器在外面（用系统 python 跑的）：直接删，带重试。
    # 原来一律走前者，结果是"卸载看着成功、目录还在"——而没人会再去检查一次。
    temp = os.environ.get('TEMP') or os.path.expanduser('~')
    os.chdir(temp)
    inside = os.path.abspath(sys.executable).lower().startswith(
        os.path.abspath(target).lower() + os.sep)
    if inside:
        print('  程序目录会在本窗口关闭后删除…')
        code = ('import time,shutil\n'
                'time.sleep(2.0)\n'
                'shutil.rmtree(%r, ignore_errors=True)\n' % target)
        subprocess.Popen([sys.executable, '-c', code], cwd=temp,
                         creationflags=0x00000008 | 0x00000200,
                         close_fds=True)
    else:
        print('  删除程序目录…')
        for _ in range(10):
            shutil.rmtree(target, ignore_errors=True)
            if not os.path.isdir(target):
                break
            time.sleep(0.5)
        if os.path.isdir(target):
            print('  [WARN] 还有文件删不掉，重启后再删一次：%s' % target)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=u'光谱后处理平台 · 安装 / 卸载')
    ap.add_argument('--dir', default=None,
                    help=u'安装目录（默认 %LOCALAPPDATA%\\Programs\\SpectraPlatform）')
    ap.add_argument('--no-env', action='store_true', help=u'不建 venv（不装 matplotlib）')
    ap.add_argument('--no-shortcut', action='store_true', help=u'不建快捷方式')
    ap.add_argument('--no-test', action='store_true', help=u'装完不跑自检')
    ap.add_argument('--uninstall', action='store_true', help=u'卸载')
    ap.add_argument('--purge', action='store_true', help=u'卸载时连输出目录一起删')
    ap.add_argument('--yes', action='store_true', help=u'卸载不再确认')
    args = ap.parse_args(argv)
    return uninstall(args) if args.uninstall else install(args)


if __name__ == '__main__':
    sys.exit(main())
