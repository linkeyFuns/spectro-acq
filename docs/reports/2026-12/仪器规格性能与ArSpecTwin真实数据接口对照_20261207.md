# 仪器规格与性能核查 · 与 ArSpecTwin EXP-AR v1.0.0 真实数据接口对照

> 核查时间：2026-12-07 15:03 (GMT+8)
> 核查对象：Shamrock SR-500i-B1-R（SR-2357）+ SR430（SN 01108）+ Hamamatsu R928 + SR-ASZ-0053
> 对照基准：`github.com/linkeyFuns/ArSpecTwin`，`EXP-AR-v1.0.0` 接入契约（`backend/experiment_interface.py`、`src/arspectwin/experiment/intake.py`、`configs/experiments/*`）
> 方法：文档与实测记录核对 + 一次只读连机体检（未改波长、高压、光栅、狭缝）
> 结论口径：**"可直接提供"= 只需格式转换即可过机器校验；"缺"= 本机没有该物理量或未标定；"不适用"= 仪器原理不同，语义无法直接映射。**

---

## 0. 结论摘要

1. **仪器本体规格完整，链路一处硬故障**：SR430 本次实测可连（BWTH 14 / BREC 1K / RSCN 1 / DCLV −10 mV）；单色仪 USB 处于**假死态**（探测 3 次 `no_output`，等待 120 s 与软拔插均失败），因此本次读不到波长/光栅/狭缝/摆镜，也无法扫描。
2. **性能与厂标有量级差异，必须按实测口径报**：厂商分辨率 ≤0.05 nm，本机 10 µm 入缝实测 **FWHM 0.131–0.145 nm**；厂商波长精度 0.04 nm，本机 G1 四锚点残差 **−0.002…+0.007 nm**；单点耗时 **1.1–2.0 s**（nrec=1）；时间分辨硬件 5 ns/bin，但**可信门控窗 ≥100 µs**。
3. **ArSpecTwin 的 EXP-AR 接口是"阵列探测器 + 像素轴"模型**（`pixel_index`、满阱、坏点/宇宙线 mask），本机是"扫描式单色仪 + 单通道 PMT"（波长轴、逐点串行）。数据能映射到 `wavelength_m + counts`，但 `detector_mask` 与"单次曝光"语义**不适用**，需要 ArSpecTwin 侧显式接受扫描式仪器。
4. **五个必需标定角色中，本机现状是 2 个可直接转换、1 个部分、1 个完全缺、1 个不适用**：
   - 可直接转换：`sample_spectrum`、`dark_spectrum`
   - 部分可用：`wavelength_calibration`（有修正表，需重排为 pixel→λ 映射）、`ilsf_calibration`（只有 5 个波长点，无全波段曲线）
   - 完全缺：`relative_response_calibration`（从未做过相对响应/辐亮度标定）
   - 不适用：`detector_mask`（单通道 PMT 无像素阵列）
5. **M1 的 12 条 Ar I 线**：11 条物理可达，**912.30 nm 超出 R928 的 900 nm 截止，硬不可达**；738–826 nm 的 8 条缺波长标定锚点，且 600 nm 以上未装级次滤光片，定量前必须先做二阶衍射分离。
6. **最大缺口不是软件，是三项实测**：相对响应 R(λ)、全波段 ILSF、压力/曝光条件登记。其中 `pressure_Pa` 在 ArSpecTwin 的 `ExperimentRecord` 里是**必填且 >0**，没有压力记录就过不了机器校验。

---

## 1. 仪器规格（官方标称 + 本机实测）

### 1.1 单色仪

