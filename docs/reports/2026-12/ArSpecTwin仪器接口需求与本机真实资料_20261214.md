# ArSpecTwin 仪器接口需求 × 本机真实仪器资料核查

> 核查时间：2026-12-14 13:25 (GMT+8)
> 对照仓库：`github.com/linkeyFuns/ArSpecTwin`（main 分支，本次在线读取源码与配置）
> 本机对象：Shamrock SR-500i-B1-R（SR-2357）+ SR430（SN 01108）+ Hamamatsu R928 + SR-ASZ-0053
> 方法：在线读取 ArSpecTwin 源码/配置 + 核对本仓实测记录、导出 CSV 与已生成接入包；**未连机、未改任何参数**
> 结论口径：**"可交"= 已有真实数据经格式映射即可；"部分"= 有数据但覆盖不足或需换算；"缺"= 本机无该物理量或未标定；"不适用"= 原理不同，语义无法直接映射。**
> 与 12-07 报告的关系：本篇是升级版，补上此前遗漏的 **SR430 原始计数对比接口**与**检测器电子学快照接口**，并修正暗底覆盖范围。

---

## 0. 结论摘要

1. **ArSpecTwin 有三套独立的仪器相关接口，不是一套。** 12-07 报告只覆盖了第一套（EXP-AR 实验接入）。本次新确认第二套 **SR430 原始计数对比接口**和第三套 **检测器电子学快照 + 编译策略**。三者用途、门禁、数据形状都不同，不能混谈。
2. **ArSpecTwin 不是采集软件，是数据消费与数字孪生软件。** 源码 `instrument/acquisition.py::validate_scan_request` 对任何非 `synthetic_test_only` 的真实扫描直接抛 `scan_real_hardware_not_authorized`——即**本软件不授权真实硬件采集**。仪器侧仍由本仓 `sp_gui.py` + `py32/spectro_daemon.py` 负责；ArSpecTwin 只消费已落盘的导出文件。
3. **最关键的发现：接口 B 的 CSV 格式几乎是照着本仓导出写的。** `src/arspectwin/experiment/sr430.py` 要求的 9 列 `wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,peak_bin_idx,nrec,elapsed_s,cps_sigma` 与本机扫描 CSV 表头**逐字一致**；注释头字段 `T_BIN=/window=/nbins=/bg_mode=/grating_req=/ok=/fail=/skip=/aborted=/terminated=` 也与本仓完全一致。这条通道的适配成本远低于 EXP-AR。
4. **但接口 B 有两道当前就会踩的门禁**：`saturated=` 或 `qc_flags=` 注释只要出现，预测生成即拒绝；本机 11-20 那份 364.8–365.8 nm 谱带 `qc_flags=`（8 个点），会被判需人工复核。另有"单段、固定光栅"约束，`segs=`/`gr_switch=` 注释一律拒绝。
5. **所有仪器 YAML 都是模拟假设**（`simulation_assumption_only: true`），仓库 README 明确写"不要把其电子学与响应值复制进实验快照"。本机响应平坦 1.0 占位**只能用于打通链路，不能用于强度定量**。
6. **本机真价值在 HiPIMS 时间分辨，而 ArSpecTwin 当前不接这个。** `V06B_HIPIMS_TRANSIENT_PRESTUDY.zh.md` 明确：现行 SR430 模型只描述稳态、线性计数区，拒绝超线性域、不建模死时间/堆积/触发抖动。真实时间分辨波形属 V0.7+ 目标契约，**尚未实现**。
7. **五项硬缺口未变**：相对响应 R(λ)、压力记录、真实 Ar 谱与 G2 长波锚点、级次滤光片登记、电子学溯源证书。其中压力 `pressure_Pa` 是 EXP-AR 的机器校验硬门槛。

---

## 1. ArSpecTwin 的接口分层

### 1.1 定位：消费接口，不是硬件控制接口

