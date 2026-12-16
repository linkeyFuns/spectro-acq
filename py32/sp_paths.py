# -*- coding: utf-8 -*-
"""路径口径 —— 唯一来源。打包分发后不再依赖写死的绝对路径。

为什么需要这个文件
------------------
原先 sp_worker / spectro_console / sp_check / sp_wavelength_cal 各自写死了

    BASE = r'C:\\<开发机用户目录>\\<工作区>'

只要把程序拷到别的机器、别的目录、别的盘符，这行就失效 —— 表现为
"找不到 ShamrockCIF.dll" 或 "sp_optics 导入失败"。

现在改成：**由本文件所在位置反推产品根目录**。
无论放在开发工作区还是发布包里，只要是

    <根目录>/
        py32/sp_paths.py   ← 本文件
        py32/sp_worker.py
        sp_gui.py
        dll/ShamrockCIF.dll

这个布局，路径就自动正确。

DLL 目录的三级回退
------------------
  ① 环境变量 SPECTRO_DLL_DIR      —— DLL 装在多处 / 想临时换版本时用
  ② <根目录>/dll                  —— 发布包布局（推荐，只放 2 个 DLL）
  ③ <根目录>/LAB_work/LAB/2011andorSR430积分  —— 开发工作区布局（原有行为）

按顺序取第一个**真实存在**的目录，所以开发环境的行为完全不变。
"""
import hashlib
import io
import os

# 本文件在 <根目录>/py32/ 下
_HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(_HERE)                 # 产品根目录

_DLL_CANDIDATES = (
    os.environ.get('SPECTRO_DLL_DIR', ''),
    os.path.join(BASE, 'dll'),
    os.path.join(BASE, 'LAB_work', 'LAB', '2011andorSR430积分'),
)


def dll_dir():
    """返回第一个存在的 DLL 目录；都不存在时返回最后一个候选（让报错信息有意义）。"""
    for d in _DLL_CANDIDATES:
        if d and os.path.isdir(d):
            return d
    return _DLL_CANDIDATES[-1]


DLL_DIR = dll_dir()

# 常用子路径（各处保持一致，避免每个文件各拼一遍）
SNAP_DIR = os.path.join(BASE, '现场验证_SR430快照')
LOG_PATH = os.path.join(BASE, '操作日志.md')


# ============================================================
#  数据文件名时间戳 + 防覆盖（★ 2026-10-20 收敛成唯一实现）
#
#  为什么收敛：2026-10-08 在 sp_worker 里修过一次"分钟级时间戳 + open('w')
#  ⇒ 同一分钟连跑两次，第二次静默覆盖第一次"。当时只改了 sp_worker，
#  spectro_console / sp_wavelength_cal 各自还有一份 `%Y%m%d_%H%M` ——
#  "修了一处漏了两处"在同一个仓库里发生了第二次。
#  现在所有写数据文件的地方都用这两个函数。
# ============================================================
# ============================================================
#  溯源：软件版本 + 文件指纹（★ 2026-11-10，数据自描述 P0-A）
#
#  为什么需要：一份 CSV 三个月后拿到手，若不知道「哪个版本采的、用的是哪份
#  标定表与基线」，就判断不了当时的口径 —— 2026-11-10 一天里 qy 错位修复、
#  Rate Error 判读、波长上限、错误码分类都变过，数据长得都一样。
#  这几个值就是"事后能自证"的最小集合。
# ============================================================
_VERSION_CACHE = {}


def version_text():
    """软件版本 = `VERSION` 首行。读不到返回 `'?'`（**不编一个**）。

    ★ 缓存：VERSION 在进程生命周期内不会变，每点都读文件没必要
      （扫描 301 点就是 301 次多余 IO）。
    """
    if 'v' in _VERSION_CACHE:
        return _VERSION_CACHE['v']
    v = '?'
    try:
        with io.open(os.path.join(BASE, 'VERSION'), encoding='utf-8') as f:
            line = f.readline().strip()
        if line:
            v = line
    except (OSError, IOError):
        pass
    _VERSION_CACHE['v'] = v
    return v


def file_sha1(path, n=8):
    """文件内容 SHA1 的前 n 位；读不到返回 `''`。

    只用于判断"是不是同一份"（标定表 / 基线有没有换过），**不是防篡改**：
    8 位十六进制 ≈ 4.3e9 种，对这里的用途碰撞概率足够低。
    """
    if not path or not os.path.isfile(path):
        return ''
    h = hashlib.sha1()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
    except (OSError, IOError):
        return ''
    return h.hexdigest()[:n]


