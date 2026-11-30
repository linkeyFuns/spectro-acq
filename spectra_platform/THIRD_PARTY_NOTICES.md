# 第三方组件与许可

本平台自身代码的许可见 `LICENSE`。以下组件按各自许可随包分发或作为运行时依赖。

## 随包分发（源码形态）

### lucide（图标）

- 组件：`lucide-static` v1.75.0，只使用其中的 SVG 几何路径
- 文件：`spectra_ui/static/icons.js`（内联为 JS 字符串，页面不引用任何外部资源）
- 许可：ISC
- 版权：Copyright (c) 2022, Lucide Contributors
- 说明：图标为 24×24 线性描边图形；本项目只改了 `stroke-width` 等呈现属性，
  未修改路径数据。

ISC 许可全文：

```
ISC License

Copyright (c) 2022, Lucide Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```

## 运行时依赖（`wheelhouse/` 内，离线安装）

版本以 `requirements.lock.txt` 为准。许可类型如下，"以各项目仓库为准"：

| 组件 | 许可 |
| --- | --- |
| numpy | BSD-3-Clause |
| scipy | BSD-3-Clause |
| matplotlib | PSF-based（matplotlib license，BSD 兼容） |
| openpyxl | MIT |
| et-xmlfile | MIT |
| pillow | HPND |
| contourpy | BSD-3-Clause |
| cycler | BSD-3-Clause |
| fonttools | MIT |
| kiwisolver | BSD-3-Clause |
| packaging | Apache-2.0 或 BSD-2-Clause（双许可） |
| pyparsing | MIT |
| python-dateutil | Apache-2.0 或 BSD-3-Clause（双许可） |
| tzdata | Apache-2.0 |

## 字体

界面使用系统字体（`system-ui` / 微软雅黑），不随包分发任何字体文件。
出图字体由 `plot_styles/` 指定，默认使用系统可用的 Arial 等字体，
同样不随包分发。
