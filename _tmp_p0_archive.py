# -*- coding: utf-8 -*-
"""P0 归档：根目录一次性报告 / 现行参考 / 过期方案 分层。

原则：
  · 只搬"日期报告 + 现成参考"，不碰 12 个核心 .py、不碰 操作日志.md；
  · 已跟踪的用 git mv（保历史），未跟踪的直接 rename；
  · 每个源文件都必须存在，缺一个就整体中止（不做半套）。
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)

REPORTS_10 = [
    '扫描收尾报告_20261022_004013.md',
    '扫描收尾报告_20261022_232153.md',
    '扫描数据汇总_20261023_0246.md',
    '收光排查_交接报告_20261027.md',
    '收光效率诊断报告_20261027_0814.md',
    '诊断报告_20261031.md',
    '出峰检查报告_20261030.md',
    '信号链噪声与波长偏移定位_20261029.md',
    '光谱仪SDK与软件现状核查_20261021.md',
    '明日验证计划_20261030.md',
]

REPORTS_11 = [
    '可用性检查_546nm_20261105.md',
    '汇报_20261105_索引.md',
    '交接_UI说明文字系统整改_20261109.md',
    '峰指认对比_三块Al靶_20261111.md',
    '峰指认对比_三块Al靶_扣噪偏移_20261112.md',
    '峰指认对比_三块Al靶_数据处理方案_20261112.md',
    '峰指认对比_三块Al靶_用户贴数据_20261112.md',
    '峰指认对比_新旧Al靶_20261111.md',
    '峰指认对比_靶3两组_归一化_20261112.md',
    '峰指认结论表_三块Al靶_20261112.md',
    '峰指认表_六组处理后_20261112.md',
]

REFERENCE = [
    'P1技术栈选型评估_20261112.md',
    'P11界面方案_20261118.md',
    '光谱后处理程序_总体方案与分阶段实施计划_20261112.md',
    '光谱系统可选配件与选型清单_20261110.md',
    '标准配置_光谱测量_20261029.md',
    '测量方案_300-500nm_Al-Ar-N2_20261109.md',
    '测量方案_最简_9峰_20261109.md',
    '等离子体光谱仪市场调研与能力对比_20261031.md',
    '光谱仪调试说明书_20261031.md',
    '光谱采集软件_同类软件借鉴与改进建议_20261110.md',
    '扫描数据导出规范与GUI实现方案_20261022.md',
    '升级方案对比表_20261031.md',
    '光谱软件_工程化体检报告_20261007.md',
]

ARCHIVE = [
    '文档与产物分层建议_20261008.md',
    '状态控制入口收口方案_20261022.md',
    '文件清单.md',
    '光谱仪调试原理_系统方法_v1_备份.md',
]

PLAN = [
    ('docs/reports/2026-10', REPORTS_10),
    ('docs/reports/2026-11', REPORTS_11),
    ('docs/reference', REFERENCE),
    ('docs/archive', ARCHIVE),
]

# 现场验证原始输出（txt）→ 按日期归到 2026-09
FIELD = [f for f in os.listdir(BASE)
         if f.startswith('现场验证_') and f.endswith('.txt')]
PLAN.append(('docs/reports/2026-09', sorted(FIELD)))

# 3 个全仓零引用的诊断脚本
SCRIPTS = ['py32/list_windows.py', 'py32/sr430_probe.py', 'py32/stage4_partb.py']

# tools/onetime 整个目录
DIRS = [('tools/onetime', 'docs/archive/onetime')]

missing = []
for _dst, files in PLAN:
    for f in files:
        if not os.path.isfile(os.path.join(BASE, f)):
            missing.append(f)
for s in SCRIPTS:
    if not os.path.isfile(os.path.join(BASE, s)):
        missing.append(s)
for s, _d in DIRS:
    if not os.path.isdir(os.path.join(BASE, s)):
        missing.append(s + '/')
if missing:
    print('缺文件，整体中止：')
    for m in missing:
        print('  -', m)
    sys.exit(1)


def tracked(path):
    r = subprocess.run(['git', 'ls-files', '--error-unmatch', path],
                       capture_output=True)
    return r.returncode == 0


def move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if tracked(src):
        subprocess.run(['git', 'mv', src, dst], check=True)
        how = 'git mv'
    else:
        os.rename(os.path.join(BASE, src), os.path.join(BASE, dst))
        how = 'mv    '
    print('  %s %-52s -> %s' % (how, src, dst))


print('== 归档报告 ==')
for dst_dir, files in PLAN:
    for f in files:
        move(f, os.path.join(dst_dir, os.path.basename(f)))
print('== 归档零引用脚本 ==')
for s in SCRIPTS:
    move(s, os.path.join('docs/archive/old_scripts', os.path.basename(s)))
print('== 归档 onetime ==')
for s, d in DIRS:
    move(s, d)
print('\n完成。根目录剩余 .md：')
for f in sorted(x for x in os.listdir(BASE) if x.endswith('.md')):
    print('  ', f)