| 层 | 源码位置 | 性质 | 与本机的关系 |
|---|---|---|---|
| 实验接入 | `backend/experiment_interface.py`、`src/arspectwin/experiment/intake.py` | 离线数据校验，产出 `ready_for_human_review` | 需把本机导出转成 6+1 角色文件 |
| SR430 对比 | `src/arspectwin/experiment/sr430.py`、`instrument/sr430.py`、`sr430_forward.py` | 离线读 CSV + 源绑定预测 + 残差对比 | **直接读本机 CSV**，无需改格式 |
| 电子学快照 | `configs/instruments/README.md`、`arspec instrument validate-electronics` | 校准证书溯源 + 编译策略 | 本机缺可直接引用的证书字段 |
| 仪器配置模板 | `configs/instruments/*.yaml` | 模拟假设，`simulation_assumption_only: true` | 只作参数占位，不可当标定 |

`validate_scan_request()` 的真实硬件判据值得逐字记录：

- `spec.synthetic_test_only == True` → 放行（仅软件回放）；
- 否则若缺 `ScanCalibrationIdentity`（monochromator / PMT / counter ID + 校准文件 SHA）→ `scan_calibration_missing`；
- 即便提供了 identity → 仍抛 `scan_real_hardware_not_authorized`（"this software-only release does not authorize real hardware acquisition"）。

**结论**：不存在"ArSpecTwin 控制 SR430"的接口。所谓"仪器接口"全部是**数据导入后的分析与可追溯性接口**。

### 1.2 接口 A：EXP-AR-v1.0.0 真实实验接入

依据 `configs/experiments/README.md` 与 `src/arspectwin/schemas.py` 复核，与 12-07 报告一致：

**角色与必需列**（`StrictModel`：`extra="forbid"`, `frozen=True`）：

| 角色 | 必需列 | 单位 | 额外约束 |
|---|---|---|---|
| `sample_spectrum` | `pixel_index` 或 `wavelength_m` + `counts` | dimensionless / m / count | counts ≥0；轴严格递增 |
| `dark_spectrum` | 同上 | 同上 | 同曝光、同探测器设置 |
| `wavelength_calibration` | `pixel_index, wavelength_m, wavelength_standard_uncertainty_m` | dimensionless / m / m | 非负整数严格递增；λ>0 严格递增 |
| `ilsf_calibration` | `wavelength_m, ilsf_fwhm_m, ilsf_lorentz_fraction` | m / m / dimensionless | FWHM>0；Lorentz 分数 ∈[0,1] |
| `relative_response_calibration` | `wavelength_m, relative_response, relative_standard_uncertainty` | m / dimensionless / dimensionless | 均 ≥0，波长严格递增 |
| `detector_mask` | `pixel_index, saturated, bad_pixel, cosmic_ray` | 全 dimensionless | 仅 0/1 |

**CSV 机器校验**：表头与 manifest `columns` 完全一致（含顺序）；无空行/空单元格；所有值可转 float 且有限；SHA-256 必须为 `sha256:<64 小写 hex>`。

**manifest 硬门槛**：`experiment_protocol_id: EXP-AR-v1.0.0`；`acquired_at` **带时区**；`pressure_Pa > 0`；`exposure_s > 0`；`dataset_role ∈ {development, validation, blind_test}`；`license_status ∈ {reviewed, restricted, unknown}`；`wavelength_medium ∈ {air, vacuum}`。

**人类复核门禁**：机器校验最高只到 `ready_for_human_review`；四项 checks（line_selection / calibration_provenance / experimental_conditions / data_rights）全为 true 且有人签署才可能 `approved`。

**预处理策略**（`generic_oes_preprocessing_interface_v0.1.0.yaml`）：`dark_subtraction_enabled: true`；`dark_match_requirement: same_exposure_and_detector_settings`；`negative_corrected_counts_policy: retain`（负计数保留不裁剪）；`uncertainty_mode: unavailable`——**加权反演仍不可用**，直到提供经复核的 `CountVarianceProvider`。

**标定采集请求**（`generic_oes_calibration_acquisition_request_v0.1.0.yaml`）：`review_status: pending_external_acquisition`；`required_roles` 五项 = wavelength / ilsf / relative_response / dark / detector_mask。它绑定的是模拟假设文件 SHA，**本身不含任何标定值**，生成后仍是 blocked。

### 1.3 接口 B：SR430 原始计数对比（对口本机）

这是本次核查的核心发现。`src/arspectwin/experiment/sr430.py` 的 `load_sr430_wavelength_scan()` 定义了完整读取契约。

**CSV 列（9 列，顺序固定）**：
```
wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,peak_bin_idx,nrec,elapsed_s,cps_sigma
```
与本仓 `现场验证_SR430快照/spectrum_*.csv` 表头**完全一致**。

