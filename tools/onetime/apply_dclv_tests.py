# -*- coding: utf-8 -*-
"""回归用例跟着工作点走：把钉在 −4 mV 的假仪器标准值改成 −10 mV。"""
import io
import sys

P = r'tools/scan_dry_run.py'
PAIRS = [
    ("""        self.std = {'OUTP?': 1.0, 'TRLV?': -0.2, 'TRSL?': 1.0, 'DCLV?': -0.004,""",
     """        self.std = {'OUTP?': 1.0, 'TRLV?': -0.2, 'TRSL?': 1.0, 'DCLV?': -0.010,"""),
    ("""        self.dclv = -0.004        # rc61：阈值扫描会改它并读回（rc73：标准值 −4 mV）""",
     """        self.dclv = -0.010        # rc61：阈值扫描会改它并读回（2026-11-04：标准值 −10 mV）"""),
    ("""            # ★ rc73：鉴别器工作点是 −4 mV。以前标准配置写 −0.002，
            #   点一次就把 −4 覆盖回 −2（2026-10-30 六条"固定伪峰"即由此而来）。
            check('do_setup("sr430") 写鉴别器 −0.004（标准工作点，不再打回 −2 mV）',
                  'DCLV -0.004' in wrs,""",
     """            # ★ 2026-11-04：鉴别器工作点是 −10 mV（−4 踩在干扰脉冲幅度分布最陡处）。
            #   历史坑：标准配置曾写 −0.002，点一次就把工作点覆盖回 −2
            #   （2026-10-30 六条"固定伪峰"即由此而来）——所以这条锚点必须钉住实际写入值。
            check('do_setup("sr430") 写鉴别器 −0.010（标准工作点，不再打回 −2 mV）',
                  'DCLV -0.010' in wrs,"""),
    ("""        check('52g 自检期望 DCLV = −0.004（rc73：与标准配置同源）',
              _dc52.get('ok') is True and '-0.004' in (_dc52.get('value') or ''),""",
     """        check('52g 自检期望 DCLV = −0.010（与标准配置同源）',
              _dc52.get('ok') is True and '-0.010' in (_dc52.get('value') or ''),"""),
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
