# -*- coding: utf-8 -*-
"""界面说明文字的**唯一来源**（注册表 + 分层判据）。

为什么要有这个模块
------------------
2026-11-09 fun 指出：「像『Local（面板手动）：高压以登记值 −1000 V 为准 —— 程序
读不到实测；面板拧过请先到工作模式页改』这类说明跟控件放一起很臃肿，需要统一管理；
有些是过程中的情况、迁移后不一定适用」。

根因不是"字太长"，而是**一条文字里混了三种寿命**：
  ① 事实（登记值 −1000 V，随时会变）      → 该进状态行，随事件刷新
  ② 定义（程序读不到实测）                → 该进 tooltip / 说明页，永久有效
  ③ 操作指引（去工作模式页改）            → 该是个按钮，或干脆删（本页能改）
混在一起 ⇒ 谁也不知道哪句该删、哪句不能删。

两条轴（与「六类样式」正交）
--------------------------
**位置层（tier）**
  L1 控件层：字段名 + 控件 + 单位。≤6 字，**禁止句子 / 括号解释 / `；` / `——`**。
  L2 状态层：每个分区**一条**动态状态（事实 + 登记时间 + 严重色）。≤40 字。
             只由 `sp_uistate` 的渲染表写，GUI 不自己拼。
  L3 说明层：静态定义 / 范围 / 长文。走 tooltip / 分区折叠 / 说明页，不常驻控件区。

判定口诀：「现在是什么」→ L2；「它是什么意思」→ L3；「怎么改」→ 动作，不写成句子。

**生命周期（life）**
  durable   物理/定义，永久有效              → L3
  dynamic   当前状态                        → L2
  migration 迁移/首次/一次性，之后不适用      → 只在说明页（`on_panel()` 为假）
  incident  历史坑/日期/调试细节，**禁止上屏** → 只进 CHANGELOG / 说明页「工程备注」

约定
----
· 模板里用 `%(name)s` 占位；调用方 `text(id, v=-1000)` 填。
· GUI 与 `sp_uistate` 只引用 **TEXT ID**，不再各写一份字面量。
· 本模块**只放文字**，不做取值、不 import tkinter（纯标准库）。
· 新增条目必须给 `page`（清单/守卫按它统计）。
"""
import re

L1_MAX = 6          # 控件层：单位/后缀的字数上限（"V（含符号，例 -1000）" 这类除外）
L2_MAX = 40         # 状态层：一条状态的字数上限
TIERS = ('L1', 'L2', 'L3')
KINDS = ('readout', 'reg', 'param', 'const', 'derived', 'note')
LIVES = ('durable', 'dynamic', 'migration', 'incident')
_ON_PANEL = ('durable', 'dynamic')     # migration / incident 不许常驻操作页

# 页面键（与 STAGES 的页签一一对应；用于清单与守卫）
PAGES = ('conn', 'optics', 'sr430', 'mode', 'health', 'scan', 'tscan', 'mon',
         'export', 'help', 'maint')

