# -*- coding: utf-8 -*-
"""SR430 后端校验逻辑离线测试：用「假仪器」替换 GPIB 读写，不碰真硬件

验证点：
  · 白名单外的命令（GATE）被拒
  · 只读项 AUX1 被拒，并给出物理用途说明
  · AUX2 走 sr430:set 被拒（必须用 aux2: 专用通道）
  · 超范围值被拒（BWTH=99）
  · 合法值写入 + 读回一致 → 成功；读回不一致 → 报警
  · aux2 超上限被拒（20 V）
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'py32'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import sp_worker as sw          # noqa: E402
import sp_optics as so          # noqa: E402

# 假仪器：内存里存一份"寄存器"
reg = {'BWTH': '16', 'BREC': '1', 'RSCN': '1', 'BCLK': '0', 'BOFF': '0',
       'ACMD': '0', 'OUTP': '1', 'DCLV': '-0.002000', 'DCSL': '1',
       'TRLV': '-0.200000', 'TRSL': '1', 'AUX1': '-5.000000', 'AUX2': '0.000000'}

events = []
sw.emit = lambda obj: events.append(obj)

w = sw.Worker()
w.gpib_ok = True


def fake_wr(c):
    parts = c.split()
    if len(parts) == 2 and parts[0] in reg:
        reg[parts[0]] = parts[1]
    return True


def fake_qy(c):
    key = c.rstrip('?')
    return reg.get(key, '')


w.wr = fake_wr
w.qy = fake_qy


def run(pairs, title):
    events.clear()
    w.do_sr430_set(pairs)
    print('--- %s ---' % title)
    for e in events:
        if e.get('t') in ('log', 'issue'):
            print('   %-6s %s' % (e['t'], e.get('msg', '')[:92]))
    print()


run({'GATE': '1'}, '① 白名单外 GATE=1（应拒绝）')
run({'AUX1': '0'}, '② 只读项 AUX1=0（应拒绝并说明用途）')
run({'AUX2': '5'}, '③ AUX2 经 sr430:set（应拒绝，引导走专用通道）')
run({'BWTH': '99'}, '④ BWTH=99 超范围（应拒绝）')
run({'BWTH': '17', 'DCLV': '-0.005'}, '⑤ BWTH=17 + DCLV=-0.005 合法（应写入并读回一致）')

print('   写入后寄存器 BWTH=%s DCLV=%s' % (reg['BWTH'], reg['DCLV']))
print()

# 读回不一致的情形：让假仪器"不听话"
orig = w.qy


def stubborn_qy(c):
    if c == 'RSCN?':
        return '99'                 # 假仪器没生效
    return orig(c)


w.qy = stubborn_qy
run({'RSCN': '2'}, '⑥ RSCN=2 但读回不符（应报警）')
w.qy = orig

# AUX2 专用通道
print('--- ⑦ aux2 通道 ---')
events.clear()
w.do_aux2(20)                        # 超上限
for e in events:
    if e.get('t') in ('log', 'issue'):
        print('   %-6s %s' % (e['t'], e.get('msg', '')[:92]))
print('   寄存器 AUX2 = %s（应仍为 0.000000）' % reg['AUX2'])

events.clear()
w.do_aux2(7.241)                     # 合法
for e in events:
    if e.get('t') in ('log', 'issue', 'status'):
        print('   %-6s %s' % (e['t'], str(e.get('msg') or e.get('hv', ''))[:92]))
print('   寄存器 AUX2 = %s' % reg['AUX2'])
print()
print('AUX2 上限 = %.4f V（对应 PMT %.0f V）' % (so.AUX2_MAX_V, so.PMT_V_MAX))
