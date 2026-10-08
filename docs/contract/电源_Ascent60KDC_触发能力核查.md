# 放电电源触发能力核查：AE Ascent 60K (DC) ↔ SR430

> 2026-09-26 · 触发人：fun（提问"直流电源怎么触发呢"，并提供了电源实物照片）
> 核查依据：**厂商规格书原文 + SR430 官方操作手册原文**（两份 PDF 均已入 `设备说明书/`）
> 结论分档：**【原文】= 厂商文档逐字依据 /【推断】= 由原文推导 /【待确认】= 需现场核对**

---

## 0. 一句话结论

**【原文+推断】全部对外接口里没有任何独立的 SYNC / TRIGGER / PULSE 输出口 —— 这一点不变。**
但**脉冲输出能力有了新证据**：AE 2016 年文档写明「**Ascent® AMS 系列：5 kHz 脉冲嵌入标准直流套件中**」，
而本机是 **2016 年 3 月**生产（Date Code 03/2016），且前面板带 `Pulse` 指示灯
⇒ **本机有可能自带脉冲输出，不必外挂 Pulsar**（见 §2.1，待现场确认）。

无论脉冲能力如何，**它仍然给不出 SR430 要的触发信号**（接口清单里没有同步输出）。
若只做稳态 OES，则根本不需要电源参与触发（用 SR430 自己的 AUX1）。

---

## 1. 电源实物识别（铭牌特写，2026-09-26 补拍）

| 项 | 铭牌原文 |
|---|---|
| 型号 | **`Model: Ascent® 60K (DC)`** |
| 输出功率额定 | 60 kW |
| **最大输出电压** | **800 V** ⚠️（**不是** 1000 V，此前的推断需更正） |
| **最大输出电流** | **150 A** |
| 输入电压 / 电流 | 440 V / 105 A |
| 电源频率 / 相数 | 50–60 Hz / 3P+PE |
| **M/N（型号编号）** | **`31520060-330`** |
| **S/N（序列号）** | **`1049374`** |
| **Date Code** | **`03/2016`** |
| WO#（工单号） | 101288862 |
| F/R | D |
| 产地 | Made in China |
| 制造商 | Advanced Energy Industries, Inc.（Fort Collins, CO 80525） |

补充（铭牌照片确认）：
- 前面板状态灯：Arc Suppression / AC Input / DC Output / **Pulse** / Output
- 前面板右侧一个 `Service`（9 针 D-sub），与规格书 "Service Serial Port (on front panel)" 吻合
- CE 标志在册

**M/N `31520060-330` 的解读**：`31520060` = Ascent 60 kW 平台（AE 官方渠道商列出的
Ascent AMS 60 kW 型号为 `31520060-001 / -301 / -401`，同属该序列）；后缀 `-330` 为该机的输入电压与配置代码。

---

## 2. 电源侧：规格书原文的全部对外接口

来源：`设备说明书/AE_Ascent_DC电源_规格书.pdf`（Ascent 230-02，第 5 页 Summary Specifications → Connectors）

| 接口 | 规格书原文 |
|---|---|
| AC Input Power | Ring lugs, 10 mm |
| Output Power | Ring lugs, 10 mm |
| **Analog Port** | **15 V, 37-pin subminiature-D female, isolated** |
| Interlock Port | 9-pin, male, subminiature-D |
| RS-232/485 Serial Port | 9-pin, female, subminiature-D |
| Service Serial Port（前面板） | 9-pin, female, subminiature-D |
| Ethernet Port | RJ45 |
| PROFIBUS Port | 9-pin female, shielded, subminiature-D |
| Remote Active Panel (Remote Port) | 9-pin male, subminiature-D |
| Cooling Water（后面板） | Brass female 1/2" NPT |
| Master-Slave / Arc-Sync™ (M/S Link) | RJ-45 |

### ★ 关键判断

**【原文】接口清单里没有任何独立的 SYNC OUT / TRIGGER OUT / PULSE OUT 同轴口。**
唯一的通用 I/O 是 **Analog Port（37 针、15 V、隔离 D-sub）**。

