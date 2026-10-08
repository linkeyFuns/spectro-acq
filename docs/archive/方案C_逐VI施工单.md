# 方案 C 逐 VI 施工单(9 个必需 VI)

> 2026-09-17 · 执行前提:LabVIEW 2011 SP1(本机 `C:\LabVIEW2011\LabVIEW.exe`)、光谱仪已连本机(FTDI 正常)
> 本单只覆盖**现场运行路径真正调用的 9 个 VI**;其余 23 个(仅厂商演示程序引用)P0 不需要。

## 当前状态(2026-09-17 23:10)

- ✅ 前置已就位(dll 已拷入 user.lib,CLFN 配置已核实)
- ⏸ **真机基准值表待生成**:23:08 跑 `py32\golden_9funcs.py` 时仪器未被检测到(`GetNumberDevices` 返回 0,后续调用返回 `20266 = SHAMROCK_P1INVALID`)。
  - 已用原脚本 A/B 对照,结果相同 → **不是 dll 目录的问题,是仪器当前不在 USB 上**(18:08 时还正常,SR-2357)。
  - 处理:确认光谱仪**通电 + USB 插好**(必要时重新拔插/断电重启),再跑 `py32\python.exe py32\golden_9funcs.py` 生成基准值表。
  - 建 VI 本身**不需要**仪器在线,只有验证步骤需要。

## ★ 推荐路线:先用「Import Shared Library 向导」自动生成(比纯手工快很多)

LabVIEW 自带 **Tools → Import → Shared Library(.dll)**,能把 dll 的函数**自动包装成 VI**,每个生成的 VI 里就是一个已配好参数的 CLFN——**省掉最容易出错的手工类型映射**(即风险 R2/R3 基本归零)。

### 逐页操作(共 9 页)

> 你的 LabVIEW 是**中文版**(注册表 `Language=ChineseS`),页面标题会是中文,大概率是:
> **指定创建或更新模式 → 选择共享库和头文件 → 配置包含路径和预定义符号 → 选择要转换的函数 → 配置项目库设置 → 选择错误处理模式 → 配置 VI 和控件 → 生成摘要 → 生成进度/完成**。
> 找不到对应页就把当前页截图发我,我指给你点哪。

| # | 页面 | 怎么填 |
|---|---|---|
| 1 | **Specify Create or Update Mode** | 选 **Create VIs for a shared library**(为共享库创建 VI) |
| 2 | **Select Shared Library and Header File** | Shared Library File = `C:\LabVIEW2011\user.lib\ShamrockCIF\ShamrockCIF.dll`<br>Header (.h) File = `C:\LabVIEW2011\user.lib\ShamrockCIF\ShamrockCIF_wizard.h`(⚠️ **不要选原始 `ShamrockCIF.h`**)<br>**"Shared library file is not on the local machine" 复选框保持不勾** |
| 3 | **Configure Include Paths and Preprocessor Definitions** | **全部留空**(清理过的头文件不需要任何 include/宏) |
| 4 | **Select Functions to Convert** | 点 **Check All** 全选(推荐,一次拿全 32 个);若某函数左边出现**黑色 X 图标**,点它看原因——用清理过的头文件应没有 X |
| 5 | **Configure Project Library Settings** | Project Library Name (.lvlib) = **`ShamrockCIF`**<br>Project Library Path = `C:\LabVIEW2011\user.lib\ShamrockCIF`(⚠️ **不要用默认的 `labview\user.lib\ShamrockCIF`**,那会进 LabVIEW 主目录而不是我们的目录)<br>"Copy the shared library file to the destination directory" 勾不勾都行(已在目标目录) |
| 6 | **Select Error Handling Mode** | 下拉选 **None**(无错误处理)。⚠️ **千万别选 "Simple Error Handling" / "Function Returns Error Code"**——那是"返回非 0 即错误",而本 dll **成功码 = 20202**,会把成功全判成错误。选修好 None 后,自己加"≠20202 才报错" |
| 7 | **Configure VIs and Controls** | **★ 这里可以直接改名**:左侧选一个 VI → 右侧 **Name and Description** 标签 → 把 `ShamrockGetGrating` 改成 `Shamrock Get Grating`(**带空格,与工程引用完全一致**)。能在这里改就最省事(库里记录会同步更新)。<br>同一页也可核对各参数的 Input/Output 方向 |
| 8 | **Generation Summary** | 核对一遍,不对就 Back |
| 9 | **Generation Progress → Finish** | 勾上 **Open the generated library** + **View the report**,点 Finish。**report 里应显示 0 error 0 warning** |

