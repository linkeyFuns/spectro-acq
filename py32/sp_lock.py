# -*- coding: utf-8 -*-
"""光谱仪程序单实例锁

同一台仪器（单色仪 + SR430）只能被一个程序占用。之前实测：
两个程序同时连，后到的那个会因为设备被占而挂死/连不上。

用法：
    from sp_lock import acquire, release, holder
    if not acquire('gui'):
        print('已有实例在跑:', holder())
"""
import ctypes
import ctypes.wintypes as w
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# ★ 2026-10-24（P3）：daemon 每次启动写一份会话凭据（token/pid/port）。
#   客户端连上后先发 `auth:<token>`。
# ★ rc58（安全加固）：**默认强制认证**；只有显式设 SPECTRO_REQUIRE_TOKEN=0
#   才关闭（给旧外部脚本留一个明确的、可见的退路，而不是默认敞开）。
# ★ rc59：会话 token 放在**当前用户的私有目录**（LOCALAPPDATA 默认 ACL 只给
#   本用户），不再放在程序根目录 —— 发布到 Program Files / 多用户机器时，
#   根目录的继承 ACL 可能让其他本地用户读到 token。
_LA = os.environ.get('LOCALAPPDATA') or ''
SESSION_DIR = os.path.join(_LA, 'SpectroConsole') if _LA else BASE
SESSION = os.path.join(SESSION_DIR, '.spectro_session.json')
# ★ rc45（P1-05）：**仪器占用锁**与 SESSION 同放到用户级共享目录，不再跟着
#   程序目录走 —— 旧实现下开发版与发布版（两套目录）各持一把 `BASE/.spectro_lock.json`，
#   两把锁互不知情，同时启动就能同时连同一台仪器。没有 LOCALAPPDATA 时才退回
#   程序目录（兼容旧环境）。`holder()/acquire()/release()` 一律经 lock_path() 取它。
LOCK = (os.path.join(SESSION_DIR, '.spectro_lock.json')
        if _LA else os.path.join(BASE, '.spectro_lock.json'))


