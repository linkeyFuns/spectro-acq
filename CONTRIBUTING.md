# 参与开发（CONTRIBUTING）

写给**改这套代码的人**。只想用软件的人请看 `发布包\SpectroConsole\README.md`
或《光谱仪使用手册》。

---

## 零、先理解"两个 Python"

| 角色 | 解释器 | 为什么 |
|---|---|---|
| 界面 `sp_gui.py` | 64 位 Python 3.13（**自带 tkinter**，目标机自装） | 界面 + 绘图 |
| 后端 `py32\*.py` | **32 位** Python 3.13（随包内嵌） | 厂商 DLL（`ShamrockCIF.dll` / `gpib-32.dll`）只有 32 位版本 |

- 两侧**不要互相 import**（位数不兼容）。
- 64 位侧**没有** numpy / matplotlib / pandas，而且**不许装** ——
  曲线是用 tkinter canvas 自己画的，几何常量集中在 `sp_gui.CURVE_*`。
- 两侧靠本机 socket 通信（默认端口 **47653**），协议是"一行一条 JSON"。
- 唯一例外：`sp_optics.py` / `sp_config.py` / `sp_log.py` 放在**根目录**，
  本身只依赖标准库，**两侧都能 import**（32 位侧靠 `sys.path.insert(0, BASE)`）。

---

## 一、改完一定要跑的

```bat
SELFTEST.bat          :: 6 项全绿才算没改坏（不接仪器，约 1 分钟）
```

| 项 | 脚本 | 解释器 |
|---|---|---|
| 1 | `tools\check_gui_style.py` | 系统 Python313 |
| 2 | `tools\gui_smoke_test.py` | 系统 Python313 |
| 3 | `tools\log_verify.py` | 系统 Python313 |
| 4 | `tools\check_curve_text.py` | 系统 Python313 |
| 5 | `tools\scan_dry_run.py` | **`py32\python.exe`** |
| 6 | `tools\check_dist_drift.py` | `py32\python.exe` |

> ⚠️ GUI 类测试**必须**用系统 Python313（自带 tkinter）——
> `py32` 和隔离环境（managed 3.13.12）**都没有 tkinter**。

开发机另有两个只在有 git 的机器上能跑的守卫：

```bat
py32\python.exe tools\check_eol.py             :: 行尾符有没有被脚本改掉
py32\python.exe tools\audit_silent_except.py   :: 全仓 except: pass 清单（人工判断用）
```

---

## 二、改代码铁律

| # | 铁律 | 为什么 |
|---|---|---|
| 1 | 改 `py32\sp_worker.py` 后**必须重启常驻服务**（STOP→START） | 不热加载，不重启等于没改 |
| 2 | 改 `sp_gui.py` 后**必跑三件套**（style / smoke / log_verify） | 样式和布局有脚本守着，人眼靠不住 |
| 3 | 字体 / 颜色一律走 `sp_style` 常量 | 工控机 1366×768，字号不统一就挤成一团 |
| 4 | 长任务贴 `@long_task`，**不要**手工置 `task_running` | 看门狗靠它判断"还在不在干活"，否则 8 秒就把高压归零 |
| 5 | 中止信号用 `abort_seq`（**计数器**，不是布尔） | 布尔会被"连续两次中止"这类场景吞掉 |
| 6 | 长任务要逐点发 `{'t':'tick'}` | 客户端"静默 3 秒就认为命令结束" |
| 7 | 两侧解释器**不要互相 import** | 32/64 位不兼容 |
| 8 | SR430 二进制读取请求 **2048 字节**（=1024 bin×2） | 写 2049 会等超时 16.78 s |
| 9 | 扫描类循环**必须有上界** | 曾因"触发掉了 → `SCAN?` 不增长"死循环到 MemoryError |
| 10 | 改耗时口径要同时改**说明书** | 曾长期写着提速前的旧值（6.7 s/点，实为 2.5 s/点） |
| 11 | 加长任务**只需贴 `@long_task`**，不要另写一套标志 | 生命周期只能有一个来源 |
| 12 | **不许新增第二份实现** | 已有：读数 `sp_bins.py` / 日志 `sp_log.py` / 命令分发 `dispatch` 注册表 / 曲线几何 `CURVE_*` |
| 13 | 硬件动作前**先看 `AUX2_MAX_V` 之类的上限校验** | 高压写错会烧 PMT，不是"报个错"就完事 |
| 14 | 新增"会连续采集"的任务必须过**「仪器忙」统一门禁**（`_instr_busy`） | 一套 SR430 只能有一个连续采集任务。漏了不会报错，只会"命令排队、界面却已改状态"。要加状态位 → 入口拦 → 置位 → **三条收尾路径都复位** → `_reg_busy_btn` 登记按钮，清单见 `docs/contract/仪器占用与按钮状态约定.md` |
| 15 | 界面文案里**不许写 Markdown 记号 `**`**；控件字号只走 `F_BTN` / `F_BTN_PRIMARY` | tk.Label / tk.Text / messagebox **都不渲染 Markdown** —— 现场看到的是两颗星号；按钮字号原来按页面乱跳（同一个「导出」在一页 8 号、另一页 9 号）。规矩见 `docs/contract/界面文字与控件风格规范.md` §六 §七，守卫 = `check_gui_style.py` ⑥⑦ + `gui_smoke_test.py` 第 8 节 |
| 16 | 新增**运行时模块**必须同步 `tools\build_dist.py` 的三份拷贝清单（`ROOT_PY` / `PY32_PY` / `TOOLS_PY`） | 清单是硬编码的；老守卫只查**单向**（"清单里的文件在不在包里"）—— 漏加一个被 `sp_worker` / `sp_gui` import 的模块，发布包会**静静地少一个文件**，`check_dist_drift` 也发现不了（它的清单是从包内生成的，缺的文件压根不在清单上），要等现场 import 失败才暴露。反向守卫 = `build_dist.check_manifest()`（import 闭包 ⊆ 清单）：打包前硬拦 + `scan_dry_run.py` 用例 36 日常拦 |

