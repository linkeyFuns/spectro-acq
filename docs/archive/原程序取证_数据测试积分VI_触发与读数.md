# 原程序取证：`数据测试（积分）.vi` 到底配不配 SR430

日期：2026-09-23　触发人：fun（提问"是不是应该先确认这个原程序有可能不是搭配 SR430 使用的"）
取证对象：`LAB_src/LAB/2011andorSR430积分/数据测试（积分）.vi`（即截图里那个带"扫描设置"面板的 VI）

结论一律分三档：**【已证实】/【强推断】/【不确定】**。

---

## 0. 一句话结论

**【已证实】原程序确实配 SR430，而且它就是一个波长扫描程序。**
"原程序可能不配 SR430""原程序没扫过波长"这两种猜测，均作废。

但 fun 的怀疑并非无的放矢——**取证后发现我此前对"旧程序为什么快"的解释（连续 slew）多半也是错的**，见 §2。

---

## 1. 已证实（可复现，证据出自 VI 的 LabVIEW 链接信息，明文可读）

`数据测试（积分）.vi` 引用 **31 个子 VI**：

| 类别 | 数量 | 子 VI |
|---|---|---|
| SR430（VISA / GPIB） | 11 | `initialize` `init` `clear` `start` `pause` `read_bindata` `STB` `set_bin_width` `set_bins_per_record` `set_records_per_scan` `set_trigger_offset` |
| SR430_232（RS232） | 7 | `clear` `pause` `set_bin_width` `set_bins_per_record` `set_records_per_scan` `set_trigger_offset` `start` |
| Shamrock（单色仪） | 9 | `Initialize` `Get Number Devices` `Get Serial Number` `Get Wavelength` `Get Grating` `Set Wavelength` `Set Grating` `Set Auto Slit Width` `Set Flipper Mirror` |
| 数学 / 绘图 | 2 | `Numeric Integration`（`1D Numeric Integration`）、`Plot Helper` |

由此得到的事实：

1. **两套 SR430 驱动并存** ⇒ 界面可选 GPIB 或串口，与 `硬件配置.vi` 的"仪器端口选择 / GPIB端口 / RS232端口"一致。
   运行期也验证过：点「连接SR430」后进程模块里出现 `NiVi488.dll` + `GPIB-32.DLL`。
2. **面板参数即 SR430 参数**：门宽 = `BWTH`（bin 宽度档位）、记录长度 = `BREC`（bins per record，1K 为增量）、
   扫描次数 = `RSCN`（records per scan）、触发偏置 = `BOFF`。四个全部对得上。
3. **"积分"两个字的来源找到了**：它读回 1024 个 bin 后调 LabVIEW 的 `Numeric Integration` 做**数值积分（求和）**
   ⇒ 与我们的 Σbin 完全同义。它**不是**"多记录累加平均"，也不是硬件 area 读数。
4. **它是波长扫描（混证级）**：
   - 【已证实·二进制】实际调用 `Shamrock Set Wavelength` / `Set Grating` / `Set Auto Slit Width` / `Set Flipper Mirror`
     （主 VI 二进制明文引用 + 导出 HTML 层次结构段文本双重印证）。⇒ 程序确实在逐点挪单色仪波长。
   - 【用户陈述·模型未独立验证】前面板有「起始波长 / 扫描步长 / 截止波长 / 扫描次数 / 扫描模式选择 / 门宽 / 记录长度 / 触发偏置」，
     由 fun 看界面口述（"原程序扫描模式设置有起始和终止波长"）。这些**不在二进制明文区**，也**不在导出 HTML 文本里**
     （HTML 只包 PNG），故归为用户陈述，可信但不计入我的独立证据。

**工程归属**：`数据测试（积分）.vi` 已列为 `2011andorSR430积分/寿命测量.lvproj` 的工程项（"我的电脑"下，共 3 处引用）
⇒ 属交付程序的一部分，不是随手写的测试 VI。

**全工程仪器清单（排除"它其实配别的探测器"）**：
对 `LAB_src` 全部二进制做型号搜索，**搜不到** SR400 / SR250 / SR245 / SR830 / boxcar / DAQmx / nidaq / MCC / Keithley 的任何痕迹。
整个系统只有：Shamrock（`atshamrock.dll` + `ShamrockCIF.dll`）、SR430（GPIB 或 RS232）、GPIB-USB-HS。

---

## 2. 强推断：旧程序"快"的根因更可能是**外部触发累加**，不是连续 slew