TEXT = {
    # ==================== 连接与高压（conn）====================
    'conn.close.help': dict(
        tier='L3', kind='note', life='durable', page='conn',
        help=u'关闭只释放 GPIB 与单色仪句柄，不改高压；断开前请确认面板高压已归零。'
             u'冷态连接可能需要数分钟。'),

    'conn.setup.help': dict(
        tier='L3', kind='note', life='durable', page='conn',
        help=u'按当前已连接设备列出可执行范围（全套 / 只单色仪 / 只 SR430）。'
             u'单色仪范围会动狭缝与摆镜，有电机声响属正常。'),

    'conn.hv_disconnect.unknown': dict(
        tier='L2', kind='note', life='dynamic', page='conn',
        short=u'★ 已断开 · 断开前高压未知 → 请确认面板高压表'),

    'conn.hv_disconnect.notzero': dict(
        tier='L2', kind='note', life='dynamic', page='conn',
        short=u'★ 已断开 · 断开前高压 %(v).0f V 未归零 → 请确认面板'),

    # ---- PMT 高压 ----
    'hv.section.help': dict(
        tier='L3', kind='const', life='durable', page='conn',
        help=u'高压经 AUX2 设定并读回（规格：HV = −AUX2 × 138.1）。'
             u'Remote：程序控压、可读回核对；Local：面板电位器手动，'
             u'程序设不动也读不到，数据头里的 HV 只认「工作模式」页的登记值。'),

    'hv.rate.help': dict(
        tier='L3', kind='note', life='durable', page='conn',
        help=u'升压按此速率斜坡上升；归零始终立即（安全优先，不受本项限制）。'),

    'hv.state.unread': dict(
        tier='L2', kind='note', life='dynamic', page='conn',
        short=u'高压状态 —（未读取）'),

    'hv.state.off': dict(
        tier='L2', kind='note', life='dynamic', page='conn',
        short=u'高压未开（0 V）→ PMT 无增益，测到的全是暗噪声'),

    'hv.state.local_registered': dict(
        tier='L2', kind='reg', life='dynamic', page='conn',
        short=u'Local · 登记值 %(v).0f V（非实测）· 登记于 %(ts)s'),

    'hv.state.local_unregistered': dict(
        tier='L2', kind='reg', life='dynamic', page='conn',
        short=u'Local · 未登记 → 数据头 HV 不可信'),

    'hv.local.help': dict(
        tier='L3', kind='note', life='durable', page='mode',
        help=u'Local 下面板电位器手动，程序既设不动也读不到；'
             u'这里填的是人工登记值，会写进数据头并参与基线核对；Remote 下不生效。'),

    'hv.manual.remote': dict(
        tier='L2', kind='reg', life='dynamic', page='mode',
        short=u'Remote：高压由程序设定并读回，无需手动登记'),

    'hv.manual.empty': dict(
        tier='L2', kind='reg', life='dynamic', page='mode',
        short=u'未登记：填空后点「确认默认值」'),

    'hv.manual.invalid': dict(
        tier='L2', kind='reg', life='dynamic', page='mode',
        short=u'⚠ %(err)s → 改了再点「确认默认值」'),

    'hv.manual.ok': dict(
        tier='L2', kind='reg', life='dynamic', page='mode',
        short=u'登记值 %(v).0f V（已落盘，会写进数据头）'),

    'hv.manual.pending': dict(
        tier='L2', kind='reg', life='dynamic', page='mode',
        short=u'⚠ 文本框 %(f).0f V 尚未确认 → 数据头仍用 %(v)s'),

    # ---- 暗本底（连接与高压页）----
    'conn.darkbase.help': dict(
        tier='L3', kind='note', life='durable', page='conn',
        help=u'基线随高压与光源变：换高压或换光源后必须重测，否则扣出来的谱是错的。'
             u'两档：定波长基线（30 点均值 / CV，判"有没有光"）与'
             u'本波段基线（逐波长，整段扫描扣本底）。'),

    # ==================== 维护（maint）====================
    'maint.stop.help': dict(
        tier='L3', kind='note', life='durable', page='maint',
        help=u'停服务前先关闭仪器连接并确认面板高压 —— 服务一停，程序就再也'
             u'读不到也设不动高压，只能靠人工看面板。'),

    'maint.export.help': dict(
        tier='L3', kind='note', life='durable', page='maint',
        help=u'换机器 / 重装系统前先导出配置（光学条件 + 两份暗本底基线）；'
             u'否则基线要重测，波长标定也要重做。'),

    'maint.import.help': dict(
        tier='L3', kind='note', life='durable', page='maint',
        help=u'导入只覆盖上面列出的三个文件（光学条件 / 定波长基线 / 逐波长基线），'
             u'不碰数据、不碰日志、不改代码。'),

    'maint.log.help': dict(
        tier='L3', kind='note', life='durable', page='maint',
        help=u'日志按天分文件，自动保留 180 天；程序每次启动会清一次，'
             u'这里也能手动清（判据是文件名里的日期）。'),

    # ==================== 工作模式（mode）====================
    'mode.trig.help': dict(
        tier='L3', kind='note', life='durable', page='mode',
        help=u'模式 B（内部 AUX1）：t=0 由程序制造，没有物理意义，'
             u'只能看秒级以上慢变化，不能据此下寿命结论。\n'
             u'模式 A（外部 TTL）：t=0 有物理意义；已真机验证（正脉冲上升沿 / 1 Hz / '
             u'nrec≤10），但仍不可用于寿命结论，首次使用前人工核对触发沿与电平。'),

    'mode.hz.tail': dict(
        tier='L1', kind='param', life='durable', page='mode',
        short=u'Hz'),

    'mode.hz.help': dict(
        tier='L3', kind='note', life='durable', page='mode',
        help=u'外部 TTL 触发频率，仅模式 A 用；用于单点超时上限判断与耗时估算。'
             u'0 = 未登记。'),

    'mode.hv.help': dict(
        tier='L3', kind='note', life='durable', page='mode',
        help=u'Remote：高压经 AUX2 设定且可读回。Local：面板电位器手动，'
             u'程序设不动也读不到，数据头里的 HV 只认人工登记值；未登记就不写 HV。'),

    'mode.commit.help': dict(
        tier='L3', kind='note', life='durable', page='mode',
        help=u'改动即刻写入 光学条件.json，并随每次扫描写进数据文件头。'
             u'登记值会被基线核对引用：换了高压却没登记，基线会被判「条件不同」。'),

    'mode.note.B': dict(
        tier='L2', kind='note', life='durable', page='mode',
        short=u'模式 B 无物理零点 ⇒ 时间轴只能比相对时间'),

    'mode.note.A': dict(
        tier='L2', kind='note', life='durable', page='mode',
        short=u'模式 A 仅验证正脉冲/1 Hz：先核对触发沿与电平'),

    # ==================== 单色仪与光路（optics）====================
    'optics.seg.help': dict(
        tier='L3', kind='note', life='durable', page='scan',
        help=u'分段：按波长升序执行，段间不重叠（同一波长不能测两次），'
             u'空隙处曲线断线不连。最多 16 段，nrec 留空 = 用全局值。'),

    'optics.flip.tail': dict(
        tier='L1', kind='param', life='durable', page='optics',
        short=u'（0 = 直通）'),

    'optics.flip.help': dict(
        tier='L3', kind='note', life='durable', page='optics',
        help=u'出口摆镜：1 = 侧出到 PMT；0 = 直通/归位，光到不了 PMT。'
             u'掉电或 USB 重插后可能回落到 0，扫描前置检查会拦下来。'),

    'optics.grating.help': dict(
        tier='L3', kind='note', life='durable', page='optics',
        help=u'改光栅后「应用光学参数」会让转塔切一次片，实测 56~62 s'
             u'（等待上限按 ≥120 s 设）；切完前别开始采集。'),

    'optics.exitslit.help': dict(
        tier='L3', kind='note', life='durable', page='optics',
        help=u'出口狭缝是手动件：没有电机也没有编码器，程序读不到。'
             u'只能人眼读螺旋刻度后在这里登记（刻度无固定换算，不要当缝宽 µm 用）。'),

    'optics.wlcal.help': dict(
        tier='L3', kind='note', life='durable', page='optics',
        help=u'波长标定会独占单色仪与 SR430（跑的过程中别启动采集）；'
             u'跑完再采集，否则两边抢仪器。'),

    # ==================== 光路监测（mon）====================
    'mon.state.on': dict(
        tier='L2', kind='note', life='dynamic', page='mon',
        short=u'监测中 · 再点一次停止'),

    'mon.state.off': dict(
        tier='L2', kind='note', life='dynamic', page='mon',
        short=u'未运行 · 点「▶ 光路监测」开始'),

    'mon.help': dict(
        tier='L3', kind='note', life='durable', page='mon',
        help=u'曲线为原始计数率（未扣暗本底）。数据在「导出数据」阶段导出：'
             u'监测没有主文件，三件跟后端记录同 stem。'),

    # ==================== 导出（export）====================
    'export.hub.empty': dict(
        tier='L2', kind='note', life='dynamic', page='export',
        short=u'暂无导出记录'),

    'export.hub.help': dict(
        tier='L3', kind='note', life='durable', page='export',
        help=u'跑完任务后即可导出：先勾选要保存的内容，再选「保存到默认目录」'
             u'或「导出到指定目录」。未勾选的件不写。'),

    'export.fullset.help': dict(
        tier='L3', kind='note', life='durable', page='export',
        help=u'保存到默认目录 = 勾选的曲线 SVG / 摘要 TXT / 数据副本 CSV，'
             u'落在主数据同目录、同 stem；「导出到指定目录」可另存到你选的文件夹。'),

    # ==================== SR430 配置（sr430）====================
    'sr430.write.help': dict(
        tier='L3', kind='note', life='durable', page='sr430',
        help=u'只写与仪器不同的项（避免重复写同一参数），写后逐项回读核对；'
             u'回读不符会点名。'),

    # ★ 2026-11-30：AUX1 行原来把「只读 · 采集时序内部使用」常驻在控件行
    #   （10 个汉字），且刷新分支又写了同一句字面量 —— 两处各一份。收到这里。
    'sr430.aux1.help': dict(
        tier='L3', kind='note', life='durable', page='sr430',
        help=u'AUX1 = 触发同步输出，由采集时序内部驱动（模式 B 回环到 TRIGGER）。'
             u'只读：手动改电平会打断扫描时序，程序不提供写入入口。'),

    # ==================== 测试（health）====================
    'test.result.help': dict(
        tier='L3', kind='note', life='durable', page='health',
        help=u'结果写右侧日志：异常项自动展开，正常项勾选 dev 级后可见；'
             u'存档用日志工具条的导出。'),

    'test.system.help': dict(
        tier='L3', kind='note', life='durable', page='health',
        help=u'系统测试会动狭缝与摆镜（有声响），不碰 SR430；'
             u'档位按线数多少决定耗时，跨 575 nm 分界还要换一次光栅（+60 s）。'),

    'test.hgcheck.help': dict(
        tier='L3', kind='note', life='durable', page='health',
        help=u'进光预检：同一波长连采 5 次算 CV。光纤没固定 / 手持会超标 —— '
             u'这项测的就是"进光是否稳定"。'),

    # ==================== 波长扫描（scan）====================
    'scan.nrec.help': dict(
        tier='L3', kind='note', life='durable', page='scan',
        help=u'nrec = 每点累加条数。信号弱可加大（单点更久、噪声更低）；'
             u'它按倍数拉长整张图的时间。'),

    # ★ 2026-11-20（I2）：模式 A 下最容易走反的一步就是"为消 bit6 调小 BWTH"。
    'scan.bwth.help': dict(
        tier='L3', kind='note', life='durable', page='scan',
        help=u'采集窗：档位决定每个 bin 多宽，窗口 = 1024 × 该宽度。'
             u'窗口越长，单点计数越多、噪声越低，但每点更慢；'
             u'-1 = 按光强自动选（封顶 14）。'
             u'模式 A（外部触发）下不要为了消掉 Rate Error(bit6) 调小它 —— '
             u'窗口越小，信噪比越低，而数据本来就不缺条。'),

    # ★ 2026-11-30：控件行原来跟一句 `nm（≤ 用光栅 1 / > 用光栅 2）`（8 个汉字）。
    #   分界规则是**定义**（durable），不是"这一格填什么"，按 §十三 应进 L3。
    'scan.grcross.help': dict(
        tier='L3', kind='note', life='durable', page='scan',
        help=u'光栅策略选「按波长自动换」时的分界：λ ≤ 分界用光栅 1，'
             u'λ > 分界用光栅 2。扫描中途只切一次（约 56~62 s），'
             u'并在分界处插 1 个重叠点供两段拼接。'),

    # ★ 2026-11-30：`进文件名·建议填实验条件`（11 个汉字）同上，收到 tooltip。
    'scan.fname.help': dict(
        tier='L3', kind='note', life='durable', page='scan',
        help=u'会拼进数据文件名，建议填本次实验条件（例：Al靶_800V_10mTorr）——'
             u'以后按文件名就能认出这一批数据，不用逐个打开看头信息。'),
}


