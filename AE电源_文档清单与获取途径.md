# AE 电源文档清单与获取途径

> 2026-09-26 · 目标设备：**Advanced Energy `Ascent 60K (DC)`**（最大 1000 Vdc，装在蓝色整机机柜内）
> 目的：把该电源的**使用说明书找齐**
> 结论分档：**【已获取】/【公开可得】/【公开渠道确认拿不到】/【可替代参考】**

---

## 0. 一句话结论

**【已核实】AE 对 Ascent 系列采取"手册只给客户"的策略：官网公开区只有 brochure / datasheet / 白皮书，
没有用户手册、安装手册、接口引脚定义。经 7 条渠道验证，公开网络上不存在 Ascent 的完整说明书。**

⇒ **完整手册必须向 AE 索取。官方入口已找到**：
**`technical.support@aei.com`** —— AE 官网"用户手册"页明确指定此邮箱，并要求**注明 S/N 与 M/N**。

**✅ 铭牌三要素已补齐（2026-09-26 补拍）**：M/N `31520060-330` / S/N `1049374` / Date Code `03/2016`
⇒ **索取所需信息已齐备，可以直接发信。**

**额外收获**：AE 中文站 `advanced-energy.net.cn` 比英文站多出若干中文专题文档，
本次新挖到 **3 份**并已归档（见 §1），其中两份直接关系到"这电源能不能出脉冲"。

---

## 1. 【已获取】本地归档（`设备说明书/`）

| 文件 | 页数 | 内容要点 | 来源 |
|---|---|---|---|
| `AE_Ascent_DC电源_规格书.pdf` | 6 | ★ **含完整 Connectors 表**（Analog Port = 15 V, 37-pin subminiature-D female, isolated）；电气规格；Pulsar 附件说明 | AE 规格书 `Ascent-230-02`（2014） |
| **`AE_脉冲平台_中文.pdf`** | 2 | ★★ **`ZHO-PulsingPlatform-250-02`（2016-03）**：「Ascent® AMS 系列 · **5 kHz 脉冲嵌入标准直流套件中**」；AE 脉冲产品线总览 | AE 中文站 |
| **`AE_AscentAMS_5kHz脉冲功能_中文.pdf`** | 2 | ★ **`ZHO-AscentAMS-5kHz-250-01`（2015-05）**：旗舰 Ascent AMS 推出**嵌入式 5 kHz 输出**，**5 kHz (120 A) / 2 kHz (150 A)** | AE 中文站 |
| **`AE_AscentDMS_中文.pdf`** | 8 | Ascent DMS（双磁控）中文文档 | AE 中文站 |
| `AE_AscentAMS_产品手册_brochure.pdf` | 6 | Ascent AMS 系列产品说明（图片型 PDF，正文不可提取） | AE 官网 getmedia |
| `AE_AscentAMS_数据表_中文.pdf` | 6 | 中文数据表：≤1000 VDC / ≤150 A / 30·40·60 kW；通信口清单；Arc-Sync | AE 官网 getmedia |

> ✅ 铭牌三要素已齐：M/N `31520060-330` · S/N `1049374` · Date Code `03/2016`。
> ⚠️ 更正：本机铭牌标注 **Max Output Voltage = 800 V / Max Output Current = 150 A**，
> 此前文档中按 AMS 系列推的"1000 V / 120 A"**不适用本机**，已改正。

> 注：AE 官网的英文 datasheet 链接（`en-ppg-ascent-ams-data-sheet.pdf`）实际返回的是 brochure 同一文件
> （MD5 均为 `6312e2cd…2751`），已去重，只保留一份。

---

## 2. 【公开渠道确认拿不到】的文档

| 文档 | 为什么重要 | 状态 |
|---|---|---|
| **Ascent DC Power Supply User Manual**（用户手册） | 唯一有完整操作、菜单、故障码说明的文档 | ❌ 公开渠道无 |
| **Analog Port（37 针）逐脚定义** | 决定能不能从电源侧取状态信号 | ❌ 公开渠道无 |
| **Ascent 通信手册**（RS-232/485 / Ethernet 命令集） | 远程控制要用 | ❌ 公开渠道无 |
| **VFP（Virtual Front Panel）软件 + 用户指南** | 官方上位机软件 | ❌ 公开渠道无（需客户账号） |
| **Pulsar™ Pulsing Accessory 手册** | 决定能否让本机输出脉冲 | ❌ 公开渠道无 |
| 服务/维修手册（Service Manual） | 板级维修 | ❌ 一般不外发 |

### 验证过程（已试过的 7 条渠道）

| # | 渠道 | 结果 |
|---|---|---|
| 1 | Google / Bing 关键词（含 filetype:pdf、site: 限定） | 只出规格书与产品页 |
| 2 | manualslib 站内检索 | **无 Ascent**；但有 Pinnacle 手册（见 §3） |
| 3 | manua.ls 站内检索 | 无 |
| 4 | archive.org 全文检索 | 无 |
| 5 | pdf.directindustry.com（AE 全部目录页） | 只有 Ascent AP datasheet 等产品资料 |
| 6 | AE 官网产品页（Ascent / AMS / AP / DMS） | 公开文档仅 brochure / datasheet / 白皮书 / 案例 |
| 7 | AE 官网 support 页 + 站内搜索 | 搜索结果由 JS 渲染，公开区无手册入口（手册在客户登录区） |

> 第三方文档分享站（scribd / dokumen.pub / vdocuments / idoc / studylib / pdfcoffee）也已检索，无 Ascent 手册外流。

---

