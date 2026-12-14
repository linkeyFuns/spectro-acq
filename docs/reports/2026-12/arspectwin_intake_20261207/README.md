# ArSpecTwin EXP-AR 接入包（ARSPECTWIN-20261207-001）

> 生成：2026-12-07 · 工具 `tools/export_arspectwin.py`
> 来源谱：`spectrum_364.8-365.8nm_step0.02nm_bwth14_trigA_20261120224718.csv`
> 暗底：`暗本底扫描基线.csv`

## 这是什么

一条**汞灯验证谱**（不是等离子体样品谱）的 EXP-AR-v1.0.0 格式包，用来打通
ArSpecTwin 的机器校验链路。不是科学结论，不得作为 Ar 等离子体数据使用。

## 内容

| 文件 | 角色 | 真实性 |
|---|---|---|
| `sample.csv` | sample_spectrum | 真实采集（Hg 365 nm 附近，51 点，窗口 0.335544 s） |
| `dark.csv` | dark_spectrum | 真实暗底按波长插值后 × 窗口（原暗底 1 nm 步长） |
| `wlcal.csv` | wavelength_calibration | 真实扫描点 + 常数不确定度 0.06 nm |
| `ilsf.csv` | ilsf_calibration | 真实 FWHM（365/404/435/546，10 µm 缝），Lorentz 分数**未测** |
| `response.csv` | relative_response_calibration | **占位**：平坦 1.0，不确定度 1.0（完全未知） |
| `mask.csv` | detector_mask | **占位**：单通道 PMT，无像素阵列 |

## 人类复核必须注意（这四项不补齐，不得批准）

1. `relative_response` 是占位，不是实测 → 需要标准灯标定；
2. `detector_mask` 语义不适用（扫描式单色仪 + 单通道 PMT）；
3. `pressure_Pa` = 101325 Pa 是**环境大气压**（Hg 灯在空气中），不是等离子体腔压；
4. `ilsf` 只有 365–546 nm，且 Lorentz 分数填 0.0 是"纯 Gaussian 假设"，不是测量值。

## 接入方法

把本目录整体复制到 ArSpecTwin 仓库内（例如 `data/raw/arspectwin_intake_20261207/`），
然后在 ArSpecTwin 根目录跑其 intake 检查（manifest_path / data_root 都用仓库相对路径）。
不要直接对跨仓库绝对路径调用 —— 它的 `_resolve_repo_relative` 会拒绝。