def read_session():
    """读 daemon 写下的会话凭据 → dict 或 None（没有/损坏都当没有）。"""
    try:
        with open(SESSION, 'r', encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def session_token():
    """当前 daemon 会话 token（没有就空串）。"""
    return (read_session() or {}).get('token') or ''


def send_auth(sock):
    """连上 daemon 后先发 auth 行（所有自带客户端的唯一实现）。"""
    tok = session_token()
    if tok:
        sock.sendall(('auth:%s\n' % tok).encode('utf-8'))


def lock_path(name=None):
    """锁文件路径。

    ⚠ `name=None` → 默认的**仪器占用锁**：daemon / worker / console 共用一把，
      它们互斥是有意的（同一台仪器只能被一个程序握着）。
      传 `name` → 另一把独立的锁（互不干扰）。2026-10-09 加，给 64 位 GUI 用：
      界面不能去抢 daemon 那把（服务常驻、一直持锁），但它自己也该防双开。
    """
    if not name:
        return LOCK
    return os.path.join(BASE, '.spectro_%s_lock.json' % name)

PROCESS_SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258
WAIT_OBJECT_0 = 0
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87

# ★ 2026-10-24（P0）：必须 use_last_error=True —— 否则 OpenProcess 失败后
#   拿不到可靠的 Win32 错误码，只能把"看不见"当成"死了"。
_K32 = ctypes.WinDLL('kernel32.dll', use_last_error=True)
_K32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_K32.OpenProcess.restype = w.HANDLE
_K32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
_K32.WaitForSingleObject.restype = w.DWORD
_K32.CloseHandle.argtypes = [w.HANDLE]


def _open_for_check(pid):
    """OpenProcess 探针 → (handle, last_error)。独立成函数，便于自测打桩。"""
    h = _K32.OpenProcess(PROCESS_SYNCHRONIZE, False, pid)
    return h, (0 if h else ctypes.get_last_error())


def _alive(pid):
    """进程是否还活着 → True / False / None（无法判断）。

    ★★ 2026-10-24（P0）：旧实现只要 OpenProcess 失败就返回 False。
      权限不足（ACCESS_DENIED：daemon 以管理员跑、不同会话、安全软件拦）
      也会失败 ⇒ holder() 把**活锁当死锁删掉**，第二个进程随即打开同一台
      仪器。现在只有 ERROR_INVALID_PARAMETER（PID 不存在）才算确定死亡；
      判不了就返回 None，由调用方按"可能被占用"处理。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    h, err = _open_for_check(pid)
    if not h:
        if err == ERROR_ACCESS_DENIED:
            return True                    # 进程存在，只是打不开
        if err == ERROR_INVALID_PARAMETER:
            return False                   # PID 不存在
        return None                        # 未知错误：别替它下结论
    try:
        r = _K32.WaitForSingleObject(h, 0)
        if r == WAIT_TIMEOUT:
            return True
        if r == WAIT_OBJECT_0:
            return False
        return None
    finally:
        _K32.CloseHandle(h)


_HELD = {}


def holder(name=None):
    """返回当前持锁者信息 dict，无锁或已失效返回 None（失效锁安全清理）。"""
    try:
        with open(lock_path(name), 'r', encoding='utf-8') as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    # ★ 2026-10-24（P0）：锁文件损坏/半截写入不再让调用方崩（以前
    #   `int(info.get('pid'))` 对 null / [] / "abc" 会抛 AttributeError/ValueError，
    #   daemon 直接起不来）。没有可用 PID ⇒ 按失效锁处理。
    if not isinstance(info, dict):
        _clean_stale(name, None)
        return None
    try:
        pid = int(info.get('pid', 0) or 0)
    except (TypeError, ValueError):
        _clean_stale(name, None)
        return None
    alive = _alive(pid) if pid > 0 else False
    if alive is True or alive is None:
        # None = 判不了。宁可挡住（拒绝启动），也不冒"双开仪器"的风险。
        return info
    _clean_stale(name, info)
    return None


def _clean_stale(name, seen):
    """清理失效锁：先拿 `.clean` 原子守卫，再复核内容仍是 seen 才删。

    ★ rc58：旧实现只凭 holder() 读到的那一份内容就 os.remove ——
      A 判死锁 → C 建新活锁 → A 删掉 C 的锁 → A 自己再建锁，两边都以为独占。
      现在：① `.clean` 用 O_CREAT|O_EXCL 保证只有一个清理者；
            ② 清理前重读锁文件，内容必须仍等于 seen（否则说明已被别人换掉）。
    """
    p = lock_path(name)
    guard = p + '.clean'
    try:
        gfd = os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # 清理者自己崩了会留下 .clean 守卫 —— 超过 30 s 视为陈旧并移除，
        # 否则一次崩溃会让后续所有启动都报"正在清理"。
        try:
            if time.time() - os.path.getmtime(guard) > 30:
                os.remove(guard)
                return _clean_stale(name, seen)   # 守卫已清，立刻重试一次
        except OSError:
            pass
        return False
    except OSError:
        return False
    try:
        try:
            with open(p, 'r', encoding='utf-8') as f:
                cur = json.load(f)
        except (OSError, ValueError):
            cur = None
        if seen is not None:
            if cur != seen:
                return False                 # 已被别人换成新锁
        elif isinstance(cur, dict):
            # 之前读到坏锁：重读后若是活锁，别删
            try:
                _pid = int(cur.get('pid', 0) or 0)
            except (TypeError, ValueError):
                _pid = 0
            if _pid > 0 and _alive(_pid) is not False:
                return False
        try:
            os.remove(p)
            return True
        except OSError:
            return False
    finally:
        try:
            os.close(gfd)
        except OSError:
            pass
        try:
            os.remove(guard)
        except OSError:
            pass


def acquire(owner, name=None):
    """尝试占用仪器 → (ok, info)。

    ★ 2026-10-20 修：原来是「读 holder() → open('w') 写」两步，中间没有排他
      （TOCTOU：两个进程可以同时看到"没锁"然后一起写），而且 `except OSError:
      pass` 之后**照样返回 True** —— 目录只读 / 磁盘满 / 权限不足时，
      调用方以为拿到了锁，直接连仪器，然后挂死。
      现在改成 `O_CREAT|O_EXCL` 原子建锁：只有真正创建成功的那个进程算拿到，
      写失败必须返回 False（把原因带回给调用方去报）。
    """
    h = holder(name)
    if h:
        return False, h
    path = lock_path(name)
    if os.path.exists(path + '.clean'):
        return False, {'pid': 0, 'owner': 'unknown',
                       'error': '另一个进程正在清理失效锁，请稍后重试'}
    info = {'pid': os.getpid(), 'owner': owner, 'ppid': os.getppid(),
            # ★ 2026-10-24（P1）：记录"是哪个可执行文件持的锁"。停止脚本强杀前
            #   据此核对 PID 身份 —— Windows 会复用 PID，旧锁残留时盲杀会打到
            #   无关进程（曾经可能杀掉 LabVIEW / 资源管理器）。
            'exe': sys.executable,
            # ★ rc58：release() 用整份内容核对，PID 复用时不会误删别人的锁。
            'created': time.time()}
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # 极小概率：上一个持锁者刚退出、holder() 还没来得及清掉失效锁
        holder(name)
        return False, holder(name) or {'owner': 'unknown'}
    except OSError as e:
        return False, {'pid': 0, 'owner': 'unknown',
                       'error': '写锁失败：%r（无法确认是否独占仪器）' % (e,)}
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError as e:
        try:
            os.remove(path)
        except OSError:
            pass
        return False, {'pid': 0, 'owner': 'unknown',
                       'error': '写锁失败：%r（无法确认是否独占仪器）' % (e,)}
    _HELD[name] = info
    return True, info


def release(name=None):
    """释放本进程持有的锁：只有文件内容仍等于 acquire() 写下的那份才删。"""
    expected = _HELD.pop(name, None)
    if expected is None:
        return
    p = lock_path(name)
    try:
        with open(p, 'r', encoding='utf-8') as f:
            info = json.load(f)
        if info == expected:
            os.remove(p)
    except (OSError, ValueError, TypeError):
        pass


if __name__ == '__main__':
    h = holder()
    print(json.dumps(h, ensure_ascii=False) if h else 'null')