【推断】Analog Port 是 AE 的标准模拟控制口，典型内容为：设定点输入、输出电压/电流监测输出、
Output Enable 等数字输入、以及 Arc 事件/输出状态等状态位。**即便其中有"输出状态"位，它反映的是
"电源正在输出"这一稳态事实，不是"某一次放电的开始"**——直流放电没有"某一次"。

【待确认】37 针的逐脚定义需查 Ascent **用户手册**（AE 官网需注册下载，公开渠道未获取到）。
若确有必要，可向 AE 代理索取 "Ascent User Manual" 或 Analog Port 接线图。

### ★ 脉冲能力：2016 年起已嵌入标准配置（**对早先结论的更正**）

**（A）2014 年规格书的说法** —— 规格书第 4 页原文：

> **Pulsar™ Pulsing Accessory**
> The Ascent power supply can be paired with the **Pulsar™ pulsing accessory** for **uni-polar pulsing up to 20 kHz**.

Pulsar 背景（AE 2006-02-07 新闻稿）：40 kW 单输出 / 40+40 kW 双输出 / 80 kW 版本；
用户可选频率与反向时间；retrofit 型 add-on，可加装于既有 DC 系统。

**（B）★ 2015–2016 年的新说法** —— AE 中文文档 `ZHO-AscentAMS-5kHz-250-01`（2015-05）原文：

> 电弧预防脉冲技术最初诞生于 20 年前，而今 AE 在我们的**旗舰 Ascent® AMS 平台中推出嵌入式 5 kHz 输出**。
> 特点：**5 kHz (120 A) 和 2 kHz (150 A) 输出** —— 专为低导电率的薄膜优化

AE 中文文档 `ZHO-PulsingPlatform-250-02`（2016-03）原文：

> **Ascent® AMS 系列**
> • ARC MANAGEMENT SYSTEM® 技术现在用于直流脉冲中
> • **5 kHz 脉冲嵌入标准直流套件中**
> • 行业领先的电弧检测、关断和功率恢复速度

**本机 Date Code = 03/2016，与后一份文档同期。**

**（C）结论**

| 问题 | 判断 | 档位 |
|---|---|---|
| 本机能否输出脉冲？ | **很可能可以**（嵌入式 5 kHz / 120 A 档），前面板 `Pulse` 灯与之对应 | 【原文 + 推断】 |
| 还需要外挂 Pulsar 附件吗？ | 若嵌入式脉冲已配，则**不需要** | 【待确认】 |
| 本机 PMT/SR430 侧的同步信号 | **仍无** —— 接口清单里没有专用同步输出口 | 【原文】 |

⇒ 早先"**必须外挂 Pulsar 才能脉冲**"的说法，按 2015–2016 年文档**应予更正**。

### ⚠️ 脉冲能力≠触发能力：两个必须现场确认的点

即使本机确实能输出脉冲，**它仍然没有给 SR430 用的同步输出口**。需确认：

1. **`Pulse` 灯是否点亮、菜单里能否设脉冲频率** → 决定本机脉冲能力是否实际可用
2. **脉冲模式下有没有对外同步信号** —— 可能藏在 37 针 Analog Port 里，也可能完全没有
   → 必须拿到 **Analog Port 引脚定义**（见 `AE电源_文档清单与获取途径.md`）才能定论

（Pulsar 附件是否提供同步输出，公开资料同样未说明。）

---

## 3. SR430 侧：手册里对外部触发的全部说明

来源：`设备说明书/SR430_多通道定标器_操作手册.pdf`（Rev 1.6, 2013，147 页；本次已全文提取比对）

### 3.1 结论先行

**【原文】SR430 手册里没有"直流触发"这一节，也没有任何"用直流电源触发"的说明。**
手册的立场始终是：**触发输入需要一个 TTL 电平的脉冲边沿。**
这一点正是"直流电源接不上"的根本原因。

