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


def unique_stem(path, content_sha, outdir, used=None):
    """稳定且唯一：`名字__内容哈希前 8 位`。

    为什么不用 `名字-2/-3` 序号：序号依赖扫描顺序，加一个文件就会整体错位，
    断点续跑时\"上次叫 Report-2 的产物\"这次对不上，只能全量重跑。
    内容哈希做后缀则与顺序无关——同一份内容永远是同一个产物名。
    """
    base = '%s__%s' % (safe_stem(path), (content_sha or '')[:8])
    if used is not None:
        used.add(base)
    return os.path.join(outdir, base)


def write_report(path, res, recipe, files, notes, stem):
    """一页纸报告：这张图/表能信到什么程度，限制与不可用项必须写出来。"""
    lines = [u'# %s' % os.path.basename(path), '']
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


def process_one(path, recipe, registry, outdir, stem=None, plot=True,
                measure=None, pipeline=None, render_lock=None):
    """处理一个文件并落盘；返回分组结果 dict，**从不抛异常**。

    返回：{'status', 'code', 'message', 'fidelity', 'outputs', 'object_id',
           'recipe_identity', 'notes'}
    """
    from .pipeline import Pipeline

    row = {'status': 'failed', 'code': None, 'message': '',
           'fidelity': None, 'outputs': [], 'object_id': None,
           'recipe_identity': None, 'notes': []}
    p = pipeline or Pipeline(registry=registry)
    try:
        obj, _store = p.import_file(path)
        stem = stem or unique_stem(path, obj.content_sha256, outdir)
        row['object_id'] = obj.id
        row['fidelity'] = obj.quality.fidelity

        # 存档对象（F4）：不套配方。缺解析器不是错误，补模板后可升级重解析。
        if obj.quality.fidelity == 'F4':
            row.update(status='unsupported', code='NO_PARSER',
                       message=why_unsupported(path, obj))
            return row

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
                from . import plotting
                # matplotlib 不是线程安全的：批处理并发时把渲染串行化
                if render_lock is not None:
                    with render_lock:
                        png, pdf = plotting.render(
                            res, stem + '.png',
                            title=os.path.basename(path), measure=measure)
                else:
                    png, pdf = plotting.render(
                        res, stem + '.png',
                        title=os.path.basename(path), measure=measure)
                files['png'], files['pdf'] = png, pdf
            except ImportError as e:
                notes.append(u'未安装 matplotlib（%s），已跳过出图；'
                             u'数据表与报告不受影响' % e)

        files['report'] = write_report(path, res, recipe, files, notes, stem)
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