| 项 | 官方/本机值 | 来源 |
|---|---|---|
| 型号 | Andor Shamrock **SR-500i-B1-R** | 实测 |
| 序列号 | **SR-2357** | 实测 |
| 光学结构 | Czerny-Turner，焦距 **500 mm**（EEPROM 0.4965 m），F/# **6.5** | 手册 + 实测 |
| 光栅 | 2 片，均 **1200 l/mm**：G1 闪耀 300 nm，G2 闪耀 850 nm；3 位转塔第 3 位空置 | 实测 |
| 倒线色散 | 1.44 nm/mm @500 nm（G1）；1.25 nm/mm @500 nm（G2） | 手册 |
| 波长机构 | 机械限 G1 0–1414.3 nm；G2 0–1414.5 nm；程序 `WL_MAX=1414` | 实测 |
| 入射狭缝 | 电动，1 片，侧入索引 1，标准 **10.0 µm**，范围 10–2500 µm | 实测 |
| 出口狭缝 | **手动螺杆千分尺**，SDK 读不到；只登记刻度（当前 10），**不折算 µm** | 实测 |
| 滤光片轮 | 6 位，当前第 1 位；**6 片实际镜片未登记** | 实测 |
| 出口摆镜 | 在位，侧出（port=1） | 实测 |
| 快门 | 未装 | 实测 |
| 通信 | USB 2.0 / FTDI D2XX（VID_0403&PID_D493），**无虚拟串口** | 实测 |
| 切换光栅耗时 | **56–62 s**（SetGrating 超时必须 ≥120 s） | 实测 |
| 设波长耗时 | 约 7.5 s（长距离） | 实测 |

### 1.2 探测器与高压

| 项 | 值 | 来源 |
|---|---|---|
| PMT | Hamamatsu **R928**，装于 Andor ACC-SR-ASM-0047（No. 18001） | 实测/照片 |
| 光谱响应 | **185–900 nm**，峰值 400 nm；有效面积 8×24 mm；多碱光阴极；9 级 | 手册 |
| 增益 | 典型 1×10⁷ @1000 V；本机按单光子脉冲反推 ~4×10⁶ | 手册/实测 |
| 阳极脉冲上升时间 | 2.2 ns；TTS 1.2 ns | 手册 |
| 最大阳极电压 | **1250 V**；平均阳极电流 0.1 mA | 手册 |
| 高压电源 | Andor **SR-ASZ-0053**，0 ~ −1500 V，≤0.6 mA，Remote In 0–10 V | 实测/手册 |
| 本机工作点 | **−1000 V**（Local 面板手动，人工登记） | 实测 |
| 控压标定 | AUX2 × **138.1** = HV；软件上限 AUX2 9.05 V ≈1250 V | 实测 |

### 1.3 SR430 多道定标器

| 项 | 值 | 来源 |
|---|---|---|
| 型号/序列 | Stanford Research **SR430**，SN 01108，固件 ver111 | 实测 |
| 接口 | GPIB `GPIB0::8::INSTR`（NI GPIB-USB-HS） | 实测 |
| 计数率容量 | ≤100 MHz | 手册 |
| Bin 宽度 | 5 ns ~ 10.486 ms，20 档；本机标准 **BWTH 14 = 0.32768 ms** | 手册/实测 |
| 记录长度 | 1K–32K bins（本机命令上限 16K）；本机 **1024 bins** | 手册/实测 |
| 每轮记录数 | 1–65536；本机 **1** | 实测 |
| 单 bin 上限 | **32767**（16 位） | 手册/实测 |
| 甄别器 | DCLV 范围 ±300 mV，步进 0.2 mV；本机 **−10 mV** | 手册/实测 |
| 触发 | TRLV ±2.000 V，1 mV 步进；本机 **+1.500 V、下降沿**（上次 A 档遗留，非标准 −0.2 V） | 实测 |
| AUX1/AUX2 | ±10 V，5 mV 分辨率，精度 0.1%+10 mV | 手册 |
| 数据传输 | 16k bins / 500 ms（GPIB） | 手册 |

---

## 2. 性能参数（实测，附证据）

