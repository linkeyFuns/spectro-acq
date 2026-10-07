# -*- coding: utf-8 -*-
"""把《光谱仪使用手册》做成**单文件 HTML**（图内联，浏览器打开即用，可直接打印成 PDF）。

为什么还需要 HTML 版
--------------------
md 里的图是 `![...](图示/x.svg)` 这种外部引用：
  - Typora / Obsidian / GitHub 能显示；
  - **VS Code 的 Markdown 预览不渲染 SVG**（安全策略），会变成破图。
而且工程人员更常见的诉求是"打开就能看 / 打印出来贴在仪器旁"。

所以这份 HTML：
  - 把 6 张 SVG **内联**进去 ⇒ 单文件，拷到哪都能看，不怕图丢了
  - 带目录（点一下跳过去）
  - 打印样式专门调过：不分页断表格、SVG 按页宽缩放

用法：
    <隔离环境python> _tmp_merge/build_html.py
    隔离环境：C:/Users/15418/.workbuddy/binaries/python/envs/default/Scripts/python.exe
    （需要 markdown 库；只装在隔离环境里，不碰全局 Python）
"""
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, '_tmp_merge'))
import figures  # noqa: E402

MD = os.path.join(BASE, '光谱仪使用手册.md')
FIG_DIR = os.path.join(BASE, '图示')
OUT = os.path.join(BASE, '光谱仪使用手册.html')

CSS = """
:root{--fg:#2C2C2A;--muted:#5F5E5A;--line:#E3E1DA;--bg:#FFFFFF;--soft:#F7F6F2;
      --accent:#185FA5;--warn:#A32D2D;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
     font-family:ui-sans-serif,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
     font-size:15px;line-height:1.75;}
.wrap{max-width:920px;margin:0 auto;padding:32px 24px 96px;}
h1{font-size:26px;font-weight:600;margin:8px 0 4px;line-height:1.35;}
h2{font-size:21px;font-weight:600;margin:34px 0 12px;padding-top:10px;
   border-top:2px solid var(--line);}
h3{font-size:17px;font-weight:600;margin:26px 0 10px;}
h4{font-size:15px;font-weight:600;margin:20px 0 8px;color:var(--muted);}
p{margin:10px 0;}
a{color:var(--accent);text-decoration:none;}
a:hover{text-decoration:underline;}
hr{border:0;border-top:1px solid var(--line);margin:26px 0;}
table{border-collapse:collapse;width:100%;margin:14px 0;font-size:14px;}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top;}
th{background:var(--soft);font-weight:600;}
tbody tr:nth-child(even){background:#FCFBF8;}
code{background:var(--soft);padding:1px 5px;border-radius:4px;font-size:13px;
     font-family:ui-monospace,Consolas,"Courier New",monospace;}
pre{background:var(--soft);border:1px solid var(--line);border-radius:8px;
    padding:12px 14px;overflow-x:auto;line-height:1.6;}
pre code{background:none;padding:0;font-size:13px;}
blockquote{margin:14px 0;padding:10px 16px;background:var(--soft);
           border-left:4px solid var(--accent);border-radius:0 8px 8px 0;color:var(--muted);}
blockquote p{margin:4px 0;}
img,svg{max-width:100%;height:auto;}
figure{margin:18px 0;padding:14px;background:#FCFBF8;border:1px solid var(--line);
       border-radius:10px;text-align:center;}
figcaption{font-size:13px;color:var(--muted);margin-top:8px;}
ul,ol{padding-left:24px;}
li{margin:5px 0;}
.toc{background:var(--soft);border:1px solid var(--line);border-radius:10px;
     padding:16px 20px;margin:20px 0 8px;}
.toc h2{margin:0 0 8px;font-size:16px;border:0;padding:0;}
.toc ul{list-style:none;padding-left:0;margin:0;}
.toc ul ul{padding-left:18px;}
.toc li{margin:3px 0;font-size:14px;}
.toc a{color:var(--accent);}
.meta{color:var(--muted);font-size:13px;margin-bottom:6px;}
@media print{
  body{font-size:11.5pt;}
  .wrap{max-width:none;padding:0;}
  h2{page-break-after:avoid;}
  table,figure,pre{page-break-inside:avoid;}
  .toc{page-break-after:always;}
  a{color:#000;text-decoration:none;}
}
"""


def md_to_html(md_text, conv=None):
    """把 markdown 转成 HTML；传入 conv 时可复用实例，顺便拿到目录（conv.toc）。"""
    import markdown
    if conv is not None:
        return conv.convert(md_text)
    return markdown.markdown(
        md_text, extensions=EXT, extension_configs=EXT_CFG,
    )


def make_converter():
    import markdown
    return markdown.Markdown(extensions=EXT, extension_configs=EXT_CFG)


EXT = ['tables', 'fenced_code', 'toc', 'attr_list', 'sane_lists']
EXT_CFG = {'toc': {'toc_depth': '2-3', 'anchorlink': False}}


def inline_figures(md_text):
    """把 ![说明](图示/x.svg) 换成内联 SVG（包在 <figure> 里带图注）。"""
    def repl(m):
        caption, key = m.group(1), m.group(2)
        path = os.path.join(FIG_DIR, '%s.svg' % key)
        if not os.path.isfile(path):
            print('  [warn] 缺图：%s' % path)
            return m.group(0)
        with io.open(path, encoding='utf-8') as f:
            svg = f.read().strip()
        svg = re.sub(r'\s*<title>.*?</title>\s*', '', svg, count=1, flags=re.S)
        return '<figure>\n%s\n<figcaption>%s</figcaption>\n</figure>' % (svg, caption)

    return re.sub(r'!\[([^\]]*)\]\(图示/([a-z]+)\.svg\)', repl, md_text)


def main():
    if not os.path.isfile(MD):
        print('[FAIL] 缺 %s —— 先跑 assemble.py' % MD)
        return 1
    with io.open(MD, encoding='utf-8') as f:
        md_text = f.read()

    md_text = inline_figures(md_text)

    # 用 Markdown 实例而不是模块级 markdown.markdown —— 只有实例才留着 .toc（目录）
    conv = make_converter()
    body = conv.convert(md_text)
    toc_html = conv.toc

    html = u"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>光谱仪使用手册</title>
<style>%s</style>
</head>
<body>
<div class="wrap">
<div class="toc">
<h2>目录</h2>
%s
</div>
%s
</div>
</body>
</html>
""" % (CSS, toc_html, body)

    with io.open(OUT, 'w', encoding='utf-8') as f:
        f.write(html)

    n_fig = body.count('<figure>')
    print('完成：%s' % OUT)
    print('  %.1f KB ／ 内联插图 %d 张 ／ 目录条目 %d'
          % (os.path.getsize(OUT) / 1024.0, n_fig, toc_html.count('<li>')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