> **重要**:向导会自动创建 **`ShamrockCIF.lvlib`**(第 5 页的名字)——**正是工程缺的那个文件**。所以这一步同时解决了"缺 lvlib"和"缺 32 个 VI"两件事。

**如果改名没在第 7 页改完**(或向导不允许名字带空格):
- **首选**:在 LabVIEW 的「项目浏览器」里右键 VI → **Rename**(这样会同步更新 lvlib 里的记录,不会断链)
- **备选**:直接跑 `rename_vi.bat` 改盘上文件名 —— ⚠️ 但**这会和 lvlib 记录不一致**,需要用脚本同步改 lvlib XML。**别自己乱跑,把生成的目录告诉我,我来一次性改两边**(改文件名 + 同步 lvlib),保证一致

**为什么要用 `ShamrockCIF_wizard.h` 而不是原头文件**(已备好,就在 dll 同目录):

| 原 `ShamrockCIF.h` 的问题 | wizard 版的处理 |
|---|---|
| `#pragma hdrstop`(Borland 专有) | 删除 |
| `#include "windows.h"` | 删除(头文件已自足) |
| `extern "C"` / `#ifdef linux` 条件块 | 删除 |
| `int &x1` C++ 引用参数(2 个函数) | 改为 `int *x1` 指针 |
| **11 个函数 dll 根本没导出**(FocusMirror 系列、`*DetectorOffsetEx`、`FlipperMirrorPosition`、`PixelCalibrationCoefficients`) | 已注释掉并标注,避免向导为不存在的函数生成 VI 而报错 |

→ 清理后剩 **69 个有效原型**(dll 共 70 个导出),向导可无报错地全部生成。
→ 这意味着**一次生成就能覆盖全部 32 个缺失 VI**(不止 P0 需要的 9 个),顺带解决演示程序的依赖。

### 向导的三个坑(每个都会让你白干一轮)

| 坑 | 症状 | 正确做法 |
|---|---|---|
| **① 默认输出路径** | 生成到了 `C:\LabVIEW2011\user.lib\ShamrockCIF` 以外的地方 | 第 5 页手动改 Path |
| **② 错误处理模式** | 每次调用都报错,错误码写着 20202 | 第 6 页选 **None**;之后自己加"≠20202 才报错" |
| **③ 事后搬运/改名** ⚠️ **实测踩过** | 弹出「**`ShamrockCIF_gen.lvlib:xxx.vi` 位于预期路径,但不属于 `ShamrockCIF.lvlib` 的一部分**」 | **不要事后搬文件夹、也不要事后改 lvlib 文件名**。VI 文件内部记着"我属于哪个库",手工搬改不掉这条记录。**库名与生成路径必须一次到位**(第 5 页就填对) |

