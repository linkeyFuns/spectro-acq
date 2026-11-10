# Andor Shamrock C API 中文手册

> 来源：`docs/reference/ShamrockCIF.h`（2026-11-10 随仓库归档；与 `E:\LAB\500光谱仪库函数\ShamrockCIF.h`
> 及 Andor SOLIS 安装目录 `Drivers\Shamrock64\` 下的同名文件**逐字节一致**，SHA1 `4bc9ef20…`，8247 B）
> 对应 DLL：`ShamrockCIF.dll`（C 接口层）→ `atshamrock.dll`（实际驱动，卓立汉光定制版）
> 版本线索：DLL 编译于 2014-07-16，32 位
> 用途：光谱仪（Andor Shamrock SR-500i-B1-R）控制的完整接口说明，供重构与自检功能开发使用
>
> **自动核对**：`py32\python.exe tools\check_shamrock_api.py`
> —— 拿头文件对账我们的 ctypes 声明（函数名 / 参数个数 / 关键常量），干跑用例 79 会跑它。
> 改 `sp_worker.py` 里任何 `Shamrock*` 调用或 `argtypes` 后先跑这个，再谈上机。

---

## 一、调用约定与通用规则

| 项 | 说明 |
|---|---|
| 调用约定 | 全部为 `WINAPI` = **stdcall**（32 位下函数名带 `@字节数` 后缀，如 `_ShamrockClose@0`） |
| 返回值 | `unsigned int`，**20202 (`SHAMROCK_SUCCESS`) 表示成功**；0 并不代表成功（见第二节） |
| `device` 参数 | 设备序号，从 **0** 开始（`ShamrockGetNumberDevices` 返回设备数） |
| 字符缓冲 | 返回字符串的函数需调用方预分配缓冲（如 `serial`、`Blaze`、`Info`），长度建议 ≥ `SHAMROCK_ERRORLENGTH`(64) |
| 初始化前置 | 除 `ShamrockInitialize` / `ShamrockGetNumberDevices` 外，其余函数**必须先 Initialize**，否则返回 `SHAMROCK_NOT_INITIALIZED`(20275) |
| 头文件语言 | ⚠️ 部分函数用 C++ 引用（`int &x1`），是 **C++ 头**；LabVIEW/C 调用时注意改用指针形式 |

---

## 二、错误码

> 判据来源：`ShamrockSDK.chm` → `Error_Codes.htm` + 各函数页的 Return 段（2026-11-10 从工控机
> 的 SOLIS 安装目录取出并拆包核对）；常量名以 `docs/reference/ShamrockCIF.h` 为准。

### 2.1 全局码表（9 个，来自 header；CHM 版本只列了前 8 个）

| 值 | 名称 | 含义 | 发生时的正确处置 |
|---|---|---|---|
| 20201 | `SHAMROCK_COMMUNICATION_ERROR` | 与单色仪通信失败（USB/驱动/被占用） | **可重试**；连续 2~3 次仍失败 ⇒ 重开设备（Close + Initialize）并报 issue |
| **20202** | `SHAMROCK_SUCCESS` | **成功**（不是 0！） | — |
| 20266 | `SHAMROCK_P1INVALID` | 第 1 个参数无效（几乎总是 `device`） | **不可重试**：程序 bug 或设备号错 |
| 20267 | `SHAMROCK_P2INVALID` | 第 2 个参数无效 —— **具体含义随函数而变**，见 2.2 | **不可重试**：拒绝并提示范围 |
| 20268 | `SHAMROCK_P3INVALID` | 第 3 个参数无效（缓冲区长度等） | 不可重试 |
| 20269 | `SHAMROCK_P4INVALID` | 第 4 个参数无效 | 不可重试 |
| 20270 | `SHAMROCK_P5INVALID` | 第 5 个参数无效 | 不可重试 |
| 20275 | `SHAMROCK_NOT_INITIALIZED` | 未 Initialize 就调用（或 Initialize 失败后仍调用） | 走"重连"路径，**不要**继续重试单条命令 |
| 20292 | `SHAMROCK_NOT_AVAILABLE` | 该功能本机不可用（部件没装） | 视为"能力缺失"，不是故障 —— 进能力快照，不报错 |

### 2.2 `P2INVALID` 的逐函数语义（**这是分类的关键**）

同一句 "参数无效"，在第 2 个参数上是波长、光栅、滤光片还是端口，处置完全不同：

| 函数 | 第 2 个参数 | 无效时的意思 |
|---|---|---|
| `ShamrockSetWavelength` | `wavelength` (float) | Invalid wavelength（超出该光栅的波长范围） |
| `ShamrockSetGrating` / `ShamrockGetGratingInfo` / `ShamrockGetWavelengthLimits` / `ShamrockGetGratingOffset` | `grating` (int) | Invalid grating（本机只有 1~2 片） |
| `ShamrockSetFilter` / `ShamrockGetFilterInfo` | `filter` (int) | Invalid filter（1~6 位） |
| `ShamrockGetCCDLimits` | `port` (int) | Invalid port（0 直通 / 1 侧出） |
| `ShamrockGetFunctionReturnDescription` | `MaxDescStrLen` (int) | Invalid MaxDescStrLen（缓冲区长度不合法） |

> 只返回 `SUCCESS` 的函数：`ShamrockClose`（关机不可能失败）。
> 只可能返回 `P1INVALID`（= Invalid device）的函数：`ShamrockGetGrating`、`ShamrockGetNumberGratings`、
> `ShamrockGetSerialNumber`、`ShamrockEepromGetOpticalParams`、`ShamrockGetWavelength`、
> `ShamrockWavelengthIsPresent`、`ShamrockGetFilter`、`ShamrockFilterIsPresent`、
> `ShamrockShutterIsPresent`、`ShamrockAccessoryIsPresent`、`ShamrockGetDetectorOffset`。
>
> ⚠ **文档缺口**：`ShamrockSetAutoSlitWidth`、`GetAutoSlitWidth`、`AutoSlitIsPresent`、
> `SetFlipperMirror`、`GetFlipperMirror`、`FlipperMirrorIsPresent`、`GetTurret` 在 CHM 里
> **没有 Return 段**（页面存在但缺该节）；`GetDetectorOffsetPort2` 连页面都没有（只在头文件里）。
> 这几个的失败语义只能靠实测，**不要**按 2.2 推理。

### 2.3 与代码的对应（现状 vs 应有）

`py32/sp_worker.py` 目前把返回值统一过 `ShamrockGetFunctionReturnDescription()` 转成人读文本写日志，
但调用方仍按"成功/失败"二分处理 —— 即 **`COMMUNICATION_ERROR` 与 `P2INVALID` 走同一条恢复路径**。
按本节分类后可分成三类：

| 类别 | 码 | 处置 |
|---|---|---|
| 通信类 | 20201 | 重试 2 次（间隔 0.2 s）；仍失败 ⇒ 把 rc 交给上层判掉线 |
| 参数类 | 20266–20270 | **立即拒绝、不重试**；把 2.2 的具体含义带进日志（如"波长超出该光栅范围"） |
| 未初始化类 | 20275 | 不重试（重试无意义），提示「断开 → 连接」 |
| 无此部件 | 20292 | 不重试，记 log（本机没装，属正常） |

### 落地实现（2026-11-10，`py32/sp_worker.py`）

- 分类函数 `sham_rc_class(rc)` → `ok/comm/param/notinit/unavail/unknown/none`；
  含义表 `SHAM_ARG_MEANING[(函数, 参数序号)]` + `sham_rc_hint(name, rc)`。
- `Worker.set()` 是**唯一出口**：通信类自动重试 2 次并留痕（重试成功也记一条 log，
  偶发通信错误是掉线前兆）；参数类直接返回，调用点原有的 `rc != SHAMROCK_OK`
  判据不需要改。
- 日志**限频**：同一 `(函数, 返回码)` 只在第 1/20/100 次各报一条 —— 长任务每点都调
  `set`，不限频会瞬间刷爆右栏。
- 真机验证（SR-2357）：`SetWavelength(1500)` → `rc=20267`、**0.05 s**（无重试）、
  issue 写"波长超出该光栅的范围（机械限 0–1414 nm）"；`SetFilter(9)` → 同样 `20267`、
  但 issue 写"滤光片位不在 1–6"—— **同一个码按函数给出不同含义**，这正是分类的价值。

> `ShamrockGetFunctionReturnDescription(error, description, maxlen)` 可把错误码转成可读描述 —— 我们已经在用（`_rc_text()`）。

---

## 三、常量（硬件能力边界）

| 常量 | 值 | 含义 |
|---|---|---|
| `SHAMROCK_TURRETMIN/MAX` | 1 / **3** | 转塔位置 1–3 |
| `SHAMROCK_GRATINGMIN` | 1 | 光栅编号从 1 起 |
| `SHAMROCK_FILTERMIN/MAX` | 1 / **6** | 滤光片轮最多 6 位 |
| `SHAMROCK_SLITWIDTHMIN/MAX` | **10 / 2500** | 狭缝宽度范围（µm） |
| `SHAMROCK_I24SLITWIDTHMAX` | 24000 | 内置 24 位狭缝宽度上限 |
| `SHAMROCK_SLIT_INDEX_MIN/MAX` | 1 / **4** | 狭缝索引：1=入口侧出 2=入口直通 3=出口侧出 4=出口直通 |
| `SHAMROCK_INPUT_SLIT_SIDE` | 1 | 入口狭缝（侧出端口） |
| `SHAMROCK_INPUT_SLIT_DIRECT` | 2 | 入口狭缝（直通端口） |
| `SHAMROCK_OUTPUT_SLIT_SIDE` | 3 | 出口狭缝（侧出端口） |
| `SHAMROCK_OUTPUT_SLIT_DIRECT` | 4 | 出口狭缝（直通端口） |
| `SHAMROCK_FLIPPER_INDEX_MIN/MAX` | 1 / 2 | 摆镜编号：1=入口 2=出口 |
| `SHAMROCK_INPUT_FLIPPER` / `OUTPUT_FLIPPER` | 1 / 2 | 入口 / 出口摆镜 |
| `SHAMROCK_DIRECT_PORT` / `SIDE_PORT` | **0 / 1** | 直通 / 侧出端口 |
| `SHAMROCK_DET_OFFSET_MIN/MAX` | -240000 / 240000 | 探测器偏移范围 |
| `SHAMROCK_GRAT_OFFSET_MIN/MAX` | -20000 / 20000 | 光栅偏移范围 |
| `SHAMROCK_SHUTTERMODEMIN/MAX` | 0 / 1 | 快门模式 |
| `SHAMROCK_ACCESSORYMIN/MAX` | 0 / 1 | 附件编号 |
| `SHAMROCK_ERRORLENGTH` | 64 | 错误描述缓冲建议长度 |

---

## 四、函数详解

### 4.1 基本控制

| 函数 | 参数 | 说明 | 工程是否在用 |
|---|---|---|---|
| `ShamrockInitialize(char* IniPath)` | IniPath：配置文件路径（可为 NULL 用默认） | **打开设备**，必须最先调用 | ✅ 在用 |
| `ShamrockClose(void)` | — | 关闭设备、释放资源 | ✅（应由关闭逻辑调用） |
| `ShamrockGetNumberDevices(int* nodevices)` | 输出设备数 | 查询连了几台 | ✅ 在用 |
| `ShamrockGetFunctionReturnDescription(int error, char* description, int maxlen)` | 错误码 → 文本 | 错误码转可读描述 | 建议自检时用 |

### 4.2 EEPROM / 身份

| 函数 | 参数 | 说明 | 工程 |
|---|---|---|---|
| `ShamrockGetSerialNumber(int device, char* serial)` | 输出序列号 | 读设备序列号（本机为 **SR-2357**） | ✅ 在用 |
| `ShamrockEepromGetOpticalParams(int device, float* FocalLength, float* AngularDeviation, float* FocalTilt)` | 输出焦距/角偏差/焦距倾斜 | **直接读焦距**（应为 500 mm，可验证说明书参数） | 建议自检用 |

### 4.3 光栅与转塔

| 函数 | 参数 | 说明 |
|---|---|---|
| `ShamrockSetGrating(int device, int grating)` | grating：1 起 | 切换光栅 | 
| `ShamrockGetGrating(int device, int* grating)` | 输出当前光栅号 | 读当前光栅 |
| `ShamrockGetNumberGratings(int device, int* noGratings)` | 输出光栅数量 | **读本机实际装了几片**（预期 2） |
| **`ShamrockGetGratingInfo(int device, int Grating, float* Lines, char* Blaze, int* Home, int* Offset)`** | Lines=刻线密度, **Blaze=闪耀波长(字符串!)**, Home/Offset | ⭐ **直接读出每片光栅的刻线密度与闪耀波长** —— 说明书附录 C 待补录项可直接填实 |
| `ShamrockGratingIsPresent(int device, int* present)` | 输出是否存在 | 探测光栅 |
| `ShamrockSetTurret(int device, int Turret)` / `GetTurret` | Turret：1–3 | 转塔位置切换/读取（本机 3 位、装 2 片） |
| `ShamrockWavelengthReset(int device)` | — | 光栅归零复位 |
| `ShamrockSetGratingOffset` / `GetGratingOffset(device, Grating, offset)` | 偏移 -20000~20000 | 光栅偏移校准 |
| `ShamrockSetDetectorOffset` / `GetDetectorOffset` / `…Port2` / `…Ex(device, entrancePort, exitPort, offset)` | 偏移 ±240000 | 探测器（出口端口）偏移校准 |

> ⚠️ `Blaze` 是 **`char*`（字符串）**，不是数值 —— 闪耀波长以文本形式返回。

### 4.4 波长

| 函数 | 参数 | 说明 | 工程 |
|---|---|---|---|
| **`ShamrockSetWavelength(int device, float wavelength)`** | 波长 nm | **设定出射波长**（核心操作） | ✅ 在用 |
| `ShamrockGetWavelength(int device, float* wavelength)` | 输出当前波长 | 读当前波长 | ✅ 在用 |
| `ShamrockGetWavelengthLimits(int device, int Grating, float* Min, float* Max)` | 输出该光栅波长上下限 | **查某片光栅可用波段**（可验证"光栅 1 覆盖 300–600 nm"） | 建议自检用 |
| `ShamrockGotoZeroOrder` / `ShamrockAtZeroOrder(int device, int* atZeroOrder)` | — | 回到/判断零级光 |  |
| `ShamrockWavelengthIsPresent(int device, int* present)` | 输出是否存在 | 探测波长机构 |

### 4.5 狭缝（新接口，推荐）

| 函数 | 参数 | 说明 |
|---|---|---|
| **`ShamrockSetAutoSlitWidth(int device, int index, float width)`** | index 1–4, width 10–2500 µm | **设置电动狭缝宽度** |
| `ShamrockGetAutoSlitWidth(int device, int index, float* width)` | 输出宽度 | 读狭缝宽度 |
| `ShamrockAutoSlitReset(int device, int index)` | — | 狭缝复位（到零点） |
| **`ShamrockAutoSlitIsPresent(int device, int index, int* present)`** | 输出是否存在 | ⭐ **探测本机是否装了电动狭缝** |
| `ShamrockSet/GetAutoSlitCoefficients(device, index, x1,y1,x2,y2)` | 标定系数 | 狭缝标定（⚠️ C++ 引用形式） |

### 4.6 狭缝（旧接口，已标注 Deprecated）

`ShamrockSetSlit` / `GetSlit` / `SlitReset` / `SlitIsPresent` / `Set|GetSlitCoefficients`（入口）
`ShamrockSetOutputSlit` / `GetOutputSlit` / `OutputSlitReset` / `OutputSlitIsPresent`（出口）

> 工程若在用旧接口，重构时建议迁到 4.5 的新接口（但**要确认旧行为一致性**再改）。

### 4.7 快门

| 函数 | 说明 |
|---|---|
| `ShamrockSetShutter(int device, int mode)` / `GetShutter` | 设/读快门模式（0/1） |
| `ShamrockIsModePossible(int device, int mode, int* possible)` | 该模式是否支持 |
| `ShamrockShutterIsPresent(int device, int* present)` | 是否装快门 |

### 4.8 滤光片轮

| 函数 | 参数 | 说明 |
|---|---|---|
| `ShamrockSetFilter(int device, int filter)` / `GetFilter` | 1–6 | 设/读滤光片位 |
| `ShamrockGetFilterInfo(int device, int Filter, char* Info)` / `SetFilterInfo` | 文本 | **读某个滤光片的说明文字**（可查"第 N 位装的是什么滤光片"） |
| `ShamrockFilterReset(int device)` | — | 复位 |
| **`ShamrockFilterIsPresent(int device, int* present)`** | — | ⭐ 探测本机是否装滤光片轮 |

### 4.9 摆镜

| 函数 | 参数 | 说明 | 工程 |
|---|---|---|---|
| **`ShamrockSetFlipperMirror(int device, int flipper, int port)`** | flipper 1/2, port 0=直通 1=侧出 | **设摆镜**（本机用"侧出"=1） | ✅ 在用 |
| `ShamrockGetFlipperMirror(int device, int flipper, int* port)` | 输出端口 | 读摆镜位置 |
| `ShamrockFlipperMirrorIsPresent(int device, int flipper, int* present)` | — | 是否装摆镜 |
| `ShamrockFlipperMirrorReset(int device, int flipper)` | — | 复位 |
| `ShamrockSet/GetFlipperMirrorPosition`、`GetFlipperMirrorMaxPosition` | position | 多位置摆镜（若支持） |
| `ShamrockGetCCDLimits(int device, int port, float* Low, float* High)` | 输出限位 | 端口 CCD 限位 |
| 旧接口：`ShamrockSetPort` / `GetPort` / `FlipperReset` / `FlipperIsPresent` | — | Deprecated |

### 4.10 附件 / 聚焦镜

| 函数 | 说明 |
|---|---|
| `ShamrockSetAccessory` / `GetAccessoryState` / `AccessoryIsPresent` | 附件（0/1）状态控制与探测 |
| `ShamrockSetFocusMirror` / `GetFocusMirror` / `GetFocusMirrorMaxSteps` / `FocusMirrorReset` / `FocusMirrorIsPresent` | 聚焦镜步进控制 |

### 4.11 标定（配合 CCD 探测器时用）

| 函数 | 说明 |
|---|---|
| `ShamrockSetPixelWidth` / `GetPixelWidth` | 像元宽度 |
| `ShamrockSetNumberPixels` / `GetNumberPixels` | 像元数 |
| `ShamrockGetCalibration(device, float* values, int n)` | 读波长标定数组 |
| `ShamrockGetPixelCalibrationCoefficients(device, float* A,B,C,D)` | 读标定多项式系数 |

> 本工程用 PMT（单点探测器）而非 CCD，这组可能用不到；改造前建议确认。

---

## 五、典型调用序列

```
① ShamrockGetNumberDevices(&n)          // 探测
② ShamrockInitialize(iniPath)            // 打开       → 非 0 则报错退出
③ ShamrockGetSerialNumber(0, buf)        // 确认是 SR-2357
④ ShamrockGetNumberGratings(0, &ng)      // 本机装了几片光栅
   ShamrockGetGratingInfo(0, i, &lines, blaze, &home, &off)   // 逐片读刻线/闪耀
   ShamrockGetWavelengthLimits(0, i, &min, &max)              // 逐片读波段
