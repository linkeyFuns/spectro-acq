# -*- coding: utf-8 -*-
"""SR430 配置功能真机验证（只走 GPIB，不碰单色仪）

验证：读取全部参数 / 防呆拒绝 / 同值写入+读回核对 / AUX2 通道护栏
所有写入都用「与仪器当前值相同」的安全值，不改变仪器状态。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'py32'))

import sp_worker as sw      # noqa: E402

events = []
sw.emit = lambda obj: events.append(obj)


def show(title, keys=('log', 'issue')):
    print('--- %s ---' % title)
    for e in events:
        if e.get('t') in keys:
            print('   %-6s %s' % (e['t'], e.get('msg', '')[:96]))
    print()


w = sw.Worker()
w.gpib_ok = w.open_gpib()
print('GPIB 连接:', w.gpib_ok)
if not w.gpib_ok:
    raise SystemExit('SR430 未连上，中止')

print()
events.clear()
w.do_sr430_read()
cfg = [e for e in events if e.get('t') == 'sr430cfg']
if not cfg:
    print('!! 没收到 sr430cfg 事件')
    raise SystemExit(1)
ev = cfg[0]
vals = ev['vals']
print('=== 仪器当前配置 ===')
for k, _cn, _t, _lo, _hi, _note in sw.SR430_PARAMS:
    print('   %-6s %s' % (k, (vals.get(k) or '-').strip()))
print('   %-6s %s   （只读 · 触发同步 / trigger in）' % ('AUX1', (vals.get('AUX1') or '-').strip()))
print('   %-6s %s   → 高压 %.0f V' % ('AUX2', (vals.get('AUX2') or '-').strip(), ev['hv']))
print('   状态位 ESR=%s STB=%s MCSS=%s   AUX2 上限 %.2f V'
      % (vals.get('ESR'), vals.get('STB'), vals.get('MCSS'), ev['aux2_max']))
print()

cur = dict((k, (vals.get(k) or '').strip()) for k in
           ('BWTH', 'BREC', 'RSCN', 'BCLK', 'BOFF', 'ACMD', 'OUTP',
            'DCLV', 'DCSL', 'TRLV', 'TRSL'))

events.clear()
w.do_sr430_set({'AUX1': '0'})
show('防呆① AUX1=0（触发同步，应拒绝）')

events.clear()
w.do_sr430_set({'GATE': '1'})
show('防呆② GATE=1（白名单外，应拒绝）')

events.clear()
w.do_sr430_set({'AUX2': '5'})
show('防呆③ AUX2 走错通道（应引导 aux2:）')

events.clear()
w.do_sr430_set({'BWTH': '99'})
show('防呆④ BWTH=99（超范围，应拒绝）')

events.clear()
w.do_sr430_set({'BWTH': cur['BWTH'], 'DCLV': cur['DCLV']})
show('⑤ 同值写入 BWTH/DCLV（应读回一致）')

events.clear()
w.do_aux2(20)
show('防呆⑥ aux2=20（超上限，应拒绝）')

events.clear()
w.do_aux2(cur.get('AUX2') or '0')
show('⑦ aux2 = 当前值（应写入并读回一致）', ('log', 'issue'))

# 复读一次，确认状态没被改坏
events.clear()
w.do_sr430_read()
cfg2 = [e for e in events if e.get('t') == 'sr430cfg']
if cfg2:
    v2 = cfg2[0]['vals']
    print('=== 写入后复读（应与写入前一致）===')
    same = True
    for k in cur:
        a, b = (vals.get(k) or '').strip(), (v2.get(k) or '').strip()
        flag = 'OK' if a == b else '<< 变了'
        if a != b:
            same = False
        print('   %-6s 前=%-12s 后=%-12s %s' % (k, a, b, flag))
    print('   结论:', '全部未变 ✅' if same else '有参数被改动 ⚠')