> **③ 的教训(2026-09-18 实测)**:先后用脚本把 `ShamrockCIF_gen\VIs\*` 搬到 `ShamrockCIF\`、把 `ShamrockCIF_gen.lvlib` 改名为 `ShamrockCIF.lvlib` 并修正了库内全部 URL —— 库本身没问题,但**每个 VI 内部仍声明自己属于 `ShamrockCIF_gen.lvlib`**,打开时弹出归属不符的提示(69 个 VI 会弹 69 次)。
> **唯一干净的解 = 重跑向导,第 5 页直接把库名填 `ShamrockCIF`、路径填最终目录。** 弹"文件夹非空"点是/确定继续即可(目录里只有 dll、头文件、脚本,不会冲突)。

生成后还要做的一步(省不掉):**调连接器端子** —— 按本文档"步骤 2"各表的端子序,把前面板控件连到连接器窗格(向导给的端子顺序与工程期望的不一定一致,这是唯一必须手工核对的地方)。

> 手工建 VI 的老路线仍然有效,作为向导解析失败时的兜底。

## 离线冒烟基准表(仪器不在也能验)

仪器不在时也能验证 VI 建得对不对——**无设备时 dll 对需要 device 索引的函数统一返回 `20266`(SHAMROCK_P1INVALID),而不依赖索引的 Initialize/GetNumberDevices 仍返回 `20202`**。实测值:

| # | 函数 | 离线返回码 | 判读 |
|---|---|---|---|
| ① | ShamrockInitialize | **20202** ✓ | 应成功 |
| ② | ShamrockGetNumberDevices | **20202** ✓(值=0) | 应成功,设备数为 0 —— ⚠️ **必须同一会话里先跑过 ①**,否则返回 **20275**(NOT_INITIALIZED) |
| ③ | ShamrockGetSerialNumber(0) | **20266** · | 预期"无设备" |
| ④ | ShamrockGetGrating(0) | **20266** · | 预期"无设备" |
| ⑤ | ShamrockGetWavelength(0) | **20266** · | 预期"无设备" |
| ⑥ | ShamrockSetWavelength(0,300) | **20266** · | 预期"无设备",不下发指令 |
| ⑦ | ShamrockSetGrating(0,1) | **20266** · | 预期"无设备",不转转塔 |
| ⑧ | ShamrockSetAutoSlitWidth(0,1,10) | **20266** · | 预期"无设备",不动狭缝 |
| ⑨ | ShamrockSetFlipperMirror(0,0,0) | **20266** · | 预期"无设备",不动摆镜 |

**错误码速查**(头文件 `ShamrockCIF.h` 明确定义):

| 码 | 名称 | 含义 |
|---|---|---|
| 20202 | `SHAMROCK_SUCCESS` | **成功**(不是 0!) |
| 20201 | `SHAMROCK_COMMUNICATION_ERROR` | 通信错误(检查 USB / FTDI 驱动 / 仪器是否通电) |
| 20266–20270 | `SHAMROCK_P1..P5INVALID` | 第 N 个参数无效(无设备时通常报 20266) |
| **20275** | `SHAMROCK_NOT_INITIALIZED` | **还没调用 Initialize 就调用了业务函数** → 先跑 `Shamrock Initialize.vi` |
| 20292 | `SHAMROCK_NOT_AVAILABLE` | 该功能在此硬件上不存在 |

> **实测结论(2026-09-18)**:直接单跑 `Shamrock Get Number Devices.vi` 得到 **20275** —— 这恰好证明 **CLFN 配置正确**(调用约定 stdcall、参数类型都对,否则会崩溃或返回垃圾值),只是缺了初始化步骤。同一 LabVIEW 会话里 dll 只加载一次,**先跑 Initialize,再跑业务函数**,初始化状态会保持。

**判读规则**:返回码符合上表 → CLFN 的参数类型/传递方式**没配错**,可以继续;**返回其它码或直接崩溃** → 类型配错(最常见:该用 Pointer 的用了 Value、缓冲区没预分配),回去核对参数表。
脚本:`py32\python.exe py32\offline_smoke.py`(已实跑验证,可随时重跑)。

> 这套只能证明"不崩、类型对",**真值验证必须等仪器回来**(序列号 SR-2357、设备数 1、设 1 读 1、设 500 读 500.00)。

## 怎么在 LabVIEW 里单独跑一个 VI 验证(离线也能跑)

**⚠️ 顺序很重要**:`Initialize` 必须**先跑**,否则业务函数统一返回 **20275 (NOT_INITIALIZED)**。同一 LabVIEW 会话里 dll 只加载一次,先跑一次 Initialize,后面所有验证都能用。

1. LabVIEW → **文件 → 打开**,路径:
   `C:\LabVIEW2011\user.lib\ShamrockCIF\VIs\Shamrock Initialize.vi`
2. **Ctrl+E** 到前面板 → 点**运行箭头 ▶** → 看 `function return` = **20202**
   (Ini Path 留空即可 —— 空串等于"用默认配置")
3. 再打开要验证的 VI 跑(顺序见下表)

**判读(仪器不在时的预期)**

| VI | 预期结果 | 说明 |
|---|---|---|
| `Shamrock Get Number Devices.vi` | **返回码 20202,数值 = 0** | 成功码对 + 参数类型对 → CLFN 配置全对 |
| `Shamrock Get Grating.vi` | 返回码 **20266** | 无设备时的正常错误码 |

**三种异常怎么判断**

| 现象 | 含义 | 处理 |
|---|---|---|
| **LabVIEW 直接崩掉** | 调用约定被当成 cdecl(该用 stdcall) | 打开框图里的 CLFN 节点 → 双击 → Calling Convention 改 **stdcall (WINAPI)** |
| **弹"找不到 ShamrockCIF.dll"** | dll 路径解析失败 | 告诉我们,在 CLFN 里把库路径改成绝对路径 |
| **运行箭头是断的(灰色/断裂)** | VI 自身有问题 | 截图发我 |
| **返回值不是 20202/20266** | 类型映射可能有偏差 | 记下实际值发我 |

> 离线只能证明"不崩、类型对";序列号、光栅号这些**真值必须等仪器回来**(见 `py32\golden_9funcs.py`)。

## 步骤 6:语义核对与对照验证(重建版 ≠ 原件,必须验)

⚠️ **必须说清楚**:这份 69 个 VI 是**从 dll 重新生成**的,不是原件。
"零断线 + 编译通过 + 能启动"只证明**结构和链接正确**(端子序号/类型对得上、引用能解析),
**不证明内部逻辑与原版完全相同**。

原版 VI 里若做过额外处理,我们这版可能没有:
- 单位换算(如界面用别单位、内部换成 SDK 的 nm)
- 参数夹取/默认值填充
- 读取某个 ini/配置文件
- 字符串缓冲区按特定长度分配
- 把 dll 返回码翻译成别的错误码

> 已尝试"拿原版 exe 做字符串差分"来找这类差异 —— **不可行**:LabVIEW 把 VI 压缩存放在 exe 里,
> 提取不出可读字符串(全是噪声)。所以只能靠下面的核对与实测。

### A. 逐端子语义核对(不用仪器,约 30 分钟)

在 LabVIEW 里打开 `数据测试（积分）.vi` 与 `硬件配置.vi`,对每个 Shamrock 节点,看**每个端子接的是什么**:

| VI | 端子 | 预期语义 | 核对要点 |
|---|---|---|---|
| Shamrock Initialize | IniPath | 初始化路径 | 空串 = 用默认。⚠️ 若原版是"内部写死 ini 路径",调用点不该接线 |
| Shamrock Get Number Devices | nodevices out | 设备台数 | 应 = **1**(本机一台 SR-2357) |
| Shamrock Get Serial Number | device | 设备索引 | 应恒为 **0** |
| | serial out | 序列号字符串 | ⚠️ **缓冲区**:若真机跑出现乱码/崩溃,就是缓冲区长度问题 |
| Shamrock Get / Set Grating | device | 设备索引 | 恒为 0 |
| | grating | 光栅号 | ⚠️ **基数**:SDK 是 **1-based(1..n)**。看调用点常量是 1/2 还是 0/1 |
| Shamrock Get / Set Wavelength | wavelength | **nm**(SGL) | ⚠️ **单位**:SDK 用 nm;若界面单位不同,原版可能做过换算 |
| Shamrock Set Auto Slit Width | index | 狭缝索引 | 侧入=1 / 直入=2 / 侧出=3 / 直出=4(SDK 常量) |
| | width | **µm**(SGL) | 范围 10–2500 |
| Shamrock Set Flipper Mirror | flipper | 摆镜编号 | 入口=1 / 出口=2(SDK 常量) |
| | port | 光路 | **0 = 直通 / 1 = 侧出** |

**判据**:每根线的"来源控件标签"和"端子语义"要能对上常识。对不上 → 记下来,可能要改重建 VI。

### B. 三个高风险点

1. **字符串输出**(`Shamrock Get Serial Number.vi`、`Get Grating Info.vi` 的 Blaze)——
   向导可能用 String 类型而非预分配 U8 数组 → 缓冲区长度不知够不够
2. **Initialize 的 IniPath** —— 原版可能不暴露此参数
3. **索引基数与单位** —— 原版若有换算,我们这版没有

### C. 对照验证(仪器回来后)

1. 先跑 Python 基准值表:`py32\python.exe py32\golden_9funcs.py`(序列号 SR-2357 / 设备数 1 / 设 1 读 1 / 设 500 读 500.00)
2. 在 LabVIEW 里逐个跑对应 VI,值必须与基准一致
3. **原版对照实验**(最关键):用**原版 exe** 做一组动作(设波长 500、切光栅 2、设狭缝 10µm),
   记录仪器状态;再用**新版 exe** 做同样动作,状态必须完全一致
4. 现场跑一张谱,与历史数据趋势对比(终极判据)

### D. 发现差异怎么办

- 差异定位到某个 VI → 在**重建的那个 VI** 里补上对应处理(LabVIEW 改一个,所有调用点受益)
- 若 Zolix 拿到原件 → 直接替换回来对比(定制 dll 我们留着,环境一致)

### E. 已被证明"无误"的部分(可放心)

| 项 | 证据 |
|---|---|
| 32 个引用的名字逐字存在 | 目录核对 |
| 库名/路径与工程引用一致 | 无「查找文件」弹窗 |
| 端子序号与类型对得上 | 错误列表 **0 错误 0 警告** |
| 全部引用可解析 | **编译成功**(编译会强制解析所有引用) |
| 能启动、界面正常 | 子窗口 `寿命测量程序（积分）.vi` |
| 调用约定与参数类型正确 | 离线冒烟:Initialize → **20202** |

## 已完成的前置(我做的)

- ✅ 建目录 `C:\LabVIEW2011\user.lib\ShamrockCIF\`
- ✅ 拷入 Zolix 定制 dll:`ShamrockCIF.dll`(35,328 B)+ `atshamrock.dll`(236,032 B)——与工程内版本逐字节一致,**不要用 Andor 官方版(39,936 B)**
- ✅ 9 个函数的导出装饰名与参数个数已从 dll 导出表核实(stdcall,`@N = 4×参数个数`)

---

## 步骤 0:建库 `ShamrockCIF.lvlib`(GUI)

1. LabVIEW → **File → New → Empty Project Library**
2. 在其中新建 9 个 VI(名字见下表,**逐字一致,含空格**)
3. 存为 `C:\LabVIEW2011\user.lib\ShamrockCIF\ShamrockCIF.lvlib`,9 个 VI 保存在同目录

> 为什么要库:工程引用的是 `ShamrockCIF.lvlib` 成员。不放库里,主 VI 打开时会有"找不到库"告警(通常仍能跑,但不干净)。
> 备选:若嫌建库麻烦,可先只放 9 个独立 VI,能跑通再补建库。

## 步骤 1:CLFN 通用配置(9 个 VI 都一样)

放 Call Library Function Node:Block Diagram → **Connectivity → Libraries & Executables → Call Library Function**
右键节点 → **Configure**:

| 项 | 设置 |
|---|---|
| Library Name or Path | `C:\LabVIEW2011\user.lib\ShamrockCIF\ShamrockCIF.dll`(绝对路径) |
| Function Name | 下表中的**导出装饰名**(如 `_ShamrockGetGrating@8`) |
| Calling Convention | **stdcall (WINAPI)** |
| 返回类型 | Numeric → **Unsigned 32-bit Integer** |
| 线程 | **Run in UI thread**(仪器 dll,防并发冲突;调用频率低,不影响性能) |

**统一的错误处理逻辑**(每个 VI 都一样):
```
CLFN 返回值(U32) ──► 与常量 20202 比较
  ├─ 相等(成功)→ error in 直连 error out
  └─ 不等(失败)→ status=TRUE, code=返回值(转 I32), source="Shamrock XXX.vi: <函数名> 返回 <值>"