【强推断，条件：旧程序确实比我们快】
旧面板有「扫描次数」= `RSCN`。SR430 的 `RSCN > 1` 时是**内部累加**语义：一次上膛（`SSCN`）后，
每来一个触发就攒一条记录，攒满 N 条再读一次。若旧程序真是每点 ~1.5 秒级的快，那它的触发
**只可能主要来自 SR430 后面板 TRIGGER 输入口的外部硬件脉冲**（HiPIMS 电源同步输出 / 函数发生器）——
因为若触发要 PC 逐发用 AUX1 造，N 条就要 N 次命令往返，快不起来。

对照我们现状（`py32/sp_worker.py`）：

| | 旧程序（推断） | 我们 `do_scan`（现状） |
|---|---|---|
| 触发来源 | 外部硬件脉冲 → TRIGGER 输入 | PC 用 AUX1 自造脉冲 → TRIGGER 输入 |
| 每点上膛次数 | 1 次（`SSCN`） | 每点 `CLRS`+`SSCN` 重来（≈1.05 s） |
| `RSCN` | = 面板"扫描次数"（如 1000） | 1 |
| 每点 PC 往返 | 少 | 十余次 |
| 光栅 | 逐点设波长 | 逐点设波长（同） |

⇒ **差距在触发源与上膛次数，不在仪器本身**。我此前主推的"连续 slew 架构"目前**没有证据支持**（旧程序面板就是逐点 起始/步长/截止，不是 slew）。
【不确定】旧程序是否也用了 AUX1 软触发，见 §3。

---

## 3. 不确定 / 不要当证据用

- **"旧驱动没有 AUX1 能力"——不成立，勿引用。**
  用字节计数（`b'AUX'` / `b'BINA'` / `b'RSCN'` / `b'BWTH'`）判断"驱动里有没有某条命令"是**无效方法**：
  实测这些计数在旧 VI 里**全为 0**，连确定存在的 `BINA` / `RSCN` / `BWTH` 也是 0
  ⇒ 已证**块图内的命令字符串根本没有以明文存储**。
  **机理（2026-09-23 晚经 COM 坐实）**：块图以**压缩**形式存于 `.vi` 二进制，Plain `grep` 自然全 0；
  而且 LabVIEW 的 ActiveX 接口也不暴露块图对象树（`_IVI` 仅 88 个前面板/运行属性，无 `BlockDiagram`/`AllObjects`），
  所以命令常量**既 grep 不到、也 COM 抽不出**，只能读 `PrintVIToHTML` 导出的 PNG（多模态/人眼）。
  子 VI 清单里确实没有专门的"设置 AUX 输出"子 VI，但存在通用命令发送 VI
  （`SR430Driver_SR430_transaction.vi`、`SR430_232发送读取字符串.vi`），因此**不能断言**旧程序没用 AUX1。
- **面板控件中文标签与「扫描模式选择」下拉项读不出来。** VI 里控件标签未以 GBK / UTF-8 / UTF-16 明文存储
  （只有 VI 名、子 VI 名、字体名如"微软雅黑"能命中）。想看下拉项有哪些模式，只能人眼看界面截图。
- **旧程序是否真的比我们快**：目前只有 fun 的印象，没有实测秒表数据。§2 全部推理都挂在这个前提上。

---

## 4. 两条独立的提速线索（互不冲突，均可单独验证）

**A. 触发架构**（对应 §2）：恢复一个外部触发源（函数发生器 1 Hz–2 kHz TTL，或 HiPIMS 电源同步输出，幅度 ≥100 mV、脉宽 ≥10 ns），
把 SR430 设成 `RSCN = N`，一次上膛让硬件自己累加，省掉每点 1.05 s 重上膛，也免去 PC 逐发脉冲。

**B. 读数方式**（与架构无关，可立刻验）：
旧驱动名字叫 `read_bindata`（**binary** data），而我们 `py32/sp_worker.py` 的 `_read_bina` 用的是 **ASCII `BINA?`**
（每值约 14 字符 → 1024 bin ≈ 14 KB，实测固定 **2.52 s**，占每点 6.7 s 的 38%）。
SR430 的 `BINB?` 返回**二进制**（1024 × 2 B = 2 KB），传输量约 1/7 ⇒ 有希望把这一步砍到 ~0.4 s 级。
（注：纯 GPIB 传 2 KB 通常远快于 2.52 s，所以这 2.52 s 里可能还含仪器格式化 ASCII 的开销；BINB? 恰好能绕开格式化。）

---

## 5. 待现场验证清单（按成本从低到高）

1. **读数计时对比**（约 10 分钟，无风险）：真机上分别计时 `BINA?` 与 `BINB?` 读 1024 bin，各 3 次取均值。
   工具可写一个只读小脚本，采完即 `AUX1 0`，不动任何模式参数。