def stamp():
    """文件名时间戳，14 位定长（`%Y%m%d%H%M%S`）。

    只到分钟不够：改个参数重扫 / 中止后立刻重来 / "测一次暗本底"点两下，
    都落在同一分钟里，会算出同一个文件名。

    ★ 2026-10-22：由 `%Y%m%d_%H%M%S`（带下划线）改为**无分隔 14 位定长** ——
      命名规范要求"机器按段序可切"（见下方命名规范区），带分隔的戳在
      文件名里占两段、位置不固定。存量文件（2026-10-22 之前落的盘）名字
      不变，`parse_name()` 对两种格式都认。
    """
    import datetime as _dt
    return _dt.datetime.now().strftime('%Y%m%d%H%M%S')


def unique_path(path):
    """文件已存在则自动加 `_2` / `_3` … 后缀，**绝不覆盖已有数据**。

    与 `stamp()` 是两道独立防线：秒级时间戳把碰撞概率降到接近 0，
    这个函数保证"万一还是撞了"也不会毁掉先到的那份。
    返回真正可用的路径（调用方必须用返回值，不要再用原 path）。
    """
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists('%s_%d%s' % (root, n, ext)):
        n += 1
    return '%s_%d%s' % (root, n, ext)


# ============================================================
#  数据文件命名规范（★ 2026-10-22）
#
#  方案全文：<根目录>/扫描数据导出规范与GUI实现方案_20261022.md（第五章）
#
#  格式：
#      <类型>_<参数段>[_<条件段>...]_<YYYYmmddHHMMSS>[_<备注>].<扩展名>
#
#  为什么把参数编进文件名：原来的 `spectrum_<戳>_gui230750.csv`
#  不打开就不知道扫的是 200–1000 nm 还是 400–700 nm、步长 0.1 还是 1 ——
#  找数据靠翻文件头。现在人扫一眼可读，机器按"段序固定 + key 值定式"
#  可无损解析（parse_name）。
#
#  刚性边界：文件名只放"筛选/辨认"字段（类型/参数/关键条件/戳/备注），
#  完整条件（高压/狭缝/出口缝/滤光片/暗本底模式……）以 CSV 头为唯一
#  权威 —— 防止文件名无限膨胀（详见方案 5.1 原则 3）。
#
#  存量文件（2026-10-22 之前）不改名，parse_name() 对老格式容错。
# ============================================================
import re as _re

#: 任务类型白名单（全单词、小写、不缩写）
#: ★ 2026-10-23 加 'hgcheck'（汞灯特征峰快检）——新任务类型一律在此登记，
#:   否则 _PARSE_RE 认不出、is_derived/parse_name 对它的产物一律按"不是规范名"处理。
#: ★ 2026-10-27（rc68）加 'discscan'（鉴别器阈值扫描）—— 此前它写裸
#:   `discscan_<戳>.csv`，parse_name 认不出，导出/续扫那套按规范名找数据的
#:   逻辑会把它当"非本程序文件"。
KINDS = ('spectrum', 'timescan', 'monitor', 'darkbase', 'darkscan', 'wlcal',
         'hgcheck', 'discscan')

#: 派生件后缀白名单（新增一律登记，禁自造；glob 排除也用它）
#: ★ 2026-10-23 加 `_报告`：汞灯快检的测试报告（快检的主数据是 .csv，
#:   报告是给人看的派生件）。不登记的话 is_derived 认不出它，扫目录时
#:   会被当成"主数据"混进来。
DERIVED_SUFFIXES = ('_bins', '_done', '_excel', u'_曲线', u'_摘要', u'_光谱图',
                    u'_报告', '_uncertainty')

#: 带序号的历史派生件：`<stem>_excel_10.csv`（★ 2026-11-11）
#: 2026-10-23 之前的导出会在数据目录里吐出一大批 `<stem>_excel_N.csv`（实测 175 个，
#: 其中 173 个内容逐字节相同）。它们不满足 `stem.endswith('_excel')`，于是被
#: `is_derived` 判成**主数据**：目录清单里多出上百条假数据，批量补导出还会给
#: 每个垃圾件再生成一套曲线/摘要/Excel。
#: 派生件 + 纯数字后缀 ⇒ 一律按派生件处理（备注里真写成 `_excel_2` 的概率极低，
#: 且 `valid_note` 已限制备注字符集）。
_DERIVED_NUM_RE = _re.compile(r'_(?:excel|bins|done|光谱图|曲线|摘要)_\d+$')