| 指标 | 实测值 | 条件 | 证据 |
|---|---|---|---|
| 光谱分辨率（FWHM） | **0.131–0.145 nm**（546.07: 0.143；435.83: 0.131；365.01: 0.138；253.65: 0.145） | 入缝 10 µm，出口缝刻度 10，G1，DCLV −10 mV | `docs/reports/2026-11/可用性检查_546nm_20261105.md` |
| 波长精度（G1） | 四锚点残差 **−0.002 / −0.002 / −0.003 / +0.007 nm**（313.155/404.656/435.833/546.074） | 2026-10-31 口径，缝 10 | `docs/contract/仪器软硬件规格总表.md` §四 |
| 波长重复性 | 强线（≥10⁴ cps）**<0.02 nm**；弱线 **<0.1 nm** | Hg 线，n=2 | 同上 |
| 波长精度（G2） | 577/579 残差 −0.012…−0.028 nm，取 −0.019；706.72 为弱线外推；**>580 nm 无独立锚点** | 缝 10，2026-10-30 重锚 | `波长标定.json` |
| 扫描速度 | **1.1–1.2 s/点**（下限，nrec=1，10 Hz）；BWTH14/nrec=1 约 **2.0 s/点**（1 Hz）；固定开销 1.07 s/点（扫描） | 546.0–546.4 nm，步长 0.1 | `docs/A档补齐_S4真机验收报告_20261111.md` §9 |
| 时间分辨（硬件） | 最小 bin **5 ns**（BWTH 0，1024 bins ⇒ 5.12 µs 窗）；BWTH 3 = 160 ns（164 µs 窗） | — | 手册/档位表 |
| 时间分辨（可信度） | 单 bin `var/mean = 1.48–2.23`（泊松应为 1.0）⇒ **可信门控窗下限约 100 µs**；10 µs 级不可用 | 546.3/546.2 nm，BWTH9 | S4 报告 §4.1 |
| 时间轴平坦性 | `chi²/dof = 0.80`，32 段全部在 ±3σ 内，最大偏离 −9.5% | 连续光，BWTH9 | S4 报告 |
| 系统时间精度 | 标称 **2 ns**（触发抖动 + TTS + 电子学），**本机未实测** | — | 规格总表 |
| 最大计数率（实测） | 546.07 nm 单读 **785–787 kcps**（n=2，差 0.3%） | −1000 V，DCLV −10 mV，BWTH14 | 546 nm 报告 |
| 单 bin 削顶 | 按峰形推算约 **3.2 Mcps** 触顶；10 min 内最亮突发 1.45 Mcps 时余量仅 1.26× | 546 nm | 546 nm 报告 |
| 暗计数 | 灯关 **444 / 757 cps**；−10 mV 暗底 **0.45–0.52 kcps**；缝全关 **<1 cps** | −1000 V，BWTH14 | 546 nm 报告 / 规格总表 |
| 稳定性（短） | 30 s 方差/均值 **2.4**，最大 bin 128（泊松期望 122 内） | −921 V，Remote | 规格总表 |
| 稳定性（长） | 10 min / 5 min **CV 24.0% / 27.6%**，646 点 **0 丢弃** | 546 nm，Hg 灯 | 546 nm 报告 |
| 动态范围 | 单 bin 0–32767（计数域 ~90 dB）；实际可用约 **4 个量级**（0.5 kcps 暗底 → 3.2 Mcps 峰形上限） | 本机 | 推算，见 §9 风险 |
| 强度不确定度 | σ = cps/√N（N = total_counts，泊松） | 全部扫描 CSV 带 `cps_sigma` | `sp_peaks` / `sp_bins` |
| 已扫波长上界 | 实测有到 **806–814 nm** 的扫描；历史宽扫 200–1000 nm；G2 标定仅到 706.72 nm | — | `现场验证_SR430快照/` 文件名统计 |

> **口径提示**：上表"分辨率 0.13–0.145 nm"是**当前 10 µm 入缝 + 出口缝刻度 10** 下的整机 FWHM，不是单色仪本体极限；换缝宽会变。厂商 ≤0.05 nm 是 1200 l/mm @500 nm 的仪器指标，本机受出口缝、像差、PMT 有效面积与采样步长共同限制，**报数必须用实测 FWHM，不得引用 0.05 nm**。

---

## 3. ArSpecTwin EXP-AR v1.0.0 到底要什么

### 3.1 角色与字段（以代码为准）

来源：`backend/experiment_interface.py` 的 `ROLE_SCHEMA_REQUIREMENTS` 与 `src/arspectwin/experiment/intake.py` 的 `_REQUIRED_COLUMNS` / `_CANONICAL_UNITS`。