```
⚠️ **成功码是 20202,不是 0。返回 0 代表出错。**

**端子序统一建议**:左上 `device`(若有)→ 其右为输入参数 → 左下 `error in`;右上为输出 → 右下 `error out`(LabVIEW 惯例,与原版最接近,减少重连工作量)。

---

## 步骤 2:9 个 VI 逐张表

### ① Shamrock Initialize.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockInitialize(char * IniPath);` |
| 导出名 | `_ShamrockInitialize@4`(1 参数) |
| CLFN 参数 | `IniPath`:String / **C String Pointer** / 输入 |
| 前面板 | `Ini Path`(字符串,默认值空串 `""`)+ error in/out |
| 端子 | (Ini Path, error in) → (error out) |
| 说明 | 空串 = 用默认初始化;主 VI 若没给路径就默认空串 |
| 真机验证 | 返回 20202;随后 Get Number Devices 必须返回 **1** |

### ② Shamrock Get Number Devices.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockGetNumberDevices(int *nodevices);` |
| 导出名 | `_ShamrockGetNumberDevices@4` |
| CLFN 参数 | `nodevices`:Numeric **I32** / 传递 = **Pointer to Value** |
| 端子 | (error in) → (Number of Devices, error out) |
| 真机验证 | = **1**(本机只接一台 SR-2357) |

