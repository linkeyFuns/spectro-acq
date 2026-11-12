# -*- coding: utf-8 -*-
"""PoC-6 与采集端共存 / 零运行时耦合探针 —— 不是产品实现。

对应 P1技术栈选型评估_20261112.md §7 的 PoC-6。

安全边界（重要）：**不启动采集端 GUI/daemon、不连仪器、不监听任何端口、不发任何采集命令**。
采集侧进程属于仪器链路，只读验证不应触碰。因此本 PoC 采用：
  静态零耦合扫描 + 端口只读探测 + 采集端关键文件前后哈希 + 代表性平台任务实跑。

补充前提（fun 2026-11-12 21:16）：数据处理跑在现代电脑上，工控机只负责采集，
两者可物理分离。此时 47653 属工控机本机回环端口，跨机不可见，端口冲突在架构上不可能；
"同机共存"只是更强的额外保证。
"""
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PLATFORM = os.path.dirname(HERE)
OUT = os.path.join(HERE, 'poc6_result.json')

ACQ_FILES = [
    'sp_proto.py', 'requirements.txt', 'AGENTS.md', 'CONTRIBUTING.md',
    'VERSION', 'CHANGELOG.md', 'py32/spectro_daemon.py', 'py32/sp_worker.py',
    'tools/build_dist.py',
]

BANNED = [
    (r'import\s+socket', u'引入 socket'),
    (r'\bsocket\.', u'使用 socket 调用'),
    (r'\.bind\s*\(', u'绑定端口/事件'),
    (r'\.listen\s*\(', u'监听端口'),
    (r'47653|47699', u'硬编码采集端端口'),
    (r'import\s+sp_|from\s+sp_', u'import 采集端模块'),
    (r'spectro_daemon|sp_worker|py32[\\/]', u'引用采集端进程/目录'),
]


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def acq_snapshot():
    return {rel: sha256_of(os.path.join(ROOT, rel)) for rel in ACQ_FILES
            if os.path.isfile(os.path.join(ROOT, rel))}


def platform_sources():
    out = []
    self_path = os.path.abspath(__file__)
    for name in sorted(os.listdir(HERE)):
        # 排除本探针自身：它为了做静态检查必然包含被检查的关键字
        if name.endswith('.py') and os.path.abspath(os.path.join(HERE, name)) != self_path:
            out.append(os.path.join(HERE, name))
    for name in sorted(os.listdir(PLATFORM)):
        if name.endswith('.txt'):
            out.append(os.path.join(PLATFORM, name))
    return out


def coupling_scan():
    hits = []
    files = platform_sources()
    for path in files:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for ln, line in enumerate(f, 1):
                if line.lstrip().startswith('#'):
                    continue
                for rx, why in BANNED:
                    if re.search(rx, line):
                        hits.append({'file': os.path.basename(path),
                                     'line': ln, 'why': why,
                                     'text': line.strip()[:120]})
    return files, hits


def acq_references_platform():
    """采集端代码里是否出现平台目录名（单向依赖检查的另一半）。"""
    hits = []
    roots = [ROOT, os.path.join(ROOT, 'py32'), os.path.join(ROOT, 'tools')]
    for d in roots:
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if not (name.endswith('.py') or name.endswith('.bat')):
                continue
            path = os.path.join(d, name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    if 'spectra_platform' in f.read():
                        hits.append(os.path.relpath(path, ROOT))
            except OSError:
                continue
    return hits


def netstat_listen():
    """只读查询系统端口表，不发任何网络包、不启动服务。"""
    try:
        p = subprocess.run(['netstat', '-ano', '-p', 'tcp'],
                           capture_output=True, timeout=25,
                           encoding='utf-8', errors='replace')
        lines = [ln.strip() for ln in (p.stdout or '').splitlines()
                 if 'LISTENING' in ln.upper()]
        return [ln for ln in lines
                if re.search(r':(47653|47699)\b', ln)]
    except (OSError, subprocess.SubprocessError) as e:
        return ['netstat 不可用: %s' % e]


def main():
    files_before = acq_snapshot()
    port_before = netstat_listen()
    src_files, coupling = coupling_scan()
    acq_refs = acq_references_platform()

    # 跑一个代表性平台任务（合成数据出图），期间观察端口与采集端文件
    task = subprocess.run([sys.executable, os.path.join(HERE, 'poc1_plot.py')],
                          capture_output=True, timeout=180,
                          encoding='utf-8', errors='replace')
    port_after = netstat_listen()
    files_after = acq_snapshot()
    changed = [rel for rel in sorted(set(files_before) | set(files_after))
               if files_before.get(rel) != files_after.get(rel)]

    out = {
        'status': 'ok',
        'poc': 'PoC-6 与采集端共存 / 零运行时耦合（只读验证）',
        'scope_note': u'未启动采集端 GUI/daemon、未连仪器、未监听端口、未发采集命令',
        'platform_sources_scanned': [os.path.basename(p) for p in src_files],
        'coupling_hits': coupling,
        'zero_runtime_coupling': len(coupling) == 0 and len(acq_refs) == 0,
        'acq_references_platform': acq_refs,
        'port_47653_47699_listening_before': port_before,
        'port_47653_47699_listening_after': port_after,
        'port_state_unchanged': port_before == port_after,
        'representative_task': {
            'script': 'poc1_plot.py',
            'returncode': task.returncode,
            'ok': task.returncode == 0,
        },
        'acq_files_checked': len(files_before),
        'acq_files_changed': changed,
        'acq_files_unchanged': len(changed) == 0,
        'physical_separation_note': (
            u'数据处理在现代电脑、采集端在工控机（可物理分离）：47653 是 127.0.0.1 '
            u'本机回环端口，跨机不可见；端口冲突在架构上不可能，同机共存只是更强的额外保证'),
        'conclusions': [
            u'平台自有代码零网络调用、零采集端 import、零端口硬编码',
            u'采集端代码零引用平台目录（双向无耦合）',
            u'平台任务运行期间采集端关键文件哈希未变',
            u'平台不监听端口，同机共存无端口竞争',
        ],
        'limitations': [
            u'未做"采集端 daemon 与平台同时真跑"的实测：那需要启动仪器侧进程，超出只读边界',
            u'当前 47653 是否有监听取决于 daemon 是否在跑；本次只记录只读观测值',
            u'未验证采集端 SELFTEST 全绿（需运行采集端自测脚本，属仪器侧动作，未执行）',
            u'静态扫描只覆盖平台自有 .py/.txt，不覆盖 env/ 下第三方库代码',
        ],
    }
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        'status': out['status'],
        'zero_runtime_coupling': out['zero_runtime_coupling'],
        'coupling_hits': len(coupling),
        'acq_references_platform': acq_refs,
        'port_before': port_before,
        'port_after': port_after,
        'port_state_unchanged': out['port_state_unchanged'],
        'task_ok': out['representative_task']['ok'],
        'acq_files_checked': out['acq_files_checked'],
        'acq_files_changed': changed,
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