| 角色 | 必需列 | 单位 | 额外约束 |
|---|---|---|---|
| `sample_spectrum` | `pixel_index` **或** `wavelength_m`，加 `counts` | dimensionless / m / count | counts ≥0；轴严格递增 |
| `dark_spectrum` | 同上 | 同上 | 同上；需与样品**同曝光、同探测器设置** |
| `wavelength_calibration` | `pixel_index, wavelength_m, wavelength_standard_uncertainty_m` | dimensionless / m / m | pixel_index 非负整数且严格递增；wavelength_m >0 且严格递增；不确定度 ≥0 |
| `ilsf_calibration` | `wavelength_m, ilsf_fwhm_m, ilsf_lorentz_fraction` | m / m / dimensionless | FWHM >0；Lorentz 分数 ∈[0,1] |
| `relative_response_calibration` | `wavelength_m, relative_response, relative_standard_uncertainty` | m / dimensionless / dimensionless | 均 ≥0；波长严格递增 |
| `detector_mask` | `pixel_index, saturated, bad_pixel, cosmic_ray` | 全部 dimensionless | 仅允许 0/1；pixel_index 非负整数严格递增 |

### 3.2 CSV 机器校验（逐条）

`_read_numeric_csv()` 的实际行为：

1. 表头必须与 manifest 的 `columns` **完全一致（含顺序）**；
2. 不允许空行、空单元格；所有值必须能转 float 且**有限**（NaN/Inf 直接失败）；
3. `pixel_index` 必须非负整数、严格递增；
4. `wavelength_m` 必须 >0、严格递增；
5. `counts` / `wavelength_standard_uncertainty_m` / `relative_response` / `relative_standard_uncertainty` 必须 ≥0；
6. `ilsf_fwhm_m` >0；`ilsf_lorentz_fraction` ∈[0,1]；
7. `saturated` / `bad_pixel` / `cosmic_ray` 只能是 0 或 1；
8. 文件 SHA-256 必须与 manifest 一致（格式 `sha256:<64 位小写 hex>`）。

### 3.3 manifest 必填项与门禁

- 协议：`experiment_protocol_id: EXP-AR-v1.0.0`；`schema_version: "1.0.0"`。
- 每个文件：`file_id`、`role`、`relative_path`（POSIX 风格、仓库内相对路径）、`sha256`、`source_name`、`source_version`、`access_date`、`license_status`（`reviewed`/`restricted`/`unknown`）、`columns`、`units`。
- `calibration_bundles`：`calibration_id` + 波长/ILSF/相对响应三个文件 ID + `wavelength_medium`（`air`/`vacuum`）。
- `measurements`：`measurement_id`、`condition_id`、`replicate_id`、`acquired_at`（**必须带时区**）、`dataset_role`（`development`/`validation`/`blind_test`）、`spectrum_file_id`、`dark_file_id`、`detector_mask_file_id`（可为 null）、`calibration_id`、`pressure_Pa`（**>0，必填**）、`exposure_s`（**>0**）、`quality_flags`。
- `human_review`：`status: pending` 起步；四项 `checks`（line_selection / calibration_provenance / experimental_conditions / data_rights）全为 true 且有人签署，才可能到 `approved`。
- 机器校验只产出 `ready_for_human_review`，**永不自动批准**。

### 3.4 两处文档—代码不一致（需以代码为准）

| 文档说法 | 代码事实 | 影响 |
|---|---|---|
| `docs/MANUAL.zh.md` §5 说 EXP-AR 定义"6 类 SI 标定表（波长、相对响应、ILSF、暗场、线性度、杂散光）" | `ExperimentFileRole` 只有 6 个：sample/dark/mask/wlcal/ilsf/relresp；**没有 linearity、straylight** | 线性度与杂散光目前无角色可交；要么进 `quality_flags`，要么 ArSpecTwin 扩枚举 |
| `generic_oes_calibration_acquisition_request_v0.1.0.yaml` 的 `required_roles` 列了 5 个（不含 detector_mask） | manifest 的 `measurements` 有 `detector_mask_file_id`，`_REQUIRED_COLUMNS` 有 detector_mask | 交不交 mask 都能过？需按实际 manifest 校验结果确认；建议交占位并在 flags 说明 |

