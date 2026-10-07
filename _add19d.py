import ast

p = 'tools/scan_dry_run.py'
s = open(p, encoding='utf-8').read()

anchor = """        check('19c 两者都保留了已完成的点（不是全丢）',
              rows_ab > 0 and rows_tm > 0, '中止 %d / 终止 %d' % (rows_ab, rows_tm))
        sp_worker.emit = _emit16"""

add = '''        check('19c 两者都保留了已完成的点（不是全丢）',
              rows_ab > 0 and rows_tm > 0, '中止 %d / 终止 %d' % (rows_ab, rows_tm))

        # ---- 19d 高压一致性校验（fun 2026-10-07：不同高压的基线不可相减）----
        w19d = sp_worker.Worker()
        check('19d current_hv() 存在（读当前高压用于校验）',
              hasattr(w19d, 'current_hv'))

        _bp19 = os.path.join(sp_worker.BASE, '暗本底扫描基线.csv')
        _bak19 = open(_bp19, encoding='utf-8').read() if os.path.exists(_bp19) else None

        def hv_case(baseline_hv, now_hv, tag):
            """造一条 hv=baseline_hv 的扫描基线，再在当前 HV=now_hv 下扫描"""
            with open(_bp19, 'w', encoding='utf-8') as f:
                f.write('# ts=2026-10-07 13:00:00  n=3  mean=100  BWTH=14\\n')
                f.write('# hv=%.0f\\n' % baseline_hv)
                f.write('wavelength_nm,cps\\n')
                f.write('400.0000,50.0\\n500.0000,100.0\\n600.0000,200.0\\n')
            ev = []
            sp_worker.emit = ev.append
            wq = make_worker(FakeInstrument(), tmp)
            wq.current_hv = lambda: now_hv
            wq.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                        'bg_sub': 'scan', 'tag': tag})
            msgs = '\\n'.join(e.get('msg', '') for e in ev
                             if e.get('t') in ('log', 'issue'))
            return wq, msgs

        w_ok, m_ok = hv_case(-1000, -1000, 'hvok')
        check('19d 高压一致（都 −1000 V）→ 正常扣减，不告警',
              '高压一致性 OK' in m_ok and '不一致' not in m_ok, m_ok[-90:])
        w_bad, m_bad = hv_case(0, -1000, 'hvbad')
        check('19d ★ 高压不一致（基线 0 V / 现在 −1000 V）→ 告警并说明不可相减',
              '不一致' in m_bad and '不可相减' in m_bad, m_bad[-120:])
        check('19d 不一致时自动降级为不扣（bg_mode=none）',
              w_bad.bg_mode == 'none', 'bg_mode=%s' % w_bad.bg_mode)
        w_bad2, m_bad2 = hv_case(-1000, -600, 'hvbad2')
        check('19d 高压偏离（−1000 → −600，差 400 V）→ 也判不一致',
              '不一致' in m_bad2, m_bad2[-90:])
        w_off, m_off = hv_case(0, 0, 'hvoff')
        check('19d 两边都无高压（0 V / 0 V）→ 判一致，可用',
              '不一致' not in m_off, m_off[-90:])
        if _bak19 is not None:
            open(_bp19, 'w', encoding='utf-8').write(_bak19)
        sp_worker.emit = _emit16'''

assert s.count(anchor) == 1
s = s.replace(anchor, add)
open(p, 'w', encoding='utf-8', newline='').write(s)
ast.parse(s)
print('19d 已加')