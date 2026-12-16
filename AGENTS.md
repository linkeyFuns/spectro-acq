# AGENTS.md — 本仓库的工程约束（给代码 Agent）

> 这是 `软件设计_Agent工程约束_完整版.md` 的项目裁剪版。通用原则仍以原文为准；
> 本文件只写"在这个仓库里必须知道的事"。**需求与技术形式由真实问题决定**，
> 不为未证实的未来需求引入框架、服务或抽象层。

## 1. 这是一个什么工程

- 光谱采集系统：64 位 Tkinter 界面（`sp_gui.py`）+ 32 位常驻服务（`py32/spectro_daemon.py`），
  经本机 TCP（sp_proto.HOST:PORT）通信：**上行命令是 UTF-8 文本行，下行事件是逐行 JSON**。
- 两进程是**硬约束**：Shamrock SDK 只有 32 位，界面必须 64 位跑 Tk。不要合并。
- 运行时零第三方依赖（标准库 + 随包分发的 32 位解释器）。**不要新增 pip 依赖**。
- 仪器：Shamrock SR-500 单色仪 + SR430 光子计数器 + PMT。硬件动作有安全边界。

## 2. 动手前先读

| 文件 | 看什么 |
|---|---|
| `程序说明.md` §二/§四/§九 | 为什么两进程、模块职责、17 条压缩铁律 |
| `docs/contract/事件协议约定.md` | 跨进程事件的字段、版本规则、issue 的 code/severity |
| `CONTRIBUTING.md` | 完整 18 条铁律 + 测试纪律 + 行尾符约定 |
| `docs/contract/*.md` | 仪器占用、界面文字、采集模式、配置导入等硬约定 |
| `CHANGELOG.md` / `VERSION` / `docs/archive/内部变更史.md` | 最近改了什么。`VERSION` 只放首行版本号；使用者能感知的写 `CHANGELOG.md`；重构细节与踩坑写内部变更史。**三处同步由 `tools/check_version_sync.py` 守卫** |

## 3. 模块地图（新增代码先找归属）

**64 位侧**
- `sp_gui.py` 界面与流程编排（很大；方法数不写死，改前先定位到页/区）
- `sp_uistate.py` 显示口径纯函数（事实 → 文本/颜色/可用态，**不 import tkinter**）
- `sp_uitext.py` 说明文字唯一来源（tier L1/L2/L3 + life；新增文案先登记，
  页面只引 ID，`App._tip()` 承载 L3）
- `sp_curve.py` 曲线几何；`sp_style.py` 字号/颜色常量；`sp_optics.py` 光学条件与原子写
- `sp_icons.py` 界面图标唯一来源（Lucide 字体子集 + 私有加载 + 降级）。
  **必须"先 import、后建 Tk"**（Tk 的字体族枚举有缓存，反过来会静默降级成纯文字）；
  新增图标要同时重跑子集化，否则字体里没有字形、界面显示空白。见该文件头注释。

**根目录：GUI 主程序 + 两侧共用模块**
- 共用的准入规则（权威定义）：**纯标准库、无 tkinter、无厂商 SDK、无第三方依赖**，且确实被 GUI 与 py32 两侧 import。
- 当前共用清单：`sp_optics.py` 光学条件、`sp_proto.py` 通道/协议版本、`sp_std.py` **标准配置唯一来源**、
  `sp_stats.py` **时序统计唯一实现**、`sp_baseline.py` **基线解析唯一实现**、`sp_log.py` 诊断日志、
  `wl_cal.py` 波长标定、`sp_curve.py` 曲线几何、`sp_config.py` 配置打包/解包。
- 新增共用模块必须同步进 `tools/build_dist.py:ROOT_PY`；仅 GUI 用的 `sp_style/sp_icons/sp_uitext/sp_uistate`
  也在根目录，但**不算共用**。清单以本节与 `build_dist.py` 一致为准，不在别处再列一份。

**32 位侧**（含不碰 SDK 的纯逻辑；GUI 不 import）
- `sp_paths.py` 路径唯一来源；`sp_bins.py` 1024-bin 读数唯一实现；`sp_peaks.py` 判峰唯一实现；
  `sp_lock.py` 会话锁；`sp_hv.py` 高压写入唯一安全入口
- `py32/sp_worker.py` 仪器 I/O + 采集流程（很大；方法数不写死，`do_scan` 约 1000 行）
- `py32/spectro_daemon.py` 常驻服务；`py32/sp_client.py` 单命令客户端
- `py32/sp_check.py` / `full_check.py` 只读体检；`py32/spectro_console.py` 命令行控制台

## 4. 硬性规则（违反会静默错数据）

1. **同一规则不许有第二份实现**。已有唯一实现：读数 `sp_bins` / 判峰 `sp_peaks` /
   统计 `sp_stats` / 标准值 `sp_std` / 基线 `sp_baseline` / 日志 `sp_log` / 路径 `sp_paths` / 通道 `sp_proto`。
   要改这些口径，只改源头，调用方跟着 import。