**注释头要求**：

| 字段 | 来源注释行 | 本机样例值 | 校验规则 |
|---|---|---|---|
| `T_BIN` | `T_BIN=0.00032768s ...` | 0.00032768 s | 必须恰好一行；有限正值 |
| `nbins` | 同上 | 1024 | 正整数；`T_BIN × nbins == window` |
| `window` | 同上 | 0.335544 s | `%.6g` 舍入容差内匹配 |
| `bg_mode` | 同上 | `none` | 字符串，透传 |
| `grating_req` | 同上 | `当前` | 仅允许 `1` / `2` / `当前` |
| `grating` | `波长扫描（光谱）... grating=1 ...` | 1 | 仅允许 1/2；与 `grating_req` 非"当前"时须一致 |
| footer | `ok=51 fail=0 skip=0 ... aborted=0 terminated=0` | 全 0 | fail/skip/aborted/terminated 必须为 0；`ok == 数据行数` |

**显式拒绝项**：
- 出现 `segs=` 或 `gr_switch=` → "comparison requires a single segment and a fixed grating"；
- 出现 `saturated=` → `saturation_reported=True`，预测生成拒绝；
- 出现 `qc_flags=` → `qc_flags_reported=True`，**预测生成拒绝**（"requires review of saturation or quality flags"）；
- 波长 setpoint 非严格递增 → 拒绝。

**逐点换算**：`live_time_s = nrec × bin_count × bin_width_s`；再校验 `cps ≈ total_counts / live_time_s`（容差含 `%.6g` 半单位舍入 + 0.05 cps）。这一条会**直接验证本仓 cps 与 total_counts 的一致性**，是本接口最强的自洽检查。

**对比输出**：`compare_sr430_raw_counts()` 产出 `SR430Comparison`，含 `expected_counts`、`predicted_minus_observed_counts`、`observed_poisson_sigma_counts = sqrt(total_counts)`、`scientific_review: not_evaluated`、`count_basis: raw_total_including_dark`。它不做拟合、不做插值，只做逐点哈希绑定的残差对照。

**预测侧所需源绑定**（`SR430ReplaySources`，8 个 role，全部 `sha256:<hex>` 且路径必须在 bundle 内）：
`model_input` / `acquisition_configuration` / `wavelength` / `line_shape` / `spectral_response` / `count_chain` / `dark` / `calibration_review`。
`calibration_review` 的 `review_status` 必须为 `synthetic_test_only`，且 `approved_fixture_hashes` 必须逐一绑定其余 7 项的 SHA。

**物理参数面**（`instrument/sr430.py::SR430SyntheticCalibration`）：

| 参数 | 单位/约束 | 本机可对应项 | 现状 |
|---|---|---|---|
| `grating` | 1 或 2 | G1/G2 | 可交 |
| `entrance_slit_m` | >0 | 10 µm = 1e-5 m | 可交 |
| `exit_slit_m` | >0 | **仅刻度 10，无 µm** | 缺 |
| `counting_settings_id` | 非空字符串 | BWTH14 / nrec1 / DCLV−10mV | 可交 |
| `response_axis` + `quantum_efficiency` | λ(m) 轴，QE ∈[0,1]，至少 2 点 | **R928 厂家曲线，未实测** | 部分 |
| `collection_etendue_m2_sr` | >0 | 光纤/收光镜几何，未登记 | 缺 |
| `monochromator_passband_m` | >0 | 由狭缝 + 实测 FWHM 可估 | 部分 |
| `monochromator_transmission` | ∈[0,1] | 未标定 | 缺 |
| `wavelength_offset_m` | 有限值 | 12-07 复核残余 −0.035…−0.052 nm | 可交（需声明不确定度） |
| `dark_rate_counts_s` | ≥0 | 合并基线均值 483.5 cps（系统暗底） | 可交（口径需注明） |
| `maximum_linear_rate_counts_s` | >0 | 单 bin 32767；峰形推算约 3.2 Mcps 触顶 | 部分 |

**硬门禁**：`total_rates > maximum_linear_rate_counts_s` 直接抛错——模型**不建模死时间**，超线性域一律拒绝。本机 546 nm 峰 3.2 Mcps、10 min 内最亮 1.45 Mcps，做对比前必须先声明线性上限并降光。

