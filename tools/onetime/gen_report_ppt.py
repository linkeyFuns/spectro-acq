# -*- coding: utf-8 -*-
"""
生成组会汇报 PPT（仪器状态篇 + 项目进度篇）。
做法：以桌面上真实 pptx 为骨架（母版/主题/布局有效，保证能打开），
      只重建 ppt/slides/slideN.xml 与三个索引文件。
"""
import zipfile, os, re, shutil

TPL = r'C:\Users\15418\OneDrive\Desktop\HiPIMS_时间分辨光谱系统_硬件连接与信息流概念图.pptx'
OUT_DIR = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\组会汇报'

# ---------- 尺寸常量（EMU，1 inch = 914400） ----------
SW, SH = 12192000, 6858000          # 16:9
MARGIN = 685800                      # 0.75 in
CW = SW - 2 * MARGIN                 # 内容宽度 10820400

# ---------- 配色（学术风预设，与总检报告统一）----------
C_MAIN   = '1E4FA8'   # 主蓝
C_ACC    = '0E3F8C'   # 藏蓝
C_OK     = '2E7D32'   # 绿（结论达成）
C_WARN   = 'D9534F'   # 警示红
C_GRAY   = '4A5568'   # 副文本
C_LIGHT  = 'F0F5FC'   # 淡蓝底
C_WHITE  = 'FFFFFF'
C_BORDER = 'D6DCE5'
C_MBLUE  = '3D7BD9'   # 中蓝
C_TXT3   = '8B97A8'   # 辅助灰

FONT = 'Microsoft YaHei'


def esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def run(text, sz=1400, b=False, color='404040', font=FONT):
    return (
        '<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="%d" b="%d" dirty="0">'
        '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
        '<a:latin typeface="%s"/><a:ea typeface="%s"/><a:cs typeface="%s"/>'
        '</a:rPr><a:t>%s</a:t></a:r>' % (sz, 1 if b else 0, color, font, font, font, esc(text))
    )


def para(runs_xml, algn='l', spc_before=0, line_spc=None):
    pPr = '<a:pPr algn="%s"' % algn
    if spc_before:
        pPr += ' marT="%d"' % spc_before
    pPr += '>'
    if line_spc:
        pPr += '<a:lnSpc><a:spcPct val="%d"/></a:lnSpc>' % line_spc
    pPr += '</a:pPr>'
    return '<a:p>%s%s</a:p>' % (pPr, runs_xml)


def textbox(gid, x, y, w, h, paragraphs, anchor='t', wrap=True, fill=None, line=None):
    """paragraphs: list of paragraph xml strings"""
    spPr = '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % (x, y, w, h)
    spPr += '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
    if fill:
        spPr += '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>' % fill
    else:
        spPr += '<a:noFill/>'
    if line:
        spPr += '<a:ln w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:ln>' % line
    else:
        spPr += '<a:ln><a:noFill/></a:ln>'
    bodyPr = '<a:bodyPr wrap="%s" anchor="%s"><a:normAutofit/></a:bodyPr>' % (
        'square' if wrap else 'none', anchor)
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="tb%d"/><p:cNvSpPr txBox="1"/>'
        '<p:nvPr/></p:nvSpPr><p:spPr>%s</p:spPr>'
        '<p:txBody>%s%s<a:lstStyle/></p:txBody></p:sp>'
    ) % (gid, gid, spPr, bodyPr, ''.join(paragraphs))


def rect(gid, x, y, w, h, fill, prst='roundRect', line=None, adj=None):
    spPr = '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>' % (x, y, w, h)
    av = '<a:avLst>%s</a:avLst>' % adj if adj else '<a:avLst/>'
    spPr += '<a:prstGeom prst="%s">%s</a:prstGeom>' % (prst, av)
    spPr += '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>' % fill
    if line:
        spPr += '<a:ln w="19050"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:ln>' % line
    else:
        spPr += '<a:ln><a:noFill/></a:ln>'
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="rc%d"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr>%s</p:spPr><p:txBody><a:bodyPr/><a:lstStyle/></p:txBody></p:sp>'
            % (gid, gid, spPr))


def arrow(gid, x, y, w, h, fill, prst='rightArrow'):
    return rect(gid, x, y, w, h, fill, prst=prst)