def _num(v):
    """数值 → 文件名段：整数去小数点、小数去尾零、禁 -0。

    波长/步长的有效数字跟步长走（1 nm 步长标整数、0.1 nm 标 1 位），
    与出图规范同口径 —— 这里用 %g 的自然截断实现。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return '0'
    if f == 0:
        return '0'
    if f == int(f) and abs(f) < 1e15:
        return '%d' % int(f)
    return '%g' % f


def _cond(gr=None, bwth=None, nrec=None, trig=None):
    """条件段短码，顺序固定 gr → bwth → nrec → trig，只写非默认值。

    · gr：1 / 2 = 指定片；'auto' = 按波长自动换；None = 沿用当前片（旧行为，不写）
    · bwth：**实际生效档位**（0–19）—— 它决定采样窗宽度，是数据口径的一部分，
      扫描启动时已定（自动选档也已成定值），写实际值比写"自动"更有用于解读。
    · nrec：>1 才写（1 是默认）
    · trig：'A'（外部 TTL）才写；'B'（内部 AUX1）是默认且当前唯一验证过的模式。
    """
    segs = []
    if gr in (1, 2):
        segs.append('gr%d' % int(gr))
    elif gr is not None and str(gr).lower().startswith('auto'):
        segs.append('grAuto')
    try:
        if bwth is not None and int(bwth) >= 0:
            segs.append('bwth%d' % int(bwth))
    except (TypeError, ValueError):
        pass
    try:
        if nrec and int(nrec) > 1:
            segs.append('nrec%d' % int(nrec))
    except (TypeError, ValueError):
        pass
    if trig is not None and str(trig).upper() == 'A':
        segs.append('trigA')
    return segs


def _join(kind, params, conds, st, note):
    segs = [kind] + [p for p in params if p] + list(conds) + [st or stamp()]
    if note:
        segs.append(str(note))
    return '_'.join(segs)


def spectrum_name(start, stop, step, gr=None, bwth=None, nrec=None,
                  trig=None, note=None, st=None, segs=None):
    """波长扫描：spectrum_200-1000nm_step0.1nm_grAuto_<戳>[_备注]

    ★ 2026-11-07：分段扫描（segs>1）参数段写 `segs<N>` 而不是 `step` ——
      各段步长不同，写任一个都会误导；段定义以 CSV 头 `# segs=` 为权威。
    """
    if segs and int(segs) > 1:
        params = ['%s-%snm' % (_num(start), _num(stop)), 'segs%d' % int(segs)]
    else:
        params = ['%s-%snm' % (_num(start), _num(stop)), 'step%snm' % _num(step)]
    return _join('spectrum', params, _cond(gr, bwth, nrec, trig), st, note)


def spectrum_target(dir_, start, stop, step, gr=None, bwth=None, nrec=None,
                    trig=None, note=None, st=None, segs=None):
    """波长扫描目标路径 —— **后端落盘与界面预览共用同一份命名实现**。

    ★ rc67：以前"拼名 + unique_path"只写在 sp_worker.do_scan 里。界面要做
      "扫描前预览文件名"就只能自己再抄一遍 —— 两边一旦漂移，预览的名字与
      真正落盘的名字对不上，比不预览更糟。现在只有这一份实现：只要参数
      相同（含 st 戳），谁调都得到同一个路径。

    返回绝对路径；同名已存在时按 `unique_path` 自动加 `_2`（绝不覆盖已有数据），
    所以预览里看到的就是真正会写的那个名字。
    """
    fname = spectrum_name(start, stop, step, gr=gr, bwth=bwth, nrec=nrec,
                          trig=trig, note=note, st=st, segs=segs) + '.csv'
    return unique_path(os.path.join(dir_, fname))


#: 中途没扫完时写进文件名状态段的白名单（`state` 段，见 parse_name）
STATES = ('aborted', 'terminated', 'incomplete', 'fail')


def with_state(path, state):
    """在 `<戳>` 之前插入一个状态段（aborted / terminated / incomplete / fail5）。

    ★ rc67：中途没扫完的数据也要保存，并让人一眼从文件名看出原因。
      状态段放在**戳之前**（参数段尾部），不放名字最后 —— 放最后就落到
      "备注"位了：已有备注时会出现两段自由文本，parse_name 直接解析失败，
      导出/续扫那些按规范名找主数据的地方就会当它不存在。

    `state` 为空 → 原样返回；命名不像本程序的规范名 → 也原样返回（不硬改）。
    """
    if not state:
        return path
    d, base = os.path.split(str(path))
    root, ext = os.path.splitext(base)
    # 戳可能**不在最后**（后面还有备注 / _bins 部件）⇒ 找"戳 + 分隔符"，
    # 不能锚在末尾。
    m = _re.search(r'_(?P<stamp>\d{14}|\d{8}_\d{6})(?=_|$)', root)
    if not m:
        return str(path)
    new = '%s_%s_%s%s' % (root[:m.start()], str(state), root[m.start() + 1:], ext)
    return os.path.join(d, new) if d else new


def clean_state(path):
    """去掉文件名里的状态段 —— 续扫把这套数据补完了，就不再是"不完整"。

    ★ rc67：从一份 `_aborted` 文件续扫并且**跑完了全部点**时用。
      名字必须与事实一致：已经补全的数据还挂着"中断"标记，下次找数据的人
      会把它当成残缺件排除掉。
    命名不像本程序的规范名 → 原样返回（不动别人的文件）。
    """
    d, base = os.path.split(str(path))
    root, ext = os.path.splitext(base)
    new = _re.sub(r'_(?:aborted|terminated|incomplete|fail\d+)(?:-\d+)?'
                  r'(?=_\d{14}(?:_|$)|_\d{8}_\d{6}(?:_|$))', '', root, count=1)
    if new == root:
        return str(path)
    return os.path.join(d, new + ext) if d else new + ext


def timescan_name(wl, n=0, dur=0.0, gr=None, bwth=None, nrec=None,
                  trig=None, note=None, st=None):
    """时间扫描：timescan_wl546nm_n500_<戳>（仅限时则写 dur60s）"""
    params = ['wl%snm' % _num(wl)]
    try:
        if n and int(n) > 0:
            params.append('n%d' % int(n))
        elif dur and float(dur) > 0:
            params.append('dur%ss' % _num(dur))
    except (TypeError, ValueError):
        pass
    return _join('timescan', params, _cond(gr, bwth, nrec, trig), st, note)


def monitor_name(wl=None, note=None, st=None):
    """光路监测：monitor_wl546nm_<戳>（wl 读不到时退化为 monitor_<戳>）"""
    params = ['wl%snm' % _num(wl)] if wl else []
    return _join('monitor', params, [], st, note)


def darkbase_name(wl=None, n=0, note=None, st=None):
    """暗本底定波长基线：darkbase_wl546nm_n30_<戳>"""
    params = []
    if wl:
        params.append('wl%snm' % _num(wl))
    try:
        if n and int(n) > 0:
            params.append('n%d' % int(n))
    except (TypeError, ValueError):
        pass
    return _join('darkbase', params, [], st, note)


def darkscan_name(start, stop, step, bwth=None, note=None, st=None):
    """暗本底扫描：darkscan_200-800nm_step10nm_<戳>"""
    params = ['%s-%snm' % (_num(start), _num(stop)), 'step%snm' % _num(step)]
    return _join('darkscan', params, _cond(None, bwth, None, None), st, note)


def discscan_name(start, stop, step, nrec=None, note=None, st=None):
    """鉴别器阈值扫描：discscan_dclv-0.002to-0.05V_step0.002V_nrec3_<戳>

    ★ 2026-10-27（rc68）：DCLV 是**带正负号的电压**，起止仍用 `-` 会与负号
      连成 `-0.002--0.05`，人和解析器都难切。这里用 `to` 作起止分隔符：
      `dclv<起>to<止>V`。步长段用 `V` 单位，`parse_name` 按单位落到
      `dclv_start/dclv_stop/dclv_step`，不会和波长扫描的 nm 字段混用。
      nrec 是阈值扫描的信噪比口径（每点累加几条），>1 时才写。
    """
    params = ['dclv%sto%sV' % (_num(start), _num(stop)),
              'step%sV' % _num(step)]
    return _join('discscan', params, _cond(None, None, nrec, None), st, note)


def wlcal_name(center, step, note=None, st=None):
    """波长标定：wlcal_wl253.65nm_step0.1nm_<戳>"""
    params = ['wl%snm' % _num(center), 'step%snm' % _num(step)]
    return _join('wlcal', params, [], st, note)


def hgcheck_name(nlines, step, gr=None, bwth=None, nrec=None, note=None,
                 st=None):
    """汞灯特征峰快检：hgcheck_n4_step0.05nm_grAuto_bwth14_<戳>

    ★ 2026-10-23：一次快检扫的是**若干条离散谱线**（不是一个连续波段），
      所以参数段记"线数 + 步长"，不记起止波长 —— 起止在这里没有意义，
      具体是哪几条线在 CSV 报告里逐行写着。
    """
    params = ['n%s' % _num(nlines), 'step%snm' % _num(step)]
    return _join('hgcheck', params, _cond(gr, bwth, nrec, None), st, note)


# ---------- 解析（机器可读的另一半） ----------

#: 备注段白名单（★ 2026-10-22 P2）：字母/数字/中文/点/连字符，1–20 字符。
#: 禁空格与下划线：空格让 shell 必须加引号；下划线是段分隔符，备注含 `_` 会让
#: parse_name() 把备注和派生件名连吃成一段（想写多词用连字符，如 `样品A-第3次`）。
#: 与 _PARSE_RE 的 note 组**同一份白名单**——双端校验与解析必须同口径。
NOTE_RE = _re.compile(u'^[A-Za-z0-9\u4e00-\u9fff.\\-]{1,20}$')


def valid_note(s):
    """备注段校验（GUI 启动扫描前 + 后端收命令后，双端调用）。

    返回 (ok, value)：
      ok=True  → value 是规范化后的备注（去首尾空白；空串 = 不写备注段）
      ok=False → value 是给人看的拒绝原因（调用方据此拒绝启动/记 issue）

    ★ 为什么双端都要校验（方案问题 #3）：备注一旦进文件名，`../x` 就是路径
      穿越、`/ \\ : * ? " < > |` 是 Windows 非法文件名。GUI 校验是为了"不发
      脏命令"；后端校验是防线不是副本——以"拒绝使用该段"替代"静默通过"。
    """
    t = str(s or '').strip()
    if not t:
        return True, ''
    if len(t) > 20:
        return False, (u'备注最长 20 字符（现在 %d）——它是文件名的一段，'
                       u'写太长 Windows 会报路径无效' % len(t))
    if not NOTE_RE.match(t):
        bad = sorted({ch for ch in t if not NOTE_RE.match(ch)})
        return False, (u'备注含非法字符 %s——只允许字母/数字/中文/点/连字符；'
                       u'空格与下划线请改成连字符' % '、'.join(repr(c) for c in bad))
    return True, t

# ★ rc58（安全加固）：出口缝刻度会写进**每份 CSV 的数据头**。
#   它必须禁 `= , # 换行 控制字符` —— 否则 `\nhv=...` 会伪造一条非注释
#   条件行，让基线核对误判"条件一致"。
EXIT_SLIT_RE = _re.compile(u'^[A-Za-z0-9\u4e00-\u9fff. +\\-]{1,20}$')


def valid_exit_slit(s):
    """出口缝刻度校验 → (ok, 规范化值|拒绝原因)。空串合法（未登记）。"""
    t = str(s or '').strip()
    if not t:
        return True, ''
    if len(t) > 20:
        return False, u'出口缝刻度最长 20 字符（现在 %d）' % len(t)
    if not EXIT_SLIT_RE.match(t):
        return False, (u'出口缝刻度只允许字母/数字/中文/点/空格/连字符，'
                       u'禁止 = , # 换行等字符（它要写进数据文件头）')
    return True, t


_PARSE_RE = _re.compile(
    r'^(?P<kind>' + '|'.join(KINDS) + r')'
    # params 段整体可选：新格式必有；老格式（kind 后直接是戳）没有。
    # 非贪婪 + stamp 定长锚定 ⇒ 不会把参数段啃进 stamp。
    r'(?:_(?P<params>.*?))?'
    r'_(?P<stamp>\d{14}|\d{8}_\d{6})'
    # note 不能以部件白名单词开头 —— 否则 `..._<戳>_曲线.svg` 里的"曲线"
    #    会被 note 组抢先吃掉，part 解析成 None。
    # note 白名单**不含下划线** —— 否则 `..._HgAr复测_曲线.svg` 的 note 会连吃
    #    两段（'HgAr复测_曲线'），part 同样丢。备注想写多词用连字符。
    r'(?:_(?P<note>(?!' + '|'.join(p.lstrip('_') for p in DERIVED_SUFFIXES) + r')'
    r'[A-Za-z0-9\u4e00-\u9fff.\-]{1,20}))?'
    r'(?:_(?P<part>' + '|'.join(p.lstrip('_') for p in DERIVED_SUFFIXES) + r'))?'
    r'\.(?P<ext>[a-z0-9]+)$'
)

# 参数段里每一小段的定式（单位内嵌；解析不靠位置，靠 key 匹配）
_SEG_RES = {
    'range': _re.compile(r'^(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)nm$'),
    'step':  _re.compile(r'^step(\d+(?:\.\d+)?)nm$'),
    'wl':    _re.compile(r'^wl(\d+(?:\.\d+)?)nm$'),
    'n':     _re.compile(r'^n(\d+)$'),
    'dur':   _re.compile(r'^dur(\d+(?:\.\d+)?)s$'),
    'gr':    _re.compile(r'^gr(1|2|Auto)$'),
    'bwth':  _re.compile(r'^bwth(\d{1,2})$'),
    'nrec':  _re.compile(r'^nrec(\d+)$'),
    'trig':  _re.compile(r'^trig([AB])$'),
    # ★ 2026-11-07：分段扫描的段数（`segs3`）。分段时参数段不写 step ——
    #   各段步长不同，段定义见 CSV 头 `# segs=`。
    'segs':  _re.compile(r'^segs(\d+)$'),
    # ★ rc68：鉴别器阈值扫描的 DCLV 起止（`to` 分隔，兼容负电压）与步长。
    #   字段单独命名（dclv_*），不与波长扫描的 nm 起止/步长混用。
    'dclv':  _re.compile(r'^dclv(-?\d+(?:\.\d+)?)to(-?\d+(?:\.\d+)?)V$'),
    'vstep': _re.compile(r'^step(\d+(?:\.\d+)?)V$'),
    # ★ rc67：状态段 —— 中途没扫完的数据在文件名里直接标原因（见 with_state）。
    #   `-N` 是撞名时的区分号（同一秒里同参数的另一份数据），解析时只认前面的词，
    #   所以名字仍然可解析（加在名字最后会变成"备注 + 多余段"，就解不出来了）。
    'state': _re.compile(r'^(aborted|terminated|incomplete|fail(\d+))(?:-\d+)?$'),
}


def parse_name(filename):
    """数据文件名 → dict；无法识别返回 None（调用方按"不是规范名"处理）。

    返回 {'kind','start','stop','step','wl','n','dur','grating','bwth',
          'nrec','trig','state','dclv_start','dclv_stop','dclv_step',
          'stamp','note','part','ext'}，缺项的字段为 None。

    · 新格式按段序 + key 定式解析；
    · 老格式容错：`spectrum_20261021_230802_gui230750.csv` → kind/stamp 照解、
      note='gui230750'、参数段为空 ⇒ 参数字段 None；
      `wlcal_20261021_235959_253.65nm.csv` → note='253.65nm'（老格式把参数放在
      note 位，属容错解析，字段不保证有值）。
    · 派生件（_曲线/_摘要/_excel/_bins/_done/_光谱图）解到 part 字段。
    """
    base = os.path.basename(str(filename))
    m = _PARSE_RE.match(base)
    if not m:
        return None
    out = {'kind': m.group('kind'), 'stamp': m.group('stamp'),
           'note': m.group('note'), 'part': m.group('part'),
           'ext': m.group('ext'),
           'start': None, 'stop': None, 'step': None, 'wl': None,
           'n': None, 'dur': None, 'grating': None, 'bwth': None,
           'nrec': None, 'trig': None, 'state': None,
           'dclv_start': None, 'dclv_stop': None, 'dclv_step': None,
           'segs': None}
    for seg in (m.group('params') or '').split('_'):
        if not seg:
            continue
        for key, rx in _SEG_RES.items():
            sm = rx.match(seg)
            if not sm:
                continue
            if key == 'range':
                out['start'], out['stop'] = float(sm.group(1)), float(sm.group(2))
            elif key == 'step':
                out['step'] = float(sm.group(1))
            elif key == 'wl':
                out['wl'] = float(sm.group(1))
            elif key == 'n':
                out['n'] = int(sm.group(1))
            elif key == 'dur':
                out['dur'] = float(sm.group(1))
            elif key == 'gr':
                out['grating'] = 'auto' if sm.group(1) == 'Auto' else int(sm.group(1))
            elif key == 'bwth':
                out['bwth'] = int(sm.group(1))
            elif key == 'nrec':
                out['nrec'] = int(sm.group(1))
            elif key == 'trig':
                out['trig'] = sm.group(1)
            elif key == 'segs':
                out['segs'] = int(sm.group(1))
            elif key == 'dclv':
                out['dclv_start'] = float(sm.group(1))
                out['dclv_stop'] = float(sm.group(2))
            elif key == 'vstep':
                out['dclv_step'] = float(sm.group(1))
            elif key == 'state':
                out['state'] = sm.group(1)
            break
    return out


def is_derived(path):
    """是否是派生件（_曲线/_摘要/_excel/_bins/_done/_光谱图…）。

    glob `spectrum_*.csv` 会吞掉 _excel.csv / _bins.csv —— 所有按类型前缀
    找"主数据"的地方都要先过这个函数（替掉各写一行的硬编码排除）。
    """
    base = os.path.basename(str(path))
    # ★ 2026-11-10：`<stem>.meta.json` 是自描述派生件（P0-A），
    #   按"主数据 = spectrum_*.csv"扫目录时不能把它算进去。
    # ★ 2026-12-16（P1-16/18）：meta 写入失败标记与续扫溯源也是旁证文件，
    #   同样不能混进主数据列表。
    #   不塞进 DERIVED_SUFFIXES —— 那张表会拼进文件名解析正则（`.` 是通配符）。
    if base.endswith(('.meta.json', '.meta.status.json', '.provenance.jsonl')):
        return True
    stem, ext = os.path.splitext(base)
    if any(stem.endswith(p) for p in DERIVED_SUFFIXES):
        return True
    # ★ 2026-11-11：`<stem>_excel_10` 这类**带序号**的历史派生件（见上表注释）
    return bool(_DERIVED_NUM_RE.search(stem))


def describe():
    """给自检脚本用：打印当前解析出的路径，便于现场核对。"""
    return {
        'BASE': BASE,
        'DLL_DIR': DLL_DIR,
        'DLL_DIR_EXISTS': os.path.isdir(DLL_DIR),
        'SNAP_DIR': SNAP_DIR,
        'LOG_PATH': LOG_PATH,
    }


if __name__ == '__main__':
    for k, v in describe().items():
        print('%-16s %s' % (k, v))

# ============================================================
#  发布包完整性（★ rc60 P3）
# ============================================================
def verify_manifest(base=None):
    """按 MANIFEST/BINARY_MANIFEST 校验包内文件 → [问题描述, ...]。

    ★ 只做**告警**，不阻止启动：清单本身也在可写目录里，能改代码的人
      也能改清单；它的价值是发现"拷错/漏拷/半截更新"，不是防定向篡改。
    ★ 没有清单（开发树）→ 返回空列表。
    """
    base = os.path.abspath(base or BASE)
    issues = []
    for name in ('MANIFEST.sha256', 'BINARY_MANIFEST.sha256'):
        mp = os.path.join(base, name)
        if not os.path.isfile(mp):
            continue
        try:
            with open(mp, 'r', encoding='utf-8') as f:
                for ln, line in enumerate(f, 1):
                    line = line.rstrip(chr(13) + chr(10))
                    if not line.strip():
                        continue
                    parts = line.split('  ', 1)
                    if len(parts) != 2:
                        issues.append('%s:%d 格式不对' % (name, ln))
                        continue
                    want, rel = parts[0].strip().lower(), parts[1].strip()
                    fp = os.path.abspath(os.path.join(base, rel))
                    try:
                        if os.path.commonpath([fp, base]) != base:
                            issues.append('%s: 路径越界 %s' % (name, rel))
                            continue
                    except ValueError:
                        issues.append('%s: 路径非法 %s' % (name, rel))
                        continue
                    if not os.path.isfile(fp):
                        issues.append('%s: 缺文件' % rel)
                        continue
                    h = hashlib.sha256()
                    with open(fp, 'rb') as bf:
                        for chunk in iter(lambda: bf.read(1024 * 1024), b''):
                            h.update(chunk)
                    if h.hexdigest() != want:
                        issues.append('%s: 内容不一致' % rel)
        except OSError as e:
            issues.append('%s 读不了：%r' % (name, e))
    return issues