2. **架构判定**（约半小时，决定性）：
   开原程序 → 硬件配置里「连接SR430」→ 数据测试（积分）里把**扫描次数设 1000**、记下门宽档位与记录长度
   → 跑一段短扫（例 300→310 nm / 5 nm）→ **秒表记每点秒数** → 关程序 → `py32\python.exe py32\sr430_readonly.py` 读快照。
   - 若 `RSCN` = 1000 且每点 ~1.5 s ⇒ 确认"一次上膛 + 外部触发累加"架构，提速要点 = **找触发源**
   - 若 `RSCN` = 1 或每点也 ~7 s ⇒ 旧程序并不快，"旧程序快"的印象需重新核对
3. **面板截图**（1 分钟）：把「扫描模式选择」下拉展开截图 → 确认到底有哪些模式项（这是唯一能读面板项的办法）。

---

## 7. 本机 LabVIEW 直接查证（2026-09-23 晚）：能导出块图，但抽不到命令常量

fun 指出"本机装有 LabVIEW" → 改用本机真实 LabVIEW（COM `PrintVIToHTML`）直接渲染块图，
而非继续猜二进制。成果在 `VI块图导出/`（主 VI 60 页块图 + 前面板 + 层次结构 + 7 个子 VI）。

**已坐实（可复现）**：
1. **COM 导出可用**：`dynamic.Dispatch('LabVIEW.Application')` → `GetVIReference(反斜杠路径)` →
   `PrintVIToHTML(..., format=4)` 成功产出 HTML+PNG。工具见 `tools/lv_export_diagram.py`
   （已固化 5 个坑：残留进程 / 首调 6538 / 反斜杠路径 5507 / gencache 污染 / 相对目录 5618）。
2. **子 VI 清单双重印证**：导出 HTML 的"层次结构"段**含子 VI 路径文本**（grep 得
   `Numeric Integration.vi`×6、各 `SR430Driver_*` / `Shamrock *`×3），与主 VI 二进制 grep 的 31 个子 VI
   完全一致 ⇒ 调用关系铁证。
3. **ActiveX 不暴露块图脚本（新死胡同，已闭环）**：对 VI 对象 `EnsureDispatch` 后 `dir` 仅 88 个成员，
   全是前面板/运行选项类，**无 `BlockDiagram`/`Open`/`AllObjects`** ⇒ 不能程序化遍历块图常量。
   配合"块图在 .vi 里是压缩存储"，解释了 §3 的"字节计数全 0"——**命令字符串既 grep 不到、也 COM 抽不出**。

**因此以下三项仍是【不确定】，仅能从命名/结构推断，未经命令字符串级实证**：
- `read_bindata.vi` 发 `BINB?`（二进制 2048 B）还是 `BINA?`（ASCII ~14 KB）？
  → 子 VI 命名为 `read_bindata`（binary），且 **RS232 家族（`SR430_232_*`）根本没有 `read_bindata`**
  （只有 VISA 家族有）⇒ **强推断**它走二进制 `BINB?`，但这只是命名证据，不是命令字符串证据。
- `set_records_per_scan.vi` 的上限常量 65535？→ 仅从 `RSCN` 语义推断，未看块图常量。
- 「扫描模式选择」的下拉项（含用户说的"3D模式"）？→ 块图 PNG 里有，但模型读不了 PNG，
  只能由 fun 看界面或后续用多模态模型读 `VI块图导出/` 的 PNG 确认。

**下一步二选一（不阻塞当前结论）**：
- 让 fun/多模态模型看 `VI块图导出/bd_fmt4_Complete.html` 及其 `images/*.png`（最快，1 分钟）；
- 或开 LabVIEW 的 VI Server TCP（端口 3363 + Scripting 权限）走原生对象树抽取命令常量（复杂，一般不必）。

---

## 6. 更正史（不静默覆盖）

| 时间 | 原说法 | 更正 |
|---|---|---|
| 本日早些 | AI："原 LabVIEW 没有波长扫描" | **错**。据 fun 提供的面板"起始/终止波长"设置纠正：确有波长扫描。 |
| 更早（选型文档 line 46） | "`数据测试（积分）` = 单点采集 + 3D 曲面显示" | **错**。实为**波长扫描** + 2D 光子数–波长图（3D 绘图类库是同工程里 3DMathPlot 依赖，不属本 VI 主图）。 |
| 本日 | AI："积分 = 多记录累加平均" | **不准**。实为读回 1024 bin 后做 `Numeric Integration` 数值积分求和。 |
| 本日 | AI："旧驱动没有 AUX1/输出脉冲能力" | **降级为不确定**。依据的字节计数法已证无效（见 §3）。 |
| 本日 | AI："旧程序快是因为连续 slew" | **降级**。面板是逐点 起始/步长/截止，无 slew 证据；更可能是外部触发累加（§2）。 |