def table(gid, x, y, col_w, rows, row_h=420000, head_fill=C_MAIN,
          body_fill=C_WHITE, band_fill='F7F9FC', sz=1200, head_sz=1250):
    """rows[0] 为表头"""
    grid = ''.join('<a:gridCol w="%d"/>' % w for w in col_w)
    body = ''
    for ri, row in enumerate(rows):
        is_head = (ri == 0)
        h = row_h if not is_head else int(row_h * 0.95)
        fill = head_fill if is_head else (body_fill if ri % 2 == 1 else band_fill)
        tcs = ''
        for ci, cell in enumerate(row):
            txt = esc(cell)
            color = C_WHITE if is_head else '404040'
            b = 1 if is_head else 0
            s = head_sz if is_head else sz
            p = ('<a:p><a:pPr algn="l"/>'
                 '<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="%d" b="%d" dirty="0">'
                 '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
                 '<a:latin typeface="%s"/><a:ea typeface="%s"/>'
                 '</a:rPr><a:t>%s</a:t></a:r></a:p>' % (s, b, color, FONT, FONT, txt))
            tcPr = ('<a:tcPr marL="91440" marR="91440" marT="45720" marB="45720" anchor="ctr">'
                    '<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'
                    '<a:lnL w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:lnL>'
                    '<a:lnR w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:lnR>'
                    '<a:lnT w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:lnT>'
                    '<a:lnB w="12700"><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:lnB>'
                    '</a:tcPr>' % (fill, C_BORDER, C_BORDER, C_BORDER, C_BORDER))
            tcs += '<a:tc>%s<a:txBody><a:bodyPr/><a:lstStyle/>%s</a:txBody></a:tc>' % (tcPr, p)
        body += '<a:tr h="%d">%s</a:tr>' % (h, tcs)
    total_w = sum(col_w)
    return (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="tb%d"/>'
        '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
        '<p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        '<a:tbl><a:tblPr firstRow="1" bandRow="1"><a:tableStyleId>{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}</a:tableStyleId></a:tblPr>'
        '<a:tblGrid>%s</a:tblGrid>%s</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
        % (gid, gid, x, y, total_w, row_h * len(rows), grid, body)
    )


def slide_bg(gid, color=C_WHITE):
    return ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="bg"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '<a:solidFill><a:srgbClr val="%s"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr>'
            '<p:txBody><a:bodyPr/><a:lstStyle/></p:txBody></p:sp>' % (gid, SW, SH, color))


def title_bar(gid, text, sub=None):
    """顶部标题条：色块 + 标题 + 副标题"""
    out = [rect(gid, 0, 0, SW, 1250000, C_MAIN, prst='rect')]
    out.append(rect(gid + 1, 0, 1250000, SW, 60000, C_ACC, prst='rect'))
    out.append(textbox(gid + 2, MARGIN, 260000, CW, 620000,
                       [para(run(text, sz=2800, b=True, color=C_WHITE))], anchor='ctr'))
    if sub:
        out.append(textbox(gid + 3, MARGIN, 930000, CW, 300000,
                           [para(run(sub, sz=1300, color='C8D8E8'))]))
    return out


def footer(gid, text, page=None, total=None):
    """页脚：左说明 + 右页码（位置与总检报告统一，y=662px）"""
    y = 662 * 9525
    out = [rect(gid, 0, 660 * 9525, SW, 9525, C_BORDER, prst='rect')]
    out.append(textbox(gid + 1, MARGIN, y, CW - 200000, 300000,
                       [para(run(text, sz=1050, color=C_TXT3))], anchor='t'))
    if page:
        out.append(textbox(gid + 2, MARGIN, y, CW, 300000,
                           [para(run('%02d / %02d' % (page, total), sz=1050, color=C_MAIN, b=True),
                                 algn='r')], anchor='t'))
    return out


def note_bar_cover(text, y, h, fill=None, size=2200):
    """封面底部结论条"""
    fill = fill or C_ACC
    gid = 900
    return [
        rect(gid, MARGIN, y, CW, h, fill, prst='roundRect',
             adj='<a:gd name="adj" fmla="val 12000"/>'),
        textbox(gid + 1, MARGIN + 300000, y, CW - 600000, h, [
            para(run('总检结论', sz=1300, color='C9D9F2')),
            para(run(text, sz=size, b=True, color=C_WHITE)),
        ], anchor='ctr'),
    ]