### 1.4 接口 C：检测器电子学快照与编译策略

`configs/instruments/README.md` 要求：只有在保存了确切的校准/证书/导出源文件后才能建这个 YAML，**每个数值必须来自该源或有单独记录的推导，仓库不提供任何默认值**。

快照字段：`snapshot_id`、`review_status`、`reviewer`、`reviewed_at`、`source_name`、`source_version`、`access_date`、`source_sha256`、`license_status`、`applicability_statement`、`conversion_counts_m2_sr_per_joule`、`conversion_relative_standard_uncertainty`、`dark_rate_counts_s`、`read_noise_std_counts`、`full_well_counts`、`adc_bits`、`nonlinearity_curvature`。

验证命令：`arspec instrument validate-electronics <snapshot.yaml> <source-file>`。
编译策略：`electronics_snapshot_sha256`、`pixel_edge_method: center_midpoint_linear_endpoint`、`require_scientific_approval: true`（设 false 仍记 `approved_for_scientific_use: false`）。

**对本机的适配判断**：这是为阵列探测器 + ADC 设计的字段集。本机是单通道 PMT + 多道定标器：
- `full_well_counts`（满阱）、`adc_bits`：**无对应物理概念**（PMT 无满阱；SR430 是 16 位计数寄存器，单 bin 上限 32767）；
- `read_noise_std_counts`：SR430 为光子计数，无读出噪声，最接近的是单 bin 泊松散粒噪声；
- `conversion_counts_m2_sr_per_joule`：需绝对辐亮度 + 几何（收光立体角）标定，本机从未做；
- `nonlinearity_curvature`：本机有死时间/堆积迹象但未标定。

**结论**：接口 C 目前**无法形成合规快照**。这不是格式问题，是缺溯源证书与几何标定。

### 1.5 模拟仪器配置（不可当标定）

`configs/instruments/generic_silicon_oes_v1.yaml` 与 20 余份变体（4096/8192 px、ILSF 0.09–0.25 nm、满阱 10000–12000 counts、读出噪声 10–30 counts、650–950 nm 等）全部标 `simulation_assumption_only: true`。基准模板关键值：`pixel_count: 2048`、`200–1100 nm`、`ilsf_fwhm_nm: [0.5,0.5,0.5]`、`relative_response: [1.0,1.0]`、`exposure_s: 0.1`、`conversion: 1e8`、`dark_rate: 0.1 cps`、`read_noise: 3 counts`、`full_well: 65535`、`adc_bits: 16`。

其中 `generic_silicon_oes_650_950nm_8192px_v0.1.0.yaml` 覆盖了 650–950 nm，但 README 明确其"只改了探测器波长边界，ILSF/响应/电子学仍是既有模拟假设"。**本机 700–900 nm 若有数据，不得引用此模板的响应或 ILSF 值。**

---

## 2. 本机真实仪器资料（已核实）

### 2.1 硬件链路

| 部件 | 型号 / 编号 | 关键实读 |
|---|---|---|
| 单色仪 | Shamrock SR-500i-B1-R / SR-2357 | Czerny-Turner 500 mm（EEPROM 0.4965 m）、F/6.5；两块 1200 l/mm 光栅（G1 闪 300 nm / G2 闪 850 nm）；机械 0–1414 nm |
| 入射狭缝 | 电动 10 µm（范围 10–2500 µm） | 出口狭缝为手动螺杆，**仅刻度 10，SDK 读不到 µm** |
| 滤光片轮 | 6 位，当前第 1 位 | **6 片实际镜片未登记**；600 nm 以上未确认级次滤光片 |
| 探测器 | Hamamatsu R928 @ ACC-SR-ASM-0047（No.18001） | 185–900 nm，峰值 400 nm；9 级；最大阳极 1250 V |
| 高压 | SR-ASZ-0053，0~−1500 V | 本机 −1000 V（Local 面板人工登记）；AUX2 × 138.1 = HV，软件上限 AUX2 9.05 V ≈ 1250 V |
| 定标器 | SR430 / SN 01108，固件 ver111 | GPIB0::8::INSTR；1024 bins；单 bin 上限 32767；DCLV 标准 −10 mV；TRLV 标准 −0.2 V |

