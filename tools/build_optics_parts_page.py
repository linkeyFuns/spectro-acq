# -*- coding: utf-8 -*-
"""生成《收光与激光装置 · 部件清单与配件需求》单文件 HTML（图片内嵌 base64，自包含可转发）。

来源：设备实物照片/（用户实拍） + 设备说明书/*.pdf（原厂图与订货号） + _图纸/（PDF 渲染页）
运行：python tools/build_optics_parts_page.py
"""
import base64
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
OUT = ROOT / "收光与激光装置_部件清单与配件需求.html"
PHOTOS = ROOT / "设备实物照片"
FIGDIR = ROOT / "_图纸"


def b64_image(path: Path, width: int = 480, quality: int = 78) -> str:
    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


PHOTO_KEYS = {
    "01": "01_单色仪侧入光纤口_光纤直耦合.jpg",
    "02": "02_ME-OPT-0007铭牌_SN-CC121_Jan2016.jpg",
    "03": "03_光纤跳线SMA与套管.jpg",
    "04": "04_光纤_Andor_SR-OPT-8014.jpg",
    "05": "05_光纤_CeramOptec_02068-REV.A_SN56861.jpg",
    "06": "06_收光镜本体_ME-OPT-0007_CC121_侧面.jpg",
    "07": "07_对准激光_螺纹转接件_外螺纹+插入杆.jpg",
}
FIG_KEYS = {
    "fig78": FIGDIR / "mechelle_pages" / "p024.png",
    "codes": FIGDIR / "mechelle_pages" / "p019.png",
    "coupler": FIGDIR / "Shamrock_SR-500_规格书" / "p011.png",
    # 手册里的原厂样张（用于和实物逐项比对）
    "official": FIGDIR / "手册图" / "标签页_p13_右.png",           # ME-OPT-0007 官方产品照
    "fig7": FIGDIR / "手册图" / "Figure7_CC52收光镜_原厂渲染.png",
    "fig8": FIGDIR / "手册图" / "Figure8_对准激光模块+电源适配器_实拍.png",
    "label009": FIGDIR / "手册图" / "ME-OPT-0009_激光安全标签.png",
}


def main():
    imgs = {}
    missing = []
    for k, name in PHOTO_KEYS.items():
        p = PHOTOS / name
        if p.exists():
            imgs[k] = b64_image(p, width=420, quality=76)
        else:
            missing.append(str(p))
    for k, p in FIG_KEYS.items():
        if p.exists():
            imgs[k] = b64_image(p, width=760, quality=70)
        else:
            missing.append(str(p))
    if missing:
        print("[警告] 缺图：")
        for m in missing:
            print("   ", m)

    def img(k, cap="", cls="shot"):
        if k not in imgs:
            return f'<div class="missing">（缺图：{k}）</div>'
        c = f'<figcaption>{cap}</figcaption>' if cap else ""
        return f'<figure class="{cls}"><img src="{imgs[k]}" alt="{cap}">{c}</figure>'

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>收光与激光装置 · 部件清单与配件需求</title>
<style>
:root{{
  --bg:#f7f8fa; --card:#fff; --text:#1a1d21; --muted:#5c6470; --line:#e3e6ea;
  --accent:#0b6bcb; --warn:#b45309; --warnbg:#fff8ec; --ok:#0f7a4d; --okbg:#f0fbf5;
  --bad:#b91c1c; --badbg:#fef2f2; --box:#f3f5f8;
}}
*{{box-sizing:border-box}}
body{{margin:0;padding:28px 20px 60px;background:var(--bg);color:var(--text);
  font:15px/1.75 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1000px;margin:0 auto}}