def build_slide(shapes):
    """shapes: list of xml strings"""
    tree = ('<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            + ''.join(shapes) +
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + tree


SLIDE_REL = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
    'Target="../slideLayouts/slideLayout1.xml"/></Relationships>'
)


def write_pptx(out_path, slides):
    """slides: list of slide xml strings"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    zin = zipfile.ZipFile(TPL)
    n = len(slides)

    # 1) Content_Types：为 slide2..N 增加 Override
    ct = zin.read('[Content_Types].xml').decode('utf-8')
    for i in range(2, n + 1):
        ov = ('<Override PartName="/ppt/slides/slide%d.xml" '
              'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>' % i)
        if ov not in ct:
            ct = ct.replace('</Types>', ov + '</Types>')

    # 2) presentation.xml：sldIdLst 增加条目
    pres = zin.read('ppt/presentation.xml').decode('utf-8')
    ids = ''.join('<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, 10 + i) for i in range(1, n + 1))
    pres = re.sub(r'<p:sldIdLst>.*?</p:sldIdLst>', '<p:sldIdLst>%s</p:sldIdLst>' % ids,
                  pres, flags=re.S)

    # 3) presentation.xml.rels：增加 slide 关系（rId 从 10 起，避开模板已用的 1-7）
    rels = zin.read('ppt/_rels/presentation.xml.rels').decode('utf-8')
    for i in range(1, n + 1):
        r = ('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
             'Target="slides/slide%d.xml"/>' % (10 + i, i))
        rels = rels.replace('</Relationships>', r + '</Relationships>')
    # 去掉模板原有的 rId3 -> slide1（避免重复指向）
    rels = re.sub(r'<Relationship Id="rId3"[^>]*slides/slide1\.xml"/>', '', rels)

    with zipfile.ZipFile(out_path, 'w', zipfile.ZIP_DEFLATED) as zo:
        for item in zin.infolist():
            name = item.filename
            if name in ('[Content_Types].xml', 'ppt/presentation.xml',
                        'ppt/_rels/presentation.xml.rels'):
                continue
            if name.startswith('ppt/slides/slide') or name == 'ppt/slides/_rels/slide1.xml.rels':
                continue
            zo.writestr(item, zin.read(name))
        zo.writestr('[Content_Types].xml', ct)
        zo.writestr('ppt/presentation.xml', pres)
        zo.writestr('ppt/_rels/presentation.xml.rels', rels)
        for i, s in enumerate(slides, start=1):
            zo.writestr('ppt/slides/slide%d.xml' % i, s)
            zo.writestr('ppt/slides/_rels/slide%d.xml.rels' % i, SLIDE_REL)
    zin.close()
    return out_path


# =========================================================
#  内容：第一篇 —— 仪器状态与实测规格
# =========================================================
def slides_instrument():
    S = []

    # ---- P1 封面（学术风白底，与总检报告统一）----
    sp = [slide_bg(2, C_WHITE)]
    sp.append(rect(3, 0, 0, SW, 1250000, C_ACC, prst='rect'))
    sp.append(textbox(4, MARGIN, 0, CW, 1250000, [
        para(run('HiPIMS 时间分辨发射光谱测量系统', sz=2400, b=True, color=C_WHITE))], anchor='ctr'))
    sp.append(textbox(5, MARGIN, 0, CW - 9525 * 4, 1250000, [
        para(run('仪器状态 · 组会汇报', sz=1300, color='C9D9F2'), algn='r')], anchor='ctr'))
    sp.append(textbox(6, MARGIN, 1600000, CW, 900000, [
        para(run('仪器状态与实测规格', sz=5400, b=True, color=C_ACC))]))
    sp.append(textbox(7, MARGIN, 2550000, CW, 600000, [
        para(run('Instrument Status and Measured Specifications', sz=2600, b=True, color=C_MAIN)),
    ]))
    sp.append(rect(8, MARGIN, 3300000, 9525 * 220, 9525 * 3, C_ACC, prst='rect'))
    sp.append(textbox(9, MARGIN, 3550000, CW, 1400000, [
        para(run('全部数据来自 2026-09-20 连机实测', sz=1800, color='1A2230')),
        para(run('单色仪：Shamrock SR-500i-B1-R  SN SR-2357', sz=1500, color=C_GRAY), spc_before=100000),
        para(run('定标器：Stanford SR430  SN 01108  (GPIB0::8::INSTR)', sz=1500, color=C_GRAY)),
        para(run('标准配置 12 项 —— 全部一致', sz=1800, b=True, color=C_OK), spc_before=180000),
    ]))
    sp += note_bar_cover('系统链路完整、设备通信正常、工作参数与标准配置一致，可正常投入测量使用。',
                         5100000, 1100000)
    sp.append(textbox(30, MARGIN, SH - 560000, CW, 300000, [
        para(run('组会汇报  ·  2026-09-20', sz=1300, color=C_TXT3))]))
    S.append(build_slide(sp))

    # ---- P2 系统链路 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '系统链路', '信号流：等离子体发光 → 分光 → 光电转换 → 时间分辨计数')
    y0 = 1750000
    box_h = 900000
    boxes = [
        ('HiPIMS\n等离子体', C_ACC),
        ('单色仪\nSR-500i', C_MAIN),
        ('PMT\nR928', C_MAIN),
        ('SR430\n多道定标器', C_MAIN),
        ('上位机\nLabVIEW', '44546A'),
    ]
    bw = 1750000
    gap = 480000
    total = len(boxes) * bw + (len(boxes) - 1) * gap
    x = (SW - total) // 2
    gid = 20
    for i, (txt, col) in enumerate(boxes):
        bx = x + i * (bw + gap)
        sp.append(rect(gid, bx, y0, bw, box_h, col, prst='roundRect', adj='<a:gd name="adj" fmla="val 12000"/>'))
        lines = txt.split('\n')
        ps = [para(run(lines[0], sz=1400, b=True, color=C_WHITE), algn='ctr')]
        if len(lines) > 1:
            ps.append(para(run(lines[1], sz=1150, color='CFE0F0'), algn='ctr'))
        sp.append(textbox(gid + 1, bx, y0, bw, box_h, ps, anchor='ctr'))
        if i < len(boxes) - 1:
            sp.append(arrow(gid + 2, bx + bw + 60000, y0 + box_h // 2 - 90000, gap - 120000, 180000, '9AA5B1'))
        gid += 3
    # 说明
    y1 = y0 + box_h + 700000
    sp.append(textbox(60, MARGIN, y1, CW, 320000, [
        para(run('两条独立控制链路（互不干扰）', sz=1500, b=True, color=C_MAIN)),
    ]))
    rows = [
        ['链路', '物理接口', '用途', '实测状态'],
        ['单色仪 ↔ PC', 'USB（FTDI  D2XX，无 COM 口）', '光栅 / 波长 / 狭缝 / 摆镜 / 滤光片', '在线，SN SR-2357'],
        ['SR430 ↔ PC', 'GPIB（NI GPIB-USB-HS）', '参数设置 ↓ / 计数数据 ↑', '在线，GPIB0::8::INSTR'],
    ]
    sp.append(table(70, MARGIN, y1 + 380000, [1900000, 3000000, 4000000, 1920400], rows, row_h=430000))
    sp += footer(80, '触发链：HiPIMS Trigger Out → SR430 触发输入，定义时间零点', 2, 7)
    S.append(build_slide(sp))

    # ---- P3 单色仪实测规格 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '单色仪实测规格', 'Andor Shamrock SR-500i-B1-R  ·  SN SR-2357  ·  焦距 0.4965 m')
    rows = [
        ['项目', '实测值', '备注'],
        ['光栅', '2 片，均 1200 线/mm', '闪耀波长 300 nm 与 850 nm'],
        ['波长范围', '0 ~ 1414 nm（两片相同）', '0 = 可达零级'],
        ['转塔', '3 位，当前位 1', '第 3 位空置'],
        ['电动狭缝', '仅 1 片（侧入）10.0 µm', '其余 3 个索引不在位'],
        ['入口摆镜', '未安装', '固定直入'],
        ['出口摆镜', '在位，当前 侧出', 'port 0=直通 / 1=侧出'],
        ['滤光片轮', '在位，6 位，当前第 1 位', '名称为默认 Filter 1~6'],
        ['快门', '无', '—'],
        ['当前状态', '光栅 1 / 波长 500.00 nm', '= 标准配置'],
    ]
    sp.append(table(20, MARGIN, 1650000, [2000000, 4300000, 4520400], rows, row_h=440000))
    sp += footer(40, '来源：2026-09-20 连机读取（ShamrockCIF.dll），详见《仪器软硬件规格总表》', 3, 7)
    S.append(build_slide(sp))

    # ---- P4 采集链实测规格 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '探测器与采集链', 'PMT + 高压电源 + SR430 多道定标器')
    rows = [
        ['部件', '型号 / 配置', '状态'],
        ['光子计数探测器（PMT）', 'Hamamatsu R928，SR-ASM-0047，No.18001', '实物已核对'],
        ['PMT 高压电源', 'Andor SR-ASZ-0053', '实物已核对'],
        ['多道定标器', 'Stanford Research SR430，SN 01108，ver111', 'GPIB 在线'],
        ['资源名', 'GPIB0::8::INSTR', '实测响应正常'],
    ]
    # 部件表（y=160px；行高压到 40px 以避开页脚）
    Y1 = 1520000
    sp.append(table(20, MARGIN, Y1, [3200000, 4600000, 3020400], rows, row_h=380000))
    y2 = Y1 + 380000 * 5 + 280000                  # 小标题
    sp.append(textbox(30, MARGIN, y2, CW, 280000, [
        para(run('SR430 工作参数（连机读回）', sz=1500, b=True, color=C_MAIN)),
    ]))
    rows2 = [
        ['参数', '实测值', '参数', '实测值'],
        ['触发电平', '-0.200000 V', '门宽', '6 → 1.28 µs'],
        ['触发沿', '下降沿', '记录长度', '1 → 1024 bins'],
        ['鉴别器电平', '-0.002000 V', '扫描次数', '1000'],
        ['鉴别器沿', '下降沿', '错误寄存器', '0（无错误）'],
    ]
    sp.append(table(40, MARGIN, y2 + 300000, [2705100, 2705100, 2705100, 2705100],
                    rows2, row_h=380000))
    sp += footer(60, '来源：2026-09-20 经 GPIB 只读查询（全部为带 ? 的查询命令，未改动任何设置）', 4, 7)
    S.append(build_slide(sp))

    # ---- P5 标准配置一致性 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '标准配置一致性：12 / 12 全部达成',
                    '依据：《光谱仪操作流程（20170422 更新）》第 7 页标准填法')
    rows = [
        ['#', '项', '标准值', '实测', '#', '项', '标准值', '实测'],
    ]
    items = [
        ('仪器端口', 'GPIB'), ('GPIB 资源名', 'GPIB0::8'), ('触发电平', '-0.2 V'),
        ('触发沿', '下降沿'), ('鉴别器电平', '-0.002 V'), ('鉴别器沿', '下降沿'),
        ('单色仪号', '0'), ('光栅', '1'), ('摆镜', '侧出'),
        ('波长', '500 nm'), ('狭缝', '10 µm'), ('filter', '1'),
    ]
    half = 6
    for i in range(half):
        a = items[i]
        b = items[i + half]
        rows.append([str(i + 1), a[0], a[1], '✓', str(i + half + 1), b[0], b[1], '✓'])
    cols = [580000, 1950000, 2150000, 640000] * 2
    tx = (SW - sum(cols)) // 2
    sp.append(table(20, tx, 1700000, cols, rows, row_h=400000))
    sp.append(rect(40, MARGIN, 5120000, CW, 620000, 'E8F5E9', prst='roundRect',
                   adj='<a:gd name="adj" fmla="val 12000"/>'))
    sp.append(textbox(41, MARGIN, 5120000, CW, 620000, [
        para(run('仪器当前处于与标准配置完全一致的状态，可直接开始测量。',
                 sz=1500, b=True, color=C_OK), algn='ctr'),
    ], anchor='ctr'))
    sp += footer(50, '实测时间 2026-09-20；仪器当前离线（USB 已拔），插上即可恢复，参数保存在仪器内', 5, 7)
    S.append(build_slide(sp))

    # ---- P6 实测发现 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '实测发现：只有连机才挖得出来的坑', '对程序实现与实验操作有直接影响')
    rows = [
        ['#', '发现', '后果与应对'],
        ['1', '切光栅耗时 56 ~ 62 秒', '超时必须 ≥120 s，界面需提示"正在切换"，否则像死机'],
        ['2', 'SetGrating 返回码不可信（返回 20201 但动作已生效）', '不能只看返回码判失败，必须"动作后回读校验"'],
        ['3', '光栅位是设波长的前提（转塔停空位时设波长直接失败）', '启动顺序必须"先设光栅、再设波长"'],
        ['4', '参数文件触发电平笔误 0.2V（应为 -0.2V），且程序原样下发', '静默错误：时间零点整体偏移；已修正 + 加符号校验'],
        ['5', '只有 1 片电动狭缝、入口摆镜未装', '程序应用参数时必须容忍这两项报错，否则流程卡死'],
        ['6', '手上 exe（2017-04-06）比 PPT（04-22）老，无"自动填参数"', '铺参数文件路径无效属版本差异，非路径问题'],
    ]
    sp.append(table(20, MARGIN, 1650000, [500000, 4300000, 6020400], rows, row_h=470000))
    sp += footer(40, '全部为 2026-09-20 连机实测结论，详见《光谱仪器系统总检报告》《SR430_通信与参数实测》', 6, 7)
    S.append(build_slide(sp))

    # ---- P7 待确认与下一步 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '待确认项与下一步', '需现场实物或厂商确认')
    rows = [
        ['待确认项', '获取方式'],
        ['光栅镀层（coating）', '看光栅铭牌 / 向卓立汉光查询当年配置单'],
        ['滤光片 6 位实际装的镜片', '现场拆看 / 查采购单'],
        ['MCC DAQ 是否存在', '工程源码零依赖、现场机未装、2017 PPT 零提及 → 已撤销该表述'],
        ['端到端谱图验证', '需 HiPIMS 电源在线，跑一张谱与历史趋势比对'],
    ]
    sp.append(table(20, MARGIN, 1750000, [3600000, 7220400], rows, row_h=470000))
    sp.append(textbox(40, MARGIN, 1750000 + 470000 * 5 + 350000, CW, 800000, [
        para(run('下一步', sz=1700, b=True, color=C_MAIN)),
        para(run('① 插上 USB 恢复连线 → ② 现场核对光栅镀层与滤光片 → ③ 开 HiPIMS 电源跑一张谱，完成最终验收',
                 sz=1300, color='404040'), spc_before=100000),
    ]))
    sp += footer(50, '待确认项均需现场实物或厂商资料确认', 7, 7)
    S.append(build_slide(sp))

    return S


# =========================================================
#  内容：第二篇 —— 项目进度
# =========================================================
def slides_progress():
    S = []

    # ---- P1 封面 ----
    sp = [slide_bg(2, C_WHITE)]
    sp.append(rect(3, 0, 0, SW, 1250000, C_ACC, prst='rect'))
    sp.append(textbox(4, MARGIN, 0, CW, 1250000, [
        para(run('HiPIMS 时间分辨发射光谱测量系统', sz=2400, b=True, color=C_WHITE))], anchor='ctr'))
    sp.append(textbox(5, MARGIN, 0, CW - 9525 * 4, 1250000, [
        para(run('项目进度 · 组会汇报', sz=1300, color='C9D9F2'), algn='r')], anchor='ctr'))
    sp.append(textbox(6, MARGIN, 1600000, CW, 900000, [
        para(run('寿命测量程序升级项目', sz=5400, b=True, color=C_ACC))]))
    sp.append(textbox(7, MARGIN, 2550000, CW, 600000, [
        para(run('Project Progress Review', sz=2600, b=True, color=C_MAIN)),
    ]))
    sp.append(rect(8, MARGIN, 3300000, 9525 * 220, 9525 * 3, C_ACC, prst='rect'))
    sp.append(textbox(9, MARGIN, 3550000, CW, 1400000, [
        para(run('编译链已打通  ·  仪器规格已数据化  ·  环境已规范化', sz=1800, color='1A2230')),
        para(run('P0 期完成，P1 程序改造待实施', sz=1800, b=True, color=C_OK), spc_before=180000),
    ]))
    sp += note_bar_cover('五条任务线已完成，两条在等；P1 程序改造施工单已就绪。',
                         5100000, 1100000)
    sp.append(textbox(30, MARGIN, SH - 560000, CW, 300000, [
        para(run('组会汇报  ·  2026-09-20', sz=1300, color=C_TXT3))]))
    S.append(build_slide(sp))

    # ---- P2 进度总览 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '进度总览', '五条线已完成 · 两条在等')
    rows = [
        ['#', '任务线', '状态', '关键产出'],
        ['1', 'P0 编译链打通', '完成', '重建 69 个 VI → 零断线 → 编译 10.49 MB exe → 启动正常'],
        ['2', '仪器规格实测', '完成', '规格总表（十节）、系统总检报告、SR430 实测文档'],
        ['3', '环境规范化（B 方案）', '完成', 'NI 组件归位，8/8 服务修好，脱离 OneDrive'],
        ['4', '文档体系', '完成', '规格 / 总检 / 配置导入规格 / 各期施工单'],
        ['5', '参数文件纠错', '完成', '触发电平 0.2V → -0.2V，4 份副本已同步'],
        ['6', 'P1 程序改造', '未开始', '施工单已就绪，待实施'],
        ['7', 'U 盘迁移（方案 D）', '暂停', 'U 盘已测速（写 64 / 读 119 MB/s）'],
        ['8', '向厂商索要原件', '挂起', '自建方案已替代，此项非阻塞'],
    ]
    sp.append(table(20, MARGIN, 1650000, [500000, 2900000, 1300000, 6120400], rows, row_h=430000))
    sp += footer(40, '状态：完成 = 已验收；未开始 = 施工单就绪；暂停 = 等你指令；挂起 = 非阻塞', 2, 5)
    S.append(build_slide(sp))

    # ---- P3 P0 攻坚：缺件问题 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, 'P0 攻坚：缺件问题如何解决的', '从"工程打不开"到"编译出能跑的 exe"')
    y = 1700000
    steps = [
        ('现象', '工程缺 ShamrockCIF.lvlib + 32 个 VI，编译必然失败', C_WARN),
        ('追查', '现场机只装运行时（无开发版）→ 官方 SDK 只有 .llb，没有 lvlib', C_GRAY),
        ('定策', '用 LabVIEW 自带"导入共享库"向导，从 dll 反推重建', C_ACC),
        ('扫坑', '头文件清成纯 C、比对 dll 导出表（剔除 11 个未导出函数）', C_GRAY),
        ('生成', '一次生成 69 个 VI + 自动创建 lvlib，报告 0 错误 0 警告', C_ACC),
        ('验收', '工程零断线 → 编译成功 → exe 启动正常（10.49 MB，与原版一致）', C_OK),
    ]
    gid = 20
    for i, (tag, txt, col) in enumerate(steps):
        yy = y + i * 620000
        sp.append(rect(gid, MARGIN, yy, 1500000, 480000, col, prst='roundRect',
                       adj='<a:gd name="adj" fmla="val 30000"/>'))
        sp.append(textbox(gid + 1, MARGIN, yy, 1500000, 480000, [
            para(run(tag, sz=1400, b=True, color=C_WHITE), algn='ctr')], anchor='ctr'))
        sp.append(textbox(gid + 2, MARGIN + 1700000, yy, CW - 1700000, 480000, [
            para(run(txt, sz=1350, color='404040'))], anchor='ctr'))
        gid += 3
    sp.append(textbox(60, MARGIN, y + 6 * 620000 + 100000, CW, 400000, [
        para(run('关键：向导生成的端子与原件天然兼容 —— 打开工程零断线，省掉了原估 1~2 天的接线工作。',
                 sz=1300, b=True, color=C_MAIN)),
    ]))
    sp += footer(70, '缺件已由自建方案解决；向厂商索要原件转为非阻塞事项', 3, 5)
    S.append(build_slide(sp))

    # ---- P4 成果：仪器规格数据化 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '成果：仪器规格从"纸面推测"变成"实测数据"', '每条都标注来源，可追溯')
    rows = [
        ['项目', '此前（纸面 / 推测）', '现在（连机实测）'],
        ['单色仪型号', 'SR-500i（推定）', 'SR-500i-B1-R，SN SR-2357，焦距 0.4965 m'],
        ['光栅', '2 片 1200 线/mm（用户描述）', '实测确认，闪耀 300 nm / 850 nm，范围 0~1414 nm'],
        ['狭缝', '4 片各 10 µm（参数文件）', '仅 1 片电动狭缝在位，其余 3 个索引不存在'],
        ['SR430 连接', 'GPIB 还是 RS232 未知', 'GPIB0::8::INSTR，经 NI GPIB-USB-HS，实测响应'],
        ['触发电平', '参数文件 0.2 V', '仪器实测 -0.2 V；参数文件为笔误，已修正'],
        ['MCC DAQ', '曾记为"必需组件"', '源码零依赖、现场机未装 → 已撤销该表述'],
    ]
    sp.append(table(20, MARGIN, 1700000, [2000000, 3400000, 5420400], rows, row_h=520000))
    sp += footer(40, '权威来源：《仪器软硬件规格总表.md》，引用规范一律以此为准', 4, 5)
    S.append(build_slide(sp))

    # ---- P5 下一步 ----
    sp = [slide_bg(2)]
    sp += title_bar(3, '下一步', '分两条线：需现场 / 本机可做')
    y = 1700000
    sp.append(rect(20, MARGIN, y, 5200000, 430000, C_WARN, prst='roundRect',
                   adj='<a:gd name="adj" fmla="val 30000"/>'))
    sp.append(textbox(21, MARGIN, y, 5200000, 430000, [
        para(run('需现场 / 需硬件在线', sz=1450, b=True, color=C_WHITE), algn='ctr')], anchor='ctr'))
    sp.append(rect(22, MARGIN + 5500000, y, 5320400, 430000, C_ACC, prst='roundRect',
                   adj='<a:gd name="adj" fmla="val 30000"/>'))
    sp.append(textbox(23, MARGIN + 5500000, y, 5320400, 430000, [
        para(run('本机可做（P1）', sz=1450, b=True, color=C_WHITE), algn='ctr')], anchor='ctr'))

    left = [
        '① 端到端跑一张谱（P0 最后一项验收）',
        '② 光栅镀层：看铭牌 / 问厂商',
        '③ 滤光片 6 位实际镜片：现场拆看',
        '④ MCC 板卡：开箱确认是否存在',
    ]
    right = [
        '① 单一实例保护（现为静默退出 → 改提示）',
        '② 轻量日志',
        '③ 参数校验 + 配置导入（规格已定稿）',
        '④ 就绪检查   ⑤ 版本资源   ⑥ 界面统一（可不做）',
    ]
    ps = [para(run(t, sz=1300, color='404040'), spc_before=140000) for t in left]
    sp.append(textbox(30, MARGIN, y + 500000, 5200000, 2400000, ps))
    ps2 = [para(run(t, sz=1300, color='404040'), spc_before=140000) for t in right]
    sp.append(textbox(31, MARGIN + 5500000, y + 500000, 5320400, 2400000, ps2))

    sp.append(textbox(40, MARGIN, y + 3000000, CW, 600000, [
        para(run('分工：改 VI 必须在本机 LabVIEW 中手工完成（VI 为二进制格式，无文本接口）；'
                 '验收脚本、文档、数据分析由自动化完成。', sz=1250, b=True, color=C_MAIN)),
    ]))
    sp += footer(50, '顺序已调整：界面统一排到最后（纯外观、费工、零功能收益），功能防护优先', 5, 5)
    S.append(build_slide(sp))

    return S


if __name__ == '__main__':
    p1 = write_pptx(os.path.join(OUT_DIR, '组会汇报_仪器状态与实测规格.pptx'), slides_instrument())
    p2 = write_pptx(os.path.join(OUT_DIR, '组会汇报_项目进度.pptx'), slides_progress())
    for p in (p1, p2):
        print('%-52s %8d B' % (p, os.path.getsize(p)))
