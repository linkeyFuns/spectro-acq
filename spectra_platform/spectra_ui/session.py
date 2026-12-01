# -*- coding: utf-8 -*-
"""界面层的事实源：文件清单、导入缓存、运行账、任务状态。

四条纪律（与采集端 GUI 同一套教训，不重新发明）：

1. **单一事实源**。所有可变状态只在这里；HTTP 处理器不持有任何状态。
2. **单向数据流**。`snapshot()` 是唯一读取出口，前端只做渲染，不做派生计算。
3. **单 worker 串行**。同一时刻只允许一个运行任务；任务进行中拒绝导入与预览。
   后端串行却让界面看起来能并发，是"点了没反应"这类投诉的根源。
4. **界面不重算数值**。运行直接调 `run_batch`，与 CLI 同一函数、同一产物；
   峰位/σ/χ² 一律从产物 CSV 读，界面只负责显示与排序。
"""
import hashlib
import json
import math
import os
import platform
import statistics
import sys
import threading
import time

from spectra_core import plot_styles, plotting
from spectra_core.batch import STATE_NAME, run_batch
from spectra_core.index import iter_files
from spectra_core.pipeline import Pipeline
from spectra_core.registry import Registry

from . import browse, labels

MAX_FILES = 5000
MAX_LOG = 200


class Busy(RuntimeError):
    """已有任务在跑；调用方应返回 409，而不是排队。"""