⑤ ShamrockSetTurret(0, n) / ShamrockSetGrating(0, g)          // 选光栅
⑥ ShamrockSetWavelength(0, 400.0)        // 设波长
⑦ ShamrockSetAutoSlitWidth(0, 1, 100.0)  // 设入口狭缝 100 µm
   ShamrockAutoSlitIsPresent(0, i, &p)   // 探测电动狭缝
⑧ ShamrockSetFlipperMirror(0, 2, SIDE_PORT)   // 出口摆镜"侧出"
⑨ …采集…
⑩ ShamrockClose()                        // 关闭（务必在错误分支也执行）
```

---

## 六、自检功能可直接落地的三项（对应重构方案 §2.7）

| 自检项 | 调用 | 产出 |
|---|---|---|
| **光栅参数自动识别** | `GetNumberGratings` + `GetGratingInfo` + `GetWavelengthLimits` | 每片光栅的**刻线密度、闪耀波长、可用波段** → 直接填说明书附录 C |
| **电动狭缝探测** | `AutoSlitIsPresent(index=1..4)` | 确认实际装了哪几个电动狭缝 |
| **滤光片轮探测** | `FilterIsPresent` + `GetFilterInfo(i)` | 是否装、每位装的是什么 |
| 顺带 | `EepromGetOpticalParams` | 焦距（验证 500 mm）、角偏差 |

---

## 七、与 LabVIEW 工程的对照

工程通过 `ShamrockCIF.lvlib` 库封装调用本 DLL（VI 名与 C 函数一一对应）：

| C 函数 | 工程内 VI |
|---|---|
| `ShamrockInitialize` | `Shamrock Initialize.vi` |
| `ShamrockGetNumberDevices` | `Shamrock Get Number Devices.vi` |
| `ShamrockGetSerialNumber` | `Shamrock Get Serial Number.vi` |
| `ShamrockSetGrating` / `GetGrating` | `Shamrock Set Grating.vi` / `Shamrock Get Grating.vi` |
| `ShamrockSetWavelength` / `GetWavelength` | `Shamrock Set/Get Wavelength.vi` |
| `ShamrockSetFlipperMirror` | `Shamrock Set Flipper Mirror.vi` |
| （`GetGratingInfo` / `AutoSlitIsPresent` / `FilterIsPresent`） | **工程内未封装 → 新增自检功能需自行封装** |

---

## 附录：连机实测记录（2026-09-17）

用 32 位 Python + ctypes 直接调用本 dll（无需 LabVIEW），验证结果：

| 调用 | 结果 |
|---|---|
| `ShamrockInitialize(NULL)` | 20202 成功 |
| `ShamrockGetNumberDevices` | **1 台** |
| `ShamrockGetSerialNumber(0)` | **SR-2357** |
| `ShamrockGetNumberGratings(0)` | **2 块**（转塔 3 位，位 3 空置） |
| `ShamrockGetGratingInfo(0,1)` | **1200 lines/mm，闪耀 300 nm** |
| `ShamrockGetGratingInfo(0,2)` | **1200 lines/mm，闪耀 850 nm** |
| `ShamrockGetWavelength(0)` | 300.00 nm |
| `ShamrockClose` | 20202 成功 |

测试脚本：`py32/test_shamrock.py`（32 位嵌入式 Python：`py32/python.exe`，只读操作可重复执行）。

实测注意事项：
1. 成功码是 **20202**，不是 0——判断返回值时勿搞错。
2. `GetGratingInfo` 是 6 参数（`device, grating, float* Lines, char* Blaze, int* Home, int* Offset`），**没有**字符串长度参数，Blaze 缓冲自备 ≥64 字节。
3. 32 位 dll 需用 32 位 Python 加载；`atshamrock.dll` 与 `ShamrockCIF.dll` 须在同一目录或加入 PATH。

---

## 八、rc52 产品接入情况（2026-10-24）

连接单色仪成功后、心跳启动前，`Worker.probe_mono_caps()` 做一次**只读**能力探测：

| 已进产品 | 用途 |
|---|---|
| `GetSerialNumber` / `EepromGetOpticalParams` | 序列号、焦距、EEPROM 角偏差/倾斜 → 设备指纹 |
| `GetNumberGratings` / `GetGratingInfo` / `GetWavelengthLimits` | 光栅片数、刻线、闪耀、每片波长范围 |
| `AutoSlitIsPresent` / `GetAutoSlitWidth` | 电动狭缝哪几个在位、宽度 |
| `FlipperMirrorIsPresent` / `GetFlipperMirror` | 入口/出口摆镜在位与端口 |
| `FilterIsPresent` / `GetFilter` / `GetFilterInfo` | 滤光片轮在位、当前位、各位名称 |
| `ShutterIsPresent` / `AccessoryIsPresent` | 快门/附件在位（本机快门未装） |
| `GetTurret` / `WavelengthIsPresent` | 转塔位、波长机构在位 |
| `GetGratingOffset` / `GetDetectorOffset*` / `GetCCDLimits` | 读回偏移与软限（只读） |
| `GetFunctionReturnDescription` | SDK 错误码 → 可读描述（日志） |

- 探测结果随 `mono_caps` 事件推给界面；连接页显示一行摘要，单元测试报告显示明细。
- 与本机标准（SR-2357 / 2 片 1200 l/mm / 300+850 nm / 狭缝 #1 / 出口摆镜 / 滤光片轮 6 位）不符时只告警，**不写任何设置、不阻断连接**。
- **仍不调用**：`GetNumberPixels`、`GetPixelWidth`、`GetPort`（现场记录会 access violation）；`WavelengthUnsafeReset`（名字即 unsafe）；`Set*` 校准/复位类（需厂商流程）。
- 仍只在诊断脚本里、尚未进产品的：零级定位、狭缝/摆镜/滤光片/波长复位、光栅/探测器偏移写入、滤光片位名称写入。