---

## 三、测试纪律（硬性）

1. **不许碰真实数据。** 自测的 `sp_worker.BASE` 已整体沙箱到临时目录；
   新写用例请沿用，并在末尾断言真实 BASE 下的文件**一个字节没动**。
   历史教训：`scan_dry_run` 曾直接读写仓库根目录的暗本底基线，每跑一次自测
   就把实测值覆盖一遍，中途被杀则**永久丢失**。
   ⚠ **光沙箱"写"还不够，"读"一样会害人** —— 见下面第 5 条。
2. **失败必须出自被测逻辑**，不能是用例自己的前置条件写错。
   踩过的例子：过滤条件写窄（`endswith('_uniq22.csv')` 漏掉 `_2` 后缀）；
   起点终点相等被前置检查先拦下。
3. **打桩会遮蔽源码检查。** `scan_dry_run` 把 `emit` / `log_to_file` / `_meta_line`
   打了桩，用 `inspect.getsource` 会拿到**桩**而不是真函数 —— 要查源码就读文件文本。
4. **用例编号连续**（现 **36 组**，都在 `tools\scan_dry_run.py`）。
   加用例请顺手把 `SELFTEST.bat` / `README.md` / `文件清单.md` 里的组数一起改。
5. **断言不许绑"这台机器当时的登记值"。**（2026-10-09 血的教训）
   `sp_worker` 里有 4 处 `sp_optics.acq_mode()`（L2064/2125/2442/3032），
   直接读工作区的 `光学条件.json`。真机跑一趟把它写成 `hv_mode=local`，
   第二天开发机跑自测**红了 4 项** —— 而 `sp_worker` 一行都没改。
   根因：`hv_mode=local` 会走"程序读不到真实高压"分支，把
   `elif 无高压` / `elif 条件正常` 两条**全部短路**。
   ⇒ 用例断言的是被测代码的行为，却偷偷掺进了真机的登记状态。
   这不是 bug 而是**噪声**：真机上拨一下开关开发机就红，久而久之没人再看红，
   正好把真错误一起藏了。
   ⇒ 修法：`scan_dry_run` 开头把 `sp_optics.FILE` 也沙箱到 tmp 并写**确定内容**，
     末尾断言真实文件没被动过 + 沙箱没被哪个用例拨回去（用例 `19g`）。
     要测某个接法的分支，就**显式改沙箱那份文件**再还原（见 `19f`），
     不要指望工作区里恰好是那个值。

---

## 四、行尾符（别踩）

本仓库行尾历史形成、**不统一**：

```
CRLF：*.bat / py32\spectro_console.py / tools\build_dist.py
LF  ：其余全部
```

脚本批量改码若按 LF 写回，被改文件会**整份**翻转 —— 不影响运行，
但 `git diff` 会把 700 行的文件报成"改了 1400 行"，真实改动被淹没、`git blame` 也废掉。
（发现方式：`--stat` 的行数 > 文件本身行数。）

**另一种同源的坏法：双 CR（`\r\r\n`）** —— 编辑工具把 `\r\n` 读成两个字符、写回时
又多带一个 CR。它**不影响运行**，也**不触发**上面那条"整份翻转"的判断（CRLF 个数没变），
但同样让 git 报"全文重写"。`check_eol.py` 自 2026-10-09 起补了"**双 CR / 落单 CR**"
两条判据 —— `tools\build_dist.py` 就曾被它漏过一整份文件，直到 10-09 才被发现。

改完跑 `py32\python.exe tools\check_eol.py`。
**新增文件请手动加进该脚本的 `FILES` 清单**，否则它不看着你。

---

## 五、文档改哪里

| 文档 | 改哪里 |
|---|---|
| 《光谱仪使用手册》 | **改 `_tmp_merge\` 的分块（00~03）**，再跑 `assemble.py`；别直接改根目录成品 |
| `README.md` | 直接改（维护者视角） |
| `VERSION` | 改第一行 + 追加变更史；**同时**追加 `CHANGELOG.md` |
| `docs\contract\` | 直接改（这里放长期有效的仪器事实与设计约束，改代码时回头查） |
| `程序说明.md` | 直接改（架构 / 依赖 / 打包） |

> ⚠️ `_tmp_merge\01_操作.md` 已被**手工加过多节**，而源文档 `光谱仪标准使用说明书.md`
> 较旧 ⇒ **不要重跑 `merge_parts.py`**（会把手工业内容冲掉）。

---

## 六、提交

- 提交信息用中文；第一行写清"做了什么"，必要时空一行再写"为什么"。
- 一次提交只做一件事；**重构与行为变更分开**。
- **`git mv` 之后如果要拆提交，拆完必须 `git add -A .`** ——
  否则 `git mv` 自动 stage 的"删除侧"会丢，提交后同一文件旧、新两处都在。
- 改了行为 → 同步 `VERSION` + `CHANGELOG.md`；改了对外能力 → 重新打包。
