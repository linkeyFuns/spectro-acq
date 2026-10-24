# -*- coding: utf-8 -*-
"""日志落盘 —— 唯一实现（32 位后端与 64 位界面共用）

为什么需要这个文件
------------------
2026-10-08 之前是**三套各写各的**：

    py32/spectro_daemon.py  →  现场验证_SR430快照\\daemon_YYYYMMDD.log
    sp_gui.py               →  现场验证_SR430快照\\gui_session_YYYYMMDD.log
    py32/sp_worker.py       →  操作日志.md（业务流水）

三个位置、三种命名，而且：

  ① **都没有保留策略** —— 现场实测 17 个日志文件 / 1.8 MB，只增不减；
  ② **写入失败一律静默**（`except OSError: pass`）—— 磁盘满 / 目录只读 /
     权限不对时日志凭空消失，而日志恰恰是排查这类问题的唯一依据；
  ③ 日志与**测量数据**混在同一个目录（`现场验证_SR430快照\\`），
     想清"哪些能删"时得先分辨哪些是数据。

本文件把 ①②③ 一次解决，并且**刻意做得很薄**。

它做什么
--------
  · 统一落到 `<根>/日志/<tag>_YYYYMMDD.log`（按天分文件 = 天然轮转）
  · `prune()` 清理超过保留天数的日志
  · 写入失败往 stderr 喊一声（仍然不抛，不打断采集）

它不做什么（有意为之）
----------------------
  · **不用 `logging` 模块**：两个进程都要用、每次操作才一两行日志，
    handler / Formatter / level 体系是纯负担。
  · **不动 `操作日志.md`**：那是**给人看的业务流水**（几点几分测了什么、结果如何），
    与"诊断日志"是两件事，合并只会让两边都变难读。

tag 约定
--------
  `daemon` / `gui` / `worker` / `fatal`（崩溃）—— 只影响文件名，不影响内容。
"""
import datetime
import os
import sys
from contextlib import contextmanager

# 本文件在 <根目录>/ 下（与 sp_optics.py / sp_config.py 同级）
BASE = os.path.dirname(os.path.abspath(__file__))

LOG_DIRNAME = '日志'
# 保留天数。定 180 而不是 30/60：现场是科研仪器，**可能隔几个月才用一次**，
# 60 天会把"上一次来测时发生了什么"直接删掉；而日志体积很小
# （实测活跃日约 0.8 MB/天，半年也就几十 MB），不差这点空间。
KEEP_DAYS = 180
# ★ 2026-10-24（P2）：单日文件超过这个大小就切到 `<文件>.1`（只留一代）。
#   按天分文件仍是主轮转；这里防的是"某一天事件暴涨"把单个文件写到几 GB。
LOG_MAX_BYTES = 64 * 1024 * 1024

_ERR_ONCE = []              # 写入失败只喊一次，避免刷屏


def log_dir(base=None):
    """日志目录（不保证存在，由 write() 按需创建）。"""
    return os.path.join(base or BASE, LOG_DIRNAME)


def log_path(tag, base=None, when=None):
    """某一天的日志文件路径。`when` 传 datetime.date 便于测试。"""
    d = when or datetime.date.today()
    return os.path.join(log_dir(base), '%s_%s.log' % (tag, d.strftime('%Y%m%d')))


def write(tag, msg, base=None, when=None):
    """追加一行日志（带时分秒）。**失败不抛，但会喊。**

    返回 True/False 表示写没写成功 —— 调用方想忽略就忽略。
    """
    try:
        os.makedirs(log_dir(base), exist_ok=True)
        p = log_path(tag, base, when)
        # ★ 2026-10-24（P2）：超限先切到 .1（覆盖上一代轮转件）。
        try:
            if os.path.getsize(p) > LOG_MAX_BYTES:
                os.replace(p, p + '.1')
        except OSError:
            pass
        with open(p, 'a', encoding='utf-8') as f:
            f.write('%s  %s\n' % (datetime.datetime.now().strftime('%H:%M:%S'), msg))
        return True
    except (OSError, UnicodeError) as e:
        # ★ 以前这里是 `pass` —— 磁盘满 / 只读时日志静默消失。
        #   现在至少让人在 stderr 看到一次。
        if not _ERR_ONCE:
            _ERR_ONCE.append(1)
            try:
                sys.stderr.write('sp_log: 日志写入失败（%s）：%s\n'
                                 % (e, log_path(tag, base, when)))
                sys.stderr.flush()
            except Exception:
                pass
        return False


def prune(base=None, keep_days=KEEP_DAYS, today=None):
    """删掉超过 keep_days 天的日志。返回 (删除数, 保留数)。

    判据 = **文件名里的日期**（`<tag>_YYYYMMDD.log`），不是 mtime ——
    现场整目录拷贝后 mtime 会全变成拷贝时间，按 mtime 判断会误删。
    **不认得的文件名一律保留**（宁可留着，不可误删）。
    """
    d = log_dir(base)
    if not os.path.isdir(d):
        return (0, 0)
    ref = today or datetime.date.today()
    deleted = kept = 0
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        # ★ 2026-10-24（P2）：轮转件 `<tag>_YYYYMMDD.log.1` 与主文件用同一条
        #   日期判据（否则轮转件会被当"不认得"永久保留）。
        core = name[:-2] if name.endswith('.log.1') else name
        if not (os.path.isfile(p) and core.endswith('.log')):
            kept += 1
            continue
        stamp = core.rsplit('_', 1)[-1][:-4]        # '..._20261008.log' → '20261008'
        if len(stamp) != 8 or not stamp.isdigit():
            kept += 1
            continue
        try:
            age = (ref - datetime.date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))).days
        except ValueError:
            kept += 1
            continue
        if age > keep_days:
            try:
                os.remove(p)
                deleted += 1
            except OSError:
                kept += 1
        else:
            kept += 1
    return (deleted, kept)


@contextmanager
def swallow(tag, what, base=None):
    """`with sp_log.swallow('gui', '关串口'): ...` —— 吞掉异常，但留一行记录。

    给"确实不该让程序挂、但出问题时必须能查"的地方用（关连接、探测可选设备…）。
    比裸 `except: pass` 多一行日志，代价可以忽略。
    """
    try:
        yield
    except Exception as e:
        write(tag, '忽略异常（%s）：%s: %s' % (what, type(e).__name__, e), base)


if __name__ == '__main__':
    print('BASE    ', BASE)
    print('log_dir ', log_dir())
    print('today   ', log_path('daemon'))
    print('prune   ', prune())