2. **采集时序只有一份实现**。上膛/门控/收尾基元在 `_acq_prepare / _acq_arm /
   _acq_pulse / _acq_tail / _acq_readback`；`read_once()`（监测/单次）与
   `read_records()`（扫描）只保留"等待窗 / 记录条数 / 重试与诊断"的策略差异。
   改触发/门控/收尾只改基元，别再写第二份（2026-11-05 的 72/559 丢点就是
   两套实现只改了一套）。
3. **不碰真实数据**。测试必须沙箱到临时目录；`scan_dry_run` 末尾会断言真实 BASE
   的基线文件一个字节没动。不覆盖原始实验数据；确需覆盖时先 `.bak`。
4. **不写死标准值/端口/路径**。DCLV 等从 `sp_std` 取，端口从 `sp_proto` 取，
   路径从 `sp_paths` 取；禁止新增 `C:\Users\...` 绝对路径。
5. **不改行尾符**。本仓库行尾不统一（部分 `.py`/`.bat` 是 CRLF，其余 LF）。
   批量改代码先读 `CONTRIBUTING.md` §四，改完跑 `tools\check_eol.py`。
6. **长任务**：贴 `@long_task`（不要手工置 `task_running`）；逐点发 `{'t':'tick'}`；
   扫描循环必须有上界；"会连续采集"的任务必须过 `_instr_busy` 统一门禁（三条收尾路径都复位）。
7. **高压**：写高压前先过上限校验；断开不自动归零；退出/关窗不得在任务进行中归零。
8. **新增长命令**：同时进 `sp_client.LONG_CMDS` 与 `spectro_daemon.DEDUPE_VERBS`。
9. **新运行时模块**：同步 `tools/build_dist.py` 的三份拷贝清单，否则发布包会静静少文件。
10. **改 `VERSION` 第一行必须同步 `CHANGELOG.md` 与 `docs/archive/内部变更史.md`**；三处不同步由 `tools/check_version_sync.py` 报警（已进 SELFTEST 与 CI）。

## 5. 改完必跑（不能跑要说明范围）

```bat
:: 一键自检（解释器由脚本自己的发现机制决定：
::   SPECTRO_PY → runtime_python.txt → 常见安装路径 → where python，并验证带 tkinter）
SELFTEST.bat

:: 单项 GUI 检查：先用上面的机制选一个带 tkinter 的 64 位解释器（下文记为 %PY%）
"%PY%" tools\gui_smoke_test.py
"%PY%" tools\check_gui_style.py

:: 32 位后端（不连仪器也能跑）
py32\python.exe tools\scan_dry_run.py
py32\python.exe tools\check_dist_drift.py

:: 改过任何 Shamrock* 调用 / argtypes 时（拿官方头文件对账 ctypes 签名）
py32\python.exe tools\check_shamrock_api.py
```

改 `sp_worker.py` 后**必须重启常驻服务**才生效；没有真机时，至少跑
`py_compile` + 32 位解释器导入 + 桩测试，并在交付里写清"未上机验证"。

## 6. 交付方式

- 只改与任务相关的文件；不借小需求做全仓重构。
- 报告要区分：**阻塞性错误 / 有证据的维护风险 / 可选风格**；不要把个人偏好说成必须整改。
- 写清：改了什么、为什么、改了哪些文件/接口、跑了什么验证、哪些没验证、怎么回退。
- 未执行的测试不得写成"已通过"。

## 7. 已知结构债（改到相关代码时顺手处理，不要专门重构）

| 债 | 现状 | 触发条件 |
|---|---|---|
| 两个大文件 | `sp_gui.py` 10.7k 行 / `sp_worker.py` 10.7k 行 | 只在"同一规则复制"或"改动牵动多处"时按变化原因拆 |
| `py32/` 混放 | 32 位运行时 + 生产代码 + 诊断脚本 | 调整打包结构时再拆 runtime/src |
| 事件错误码只部分结构化 | `issue.code` / `issue.severity` 可选（**新告警必带**，老事件尚未迁移）；GUI 仍用文案关键词兜底判严重级 | 新增跨版本字段时优先带 `code`/`severity`，不要一次改完老事件 |

## 8. 明确不要做

- 不拆微服务/容器：两进程已由 32/64 位与 USB 生命周期决定。
- 不引入 Web 框架/ORM/依赖注入容器/消息队列。
- 不按行数把 `sp_worker`/`sp_gui` 切碎；先有重复或变化证据再动。
- 不全面补类型标注；只在公共边界（`sp_std`/`sp_stats`/`sp_peaks`/协议事件）补。
- 不在没有用户明确指令时扫描/改硬件（只读状态查询也先说明）。