**安全铁律摘要**（详见 `MEMORY.md`）：本机触发为模式 B（AUX1）下降沿；AUX1/AUX2 严禁互换；Local 下停程序/停 daemon 都不撤销真实高压；写高压前必须过上限校验。

### 2.2 实测性能（报数一律用实测，不用厂标）

| 指标 | 厂标 | 本机实测 | 证据 |
|---|---|---|---|
| 分辨率 FWHM | ≤0.05 nm | **0.131–0.145 nm**（10 µm 入缝，Hg 四线） | `可用性检查_546nm_20261105.md` |
| 波长精度 G1 | 0.04 nm | 12-01 版修正后残余 −0.035…−0.052 nm；对外标准不确定度取 **0.06 nm** | `波长标定复核_20261207.md` |
| 波长重复性 | ±0.05 nm | 强线 <0.02 nm，弱线 <0.1 nm；12-07 复核确认 0.04–0.06 nm 变化 = 归位重复性，非长期漂移 | 同上 |
| 单点耗时 | — | 1.1–2.0 s/点（nrec=1）；固定开销 1.07 s | `A档补齐_S4真机验收报告_20261111.md` |
| 时间分辨 | 5 ns/bin | 硬件 5 ns，**可信门控窗 ≥100 µs**（单 bin var/mean 1.48–2.23） | S4 报告 §4.1 |
| 系统时间精度 | 2 ns | **本机未实测** | — |
| 最大计数率 | 100 MHz | 546 nm 单读 785–787 kcps；峰形推算约 3.2 Mcps 触顶；实际动态范围约 4 个量级 | 546 nm 报告 |
| 暗计数 | — | 缝全关 <1 cps；DCLV −10 mV 系统暗底 0.45–0.52 kcps | 546 nm 报告 |
| 强度不确定度 | — | σ = cps/√N（N=total_counts，泊松）；CSV 带 `cps_sigma` | `sp_bins` / `sp_peaks` |

**波长口径修正（本次复核结论）**：`sp_wavelength_cal.py` 的 `Rig.set_wl()` 直发标称波长，`py32/sp_worker.py` 的 `_set_wl()` 下发 `标称 + 修正量`。两条路径测得的差值 0.147/0.161/0.160 nm 与旧修正量一致，所以**不是算法差异，也不是 0.27 nm 漂移**，而是是否应用修正表的差别。本次不改 `波长标定.json`。

### 2.3 数据与标定资产

| 资产 | 现状 | 对接口的用途 |
|---|---|---|
| 波长扫描谱 `spectrum_*.csv` | 9 列，与接口 B 完全同构；最新验证谱 364.8–365.8 nm / 51 点 / 0.02 nm | 接口 A `sample_spectrum` + 接口 B 观测 |
| `meta.json` | spectro-meta/1：hv/grating/filter/flipper2/slit/bwth/dclv/trig_mode/hv_mode/wlcal_sha/baseline_sha | manifest 的 condition / 溯源字段，**可自动生成** |
| 暗本底合并基线 | `暗本底扫描基线.csv`，**701 点 / 200–900 nm / 均值 483.5 cps**；200–700 段 2026-11-04（487.5），700–900 段 2026-12-07（473.6）；合并头故意不写 `grating` | 接口 A `dark_spectrum` + 接口 B `dark_rate_counts_s` |
| 波长标定 | `波长标定.json`（2026-12-01 15:19），按光栅分段 Δ 修正；G1 四锚点，G2 仅 577/579/706 | 接口 A `wavelength_calibration` |
| ILSF | 365 / 404 / 435 / 546 实测 FWHM 0.137–0.141 nm；Lorentz 分数未拟合（填 0 = 纯 Gaussian 假设） | 接口 A `ilsf_calibration` |
| 相对响应 | **无**，接入包里是平坦 1.0 占位（不确定度 1.0） | 接口 A 硬缺口 / 接口 B 未标定 |
| 1024-bin 矩阵、时序、`discscan`、`monitor`、507 个状态 JSON、实时事件流 | 有，但 ArSpecTwin 当前无对应角色 | 需扩展才能用 |
| ArSpecTwin 接入包 | `docs/reports/2026-12/arspectwin_intake_20261207/`，6 角色 CSV + manifest + SHA，本地等价校验 8/8 | 已打通 `ready_for_human_review` 链路 |