### 3.2 TRIGGER INPUT 规格（手册 p.5 规格表，逐字）

```
TRIGGER INPUT
  Impedance    10 kΩ
  Threshold    -2.000 V to +2.000 V in 1 mV steps
  Slope        Rising or Falling
  Protection   15 VDC, 100 V for 1 µs
```

以及时序（p.6）：

```
Insertion delay   45 ns from trigger to first bin
Indeterminacy     2.5 ns pk-pk with respect to the TRIGGER input
  信号脉冲若在触发后 25 ns 到达，仍计入第一个 bin
```

### 3.3 前面板 BNC 说明（p.16 逐字）

> **TRIGGER** — The rising or falling edge of the TRIGGER input triggers a record. The input
> impedance is 10 KΩ and the minimum pulse width is 10 ns. The trigger level is adjustable
> from -2V to +2V with either slope. **The minimum pulse amplitude is 100 mV.**

> **SYNC/BUSY** — TTL output high whenever the SR430 is acquiring or accumulating a record.
> **Triggers received during this time are ignored.** The rising edge of SYNC/BUSY is synchronous
> with the start of the first bin and **may be used to trigger the experiment** to remove the
> 2.5 ns uncertainty between trigger and SYNC/BUSY.

★ 注意最后一句：**SYNC/BUSY 可以反过来去触发实验**——这是手册给的一种"以 SR430 为时序主控"的用法。

### 3.4 手册假设的触发源：TTL 速率发生器

三处原文，口径一致：

| 位置 | 原文 |
|---|---|
| p.8 Quick Performance Check | "This setup requires a **1 Hz to 2 kHz TTL trigger source**. A simple **function generator** will suffice." |
| p.44 Tbusy 说明 | "One way to accomplish this is to **trigger the SR430 with the experiment's master rate generator** and use the **SYNC/BUSY** … to trigger the actual experiment." |
| p.105 Test and Calibration | "This test requires a simple **TTL rate generator** to trigger the SR430." |

示例程序里同样反复声明：
`THIS PROGRAM ASSUMES THAT A TTL TRIGGER SOURCE IS CONNECTED TO THE TRIGGER INPUT`

### 3.5 Tbusy 官方公式（p.44，逐字）—— 与本人前一轮计算核对

```
Tbusy = (N × Tbin) + (N × 250 ns) + 150 µs
```
> "For example, if N=1k bins and Tbin = 5 ns, then Tbusy = 411 µs. The maximum trigger rate
> would then be 2400 Hz."

✅ 与前一轮用 1024 bins 计算的结果一致（本人算 2432 Hz，官方取整 411 µs → 2400 Hz），公式口径已互相印证。

> 手册另据："When the bin width is programmed to be much larger than 250 ns, then the busy time is
> almost totally due to the real time data acquisition and virtually no time is lost processing."

---

## 4. 合起来的结论

| 问题 | 答案 | 依据档位 |
|---|---|---|
| Ascent 60K (DC) 有同步输出口吗？ | **没有**。全部接口清单里没有 SYNC/TRIGGER/PULSE | 【原文】 |
| 能用它的输出端直接触发 SR430 吗？ | **不能**。DC 输出无"边沿"；且 800 V 输出绝不能碰 SR430 的 15 V 保护输入 | 【原文+安全红线】 |
| SR430 手册有"直流触发"说明吗？ | **没有**。手册统一要求 TTL 脉冲边沿 | 【原文·否定性结论】 |
| Ascent 能变脉冲吗？ | 要加装 **Pulsar™ 附件**（uni-polar，≤20 kHz）；Pulsar 是否有同步输出待确认 | 【原文】+【待确认】 |
| 只做稳态 OES 需要它吗？ | **完全不需要**。用 AUX1 自触发即可 | 【原文·手册 AUX 用法】 |

### 可走的四条路

