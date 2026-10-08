# 寿命测量工程 · VI 依赖关系分析（静态提取）

> 方法：从 VI 二进制提取 UTF-8 明文依赖路径（LabVIEW 把被调用 VI 的路径写在 VI 内）
> 说明：**界面控件标签不是明文存储，无法静态提取**，需在 LabVIEW 中打开查看

扫描 VI/CTL 文件：**94 个**

## 一、被引用最多的子 VI / 库（= 工程核心模块）

| 被引用次数 | 名称 |
|---|---|
| 50 | `SR430Driver_SR430_VISA Control.ctl` |
| 45 | `NI.LV.ALL.VI` |
| 34 | `SR430Driver_SR430_transaction.vi` |
| 6 | `Trim Whitespace.vi` |
| 6 | `error.llb` |
| 6 | `SR430Driver_SR430_clear.vi` |
| 6 | `SR430Driver_SR430_init.vi` |
| 6 | `SR430Driver_SR430_initialize.vi` |
| 5 | `Shamrock Get Serial Number.vi` |
| 5 | `Shamrock Get Grating.vi` |
| 5 | `Shamrock Get Number Devices.vi` |
| 5 | `ShamrockCIF.lvlib` |
| 5 | `Shamrock Set Flipper Mirror.vi` |
| 5 | `Shamrock Set Grating.vi` |
| 5 | `Shamrock Initialize.vi` |
| 4 | `SR430Driver_SR430_STB.vi` |
| 4 | `SR430Driver_SR430_call_chain_string.vi` |
| 4 | `SR430Driver_SR430_close.vi` |
| 4 | `(SR430Driver_SR430_get_bins_per_record.vi` |
| 4 | `SR430Driver_SR430_id_query.vi` |
| 4 | `SR430Driver_SR430_set_trigger_level.vi` |
| 4 | `SR430Driver_SR430_set_cursor_on_off.vi` |
| 4 | `SR430Driver_SR430_set_discriminator_level.vi` |
| 4 | `SR430Driver_SR430_set_discriminator_slope.vi` |
| 4 | `SR430Driver_SR430_set_trigger_slope.vi` |
| 4 | `SR430Driver_SR430_interface_ready.vi` |
| 4 | `SR430Driver_SR430_pause.vi` |
| 4 | `SR430Driver_SR430_read_bindata.vi` |
| 4 | `SR430Driver_SR430_set_bin_width.vi` |
| 4 | `(SR430Driver_SR430_set_bins_per_record.vi` |
| 4 | `)SR430Driver_SR430_set_records_per_scan.vi` |
| 4 | `SR430Driver_SR430_set_trigger_offset.vi` |
| 4 | `SR430Driver_SR430_start.vi` |
| 4 | `SR430_232_clear.vi` |
| 4 | `SR430_232_id_query.vi` |
| 4 | `SR430_232_pause.vi` |
| 4 | `SR430_232_set_bin_width.vi` |
| 4 | `SR430_232_set_bins_per_record.vi` |
| 4 | `SR430_232_set_discriminator_level.vi` |
| 4 | `SR430_232_set_discriminator_slop.vi` |
| 4 | `SR430_232_set_records_per_scan.vi` |
| 4 | `SR430_232_set_trigger_level.vi` |
| 4 | `SR430_232_set_trigger_offset.vi` |
| 4 | `SR430_232_set_trigger_slop.vi` |
| 4 | `SR430_232_start.vi` |

## 二、各 VI 的依赖清单