### 2.4 12-07 至今新增的实测结论

1. **汞灯性质判定**：RK-HG 呈低压汞灯特征——线间背景 450–550 cps 与暗底 487 cps 一致，四线 FWHM 与仪器函数一致；灯线宽可忽略，可作波长/ILSF 近似源。但气压未知，Lorentz 分数只能当上限估计。253.65 nm 因 RLD=1.59（自吸收）排除。
2. **G2 长波锚点探测失败**：RK-HG 在 738–826 nm 没有身份可确认的 Ar I 线；763.5 偏 −0.185 nm 且 FWHM 0.195 nm（宽于仪器函数），811.5 偏 −0.398 nm 且双峰，826.5 偏 −0.308 nm 且 SNR 1.26。**不得用这些峰改标定表**；G2 长波不确定度对外写 **0.4 nm**。
3. **700–900 nm 暗底补齐并合并**：201 点，均值 473.6 cps，平直度合格（6 段均值比 1.1×），用时 414 s。合并时 700 nm 处取 G2 新值，两段差约 13 cps（2.7%）。备份在 `暗本底扫描基线.csv.bak` 与 `.bak_20261207_g1_200_700`。
4. **物理不可达**：912.30 nm 超 R928 的 900 nm 截止；900–950 nm 暗底无物理意义。M1 的 12 条 Ar 线只能做 11 条。

---

## 3. 接口需求—本机资料对照

### 3.1 接口 B（SR430 原始计数）——最贴近，但有门禁

| 接口需求 | 本机现状 | 判定 | 说明 |
|---|---|---|---|
| 9 列 CSV 表头 | 逐字一致 | **可交** | 无需改导出器 |
| `T_BIN/nbins/window/bg_mode/grating_req` 注释 | 逐字一致（本机 `grating_req=当前`） | **可交** | 单段固定光栅时通过 |
| `ok/fail/skip/aborted/terminated` footer | 全 0，`ok == 行数` | **可交** | 需扫描完整结束 |
| `cps == total_counts/(nrec×bins×T_BIN)` | 导出器按此口径生成 | **可交** | 接口会反向校验，是自洽性保证 |
| `saturation_reported` / `qc_flags_reported` | 11-20 验证谱带 `qc_flags=`（8 点） | **阻塞** | 该谱无法用于预测生成；需换无 QC 标记的谱或走人工复核 |
| 波长 setpoint 严格递增 | 逐点扫描，天然递增 | **可交** | 续扫重复点需先去重 |
| grating 1/2 | G1/G2 均有实扫 | **可交** | 跨段扫描因 `segs=` 被拒，必须单光栅 |
| 8 项源绑定 + `synthetic_test_only` review | 本机无 bundle 结构 | **缺** | 需按接口生成并逐个算 SHA |
| `quantum_efficiency` / `collection_etendue` / `monochromator_transmission` | 未标定 | **缺** | 接口 B 的核心物理缺口 |
| `maximum_linear_rate_counts_s` | 有推算上限但无标定 | 部分 | 546 nm 峰已接近，需先降光 |
| `entrance_slit_m` / `exit_slit_m` | 入口 10 µm 可交，**出口仅刻度** | 部分 | 出口缝必须给出 µm 或声明假设 |
| 时间分辨 HiPIMS 波形 | 有 1024-bin 数据 | **不适用（当前）** | 稳态模型不接；V0.7+ 契约未实现 |

### 3.2 接口 A（EXP-AR）——12-07 已打通链路，卡在人类复核

| 接口需求 | 本机现状 | 判定 |
|---|---|---|
| `sample_spectrum` | 扫描 CSV → `wavelength_m = nm×1e-9`，`counts = total_counts` | 可交（已生成） |
| `dark_spectrum` | 701 点合并基线 → 按窗口换算 counts | 可交（已生成） |
| `wavelength_calibration` | 扫描点序号 → pixel_index，设定波长 → λ，不确定度 6e-11 m（G1） | 部分（G2 长波仅 0.4 nm） |
| `ilsf_calibration` | 365/404/435/546 四点 FWHM；Lorentz 填 0 | 部分（覆盖不足） |
| `relative_response_calibration` | 平坦 1.0 占位 | **缺（占位）** |
| `detector_mask` | 单通道 PMT，无像素 | 不适用（已交全 0 占位 + flag） |
| `pressure_Pa` | 11-20 验证谱填 101325（大气压，非腔压） | **缺（语义不对）** |
| `exposure_s` | 单点窗 0.335544 s；整谱逐点串行 | 可交但需声明 `sequential_scan` |
| `acquired_at` 带时区 | 已补 `+08:00` | 可交 |
| `license_status` | 已填 restricted | 可交 |