### ③ Shamrock Get Serial Number.vi ⚠️ 唯一有字符串输出
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockGetSerialNumber(int device, char *serial);` |
| 导出名 | `_ShamrockGetSerialNumber@8` |
| CLFN 参数 | `device`:I32 / Value;`serial`:**Array** → Unsigned 8-bit Integer / 1 维 / **Array Data Pointer** |
| 前面板 | `device`(I32,默认 0)、`Serial Number`(字符串显示)、error in/out |
| 框图 | `Initialize Array`(长度 **128**,元素 0,类型 U8)→ 接 `serial` → 输出数组 → `Search 1D Array` 找第一个 `0` 的索引 n → `Array Subset`(0,n)→ `Byte Array To String` |
| ⚠️ 为什么不用 String 类型 | 直接选 String 会因缓冲区长度 0 导致 dll 越界写 → LabVIEW 崩溃。必须预分配 U8 数组 |
| 真机验证 | = **"SR-2357"** |

### ④ Shamrock Set Grating.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockSetGrating(int device, int grating);` |
| 导出名 | `_ShamrockSetGrating@8` |
| CLFN 参数 | `device`:I32/Value;`grating`:I32/Value |
| 端子 | (device, grating, error in) → (error out) |
| 真机验证 | 设 1 → Get Grating 读回 **1**;设 2 → 读回 **2**(光栅索引 1-based) |

