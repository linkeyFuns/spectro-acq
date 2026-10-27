# -*- coding: utf-8 -*-
"""sp_paths 命名规范单测（★ 2026-10-22，方案第五章配套）。

纯函数、不碰硬件、不碰文件系统（is_derived 只按名字判断）。
跑法：py32/python.exe py32/test_paths_naming.py
判据：全部用例 PASS 且退出码 0；任何 FAIL 打印 期望/实际 差异。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sp_paths as P  # noqa: E402

FAILS = []


def check(name, got, want):
    if got == want:
        print('PASS  %s' % name)
    else:
        print('FAIL  %s\n      期望: %r\n      实际: %r' % (name, want, got))
        FAILS.append(name)


def main():
    st = '20261022093000'

    # ---- 1. 拼名：六类类型 ----
    check('spectrum 基本',
          P.spectrum_name(200, 1000, 0.1, st=st),
          'spectrum_200-1000nm_step0.1nm_%s' % st)
    check('spectrum 全条件+备注',
          P.spectrum_name(400, 700, 1, gr='auto', bwth=14, nrec=3, trig='A',
                          note=u'HgAr复测', st=st),
          'spectrum_400-700nm_step1nm_grAuto_bwth14_nrec3_trigA_%s_HgAr复测' % st)
    check('spectrum 指定光栅',
          P.spectrum_name(400, 700, 1, gr=2, bwth=14, st=st),
          'spectrum_400-700nm_step1nm_gr2_bwth14_%s' % st)
    check('spectrum 默认trigB不写',
          P.spectrum_name(200, 800, 5, gr=None, bwth=14, nrec=1, trig='B', st=st),
          'spectrum_200-800nm_step5nm_bwth14_%s' % st)
    check('timescan 点数',
          P.timescan_name(546.1, n=500, bwth=14, st=st),
          'timescan_wl546.1nm_n500_bwth14_%s' % st)
    check('timescan 仅限时',
          P.timescan_name(546.1, dur=60, st=st),
          'timescan_wl546.1nm_dur60s_%s' % st)
    check('monitor 带波长',
          P.monitor_name(546.1, st=st), 'monitor_wl546.1nm_%s' % st)
    check('monitor 无波长退化',
          P.monitor_name(None, st=st), 'monitor_%s' % st)
    check('darkbase',
          P.darkbase_name(546.1, n=30, st=st), 'darkbase_wl546.1nm_n30_%s' % st)
    check('darkscan',
          P.darkscan_name(200, 800, 10, bwth=14, st=st),
          'darkscan_200-800nm_step10nm_bwth14_%s' % st)
    check('discscan 负电压起止',
          P.discscan_name(-0.002, -0.05, 0.002, nrec=3, st=st),
          'discscan_dclv-0.002to-0.05V_step0.002V_nrec3_%s' % st)
    check('discscan nrec=1 不写',
          P.discscan_name(-0.002, -0.05, 0.002, nrec=1, st=st),
          'discscan_dclv-0.002to-0.05V_step0.002V_%s' % st)
    check('wlcal',
          P.wlcal_name(253.65, 0.1, st=st), 'wlcal_wl253.65nm_step0.1nm_%s' % st)

    # ---- 2. round-trip：拼名 → parse → 字段一致 ----
    cases = [
        ('spectrum', P.spectrum_name(200, 1000, 0.1, gr='auto', bwth=14,
                                     nrec=3, trig='A', note=u'HgAr复测', st=st)),
        ('spectrum', P.spectrum_name(400, 700, 1, gr=2, bwth=14, st=st)),
        ('timescan', P.timescan_name(546.1, n=500, bwth=14, st=st)),
        ('monitor', P.monitor_name(546.1, st=st)),
        ('darkbase', P.darkbase_name(546.1, n=30, st=st)),
        ('darkscan', P.darkscan_name(200, 800, 10, bwth=14, st=st)),
        ('discscan', P.discscan_name(-0.002, -0.05, 0.002, nrec=3, st=st)),
        ('wlcal', P.wlcal_name(253.65, 0.1, st=st)),
    ]
    for kind, name in cases:
        d = P.parse_name(name + '.csv')
        check('round-trip %s 解析非空' % kind, d is not None, True)
        if not d:
            continue
        check('round-trip %s kind' % kind, d['kind'], kind)
        check('round-trip %s stamp' % kind, d['stamp'], st)
        check('round-trip %s ext' % kind, d['ext'], 'csv')
    d = P.parse_name(P.spectrum_name(200, 1000, 0.1, gr='auto', bwth=14,
                                     nrec=3, trig='A', note=u'HgAr复测',
                                     st=st) + '.csv')
    check('rt 字段 start/stop/step', (d['start'], d['stop'], d['step']),
          (200.0, 1000.0, 0.1))
    check('rt 字段 gr/bwth/nrec/trig',
          (d['grating'], d['bwth'], d['nrec'], d['trig']),
          ('auto', 14, 3, 'A'))
    check('rt 字段 note', d['note'], u'HgAr复测')
    d2 = P.parse_name(P.spectrum_name(400, 700, 1, gr=2, bwth=14, st=st) + '.csv')
    check('rt gr=2 解析为 int', d2['grating'], 2)
    check('rt 无备注 note=None', d2['note'], None)
    check('rt nrec=1 不写', d2['nrec'], None)
    d3 = P.parse_name(P.discscan_name(-0.002, -0.05, 0.002, nrec=3,
                                      st=st) + '.csv')
    check('rt discscan 电压字段',
          (d3['dclv_start'], d3['dclv_stop'], d3['dclv_step'], d3['nrec']),
          (-0.002, -0.05, 0.002, 3))
    check('rt discscan 不占用波长字段',
          (d3['start'], d3['stop'], d3['step']), (None, None, None))

    # ---- 3. 老格式容错 ----
    d = P.parse_name('spectrum_20261021_230802_gui230750.csv')
    check('老格式可解析', d is not None, True)
    if d:
        check('老格式 kind/stamp/note',
              (d['kind'], d['stamp'], d['note']),
              ('spectrum', '20261021_230802', 'gui230750'))
        check('老格式参数字段为 None',
              (d['start'], d['stop'], d['step'], d['bwth']), (None, None, None, None))
    d = P.parse_name('wlcal_20261021_235959_253.65nm.csv')
    check('老 wlcal 可解析', d is not None, True)
    if d:
        check('老 wlcal kind/stamp', (d['kind'], d['stamp']),
              ('wlcal', '20261021_235959'))
    d = P.parse_name('gui_monitor_20261021_205741.csv')
    check('gui_monitor（已退场旧名）返回 None', d, None)

    # ---- 4. 派生件 ----
    stem = P.spectrum_name(200, 1000, 0.1, gr='auto', bwth=14, st=st)
    for part, ext in (('_曲线', 'svg'), ('_摘要', 'txt'), ('_excel', 'csv'),
                      ('_bins', 'csv'), ('_done', 'json'), ('_光谱图', 'png')):
        nm = '%s%s.%s' % (stem, part, ext)
        d = P.parse_name(nm)
        check('派生件 %s part' % part, d['part'] if d else None, part.lstrip('_'))
        check('派生件 %s 主字段仍在' % part,
              (d['start'], d['stop'], d['step']) if d else None,
              (200.0, 1000.0, 0.1))
        check('is_derived %s' % part, P.is_derived(nm), True)
    check('is_derived 主文件=False',
          P.is_derived(stem + '.csv'), False)
    # 备注 + 派生件组合：note 不能连吃部件段（白名单不含下划线保边界）
    nm = (P.spectrum_name(200, 1000, 0.1, gr='auto', bwth=14,
                          note=u'HgAr复测', st=st) + u'_曲线.svg')
    d = P.parse_name(nm)
    check('备注+派生件 note/part',
          (d['note'], d['part']) if d else None, (u'HgAr复测', u'曲线'))
    check('备注含下划线→解析不出部件(None)',
          P.parse_name(stem + u'_a_b_曲线.svg'), None)
    check('is_derived 老主文件=False',
          P.is_derived('spectrum_20261021_230802_gui230750.csv'), False)
    check('is_derived 非数据名=False', P.is_derived('README.md'), False)

    # ---- 5. 非法名 ----
    for bad in ('', 'random.txt', 'spectrum_.csv', 'spectrum_abc.csv',
                'unkind_200-800nm_step1nm_%s.csv' % st, 'spectrum_200-1000nm.csv'):
        check('非法名 %r → None' % bad, P.parse_name(bad), None)

    # ---- 6. stamp 定长 14 位 ----
    s = P.stamp()
    check('stamp 长度 14', len(s), 14)
    check('stamp 全数字', s.isdigit(), True)

    # ---- 7. valid_note 双端校验（P2）----
    for good in ('', 'HgAr', u'复测', u'样品A-第3次', 'a.b-c', 'x' * 20):
        ok, v = P.valid_note(good)
        check('valid_note 合法 %r' % good, (ok, v), (True, good.strip()))
    # 首尾空白规范化（合法化后不是原串）
    ok, v = P.valid_note('  HgAr  ')
    check('valid_note 去首尾空白', (ok, v), (True, 'HgAr'))
    for bad in ('../x', 'a b', 'a_b', 'a/b', 'a\\b', 'a:b', 'a*b', 'a?b',
                'a"b', 'a<b', 'a>b', 'a|b', 'x' * 21):
        ok, v = P.valid_note(bad)
        check('valid_note 拒绝 %r' % bad, ok, False)
        check('valid_note 拒绝原因非空 %r' % bad, bool(v), True)
    # 空/None 归一
    check('valid_note None', P.valid_note(None), (True, ''))
    # 拼名带备注 → round-trip
    nm = P.spectrum_name(200, 1000, 0.1, note=u'样品A-第3次', st=st) + '.csv'
    d = P.parse_name(nm)
    check('valid_note 产出可解析', d['note'] if d else None, u'样品A-第3次')

    print('=' * 60)
    if FAILS:
        print('共 %d 个 FAIL：%s' % (len(FAILS), '; '.join(FAILS)))
        return 1
    print('全部用例 PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
