# -*- coding: utf-8 -*-
"""SR430 的 1024-bin 读数 —— **唯一实现**。

为什么要有这个文件（2026-10-08）
================================
这段逻辑原先在三个程序里各抄了一份：

    py32/sp_worker.py          _read_bina / _read_binb    ← 2026-09-26 修正过
    py32/spectro_console.py    _read_bina                 ← 旧版（未修正）
    py32/sp_wavelength_cal.py  read_once() 里内联         ← 旧版（未修正）

两份旧的都还停在修正前的写法，差别只有一行：

    旧:  r = g.ibrd(...)                 # 拿到 ibsta
         if r & 0x8000: break            # ★ 先判错误位就退出
         n = g.ThreadIbcntl()            # 再取字节数（已经不执行了）

    新:  g.ibrd(...)                     # 丢弃 ibsta
         n = g.ThreadIbcntl()            # ★ 先取字节数
         if n <= 0: break

为什么这一行很要命：`ibrd` 报超时/错误（ibsta 的 0x4000/0x8000 位）时，
**缓冲里往往已经躺着一份完整数据**了（实测 BINB? 请求 2049 字节就是这个现象：
报 TIMO，但 2048 字节早到了）。旧写法在这一刻直接 break，把到手的数据丢掉 ——
表现出来就是"偶尔读不到数"，换个时序就复现，极难查。

所以这里把三种读法都收成一份。**三个程序共用之后，
"修了一处漏了两处"这种事不会再有第二次。**

调用约定
--------
所有函数都接收原始 GPIB 三件套，而不是某个类的 self：

    g    ctypes 载入的 NI-488.2 DLL（gpib-32.dll）
    ud   设备描述符（board×100 + pad，本机 = 8）
    wr   写命令的函数，`wr('BINA?')` → True 表示写成功

返回值：
    read_ascii_bins()   → list[int]（1024 个）或 None
    read_binary_bins()  → (list[int] | None, stat 元组)
                          stat = (EOS是否关成功, EOS原值, 折返次数, 耗时s, 收到字节数)
"""
import ctypes
import re
import time

NBINS = 1024                    # SR430 的通道数（时间切片数）

# GPIB 状态位（NI-488.2 ibsta）
ERR = 0x8000                    # 出错
TIMO = 0x4000                   # 超时
IbcEOSrd = 0x0C                 # 配置项：读到 EOS 字符是否终止读


def parse_ascii_bins(text):
    """把 `BINA?` 返回的 ASCII 正文切成整数列表。

    SR430 返回的是科学计数法浮点（如 `0.000000e+000`），bin 之间用逗号分隔，
    末尾一个换行。这里把无法解析的片段**跳过**而不是报错 ——
    因为分块读时最后一个 token 可能是半截数字，靠调用方判长度来兜底。
    """
    vals = []
    for tok in re.split(r'[,\r\n]+', text):
        tok = tok.strip()
        if tok:
            try:
                vals.append(int(round(float(tok))))
            except ValueError:
                pass
    return vals


def decode_binary_bins(raw):
    """`BINB?` 的 2048 字节 → 1024 个有符号整数；长度不足返回 None。

    手册：每 bin 2 字节，**低字节在前、高字节在后**，16 位二进制补码，
    数据点之间无分隔符，最后跟一个 line-feed（LF 不需要也不该被解析）。
    """
    if len(raw) < NBINS * 2:
        return None
    vals = []
    for i in range(NBINS):
        v = raw[2 * i] | (raw[2 * i + 1] << 8)
        if v >= 0x8000:                  # 16 位补码 → 有符号
            v -= 0x10000
        vals.append(v)
    return vals


def read_ascii_bins(g, ud, wr, tmo_read=13, tmo_restore=11,
                    chunk=8191, max_loops=60, total_budget_s=45.0):
    """`BINA?` 读 1024 个 bin（ASCII 路径，约 2.5 s/次）。

    超时档 T10s 前后切到 T13/T11 —— SR430 一次 BINA? 会分多次吐字，慢的时候
    确实能超过 T10s，所以读期间放宽到 T13，读完立刻还原 T11。

    ★ 2026-10-20（审查第 15 条）：加**总时长上界** `total_budget_s`。
      原来只有轮数上界 max_loops=60，而每轮最坏等 tmo_read=T13s ⇒ 理论上界
      **13 分钟**，且整段在 `io_lock` 里独占 GPIB —— 真出现"读不完"时，
      界面看着像死机、别的命令也全排不进来。现在 45 s 还没读完就放弃返回 None。

    ★★ 关键一行：**先取字节数（ThreadIbcntl），再判有没有数据**。
       不要写成"先判 ibrd 的 ibsta 错误位就退出" —— 那会把超时时已经
       躺在缓冲里的数据丢掉（旧版三个副本里的两个就是这个毛病）。
    """
    g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
    g.ibtmo(ud, tmo_read)
    try:
        if not wr('BINA?'):
            return None
        chunks = []
        buf = ctypes.create_string_buffer(chunk + 1)
        _deadline = time.time() + float(total_budget_s)
        for _ in range(max_loops):
            if time.time() > _deadline:
                return None                     # 超预算：放弃，让上层走失败分支
            g.ibrd(ud, buf, chunk)              # 丢弃 ibsta：见上面 ★★
            n = g.ThreadIbcntl()                # 先取字节数
            if n <= 0:
                break                           # 确实没数据了，别死等
            s = buf.raw[:n].decode('latin1')
            chunks.append(s)
            if '\n' in s:                       # 收到行尾 = 这一轮读完了
                break
        return parse_ascii_bins(''.join(chunks))
    finally:
        g.ibtmo(ud, tmo_restore)                # ★ 无论如何都还原超时档