## 3. 【可替代参考】同代 AE 电源手册

**Advanced Energy Pinnacle User Manual**（文档号 **5702156-E**，2002-11，**212 页**）
在线阅读：`https://www.manualslib.com/manual/968874/Advanced-Energy-Pinnacle.html`

| 章节 | 对本项目的价值 |
|---|---|
| Ch.2 Theory of Operation → Remote Interfaces | 说明 AE 电源的四类接口：User port（模拟/数字）、Serial host port、Active front panel、Remote panel |
| Ch.4 I/O Communication and Control → **User Port / Pin-Description Table**（p.40） | **Table 4-1 User Port Pin Descriptions**。命名规则：`.A` = 模拟信号、`.D` = 数字信号、信号名上加横线 = 低电平有效 |
| Ch.4 → AE Bus (Host) Port / Connector Pin Descriptions（p.86） | 9 针母头 D-sub 引脚定义 + 协议与命令集 |
| Ch.5 Installation → Making Rear Panel Connections（p.156+） | 接地、互锁、输入/输出功率连接、主从配置 |
| Ch.5 → Back Panel Illustration（p.171） | 后面板总览图 |

### ⚠️ 不能直接套用的地方（重要）

| 项 | Pinnacle | **Ascent 60K** |
|---|---|---|
| 模拟/用户口 | **User Port，15 针** D-sub | **Analog Port，37 针** D-sub（隔离） |
| 通信口 | DeviceNet + AE Bus | Ethernet / EtherCAT / Profibus / RS-232/485 / 模拟 |
| 功率级 | 20 kW | **60 kW** |

⇒ **引脚定义不通用。** Pinnacle 手册只能用来理解 AE 的**接口设计习惯与命名规则**，
**不能**照着给它接线。Ascent 的正确引脚定义必须拿到 Ascent 自己的手册。

---

## 4. 索取途径（按推荐顺序）

| # | 途径 | 说明 |
|---|---|---|
| **1** | ★ **AE 官方手册索取邮箱** | **`technical.support@aei.com`** —— AE 官网"用户手册"页明确指定此邮箱，并要求**注明 S/N 与 M/N**。**这是最对口的渠道** |
| 2 | **设备整机厂 / OEM** | 这台电源装在蓝色整机机柜里，是成套设备的一部分。整机厂交付时应附带全套外购件文档 —— 值得先问一句 |
| 3 | **AE 中国区代理** | 如银翼集团（silverwing.com.hk）等 AE 授权代理 |
| 4 | AE 官网客户登录区 | 若有 AE 客户账号，手册在登录后的资源区 |
| — | （参考）手册内容反馈邮箱 | `tech.writing@aei.com` —— 用于对手册内容/编排提意见，**不用于索取** |

### 索取时必须提供的信息（已齐备）

```
产品线：Ascent
型号：Ascent 60K (DC)
M/N：31520060-330
S/N：1049374
Date Code：03/2016
WO#：101288862
需求：User Manual / Installation Manual（含 Analog Port 37-pin 引脚定义）
```

> ✅ 铭牌特写已补拍（2026-09-26），三要素齐备 —— **可直接发信**。

### 索取话术（已填好实际信息，可直接复制）

> 主题：Request for Ascent 60K (DC) User Manual — M/N 31520060-330 / S/N 1049374
>
> 您好，
> 我们实验室一台 Advanced Energy **Ascent 60K (DC)** 直流电源需要配套技术文档。
> 铭牌信息：**M/N `31520060-330`，S/N `1049374`，Date Code `03/2016`，WO# `101288862`**。
>
> 请协助提供以下文档的电子版：
> ① Ascent DC Power Supply **User Manual**（用户手册 / 安装与操作手册）；
> ② **Analog Port（37-pin D-sub）** 的引脚定义与接线图；
> ③ 通信接口手册（RS-232/485 与 Ethernet 命令集）；
> ④ **VFP (Virtual Front Panel)** 软件及用户指南；
> ⑤ 若本机配置了脉冲输出（embedded pulsing / Pulsar™），请提供其说明及**脉冲模式下的同步输出信号定义**。
>
> 另外想确认一个问题：**该机在脉冲输出模式下，是否有对外提供同步（sync/trigger）信号的端口或引脚？**
> 我们需要用它去同步一台时间分辨光子计数器。
>
> 谢谢。

---

## 5. 建议索取的文档清单（打勾用）

- [ ] ① Ascent DC Power Supply User Manual（用户手册 / 安装与操作手册）
- [ ] ② Ascent Analog Port（37-pin D-sub）引脚定义与接线图　← **本项目最需要**；并**追问"脉冲模式下有无同步输出"**
- [ ] ③ Ascent 通信手册（RS-232/485 / Ethernet 命令集）
- [ ] ④ VFP (Virtual Front Panel) 软件及用户指南
- [ ] ⑤ Pulsar™ Pulsing Accessory 手册（若本机已带嵌入式脉冲则不必）
- [ ] ⑥ Ascent 服务/维修手册（可选）
- [x] ⑦ 铭牌信息　**已完成 2026-09-26**：M/N `31520060-330` · S/N `1049374` · Date Code `03/2016` · WO# `101288862`

---

## 6. 关联文档

| 文件 | 说明 |
|---|---|
| `电源_Ascent60KDC_触发能力核查.md` | 本电源能否触发 SR430 的核查（结论：无同步输出口，触发不了） |
| `设备说明书/` | 全部设备手册归档目录（8 份 + 本次新增 3 份 AE 文档） |
| `.workbuddy/memory/2026-09-26.md` | 本日工作日志 |
