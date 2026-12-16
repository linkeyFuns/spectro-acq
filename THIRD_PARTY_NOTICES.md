# 第三方组件与许可

本仓库自有代码见 `LICENSE`（内部科研软件）。下面是**第三方组件**及其分发边界。

---

## 一、随发布包分发（**不在本仓库内**）

> 下表是 `tools\build_dist.py` 生成的发布包里带的东西。本仓库只提交源码与文档，
> 这些二进制全部被 `.gitignore` 排除，从仓库 clone 下来不会有它们。

| 组件 | 位置 | 版权 / 许可 | 分发边界 |
|---|---|---|---|
| **Python 3.13（内嵌 32 位运行时）** | `py32\`（`python.exe` / `python313.dll` / `*.pyd` / `Lib`…） | Python Software Foundation License（PSF-2.0） | 许可全文在 `py32\LICENSE.txt`，**分发时不要删** |
| **Andor ShamrockCIF DLL** | `dll\ShamrockCIF.dll`、`dll\atshamrock.dll` | © Andor Technology（文件日期 2014-07-16） | 随本软件交付给**同一台仪器的使用者**；**不得单独再分发**、不得用于其他产品 |
| **OpenSSL** | `py32\libssl-3.dll`、`py32\libcrypto-3.dll` | Apache-2.0 | 作为 Python 运行时的组成部分 |
| **SQLite / libffi / libexpat / bz2 / lzma 等** | `py32\` 下同名 `.dll` / `.pyd` | 各自的开源许可（随 Python 官方发行版） | 同上 |
| **Lucide 图标字体**（子集） | `assets\icons\lucide-subset.ttf` | ISC License，© Lucide Contributors（lucide.dev） | 13 个字形，从 `lucide-static` v1.84.0 的 `font/lucide.ttf` 子集化而来；ISC 允许再分发，保留本行声明即可。字体只在进程内私有加载，不装进系统字体目录 |

---

## 二、目标机器预装、**不随包分发**

这些既不是 pip 包，也不是本仓库的文件，必须由目标机器自行安装
（详见 `程序说明.md` §七）：

| 组件 | 用途 | 来源 |
|---|---|---|
| **NI-488.2** | GPIB 通信（`gpib-32.dll`；SR430 在 GPIB0::8） | National Instruments 官网 |
| **FTDI D2XX 驱动** | 单色仪 USB 转串口 | FTDI 官网 |
| **Microsoft Visual C++ 2015-2022 可再发行组件（x86）** | Python 3.13 与厂商 DLL 的运行时依赖 | Microsoft 官网 |
| **Universal CRT** | Win8.1 上常缺；缺了 DLL 加载直接失败 | 见 `程序说明.md` §七 |

> 判据工具：`CHECK_ENV.bat` 逐项体检；`tools\pe_imports.py` 能读某个 DLL 的导入表，
> 直接告诉现场"缺的是哪一个系统 DLL"。

---

## 三、开发期使用（不随包分发）

| 组件 | 用途 |
|---|---|
| numpy / matplotlib | 仅 `tools\plot_spectrum.py` 出图用；采集环境**不装** |
| markdown（Python 包） | 仅用于生成《光谱仪使用手册》的 HTML 版 |
| Git | 版本控制（开发机） |

---

## 四、本仓库自有代码

实验室科研软件。**源码在 GitHub 公开可见，但不是开源软件**：
版权归作者与所在课题组所有，未授予使用、分发或商业利用的许可（见 `LICENSE`）。
仓库本身**不含**任何第三方二进制 —— 内嵌解释器、Andor DLL、厂商手册、
驱动程序均未入库，由使用方自行从原厂渠道获取。

> 判断某次**发布包**分发是否越界，看两条：
> ① 是否含 `dll\`（Andor DLL）—— 含了就只能交同一台仪器的使用方，不得对外公开。
>    公开仓库的 CI 只构建 `--no-dll` 包（2026-12-16，P0-07 决策），
>    含 DLL 的完整包只在本机构建，不上传公开仓库；
> ② `py32\LICENSE.txt` 是否还在 —— 少了就是许可不合规。
