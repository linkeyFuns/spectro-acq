# -*- coding: utf-8 -*-
"""两条 DCLV 锚点改为**从常量派生**。

踩到的坑：代码用 `'%g' % STD_DCLV` 写盘，−0.010 出来是 `-0.01`；锚点写成
字面量 `'DCLV -0.010'` 就永远对不上。锚点该钉"和标准值一致"，而不是钉某个
字符串 —— 下次换工作点不用再回来改测试。
"""
import io
import sys

P = r'tools/scan_dry_run.py'
PAIRS = [
    ("""            check('do_setup("sr430") 写鉴别器 −0.010（标准工作点，不再打回 −2 mV）',
                  'DCLV -0.010' in wrs,
                  '实际: %s' % ([c for c in wrs if c.startswith('DCLV')] or '没写'))""",
     """            _dclv_wr = 'DCLV %g' % sp_worker.STD_DCLV
            check('do_setup("sr430") 写鉴别器 %s（标准工作点，不再打回 −2 mV）' % _dclv_wr,
                  _dclv_wr in wrs,
                  '实际: %s（期望 %s）' % ([c for c in wrs if c.startswith('DCLV')] or '没写',
                                          _dclv_wr))"""),
    ("""        check('52g 自检期望 DCLV = −0.010（与标准配置同源）',
              _dc52.get('ok') is True and '-0.010' in (_dc52.get('value') or ''),
              str(_dc52))""",
     """        check('52g 自检期望 DCLV = %g（与标准配置同源）' % sp_worker.STD_DCLV,
              _dc52.get('ok') is True
              and abs(float(_dc52.get('value')) - sp_worker.STD_DCLV) < 1e-9,
              str(_dc52))"""),
]


def main():
    s = io.open(P, encoding='utf-8').read()
    for old, new in PAIRS:
        n = s.count(old)
        if n != 1:
            print('✗ 命中 %d 次（需 1）：%s' % (n, old[:60]))
            return 1
        s = s.replace(old, new)
    io.open(P, 'w', encoding='utf-8').write(s)
    print('✓ %s（%d 处）' % (P, len(PAIRS)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
