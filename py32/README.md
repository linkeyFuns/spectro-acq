# py32/ —— 32 位后端与现场诊断脚本

> 本目录同时是**运行时目录**和**现场工具的堆放处**（`AGENTS.md §7` 已记为结构债）。
> 2026-12-09 整理时未搬动任何一个脚本：它们要在 32 位解释器下就地运行，
> 移走会破坏 `sys.path` 与同目录 import。这里用一份清单划清边界。

解释器：`py32\python.exe`（Python 3.13.1 **32 位**，仓库不收录，需自备，见 README「从仓库起步」）。

---

## 一、运行时（14 个，进发布包，勿改路径）

`tools/build_dist.py` 的 `PY32_PY` 清单是硬编码的唯一口径。新增运行时模块**必须**同步该清单，
否则发布包会静静少一个文件（守卫：`build_dist.check_manifest()` + `scan_dry_run` 用例 36）。

| 文件 | 职责 |
|---|---|
| `sp_worker.py` | 采集核心：扫描 / 时间分辨 / 高压 / 光栅 / 暗本底（10.7k 行） |
| `spectro_daemon.py` | 常驻服务：本机 socket 47653，一行命令 / 一行 JSON 事件 |
| `spectro_console.py` | 菜单式控制台（替代 GUI 的现场入口） |
| `sp_client.py` | 客户端：所有 `tools\runs\*.bat` 都通过它发命令 |
| `sp_paths.py` | 路径与输出命名唯一来源 |
| `sp_lock.py` | 单实例锁与 PID 管理 |
| `sp_bins.py` | 1024-bin 读数唯一实现 |
| `sp_peaks.py` | 判峰唯一实现 |
| `sp_wavelength_cal.py` | 波长标定表加载与应用 |
| `scan_guard.py` | 扫描前硬件预检与安全边界 |
| `sp_daemon_stop.py` | 停服务（顺带高压归零） |
| `sp_check.py` | 装机后自检（不碰仪器） |
| `sham_probe.py` | 单色仪探针（`sp_worker` 子进程调用） |
| `ftdi_kick.py` | USB 假死时踢 FTDI（`sp_worker` 子进程调用） |

---

## 二、被根目录 `.bat` 调用的现场脚本（2 个，不进包）

| 文件 | 调用者 |
|---|---|
| `sr430_unstick.py` | `UNSTICK_SR430.bat`（SR430 卡死时解卡） |
| `sr430_snapshot_diff.py` | `tools\runs\` 的 SR430 快照预设 |

发布包不含这两个：包里走 `START_SERVICE.bat` 路线，解卡由界面按钮驱动 `sp_worker` 内部逻辑。

---

## 三、现场诊断（34 个，不入包，就地运行）

按用途粗分。这些脚本**没有**调用者：都是现场按需手动跑，跑完看输出。

| 分组 | 文件 |
|---|---|
| 链路与驱动 | `diag_sr430_link.py` `diag_bina_read.py` `diag_pid_modules.py` `diag_windows.py` `probe_trigger_link.py` `launch_probe.py` |
| SR430 专项 | `sr430_darkcount.py` `sr430_fastscan_probe.py` `sr430_golden_selftest.py` `sr430_hv_sweep.py` `sr430_panel.py` `sr430_readonly.py` `sr430_selftest.py` `sr430_threshold_scan.py` `sr430_trigger_rate_test.py` `sr430_verify.py` |
| 光学与机械 | `slit_open.py` `slit_cal_run.py` `flipper_home.py` `probe_flipper1.py` `stage4_optics.py` `test_shamrock.py` |
| 现场联合调试 | `field_session.py` `field_test_phase3.py` `field_test_phase3b.py` `instrument_survey.py` `full_check.py` `golden_9funcs.py` `spec_extra.py` `snapshot.py` |
| 离线与回归 | `offline_smoke.py` `analyze_dark.py` `test_paths_naming.py` `remote_cal_scan.py` |

**新增诊断脚本的规矩**：文件名前缀用 `diag_` / `probe_` / `field_` / `sr430_`，写清"什么时候跑、看什么"，
且**不要**被 `sp_worker` / `spectro_daemon` import（否则要进打包清单，性质就变了）。
