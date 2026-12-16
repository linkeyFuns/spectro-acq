# tools/ —— 守卫、采集辅助与一次性脚本

> 本目录同时承担三种角色：**自检守卫**（`SELFTEST.bat` 跑的 6 项）、**采集辅助**、
> 以及**一次性产物生成器**。第三种占比最大，是 `AGENTS.md §7` 记的结构债。
> 2026-12-09 整理时未搬动任何脚本（`build_dist.py` 的 `TOOLS_PY` 清单与 `tools\runs\*.bat`
> 的调用路径都是硬编码），用这份清单划清边界。

解释器：守卫类用**系统 64 位 Python 3.13**（带 tkinter）；干跑与打包用 `py32\python.exe`。

---

## 一、打包 · 守卫 · 自检（12 个，进包或构建链）

| 文件 | 跑法 | 作用 |
|---|---|---|
| `scan_dry_run.py` | `py32\python.exe` | ★ 主回归（假仪器；组数以输出的"实际执行"为准，全仓最强守卫） |
| `gui_smoke_test.py` | 系统 3.13 | 界面无头冒烟：布局、状态、文案、曲线 |
| `check_gui_style.py` | 系统 3.13 | 字体 / 颜色 / 文案收口 |
| `check_curve_text.py` | 系统 3.13 | 曲线刻度与表格几何（直接 import 真实 `sp_gui`） |
| `check_pct_format.py` | 系统 3.13 | 中文文案裸 `%` 被当格式符 |
| `log_verify.py` | 系统 3.13 | 日志分级与落盘 |
| `audit_silent_except.py` | 系统 3.13 | 列出生产文件集合中的静默异常分支并分类（只列不改） |
| `check_eol.py` | 两者皆可 | 行尾风格守卫（对照 HEAD，`--fix` 可自动修） |
| `build_dist.py` | `py32\python.exe` | 打发布包；`ROOT_PY` / `PY32_PY` / `TOOLS_PY` 三份清单是唯一口径 |
| `check_dist_drift.py` | `py32\python.exe` | 核对"包里的文件 = 当前源码" |
| `dll_pack.py` | `py32\python.exe` | Andor DLL 打包 / 解包（本机完整包备份用；公开 CI 不使用） |
| `deploy_check.py` | `py32\python.exe` | 装机后自检：版本号 / 关键文件 / 现场数据 |
| `check_version_sync.py` | `py32\python.exe` | 版本三处一致性（VERSION / CHANGELOG / 内部变更史） |

`SELFTEST.bat` 的步骤以脚本自身输出为准（GUI 类用带 tkinter 的 64 位解释器，
后端类用 `py32` 解释器，版本同步用 `check_version_sync`）。
`check_eol` 与 `audit_silent_except` 只在有 git 的开发机上单独跑。

---

## 二、采集辅助与出图（7 个）

`plot_spectrum.py`（出图，`--latest` 取最新谱）、`find_plot_python.py`（找带 matplotlib 的隔离环境）、
`analyze_bins.py`（λ×t 门控分析）、`plot_trigA_flatness.py`、`slit_plan_plot.py`、
`baseline_lines.py`、`do_plot.py`。

`plot_spectrum` / `analyze_bins` / `find_plot_python` 在打包清单里；其余是现场按需。

---

## 三、现场验证与诊断（16 个）

`aux1_test.py`、`trigA_bench.py`（模式 A 可用性四条 + 性能矩阵）、`grating_filter_check.py`、
`filter_sweep_report.py`、`repeat_test.py`、`nrec_verify.py`、`nrec_gap_sweep.py`、
`uv_probe_report.py`、`wlcal_autoupdate.py`、`verify_hg_spectrum.py`、`check_shamrock_api.py`、
`pe_imports.py`（读 PE 导入表，判断缺哪个系统 DLL）、`sys_probe.py`、`sr430_read_diag.py`、
`watch_newfiles.py`、`backup_runtime_data.py`。

### 下游数据导出与校验（2 个，2026-12-14 从旧机补搬）

`export_arspectwin.py` 把一条采集谱导出成 ArSpecTwin `EXP-AR-v1.0.0` 接入包
（6 个角色 CSV + `manifest.yaml` + README，零第三方依赖）；
`check_arspectwin_intake.py` 在本机复刻 ArSpecTwin 的 intake 机器校验，
不依赖 ArSpecTwin 仓库即可预检导出包能否过门禁 —— **需要 PyYAML**，
用 64 位解释器跑（如 `ArSpecTwin\.venv\Scripts\python.exe`），不要用 `py32`。
两个都不进发布包。口径见 `docs/reports/2026-12/ArSpecTwin仪器接口需求与本机真实资料_20261214.md`。

其中 `aux1_test` / `trigA_bench` / `grating_filter_check` / `repeat_test` / `filter_sweep_report` /
`pe_imports` **在 `TOOLS_PY` 打包清单里**（现场要能直接跑）；其余 10 个不进包。

`tools\runs\*.bat` 直接调用的是 `aux1_test` / `trigA_bench` / `grating_filter_check` /
`filter_sweep_report` / `repeat_test` / `nrec_verify` / `uv_probe_report` / `wlcal_autoupdate` /
`baseline_lines` / `do_plot`，**改这十个的签名要同步改预设脚本**。

---

## 四、一次性产物生成器（26 个，只服务于当时的汇报 / 手册 / 迁移）

| 前缀 | 文件 |
|---|---|
| `build_*` | `build_debug_ppt` `build_group_editable` `build_manual_ppt` `build_market_figs` `build_noise_onepager` `build_noise_ppt_20261102` `build_optics_parts_page` `build_pku_com.ps1` |
| `report_*` | `report_group_1031` `report_pku_bodies` |
| `render_*` | `render_mechelle_pages` `render_pdf_pages` |
| `lv_*` | `lv_export_diagram` `lv_traverse`（LabVIEW 块图导出与遍历） |
| `revert_*` | `revert_panel_doc_20260923` `revert_panel_ui_20260923` |
| `scan_*` | `scan_shamrock_callsites` `scan_vi_commands` |
| 私有辅助 | `_img_to_ascii` `_probe_fibre_connector` `_render_connector_figs` |
| 其它 | `extract_mechelle_collector` `grep_manual_order_codes` `split_png` `unify_gui_style` `term_latency_test` |

这些脚本依赖当时的输入文件（`_tmp_merge\` 分块、PPT 模板、截图、`LAB_src\`），
**现在直接重跑多半会失败**。要复用请先看文件头的日期与输入路径。

---

## 五、子目录

| 目录 | 内容 |
|---|---|
| `runs/` | 19 个 `.bat` 预设（18 个实验预设 + 1 个控制台入口），由根目录 `RUN.bat` 编号调用 |
| `testdata/` | 4 份固定测试谱（`al_1nm_10rec` / `coating_0p5nm` / `hg_2nm_100rec` + README），供干跑与出图用例读 |
| `onetime/` | 2 个**仍被 `.bat` 引用**的一次性脚本：`make_ni_junction.py` / `restore_desktop_com.py`（`repair-ni-paths.bat` 调用，不可删）。其余 67 个一次性脚本已归档到 `docs\archive\onetime\` |