| # | 路径 | 适用 | 代价 |
|---|---|---|---|
| 1 | **不接电源，AUX1 自触发** | 稳态 OES：测谱线、找峰、标定、波长扫描 | 时间轴无意义，做不了时间分辨 |
| 2 | **加装 AE Pulsar™ 附件** | 要在这台电源上做脉冲放电 | 需采购；**且要先确认 Pulsar 有无同步输出** |
| 3 | 换用脉冲电源（AE Pinnacle Plus+ / Ascent AP / Ascent DMS） | 有相应设备时 | 设备门槛 |
| 4 | 外部斩波（函数发生器 + 开关器件串在输出回路） | 最后手段 | **本机 120 A / 1000 V，实验室级斩波开关不可行**；EMI 巨大 → **不推荐** |

> 路径 4 之所以不推荐：Ascent 60K 的输出是 **最大 120 A / 1000 V**，能在这种电流下工作的开关器件
> 是工业级 IGBT 模块 + 水冷，不是实验室能随手搭的。而且斩波会在 PMT/SR430 侧引入强 EMI。

---

## 5. 安全红线（必须遵守）

1. **绝不允许把电源的 800 V / 150 A 输出（或其任何分压抽头）直接接到 SR430 的 TRIGGER 或 SIGNAL INPUT。**
   SR430 的触发输入保护只有 **15 VDC**（100 V / 1 µs）。一旦误接，触发输入级必烧。
2. 若将来确实要从电源高压侧取信号，必须经过 **高压分压器 + 隔离 + 整形** 三级，并单独评审。
3. Ascent 的 Analog Port 是**隔离**的（规格书原文 "isolated"）——这是唯一相对安全的对外取信号点，
   但也只用于取模拟监测/状态，不是触发源。

---

## 6. 待确认清单

| # | 事项 | 怎么确认 | 状态 |
|---|---|---|---|
| 1 | ~~电源铭牌完整 M/N、S/N、Date Code~~ | 补拍铭牌特写 | ✅ **已完成**：M/N `31520060-330` / S/N `1049374` / 03/2016 |
| 2 | `Pulse` 灯是否点亮；菜单里能否设脉冲频率 | 现场看 | ⬜ |
| 3 | 机柜里有没有 Pulsar 附件模块 | 现场看 / 问设备管理员 | ⬜ |
| 4 | **Analog Port（37 针）逐脚定义，以及有无同步输出** | 向 AE 索取（`technical.support@aei.com`，报 M/N + S/N） | ⬜ **最优先** |
| 5 | 现场有没有函数发生器 / 任意波形发生器 | 现场看 | ⬜ |
| 6 | 本次测量目的：稳态 OES 还是时间分辨 | 由 fun 定 | ⬜ |

---

## 7. 本文件用到的材料

| 文件 | 说明 |
|---|---|
| `设备说明书/AE_Ascent_DC电源_规格书.pdf` | Ascent 230-02（2014），含完整 Connectors 表 |
| `设备说明书/AE_脉冲平台_中文.pdf` | ★ `ZHO-PulsingPlatform-250-02`（2016-03）——**"5 kHz 脉冲嵌入标准直流套件中"的出处** |
| `设备说明书/AE_AscentAMS_5kHz脉冲功能_中文.pdf` | ★ `ZHO-AscentAMS-5kHz-250-01`（2015-05）——嵌入式 5 kHz 的规格 |
| `设备说明书/AE_AscentAMS_数据表_中文.pdf` | Ascent AMS 中文数据表 |
| `设备说明书/AE_AscentDMS_中文.pdf` | Ascent DMS（双磁控）中文文档 |
| `设备说明书/SR430_多通道定标器_操作手册.pdf` | Rev 1.6 / 2013 / 147 页；与官方源站文件 MD5 比对一致 |
| `AE电源_文档清单与获取途径.md` | 手册索取渠道与清单 |
| `SR430_触发机制与同步原理.md` | 触发机制与三级同步框架 |
| `LabVIEW重构_双触发模式_可行性与方案.md` | 双触发模式（模式 A 外部 / 模式 B 内部 AUX）的方案与风险 |
| `.workbuddy/memory/2026-09-26.md` | 本日工作日志 |