### `LAB/2011andorSR430/SR430Driver_SR430_STB.vi`
- 库标签：<vilib>
- 依赖（4）：
  - SR430Driver_SR430_STB.vi
  - SR430Driver_SR430_VISA Control.ctl
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430/SR430Driver_SR430_VISA Control.ctl`
- 依赖（2）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl

### `LAB/2011andorSR430/SR430Driver_SR430_call_chain_string.vi`
- 依赖（2）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_call_chain_string.vi

### `LAB/2011andorSR430/SR430Driver_SR430_clear.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_close.vi`
- 依赖（3）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_close.vi

### `LAB/2011andorSR430/SR430Driver_SR430_get_bins_per_record.vi`
- 依赖（8）：
  - (SR430Driver_SR430_get_bins_per_record.vi
  - BDHP(SR430Driver_SR430_get_bins_per_record.vi
  - FPHP(SR430Driver_SR430_get_bins_per_record.vi
  - LVIN(SR430Driver_SR430_get_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS(SR430Driver_SR430_get_bins_per_record.vi

### `LAB/2011andorSR430/SR430Driver_SR430_id_query.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_id_query.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_init.vi`
- 依赖（9）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_set_cursor_on_off.vi
  - SR430Driver_SR430_set_discriminator_level.vi
  - SR430Driver_SR430_set_discriminator_slope.vi
  - SR430Driver_SR430_set_trigger_level.vi
  - SR430Driver_SR430_set_trigger_slope.vi

### `LAB/2011andorSR430/SR430Driver_SR430_initialize.vi`
- 依赖（5）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_close.vi
  - SR430Driver_SR430_id_query.vi
  - SR430Driver_SR430_initialize.vi

### `LAB/2011andorSR430/SR430Driver_SR430_interface_ready.vi`
- 依赖（1）：
  - SR430Driver_SR430_interface_ready.vi

### `LAB/2011andorSR430/SR430Driver_SR430_pause.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_pause.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_read_bindata.vi`
- 依赖（5）：
  - (SR430Driver_SR430_get_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_read_bindata.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_reset.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_reset.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_bin_width.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_bin_width.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_bins_per_record.vi`
