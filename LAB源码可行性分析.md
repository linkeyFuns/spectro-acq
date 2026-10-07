# LAB.zip 源码可行性分析

> 对象：`E:\LAB.zip`（598 MB / 124 个文件）
> 方式：只读流式分析，**未解压、未修改任何文件**
> 日期：2026-09-17

---

## 一句话结论

**可行——而且这是所有路线里最靠谱的一条。上一轮说"找不到源码"，这个包里就是源码本身。**

包内含 **完整的 LabVIEW 2011 工程源码**（92 个 VI + 2 个 `.lvproj` 工程 + 库 + 构建规范），可以对界面、逻辑、配置做真正的重构，再用工程里已配好的构建规范重新打包成 exe。

---

## 一、包里有什么

| 目录 | 项数 | 内容 | 性质 |
|---|---|---|---|
| `2011andorSR430/` | 52 | 完整 VI 工程：`寿命测量.lvproj`、`寿命测量程序.vi`、`数据测试.vi`、`硬件配置.vi`、`时间轴数组单位转换.vi`、`保存原始数据.vi`、`保存原始3D数据.vi` + 23 个 `SR430Driver_*.vi` + 17 个 `SR430_232_*.vi` + `SR430Driver_SR430_VISA Control.ctl` | **源码（基础版）** |
| `2011andorSR430积分/` | 53 | 同上 + **`寿命测量程序（积分）.vi`**、`数据测试（积分）.vi` | **源码（积分版）= 现场跑的那套** |
| `500光谱仪库函数/` | 6 | `andor光谱仪控制程序.vi`、`code translator.vi`、**`ShamrockCIF.h`**、两个 dll | 光谱仪封装 + **C API 头文件** |
| `GPIB驱动/` | 4 | `ni4882_302.exe`（558 MB，NI-488.2 驱动）、`GPIB-USB-HS.exe`、`msiBlast` | 通信驱动安装包 |
| `寿命测量应用程序新/` | 8 | `应用程序.exe`（10.5 MB）+ `data/`（含 `lvanlys.dll`）+ ini/aliases | **已打包成品**（可作对照） |

---

## 二、关键技术事实（均有证据）

### 1. 源码是 **LabVIEW 2011（32 位）**
- 工程 XML 内依赖路径写死为：`/C/Program Files (x86)/National Instruments/LabVIEW 2011/resource/lvanlys.dll`
- VI 文件头魔数 `RSRC` + 标记 `LVINLBVW`；`SR430Driver_*` 系列版本标记统一为 `11.0`
- `.lvlps` 里留有原开发者机器路径 `/C/Users/koukuan/...`（历史遗留，无影响）

### 2. 工程结构本身就是模块化的（重构基础好）
```
设备层   SR430Driver_*.vi  (23 个，走 VISA/GPIB)   ┐
        SR430_232_*.vi     (17 个，走串口)          ├─ 驱动子 VI
        ShamrockCIF.lvlib  (Andor 光谱仪，调 dll)  ┘
应用层   寿命测量程序（积分）.vi ← 主程序
        数据测试（积分）.vi / 硬件配置.vi / 时间轴数组单位转换.vi
输出层   保存原始数据.vi / 保存原始3D数据.vi
```

### 3. 依赖全部来自 LabVIEW 自带 `vi.lib` —— **没有第三方付费库**
依赖清单实测：`vi.lib/Math Plots`、`vi.lib/Utility/error.llb`、`vi.lib/Utility/file.llb`、`vi.lib/_xctls`、`vi.lib/Instr/_visa.llb`。
（含 3D Picture Control 用于 3D 光谱图，属 LabVIEW 自带功能。）

### 4. 构建规范已配好，可直接重新打包
工程里有 EXE 构建规范 **「我的应用程序」**（`App_copyErrors=true`、语言 `ChineseS`、含图标/版本/GUID 配置）→ 说明原作者就是用它在打包，重编译路径是通的。

### 5. 拿到完整 C API（`ShamrockCIF.h`）—— 顺带补全了硬件参数

关键函数：`ShamrockInitialize` / `ShamrockClose` / `ShamrockSetGrating` / `ShamrockGetGratingInfo` / `ShamrockSetWavelength` / `ShamrockSetSlit` / `ShamrockSetFlipperMirror` …

头文件里的硬件边界常量（**可直接回填说明书待补录表**）：

| 常量 | 值 | 含义 |
|---|---|---|
| `SHAMROCK_TURRETMAX` | **3** | 光栅转塔最多 3 位 ✅ 与说明书一致 |
| `SHAMROCK_GRATINGMIN` | 1 | 光栅编号从 1 起 |
| `SHAMROCK_SLIT_INDEX_MIN/MAX` | **1 / 4** | 狭缝索引 1–4（进/出口 × 直通/侧出） |
| `SHAMROCK_SLITWIDTHMIN/MAX` | **10 / 2500** | 狭缝宽度范围 10–2500 µm |
| `SHAMROCK_FILTERMIN/MAX` | **1 / 6** | 滤光片轮最多 6 位 |
| `SHAMROCK_DIRECT_PORT / SIDE_PORT` | 0 / 1 | 摆镜直通 / 侧出 ✅ |

