# -*- coding: utf-8 -*-
"""系统托盘图标（纯 ctypes，不引第三方包）。

**为什么必须有它**：桌面版是用 `pythonw.exe` 起的，没有控制台窗口。
服务原本靠「关掉这个命令行窗口」或 `Ctrl+C` 停止——两者在 pythonw 下都不存在。
没有托盘的话，用户只能去任务管理器结束进程，而那样 `finally` 里的
`httpd.shutdown()` 不会执行，端口和输出目录可能被半截状态占着。

菜单：打开界面 / 打开输出目录 / 关于 / 退出。

实现要点（都是踩过才知道的）：
  - 必须是**普通隐藏窗口**，不能用 message-only 窗口：message-only 收不到
    广播消息，任务栏重启时发来的 `TaskbarCreated` 就收不到，图标会永久消失。
  - 所有 Win32 函数都要显式写 `argtypes`/`restype`。64 位下默认按 int 传参
    会把指针截成 32 位，症状是"函数返回失败但 GetLastError 是 0"。
  - `WNDPROC` 的 Python 回调对象必须一直被引用着，否则被 GC 掉之后
    下一条消息进来直接崩（访问冲突，无 Python 栈）。
"""
import ctypes
import ctypes.wintypes as wt
import os

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
LR_SHARED = 0x8000
IDI_APPLICATION = 32512
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080
SM_CXSMICON, SM_CYSMICON = 49, 50

CMD_OPEN, CMD_OUT, CMD_ABOUT, CMD_QUIT = 1001, 1002, 1003, 1004

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [('Data1', wt.DWORD), ('Data2', wt.WORD), ('Data3', wt.WORD),
                ('Data4', ctypes.c_ubyte * 8)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', wt.UINT),
                ('lpfnWndProc', WNDPROC),
                ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int),
                ('hInstance', wt.HINSTANCE),
                ('hIcon', wt.HANDLE),
                ('hCursor', wt.HANDLE),
                ('hbrBackground', wt.HANDLE),
                ('lpszMenuName', wt.LPCWSTR),
                ('lpszClassName', wt.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD),
                ('hWnd', wt.HWND),
                ('uID', wt.UINT),
                ('uFlags', wt.UINT),
                ('uCallbackMessage', wt.UINT),
                ('hIcon', wt.HANDLE),
                ('szTip', wt.WCHAR * 128),
                ('dwState', wt.DWORD),
                ('dwStateMask', wt.DWORD),
                ('szInfo', wt.WCHAR * 256),
                ('uVersion', wt.UINT),
                ('szInfoTitle', wt.WCHAR * 64),
                ('dwInfoFlags', wt.DWORD),
                ('guidItem', GUID),
                ('hBalloonIcon', wt.HANDLE)]


_user32 = ctypes.WinDLL('user32', use_last_error=True)
_shell32 = ctypes.WinDLL('shell32', use_last_error=True)
_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

_user32.DefWindowProcW.restype = LRESULT
_user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.RegisterClassW.restype = wt.ATOM
_user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
_user32.CreateWindowExW.restype = wt.HWND
_user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
_user32.DestroyWindow.argtypes = [wt.HWND]
_user32.LoadImageW.restype = wt.HANDLE
_user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                               ctypes.c_int, ctypes.c_int, wt.UINT]
_user32.DestroyIcon.argtypes = [wt.HANDLE]
_user32.CreatePopupMenu.restype = wt.HMENU
_user32.AppendMenuW.restype = wt.BOOL
_user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
_user32.TrackPopupMenu.restype = ctypes.c_int
_user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND,
                                   ctypes.c_void_p]
_user32.DestroyMenu.argtypes = [wt.HMENU]
_user32.SetForegroundWindow.argtypes = [wt.HWND]
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
_user32.GetMessageW.restype = ctypes.c_int
_user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.DispatchMessageW.restype = LRESULT
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.PostQuitMessage.argtypes = [ctypes.c_int]
_user32.PostMessageW.restype = wt.BOOL
_user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.RegisterWindowMessageW.restype = wt.UINT
_user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_shell32.Shell_NotifyIconW.restype = wt.BOOL
_shell32.Shell_NotifyIconW.argtypes = [wt.DWORD,
                                       ctypes.POINTER(NOTIFYICONDATAW)]
_kernel32.GetModuleHandleW.restype = wt.HMODULE
_kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]


class TrayUnavailable(RuntimeError):
    """当前环境没有可用桌面（服务会话、远程无桌面等）。"""