---

## 4. 对照矩阵：本机能给什么

| 接口项 | 要求 | 本机现状 | 判定 | 说明 / 映射 |
|---|---|---|---|---|
| `sample_spectrum` | `wavelength_m, counts` | 扫描 CSV 有 `wavelength_nm, cps, cps_bg_sub, total_counts, cps_sigma` | **转换后可交** | `wavelength_m = wavelength_nm×1e-9`；`counts = total_counts`（非负）；一次扫描一条 measurement |
| `dark_spectrum` | 同结构，同曝光/设置 | `暗本底扫描基线.csv`：501 点，200–700 nm，mean 487.5 cps，BWTH14，DCLV −10 mV，2026-11-04 | **转换后可交** | 需从 cps 还原 counts（×0.335544 s）；**条件必须与样品一致**；700–950 nm 无暗底 |
| `wavelength_calibration` | pixel→λ + 标准不确定度 | 有 `波长标定.json`（Δ 修正表，按光栅分段）；无 pixel→λ 映射文件 | **部分可交** | 用扫描点序号作 pixel_index、设定波长 + Δ 作 λ；不确定度建议分段常数（G1 0.02–0.05 nm，G2 0.10 nm）；**>706 nm 无锚点** |
| `ilsf_calibration` | FWHM(λ) + Lorentz 分数 | 仅 4 条 Hg + 1 条 Ar（706.72）的 FWHM（0.131–0.145 nm），固定缝宽 10 µm；Lorentz 分数未拟合 | **部分可交，覆盖不足** | 可给 5 点 + 线性插值；650–950 nm 段只有 706.72 一个点；必须标 `ilsf_extrapolated` |
| `relative_response_calibration` | R(λ) + 不确定度 | **无**。从未做标准灯/辐亮度标定 | **缺（硬缺口）** | 见 §6 P0-2；不能用厂家曲线冒充实测 |
| `detector_mask` | pixel_index + 0/1 三列 | 单通道 PMT，无像素阵列；饱和是 per-bin 32767，不是坏点 | **不适用** | 可交单行全 0 占位 + `quality_flags: single_channel_pmt_mask_not_applicable`；需 ArSpecTwin 接受 |
| `pressure_Pa` | >0 必填 | 无在线压力记录；实验时人工读真空计/气路 | **缺（硬门槛）** | 见 §6 P0-4；没有它 manifest 过不了 |
| `exposure_s` | >0 | 单点窗口 0.335544 s（BWTH14） | **可给，但语义要声明** | 整谱是逐点串行 5–100 min，不是一次曝光；`quality_flags: sequential_scan, total_acquisition_s=…` |
| `acquired_at` | 带时区 | CSV 文件名/头有时间戳（本地时间，无时区） | **转换后可交** | 补 `+08:00` |
| `instrument_id` | 自由字符串 | SR-2357 | **可交** | — |
| `calibration_id` | 自由字符串 | `wlcal` SHA + baseline SHA + 日期可拼 | **可交** | 建议 `SR2357_wlcal240df34c_base40d20253_20261104` |
| `dataset_role` | development/validation/blind_test | 由实验设计决定 | **可交** | 打通链路用 development，正式评价另立 validation |
| `license_status` | reviewed/restricted/unknown | 实验室内部数据 | **可交** | 建议 `restricted`；不要填 `reviewed`（需权利审查） |
| SHA-256 | 文件级 | 可计算 | **可交** | manifest 用 `sha256:<hex>`；`ExperimentRecord.raw_file_sha256` 用**裸 64 hex**，两处格式不同，易错 |

---

## 5. 目前实际能提供的数据资产（不止 EXP-AR 五项）

