# -*- coding: utf-8 -*-
"""单文件处理：导入 → 跑配方 → 落盘。**CLI 单跑与批处理共用这一处实现。**

为什么单独成模块：批处理最容易跑偏的地方就是\"又写一套落盘逻辑\"，于是单跑和
批量在处理口径上分叉（同名覆盖规则、报告字段、出图降级各一套）。这里只留一份。

失败分类（批处理据此分组汇总，绝不合并成一句\"失败\"）：

  ok          正常产出
  unsupported 能存档但没有可用解析器（F4）。**不是错误**——补一个解析器/模板后
              可用 `upgrade` 重解析，历史文件不必重导
  blocked     配方前置检查不通过（能力被规则禁用 / 缺前置能力）。**不是错误**，
              是数据本身不支持这个结论，且**不产生任何半成品**
  failed      真错误（解码、数值、写盘），带单行原因

本模块只读输入；所有产物写在 out_dir 下。
"""
import os

from . import report as report_mod
from .operators.contract import OperatorError


def safe_stem(path):
    """文件名去非法字符；空名兜底。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    bad = '<>:"/\\|?*'
    return ''.join('_' if c in bad else c for c in stem) or 'spectrum'


def safe_token(text, limit=24):
    """把列名当文件名片段：去非法字符与空白，过长截断。"""
    bad = '<>:"/\\|?* \t'
    out = ''.join('_' if c in bad else c for c in str(text or '')).strip('_')
    return (out[:limit] or 'col')


def unique_stem(path, content_sha, outdir, label=None, used=None):
    """稳定且唯一：`名字__内容哈希前 8 位`。

    为什么不用 `名字-2/-3` 序号：序号依赖扫描顺序，加一个文件就会整体错位，
    断点续跑时\"上次叫 Report-2 的产物\"这次对不上，只能全量重跑。
    内容哈希做后缀则与顺序无关——同一份内容永远是同一个产物名。
    """
    base = '%s__%s' % (safe_stem(path), (content_sha or '')[:8])
    if label:
        # 宽表多条谱：内容哈希已能区分，再带列名是为了人只看文件名就知道是哪一列
        base += '-' + safe_token(label)
    if used is not None:
        used.add(base)
    return os.path.join(outdir, base)


def write_report(path, res, recipe, files, notes, stem, title=None):
    """一页纸报告：这张图/表能信到什么程度，限制与不可用项必须写出来。"""
    lines = [u'# %s' % (title or os.path.basename(path)), '']
    src = os.path.basename(path)
    if title and title != src:
        lines.append(u'- 来源文件：`%s`（本文件内含多条谱，本条为其中一条）' % src)
    lines += [u'- 逻辑对象：`%s`' % res.id,
              u'- 保真度：%s（σ 来源：%s）' % (res.quality.fidelity,
                                              res.quality.sigma_origin or u'无'),
              u'- 配方：%s v%s' % (recipe.name, recipe.version),
              u'- 能力：%s' % ', '.join(sorted(res.capability_set()))]
    recipe_id = (res.provenance.recipe or {}).get('identity')
    if recipe_id:
        lines.append(u'- 配方身份：`%s`（同一身份必然逐值一致）' % recipe_id)
    if res.quality.forbidden:
        lines.append(u'- **被禁用能力**：')
        for f in res.quality.forbidden:
            lines.append(u'  - `%s` — %s' % (f.get('capability'),
                                             f.get('reason') or u'未说明'))
    lim = report_mod.limitations(res)
    if lim:
        lines += ['', u'## 限制与不可用项', '']
        lines += [u'- ' + x for x in lim]
    cal = report_mod.calibration_summary(res)
    if cal:
        lines += ['', u'## 波长标定', ''] + [u'- ' + x for x in cal]
    ctab = report_mod.calibration_table(res)
    if ctab:
        lines += ['', report_mod.to_markdown(ctab, u'逐线残差')]
    dtab = report_mod.despike_table(res)
    if dtab:
        lines += ['', report_mod.to_markdown(
            dtab, u'单点尖峰剔除记录（%d 点）'
            % ((res.extensions.get('despike') or {}).get('n_removed') or 0))]
    peaks = report_mod.peaks_table(res)
    if peaks:
        lines += ['', report_mod.to_markdown(peaks, u'峰值表（峰位不确定度=半步长）')]
    ident = report_mod.identification_table(res)
    if ident:
        lines += ['', report_mod.to_markdown(ident, u'谱线指认')]
    for t in report_mod.extension_tables(res):
        lines += ['', report_mod.to_markdown(t['rows'], t['title'])]
    if notes:
        lines += ['', u'## 说明', ''] + [u'- ' + n for n in notes]
    lines += ['', u'## 产物', '']
    lines += [u'- `%s` — %s' % (os.path.basename(v), k)
              for k, v in sorted(files.items())]
    out = stem + '.report.md'
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return out


def process_file(path, recipe, registry, outdir, stem=None, plot=True,
                 measure=None, pipeline=None, render_lock=None,
                 plot_style=None, dark=None):
    """处理一个文件的**全部**对象并落盘；返回逐谱结果列表，从不抛异常。

    为什么返回列表：一个文件可能是宽表（一列轴并排多条谱）。硬合并成一条会
    让每条谱各自的保真度、σ 与产物失去可追溯性。

    plot_style：样式 dict（`plot_styles.resolve` 的产物）或 None（用默认）。
    样式名非法应在调用方解析并报错——那是配置错误，不该记成"这个文件处理失败"。

    dark：暗谱发现参数（`darks.Spec`）或 None（= 同目录自动发现）。
    只有配方里确实有需要暗谱的算子时才去找文件——否则"旁边恰好有个 x_dark.csv"
    就会变成一次看不见的额外 IO，还会让人怀疑平台是不是自作主张做了什么。

    返回：[{'status', 'code', 'message', 'fidelity', 'outputs', 'object_id',
            'recipe_identity', 'notes', 'label'}, ...]
    """
    from .pipeline import Pipeline

    p = pipeline or Pipeline(registry=registry)
    try:
        # 作为对外可调的单文件入口，目录自建：让调用方忘了建目录就整块失败，
        # 是"配置错误伪装成数据处理失败"的典型形态。
        if outdir:
            os.makedirs(outdir, exist_ok=True)
        objs = p.import_paths(path)
    except Exception as e:                              # noqa: BLE001
        return [{'status': 'failed', 'code': type(e).__name__,
                 'message': _one_line(e), 'fidelity': None, 'outputs': [],
                 'object_id': None, 'recipe_identity': None, 'notes': [],
                 'label': None}]

    multi = len(objs) > 1
    rows = []
    for obj in objs:
        label = None
        if multi and obj.measures:
            label = obj.measures[0].name
        if multi:
            # 每条谱各一套产物；名字带列名，人不必打开报告才知道是哪一列
            s = unique_stem(path, obj.content_sha256, outdir, label=label)
        else:
            s = stem or unique_stem(path, obj.content_sha256, outdir)
        title = os.path.basename(path)
        if label:
            title = u'%s · %s' % (title, label)
        rows.append(_process_object(
            obj, path, recipe, registry, s, title, plot=plot, measure=measure,
            render_lock=render_lock, plot_style=plot_style, dark=dark,
            label=label))
    return rows


def _process_object(obj, path, recipe, registry, stem, title, plot=True,
                    measure=None, render_lock=None, plot_style=None,
                    dark=None, label=None):
    """对单个已导入对象跑配方并落盘；**从不抛异常**。"""
    from . import report as report_mod2                     # noqa: F401
    row = {'status': 'failed', 'code': None, 'message': '',
           'fidelity': None, 'outputs': [], 'object_id': None,
           'recipe_identity': None, 'notes': [], 'label': label}
    try:
        row['object_id'] = obj.id
        row['fidelity'] = obj.quality.fidelity

        # 存档对象（F4）：不套配方。缺解析器不是错误，补模板后可升级重解析。
        if obj.quality.fidelity == 'F4':
            row.update(status='unsupported', code='NO_PARSER',
                       message=why_unsupported(path, obj))
            return row

        # 伴随暗谱：只有配方真的要用时才去找（见 process_file 说明）
        if any(getattr(registry[s['op']], 'needs_dark', False)
               for s in recipe.steps):
            from . import darks as darks_mod
            payload, note = darks_mod.resolve(obj, path, registry, dark)
            if payload:
                obj.extensions['dark'] = payload
                row['notes'].append(note)

        # 先空跑前置检查：被禁能力在这里拦下，绝不留下半成品
        bad = next((r for r in recipe.preflight(obj, registry) if not r['ok']), None)
        if bad:
            row.update(status='blocked', code=bad['code'],
                       message=bad.get('message') or u'配方不可执行',
                       notes=[x for x in (bad.get('suggestion'),) if x])
            return row

        res = recipe.run(obj, registry)
        row['recipe_identity'] = (res.provenance.recipe or {}).get('identity')

        files, notes = {}, row['notes']
        files['curves'] = report_mod.curves_csv(res, stem + '.curves.csv')
        peaks = report_mod.peaks_table(res)
        if peaks:
            files['peaks'] = report_mod.write_csv(peaks, stem + '.peaks.csv')
        ident = report_mod.identification_table(res)
        if ident:
            files['identify'] = report_mod.write_csv(ident, stem + '.identify.csv')
        # 插件算子产出的汇总表：文件名取算子给的 name，重名时加序号，不覆盖。
        for t in report_mod.extension_tables(res):
            key, k = t['name'], 2
            while key in files:
                key, k = '%s-%d' % (t['name'], k), k + 1
            files[key] = report_mod.write_csv(
                t['rows'], '%s.%s.csv' % (stem, key))

        if not plot:
            notes.append(u'按要求未出图（--no-plot）')
        else:
            try:
                from . import plot_styles, plotting
                used = plot_style or plot_styles.resolve(None)
                # matplotlib 不是线程安全的：批处理并发时把渲染串行化
                if render_lock is not None:
                    with render_lock:
                        png, pdf = plotting.render(
                            res, stem + '.png', title=title, measure=measure,
                            style=used)
                else:
                    png, pdf = plotting.render(
                        res, stem + '.png', title=title, measure=measure,
                        style=used)
                files['png'], files['pdf'] = png, pdf
                notes.append(u'出图样式：%s' % plot_styles.describe(used))
            except ImportError as e:
                notes.append(u'未安装 matplotlib（%s），已跳过出图；'
                             u'数据表与报告不受影响' % e)

        files['report'] = write_report(path, res, recipe, files, notes, stem,
                                       title=title)
        row.update(status='ok', outputs=[os.path.abspath(v) for v in files.values()])
        return row
    except OperatorError as e:
        row.update(status='blocked', code=getattr(e, 'code', 'OPERATOR_ERROR'),
                   message=str(e))
        return row
    except Exception as e:                              # noqa: BLE001
        row.update(status='failed', code=type(e).__name__,
                   message=_one_line(e))
        return row


def process_one(path, recipe, registry, outdir, stem=None, plot=True,
                measure=None, pipeline=None, render_lock=None,
                plot_style=None, dark=None):
    """单对象入口（兼容旧调用）：宽表时只处理第一条。

    需要全部谱的调用方用 `process_file`——批处理已改用它。
    """
    return process_file(path, recipe, registry, outdir, stem=stem, plot=plot,
                        measure=measure, pipeline=pipeline,
                        render_lock=render_lock, plot_style=plot_style,
                        dark=dark)[0]


def _one_line(e, limit=300):
    """异常压成一行：批处理报告是给人看的，不要塞整个 traceback。"""
    text = str(e).replace('\r', ' ').replace('\n', ' | ')
    return text if len(text) <= limit else text[:limit] + '...'


def why_unsupported(path, obj):
    """说清*为什么*没解析，而不是一句"无解析器"。

    批处理里最常见的浪费是：一百个 unsupported 长得一模一样，人只能一个个点开看。
    这里按内容给出可直接行动的原因（空 / 二进制 / 结构不像表格 / 探测器命中但解析失败）。
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        size = -1
    if size == 0:
        return u'空文件（0 字节），无可解析内容'
    if size > 0:
        try:
            with open(path, 'rb') as f:
                head = f.read(2048)
        except OSError:
            head = b''
        if b'\x00' in head:
            return u'二进制内容（含 NUL 字节），非文本表格；如需支持请新增解析器'
    codes = {d.get('code') for d in obj.diagnostics}
    if 'NO_PARSER' in codes:
        return u'探测器命中但解析器未产出（格式变体）；补解析器后可升级重解析'
    return u'未识别出表格结构（无稳定分隔符或数值列不足）；补模板后可升级重解析'