- 依赖（8）：
  - (SR430Driver_SR430_set_bins_per_record.vi
  - BDHP(SR430Driver_SR430_set_bins_per_record.vi
  - FPHP(SR430Driver_SR430_set_bins_per_record.vi
  - LVIN(SR430Driver_SR430_set_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS(SR430Driver_SR430_set_bins_per_record.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_cursor_on_off.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_cursor_on_off.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_discriminator_level.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_discriminator_level.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_discriminator_slope.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_discriminator_slope.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_records_per_scan.vi`
- 依赖（8）：
  - )SR430Driver_SR430_set_records_per_scan.vi
  - BDHP)SR430Driver_SR430_set_records_per_scan.vi
  - FPHP)SR430Driver_SR430_set_records_per_scan.vi
  - LVIN)SR430Driver_SR430_set_records_per_scan.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS)SR430Driver_SR430_set_records_per_scan.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_trigger_level.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_level.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_trigger_offset.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_offset.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_set_trigger_slope.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_slope.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_start.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_start.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430Driver_SR430_transaction.vi`
- 依赖（9）：
  - BDHP SR430Driver_SR430_transaction.vi
  - FPHP SR430Driver_SR430_transaction.vi
  - LVIN SR430Driver_SR430_transaction.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_call_chain_string.vi
  - SR430Driver_SR430_interface_ready.vi
  - SR430Driver_SR430_transaction.vi
  - VIDS SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430/SR430_232_clear.vi`
- 依赖（1）：
  - SR430_232_clear.vi

### `LAB/2011andorSR430/SR430_232_id_query.vi`
- 依赖（1）：
  - SR430_232_id_query.vi

### `LAB/2011andorSR430/SR430_232_pause.vi`
- 依赖（1）：
  - SR430_232_pause.vi

### `LAB/2011andorSR430/SR430_232_reset.vi`
- 依赖（1）：
  - SR430_232_reset.vi

### `LAB/2011andorSR430/SR430_232_set_bin_width.vi`
- 依赖（1）：
  - SR430_232_set_bin_width.vi

### `LAB/2011andorSR430/SR430_232_set_bins_per_record.vi`
- 依赖（5）：
  - BDHP SR430_232_set_bins_per_record.vi
  - FPHP SR430_232_set_bins_per_record.vi
  - LVIN SR430_232_set_bins_per_record.vi
  - SR430_232_set_bins_per_record.vi
  - VIDS SR430_232_set_bins_per_record.vi

### `LAB/2011andorSR430/SR430_232_set_discriminator_level.vi`
- 依赖（1）：
  - SR430_232_set_discriminator_level.vi

### `LAB/2011andorSR430/SR430_232_set_discriminator_slop.vi`
- 依赖（1）：
  - SR430_232_set_discriminator_slop.vi

### `LAB/2011andorSR430/SR430_232_set_records_per_scan.vi`
- 依赖（1）：
  - SR430_232_set_records_per_scan.vi

### `LAB/2011andorSR430/SR430_232_set_trigger_level.vi`
- 依赖（1）：
  - SR430_232_set_trigger_level.vi

### `LAB/2011andorSR430/SR430_232_set_trigger_offset.vi`
- 依赖（1）：
  - SR430_232_set_trigger_offset.vi

### `LAB/2011andorSR430/SR430_232_set_trigger_slop.vi`
- 依赖（1）：
  - SR430_232_set_trigger_slop.vi

### `LAB/2011andorSR430/SR430_232_start.vi`
- 依赖（1）：
  - SR430_232_start.vi

### `LAB/2011andorSR430/SR430_232发送读取字符串.vi`
- 库标签：<vilib>
- 依赖（2）：
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430/SR430_232查询接口状态.vi`
- 库标签：<vilib>
- 依赖（2）：
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430/保存原始3D数据.vi`
- 库标签：<vilib>
- 依赖（3）：
  - Write To Spreadsheet File (string).vi
  - Write To Spreadsheet File.vi
  - file.llb

### `LAB/2011andorSR430/保存原始数据.vi`
- 库标签：<vilib>
- 依赖（3）：
  - Write To Spreadsheet File (string).vi
  - Write To Spreadsheet File.vi
  - file.llb

### `LAB/2011andorSR430/寿命测量程序.vi`
- 依赖（1）：
  - SR430Driver_SR430_VISA Control.ctl

### `LAB/2011andorSR430/数据测试.vi`
- 库标签：<userlib>, <vilib>
- 依赖（32）：
  - (SR430Driver_SR430_set_bins_per_record.vi
  - )SR430Driver_SR430_set_records_per_scan.vi
  - 3D Surface.xctl
  - Plot Helper (Vector).vi
  - Plot Helper.vi
  - SR430Driver_SR430_STB.vi
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_initialize.vi
  - SR430Driver_SR430_pause.vi
  - SR430Driver_SR430_read_bindata.vi
  - SR430Driver_SR430_set_bin_width.vi
  - SR430Driver_SR430_set_trigger_offset.vi
  - SR430Driver_SR430_start.vi
  - SR430_232_clear.vi
  - SR430_232_pause.vi
  - SR430_232_set_bin_width.vi
  - SR430_232_set_bins_per_record.vi
  - SR430_232_set_records_per_scan.vi
  - SR430_232_set_trigger_offset.vi
  - SR430_232_start.vi
  - Shamrock Get Grating.vi
  - Shamrock Get Number Devices.vi
  - Shamrock Get Serial Number.vi
  - Shamrock Get Wavelength.vi
  - Shamrock Initialize.vi
  - Shamrock Set Auto Slit Width.vi
  - Shamrock Set Flipper Mirror.vi
  - Shamrock Set Grating.vi
  - Shamrock Set Wavelength.vi
  - ShamrockCIF.lvlib

### `LAB/2011andorSR430/硬件配置.vi`
- 库标签：<userlib>, <vilib>
- 依赖（17）：
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_initialize.vi
  - SR430_232_id_query.vi
  - SR430_232_set_discriminator_level.vi
  - SR430_232_set_discriminator_slop.vi
  - SR430_232_set_trigger_level.vi
  - SR430_232_set_trigger_slop.vi
  - Shamrock Get Grating.vi
  - Shamrock Get Number Devices.vi
  - Shamrock Get Serial Number.vi
  - Shamrock Initialize.vi
  - Shamrock Set Flipper Mirror.vi
  - Shamrock Set Grating.vi
  - ShamrockCIF.lvlib
  - VISA Configure Serial Port (Instr).vi
  - _visa.llb

### `LAB/2011andorSR430积分/SR430Driver_SR430_STB.vi`
- 库标签：<vilib>
- 依赖（4）：
  - SR430Driver_SR430_STB.vi
  - SR430Driver_SR430_VISA Control.ctl
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430积分/SR430Driver_SR430_VISA Control.ctl`
- 依赖（2）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl

### `LAB/2011andorSR430积分/SR430Driver_SR430_call_chain_string.vi`
- 依赖（2）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_call_chain_string.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_clear.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_close.vi`
- 依赖（3）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_close.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_get_bins_per_record.vi`
- 依赖（8）：
  - (SR430Driver_SR430_get_bins_per_record.vi
  - BDHP(SR430Driver_SR430_get_bins_per_record.vi
  - FPHP(SR430Driver_SR430_get_bins_per_record.vi
  - LVIN(SR430Driver_SR430_get_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS(SR430Driver_SR430_get_bins_per_record.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_id_query.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_id_query.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_init.vi`
- 依赖（9）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_set_cursor_on_off.vi
  - SR430Driver_SR430_set_discriminator_level.vi
  - SR430Driver_SR430_set_discriminator_slope.vi
  - SR430Driver_SR430_set_trigger_level.vi
  - SR430Driver_SR430_set_trigger_slope.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_initialize.vi`
- 依赖（5）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_close.vi
  - SR430Driver_SR430_id_query.vi
  - SR430Driver_SR430_initialize.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_interface_ready.vi`
- 依赖（1）：
  - SR430Driver_SR430_interface_ready.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_pause.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_pause.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_read_bindata.vi`
- 依赖（5）：
  - (SR430Driver_SR430_get_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_read_bindata.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_reset.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_reset.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_bin_width.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_bin_width.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_bins_per_record.vi`
- 依赖（8）：
  - (SR430Driver_SR430_set_bins_per_record.vi
  - BDHP(SR430Driver_SR430_set_bins_per_record.vi
  - FPHP(SR430Driver_SR430_set_bins_per_record.vi
  - LVIN(SR430Driver_SR430_set_bins_per_record.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS(SR430Driver_SR430_set_bins_per_record.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_cursor_on_off.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_cursor_on_off.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_discriminator_level.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_discriminator_level.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_discriminator_slope.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_discriminator_slope.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_records_per_scan.vi`
- 依赖（8）：
  - )SR430Driver_SR430_set_records_per_scan.vi
  - BDHP)SR430Driver_SR430_set_records_per_scan.vi
  - FPHP)SR430Driver_SR430_set_records_per_scan.vi
  - LVIN)SR430Driver_SR430_set_records_per_scan.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_transaction.vi
  - VIDS)SR430Driver_SR430_set_records_per_scan.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_trigger_level.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_level.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_trigger_offset.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_offset.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_set_trigger_slope.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_set_trigger_slope.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_start.vi`
- 依赖（4）：
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_start.vi
  - SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430Driver_SR430_transaction.vi`
- 依赖（9）：
  - BDHP SR430Driver_SR430_transaction.vi
  - FPHP SR430Driver_SR430_transaction.vi
  - LVIN SR430Driver_SR430_transaction.vi
  - NI.LV.ALL.VI
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_call_chain_string.vi
  - SR430Driver_SR430_interface_ready.vi
  - SR430Driver_SR430_transaction.vi
  - VIDS SR430Driver_SR430_transaction.vi

### `LAB/2011andorSR430积分/SR430_232_clear.vi`
- 依赖（1）：
  - SR430_232_clear.vi

### `LAB/2011andorSR430积分/SR430_232_id_query.vi`
- 依赖（1）：
  - SR430_232_id_query.vi

### `LAB/2011andorSR430积分/SR430_232_pause.vi`
- 依赖（1）：
  - SR430_232_pause.vi

### `LAB/2011andorSR430积分/SR430_232_reset.vi`
- 依赖（1）：
  - SR430_232_reset.vi

### `LAB/2011andorSR430积分/SR430_232_set_bin_width.vi`
- 依赖（1）：
  - SR430_232_set_bin_width.vi

### `LAB/2011andorSR430积分/SR430_232_set_bins_per_record.vi`
- 依赖（5）：
  - BDHP SR430_232_set_bins_per_record.vi
  - FPHP SR430_232_set_bins_per_record.vi
  - LVIN SR430_232_set_bins_per_record.vi
  - SR430_232_set_bins_per_record.vi
  - VIDS SR430_232_set_bins_per_record.vi

### `LAB/2011andorSR430积分/SR430_232_set_discriminator_level.vi`
- 依赖（1）：
  - SR430_232_set_discriminator_level.vi

### `LAB/2011andorSR430积分/SR430_232_set_discriminator_slop.vi`
- 依赖（1）：
  - SR430_232_set_discriminator_slop.vi

### `LAB/2011andorSR430积分/SR430_232_set_records_per_scan.vi`
- 依赖（1）：
  - SR430_232_set_records_per_scan.vi

### `LAB/2011andorSR430积分/SR430_232_set_trigger_level.vi`
- 依赖（1）：
  - SR430_232_set_trigger_level.vi

### `LAB/2011andorSR430积分/SR430_232_set_trigger_offset.vi`
- 依赖（1）：
  - SR430_232_set_trigger_offset.vi

### `LAB/2011andorSR430积分/SR430_232_set_trigger_slop.vi`
- 依赖（1）：
  - SR430_232_set_trigger_slop.vi

### `LAB/2011andorSR430积分/SR430_232_start.vi`
- 依赖（1）：
  - SR430_232_start.vi

### `LAB/2011andorSR430积分/SR430_232发送读取字符串.vi`
- 库标签：<vilib>
- 依赖（2）：
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430积分/SR430_232查询接口状态.vi`
- 库标签：<vilib>
- 依赖（2）：
  - Trim Whitespace.vi
  - error.llb

### `LAB/2011andorSR430积分/保存原始3D数据.vi`
- 库标签：<vilib>
- 依赖（3）：
  - Write To Spreadsheet File (string).vi
  - Write To Spreadsheet File.vi
  - file.llb

### `LAB/2011andorSR430积分/保存原始数据.vi`
- 库标签：<vilib>
- 依赖（3）：
  - Write To Spreadsheet File (string).vi
  - Write To Spreadsheet File.vi
  - file.llb

### `LAB/2011andorSR430积分/寿命测量程序（积分）.vi`
- 依赖（1）：
  - SR430Driver_SR430_VISA Control.ctl

### `LAB/2011andorSR430积分/数据测试（积分）.vi`
- 库标签：<userlib>, <vilib>
- 依赖（36）：
  - (SR430Driver_SR430_set_bins_per_record.vi
  - )SR430Driver_SR430_set_records_per_scan.vi
  - 1D Numeric Integration.vi
  - 3D Surface.xctl
  - 8numeric.llb
  - NI_AALPro.lvlib
  - Numeric Integration.vi
  - Plot Helper (Vector).vi
  - Plot Helper.vi
  - SR430Driver_SR430_STB.vi
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_clear.vi
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_initialize.vi
  - SR430Driver_SR430_pause.vi
  - SR430Driver_SR430_read_bindata.vi
  - SR430Driver_SR430_set_bin_width.vi
  - SR430Driver_SR430_set_trigger_offset.vi
  - SR430Driver_SR430_start.vi
  - SR430_232_clear.vi
  - SR430_232_pause.vi
  - SR430_232_set_bin_width.vi
  - SR430_232_set_bins_per_record.vi
  - SR430_232_set_records_per_scan.vi
  - SR430_232_set_trigger_offset.vi
  - SR430_232_start.vi
  - Shamrock Get Grating.vi
  - Shamrock Get Number Devices.vi
  - Shamrock Get Serial Number.vi
  - Shamrock Get Wavelength.vi
  - Shamrock Initialize.vi
  - Shamrock Set Auto Slit Width.vi
  - Shamrock Set Flipper Mirror.vi
  - Shamrock Set Grating.vi
  - Shamrock Set Wavelength.vi
  - ShamrockCIF.lvlib

### `LAB/2011andorSR430积分/硬件配置.vi`
- 库标签：<userlib>, <vilib>
- 依赖（17）：
  - SR430Driver_SR430_VISA Control.ctl
  - SR430Driver_SR430_init.vi
  - SR430Driver_SR430_initialize.vi
  - SR430_232_id_query.vi
  - SR430_232_set_discriminator_level.vi
  - SR430_232_set_discriminator_slop.vi
  - SR430_232_set_trigger_level.vi
  - SR430_232_set_trigger_slop.vi
  - Shamrock Get Grating.vi
  - Shamrock Get Number Devices.vi
  - Shamrock Get Serial Number.vi
  - Shamrock Initialize.vi
  - Shamrock Set Flipper Mirror.vi
  - Shamrock Set Grating.vi
  - ShamrockCIF.lvlib
  - VISA Configure Serial Port (Instr).vi
  - _visa.llb

### `LAB/500光谱仪库函数/andor光谱仪控制程序.vi`
- 库标签：<userlib>
- 依赖（36）：
  - Shamrock Auto Slit Is Present.vi
  - Shamrock Auto Slit Reset.vi
  - Shamrock Eeprom Get Optical Params.vi
  - Shamrock Flipper Mirror Reset.vi
  - Shamrock Get Accessory State.vi
  - Shamrock Get Auto Slit Coefficients.vi
  - Shamrock Get Auto Slit Width.vi
  - Shamrock Get Calibration.vi
  - Shamrock Get Detector Offset.vi
  - Shamrock Get Filter Info.vi
  - Shamrock Get Filter.vi
  - Shamrock Get Grating Info.vi
  - Shamrock Get Grating.vi
  - Shamrock Get Number Devices.vi
  - Shamrock Get Number Gratings.vi
  - Shamrock Get Serial Number.vi
  - Shamrock Get Shutter.vi
  - Shamrock Get Turret.vi
  - Shamrock Get Wavelength Limits.vi
  - Shamrock Get Wavelength.vi
  - Shamrock Goto Zero Order.vi
  - Shamrock Initialize.vi
  - Shamrock Set Auto Slit Width.vi
  - Shamrock Set Detector Offset.vi
  - Shamrock Set Filter.vi
  - Shamrock Set Flipper Mirror.vi
  - Shamrock Set Grating Offset.vi
  - Shamrock Set Grating.vi
  - Shamrock Set Shutter.vi
  - Shamrock Set Turret.vi
  - Shamrock Set Wavelength.vi
  - Shamrock Wavelength Reset.vi
  - ShamrockCIF.lvlib
  - VIs Shamrock Auto Slit Is Present.vi
  - VIs Shamrock Flipper Mirror Reset.vi
  - code translator.vi

### `LAB/500光谱仪库函数/code translator.vi`
- 库标签：<userlib>
- 依赖（2）：
  - NI.LV.ALL.VI
  - code translator.vi


## 三、硬编码磁盘路径

未发现硬编码盘符路径（可能以相对路径或参数文件形式存在）

## 四、硬件相关引用统计

| 硬件相关 | 涉及文件数 |
|---|---|
| VISA | 50 |
| Shamrock | 5 |
| SR430Driver | 54 |
| SR430_232 | 36 |
| MCC/DAQ | 0 |