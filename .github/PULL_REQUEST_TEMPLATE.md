## 改了什么

<!-- 一句话说清。多条就分点。 -->

## 为什么

<!-- 对应哪个已发生的问题 / issue 编号。不要写"为了更优雅"。 -->

Closes #

## 改了哪些文件 / 接口

| 文件 | 改动性质 |
|---|---|
|  |  |

<!-- 动到下面这些请单独标出来，它们都有跨版本后果： -->
- [ ] `VERSION` 第一行 + `CHANGELOG.md` + `docs/archive/内部变更史.md`（三处同步）
- [ ] 跨进程事件字段（`docs/contract/事件协议约定.md`）
- [ ] CSV 头 / 数据文件格式
- [ ] `sp_client.LONG_CMDS` 与 `spectro_daemon.DEDUPE_VERBS`
- [ ] `tools/build_dist.py` 的模块清单（漏了发布包会静默少文件）

## 验证

**跑过的**（贴关键输出，不要只写"通过"）：

```text

```

- [ ] `SELFTEST.bat`
- [ ] `py32\python.exe tools\scan_dry_run.py`
- [ ] `py32\python.exe tools\check_dist_drift.py`
- [ ] `tools\gui_smoke_test.py` + `check_gui_style.py`
- [ ] `py32\python.exe tools\check_eol.py`（行尾没有被改写）

**没跑的**（没有真机/没有现场条件时必须写清，别默认成"已通过"）：

## 回退方式

<!-- 例如：git revert 本提交即可；或需要同时还原 光学条件.json / 波长标定.json 的 .bak。 -->

## 交付自查

- [ ] 只改了与本任务相关的文件，没有顺手重构
- [ ] 新增的"唯一来源"没有被复制第二份（读数/判峰/统计/标准值/路径）
- [ ] 没有往仓库里加实验数据、发布包、内嵌解释器