# ★ 2026-10-20：tmo_read 由 12(T10s) 改成 11(T3s) —— 注释一直写 T3s，
#   值却是 T10s。实测 BINB? 正常 0.055 s 返回，T3s 已是 50 倍余量；
#   原来读失败一次要白等 10 s（_read_bins 连败 2 次就降级 ASCII）。
def read_binary_bins(g, ud, wr, tmo_read=11, tmo_restore=11, max_loops=200):
    """`BINB?` 二进制读 1024 个 bin（实测 0.055 s，比 ASCII 快约 25 倍）。

    ★★★ 请求字节数 = **2048**，不是 2049（2026-09-26 真机实测，代价 16.78 s/点）
    ----------------------------------------------------------------------
    手册正文写 "read exactly ... (bins×2 **plus the last line-feed**)" = 2049，
    但真机上 SR430 **只发 2048 字节**：请求 2049 就永远等不满 ⇒ `ibrd` 一直等到
    超时才返回，而缓冲里其实早就有一份完整数据了。手册自带的 C 示例读的正是
    2048（`ibrd(sr430,(char *)buff,2048);`），以它为准。

    实测量化（同一次采集，数据完全相同）：
      请求 2048 → ibsta=0x0100 无错，**0.055 s** 返回，与 ASCII 逐值全等
      请求 2049 → ibsta=0xC100(ERR|TIMO)，**4.2 ~ 16.8 s** 超时后才返回同一份数据

    另一条实测：`BINA?` **不会**破坏 `BINB?`（先 BINB?→BINA?→BINB?，
    三次 Σ 全等、1024 个值零差异），所以首次校验里两种读法可放心混用。

    EOS 检测（IbcEOSrd）：关掉"读到 0x0A 就终止读"。本机实测原值恒为 0
    （本就关闭），所以这里通常什么都不做；保留是为了在"别的机器 EOS 是开着的"
    这种情形下也能正确工作。只在确实开着时才去改，以免留下副作用。
    """
    want = NBINS * 2                        # 2048 ★ 见上文：不能请求 2049
    t0 = time.time()
    g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
    g.ibtmo(ud, tmo_read)                   # T3s：正常 0.06 s 就回，超时只是保护

    eos_prev, eos_ok = None, False
    nloop, nbytes, raw = 0, 0, bytearray()
    try:
        try:
            g.ibask.argtypes = [ctypes.c_int, ctypes.c_int,
                                ctypes.POINTER(ctypes.c_int)]
            _v = ctypes.c_int(-1)
            if not (g.ibask(ud, IbcEOSrd, ctypes.byref(_v)) & ERR):
                eos_prev = _v.value
            if eos_prev:                    # 只在确实开着时才去改
                g.ibconfig.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
                if not (g.ibconfig(ud, IbcEOSrd, 0) & ERR):
                    eos_ok = True
        except Exception:
            eos_ok = False                  # 驱动没这个入口也照跑（下面有循环兜底）

        if not wr('BINB?'):
            return None, (eos_ok, eos_prev, 0, time.time() - t0, 0)

        buf = ctypes.create_string_buffer(want + 16)
        # 正常情况下第一次 ibrd(2048) 就拿到全部数据（实测 0.055 s）。
        # 循环只是兜底：万一被分片，就继续要"还差的那几个字节"。
        for _ in range(max_loops):
            need = want - len(raw)
            if need <= 0:
                break
            nloop += 1
            g.ibrd(ud, buf, need)           # 丢弃 ibsta：超时也可能已收到部分
            n = g.ThreadIbcntl()
            if n > 0:
                raw += buf.raw[:n]
            if len(raw) >= want:
                break
            if n <= 0:
                break                       # 确实读不到了，别死等
        nbytes = len(raw)
    finally:
        if eos_ok and eos_prev is not None:
            try:
                g.ibconfig(ud, IbcEOSrd, eos_prev)
            except Exception:
                pass
        g.ibtmo(ud, tmo_restore)

    stat = (eos_ok, eos_prev, nloop, time.time() - t0, nbytes)
    if nbytes < want:
        return None, stat
    return decode_binary_bins(raw), stat