**接入包当前状态**：本地等价校验 8/8 通过，产出 `ready_for_human_review`；尚未在 ArSpecTwin 本体跑 `inspect_intake`。四项人类复核 check 均未完成。

### 3.3 接口 C（电子学快照）——目前无法形成合规快照

| 快照字段 | 本机可用值 | 判定 |
|---|---|---|
| `source_name` / `source_version` / `source_sha256` / `access_date` | 无证书文件 | 缺 |
| `conversion_counts_m2_sr_per_joule` | 未标定 | 缺 |
| `conversion_relative_standard_uncertainty` | 未标定 | 缺 |
| `dark_rate_counts_s` | 有系统暗底 483.5 cps（含电子学+杂散光），非纯 PMT 暗计数 | 部分（口径不同） |
| `read_noise_std_counts` | 光子计数无读出噪声 | 不适用 |
| `full_well_counts` / `adc_bits` | PMT 无满阱；SR430 单 bin 上限 32767 | 不适用 |
| `nonlinearity_curvature` | 有堆积迹象，未标定 | 缺 |

---

## 4. 缺口与补齐路径

### 4.1 阻塞性错误（不补则无法被评审采纳）

| # | 缺口 | 影响哪套接口 | 补齐方法 | 判别力/成本 |
|---|---|---|---|---|
| 1 | `relative_response_calibration` 无实测 | A + B | 已知辐照度的标准灯走同一光路扫 200–900 nm，扣暗底，600 nm 以上加长波通 | 不可替代；半天 + 标准灯 |
| 2 | `pressure_Pa` 无腔压记录 | A（机器校验硬门槛） | 真空计接入或每次实验人工登记并写入 meta | 必需；无传感器则人工 |
| 3 | 真实 Ar 谱 + G2 长波锚点 | A + B | 一次 HiPIMS/Ar 放电同时拿：真实谱、750/763/811/826 锚点、700–900 ILSF、腔压 | 最高；需开等离子体 |
| 4 | `quantum_efficiency` / `collection_etendue` / 单色仪透射 | B | 绝对响应 + 收光几何标定，或按证书记录推导 | 高；需几何测量 |
| 5 | `qc_flags=` 标记谱无法进接口 B | B | 选无 QC 标记的扫描，或对现有谱走人工复核并记录理由 | 中；数据筛选 |
| 6 | 电子学快照无溯源证书 | C | 取得 PMT/高压/计数器证书或做独立标定并写推导 | 高；文档工作为主 |

### 4.2 有证据的维护风险

| # | 风险 | 证据 | 处置 |
|---|---|---|---|
| 7 | 暗底固定名"每次 darkscan 覆盖" | 12-07 合并后文件头注明；下次只跑 700–900 会丢 200–700 | 每次先备份再合并，或直接跑全段 `darkscan:200,900,1` |
| 8 | 600 nm 以上未确认级次滤光片 | 6 位镜片未登记；实测 763/811/826 峰位偏 0.19–0.40 nm 且线形异常 | 现场确认镜片 + 长波定量前做二阶分离 |
| 9 | 出口缝无 µm 值 | SDK 读不到，只有刻度 10 | 人工标定刻度→µm 映射，或在接口里声明假设 |
| 10 | daemon 47653/47654 监听失败（WinError 10048，系统无占用进程） | 12-07 实测；GUI 连不上后端，需直连 Worker 绕过 | 排查安全软件拦截 listen，或换冷门端口 |
| 11 | 相对响应占位 1.0 可能被误当实测 | `response.csv` 与模拟模板 `relative_response: [1.0,1.0]` 数值相同 | 在 manifest `quality_flags` 显式写 `relative_response_placeholder` |

### 4.3 可选（不阻塞第一版）