> `ShamrockGetGratingInfo(device, grating, *Lines, *Blaze, *Home, *Offset)` 能**直接读出每片光栅的刻线密度和闪耀波长**——连上硬件跑一次，附录 C 那两项待补录就填实了。

---

## 三、本机环境现状

| 组件 | 状态 |
|---|---|
| LabVIEW（任意版本） | ❌ 未安装（注册表无记录、Program Files 无目录） |
| NI-VISA | ❌ 未安装 |
| NI-488.2（GPIB） | ❌ 未安装 |
| MCC DAQ | ❌ 未安装（**后经核实：工程源码零依赖，非本系统必需组件**） |

**含义**：本机目前**打不开工程、编译不了、也连不了仪器**。本机不是现场工控机（现场那台装了 LabVIEW 2011 + NI 驱动）。

---

## 四、可行性判断

### ✅ 技术上能做的（改源码）
- **界面重构**：前面板布局、控件统一、字体、对齐、错误提示 → 直接解决"界面要可靠"
- **逻辑重构**：统一错误处理（现在只有 `General Error Handler`）、拆解主 VI
- **配置外置**：去掉硬编码路径，参数文件改标准格式
- **DPI 感知**：LabVIEW 2016+ 的构建选项可直接勾选（2011 无此功能）
- **重新打包**：用工程里的构建规范生成新 exe；外围再做安装包/部署脚本

### ⛔ 硬门槛（不解决就动不了）
1. **必须有 LabVIEW 开发版（非 Runtime）**，且需授权。推荐 **LabVIEW 2011（32 位）**：
   - 原工程就是 2011，打开零转换、零风险
   - **对 Win8 兼容最保险**（见下）
2. 或者用更高版本（2016 / 2020 / 2023）打开 —— 代价：
   - **VI 格式会被不可逆升级**（必须先整包备份）
   - **LabVIEW 2016 Runtime 不支持 Win8.0**（只支持 8.1 / 10），与"兼容 Win8"目标冲突
3. 需要 NI-VISA + NI-488.2（工程里带安装包，`ni4882_302.exe`）

### 🎯 Win8 兼容的关键结论（重要）

| 构建版本 | Runtime | Win8.0 | Win8.1 | Win10 |
|---|---|---|---|---|
| **LabVIEW 2011**（原版本） | LabVIEW 2011 RTE | ✅ 支持 | ✅ | ✅ |
| LabVIEW 2016 | LV2016 RTE | ❌ **不支持** | ✅ | ✅ |

**要兼容 Win8 → 就用 LabVIEW 2011 构建，别升级。**

---

## 五、路线重估

| 路线 | 上一轮判断 | 现在 |
|---|---|---|
| A 外围工程化加固 | 推荐 | 降级为**补充项**（仍值得做：部署脚本、环境自检、备份） |
| B 找回 LabVIEW 源码 | 待定 | ✅ **已完成** —— 源码就在这个包里 |
| C Python 重写 | 技术可行/高风险 | ❌ **不必要**（有源码还重写是浪费，且丢失原算法） |
| **D 直接改 LabVIEW 源码**（新） | — | ⭐ **首选路线** |

---

## 六、需要你确认的两件事

1. **LabVIEW 环境**：能否拿到 **LabVIEW 2011 开发版（32 位）** 及授权？还是手上只有更高版本？
   （另：现场那台工控机上是不是就装着 LabVIEW 2011？如果是，直接在它上面改最省事。）
2. **目标系统**：要兼容的是 **Win8.0 还是 Win8.1**？
   （Win8.0 → 必须用 2011 构建；Win8.1/10 → 可用 2016，但没有必要升级。）

---

## 七、不需要 LabVIEW 也能先做的事

> 以下我都能直接做，不依赖 LabVIEW 环境：

1. **解包 + 建立工程备份**（含所有 VI、dll、驱动、build spec，做一个只读快照）
2. **VI 内容静态分析**：提取全部前面板控件标签、字符串常量、错误码、路径常量 → 摸清界面结构和硬编码问题清单
3. **整理 `ShamrockCIF.h` 的 API 手册**（中文注释版）
4. **起草重构方案文档**：界面规范 + 错误处理框架 + 配置外置设计 + 打包部署规范
5. **回填说明书待补录表**：用头文件常量补上狭缝范围、滤光片位数、转塔位数等

---

## 八、风险提示

- VI 是**专有二进制格式**，我无法直接编辑；所有源码改动必须经 LabVIEW
- LabVIEW 2011 已 EOL，安装包与授权获取有难度
- 升级 LabVIEW 版本会**不可逆**改变 VI 格式
- 重新编译的 exe **必须现场联调**（硬件不在本机）
- 包内 `.lvlps` 含原开发者机器路径，属历史遗留，无功能影响