| 数据产品 | 产物/通道 | 关键字段 | 对 ArSpecTwin 的用途 | 现状 |
|---|---|---|---|---|
| 波长扫描谱 | `spectrum_*.csv` | wavelength_nm, cps, cps_bg_sub, total_counts, peak_bin, peak_bin_idx, nrec, elapsed_s, cps_sigma | `sample_spectrum` | **主力，可直接转换** |
| 暗本底（逐波长） | `暗本底扫描基线.csv` / `darkscan_*.csv` | wavelength_nm, cps | `dark_spectrum` | 有，200–700 nm |
| 暗本底（固定值） | `暗本底基线.json` | n, mean, std, min, max, cv, ts | 快速背景 | 有（2026-10-07，946.9 cps） |
| 单波长时间序列 | `timescan_*.csv` | time_iso, elapsed_s, index, wl_nm, cps, cps_net, total_counts | 漂移/稳定性评价（ArSpecTwin 无角色） | 有，需扩展 |
| 光路监测 | `monitor_*.csv` | elapsed_s, cps, total_counts, peak_bin_counts | 实时监测/漂移 | 有，需扩展 |
| 1024-bin 原始矩阵 | `*_bins.csv` | bin 索引 × 记录 | 时间分辨/门控（无对应角色） | 有（BWTH9 演练） |
| 波长标定原始扫描 | `wlcal_*.csv` | 波长、cps、峰位 | `wavelength_calibration` 的溯源 | 有 |
| 鉴别器阈值扫描 | `discscan_*.csv` | dclv_v, cps, total_counts, records, elapsed_s | 探测器阈值/噪声标定（无角色） | 有 |
| 仪器状态快照 | 507 个 JSON | SCPI 查询键值 | 条件上下文/溯源 | 有，需映射 |
| 实时事件流 | TCP `127.0.0.1:47653` | `tick/progress/sample/status/wl/issue/scan_done` | 未来在线接入 | 有，仅本机、无订阅式 API |
| 条件与哈希 | `meta.json`（spectro-meta/1） | hv/grating/filter/flipper2/slit/bwth/dclv/trig_mode/hv_mode/wlcal_sha/baseline_sha | manifest 的 `condition_id`/溯源 | **现成，价值最高** |
| 图与报告 | SVG/PNG/MD | — | 人类复核材料 | 有 |

> 现有扫描 CSV 的**注释头**已经包含 ArSpecTwin 需要的绝大部分条件（HV、grating、slit、fliter、flipper、BWTH、DCLV、TRLV、trig_mode、hv_mode、wlcal_sha、baseline_sha、ver、serial）。这意味着 **manifest 的 condition/provenance 字段可以自动生成，不需要人工抄**。

---

## 6. 缺口清单与收集方法（按优先级）

### P0（不补就无法形成可评审的真实数据包）

| # | 缺口 | 影响 | 收集方法 | 成本/判别力 |
|---|---|---|---|---|
| P0-1 | 单色仪 USB 假死 | 无法读波长/光栅/狭缝，无法扫描 | ① 右键管理员运行 `fix_mono_usb_admin.bat`（软拔插，实测 3/3 有效）；② 仍失败则拔 USB 重插；③ 恢复后**必须查出口摆镜=1** | 5 min；判别力最强 |
| P0-2 | `relative_response_calibration` 完全缺 | ArSpecTwin 无法把计数谱与物理辐亮度对齐；反演的温度/密度会有系统偏差 | 用已知光谱辐照度的标准灯（卤钨灯 + 证书，或 Ocean Optics LS-1-CAL 类）在**同一光纤/狭缝/摆镜/光栅**条件下扫 200–900 nm；扣暗底；对标准值取比；分段换光栅；600 nm 以上加长波通滤光片 | 半天 + 标准灯；**不可替代** |
| P0-3 | 全波段 ILSF 缺（只有 5 点） | 线型卷积核不准，FWHM/温度反演偏差 | 固定缝宽下扫 Hg（253/313/365/404/435/546/577/579）与 Ar（696.5/706.7/738.4/750.4/751.5/763.5/794.8/801.5/810.4/811.5/826.5）；Voigt 拟合得 FWHM 与 Lorentz 分数；每个出口缝刻度各做一组 | 1–2 天；高 |
| P0-4 | `pressure_Pa` 无记录 | manifest 机器校验直接失败（>0 必填） | 加真空计（如 Pfeiffer TPG）接入，或实验时人工读气路/腔压并写入 meta；至少保证每次 measurement 有值 | 传感器几百元；无则只能靠人工 |
| P0-5 | 738–826 nm 无波长标定锚点 | 8/12 条 M1 线峰位不可信（可能偏 0.1–0.3 nm） | 用 Ar 灯或 Ar 等离子体本身，在 G2 段 738/750/763/794/801/810/811/826 各扫线形，按现有四锚点同法拟合；或在 706.72 与 826.45 之间加 2–3 个锚点 | 半天；高 |
| P0-6 | 600 nm 以上无级次滤光片 | 二阶衍射（λ/2 的一级）叠加，长波定量失真 | 确认 6 位滤光片轮实际镜片；加长波通（如 590 nm 截止）；每次长波扫描登记所用滤光片位 | 需采购/确认；高 |