| # | 项 | 说明 |
|---|---|---|
| 12 | 全波段 ILSF / Voigt 拟合 Lorentz 分数 | 现 4 点纯 Gaussian 假设；Ar 源在 700–900 补线后一起拟合 |
| 13 | 线性度/死时间标定 | ND 滤光片逐级衰减，拟合 cps 响应；>1 Mcps 定量前提 |
| 14 | ArSpecTwin 本体真校验 | 把包复制进其仓库跑 `inspect_intake`，确认 schema 校验也过 |
| 15 | 时间分辨 2 ns 实测 | 与本仓 100 µs 可信窗口径冲突；需脉冲边沿对比法澄清 |
| 16 | 912.30 nm 覆盖 | 需换 InGaAs/扩展红 PMT 或 CCD，属硬件升级 |

---

## 5. 边界与不确定声明

1. **本报告是源码级核查，未运行 ArSpecTwin 本体**。所有接口判断来自在线读取的源码与配置文本；未在本机安装其 `.venv`、未跑 `arspec instrument validate-electronics`、未跑 `inspect_intake`。12-07 的 8/8 是**本地等价校验**，不是 ArSpecTwin 的正式校验结果。
2. **ArSpecTwin 分支持续更新**，本次读取的是 2026-12-14 的 main；接口字段若后续变动，需重新核对 `src/arspectwin/experiment/`、`instrument/` 与 `configs/experiments/`。
3. **未连机**。仪器状态沿用 12-07 实测记录（HPLC 汞灯已加、单色仪 USB 已恢复、摆镜 1、光栅 1、TRLV −0.2 V、高压 Local −1000 V 人工登记）。TRLV 若后续又被改回 +1.5 V，需复位再做接口 B 对比。
4. **数值口径**：分辨率、FWHM、暗底、峰位均来自本仓已落盘实测记录，未重新测量；G2 长波不确定度 0.4 nm 是基于三条身份不明峰的保守估计，不是标定结果。
5. **物理不可达项**：912.30 nm 与 900–950 nm 暗底不是"缺数据"，是 R928 截止导致的不可测，补不了。

---

## 6. 引用与产物

**ArSpecTwin 在线源码/配置**（本次核查依据）：
- `configs/instruments/README.md`（电子学快照 + 编译策略）
- `configs/instruments/generic_silicon_oes_v1.yaml`、`generic_silicon_oes_650_950nm_8192px_v0.1.0.yaml`
- `configs/experiments/README.md`、`generic_oes_calibration_acquisition_request_v0.1.0.yaml`、`generic_oes_preprocessing_interface_v0.1.0.yaml`
- `configs/experiments/templates/spectrum.csv`（表头 `pixel_index,counts`）
- `src/arspectwin/experiment/sr430.py`、`src/arspectwin/instrument/sr430.py`、`src/arspectwin/instrument/acquisition.py`、`src/arspectwin/sr430_forward.py`、`src/arspectwin/schemas.py`
- `docs/V06B_HIPIMS_TRANSIENT_PRESTUDY.zh.md`

**本仓资料**：
- `docs/reports/2026-12/仪器规格性能与ArSpecTwin真实数据接口对照_20261207.md`（EXP-AR 首版对照）
- `docs/reports/2026-12/波长标定复核_20261207.md`
- `docs/reports/2026-12/G2长波锚点探测_20261207.md`
- `docs/reports/2026-12/arspectwin_intake_20261207/`（6 角色包 + manifest，8/8 本地等价校验）
- `现场验证_SR430快照/spectrum_364.8-365.8nm_step0.02nm_bwth14_trigA_20261120224718.csv`（接口 B 格式核对样本）
- `暗本底扫描基线.csv`（701 点 200–900 nm 合并基线）
- `.workbuddy/memory/MEMORY.md`（安全铁律与唯一来源清单）

**新增工具**（12-07）：
- `tools/export_arspectwin.py`：扫描 CSV + 暗底 → 6 角色包 + manifest + SHA（`--pressure-pa` 必填）
- `tools/check_arspectwin_intake.py`：本地等价校验（需 PyYAML，用 Python313 跑）

**最短路径**：一次开等离子体，把真实 Ar 谱 + G2 锚点 + 700–900 ILSF + 腔压一起采了 → 重生成 EXP-AR 包 → 在 ArSpecTwin 本体跑 `inspect_intake` → 再补相对响应。电子学快照接口 C 需单独准备溯源证书，不是"顺手"能补的。
