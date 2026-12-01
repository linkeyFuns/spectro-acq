# -*- coding: utf-8 -*-
"""界面显示名：把内部英文标识翻成中文（**唯一来源**）。

为什么不在 `recipes/*.json` 里加一个 `title` 字段：**配方身份是内容哈希**。
多一个字段，所有历史产物的 `_batch_state.json` 都会判成"配方变了"，
断点续跑全部失效——这是拿显示需求去动计算口径，代价太大。
显示名只属于界面层，核心不认识它。

为什么不在 `app.js` 里写一张表：下拉框、结果摘要、结果徽章三处都要同一个名字，
写在 JS 里就成了"界面自己的一套命名"，和后端 `recipes` 列表各写一份必然分叉。
这里给出，`session.snapshot()` 随目录一起下发。

新增配方/样式必须能落到一个中文名上：要么登记在下面，要么描述本身以中文开头
（取第一个 `：`/`（` 之前的部分）。**两者都没有就会退回英文 id**——包内自检有
一条判据专门卡这个（`ui every catalog entry has a chinese label`），
漏登记在打包前就红，而不是等用户看见一个英文下拉框。
"""
import re

# 短名，出现在下拉框与结果摘要里。原则：不超过 12 个汉字，能区分即可。
RECIPE_LABELS = {
    'standard_single': u'标准单谱',
    'standard_despike': u'标准单谱 · 去尖峰',
    'standard_moments': u'矩量法（不假设峰形）',
    'al_ar_n_identify': u'Al / Ar / N 指认',
    'fit_peaks': u'峰形拟合',
    'integrate_full': u'全区间积分',
    'dark_single': u'暗谱单谱',
}

STYLE_LABELS = {
    'nature_1col': u'Nature 单栏',
    'nature_2col': u'Nature 双栏',
    'thesis_a4': u'学位论文 A4',
    'screen': u'屏幕查看',
    'a4_half': u'A4 半页（示例）',
}

_CJK = re.compile(u'[\u4e00-\u9fff]')


def _derive(description, name):
    """描述的第一段就是名字。『标准单谱处理：σ 重建…』→『标准单谱处理』。"""
    head = re.split(u'[：:（(]', (description or '').strip(), 1)[0].strip()
    if head and len(head) <= 16 and _CJK.search(head):
        return head
    return name


def recipe(name, description=''):
    return RECIPE_LABELS.get(name) or _derive(description, name)


def style(name, description=''):
    return STYLE_LABELS.get(name) or _derive(description, name)


def is_chinese(text):
    return bool(_CJK.search(text or ''))