def get(tid):
    """取条目；未登记直接抛错（宁可当场炸，也不要有人各写一份字面量）。"""
    try:
        return TEXT[tid]
    except KeyError:
        raise KeyError(u'未登记的界面文字 ID：%r（新文案请先登记到 sp_uitext.TEXT）'
                       % (tid,))


def has(tid):
    return tid in TEXT


def text(tid, **fmt):
    """通用取值：优先 short，其次 help。"""
    e = get(tid)
    tpl = e.get('short') or e.get('help') or ''
    return tpl % fmt if fmt else tpl


def short(tid, **fmt):
    """只取状态层短文本（L2）。"""
    e = get(tid)
    if not e.get('short'):
        raise KeyError(u'%r 没有 short（它不该直接上状态行，请用 help/text）' % (tid,))
    return e['short'] % fmt if fmt else e['short']


def help(tid):
    """只取说明层长文（L3）。"""
    e = get(tid)
    if not e.get('help'):
        raise KeyError(u'%r 没有 help（它不该进 tooltip/说明页）' % (tid,))
    return e['help']


def on_panel(tid):
    """这条文字是否允许出现在操作页（migration / incident 只进说明页）。"""
    return get(tid).get('life') in _ON_PANEL


def action(tid):
    """可选动作：(按钮文字, 动作键)；没有返回 None。"""
    return get(tid).get('action')