### P1（能过校验，但结论强度受限）

| # | 缺口 | 影响 | 收集方法 |
|---|---|---|---|
| P1-1 | 700–950 nm 暗底缺 | 长波段无法扣背景 | 在 G2、同 BWTH/DCLV/HV 下扫 700–900 nm 暗底；缝全关测 PMT 暗计数作下限 |
| P1-2 | 线性度/死时间未标定 | 高计数率（>1 Mcps）定量不可信 | 用一对已知强度比的稳定光源（或加 ND 滤光片逐级衰减），拟合 cps 响应；记录单 bin 削顶阈值 |
| P1-3 | 曝光语义（逐点串行 vs 单次曝光） | ArSpecTwin 可能把 `exposure_s` 误读为整谱一次曝光 | 在 `quality_flags` 写 `sequential_scan`、`total_acquisition_s`、`points`；与 ArSpecTwin 侧确认接受 |
| P1-4 | 单通道 vs 像素 mask 语义 | `detector_mask` 不适用 | 交单行全 0 + `single_channel_pmt_mask_not_applicable`；请求 ArSpecTwin 扩 `detector_type` |
| P1-5 | 时间戳无时区 | `acquired_at` 校验失败 | 导出时补 `+08:00`；或改用 ISO8601 带偏移 |

### P2（增强，不阻塞）

| # | 缺口 | 说明 |
|---|---|---|
| P2-1 | 912.30 nm 不可达 | R928 截止 900 nm；要覆盖需换 InGaAs/扩展红 PMT 或 CCD，属硬件升级 |
| P2-2 | 绝对辐亮度定标 | 相对响应之上再加几何/立体角/狭缝函数，成本高；ArSpecTwin 当前只要相对响应 |
| P2-3 | 实时流接入 | 现有 TCP 事件可做"追加对象"适配器，但 ArSpecTwin 是离线只读，暂不需要 |
| P2-4 | 杂散光/线性度表 | MANUAL 提到但代码无角色；先放 `quality_flags`，等 ArSpecTwin 扩枚举 |

---

## 7. 本次只读体检记录（2026-12-07）

| 步骤 | 命令 | 结果 |
|---|---|---|
| 守护进程 | `py32\python.exe -u py32\spectro_daemon.py --detach` | 启动成功，端口 47653；`.spectro_lock.json` 里的旧 pid 8100 已死，属残留锁 |
| 状态 | `sp_client.py status` | `SR430=False 单色仪=False 高压=未知`（未连接） |
| 连接 | `sp_client.py connect` | SR430 **0.3 s 连上**；单色仪探测 **3 次 `no_output`**，等待 120 s + 软拔插均失败 |
| SR430 参数 | `sp_client.py "sr430:read"` | BWTH 14 / BREC 1K / RSCN 1 / DCLV −0.010 V / TRLV **+1.500 V** / TRSL 1 / AUX2 0.000000（Local 登记高压 −1000 V） |
| 单色仪状态 | `sp_client.py mono:state` | `⚠ 单色仪未连接` |

**判读**：