def _finite(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.png':
        return 'image'
    if ext == '.pdf':
        return 'pdf'
    if ext == '.csv':
        return 'csv'
    if ext in ('.md', '.txt', '.json'):
        return 'text'
    if ext in ('.db', '.sqlite'):
        return 'data'
    return 'file'


def _outputs(items):
    """把 run_batch 的产物（dict 或裸路径）统一成前端能直接用的形状。"""
    out, seen = [], set()
    for item in items or []:
        p = item.get('path') if isinstance(item, dict) else item
        if not p or p in seen:
            continue
        seen.add(p)
        out.append({'name': os.path.basename(p), 'path': p, 'kind': _kind(p)})
    return out


def _axis_meta(obj):
    if not obj.axes:
        return {}
    ax = obj.axes[0]
    vals = [v for v in ax.values if _finite(v) is not None]
    if not vals:
        return {'axis': getattr(ax, 'name', ''), 'n': 0}
    step = None
    if len(vals) > 2:
        diffs = [abs(vals[i + 1] - vals[i]) for i in range(min(len(vals) - 1, 200))]
        diffs = [d for d in diffs if d > 0]
        if diffs:
            step = statistics.median(diffs)
    return {
        'axis': getattr(ax, 'name', '') or '',
        'axis_unit': getattr(ax, 'unit', '') or '',
        'n': len(vals),
        'xmin': min(vals),
        'xmax': max(vals),
        'step': step,
    }


class Session:
    def __init__(self, root, outdir=None, registry=None):
        self.root = os.path.realpath(root)
        self.outdir = os.path.abspath(outdir or os.path.join(self.root, '_ui_out'))
        self.registry = registry or Registry()
        self._version_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'VERSION')

        self._lock = threading.RLock()
        self._import_lock = threading.Lock()
        self._render_lock = threading.Lock()

        self._paths = []          # [{path, name, size, added}]
        self._seen = set()        # realpath，去重
        self._cache = {}          # realpath -> {'objects': [...], 'error': str|None}
        self._ran = {}            # realpath -> 该文件在最近一次运行里产出的谱数
        self.run = None           # {'recipe','style','summary','rows','files','out','elapsed_s'}
        self.job = None           # {'id','phase','done','total','message','started','stopping'}
        self.busy = False
        self._cancel = False
        self._baseline = 0
        self._log = []
        self._seq = 0

    # ---------------------------------------------------------------- 基础

    def _bump(self, level, text):
        self._seq += 1
        # `t` 只给人看（时:分:秒），`ts` 给程序比先后用。少了后者就没法回答
        # "这条警告是这次运行的，还是十分钟前加文件时留下的"——而「问题」页签
        # 的计数全靠这个区分，混在一起会出现"运行成功但亮着 1 个问题"。
        self._log.append({'t': time.strftime('%H:%M:%S'), 'level': level,
                          'text': text, 'seq': self._seq, 'ts': time.time()})
        if len(self._log) > MAX_LOG:
            del self._log[:len(self._log) - MAX_LOG]

    def version(self):
        try:
            with open(self._version_file, 'r', encoding='utf-8') as f:
                return f.readline().strip()
        except OSError:
            return '?'

    def log_entries(self):
        """日志全量（上限 `MAX_LOG`）。

        快照里只带最后 40 条：它每 2.5 秒被拉一次，带 200 条纯属白花流量。
        抽屉里的「日志」页签按需来要这一份，不在轮询链路上。
        """
        with self._lock:
            return list(self._log)

    def about(self):
        """「关于」面板要的内容。

        包含**日志文件的最后几十行**：桌面版没有控制台，用户能提供的最有用
        的东西就是这个文件；把入口做进界面，比让他去 `%LOCALAPPDATA%` 翻
        目录现实得多。
        """
        from . import userdata
        return {
            'version': self.version(),
            'python': platform.python_version(),
            'os': '%s %s' % (platform.system(), platform.release()),
            'executable': sys.executable or '',
            'root': self.root,
            'outdir': self.outdir,
            'app_dir': userdata.app_dir(),
            'log': userdata.log_path(),
            'log_tail': userdata.tail_log(60),
        }

    # ---------------------------------------------------------------- 文件清单

    def add(self, items):
        """加入路径（文件或目录）。目录按平台的 `iter_files` 规则递归展开。"""
        added, skipped, missing, blocked = [], [], [], []
        with self._lock:
            for raw in items or []:
                p = str(raw).strip().strip('"').strip("'")
                if not p:
                    continue
                p = os.path.expanduser(p)
                if not os.path.exists(p):
                    missing.append(p)
                    continue
                try:
                    cand = list(iter_files([p])) if os.path.isdir(p) else [p]
                except OSError as e:
                    blocked.append('%s（%s）' % (p, e))
                    continue
                for f in cand:
                    real = os.path.realpath(f)
                    if real in self._seen:
                        skipped.append(real)
                        continue
                    if len(self._paths) >= MAX_FILES:
                        blocked.append('已到 %d 个文件上限，其余未加入' % MAX_FILES)
                        break
                    self._seen.add(real)
                    self._paths.append({
                        'path': real, 'name': os.path.basename(real),
                        'size': os.path.getsize(real), 'added': time.time(),
                    })
                    added.append(real)
        if added:
            self._bump('ok', '加入 %d 个文件' % len(added))
        for p in missing:
            self._bump('err', '路径不存在：%s' % p)
        for p in blocked:
            self._bump('warn', p)
        return {'added': added, 'skipped': skipped, 'missing': missing,
                'blocked': blocked}

    def remove(self, path):
        real = os.path.realpath(path or '')
        with self._lock:
            before = len(self._paths)
            self._paths = [p for p in self._paths if p['path'] != real]
            self._seen.discard(real)
            hit = before != len(self._paths)
        if hit:
            self._bump('info', '移出 %s' % os.path.basename(real))
        return {'removed': hit}

    def clear(self):
        """清空文件清单。不动磁盘、不删产物——"清空列表"就该只清列表。"""
        with self._lock:
            n = len(self._paths)
            self._paths, self._seen, self._cache = [], set(), {}
        self._bump('info', '清空文件清单（%d 个）' % n)
        return {'cleared': n}

    # ---------------------------------------------------------------- 导入 / 预览

    def _import(self, path):
        real = os.path.realpath(path)
        with self._import_lock:
            hit = self._cache.get(real)
            if hit is not None:
                return hit
            try:
                objs = Pipeline(registry=self.registry).import_paths(real)
                entry = {'objects': objs, 'error': None, 'ts': time.time()}
            except Exception as e:                      # noqa: BLE001
                entry = {'objects': [], 'ts': time.time(),
                         'error': '%s: %s' % (type(e).__name__, e)}
            self._cache[real] = entry
            return entry

    def objects(self, path):
        """导入一个文件并返回逐谱元信息（不含逐点数值）。"""
        real = os.path.realpath(path)
        if not os.path.isfile(real):
            raise FileNotFoundError('文件不存在：%s' % path)
        entry = self._import(real)
        rows = []
        for i, obj in enumerate(entry['objects']):
            m = obj.measures[0] if obj.measures else None
            label = m.name if (len(entry['objects']) > 1 and m) else ''
            meta = _axis_meta(obj)
            rows.append({
                'index': i,
                'label': label,
                'measure': m.name if m else '',
                'fidelity': obj.quality.fidelity,
                'sigma_origin': obj.quality.sigma_origin,
                'diagnostics': [{'code': d.get('code'), 'level': d.get('level'),
                                 'message': d.get('message')}
                                for d in (obj.diagnostics or [])][:8],
                'forbidden': len(obj.quality.forbidden or []),
                **meta,
            })
        return {'path': real, 'name': os.path.basename(real),
                'count': len(rows), 'objects': rows, 'error': entry['error'],
                'n_measures': len(entry['objects'][0].measures)
                if entry['objects'] else 0}

    def preview(self, path, index=0, style=None):
        """原始数据预览图（**未经配方**，只画 ±1σ 带）。"""
        real = os.path.realpath(path)
        entry = self._import(real)
        if entry['error']:
            raise ValueError(entry['error'])
        if not entry['objects']:
            raise ValueError('这个文件没有解析出任何谱')
        idx = int(index or 0)
        if not (0 <= idx < len(entry['objects'])):
            raise ValueError('列序号越界：%d' % idx)
        obj = entry['objects'][idx]
        label = obj.measures[0].name if (len(entry['objects']) > 1 and obj.measures) else ''
        title = os.path.basename(real) + (u' · %s' % label if label else '')
        key = hashlib.sha1(('%s|%s|%d|preview' % (
            obj.content_sha256, style or plot_styles.DEFAULT, idx)).encode('utf-8')).hexdigest()[:20]
        cache = os.path.join(self.outdir, '_ui_cache')
        os.makedirs(cache, exist_ok=True)
        out = os.path.join(cache, key + '.png')
        if os.path.isfile(out) and os.path.getsize(out) > 0:
            return out
        st = plot_styles.resolve(style or None)
        with self._render_lock:
            plotting.render(obj, out, title=title, style=st)
        return out

    # ---------------------------------------------------------------- 运行

    def start_run(self, paths, recipe, style=None, workers=1, plot=True,
                  measure=None):
        paths = [os.path.realpath(p) for p in (paths or []) if p]
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            raise ValueError('没有可处理的文件（先加入文件，或检查路径是否存在）')
        try:
            self.registry.recipe(recipe)
        except KeyError:
            raise ValueError('没有这个配方：%s（可用：%s）' % (
                recipe, '、'.join(r.name for r in self.registry.recipes)))
        with self._lock:
            if self.busy:
                raise Busy('已有任务在运行，等它结束再提交')
            self.busy = True
            self._cancel = False
            self._baseline = self._state_items()
            self.job = {'id': int(time.time() * 1000), 'phase': 'running',
                        'done': 0, 'total': len(paths), 'message': '',
                        'started': time.time(), 'stopping': False,
                        'recipe': recipe, 'paths': len(paths)}
        self._bump('info', '开始运行：%s，%d 个文件' % (recipe, len(paths)))
        t = threading.Thread(target=self._run_worker,
                             args=(paths, recipe, style or None,
                                   max(1, int(workers or 1)), bool(plot), measure),
                             daemon=True)
        t.start()
        return self.job

    def _state_items(self):
        try:
            with open(os.path.join(self.outdir, STATE_NAME), 'r', encoding='utf-8') as f:
                return len(((json.load(f) or {}).get('items') or {}))
        except (OSError, ValueError):
            return 0

    def _run_worker(self, paths, recipe, style, workers, plot, measure):
        t0 = time.time()
        try:
            st = plot_styles.resolve(style or None)
            result = run_batch(paths, self.outdir, recipe, self.registry,
                               workers=workers, plot=plot, resume=True,
                               measure=measure, plot_style=st,
                               should_stop=lambda: self._cancel)
            rows = []
            for r in result['rows']:
                rows.append({
                    'path': r.get('path'),
                    'name': os.path.basename(r.get('path') or ''),
                    'label': r.get('label') or '',
                    'status': r.get('status'),
                    'code': r.get('code'),
                    'message': r.get('message') or '',
                    'fidelity': r.get('fidelity'),
                    'dup_of': os.path.basename(r.get('dup_of') or ''),
                    'outputs': _outputs(r.get('outputs')),
                })
            with self._lock:
                self.run = {
                    'recipe': recipe, 'style': style or plot_styles.DEFAULT,
                    'summary': result['summary'], 'rows': rows,
                    'files': result['files'], 'out': self.outdir,
                    'elapsed_s': round(time.time() - t0, 1),
                    'stopped': bool(result['summary'].get('stopped')),
                }
                self.job.update(phase='cancelled' if self._cancel else 'done',
                                done=len(paths), total=len(paths),
                                elapsed_s=round(time.time() - t0, 1),
                                message='用户中止（已跑完的文件保留，可续跑）'
                                if self._cancel else '')
                counts = {}
                for r in rows:
                    if r['status'] not in ('ok', 'skipped'):
                        continue
                    key = os.path.realpath(r['path'] or '')
                    counts[key] = counts.get(key, 0) + 1
                self._ran = counts
            self._bump('warn' if self._cancel else 'ok',
                       '运行%s：%s，%d 个谱，用时 %.1f s' % (
                           '中止' if self._cancel else '完成', recipe,
                           result['summary'].get('objects', 0),
                           time.time() - t0))
        except Exception as e:                          # noqa: BLE001
            with self._lock:
                self.job.update(phase='failed', message='%s: %s' % (type(e).__name__, e))
            self._bump('err', '运行失败：%s' % e)
        finally:
            with self._lock:
                self.busy = False
                if self.job:
                    self.job['stopping'] = False

    def cancel(self):
        with self._lock:
            if not self.busy:
                return {'cancelled': False}
            self._cancel = True
            if self.job:
                self.job['stopping'] = True
        self._bump('warn', '已请求中止：当前文件跑完后停')
        return {'cancelled': True}

    # ---------------------------------------------------------------- 快照

    def row(self, index):
        """单行明细（含产物清单）。快照里只放计数，避免轮询时反复搬大 JSON。"""
        with self._lock:
            if not self.run:
                raise ValueError('还没有运行结果')
            i = int(index)
            rows = self.run['rows']
            if not (0 <= i < len(rows)):
                raise ValueError('行号越界')
            r = dict(rows[i])
            r['outputs'] = list(r.get('outputs') or [])
            return r

    def _job_view(self):
        with self._lock:
            if not self.job:
                return None
            job = dict(self.job)
            if job['phase'] == 'running':
                job['done'] = min(job['total'],
                                  max(job['done'], self._state_items() - self._baseline))
                job['elapsed_s'] = round(time.time() - job['started'], 1)
            return job

    def snapshot(self):
        """唯一读取出口。前端拿到的就是全部，不再向服务端要别的派生值。"""
        styles, _problems = plot_styles.load()
        catalog = plot_styles.catalog(styles)
        with self._lock:
            paths = []
            for p in self._paths:
                cached = self._cache.get(p['path'])
                ran = self._ran.get(p['path'], 0)
                if cached is not None and cached.get('error'):
                    state = 'error'
                elif cached is not None:
                    state = 'ready'
                elif ran:
                    state = 'ran'
                else:
                    state = 'new'
                paths.append({
                    'path': p['path'], 'name': p['name'], 'size': p['size'],
                    'state': state,
                    'n_obj': len(cached['objects']) if cached else ran,
                    'error': (cached or {}).get('error'),
                })
            run = self.run
            if run:
                run = {k: v for k, v in run.items() if k != 'rows'}
                run['rows'] = [{k: v for k, v in r.items() if k != 'outputs'}
                               | {'n_out': len(r['outputs']),
                                  'png': next((o['path'] for o in r['outputs']
                                               if o['kind'] == 'image'), None)}
                               for r in self.run['rows']]
            log = list(self._log[-40:])
            return {
                'version': self.version(),
                'root': self.root,
                'out': self.outdir,
                'paths': paths,
                'run': run,
                'job': self._job_view(),
                'busy': self.busy,
                # `label` 是给人看的（中文），`name` 是给程序用的（配方/样式
                # 的身份）。前端只拿 label 渲染、拿 name 提交，两件事不混。
                'recipes': [{'name': r.name,
                             'label': labels.recipe(
                                 r.name, getattr(r, 'description', '')),
                             'description': getattr(r, 'description', ''),
                             'steps': [s['op'] for s in r.steps]}
                            for r in self.registry.recipes],
                'styles': [{'name': s['name'],
                            'label': labels.style(s['name'],
                                                  s.get('description', '')),
                            'description': s.get('description', '')}
                           for s in catalog],
                'defaults': {'recipe': 'standard_single',
                             'style': plot_styles.DEFAULT},
                'log': log,
            }

    # ---------------------------------------------------------------- 浏览

    def browse(self, target=None, show_all=False):
        return browse.list_dir(self.root, target, show_all)