def by_page(page, life=None):
    """取某页的条目 [(id, entry)]，按登记顺序。"""
    out = []
    for tid, e in TEXT.items():
        if e.get('page') != page:
            continue
        if life is not None and e.get('life') != life:
            continue
        out.append((tid, e))
    return out


_CJK = re.compile(u'[\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]')


def width(s):
    """屏宽估算：CJK/全角算 2，其余算 1（与 `_label_units` 同口径）。"""
    return sum(2 if _CJK.match(ch) else 1 for ch in s)


def audit():
    """注册表自检 → [(id, 问题)]。分层/字数/模板占位一次查完。

    由 `tools/check_gui_style.py` 第 ⑨ 节调用（静态，不建窗口）。
    """
    bad = []
    for tid, e in sorted(TEXT.items()):
        tier, kind, life = e.get('tier'), e.get('kind'), e.get('life')
        page = e.get('page')
        if tier not in TIERS:
            bad.append((tid, u'tier 非法：%r' % (tier,)))
        if kind not in KINDS:
            bad.append((tid, u'kind 非法：%r（不是六类之一）' % (kind,)))
        if life not in LIVES:
            bad.append((tid, u'life 非法：%r' % (life,)))
        if page not in PAGES:
            bad.append((tid, u'page 非法：%r' % (page,)))
        s, h = e.get('short'), e.get('help')
        if not s and not h:
            bad.append((tid, u'既没有 short 也没有 help'))
        if tier == 'L1':
            if not s:
                bad.append((tid, u'L1 必须有 short'))
            elif width(s) > L1_MAX * 2:
                bad.append((tid, u'L1 超预算：%d 列 > %d（单位/后缀要极短）'
                            % (width(s), L1_MAX * 2)))
            if h:
                bad.append((tid, u'L1 不该有 help（那是 L3 的事）'))
        if tier == 'L2':
            if not s:
                bad.append((tid, u'L2 必须有 short'))
            elif width(s) > L2_MAX * 2:
                bad.append((tid, u'L2 超长：%d 列 > %d（一条状态放不下）'
                            % (width(s), L2_MAX * 2)))
            if u'；' in (s or u'') or u'——' in (s or u''):
                bad.append((tid, u'L2 里出现句子特征（；/——）：%r' % (s,)))
        if tier == 'L3' and s:
            bad.append((tid, u'L3 不该有 short（长文走 help）'))
        if life == 'incident' and s:
            bad.append((tid, u'incident 文本禁止上屏，却写了 short'))
    return bad