### ⑤ Shamrock Get Grating.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockGetGrating(int device, int *grating);` |
| 导出名 | `_ShamrockGetGrating@8` |
| CLFN 参数 | `device`:I32/Value;`grating`:I32/**Pointer to Value** |
| 端子 | (device, error in) → (Grating, error out) |
| 真机验证 | 与 ④ 配合:设 1 读 1、设 2 读 2 |

### ⑥ Shamrock Set Wavelength.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockSetWavelength(int device, float wavelength);` |
| 导出名 | `_ShamrockSetWavelength@8` |
| CLFN 参数 | `device`:I32/Value;`wavelength`:**4-byte Single (SGL)** / Value |
| 端子 | (device, Wavelength, error in) → (error out) |
| 真机验证 | 设 500.0 → Get Wavelength 读回 **500.00** |

### ⑦ Shamrock Get Wavelength.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockGetWavelength(int device, float *wavelength);` |
| 导出名 | `_ShamrockGetWavelength@8` |
| CLFN 参数 | `device`:I32/Value;`wavelength`:SGL/**Pointer to Value** |
| 端子 | (device, error in) → (Wavelength, error out) |
| 真机验证 | 当前值应为 **300.00**(py32 实测);与 ⑥ 闭环 |

### ⑧ Shamrock Set Auto Slit Width.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockSetAutoSlitWidth(int device, int index, float width);` |
| 导出名 | `_ShamrockSetAutoSlitWidth@12`(3 参数) |
| CLFN 参数 | `device`:I32;`index`:I32;`width`:SGL —— 全部 Value |
| 端子 | (device, Index, Width, error in) → (error out) |
| 取值 | index 1–4(狭缝索引);width 单位 µm,范围 **10–2500**(参数文件当前用 10) |
| 真机验证 | 返回 20202;可用 py32 调 `ShamrockGetAutoSlitWidth` 交叉核对(见步骤 4) |

### ⑨ Shamrock Set Flipper Mirror.vi
| 项 | 内容 |
|---|---|
| C 签名 | `unsigned int WINAPI ShamrockSetFlipperMirror(int device, int flipper, int port);` |
| 导出名 | `_ShamrockSetFlipperMirror@12` |
| CLFN 参数 | 三个 I32 / Value |
| 端子 | (device, Flipper, Port, error in) → (error out) |
| 取值 | **Port:0 = 直通(DIRECT_PORT)、1 = 侧出(SIDE_PORT)**;flipper 通常 0/1 |
| 真机验证 | 返回 20202;参数文件当前为"入口直入 / 出口侧出" |

> `device` 一律传 **0**(单台设备,Andor SDK 从 0 开始)。

---

## 步骤 3:接入主 VI —— 断线核对(本方案最核心的迭代)

1. 打开 `LAB_work\LAB\2011andorSR430积分\寿命测量.lvproj`
2. 依次打开 **`数据测试（积分）.vi`** 和 **`硬件配置.vi`**
3. 看断线(红色断线/虚线):逐个点击重建的 VI 节点,核对每根线落在哪个端子
4. 若端子**数量类型相同但语义错位**(两个 I32 互换)——线不断但行为错,必须靠线源标签判断后手动重连
5. 全部接好 → 保存 → 运行一次(仪器已连本机),观察初始化是否通过

**省事技巧**:先只建 ①②③(Initialize + GetNumberDevices + GetSerialNumber),打开主 VI 看这 3 个的断线形态,**摸清原版端子的排布规律**,再照同样规律建剩下 6 个——比 9 个一起建再返工快得多。

## 步骤 4:真机交叉验证

- **LabVIEW 独占设备**:运行时 Python 连不上,反之亦然。要跑 py32 脚本**先关 LabVIEW**(或先退出 LabVIEW 里的运行态)。
- 交叉核验:`py32\python.exe py32\test_shamrock.py`(读光栅/波长/序列号),与 LabVIEW 里读到的值比对,一致才算过。
- 每个 VI 建议**先做独立测试 VI**(只调这一个函数、打印返回值)验一遍,再接入主程序——避免在主程序里查错。

## 步骤 5:验收判据(全部满足才算方案 C 完成)

1. 9 个 VI 各自独立测试:返回 20202,读回值与真机一致(序列号 SR-2357、设备数 1、设 1 读 1、设 500 读 500.00)
2. `数据测试（积分）.vi`、`硬件配置.vi` **零断线**
3. P0 编译通过 → 生成 `寿命测量（积分）.exe`
4. 与原版 `应用程序.exe` 同参数对照:初始化流程、光栅/波长读数一致
5. 现场连机测一张谱,与历史数据趋势一致(现场验证,本机做不了)

## 可选收尾

- 演示程序 `500光谱仪库函数\andor光谱仪控制程序.vi`(引用全部 32 个)在 Project Explorer 里 **Remove**(不删文件),记入变更记录 → 23 个 VI 的重建无限期推迟。
- 补建 `_ShamrockClose@0`(0 参数)封装为 `Shamrock Close.vi`,程序退出时调用——原工程没封装,属 V2.0 提议的改进项,非必需。