h1{{font-size:25px;margin:0 0 6px}}
h2{{font-size:19px;margin:34px 0 12px;padding-bottom:7px;border-bottom:2px solid var(--accent)}}
h3{{font-size:16px;margin:22px 0 8px;color:#28303a}}
.sub{{color:var(--muted);font-size:13.5px;margin:0 0 4px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin:14px 0;
  box-shadow:0 1px 2px rgba(16,24,40,.04)}}
table{{width:100%;border-collapse:collapse;margin:10px 0;font-size:14px}}
th,td{{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}}
th{{background:var(--box);font-weight:600;white-space:nowrap}}
tr:nth-child(even) td{{background:#fcfdfe}}
code{{background:var(--box);padding:1px 5px;border-radius:4px;font-family:Consolas,monospace;font-size:13px}}
.warn{{background:var(--warnbg);border:1px solid #f2d9b0;border-left:4px solid var(--warn);border-radius:8px;padding:12px 14px;margin:12px 0}}
.ok{{background:var(--okbg);border:1px solid #bfe6d2;border-left:4px solid var(--ok);border-radius:8px;padding:12px 14px;margin:12px 0}}
.bad{{background:var(--badbg);border:1px solid #f6cccc;border-left:4px solid var(--bad);border-radius:8px;padding:12px 14px;margin:12px 0}}
.note{{background:var(--box);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:12px 0;font-size:14px}}
figure{{margin:0;display:inline-block;vertical-align:top}}
figure.shot{{width:44%;margin:6px 2% 6px 0}}
figure.shot img{{width:100%;border:1px solid var(--line);border-radius:8px;background:#fff}}
figure.big{{width:100%;margin:10px 0}}
figure.big img{{width:100%;border:1px solid var(--line);border-radius:8px;background:#fff}}
figcaption{{font-size:12.5px;color:var(--muted);padding-top:4px}}
pre{{background:#1f2430;color:#e6edf3;padding:14px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.6;
  font-family:Consolas,monospace;white-space:pre-wrap}}
.q{{font-size:14.5px}}
.tag{{display:inline-block;background:var(--box);border:1px solid var(--line);border-radius:999px;
  padding:1px 9px;font-size:12.5px;color:var(--muted);margin-right:6px}}
.footer{{margin-top:40px;color:var(--muted);font-size:12.5px;border-top:1px solid var(--line);padding-top:14px}}
</style>
</head>
<body>
<div class="wrap">

<h1>收光与激光装置 · 部件清单与配件需求</h1>
<p class="sub">2026-09-23 · 用途：<b>照这张单子找齐配件</b>。部件按"实物已确认 / 原厂可查 / 待补"三类列；缺口逐条给出规格判据与替代方案。</p>
<p class="sub">证据来源：你的实拍照片（{len(PHOTO_KEYS)} 张）+ Andor 原厂 PDF 渲染页。原厂 PDF 都在 <code>设备说明书/</code>。</p>

<div class="card warn">
<b>先说结论</b>：<b>收光镜与对准激光是两个独立的件</b>——标签原文就是 *"Collector/Collimator <b>with</b> Alignment Laser"*、
*"CLASS 2 LASER PRODUCT <b>WHEN LASER CONNECTED</b>"*（官方也认为"接上才算激光产品"）。
两者之间<b>不是螺纹对接，而是经光纤连接</b>：
<b>激光出光口 → 【缺件：直口→SMA 转接口】 → SMA 光纤 → 收光镜「圆环口」内的耦合件（你已实测确认那颗）→ 前端出红光</b>。
⇒ 所以你要找的核心配件就是那个 <b>「直口 → SMA」转接口</b>，详见 <b>§四</b>。
</div>

<h2>一、现有部件（实物已确认）</h2>
<table>
<tr><th>#</th><th>部件</th><th>型号 / 标签</th><th>序列号 / 日期</th><th>接口</th><th>照片</th></tr>
<tr><td>1</td><td><b>收光镜</b>（UV-NIR 收集/准直，F/2）</td><td>= Andor <b>CC52</b> 型</td><td>—</td><td><b>一个圆形带环的口</b>（可插入空心杆）；<b>没有金色 SMA</b></td><td>待拍特写</td></tr>
<tr><td>2</td><td><b>对准激光</b>（<b>独立件</b>）</td><td>铭牌 <code>ME-OPT-0007</code>；标签 *Collector/Collimator with Alignment Laser · CLASS 2 WHEN LASER CONNECTED*</td><td><b>CC-121</b> / Jan 2016</td><td>会发红光；<b>出光端 = 直口（无螺纹）</b></td><td>照片 02 / 06</td></tr>
<tr><td>3</td><td><b>转接件</b><br>= 收光镜内部的<b>可滑动光纤耦合器</b>（见 §四）</td><td>—</td><td>—</td><td>一端<b>光滑插入杆</b>、中间六角、另一端<b>空心外螺纹</b>（空心+六角+外螺纹 = 形似 SMA 公头）</td><td>照片 07</td></tr>
<tr><td>4</td><td><b>信号光纤</b>（测量用）</td><td>Andor <code>SR-OPT-8014</code></td><td>—</td><td>100 µm 芯 / NA 0.22 / UV-VIS 优化 / 2 m；<b>SMA ↔ Ø11 mm Andor ferrule</b></td><td>照片 04</td></tr>
<tr><td>5</td><td>另一根光纤（用途待定）</td><td>CeramOptec <code>02068-REV.A</code></td><td>S/N 56861</td><td>待确认（芯径/接头）</td><td>照片 05</td></tr>
<tr><td>6</td><td>光纤跳线 + 铠装套管</td><td>—</td><td>—</td><td>SMA</td><td>照片 03</td></tr>
<tr><td>7</td><td><b>单色仪侧入光纤耦合器</b>（已装）</td><td>待确认是 <code>SR-ASM-8052</code> 还是 <code>SR-ASM-8054</code></td><td>—</td><td>光纤已直插（见照片 01）</td><td>照片 01</td></tr>
<tr><td>8</td><td>单色仪本体</td><td>Shamrock <code>SR-500i-B1-R</code></td><td>SR-2357</td><td>侧入电动狭缝（仅 1 片，10 µm）；出口摆镜侧出</td><td>—</td></tr>
</table>

<div>
{img("02", "照片 02 · 铭牌：ME-OPT-0007 / CC-121 / Jan 2016")}
{img("06", "照片 06 · 圆柱本体（侧面两个小孔）")}
{img("07", "照片 07 · 转接件：光滑杆 + 六角 + 空心外螺纹")}
{img("01", "照片 01 · 单色仪侧入口，光纤已直插耦合板")}
{img("04", "照片 04 · 信号光纤 SR-OPT-8014")}
{img("03", "照片 03 · SMA 跳线与铠装套管")}
</div>

<h2>二、原厂怎么说（图 + 订货号）</h2>

<h3>2.1 收光镜那张表（Mechelle 手册 §2.4，p.24）</h3>
{img("fig78", "手册 p.24：Figure 7 = CC52 收光镜；Figure 8 = Laser Alignment Module 装在收光镜上；规格表 Items Included = 3V adapter", "big")}
<div class="note">
规格：<b>F/2 · 焦距 52 mm · 口径 30 mm · 物距 200 mm~∞ · 200–950 nm · 光纤接口 = Standard SMA · 随附 3V 适配器</b><br>
原文关键句：<i>"An alignment laser is also provided with the CC52… After optimization, the fibre is disconnected from the laser and coupled to the Mechelle input."</i>
—— 对准完成后光纤从激光端断开、改接单色仪输入（即一根跳线两端切换）。<br>
另有一句安全警示（手册 p.8）：<i>"The intended use of this laser product is only when the <b>Laser Module is connected into the CC52</b> Collector/Collimator… The Laser Module by itself and when connected just to the fibre should not be powered."</i>
⇒ <b>激光模块是"插进"收光镜用的</b>；单独通电（或只接光纤）属于禁止用法。
</div>

<h3>2.2 官方样张（★ 拿你的实物对着这张比一比）</h3>
{img("official", "手册 p.13 原厂产品照：Model No ME-OPT-0007 / Serial CC-151 / Jan 2020 —— 和你那件（CC-121 / Jan 2016）同一个标签格式", "big")}
{img("fig7", "手册 Figure 7：CC52 收光镜渲染图（前端圆形光学口 + 底部 SMA FIBER 口）", "big")}
{img("fig8", "手册 Figure 8：所谓「Laser Alignment Module Fitted to the Collector/Collimator」——实拍其实是【黑色电源适配器 + 一个小模块 + 电缆/插头】，看不出任何螺纹配合", "big")}
{img("label009", "ME-OPT-0009（独立激光模块）的激光安全标签：650 nm CW 1.5 mW max / Class 3R", "big")}
<div class="note">
<b>官方样张上能看到的东西（拿你的实物逐项对）</b>：前端圆形口（带环）、<b>金色 SMA 光纤口</b>（带一小段支臂）、
底部滚花锁定螺钮。<br>
⚠️ <b>你说你的收光镜上没有金色 SMA</b> —— 那说明：要么这张样张拍的是<b>两件装配在一起</b>的状态
（金色 SMA 属于激光/耦合那一侧），要么你手上的是<b>不同版本</b>。这一条列进 §四的判据里，拍照即可定。
</div>

<h3>2.3 官方订货号速查（从原厂 PDF 里逐条摘出）</h3>
<table>
<tr><th>侧</th><th>件</th><th>订货号</th><th>说明</th></tr>
<tr><td rowspan="7">Mechelle<br>（收光 / 激光）</td><td><b>收光镜（含对准激光）</b></td><td><code>ME-OPT-0007</code></td><td>UV-NIR 收集/准直镜，F/2 —— <b>你手上这件</b></td></tr>
<tr><td><b>激光对准模块</b></td><td><code>ME-OPT-0009</code></td><td>650 nm；Class 3R；孔径处 5.35 mW typ；可带 50 µm 光纤输出（§7.6）</td></tr>
<tr><td>50 µm UV 增强光纤 1×2 m</td><td><code>ACC-ME-OPT-8004</code></td><td>Mechelle 标准附带的那根</td></tr>
<tr><td>Hg-Ar 标定灯（SMA 接口）</td><td><code>ACC-LK-HGAR-OCE</code></td><td>波长标定用（对照我们的〈波长标定作业单〉）</td></tr>
<tr><td>氘-卤素标定光源</td><td><code>LK-DHRD-OCE-CAL</code></td><td>230–1050 nm 辐射定标</td></tr>
<tr><td>快门单元</td><td><code>ME-SHT-9002</code></td><td>—</td></tr>
<tr><td>狭缝片（7 种）</td><td><code>ME-SLT-10x50</code> 等</td><td>25×25 / 10×50 / 50×25 / 25×50 / 50×50 / 100×50 / 200×50</td></tr>
<tr><td rowspan="8">Shamrock<br>（单色仪侧光纤耦合）</td><td><b>SMA 耦合器（带狭缝路径）</b></td><td><code>SR-ASM-8052</code></td><td><b>我们这台该用的是这个</b>（侧入电动狭缝）</td></tr>
<tr><td>SMA 耦合器（无狭缝路径）</td><td><code>SR-ASM-8054</code></td><td>—</td></tr>
<tr><td>FC / FC-APC 耦合器</td><td><code>SR-ASM-8053</code> / <code>SR-ASM-8055</code></td><td>无狭缝路径</td></tr>
<tr><td>FC / Ferrule 耦合器（带狭缝）</td><td><code>SR-ASM-8056</code> / <code>SR-ASM-8069</code></td><td>—</td></tr>
<tr><td>Ferrule 耦合器（无狭缝）</td><td><code>SR-ASM-8057</code></td><td>—</td></tr>
<tr><td>狭缝盖板 Ø27 mm</td><td><code>SR-ASM-0072</code>（电动/宽缝）<br><code>SR-ASM-0100</code>（手动缝）</td><td><b>接电动狭缝要配 0072</b></td></tr>
<tr><td>SMA-Ferrule 光纤</td><td><code>SR-OPT-80XX</code></td><td>现有 SR-OPT-8014 属这一族</td></tr>
<tr><td>接口升级件</td><td><code>ACC-yy-DIRECT-APT</code>（无狭缝）<br><code>ACC-zz-SLIT-APT</code>（带狭缝）</td><td>yy=SMA/FC/FC-APC/FERRULE；zz=SMA/FC/FERRULE</td></tr>
</table>
{img("coupler", "Shamrock 规格书 p.11：光纤耦合四种路径与订货号（我们走 Step 4C，带狭缝 → SR-ASM-8052）", "big")}

<h2>三、缺口清单（要买的 / 要找的 / 要量的）</h2>
<table>
<tr><th>#</th><th>缺什么</th><th>为什么需要</th><th>怎么定规格</th><th>替代方案</th></tr>
<tr><td><b>0</b></td><td><b>激光「直口 → SMA」转接口</b><br>（最关键的缺件，见 §四）</td><td>没有它，激光的光进不了光纤，也就进不了收光镜</td><td>量激光直口<b>内径 Φ、孔深 L</b>、有无台阶、侧面小孔是否顶丝孔</td><td>① 向代理订（手册 §7.6 的 <i>fibre output attached to ME-OPT-0009</i>）；<br>② 机加工短套筒：外径滑配 + 内孔 M8×0.75</td></tr>
<tr><td>1</td><td><b>光纤侧接头确认</b></td><td>测量光纤要锁到收光镜那颗耦合件的<b>外螺纹（M8×0.75，你已实测确认）</b>上</td><td>对照 `SR-OPT-8014` 的接头端是不是 SMA 公头螺母</td><td>现有 <code>SR-OPT-8014</code> 大概率可直接用</td></tr>
<tr><td>2</td><td><b>对准激光的原配 3V 电源</b></td><td>现在能出红光说明有临时供电；长期用要稳压，亮度漂移会影响对准判断</td><td>看那侧的电源插口/电池仓；手册把 "3V adapter" 列为随附件</td><td>可调直流电源设 3 V（<b>先确认极性与限流</b>）</td></tr>
<tr><td>3</td><td>前端<b>光学口（透镜/保护环）是否完好</b></td><td>前端既是出光口也是收光口，脏了/松了直接掉信号</td><td>目视 + 侧光看有无划伤、镜圈是否松动</td><td>有损伤需问代理换前端组件</td></tr>
<tr><td>4</td><td>单色仪侧<b>耦合器型号确认</b></td><td>决定光纤端用 SMA 还是 ferrule 端</td><td>拆看耦合板上的标识 / 拍照</td><td>—</td></tr>
<tr><td>5</td><td>收光镜的<b>安装支架 / 杆夹</b></td><td>对准时要"移动整个收光镜"，需要可调支架</td><td>看壳体底部安装孔（官方样张里底部有一块滑轨/夹块）</td><td>常规光学支杆 + 夹持件</td></tr>
<tr><td>6</td><td>若确实还有<b>第二件</b>"收光镜"</td><td>身份未知，会影响整张单子</td><td>拍照（正面 + 侧面 + 铭牌）</td><td>—</td></tr>
</table>

<div class="card warn">
<b>找件顺序（最省事）</b>：① 先对着 <b>p.13 官方样张</b>确认你那件上的 SMA 口与锁定螺钮长什么样 →
② 确认光纤能不能锁上去（这一步极可能直接闭环）→ ③ 补原配 3V 电源 → ④ 装支架。
</div>

<h2>四、激光怎么跟收光镜连接 —— 一条链走光纤，激光那侧走插装</h2>
<div class="card bad">
<b>★ 缺的那一件：激光「直口 → SMA」转接口</b>（你从 Figure 8 看出来的）
<p>Fig 8 里那块模块上挂着一个<b>金色接头 + 一根细线（光纤）</b> —— 说明原厂状态是
<b>激光直口处装一个转接口，再接 SMA 光纤</b>。我们手上缺的就是这个转接口。</p>
<table>
<tr><th>来源</th><th>怎么做</th><th>备注</th></tr>
<tr><td><b>① 原厂订（首选）</b></td><td>手册 §7.6 的官方名就叫 <i>"<b>fibre output attached to ME-OPT-0009 laser module</b>"</i> —— 直接按这个名字 + 照片向代理询价</td><td>能保证<b>光纤端面到激光焦点的距离</b>正确，光斑才对</td></tr>
<tr><td>② 自己配 / 机加工</td><td>做一件短套筒：<b>外径 = 激光直口内径</b>（滑配，可用顶丝锁）＋ <b>内孔 M8×0.75 内螺纹（SMA 母）</b>，光纤公头螺母拧上去</td><td>⚠️ 长度/端面位置要照原厂件量，别乱改</td></tr>
</table>
<b>要交给对方（或机加工）的尺寸</b>：激光直口<b>内径 Φ、孔深 L</b>、孔内<b>有无台阶/定位面</b>、
侧面小孔是否为<b>顶丝孔</b>（孔径/牙距）、以及<b>出光端面到焦点的距离</b>（若原厂件在手可量）。
<p>⚠️ 操作注意：<b>先断电</b>；不要用金属杆去顶激光出光面（会刮伤镜面）；试探配合时轻插，别硬怼。</p>
</div>

<div class="card ok">
<b>你 2026-09-23 15:33 实测确认的两条（关键）</b>
<table>
<tr><th>判据</th><th>你的结论</th><th>由此确定的事</th></tr>
<tr><td>① 空心杆杆径 ≈ 收光镜圆环口内径</td><td><b>对</b></td><td>那颗空心杆确实是<b>插进收光镜圆环口的件</b></td></tr>
<tr><td>② 空心杆外螺纹 = M8 × 0.75</td><td><b>对</b></td><td>它就是 <b>SMA 母座</b> ⇒ <b>光纤的公头螺母拧到它上面</b>（照片 03 那两根光纤就是公头）</td></tr>
<tr><td>③ 激光的"直口"</td><td>看不出；<b>不能接 SMA</b></td><td>⇒ 激光侧<b>不走 SMA</b>，激光与收光镜之间<b>不是螺纹/SMA 对接</b></td></tr>
</table>
</div>

<div class="card warn">
<b>于是剩下最可能的一种：激光是"插装 + 锁紧"</b>（没有螺纹）
<p>依据：手册 p.8 写 *"the Laser Module is <b>connected into</b> the CC52"*（接进/装进，不是拧上）；
官方产品照上有<b>底部滚花锁定螺钮</b>；而你那颗小圆筒侧面有<b>若干小孔</b> —— 很可能是<b>顶丝</b>。</p>
<p style="font-family:Consolas,monospace;font-size:12.5px;background:var(--box);border:1px solid var(--line);border-radius:8px;padding:10px 12px;white-space:pre-wrap;">
[收光镜] ◀──推到底── [激光小圆筒]        两件之间：无螺纹、无 SMA
     ▲                        ▲
  ① 前端圆环口            ② 侧面小孔（顶丝？）
  ③ 底部锁定螺钮（松开→前后调焦，拧紧→锁死）</p>
<b>★ 最好的验证办法（一次就能定死）</b>：把两件<b>推到位装起来、通电</b>，
看<b>收光镜前端是否出红光</b>。
出红光 ⇒ 装法就是"推到底 + 锁紧"，这事就结了（这也正是对准激光的用途本身）。
</div>

<div class="card ok">
<b>四条手册证据（说明"光纤换插"这条链 —— 对应你已确认的 ① ②）</b>
<table>
<tr><th>#</th><th>出处</th><th>原文要点</th></tr>
<tr><td>1</td><td>p.8 激光安全警示</td><td><i>"…only when the <b>Laser Module is connected into</b> the CC52 Collector/Collimator"</i> → 激光模块是<b>接进</b>收光镜的</td></tr>
<tr><td>2</td><td>p.24 §2.4</td><td><i>"An alignment laser is also provided with the CC52… <b>After optimization, the fibre is disconnected from the laser and coupled to the Mechelle input</b>."</i> → <b>一根光纤、两端换插</b>：对准时接激光，对准后接单色仪输入</td></tr>
<tr><td>3</td><td>p.59 §7.6</td><td><i>"Specifications for <b>fibre output attached to ME-OPT-0009 laser module</b>"</i>（50 µm 光束直径）→ 激光模块<b>带光纤输出</b></td></tr>
<tr><td>4</td><td>p.15 安全标签说明</td><td><i>"As <b>the fibre can be disconnected from the ME-OPT-0007</b> Collimator/Collector, laser radiation can be emitted from the output"</i> → 光纤接在收光镜上，拆下时纤端会出光</td></tr>
</table>
<b>标签自己也这么说</b>（p.13 黄色标签）：<b>"ME-OPT-0007 Collector/Collimator <u>with</u> Alignment Laser"</b> +
<b>"CLASS 2 LASER PRODUCT <u>WHEN LASER CONNECTED</u>"</b>
⇒ 官方的定义就是<b>收光镜与对准激光是两个件，接上才算激光产品</b> —— 和你的实物观察一致。
</div>

<div class="card">
<b>推定的装配逻辑</b>
<p class="sub">下面这条链讲的是<b>测量光纤那一段</b>（你已确认 ① ②）；<b>激光进入收光镜的方式</b>按上面的"插装 + 锁紧"。</p>
<p style="font-family:Consolas,monospace;font-size:12.5px;background:var(--box);border:1px solid var(--line);border-radius:8px;padding:10px 12px;white-space:pre-wrap;">
【对准态】 激光（小圆筒）──光纤跳线──▶ [收光镜「圆环口」内的耦合件] ──▶ 收光镜内部光路 ──▶ 前端射红光 → 打在被测点
                                          ▲
                        那颗「空心杆 + 六角 + 空心外螺纹」
                        = 手册 §2.4 说的可滑动 fibre coupler
                         （插进圆环口 → 可前后滑调焦 → 锁定螺钮锁死；外螺纹端 = 光纤接口）

【测量态】 同一根光纤从「激光」端拧下 ──▶ 改接到单色仪侧入光纤口</p>
<b>那颗"空心杆"件的角色</b>：它是<b>空心的</b>（光穿过）+ 六角（扳手/调焦）+ 外螺纹（接光纤），
而且能<b>插进收光镜、前后滑动</b> —— 与手册 §2.4 的那句完全对上：
<i>"loosen the locking screw and <b>move the fibre coupler in and out inside CC52</b>"</i>。
⇒ <b>它不是"激光的安装件"，而是收光镜的光纤耦合件。</b>
</div>

<div class="card warn">
<b>本节结论的更正史（留档，避免再被带偏）</b>：
① 起初按手册推断"经 SMA 光纤" → ② 依你实测改成"螺纹机械插装、两件独立" →
③ 又一度误写成"收光镜与激光是同一件"（错：标签写着 <i>WHEN LASER CONNECTED</i>，两者本就分开）→
<b>④ 本版 = 两件独立 + 经光纤连接</b>（证据见上表）。
</div>

<div class="card">
<b>三条现场判据（量/看一眼就能定死）</b>
<table>
<tr><th>判据</th><th>量什么</th><th>结论</th></tr>
<tr><td>①</td><td>空心杆杆径 ↔ 收光镜圆环口内径</td><td>两者接近 ⇒ 那颗杆确实是插进圆环口的耦合件</td></tr>
<tr><td>②</td><td>空心杆的外螺纹是否 <b>M8 × 0.75</b></td><td>是 ⇒ 它就是 <b>SMA</b> 接口，直接配 SMA 光纤</td></tr>
<tr><td>③</td><td>激光"直口"是什么形式</td><td>能插 <b>φ2.5 陶瓷插芯</b>的内孔 / 外圈带螺纹 / 裸口 —— 决定配哪种光纤头</td></tr>
</table>
</div>

<div class="card">
<b>量的时候怎么量最省事</b>：有卡尺最好；没有就把<b>硬币或直尺贴在旁边一起拍</b>，
我按像素估算（页面里会标"估算"）。三个数到手，配件就能定死。
</div>

<h2>五、发给代理的询问模板（可直接复制）</h2>
<pre>主题：Mechelle 收光镜与对准激光（ME-OPT-0007，SN CC-121）配套转接口 / 光纤件询价

您好：

我们实验室使用 Andor Mechelle 平台。我们手上有两件：
- 收光镜（Collector/Collimator，CC52 型）：只有一个"圆形带环"的口；
- 对准激光模块：铭牌 Model No ME-OPT-0007 / Serial No CC-121 / Jan 2016，出光端为光滑直口（无螺纹、接不了 SMA）。
另配 Shamrock SR-500i（SN SR-2357）与 SR430。

现状：激光模块能正常出 650 nm 红光。我们按手册 §2.4 理解为：激光经光纤进入收光镜，
对准完成后再把那根光纤改接到单色仪输入。但从 Figure 8 看，激光出光口上应装有一个转接口
（fibre output）才能接 SMA 光纤 —— 我们缺的正是这一件。

请协助确认（附实物照片）：
1. 【最关键】激光出光口用的「转接口 / fibre output 适配件」：
   名称与订货号？能否单独购买？
   配合尺寸：插入端直径与插入深度、内孔螺纹（是否 M8×0.75）、侧面顶丝规格；
   以及光纤端面到激光出光面的标准距离（会直接影响准焦与光斑）。
   若方便，请附装配示意图或尺寸图。
2. 收光镜内部那颗"可前后滑动的光纤耦合器"（手册 §2.4：move the fibre coupler in and out inside CC52）：
   我们手上有一根空心件（一端光滑插入杆 Ø 约 8 mm、中间六角、另一端空心外螺纹 M8×0.75）。
   请确认它是否就是该耦合器？若是，正确安装位置在哪一端？
3. 测量光纤：手册标准配置为 50 µm UV 增强 1×2 m（ACC-ME-OPT-8004）。
   我们现有 Andor SR-OPT-8014（100 µm / NA 0.22 / UV-VIS / 2 m，SMA ↔ Ø11 mm ferrule），
   请确认两端分别接哪里（收光镜侧 / 激光侧 / 单色仪侧）；若不匹配，请给对应转接件订货号。
4. 手册 §2.4 列为随附件的 "3V adapter"：订货号？若已停产，请给替代电源规格（电压 / 极性 / 插头）。
5. ME-OPT-0009 Laser Alignment Module 目前是否仍在售？报价与交期。
6. 前端光学口（透镜组件 / 保护环）如有损伤，备件订货号是多少？

附件：实物照片 6 张（收光镜铭牌、收光镜侧面、激光小圆筒、空心外螺纹件、单色仪侧入光纤口、光纤两端）。

谢谢！</pre>

<h2>六、出处（可自行复核）</h2>
<table>
<tr><th>结论</th><th>出处</th></tr>
<tr><td>CC52 规格 / Figure 7-8 / 3V adapter / 光纤从激光端断开改接单色仪</td><td><code>设备说明书/Andor_Mechelle_用户指南_含ME-OPT-0007收光镜规格.pdf</code> §2.4（p.24）</td></tr>
<tr><td><b>ME-OPT-0007 官方产品照</b>（Model/Serial/Date 标签、金色 SMA 口、底部锁定螺钮、Class 2 标签）</td><td>同上 p.13「ME-OPT-0007 Collimator/Collector Laser Safety Label」</td></tr>
<tr><td>ME-OPT-0009 激光安全标签（650 nm CW 1.5 mW max / Class 3R）</td><td>同上 p.14</td></tr>
<tr><td>激光模块必须插进收光镜才能通电</td><td>同上 §页 p.8「Special Warnings About Lasers / Use of the Optional CC52」</td></tr>
<tr><td>ME-OPT-0007 与 ME-OPT-0009 的功率/光束规格</td><td>同上 §7.4–7.6（p.59）</td></tr>
<tr><td>Mechelle 可选件订货号（含 ME-OPT-0007）</td><td>同上 §1.5 / §1.5.1（p.19）</td></tr>
<tr><td>光纤型号 SR-OPT-8014（100 µm / NA 0.22 / UV-VIS / 2 m / SMA↔Ø11 mm ferrule）</td><td><code>设备说明书/Andor_光纤规格书_SR-OPT系列.pdf</code></td></tr>
<tr><td>单色仪侧光纤耦合四种路径与订货号</td><td><code>设备说明书/Shamrock_SR-500_规格书.pdf</code> p.11（Step 4B / 4C）</td></tr>
<tr><td>实物照片与接口描述</td><td><code>设备实物照片/</code>（01–07）</td></tr>
</table>

<div class="footer">
本页由图 <code>tools/build_optics_parts_page.py</code> 生成；手册页图由 <code>tools/render_pdf_pages.py</code> 渲染；订货号由 <code>tools/grep_manual_order_codes.py</code> 从原厂 PDF 抽取。<br>
生成时间 2026-09-23。图片已内嵌，可整份转发给代理或同事。
</div>

</div>
</body>
</html>
"""
    OUT.write_text(html, encoding="utf-8")
    print(f"已生成 {OUT}  ({OUT.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