- SR430 链路正常，参数与标准配置的差异只有 `TRLV=+1.500 V`（标准 −0.2 V）——这是上次 A 档外部触发（3 V 正电压方波）遗留，下次做模式 B 前需复位，否则 AUX1 自触发可能不动作。
- 单色仪故障在 **USB/控制器层**（`no_output`），不是 SDK 参数问题；按既有恢复阶梯：管理员 `fix_mono_usb_admin.bat` → 拔插 → 重试。**重插后必须查出口摆镜=1**（实测会回落到 0，造成"光到不了 PMT"的假故障）。
- 高压为 **Local 面板 −1000 V（人工登记）**；daemon 断开 8 s 只会把 AUX2 归零，**不会撤销面板真实高压**（与既有铁律一致），本次未改变高压状态。

---

## 8. 建议落地顺序

1. **先恢复单色仪**（P0-1），否则后面的标定都无从谈起。
2. **写一个导出器**（建议 `tools/export_arspectwin.py`，只读、不改原始文件）：
   - 读一条 `spectrum_*.csv` + 对应 `meta.json`；
   - 输出 `sample.csv`（`wavelength_m,counts`）、`dark.csv`、`wlcal.csv`、`ilsf.csv`（现有 5 点）、`mask.csv`（占位）、`manifest.yaml`；
   - 自动算 SHA-256、补时区、填 `calibration_id`、`quality_flags`；
   - 先跑通 `arspec` 的 intake 校验（目标 `ready_for_human_review`）。
3. **先交"可过校验的包"**，不要等所有标定齐：用现有 364.8–365.8 nm 或 806–814 nm 扫描做第一条，明确标注 ILSF 外推、相对响应缺失、mask 不适用。
4. **再补三项实测**：相对响应（P0-2）、ILSF 全波段（P0-3）、压力（P0-4）。
5. **与 ArSpecTwin 侧确认两件事**：扫描式仪器（`sequential_scan`）是否接受；`detector_mask` 是否可占位/扩枚举。

---

## 9. 未验证项与风险

| 项 | 状态 | 风险 |
|---|---|---|
| 单色仪波长/光栅/狭缝/摆镜 | **本次未读到**（USB 假死） | 恢复前不能声称"仪器就绪" |
| 高压实际值 | Local 面板，人工登记 −1000 V | 程序读不到；若登记错，数据头 HV 不可信 |
| 912.30 nm | 物理不可达（R928 900 nm 截止） | M1 的 12 条线只能做 11 条 |
| 738–826 nm 波长精度 | 无锚点 | 峰位可能偏 0.1–0.3 nm，影响线指认与温度反演 |
| 600 nm 以上二阶衍射 | 未装/未确认长波通 | 长波定量可能被 UV 二级污染，且看不出来 |
| ILSF 的 Lorentz 分数 | 未拟合 | 只用 Gaussian 会使翼部偏窄，影响自吸收/展宽判断 |
| 本机分辨率 vs 厂商 0.05 nm | 实测 0.13–0.145 nm | 任何"高分辨"表述必须带缝宽条件 |
| ArSpecTwin 文档—代码差异 | MANUAL 6 类 vs 代码 6 角色（无 linearity/straylight） | 交付前以 `intake.py` 为准，避免按文档造了无角色可交的表 |
| `sha256` 两种格式 | manifest `sha256:<hex>` vs `raw_file_sha256` 裸 hex | 导出器需分别处理，否则校验失败 |

---

## 附：依据文件

- `docs/contract/仪器软硬件规格总表.md`（2026-09-20，本机实测）
- `docs/仪器官方规格核查_20261021.md`（厂商手册核对）
- `docs/A档补齐_S4真机验收报告_20261111.md`（模式 A、耗时模型、时间轴平坦性）
- `docs/reports/2026-11/可用性检查_546nm_20261105.md`（FWHM、稳定性、削顶）
- `波长标定.json`、`暗本底扫描基线.csv`、`现场验证_SR430快照/spectrum_*.meta.json`
- `docs/contract/事件协议约定.md`（实时事件字段）
- ArSpecTwin：`README.md`、`docs/MANUAL.zh.md`、`backend/experiment_interface.py`、`src/arspectwin/experiment/intake.py`、`src/arspectwin/schemas.py`、`configs/experiments/*`、`configs/models/ar_i_m0_line_selection_v0.1.0.yaml`、`configs/datasets/ar_i_m1_common_bands_v0.1.0.yaml`、`configs/instruments/generic_silicon_oes_v1.yaml`