class Tray:
    """托盘图标 + 消息泵。`run()` 阻塞，`stop()` 可从任意线程调用。"""

    def __init__(self, title, icon_path, on_open, on_outdir, on_about,
                 on_quit=None):
        self.title = title
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_outdir = on_outdir
        self.on_about = on_about
        self.on_quit = on_quit
        self.hwnd = None
        self._hicon = None
        self._alive = False
        self._cls = 'SpectraTrayWnd'
        self._taskbar_created = 0

    # ---------------------------------------------------------------- 内部

    def _nid(self, flags=NIF_MESSAGE | NIF_ICON | NIF_TIP):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.title[:127]
        return nid

    def _add_icon(self):
        nid = self._nid()
        ok = _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        if not ok:
            # 任务栏还没准备好（开机自启时常见）：稍后由 TaskbarCreated 补上
            return False
        self._alive = True
        return True

    def _menu(self):
        hmenu = _user32.CreatePopupMenu()
        _user32.AppendMenuW(hmenu, MF_STRING, CMD_OPEN, u'打开界面')
        _user32.AppendMenuW(hmenu, MF_STRING, CMD_OUT,
                           u'打开输出目录')
        _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        _user32.AppendMenuW(hmenu, MF_STRING, CMD_ABOUT, u'关于')
        _user32.AppendMenuW(hmenu, MF_STRING, CMD_QUIT, u'退出')
        return hmenu

    def _show_menu(self):
        hmenu = self._menu()
        try:
            pt = wt.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            # 必须先前置窗口，否则点菜单外面菜单不消失（经典 Win32 坑）
            _user32.SetForegroundWindow(self.hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                pt.x, pt.y, 0, self.hwnd, None)
        finally:
            _user32.DestroyMenu(hmenu)
        if cmd:
            self._fire(cmd)
        _user32.PostMessageW(self.hwnd, 0x0000, 0, 0)   # WM_NULL，让菜单彻底关掉

    def _fire(self, cmd):
        cb = {CMD_OPEN: self.on_open, CMD_OUT: self.on_outdir,
              CMD_ABOUT: self.on_about, CMD_QUIT: self.on_quit}.get(cmd)
        if cb is None:
            return
        try:
            cb()
        except Exception:                     # noqa: BLE001
            # 回调里的异常若冒进 ctypes 回调，会变成无 Python 栈的崩溃
            pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            code = int(lparam) & 0xFFFF   # 低字是鼠标消息
            if code in (0x0205, 0x0203):  # WM_RBUTTONUP / WM_LBUTTONDBLCLK
                self._show_menu()
            elif code == 0x0202:          # WM_LBUTTONUP
                self._fire(CMD_OPEN)
            return 0
        if msg == WM_COMMAND:
            self._fire(int(wparam) & 0xFFFF)
            return 0
        if msg == WM_CLOSE:
            _user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            if self._alive:
                nid = self._nid()
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self._alive = False
            _user32.PostQuitMessage(0)
            return 0
        if msg == self._taskbar_created and self._taskbar_created:
            self._add_icon()              # 资源管理器重启后把图标挂回去
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _create(self):
        hinst = _kernel32.GetModuleHandleW(None)
        self._proc = WNDPROC(self._wndproc)        # 必须持有引用
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = self._cls
        if not _user32.RegisterClassW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err not in (1410,):                 # ERROR_CLASS_ALREADY_EXISTS
                raise TrayUnavailable('RegisterClassW failed: %d' % err)
        self.hwnd = _user32.CreateWindowExW(
            0, self._cls, self.title, 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            raise TrayUnavailable('CreateWindowExW failed: %d'
                                  % ctypes.get_last_error())
        self._taskbar_created = _user32.RegisterWindowMessageW(u'TaskbarCreated')

        cx = _user32.GetSystemMetrics(SM_CXSMICON) or 16
        cy = _user32.GetSystemMetrics(SM_CYSMICON) or 16
        if self.icon_path and os.path.isfile(self.icon_path):
            self._hicon = _user32.LoadImageW(
                None, self.icon_path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        if not self._hicon:
            # 没有 .ico 也要能用：退到系统默认应用图标。
            # 系统图标走 MAKEINTRESOURCE，**必须带 LR_SHARED**——不带时
            # LoadImageW 返回 0 且 GetLastError 也是 0，图标变成一块空白。
            self._hicon = _user32.LoadImageW(
                None, wt.LPCWSTR(IDI_APPLICATION), IMAGE_ICON, cx, cy,
                LR_SHARED)
        self._add_icon()

    # ---------------------------------------------------------------- 对外

    def run(self):
        """阻塞跑消息循环，直到退出菜单被点或 `stop()` 被调用。"""
        self._create()
        msg = wt.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
        return 0

    def stop(self):
        if not self.hwnd:
            return
        if not _user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0):
            # 消息泵还没起来时直接销毁窗口，避免残留一个空壳
            _user32.DestroyWindow(self.hwnd)
