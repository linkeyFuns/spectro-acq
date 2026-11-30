# -*- coding: utf-8 -*-
"""系统原生的"打开文件 / 选择文件夹"对话框（ctypes，无第三方依赖）。

## 为什么要有这个文件

页内那套自制目录浏览器（`browse.py` + 弹窗）是**给浏览器打的补丁**：网页拿
不到系统的文件对话框。桌面程序没有这个限制，而系统对话框里有快速访问、最近
位置、网络位置和搜索框——用户认的是那个，不是我们自己画的列表。

`browse.py` 不删：非 Windows、或对话框弹不出来时，前端回退到页内浏览，功能
不会因此缺失。

## 三个"不报错但结果错"的坑

1. **`OPENFILENAMEW` 少写一个字段不会报错。** 布局必须与 SDK 逐字段一致
   （`lpstrFile` 前后各有一个 `DWORD` 长度，`nFileOffset/nFileExtension` 是
   `WORD`，末尾还有 `pvReserved/dwReserved/FlagsEx`）。写错以后
   `GetOpenFileNameW` 返回 0，`CommDlgExtendedError()` **也返回 0**——而 0
   恰好表示"用户取消"。症状于是变成"点浏览没反应"，看起来像用户自己关掉了。
   所以这里有一道 `_check_sizes()`：算出来的结构大小必须等于 SDK 的已知值，
   对不上就直接报错，不往下调。

2. **多选时 `lpstrFile` 不是一条路径。** 它是一串 `\\0` 分隔的
   `目录\\0文件名1\\0文件名2\\0\\0`。按单条路径处理会得到"目录"，而那个目录
   确实存在 ⇒ 前端把目录当文件加进清单，跑起来报"解析失败"。

3. **对话框会跑到浏览器窗口后面。** owner 取调用瞬间的前台窗口
   （`GetForegroundWindow`）；不给 owner 时系统当成"无主"对话框，在前台窗口
   持续刷新（本程序每 2.5 秒轮询一次）的情况下容易被压到下面，用户以为没弹。

## 这里为什么不做拖放

浏览器拖进来的 `File` 对象**没有真实路径**（安全设计），只能把字节上传再落盘
成副本。那样分析的是一份副本，产物里的来源路径也指向副本——对可复现性是净
损失。拖放只在"壳能拿到路径"时才有意义，见 `docs/快速上手.md` 的口径说明。
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading

IS_WIN = (sys.platform == 'win32')

OFN_HIDEREADONLY = 0x00000004
OFN_NOCHANGEDIR = 0x00000008        # 不许对话框替我们改进程 cwd
OFN_ALLOWMULTISELECT = 0x00000200
OFN_EXPLORER = 0x00080000
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000

BIF_RETURNONLYFSDIRS = 0x0001
BIF_NEWDIALOGSTYLE = 0x0040        # 带左侧导航栏的新式对话框（需要 OLE 初始化）

MAX_PATH_BUF = 32768               # 多选时可能很长；Windows 自己就用 32 KB 缓冲
_INIT_LOCK = threading.Lock()      # 同一时刻只允许一个选择框


class _PickError(Exception):
    pass


class _OPENFILENAMEW(ctypes.Structure):
    """与 `<commdlg.h>` 的 OPENFILENAMEW 逐字段对应，**顺序不能动**。"""
    _fields_ = [
        ('lStructSize', wt.DWORD),
        ('hwndOwner', wt.HWND),
        ('hInstance', wt.HINSTANCE),
        ('lpstrFilter', wt.LPCWSTR),
        ('lpstrCustomFilter', wt.LPWSTR),
        ('nMaxCustFilter', wt.DWORD),
        ('nFilterIndex', wt.DWORD),
        ('lpstrFile', wt.LPWSTR),
        ('nMaxFile', wt.DWORD),
        ('lpstrFileTitle', wt.LPWSTR),
        ('nMaxFileTitle', wt.DWORD),
        ('lpstrInitialDir', wt.LPCWSTR),
        ('lpstrTitle', wt.LPCWSTR),
        ('Flags', wt.DWORD),
        ('nFileOffset', wt.WORD),
        ('nFileExtension', wt.WORD),
        ('lpstrDefExt', wt.LPCWSTR),
        ('lCustData', wt.LPARAM),
        ('lpfnHook', ctypes.c_void_p),
        ('lpTemplateName', wt.LPCWSTR),
        ('pvReserved', ctypes.c_void_p),
        ('dwReserved', wt.DWORD),
        ('FlagsEx', wt.DWORD),
    ]


class _BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ('hwndOwner', wt.HWND),
        ('pidlRoot', ctypes.c_void_p),
        ('pszDisplayName', wt.LPWSTR),
        ('lpszTitle', wt.LPCWSTR),
        ('ulFlags', wt.UINT),
        ('lpfn', ctypes.c_void_p),
        ('lParam', wt.LPARAM),
        ('iImage', ctypes.c_int),
    ]


#: 已知的 SDK 结构大小：(OPENFILENAMEW, BROWSEINFOW)，按指针宽度分。
#: x64 的 OPENFILENAMEW 是 152 字节、BROWSEINFOW 是 64 字节，这是长期不变的
#: ABI 事实（Win32 下分别是 76 与 32）。写死它就是为了让"漏字段"当场露馅。
_EXPECTED = {4: (76, 32), 8: (152, 64)}

#: 文件类型过滤。结束必须是两个 NUL；漏一个的话对话框里的下拉框会是空的，
#: 而文件列表照样能显示——又一个"看起来正常"的静默错误。
FILTER = ('数据文件 (*.csv;*.txt;*.tsv;*.dat;*.xlsx;*.xls)\0'
          '*.csv;*.txt;*.tsv;*.dat;*.xlsx;*.xls\0'
          '全部文件 (*.*)\0*.*\0\0')


def _check_sizes():
    width = ctypes.sizeof(ctypes.c_void_p)
    want = _EXPECTED.get(width)
    if want is None:
        raise _PickError('不认识的指针宽度 %d，无法确认对话框结构布局' % width)
    got = (ctypes.sizeof(_OPENFILENAMEW), ctypes.sizeof(_BROWSEINFOW))
    if got != want:
        raise _PickError(
            '对话框结构大小不符（实测 %r，应为 %r）。\n'
            '这是结构体字段写错或漏写——继续调用只会得到"用户取消"，'
            '所以宁可直接报错。' % (got, want))


def _user32():
    u = ctypes.WinDLL('user32', use_last_error=True)
    u.GetForegroundWindow.restype = wt.HWND
    u.GetForegroundWindow.argtypes = []
    return u


def _owner(parent=None):
    """对话框的 owner 窗口。拿不到就 None（对话框仍可用，只是可能不置顶）。"""
    if parent:
        return parent
    try:
        hwnd = _user32().GetForegroundWindow()
    except (OSError, AttributeError):
        return None
    return hwnd or None


def _co_init():
    """OLE 初始化。`BIF_NEWDIALOGSTYLE` 下的文件夹对话框需要它。

    失败不算错：已经初始化过（`RPC_E_CHANGED_MODE`）或系统里没有 OLE，
    对话框通常仍能弹出来。这里不 `CoUninitialize` —— 调用发生在一次性的
    HTTP 线程上，线程结束时会自行释放。
    """
    try:
        ctypes.WinDLL('ole32').CoInitializeEx(None, 0x2)   # APARTMENTTHREADED
    except (OSError, AttributeError):
        pass


def parse_multi(text):
    """把 `lpstrFile` 缓冲内容拆成路径列表。

    单选：一条完整路径。
    多选：`目录\\0名字1\\0名字2\\0\\0`。

    判据是**段数**，不是"第一段像不像目录"——按后者猜会在
    "单选且路径以分隔符结尾"这种边界上出错，而那种错只表现为"多了一条
    莫须有的文件"。
    """
    parts = list(text.split('\x00'))
    while parts and not parts[-1]:
        parts.pop()
    if not parts:
        return []
    if len(parts) == 1:
        return [parts[0]]
    base = parts[0]
    return [os.path.join(base, n) for n in parts[1:] if n]


def pick(kind='file', multi=True, title=None, initial=None, parent=None):
    """弹系统对话框。

    返回 `{'paths': [...], 'cancelled': bool, 'unsupported': bool, 'error': str|None}`。
    三种"没结果"必须分得清：
      - `cancelled=True`  用户按了取消 → 前端什么都不做，不算错误；
      - `unsupported=True` 本平台没有这个对话框 → 前端回退页内浏览；
      - `error` 非空      对话框出错 → 前端提示并回退页内浏览。
    把三者混成"空列表"，界面就只能猜，而猜错的表现是"点了没反应"。
    """
    if not IS_WIN:
        return {'paths': [], 'cancelled': False, 'unsupported': True, 'error': None}
    if not _INIT_LOCK.acquire(False):
        return {'paths': [], 'cancelled': False, 'unsupported': False,
                'error': '已经有一个选择框开着，请先在它里面选完或取消'}
    try:
        if kind == 'dir':
            paths = _pick_dir(title, initial, parent)
        else:
            paths = _pick_files(multi, title, initial, parent)
    except _PickError as e:
        return {'paths': [], 'cancelled': False, 'unsupported': False,
                'error': str(e)}
    except OSError as e:
        return {'paths': [], 'cancelled': False, 'unsupported': False,
                'error': '调用系统对话框失败：%s' % e}
    finally:
        _INIT_LOCK.release()
    return {'paths': paths, 'cancelled': not paths, 'unsupported': False,
            'error': None}


def _pick_files(multi, title, initial, parent):
    _check_sizes()
    comdlg = ctypes.WinDLL('comdlg32', use_last_error=True)
    comdlg.GetOpenFileNameW.restype = wt.BOOL
    comdlg.GetOpenFileNameW.argtypes = [ctypes.POINTER(_OPENFILENAMEW)]
    comdlg.CommDlgExtendedError.restype = wt.DWORD
    comdlg.CommDlgExtendedError.argtypes = []

    buf = ctypes.create_unicode_buffer(MAX_PATH_BUF)
    ofn = _OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(_OPENFILENAMEW)
    ofn.hwndOwner = _owner(parent)
    ofn.lpstrFilter = FILTER
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wt.LPWSTR)
    ofn.nMaxFile = MAX_PATH_BUF
    ofn.lpstrTitle = title or '选择要处理的光谱文件'
    if initial and os.path.isdir(initial):
        ofn.lpstrInitialDir = initial
    ofn.Flags = (OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST
                 | OFN_NOCHANGEDIR | OFN_HIDEREADONLY)
    if multi:
        ofn.Flags |= OFN_ALLOWMULTISELECT

    if not comdlg.GetOpenFileNameW(ctypes.byref(ofn)):
        err = comdlg.CommDlgExtendedError()
        # 0 = 用户取消（正常）；非 0 = 真出错。这两个不能合并。
        if err:
            raise _PickError('系统文件对话框出错（CommDlgExtendedError=%d）' % err)
        return []
    return parse_multi(buf[:])


def _pick_dir(title, initial, parent):
    _check_sizes()
    _co_init()
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(_BROWSEINFOW)]
    shell.SHGetPathFromIDListW.restype = wt.BOOL
    shell.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
    ole = ctypes.WinDLL('ole32', use_last_error=True)
    ole.CoTaskMemFree.restype = None
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]

    name = ctypes.create_unicode_buffer(260)
    bi = _BROWSEINFOW()
    bi.hwndOwner = _owner(parent)
    bi.pszDisplayName = ctypes.cast(name, wt.LPWSTR)
    bi.lpszTitle = title or '选择数据所在的文件夹'
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE

    pidl = shell.SHBrowseForFolderW(ctypes.byref(bi))
    if not pidl:
        # 这个 API 不返回错误码：NULL 就是"取消"，没有第二种解释。
        return []
    try:
        path = ctypes.create_unicode_buffer(MAX_PATH_BUF)
        if not shell.SHGetPathFromIDListW(ctypes.c_void_p(pidl), path):
            raise _PickError('选中的位置不是文件系统目录（例如"此电脑"）')
        return [path.value] if path.value else []
    finally:
        ole.CoTaskMemFree(ctypes.c_void_p(pidl))
