# HiPIMS 时间分辨发射光谱采集系统

[![语法与仓库卫生](https://github.com/linkeyFuns/spectro-acq/actions/workflows/syntax.yml/badge.svg)](https://github.com/linkeyFuns/spectro-acq/actions/workflows/syntax.yml)

控制 **Andor Shamrock SR-500i 单色仪 + Stanford SR430 多通道定标器 + Hamamatsu R928 PMT（配 SR-ASZ-0053 高压）**
采集 OES 光谱的软件，用于 HiPIMS 放电的波长扫描谱与单波长时间漂移。

> **仓库**：[linkeyFuns/spectro-acq](https://github.com/linkeyFuns/spectro-acq) ·
> **当前版本**：以 `VERSION` 第一行为准（本文件不写死） ·
> **许可**：源码公开可见，**非开源**，使用与分发受限，详见 [`LICENSE`](LICENSE)

> 面向**现场操作者**的说明在发布包里的 `发布包\SpectroConsole\README.md`
> 与《光谱仪使用手册》（`光谱仪使用手册.html`，v1.2 · 2026-10-31）。本文件面向**维护这套代码的人**。
>
> 现行文档入口：异常排查 → `docs/reference/光谱仪调试说明书_20261031.md`；
> 参数/验收 → `docs/reference/标准配置_光谱测量_20261029.md`；
> 原理 → `光谱仪调试原理_系统方法.md`。**版本以 `VERSION` 第一行为准**（本文件不再重复写版本号）。

---

## 从仓库起步（新机器 / 接手的人先看这节）

仓库**只提交源码与文档**。下面这些东西都**不在仓库里**，必须按目标机自备：

| 缺什么 | 为什么不在库里 | 从哪来 |
|---|---|---|
| 32 位 Python 3.13（`py32\python.exe`、`*.dll`、`Lib\`） | 体积 ~20 MB，且可由官方发布版重建 | Python 官网 32 位嵌入式包，或直接用发布包里的现成副本 |
| `ShamrockCIF.dll` / `atshamrock.dll` | Andor 专有，许可禁止再分发 | SR-500i 随机附带的 Shamrock SDK |
| `Shamrock.chm`（Andor 手册） | 厂商版权物 | 同上 |
| NI-488.2 / FTDI 驱动 | 需按目标机位数安装 | 各官网；离线包在 `drivers\`（不入库） |
| VC++ 2010 SP1 **x86** 运行库 + FTDI D2XX（`ftd2xx.dll`） | 老依赖，VC 2015-2022 包**不含**；少了 `ShamrockCIF.dll` 直接加载失败 | 旧机 `SysWOW64` 拷 `msvcp100.dll` / `msvcr100.dll` / `ftd2xx.dll`，步骤见 `docs/reference/开发机环境配置_20261210.md` |
| 实验数据、暗本底基线、标定 | 是实测产物，不是源码 | 现场测，或从旧机「导出配置」导入 |

```bat
:: 1. 取代码
git clone https://github.com/linkeyFuns/spectro-acq.git

:: 2. 补齐 32 位解释器到 py32\ 后，先做环境体检（不接仪器也能跑大半）
CHECK_ENV.bat

:: 3. 跑全套自检，全绿再上机
SELFTEST.bat

:: 4. 起服务 + 起界面
START_SPECTRO_DAEMON.bat
RUN_SPECTRO_GUI.bat
```

**首次上机前必做**：遮光测一次暗本底基线（扫波长 → `暗本底扫描基线.csv`；固定波长 →
`暗本底基线.json`）。程序**不带现成基线**，没测时会明确提示"本次不扣背景"。

---

## 一分钟上手（开发机）

| 想干什么 | 命令 / 双击 |
|---|---|
| 起界面（最常用） | `RUN_SPECTRO_GUI.bat`（或发布包里的 `START_GUI.bat`） |
| 跑全部自检（**不接仪器**，约 1 分钟） | `SELFTEST.bat` |
| 后端离线干跑（含假仪器；组数看输出的"实际执行"） | `py32\python.exe tools\scan_dry_run.py` |
| 出谱图 | `tools\plot_spectrum.py --latest`（需隔离环境的 numpy/matplotlib） |
| 重新打包 | `py32\python.exe tools\build_dist.py` |
| 核对发布包是否为当前源码 | `py32\python.exe tools\check_dist_drift.py` |

---

## 系统结构

![整体架构](架构图/整体架构图.png)

一张图看完链路：**单色仪 + SR430 + PMT** 分别走 USB 与 GPIB，PMT 高压经 AUX2，
界面（64 位）与采集（32 位）是两个进程、走本机 socket。
图源在 `架构图/`：`整体架构图.svg` 是矢量版，`gen_*.py` 可重跑生成。

---

## 为什么是"两个 Python"

这不是历史包袱，是**硬件决定的**：

| 角色 | 解释器 | 原因 |
|---|---|---|
| 图形界面 `sp_gui.py` | 64 位 Python 3.13（**目标机自装**，须带 tkinter） | 界面 + 绘图 |
| 后端采集 `py32\*.py` | **32 位** Python 3.13.1（随包内嵌，`py32\`） | 厂商 DLL（`ShamrockCIF.dll` / `gpib-32.dll`）只有 32 位版本 |

两者通过**本机 socket**通信（默认端口 47653；后端可用 `--port` 改）：**上行是 UTF-8 文本命令行，下行是逐行 JSON 事件**（字段定义见 `docs/contract/事件协议约定.md`）。
所以：**两侧解释器不同，不要互相 import**；64 位侧没有 numpy/matplotlib/pandas（也不许装）。

---

## 目录速查

```
sp_gui.py            图形界面（tkinter；渲染逻辑在 sp_uistate.py）
sp_style.py          界面样式唯一来源（字号 5 档 / 颜色常量）—— sp_gui 里禁裸颜色与字号
sp_optics.py         人工登记项（SDK 读不到的，如出口手动狭缝的螺旋刻度原值）
sp_std.py            标准配置 + SR430 档位表（bin 宽）的唯一来源
sp_config.py         配置打包/解包（导出导入光学条件 + 两份暗本底基线；不含 tkinter,可离线测)
sp_log.py            统一日志落盘（32/64 位共用）—— 写 <根>\日志\<tag>_YYYYMMDD.log，保留 180 天
RUN.bat              所有 RUN_*.bat 的统一入口（按编号选；ASCII + CRLF）
RUN_SPECTRO_GUI.bat  开发机起界面（保留的 3 个高频脚本之一）
SELFTEST.bat         开发机一键自检
VERSION              版本号（第一行机读；正文变更史 2026-12-09 移入 docs\archive\内部变更史.md）
README.md            本文件（维护者视角）
CHANGELOG.md         人读版变更史（改 VERSION 必须同步追加；内部细节写 docs\archive\内部变更史.md）
CONTRIBUTING.md      改代码前必读：架构约束 / 自检清单 / 18 条铁律 / 行尾纪律
THIRD_PARTY_NOTICES.md  第三方组件与再分发边界（Andor DLL / NI-488.2 / 内嵌 Python）
py32\                32 位后端：sp_worker.py(核心) / sp_bins.py / spectro_daemon.py / sp_paths.py ...
tools\               测试与工具：scan_dry_run.py(主回归，组数看实际输出) / gui_smoke_test.py /
                     check_gui_style.py / log_verify.py / check_curve_text.py /
                     build_dist.py / check_dist_drift.py / plot_spectrum.py /
                     audit_silent_except.py(静默异常审计) / check_eol.py(行尾守卫，见下)
tools\runs\          18 个实验预设脚本（波长扫描/暗本底/等离子体/硬件验证），由 RUN.bat 调用；
                     也可直接双击（内部已按"仓库根"定位 py32\ 与 tools\）
tools\onetime\       仍被 `.bat` 引用的 2 个一次性脚本（make_ni_junction.py /
                     restore_desktop_com.py，被 repair-ni-paths.bat 调用，不可删）。
                     其余 67 个一次性脚本已归档到 docs\archive\onetime\
docs\contract\       长期有效的仪器事实与设计约束（含 版本更新与回滚流程 / 工程化取舍与豁免清单）
docs\reference\      现行参考（选型 / 方案 / 标准配置 / 配件清单 / 调试说明书）
docs\reports\        一次性现场产出，按月分目录（2026-09 / 2026-10 / 2026-11）
docs\archive\        已完成的过程产物与过期方案（留痕，不删）
光谱仪使用手册.*      使用手册（.html 为交付版，内嵌 SVG 图）
_tmp_merge\          手册的**源分块**（改手册改这里，再跑 assemble.py 生成成品）
发布包\SpectroConsole\  可交付包（build_dist.py 生成，不入 git）
日志\                诊断日志输出目录（sp_log.py 管理，程序自动建，保留 180 天，不入 git）
现场验证_SR430快照\    测量数据输出目录（程序自动建）—— **只放数据，不放日志**
_归档\               打包留档的压缩包（不入 git）
```

---

## 改代码前后必须知道的四件事

> 完整的改代码规矩（架构约束 / 18 条铁律 / 测试纪律 / 提交方式）见 `CONTRIBUTING.md`。
> 这里只放最容易被忽略的四条。

1. **改 `py32\sp_worker.py` 之后必须重启常驻服务**（STOP → START），
   否则跑的还是旧代码。启动时会打印 sp_worker.py 的 mtime，用来核对。
2. **改完跑自检**：`SELFTEST.bat`。它包含样式收口检查、GUI 无头冒烟、
   日志分级、曲线几何回归、后端干跑、发布包完整性 —— 全绿才算没改坏（步数与组数以脚本输出为准）。
   曲线相关改动单独跑 `tools\check_curve_text.py`（纯计算，秒级；它**直接 import
   真实 sp_gui 的几何常量**，不是另抄一份公式再自证）。
3. **测试不许碰真实数据**：自测的 `sp_worker.BASE` 已整体沙箱到临时目录，
   末尾会断言真实 BASE 下的暗本底基线文件一个字节没动。新写用例请遵守这条。
4. **用脚本批量改代码时，别把行尾符改掉**。本仓库行尾风格是历史形成、**不统一**的：
   `.bat` / `py32\spectro_console.py` / `tools\build_dist.py` 是 **CRLF**，其余是 **LF**。
   脚本若以 `newline='\n'`（或二进制解码后按 LF）写回，被改文件会**整份**翻成 LF ——
   不影响运行，但 `git diff` 会把 700 行的文件报成"改了 1400 行"，真实改动被淹没。
   改完跑 `py32\python.exe tools\check_eol.py` 核对（逐文件对比 HEAD 的行尾风格）。

---

## 日志在哪 / 怎么清

- 诊断日志统一落在 **`<根>\日志\`**，按天分文件：`daemon_YYYYMMDD.log`（后端）、
  `gui_YYYYMMDD.log`（界面）。实现是 `sp_log.py`，程序启动时自动清理 **180 天**前的
  旧日志（判据是**文件名里的日期**，不是文件时间 —— 现场整目录拷贝会把时间全刷成拷贝时间）。
- **日志与测量数据分目录**：`现场验证_SR430快照\` 只放测量数据，想清空间时整目录放心清。
- 另有 `操作日志.md`（业务流水："几点几分测了什么、结果如何"，给人看的），
  与上面的诊断日志是**两件事**，不参与自动清理。

---

## 数据与基线（容易踩的坑）

- 每个 CSV **头部自带完整元数据**（波长、狭缝、光栅、高压、门宽、累加次数…），
  单看文件就能追溯当时怎么设的。
- **暗本底基线是实测数据，不随包分发**。首次使用前必须各测一次：
  扫波长 → `暗本底扫描基线.csv`；固定波长 → `暗本底基线.json`。
  机制上没测也不会静默按 0 处理（会明确提示"本次不扣背景"，有用例守着）。
- 出口手动狭缝**没有固定换算**（无电机/编码器），所以界面只登记旋钮刻度原值，
  **禁止显示 µm 换算**。跨次比较必须同刻度。`check_dist_drift.py` 会盯着这条。
- **配置导出/导入**（「维护与说明」→「维护」）：把 `光学条件.json` +
  `暗本底基线.json` + `暗本底扫描基线.csv` 打包成一个 JSON。
  重装系统 / 换工控机 / 换目录前导出一次，就不必遮光重测十几分钟。
  导入是白名单机制（只认这三个文件名），并会先把现有文件备份成 `.bak`。
  逻辑在 `sp_config.py`（不依赖 tkinter，所以能离线自测，见用例 28）。

---

## 分段扫描（多峰精扫）

「波长扫描」页把「扫描方式」切到**分段**，可在一趟采集里连续精扫多个峰：
段表每行填 起始/终止/步长/nrec（nrec 留空 = 用上面的全局值），最多 16 段。

- 段**固定按波长升序**执行；段间**不允许重叠**，空隙是未测量区间（曲线/导出
  在空隙处断开，不会画一条假直线）。
- BWTH / 暗本底 / 光栅策略 / 触发仍全局一份；某段要更高信噪比就单独调该段 nrec。
- 文件名写 `segsN`（各段步长不同，不写单一 step）；段定义以 CSV 头 `# segs=` 为准，
  续扫要求段定义完全一致。
- 光栅「按波长自动换」可叠加：分界在段内会插重叠点；落在段间空隙则不插，
  并在日志里明确提示缺少归一化基准。

---

## 存全 bin（3D 矩阵）

「波长扫描」页勾上**「存全 bin（3D）」**后，除常规 `spectrum_*.csv`（每点一行汇总）外，
再写一份 `spectrum_*_bins.csv`：**每个波长一行、1025 列**（波长 + 1024 个时间切片的计数）——
就是老 LabVIEW 的「保存原始3D数据.vi」那种 波长×时间 矩阵。

文件头写明时间轴口径：`bin#k 的时刻 = k × T_BIN`（并写出本次档位的 T_BIN 实值）。
**注意**：相对零点由硬件触发决定，模式 B（内部触发）没有绝对零点，
这份数据可以拿来做相对时间比较，**不能据此下寿命结论**。

默认关闭（300 点约 3 MB，比汇总 CSV 大两个量级）。

---

## 版本与交付

- 版本号写在 `VERSION` 第一行（**本文件不抄具体号码，避免与 `VERSION` 走散**）。加功能 +次版本，修 bug +修订，
  现场验证通过转正式时去掉 `-rcN`。**改这个号必须同步 `CHANGELOG.md`**（使用者视角）与 `docs\archive\内部变更史.md`（重构细节与踩坑）；`py32\python.exe tools\check_version_sync.py` 会核对三处最新版本标题。
- 打包时 `tools\build_dist.py` 会把**版本号 + git 提交 + 构建时间 + 每个 .py 的 SHA256**
  写进包内 `BUILD_INFO.txt` / `MANIFEST.sha256`。
- 交付前跑 `py32\python.exe tools\check_dist_drift.py`：
  在开发机比「包内文件 + 当前源码」，在包内比「包内文件 vs 自己的清单」。
  **这不是形式主义** —— 2026-09 打的包曾漂移 8 天、还在对外显示已判定错误的物理量。
- 现场更新 / 回滚的步骤见 `docs\contract\版本更新与回滚流程.md`
  （**先导出配置 → 停服务 → 旧目录整个改名留档 → 替换 → 自检 → 导入配置 → 空跑**）。

### 在 GitHub 上构建发布包

推 `v*` tag 或手动触发「构建发布包」workflow（`.github/workflows/release.yml`），
在 Windows runner 上产出两个包：

| 产物 | 含 `dll\` | 去向 | 谁能拿到 |
|---|---|---|---|
| `SpectroConsole-nodll.zip` | 否 | 公开 Release 资产 | 任何人 |
| `SpectroConsole-full.zip` | 是 | Actions artifact | 仅协作者登录后（匿名不可下载） |

**为什么必须分成两种**：Andor 的 `ShamrockCIF.dll` / `atshamrock.dll` 许可禁止再分发，
公开渠道不能带。公开包里的 `dll\README.txt` 写明了从 Shamrock SDK 补齐的办法。

构建时仓库里缺的三样，由 CI 现补：

| 缺什么 | 补法 |
|---|---|
| `py32\` 32 位解释器 | 下载 python.org 的 3.13.1 embeddable（PSF 许可允许再分发） |
| `图示\` 28 张 SVG | 跑 `_tmp_merge/assemble.py`（`figures.py` 是纯字符串 SVG，零依赖） |
| `dll\` 两个 DLL | 4 段 Secret（`ANDOR_DLL_1..4`）拼接后用 `tools\dll_pack.py unpack` |

换 DLL 或换了机器要重设 Secret：

```bat
:: 本机：读 LAB_work 里的两个 DLL，lzma+base64 后切成 4 段
py32\python.exe tools\dll_pack.py pack --out dll.b64

:: 逐段写入仓库 Secret（脚本会把命令打印出来）
gh secret set ANDOR_DLL_1 < dll.b64.part1
gh secret set ANDOR_DLL_2 < dll.b64.part2
gh secret set ANDOR_DLL_3 < dll.b64.part3
gh secret set ANDOR_DLL_4 < dll.b64.part4
```

分 4 段的原因：Secret 单条上限 48 KB，而 Windows 环境变量单项上限 32767 字符，
每段取 30000。`dll.b64*` 是 DLL 的 base64，**设完 Secret 立刻删掉**，不要留在工作区。

---

## 许可与免责

- **源码公开可见，但不是开源软件。** 本仓库未采用开源许可证，未授予使用、修改、
  分发或商业利用的许可；允许在线阅读、下载与学术引用（需注明出处）。
  完整条款见 [`LICENSE`](LICENSE)。
- **第三方组件不在本仓库内**：内嵌 Python 解释器、Andor DLL、GPIB/FTDI 驱动、
  厂商手册均已 `.gitignore` 排除。若另行分发含这些内容的**发布包**，
  必须随包保留 `py32\LICENSE.txt`，且不得违反 Andor 的"不得再分发"条款。
  逐项边界见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
- **无担保。** 本程序直接控制高压电源与光电倍增管。使用者须自行确认硬件处于安全
  状态后操作；因误操作导致的设备损坏不在作者责任范围内。
