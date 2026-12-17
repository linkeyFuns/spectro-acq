# -*- coding: utf-8 -*-
"""生成可分发的产品包：发布包\\SpectroConsole\\

为什么要有这个脚本
------------------
手工拷文件一定会漏（后端会子进程调 sham_probe.py / ftdi_kick.py，
DLL 要在 dll\\ 而不是原来那个 LabVIEW 目录里……），而且拷错的包在
**开发机上照样能跑**（因为旧路径还在），到了别的机器才暴露。
所以：① 用脚本拷，② 拷完自动搬到别处跑一遍自检（见文件末尾 verify 步骤）。

设计取舍
--------
- **py32 整个解释器一起拷**（19 MB）：它是自包含的嵌入式 Python，
  没有 site-packages、不依赖注册表。省事且不会因为少拷一个 .pyd 而在现场炸。
- 只拷 12 个运行时 .py，那 36 个一次性诊断脚本不进包（它们写死了开发机路径）。
- 三份清单（ROOT_PY / PY32_PY / TOOLS_PY）是**唯一口径**：check_manifest() 会用
  import 闭包反查"有没有该拷却漏拷的模块"，在**打包前**就把漏拷拦下来。
- .bat 一律 **纯 ASCII + CRLF**（cmd 会把 UTF-8 的中文解成乱码），写完立刻断言。
"""
import argparse
import ast
import datetime
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(BASE, '发布包', 'SpectroConsole')

# ---- 64 位侧：界面主程序 + 它 import 的根目录模块 ----
ROOT_PY = [
    'sp_gui.py', 'sp_style.py', 'sp_optics.py', 'sp_config.py', 'sp_log.py',
    'wl_cal.py',              # 波长标定修正表（2026-10-19；界面与后端共用）
    'sp_curve.py',            # 曲线几何/刻度/折线的纯计算（2026-10-20；GUI 与 SVG 导出共用）
    'sp_uistate.py',          # 界面事实快照与显示口径（2026-10-21；收敛散落的 configure）
    'sp_uitext.py',           # 界面说明文字注册表（2026-11-10；分层/生命周期唯一来源）
    'sp_std.py',              # 标准测量配置唯一来源（2026-11-05；GUI/后端/自检共用）
    'sp_stats.py',            # 时序统计唯一实现（2026-11-05；扫描/监测/预检共用）
    'sp_proto.py',            # 本机通道 HOST/PORT/协议版本（2026-11-05；GUI/后端/脚本共用）
    'sp_icons.py',            # 界面图标唯一来源（2026-11-30；字体子集加载 + 降级）
    'sp_baseline.py',         # 基线解析/校验唯一实现（2026-12-10；GUI 与导入校验共用）
]

# ---- 32 位侧：只拷这些运行时脚本（其余是一次性诊断，不进包）----
PY32_PY = [
    'sp_paths.py', 'sp_worker.py', 'sp_lock.py',
    'sp_bins.py',             # 1024-bin 读数唯一实现（三程序共用）
    'sp_peaks.py',            # 谱线峰值指标唯一实现（2026-10-23；快检与波长标定共用）
    'spectro_daemon.py', 'spectro_console.py', 'sp_client.py',
    'scan_guard.py',          # scan_dry_run 用例 59f 会读它的源码（漏拷=干跑崩）
    'sp_daemon_stop.py', 'sp_check.py', 'sp_wavelength_cal.py',
    'sham_probe.py', 'ftdi_kick.py',
    'sp_hv.py',              # 高压写入唯一安全入口（2026-12-10；worker 与 console 共用）
]

# ---- 工具脚本 ----
# ★ grating_filter_check / repeat_test 必须带上：scan_dry_run.py 会 import 它们，
#   少了这俩，发布包里的干跑会在"搬到别的路径"之后才炸（开发机上因为 tools\ 里
#   一直有这两个文件，反而看不出来）。2026-09-29 实测踩到。
TOOLS_PY = [
    'check_gui_style.py', 'gui_smoke_test.py', 'log_verify.py',
    'scan_dry_run.py', 'plot_spectrum.py', 'find_plot_python.py',
    'analyze_bins.py',          # λ×t 门控分析（读 *_bins.csv，无第三方依赖）
    'grating_filter_check.py', 'repeat_test.py',
    'filter_sweep_report.py',   # scan_dry_run 用例 68g 会读它的源码（漏拷=干跑崩）
    'aux1_test.py',             # scan_dry_run 用例 59f 会读它的源码（漏拷=干跑崩）
    'pe_imports.py',            # 读 PE 导入表：现场判断"缺哪个系统 DLL"
    'check_dist_drift.py',      # 现场自校验：包内文件有没有被手改过
    'check_curve_text.py',      # 曲线刻度/文字几何回归（直接 import 真实 sp_gui）
    'check_pct_format.py',      # 裸 % 静态检查（★ 2026-10-23 真机静默故障的根因）
    'audit_silent_except.py',   # 把所有 except: pass 列出来（不给结论，供人判断）
    'deploy_check.py',          # 装机后自检：版本号/关键文件/现场数据（不碰仪器）
    'trigA_bench.py',           # 模式 A 一键验证：可用性四条 + 性能矩阵（不碰高压）
    'nrec_gap_sweep.py',        # NREC 记录间隔扫描（重启 daemon 换 SP_NREC_GAP_S）
]

# ---- 开发残留黑名单：绝不打进发布包 ----
# 背景（2026-10-08）：py32\ 下"非 .py 一律照搬"（解释器 .dll/.pyd 就是这么进去的），
# 于是重构脚本留下的 sp_worker.py.p2bak / .p2bak2 也被当成运行时文件打包进现场，
# 82 文件变 88 文件。这里显式拦掉备份与编辑器临时件。
SKIP_SUFFIX = ('.p2bak', '.p2bak2', '.bak', '.orig', '.tmp', '.pyc', '.pyo', '.swp')
SKIP_PREFIX = ('_p2_', '~$', '.~')


def _skip(name):
    """True = 这是开发残留，不进发布包。"""
    low = name.lower()
    return low.endswith(SKIP_SUFFIX) or low.startswith(SKIP_PREFIX)


# ★ rc43（复审 P1-05）：明确名称白名单 —— 不再用扩展名通配（evil.dll /
#   vendor.dll / unknown.exe 以前都能混进来）。只允许 python.org 3.13.1
#   embeddable-win32 的固定文件 + 许可说明；换解释器版本必须同步改这里。
PY32_RUNTIME_FILES = frozenset((
    'LICENSE.txt', 'README.md', 'python.cat',
    'python.exe', 'pythonw.exe', 'python3.dll', 'python313.dll',
    'python313.zip', 'python313._pth',
    'libcrypto-3.dll', 'libffi-8.dll', 'libssl-3.dll', 'sqlite3.dll',
    'vcruntime140.dll',
    '_asyncio.pyd', '_bz2.pyd', '_ctypes.pyd', '_decimal.pyd',
    '_elementtree.pyd', '_hashlib.pyd', '_lzma.pyd', '_multiprocessing.pyd',
    '_overlapped.pyd', '_queue.pyd', '_socket.pyd', '_sqlite3.pyd',
    '_ssl.pyd', '_uuid.pyd', '_wmi.pyd', '_zoneinfo.pyd',
    'pyexpat.pyd', 'select.pyd', 'unicodedata.pyd', 'winsound.pyd',
))


def py32_nonpy_ok(name):
    """py32\\ 下非 .py 文件是否允许进包（P1-23 / rc43 P1-05）。

    只认明确文件清单 PY32_RUNTIME_FILES：未登记的 EXE/DLL/PYD（即使扩展名
    合法）一律不进包；BINARY_MANIFEST 还会在验收侧做反向集合核对。
    """
    return name in PY32_RUNTIME_FILES

# ---- 文档（《光谱仪使用手册》md + html + 图示）----
# ★ 许可类文件必须随包分发 —— 内嵌 Python 是 PSF 许可、Andor DLL 有再分发限制，
#   THIRD_PARTY_NOTICES.md 是说明"哪些能跟着这个包走、哪些不能"的唯一凭据。
#   CHANGELOG.md 让现场能看"这个版本和上一个差在哪"（更新/回滚时用得上）。
DOCS = ['光谱仪使用手册.md', '光谱仪使用手册.html', '程序说明.md',
        'LICENSE', 'THIRD_PARTY_NOTICES.md', 'CHANGELOG.md']

# ★ 2026-12-16（第三轮审查 P1-21）：资产清单的白名单**唯一来源**。
#   以前这个表藏在 write_build_info() 里，check_dist_drift 只验"清单里列的还在"，
#   不验"包里多出来的资产有没有登记"—— VERSION 被手塞一份新的也不会报。
#   把表提到模块级，打包与核对共用一份；新增资产必须同步登记。
ASSET_PATTERNS = (
    'VERSION', 'README.md', '*.bat',
    u'文档/LICENSE', u'文档/THIRD_PARTY_NOTICES.md', u'文档/CHANGELOG.md',
    u'文档/*.md', u'文档/*.html',
    'assets/icons/*.ttf', 'py32/*.bat', 'py32/*._pth',
    # ★ rc44（复审 P1-04）：runtime64 的 ._pth 直接控制启动时的模块搜索路径，
    #   必须与 VERSION / 启动脚本一样受资产清单哈希保护。
    'runtime64/*._pth',
)

# ---- DLL（开发布局：LAB_work\\LAB\\2011andorSR430积分）----
# ★ P0-07（2026-12-16）：默认参数构建的是**本地完整包**，仅供同一台仪器的
#   使用方，不得上传公开仓库；公开仓库的 CI 用 --no-dll，只放 dll\README.txt。
DLL_SRC = os.path.join(BASE, 'LAB_work', 'LAB', '2011andorSR430积分')
DLL_NAMES = ['ShamrockCIF.dll', 'atshamrock.dll']

WRITTEN = []


def w(relpath, text, crlf=True):
    """写文本文件；.bat 强制 CRLF 且必须纯 ASCII。"""
    p = os.path.join(DIST, relpath)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if relpath.endswith('.bat'):
        for ch in text:
            if ord(ch) > 127:
                raise SystemExit('[FAIL] .bat 含非 ASCII 字符：%s → %r' % (relpath, ch))
        text = text.replace('\n', '\r\n')
    with io.open(p, 'w', encoding='utf-8', newline='' if not crlf else '\r\n') as f:
        f.write(text)
    WRITTEN.append(relpath)


# ============================ .bat 内容 ============================

FIND_PY_BAT = r"""@echo off
rem ============================================================
rem  Locate the 64-bit Python used by the GUI, and remember it
rem  in runtime_python.txt so the other .bat files never have
rem  to guess again.  ASCII only (cmd mangles UTF-8).
rem ============================================================
chcp 437 >nul
cd /d "%~dp0."
set "PY="

echo.
echo  Looking for a 64-bit Python with tkinter...
echo.
echo  NOTE: this package already carries runtime64\ - you only need
echo        this tool if runtime64\ was removed or is broken.
echo.

for %%P in (
  "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
  "C:\Python313\python.exe"
  "C:\Python312\python.exe"
  "C:\Python311\python.exe"
  "C:\Program Files\Python313\python.exe"
  "C:\Program Files\Python312\python.exe"
  "C:\Program Files\Python311\python.exe"
) do (
  if not defined PY if exist "%%~P" set "PY=%%~P"
)

if not defined PY (
  for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PY set "PY=%%~P"
  )
)

if not defined PY goto notfound

echo  Found: %PY%
"%PY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 (
  echo.
  echo  [WARN] This Python has NO tkinter - the GUI will not start.
  echo         Reinstall Python and tick "tcl/tk and IDLE".
  echo.
)

> "%~dp0runtime_python.txt" echo %PY%
echo.
echo  Saved to runtime_python.txt
echo  You can now double-click START_GUI.bat
echo.
pause
exit /b 0

:notfound
echo  [FAIL] No Python found.
echo         Install Python 3.12 or 3.13 (64-bit) from python.org,
echo         then run this file again.
echo.
echo         Or create runtime_python.txt by hand: one line,
echo         the full path to python.exe
echo.
pause
exit /b 1
"""

FIND_PY_HOOK = r"""@echo off
rem --- internal: sets PY (console) and PYW (windowed) for the caller ---
rem --- bundled runtime64\ wins; system Python is only a fallback ---
set "PY="
set "PYW="
set "_P="
if exist "%~dp0runtime64\python.exe" set "PY=%~dp0runtime64\python.exe"
if not defined PY if exist "%~dp0runtime_python.txt" set /p _P=<"%~dp0runtime_python.txt"
if not defined PY if defined _P if exist "%_P%" set "PY=%_P%"
if not defined PY (
  for %%Q in (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
    "C:\Python313\python.exe"
    "C:\Python312\python.exe"
    "C:\Python311\python.exe"
    "C:\Program Files\Python313\python.exe"
    "C:\Program Files\Python312\python.exe"
    "C:\Program Files\Python311\python.exe"
  ) do (
    if not defined PY if exist "%%~Q" set "PY=%%~Q"
  )
)
if not defined PY exit /b 1
if defined PY set "PYW=%PY:python.exe=pythonw.exe%"
if not defined PYW set "PYW=%PY%"
if not exist "%PYW%" set "PYW=%PY%"
if exist "%~dp0runtime64\tcl\tcl8.6" set "TCL_LIBRARY=%~dp0runtime64\tcl\tcl8.6"
if exist "%~dp0runtime64\tcl\tk8.6" set "TK_LIBRARY=%~dp0runtime64\tcl\tk8.6"
exit /b 0
"""

START_GUI_BAT = r"""@echo off
rem ============================================================
rem  Start the spectrograph GUI.
rem  1) launch silently with pythonw
rem  2) if no heartbeat file within 6 s, rerun with the console
rem     python so the traceback stays on screen
rem  ASCII only.
rem  chcp 65001 (UTF-8 console): PYTHONIOENCODING is utf-8, so a 437
rem  console turns every Chinese log line into garbage.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING=utf-8"

call "%~dp0_find_python.bat"
if errorlevel 1 goto nopython

set "HB=%~dp0gui_heartbeat.txt"
if exist "%HB%" del /q "%HB%" >nul 2>&1

start "" "%PYW%" "%~dp0sp_gui.py"

%SystemRoot%\System32\ping.exe -n 7 127.0.0.1 >nul
if exist "%HB%" exit /b 0

echo.
echo ============================================================
echo  GUI did NOT start - error output follows
echo ============================================================
echo.
"%PY%" -u "%~dp0sp_gui.py"
echo.
echo  log file: fatal_YYYYMMDD.log (in the log folder)
echo.
pause
exit /b 1

:nopython
echo.
echo ============================================================
echo  No 64-bit Python found.
echo  Run FIND_PYTHON.bat first.
echo ============================================================
echo.
pause
exit /b 1
"""

START_GUI_DEBUG_BAT = r"""@echo off
rem ============================================================
rem  GUI in DEBUG mode: keeps this console open so every log
rem  line and traceback is visible.  ASCII only.
rem  chcp 65001: our tracebacks/log lines are Chinese (UTF-8).
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING=utf-8"

call "%~dp0_find_python.bat"
if errorlevel 1 (
  echo No 64-bit Python found. Run FIND_PYTHON.bat first.
  pause
  exit /b 1
)

echo ============================================================
echo  DEBUG mode - do not close this window (it closes the GUI)
echo ============================================================
echo.
"%PY%" -u "%~dp0sp_gui.py"
echo.
echo  GUI exited (code %ERRORLEVEL%)
echo.
pause
"""

START_CONSOLE_BAT = r"""@echo off
rem ============================================================
rem  Menu driven console (32-bit backend, no GUI needed).
rem  ASCII only - the Python program prints UTF-8, we switch
rem  the console code page to 65001 for that.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Spectro Console
"%~dp0py32\python.exe" -u "%~dp0py32\spectro_console.py"
echo.
echo [done] press any key to close
pause >nul
"""

START_SERVICE_BAT = r"""@echo off
rem ============================================================
rem  Resident service: keeps the monochromator + SR430 connected
rem  so the GUI opens "already connected".
rem  KEEP THIS WINDOW OPEN. Closing it releases the instruments.
rem  ASCII only.
rem  chcp 65001: the daemon logs in Chinese (UTF-8); a 437 console
rem  would show every line as garbage.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if not exist "%~dp0py32\python.exe" (
  echo.
  echo  Cannot find py32\python.exe - package is incomplete.
  echo.
  pause
  exit /b 1
)

echo ============================================================
echo  Starting resident service (first connect takes ~20 s,
echo  up to ~65 s after an overnight power-off)
echo ============================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\spectro_daemon.py"
set "RC=%ERRORLEVEL%"
echo.
echo  Service exited (code %RC%)
echo   - "already running" means it is fine: just open the GUI
echo   - log: daemon_YYYYMMDD.log (in the log folder; kept 180 days)
echo.
pause
exit /b %RC%
"""

STOP_SERVICE_BAT = r"""@echo off
rem ============================================================
rem  Stop the resident service (drops HV to zero, releases lock)
rem  ASCII only.
rem ============================================================
cd /d "%~dp0."
echo.
echo  Stopping the resident service...
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\sp_daemon_stop.py"
echo.
echo  Press any key to close.
pause >nul
"""

UNINSTALL_BAT = r"""@echo off
rem ============================================================
rem  UNINSTALL - SpectroConsole
rem
rem  This is "green" software: no registry entries, no Windows
rem  service, no Start Menu shortcut, nothing written outside
rem  this folder.  So "uninstalling" really means
rem    (1) stop the resident service  -> release the instruments,
rem        drop the PMT high voltage to zero,
rem    (2) save the small config/baseline files,
rem    (3) delete this folder.
rem
rem  THIS SCRIPT NEVER DELETES ANYTHING.  It stops the service,
rem  copies every *.json / *.csv that sits in the package root to
rem  a folder NEXT TO this one, then opens the folder for you.
rem  Measured data (spectrum_*.csv, timescan_*.csv ...) lives in a
rem  SUBFOLDER and is left alone - move it out yourself if needed.
rem
rem  ASCII only + CRLF.  No  if...(...)else(...)  blocks
rem  (a literal like "(x86)" closes the block early - see CHECK_ENV).
rem ============================================================
chcp 437 >nul
setlocal
pushd "%~dp0."
set "PKG=%CD%"
popd
set "KEEP=%PKG%\..\SpectroConsole_keep"

echo ============================================================
echo  SpectroConsole - uninstall
echo ============================================================
echo.
echo  Package folder:
echo    %PKG%
echo.

echo [1/3] Stopping the resident service
echo       (releases the instruments, drops the PMT HV to zero)
if exist "%PKG%\py32\python.exe" goto stop_service
echo       py32\python.exe not found - skipped.
goto after_stop
:stop_service
"%PKG%\py32\python.exe" -u "%PKG%\py32\sp_daemon_stop.py"
:after_stop
echo.

echo [2/3] Copying the small files worth keeping:
echo       *.json  *.csv  in the package root
echo       (optics settings + dark-background baselines)
echo       to:  %KEEP%
if not exist "%KEEP%" mkdir "%KEEP%"
copy /y "%PKG%\*.json" "%KEEP%\" >nul 2>nul
copy /y "%PKG%\*.csv" "%KEEP%\" >nul 2>nul
dir /b "%KEEP%" 2>nul
echo.

echo [3/3] What to do next
echo.
echo   a) Measured data and logs sit in SUBFOLDERS of the package.
echo      They are listed below - move out anything you still need:
echo.
dir /b /ad "%PKG%"
echo.
echo   b) Delete the whole package folder when you are done.
echo      Nothing else has to be cleaned up.
echo.
echo   KEEP INSTALLED (they are NOT part of this program):
echo     - NI-488.2            (SR430 over GPIB)
echo     - FTDI USB driver     (monochromator over USB)
echo     - 64-bit Python      (only remove it if you installed it yourself)
echo.
echo  Press any key to open the package folder...
pause >nul
start "" explorer "%PKG%"
exit /b 0
"""

SELFTEST_BAT = r"""@echo off
rem ============================================================
rem  One-click self test. NO instrument needed - everything runs
rem  against a fake instrument. Safe to run any time.
rem  ASCII only.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING=utf-8"

call "%~dp0_find_python.bat"
if errorlevel 1 (
  echo [FAIL] No 64-bit Python found. Run FIND_PYTHON.bat first.
  pause
  exit /b 1
)

set "FAIL=0"

echo ============================================================
echo  Self test (offline - no instrument touched)
echo ============================================================
echo.

echo [1/6] GUI style (no hardcoded fonts / colors)
"%PY%" "%~dp0tools\check_gui_style.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [2/6] GUI smoke test (builds the real UI headless)
"%PY%" "%~dp0tools\gui_smoke_test.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [3/6] Log levels and colors
"%PY%" "%~dp0tools\log_verify.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [4/6] Curve text geometry (tick / label overlap)
"%PY%" "%~dp0tools\check_curve_text.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [5/6] Backend dry run (all cases, fake instrument)
"%~dp0py32\python.exe" -u "%~dp0tools\scan_dry_run.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [6/6] Package integrity (files vs build manifest)
"%~dp0py32\python.exe" -u "%~dp0tools\check_dist_drift.py"
if errorlevel 1 set "FAIL=1"

echo.
echo ============================================================
if "%FAIL%"=="0" (
  echo  [OK] ALL PASSED - this package is good to use
) else (
  echo  [FAIL] at least one check failed - read the output above
)
echo ============================================================
echo.
pause
exit /b %FAIL%
"""

CHECK_ENV_BAT = r"""@echo off
rem ============================================================
rem  Environment pre-check for a NEW machine (e.g. the Win8.1
rem  industrial PC). Read only - changes nothing.
rem  Every failed item prints WHAT to install.
rem
rem  ASCII only + CRLF.
rem  Do NOT use   if ... ( ... ) else ( ... )   blocks here:
rem  a literal like "(x86)" inside them closes the block early and
rem  cmd fails with  ". was unexpected at this time."
rem  Use goto labels instead - that is why this file looks like this.
rem ============================================================
chcp 437 >nul
setlocal
cd /d "%~dp0."
set "PKG=%CD%"
set "PKG_PATH=%CD%"
set "PKG_DRIVE=%~d0"
set "WOW=%WINDIR%\SysWOW64"
set "SYS=%WINDIR%\System32"

echo ============================================================
echo  Environment pre-check
echo ============================================================
echo.

echo [1] Windows version / time / time zone
ver
echo     Date/time: see the line below (local clock)
powershell -NoProfile -Command "Write-Host ('    ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))" 2>nul
powershell -NoProfile -Command "Write-Host ('    Time zone: ' + (Get-TimeZone).DisplayName)" 2>nul
echo     (A wrong clock makes every data-file timestamp wrong.)
echo.

echo [2] 32-bit Universal CRT  - required by the bundled py32 Python
if exist "%WINDIR%\SysWOW64\api-ms-win-crt-runtime-l1-1-0.dll" goto ucrt_ok
echo     [MISSING] Install "Visual C++ Redistributable 2015-2022 x86"
echo               or Windows update KB2999226 - Universal C Runtime.
echo               Without it py32\python.exe cannot start at all.
goto ucrt_end
:ucrt_ok
echo     [OK]      api-ms-win-crt-runtime-l1-1-0.dll present
:ucrt_end
echo.

echo [3] Bundled 32-bit Python - real launch test
"%~dp0py32\python.exe" -c "import sys;print('    [OK]      Python',sys.version.split()[0])" 2>nul
if errorlevel 1 echo     [FAIL]    py32\python.exe did not start - see item [2].
echo.

echo [4] 64-bit runtime for the GUI
if exist "%~dp0runtime64\python.exe" goto rt64
echo     (no runtime64\ in this package - checking the system Python)
call "%~dp0_find_python.bat"
if errorlevel 1 goto py64_missing
"%PY%" -c "import sys,tkinter;print('    [OK]      Python',sys.version.split()[0],'tk',tkinter.TkVersion)" 2>nul
if errorlevel 1 echo     [FAIL]    that Python has no tkinter - reinstall with "tcl/tk and IDLE"
goto py64_end
:py64_missing
echo     [MISSING] No 64-bit Python found and no runtime64\ folder.
echo               EXPECTED for this health-check package - do NOT install
echo               anything yet. The final package will carry runtime64\.
echo               (If you need the GUI here before then, install Python
echo               3.12 64-bit - the official 8.1 line - FULL installer,
echo               tick "tcl/tk and IDLE".)
:py64_end
goto rt64_end
:rt64
"%~dp0runtime64\python.exe" -c "import sys,tkinter;print('    [OK]      bundled Python',sys.version.split()[0],'tk',tkinter.TkVersion)" 2>nul
if errorlevel 1 echo     [FAIL]    runtime64\python.exe or its tkinter is broken.
if not exist "%~dp0runtime64\tcl\tcl8.6" echo     [WARN]    runtime64\tcl\tcl8.6 missing - Tk window will fail.
:rt64_end
echo.

echo [5] NI-488.2 GPIB driver  - required for the SR430
if exist "%WINDIR%\SysWOW64\gpib-32.dll" goto gpib_ok
echo     [MISSING] Install NI-488.2. The SR430 sits at GPIB0::8.
echo               If NI software is already installed, do NOT reinstall
echo               blindly - check MAX first.
goto gpib_end
:gpib_ok
echo     [OK]      %WINDIR%\SysWOW64\gpib-32.dll present
:gpib_end
echo.

echo [6] FTDI USB driver  - required for the monochromator
if exist "%WOW%\ftd2xx.dll" goto ftdi_ok
echo     [MISSING] %WOW%\ftd2xx.dll
echo               Install the FTDI CDM driver (USB Serial Converter).
echo               Without it the monochromator cannot connect.
goto ftdi_end
:ftdi_ok
echo     [OK]      ftd2xx.dll present
:ftdi_end
echo     (Device Manager should show "USB Serial Converter" with no warning mark.)
echo.

echo [7] Instrument SDK inside the package
if exist "%~dp0dll\ShamrockCIF.dll" goto dll1_ok
echo     [MISSING] dll\ShamrockCIF.dll - the package is incomplete
goto dll2
:dll1_ok
echo     [OK]      dll\ShamrockCIF.dll
:dll2
if exist "%~dp0dll\atshamrock.dll" goto dll2_ok
echo     [MISSING] dll\atshamrock.dll - the package is incomplete
goto dll_end
:dll2_ok
echo     [OK]      dll\atshamrock.dll
:dll_end
echo.

echo [8] Screen resolution  - the GUI designs for 1366x768
rem Try PowerShell first - wmic was removed in Windows 11 24H2+.
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; $b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; '    Screen: ' + $b.Width + ' x ' + $b.Height" 2>nul
if errorlevel 1 wmic path Win32_VideoController get CurrentHorizontalResolution,CurrentVerticalResolution 2>nul
powershell -NoProfile -Command "$v=(Get-ItemProperty 'HKCU:\Control Panel\Desktop' -Name LogPixels -ErrorAction SilentlyContinue).LogPixels; if($v){'    LogPixels: ' + $v + '  (96=100%%, 120=125%%)'} else {'    LogPixels: 96 (100%%) or not set'}" 2>nul
echo     If nothing appeared above, just check Display settings manually.
echo     Keep 100%% scaling: at 125%% the layout can clip.
echo.

echo [9] Package folder is writable
echo     (data, logs, lock files and settings all live in this folder)
set "PROBE=%PKG%\_check_write.tmp"
> "%PROBE%" echo probe
if exist "%PROBE%" goto write_ok
echo     [FAIL]    cannot create a file in this folder.
echo               The daemon will NOT start and scans will fail.
echo               Move the package to a short writable path, e.g.
echo                 D:\SpectroConsole
echo               or ask the administrator to grant Modify on this folder.
goto write_end
:write_ok
del /q "%PROBE%" >nul 2>&1
echo     [OK]      create/delete a file in the package folder
:write_end
echo.

echo [10] Free disk space and package path length
powershell -NoProfile -Command "$n=$env:PKG_DRIVE.TrimEnd(':'); $d=Get-PSDrive -Name $n -ErrorAction SilentlyContinue; if($d){Write-Host ('    Free on ' + $env:PKG_DRIVE + ' ' + [math]::Round($d.Free/1GB,1) + ' GB (keep at least 2 GB)')}" 2>nul
powershell -NoProfile -Command "Write-Host ('    Package path: ' + $env:PKG_PATH)" 2>nul
powershell -NoProfile -Command "Write-Host ('    Path length : ' + $env:PKG_PATH.Length + ' characters (keep the TOTAL under 200)')" 2>nul
echo     Windows 8.1 has NO long-path support. A deep folder plus the long
echo     data file names can exceed 260 characters and fail WITHOUT a clear
echo     error. Prefer a short path such as D:\SpectroConsole.
echo.

echo [11] Visual C++ 2010 SP1 x86 runtime  - required by the vendor DLLs
if exist "%WOW%\msvcr100.dll" goto msvcr_ok
echo     [MISSING] MSVCR100.dll - ShamrockCIF.dll cannot load without it.
echo               Install "Microsoft Visual C++ 2010 SP1 Redistributable (x86)"
echo               (vcredist_x86.exe). The 2015-2022 package does NOT include it.
goto msvcr_end
:msvcr_ok
echo     [OK]      msvcr100.dll
:msvcr_end
if exist "%WOW%\msvcp100.dll" goto msvcp_ok
echo     [MISSING] MSVCP100.dll (same VC++ 2010 SP1 x86 package as above).
goto msvcp_end
:msvcp_ok
echo     [OK]      msvcp100.dll
:msvcp_end
echo.

echo [12] Instrument DLL stack - real load test (no device is opened)
if exist "%~dp0dll\ShamrockCIF.dll" goto dll_present
echo     [MISSING] dll\ShamrockCIF.dll - the package is incomplete
goto dll_end2
:dll_present
"%~dp0py32\python.exe" -c "import ctypes,os;d=os.path.abspath('dll');h=os.add_dll_directory(d);ctypes.WinDLL(os.path.join(d,'ShamrockCIF.dll'));print('    [OK]      ShamrockCIF.dll + dependent DLLs loaded')" 2>nul
if errorlevel 1 echo     [FAIL]    ShamrockCIF.dll could not load - check items [2],[6],[11]
:dll_end2
echo.

echo [13] 64-bit Universal CRT  - needed by runtime64\ (the GUI)
if exist "%SYS%\api-ms-win-crt-runtime-l1-1-0.dll" goto ucrt64_ok
echo     [MISSING] Install "Visual C++ Redistributable 2015-2022 x64".
goto ucrt64_end
:ucrt64_ok
echo     [OK]      api-ms-win-crt-runtime-l1-1-0.dll (x64)
:ucrt64_end
echo.

echo ============================================================
if exist "%~dp0runtime64\python.exe" goto summary_ready
echo  NOTE: item [4] is expected to be MISSING in this package
echo        (it has no runtime64\ yet). Every OTHER item must be OK.
:summary_ready
echo  Fix every [MISSING]/[FAIL] above, then run SELFTEST.bat
echo ============================================================
echo.
pause
"""

README = u"""# 光谱仪控制台 SpectroConsole

一套 Python 写的光谱仪控制台，控制 **Andor Shamrock SR-500i 单色仪 + Stanford SR430 光子计数器 + PMT 高压**，
用来采 OES 光谱（波长扫描）和看光强随时间的漂移（单波长时间扫描）。

**目标机免装 Python**：包内自带 32 位后端（`py32\\`）与 64 位界面运行时（`runtime64\\`）。

---

## 第一次用：五步

### 0. 先跑一次 `CHECK_ENV.bat`（只读；除了建删一个探针文件，不改任何东西）

它会逐项告诉你这台机器缺什么、该装什么。**所有项都 [OK] 才继续。**

### 1. 检查依赖（Python 本体不用装：包内自带 `py32` + `runtime64`）

| 依赖 | 为什么 | 怎么装 |
|---|---|---|
| **64 位运行时** | 图形界面跑在它上面 | **包内 `runtime64\\` 已自带**（Python 3.13 + Tcl/Tk），无需安装；只有它被删掉/损坏时，才装 64 位 Python **full installer** 并勾 "tcl/tk and IDLE" |
| **VC++ 2015-2022 运行库 (x86)** | 包里那个 32 位 Python 靠 Universal CRT 起来，Win8.1 **不自带** | `VC_redist.x86.exe`；或 Windows 更新 KB2999226 |
| **VC++ 2010 SP1 运行库 (x86)** | 厂商 DLL（`ShamrockCIF.dll` / `atshamrock.dll`）依赖 `MSVCR100/MSVCP100`，**2015-2022 包不包含它** | 微软官网下 `vcredist_x86.exe`（2010 SP1） |
| **NI-488.2 驱动** | SR430 通过 GPIB 通信，需要它提供 `gpib-32.dll` | 联系仪器管理员，或用 NI 官方安装包（**已装过就别重复装**） |
| **FTDI 驱动** | 单色仪通过 USB（FTDI 芯片）通信，要提供 `ftd2xx.dll` | Windows 通常自动装；不通再手动装 |

> 🖥 **Windows 8.1 工控机专属说明（重要）**
> - **2026-11-05 在一台 8.1 工控机上实测：py32 的 Python 3.13.1 能正常启动，
>   厂商 DLL 也能加载**；本包的 `runtime64\\` 是 3.13.x 64 位补丁版。
>   因此这台机器**不需要再装任何 Python**。
> - 官方口径仍不一致：Python 3.13 文档写"支持 8.1"，而 **3.14 文档写"需要 8.1 请装 3.12"**；
>   8.1 已于 2023-01 结束延长支持。**不要装 3.14+**；换机器时以 `CHECK_ENV.bat` 的实测为准。
> - 包里的 32 位 Python 依赖 **Universal CRT**（Win8.1 不自带），`VC_redist.x86.exe` 一装就好；
>   64 位运行时还需要 `VC_redist.x64.exe`。
> - 厂商 DLL 还需要 **VC++ 2010 SP1 x86** —— 这是最容易漏的一项，
>   漏了的表现是 `ShamrockCIF.dll` 加载失败，而不是提示"缺运行库"。
> - 硬件本身完全够：i5-4210U / 8 GB / 核显 对 tkinter 界面绰绰有余，
>   界面还专门按 **1366×768** 做了窗口自适应；建议显示缩放保持 **100%**。
> - **没有 D 盘时用 `C:\\SpectroConsole`**（短路径、可写）；安装后要让操作员账号
>   对该文件夹有 **Modify** 权限，否则数据/日志/锁文件写不进去。

### 2. （可跳过）双击 `FIND_PYTHON.bat`

**仅当 `runtime64\\` 被删掉或损坏时**才需要：它会找一个系统 64 位 Python，
把路径记进 `runtime_python.txt`。包内自带 `runtime64\\` 时，这一步直接跳过。

### 3. 双击 `SELFTEST.bat`

六项自检应该**全绿**（不需要连仪器）。全绿之后就可以用了。

### 4. 首次使用前：各测一次暗本底基线

暗本底（遮光时的计数）是**随波长变的**，所以程序不带现成基线。要扣本底就先自己测：

| 场景 | 测什么 | 存在哪 |
|---|---|---|
| 要扫波长（谱图） | 「暗本底扫描基线」——遮光扫整段 | `暗本底扫描基线.csv` |
| 只固定一个波长（时间扫描） | 「暗本底基线」——该波长遮光测 30 点 | `暗本底基线.json` |

这两个文件就放在程序根目录（和本 README 同级）。
**没测也不会报错**——程序会明确提示"没有基线，本次不扣背景"，
不会偷偷按 0 处理（这点有自检用例守着）。

---

## 这个包是哪份源码编出来的

包内 `BUILD_INFO.txt` 写着**版本号 + git 提交 + 构建时间**，
`MANIFEST.sha256` 是包内每个源码文件的 SHA256。

随时可以核对，防止"包里的其实是旧代码"：

```
py32\\python.exe tools\\check_dist_drift.py
```

在开发机上跑，它比「包 vs 当前源码」；在包内跑，它比「包内文件 vs 自己的清单」。
任何不一致都会明确告诉你"这个包不要交付"。

> 为什么要有这个：2026-09-29 打的包，到 10-07 还在被当成最新版 —— 期间代码改了 13 处，
> 而包里那份**还在显示早已判定错误的狭缝 µm 换算**。当时没有任何凭据能发现它。

---

## 日常使用

| 想干什么 | 双击 |
|---|---|
| **看使用手册** | `文档\光谱仪使用手册.html`（图内嵌，浏览器打开就能看，**Ctrl+P 可直接打印成 PDF**） |
| **开机采谱（最常用）** | `START_GUI.bat` |
| 界面起不来，想看报错 | `START_GUI_DEBUG.bat` |
| 菜单式命令行（脚本/无人值守） | `START_CONSOLE.bat` |
| 让仪器一直连着 | `START_SERVICE.bat`（**窗口别关**） |
| 收工（高压归零、释放仪器） | `STOP_SERVICE.bat` |
| 换机器 / 改代码后体检 | `SELFTEST.bat` |
| 不再用这台机器了（卸载） | `UNINSTALL.bat`（见下节） |

> 💡 **搬机器 / 重装系统之前，先做这一件事**：
> 「维护与说明」→「维护」→ **「导出配置…」**，把光学条件与两份暗本底基线
> 打包成一个文件带走。到新机器上点「导入配置…」即可恢复 ——
> 否则暗本底要重新遮光测一遍（扫基线十几分钟）。
>
> 💡 **想看每条谱线在 1024 个时间切片上的形状**（老程序那种"波长 × 时间"矩阵）：
> 「波长扫描」页勾上 **「存全 bin（3D）」**。默认关闭，勾上后文件约大两个量级。

---

## 数据落在哪

`现场验证_SR430快照\\`

| 文件 | 内容 |
|---|---|
| `spectrum_*.csv` | 波长扫描谱 |
| `spectrum_*_bins.csv` | **1024 个时间切片的全 bin 矩阵**（勾了「存全 bin」才有） |
| `timescan_*.csv` | 单波长时间序列 |
| `monitor_*.csv` | 光路监测 |
| `wlcal_*.csv` / `darkbase_*.csv` | 波长标定 / 暗本底 |
| `darkscan_*.csv` | 逐波长暗本底归档 |
| `discscan_*.csv` | 鉴别器阈值扫描 |

每个 CSV **头部都带完整元数据**（当时的波长、狭缝、光栅、高压、门宽、累加次数…），
单看文件就能追溯当时怎么设的。

> 诊断日志（谁在什么时候连过仪器、报了什么错、跑了什么命令）在 **`日志\\`** 目录，
> 按天分文件、**保留 180 天**，与上面的**测量数据分开**存放 ——
> 想清空间时不必担心误删数据。

> `_bins.csv` 的头部额外写明时间轴口径：`bin#k 的时刻 = k × T_BIN`（并给出本次档位的
> T_BIN 实值）。⚠️ 模式 B（内部触发）没有绝对零点 —— 可比较相对时间，
> **不能据此下寿命结论**。

> 暗本底基线（`暗本底基线.json` / `暗本底扫描基线.csv`）落在**程序根目录**，
> 不在数据目录里；「导出配置…」会连它们一起打包。

---

## 目录结构

```
SpectroConsole\\
  START_GUI.bat  SELFTEST.bat  ...   启动器（含 STOP_SERVICE.bat / UNINSTALL.bat）
  README.md                         本文件
  BUILD_INFO.txt  MANIFEST.sha256   构建凭据（版本 / 提交 / 源码校验和）
  暗本底基线.json  暗本底扫描基线.csv  首次使用前自测的暗本底基线
  sp_gui.py sp_style.py sp_optics.py sp_config.py sp_log.py  界面 + 配置打包 + 统一日志
  py32\\                               后端 + 自带的 32 位 Python 解释器
  runtime64\\                          64 位界面运行时（Python 3.13 + Tcl/Tk，自包含）
  dll\\                                ShamrockCIF.dll + atshamrock.dll
  tools\\                              自检 6 件套 + 出图 + 静默异常审计
  文档\\                               使用手册（.md + **.html**）+ 图示\\ + 程序说明 
                                      + LICENSE + THIRD_PARTY_NOTICES.md + CHANGELOG.md
  现场验证_SR430快照\\                  数据输出（程序自动建）
  日志\\                               诊断日志（程序自动建，保留 180 天）
```

> 📖 **手册有两份**：`文档\\光谱仪使用手册.html` 是给人看的 —— 6 张彩色 SVG 图**内嵌**在文件里，
> 双击用浏览器打开就行，**Ctrl+P 能打印成 PDF** 贴在仪器旁；
> `.md` 那份是可编辑的源，图引用 `图示\\*.svg`。

---

## 卸载 / 换机器

这套程序是**绿色软件**：不写注册表、不装 Windows 服务、不建开始菜单快捷方式、
不往本目录之外放任何文件。所以"卸载"就是**把整个文件夹删掉**。

换机器或彻底不用了，双击 **`UNINSTALL.bat`**，它按顺序做三件事（**它自己不删任何东西**）：

1. **停掉常驻服务** —— 释放仪器、把 PMT 高压归零（**不先做这步就直接删文件夹，
   仪器可能被锁住，界面上什么也连不上**）。
2. **备份根目录下的 `*.json` / `*.csv`** —— 也就是「光学条件」与两份暗本底基线，
   复制到**同级目录**的 `SpectroConsole_keep\\`。重装时把这两个文件拷回去即可，
   免得重新遮光测十几分钟。
3. **列出包里的子目录**（测量数据、日志在其中）并打开文件夹，你自己决定删不删。

> ⚠️ **删之前请确认**：`现场验证_SR430快照\\` 里的 `spectrum_*.csv` / `timescan_*.csv`
> 是你的**测量结果**，`UNINSTALL.bat` **不会**替你搬走；`日志\\` 是诊断日志（可以不管）。
>
> ✅ **不用卸的**：NI-488.2、FTDI 驱动、64 位 Python（若你装过）—— 它们是系统级的，
> 不是这个程序装的，留着不影响，别的软件可能也要用。
>
> 🔁 **更新到新版本**（而不是卸载）的正确顺序见包内 `文档\\CHANGELOG.md` 与开发仓库的
> `docs\\contract\\版本更新与回滚流程.md`：**先导出配置 → 停服务 → 旧目录改名留档 →
> 放新包 → `CHECK_ENV.bat` → `SELFTEST.bat` → 导入配置 → 空跑一次**。

---

## 出问题先看这三处

1. **`文档\\光谱仪使用手册.html`** —— 第一部分 §九是故障速查（浏览器打开，有目录）
2. **`文档\\程序说明.md`** —— 第十节列了已知限制
3. **`日志\\fatal_*.log`** —— 界面点开就崩时，报错写在这儿（程序启动时会告诉你文件名）

> 还有两处日志：`日志\\daemon_*.log`（后端）与 `日志\\gui_*.log`（界面），
> 都在 `日志\\` 目录、按天分文件、保留 180 天。想看清空策略见上面「数据落在哪」。

## 三条安全红线（贴墙上）

1. **PMT 永不被强光直射** —— 正常经单色仪测量绝对安全；只有"打开暗箱裸照"或"狭缝开到毫米级怼着光源"才危险。
2. **AUX1 与 AUX2 绝不能互换** —— AUX1 是触发线，AUX2 是 PMT 高压控制线，**接反会烧 PMT**。
3. **单色仪断电后必查出口摆镜** —— 会回落位置 0，必须回到位置 1（→PMT），否则永远没计数。
"""


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _git(*args):
    """读 git 信息；任何失败都返回空串（没装 git / 不是仓库时不该挡住打包）。"""
    try:
        out = subprocess.check_output(['git'] + list(args), cwd=BASE,
                                      stderr=subprocess.STDOUT)
        return out.decode('utf-8', 'replace').strip()
    except Exception:
        return ''


def _read_version():
    p = os.path.join(BASE, 'VERSION')
    if not os.path.isfile(p):
        return 'dev'
    with io.open(p, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                return line
    return 'dev'


# ============================ 64 位界面运行时 ============================
# 2026-11-05 工控机体检：py32 3.13.1 能启动，但目标机没有任何 64 位 Python。
# 让现场另装 Python 会多一步管理员操作，且 3.13/3.12 在 8.1 上的官方口径不一致。
# 这里直接带一个自包含的 64 位运行时：python.exe + DLLs + 标准库 zip + tcl/tk，
# 布局与 py32 一致（python313._pth + python313.zip），启动器优先用它。
RUNTIME64_ROOT = ('python.exe', 'pythonw.exe', 'python313.dll', 'python3.dll',
                  'vcruntime140.dll', 'vcruntime140_1.dll')
RUNTIME64_SKIP = {'site-packages', 'test', 'idlelib', 'lib2to3',
                  'ensurepip', 'venv', 'turtledemo', '__pycache__'}

# ---- 解释器可选组件：实测**从未被加载**的，不再进包（★ 2026-11-30）----
# 依据：打桩启动 App + 6 个阶段全部切一遍后 dump sys.modules，下列模块
#   一个都没出现（`ssl` / `sqlite3` / `xml` / `decimal` / `unittest` / `email` /
#   `urllib` / `asyncio` 全部缺席）。
# 效果：发布包 53 MB → 约 47 MB（两套解释器各裁一份）。
# ⚠ **libcrypto-3.dll 必须保留**：hashlib 走 OpenSSL 实现（`_hashlib` 已加载，
#   sp_paths 用它算文件指纹）。删了会回退到内置 `_sha256`，功能不变但大文件
#   指纹明显变慢 —— 属于"看不出坏、但会变慢"的那类，不要动。
# 复验方法：任何一次真机跑完，`py32\python.exe -c "import sys;print(sorted(sys.modules))"`
#   里若出现下面任一项，说明有隐藏路径用到了，把它从清单里删掉。
RUNTIME_SKIP = frozenset((
    '_ssl.pyd', 'libssl-3.dll',            # 不联网：只有 ssl 模块需要它
    '_sqlite3.pyd', 'sqlite3.dll',         # 不用数据库
    '_decimal.pyd',                        # 用 float，不用 Decimal
    '_testcapi.pyd', '_testlimitedcapi.pyd', '_testinternalcapi.pyd',
    '_testsinglephase.pyd', '_ctypes_test.pyd',
    'xxlimited.pyd', 'xxlimited_35.pyd',
))
# ⚠ **pyexpat.pyd / _elementtree.pyd 不能裁**（2026-11-30 实测抓到）：
#   曲线导出会生成 SVG，用的是 `xml.etree.ElementTree` → 底层要 expat。
#   第一次裁剪时按"启动 + 切 6 个阶段"的 sys.modules 判定它没被加载，
#   结果**包内冒烟**报 `ImportError('No module named expat')` —— 导出路径
#   只有真的点一次导出才走得到。
#   ⇒ 判"能不能裁"不能只看启动时加载了什么，必须以**包内**跑一遍冒烟为准。


def _runtime64_src():
    """找 64 位 Python 3.13（必须带 tkinter）的安装目录。"""
    cands = []
    env = os.environ.get('SPECTRO_RUNTIME64')
    if env:
        cands.append(env)
    la = os.environ.get('LOCALAPPDATA') or ''
    pf = os.environ.get('ProgramFiles') or ''
    if la:
        cands.append(os.path.join(la, 'Programs', 'Python', 'Python313'))
    if pf:
        cands.append(os.path.join(pf, 'Python313'))
    for c in cands:
        if (os.path.isfile(os.path.join(c, 'python.exe'))
                and os.path.isdir(os.path.join(c, 'Lib', 'tkinter'))
                and os.path.isfile(os.path.join(c, 'DLLs', '_tkinter.pyd'))):
            return os.path.abspath(c)
    raise SystemExit(
        '[FAIL] 找不到 64 位 Python 3.13（带 tkinter）。\n'
        '  设 SPECTRO_RUNTIME64 指向安装目录，或安装 python.org 3.13 x64 完整版。')


def _run_python(exe, code):
    out = subprocess.check_output([exe, '-c', code], stderr=subprocess.STDOUT)
    return out.decode('utf-8', 'replace').strip()


def build_runtime64():
    """把 64 位 Python 3.13 组装成 runtime64\\（自包含、可随包搬移）。"""
    src = _runtime64_src()
    dst = os.path.join(DIST, 'runtime64')
    os.makedirs(dst)

    for name in RUNTIME64_ROOT:
        p = os.path.join(src, name)
        if os.path.isfile(p):
            shutil.copy2(p, os.path.join(dst, name))

    ndll = 0
    dllsrc = os.path.join(src, 'DLLs')
    nskip = 0
    for name in sorted(os.listdir(dllsrc)):
        p = os.path.join(dllsrc, name)
        if os.path.isfile(p):
            if name in RUNTIME_SKIP:
                print('  - runtime64\\%s  （实测未加载，不进包）' % name)
                nskip += 1
                continue
            shutil.copy2(p, os.path.join(dst, name))
            ndll += 1
    if nskip:
        print('    （裁掉 %d 个可选组件）' % nskip)

    lib = os.path.join(src, 'Lib')
    nzip = 0
    with zipfile.ZipFile(os.path.join(dst, 'python313.zip'), 'w',
                         zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(lib):
            dirs[:] = [d for d in dirs if d not in RUNTIME64_SKIP]
            for fn in files:
                if fn.endswith(('.pyc', '.pyo')):
                    continue
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, lib).replace(os.sep, '/')
                z.write(p, rel)
                nzip += 1

    shutil.copytree(os.path.join(src, 'tcl'), os.path.join(dst, 'tcl'))

    with io.open(os.path.join(dst, 'python313._pth'), 'w',
                 encoding='ascii', newline='\r\n') as f:
        f.write('python313.zip\n.\n#import site\n')

    ver = _run_python(os.path.join(src, 'python.exe'),
                      'import sys;print(sys.version.split()[0])')
    with io.open(os.path.join(dst, 'VERSION.txt'), 'w',
                 encoding='utf-8', newline='\r\n') as f:
        f.write(u'runtime64 = Python %s (64-bit, with tkinter)\n' % ver)

    # 组装完立刻用包内这份解释器验证：能 import tkinter 才算数。
    try:
        tkv = _run_python(os.path.join(dst, 'python.exe'),
                          'import tkinter;print(tkinter.TkVersion)')
    except subprocess.CalledProcessError as e:
        raise SystemExit('[FAIL] runtime64 组装后无法 import tkinter：\n%s'
                         % e.output.decode('utf-8', 'replace'))
    total = sum(os.path.getsize(os.path.join(r, f))
                for r, _, fs in os.walk(dst) for f in fs)
    print('  + runtime64\\  (Python %s / Tk %s, %d DLL/pyd, %d stdlib files, %.1f MB)'
          % (ver, tkv, ndll, nzip, total / 1048576.0))
    return ver


def write_build_info():
    """把「这个包是哪份源码编出来的」钉进包里。

    为什么要有这一步
    ----------------
    2026-09-29～10-07 发布包与开发版漂移了 8 天（少 13 个方法，而且还在
    显示早已判定错误的"小格数×10 µm"换算），对外发的是错的物理量，
    却因为没有任何凭据比对而无人察觉。没有凭据，漂移就是隐形的。
    这里写下版本号 + git 提交 + 每个源码文件的 SHA256；
    tools/check_dist_drift.py 用同一份清单反查"包里的是不是当前源码"。
    """
    ver = _read_version()
    commit = _git('rev-parse', 'HEAD') or '(无 git 记录)'
    short = commit[:10] if len(commit) >= 10 else commit
    dirty = _git('status', '--porcelain')
    # 只统计「已跟踪文件被改动」——未跟踪 ?? 不进包，和这份快照无关，
    # 把它们算进来会让警告在无关残留上响，变成假警报。
    # ★ 2026-11-12：`.workbuddy/` 是会话记忆/日志（不进包、常被并行会话追加），
    #   算进来会让"干净"声明长期变假警报 —— 只统计真正会进包的路径。
    dirty_n = len([x for x in dirty.splitlines()
                   if x.strip() and not x.startswith('??')
                   and '.workbuddy/' not in x]) if dirty else 0
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    rt_line = u'（未包含）'
    p_rt = os.path.join(DIST, 'runtime64', 'VERSION.txt')
    if os.path.isfile(p_rt):
        with io.open(p_rt, encoding='utf-8') as f:
            rt_line = f.readline().strip() or rt_line

    # 清单：包内每个 .py 的 sha256（相对包根，正斜杠，便于跨平台比对）
    entries = []
    for root, dirs, files in os.walk(DIST):
        for fn in sorted(files):
            if not fn.endswith('.py'):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, DIST).replace('\\', '/')
            entries.append((rel, _sha256(full)))
    entries.sort()

    # ★ 2026-10-24（P1）：二进制清单。源码清单只管 .py —— 而 py32\ 下的
    #   python.exe / *.pyd / *.dll 与 dll\ 下的厂商 DLL 是**整包拷贝**进来的，
    #   以前被替换也照样报"一致"。这里把可执行/可加载文件的 SHA256 也钉住，
    #   check_dist_drift 会逐条复核（这类文件没有开发版对照，只查"包内是否被换过"）。
    BIN_EXT = ('.exe', '.dll', '.pyd', '.zip')
    bin_entries = []
    for root, dirs, files in os.walk(DIST):
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() not in BIN_EXT:
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, DIST).replace('\\', '/')
            bin_entries.append((rel, _sha256(full)))
    bin_entries.sort()

    body = [
        u'HiPIMS 光谱采集系统 —— 构建凭据',
        u'=' * 46,
        u'版本号    : %s' % ver,
        u'64 位运行 : %s' % rt_line,
        u'构建时间  : %s' % now,
        u'git 提交  : %s' % short,
        u'构建时工作区未提交改动: %d 个文件%s'
        % (dirty_n, u'（★ 本包含未提交改动，源码快照与提交 %s 不一致）'
           % short if dirty_n else u'（干净，与提交一致）'),
        u'',
        u'这个文件是自动生成的，不要手改。',
        u'核对方法：在项目根目录跑  tools\\check_dist_drift.py',
        u'它会把包里每个源码文件的 SHA256 与开发版逐一比对，',
        u'列出多出来的、少了的、内容不一致的，并给出结论。',
        u'',
        u'源码清单（SHA256）见同目录 MANIFEST.sha256，共 %d 个 .py' % len(entries),
        u'二进制清单（SHA256）见同目录 BINARY_MANIFEST.sha256，'
        u'共 %d 个 .exe/.dll/.pyd/.zip' % len(bin_entries),
    ]
    with io.open(os.path.join(DIST, 'BUILD_INFO.txt'), 'w',
                 encoding='utf-8', newline='\r\n') as f:
        f.write(u'\n'.join(body) + u'\n')

    with io.open(os.path.join(DIST, 'MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='\r\n') as f:
        for rel, dig in entries:
            f.write(u'%s  %s\n' % (dig, rel))

    with io.open(os.path.join(DIST, 'BINARY_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='\r\n') as f:
        for rel, dig in bin_entries:
            f.write(u'%s  %s\n' % (dig, rel))

    # ★ 2026-12-14（第二轮审查 P0-06）：**资产清单**。
    #   前两份清单只管 .py 与 .exe/.dll/.pyd/.zip —— VERSION、启动脚本、字体
    #   谁都不管，改了不报。而 VERSION 被改会直接影响"这份包到底是哪个版本"，
    #   .bat 被改会直接影响启动参数。这里按**白名单**钉住这几类：
    #   范围刻意收窄（不含 runtime64 的 tcl/tk 库，那是解释器整包拷贝）。
    import glob as _glob
    asset_rels = []
    for _pat in ASSET_PATTERNS:
        for _p in _glob.glob(os.path.join(DIST, _pat)):
            if os.path.isfile(_p):
                asset_rels.append(os.path.relpath(_p, DIST).replace('\\', '/'))
    asset_entries = sorted((rel, _sha256(os.path.join(DIST, rel)))
                           for rel in set(asset_rels))
    with io.open(os.path.join(DIST, 'ASSET_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='\r\n') as f:
        for rel, dig in asset_entries:
            f.write(u'%s  %s\n' % (dig, rel))

    print('  + BUILD_INFO.txt  版本 %s / 提交 %s / 源码 %d 个 / 二进制 %d 个'
          % (ver, short, len(entries), len(bin_entries)))
    print('  + MANIFEST.sha256')
    print('  + BINARY_MANIFEST.sha256')
    print('  + ASSET_MANIFEST.sha256（%d 个 VERSION/启动脚本/字体）'
          % len(asset_entries))
    return ver, short, len(entries)


# ============================ 清单完整性守卫 ============================
# 为什么要有它
# ------------
# 老守卫是单向的：只检查"清单里声明的文件在不在包里"（main 里那个 missing 检查）。
# 它抓不到**反向**的漏 —— 新写了一个模块、被 sp_worker / sp_gui import，
# 却忘了加进 ROOT_PY / PY32_PY / TOOLS_PY。后果是发布包里**静静地少一个文件**，
# 而 check_dist_drift 也发现不了（它比的是"包内文件 vs 包内清单"，
# 缺的文件压根不在清单里）。要等现场 import 失败才暴露。
# 这里补上反向：从清单文件出发做 import 闭包，闭包里的项目内模块必须都在清单上。
# 2026-10-09 建立。tools/scan_dry_run.py 用例 36 复用同一实现。

def _project_dirs():
    """项目内模块可能落在这三处（与包的布局一致）。"""
    return [BASE, os.path.join(BASE, 'py32'), os.path.join(BASE, 'tools')]


def _locate(mod):
    """模块名 → 项目内源文件绝对路径；找不到（标准库 / 第三方）返回 None。"""
    for d in _project_dirs():
        p = os.path.join(d, mod + '.py')
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def _imports(path):
    """一个 .py 里**模块级** import 的顶层模块名（相对 import 不参与）。

    ★ 2026-10-20：只扫 `tree.body`，不再 `ast.walk` 全树。
      原因：`check_dist_drift.py` 在函数体内 `from build_dist import ROOT_PY`
      （可选的构建期依赖，本来就不该进发布包）。ast.walk 会把它也扫出来，
      于是守卫要求把 build_dist 加进拷贝清单 —— 那是**误报**，而且会把
      构建脚本塞进发布包。
      语义上也该这样：函数内 / try 里的 import 是"可选依赖"，
      缺了不会让模块 import 失败，不该强制进包。
    """
    with io.open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=path)
    mods = set()

    def _walk(nodes):
        """递归走**语句块**，但不进函数/类体。

        ★ 2026-12-16（P1-24）：旧实现只看 `tree.body` 这一层，模块级
          `try: import sp_xxx` / `if TYPE_CHECKING: import ...` 会被漏掉 ——
          那些 import 是**必需**的，漏拷同样在现场炸。函数/类里的 import
          仍不扫：那是可选依赖（典型：check_dist_drift 函数里的 build_dist）。
        """
        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    mods.add(a.name.split('.')[0])
                continue
            if isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    mods.add(node.module.split('.')[0])
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                continue
            for attr in ('body', 'orelse', 'finalbody'):
                _child = getattr(node, attr, None)
                if isinstance(_child, list):
                    _walk(_child)
            for _handler in getattr(node, 'handlers', []) or []:
                _walk(getattr(_handler, 'body', []) or [])

    _walk(tree.body)
    return mods


def _closure(entries):
    """入口文件集合 → 项目内模块闭包（绝对路径集合），递归跟随项目内 import。"""
    seen, stack = set(), [os.path.abspath(p) for p in entries]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for mod in _imports(cur):
            p = _locate(mod)
            if p and p not in seen:
                stack.append(p)
    return seen


def manifest_paths():
    """三份清单 → {绝对路径: 清单名}（单一口径，守卫与打包共用）。"""
    d = {}
    for name in ROOT_PY:
        d[os.path.abspath(os.path.join(BASE, name))] = 'ROOT_PY'
    for name in PY32_PY:
        d[os.path.abspath(os.path.join(BASE, 'py32', name))] = 'PY32_PY'
    for name in TOOLS_PY:
        d[os.path.abspath(os.path.join(BASE, 'tools', name))] = 'TOOLS_PY'
    return d


def check_manifest():
    """发布包清单完整性 → (ok, [消息])。

    ① 三份清单声明的文件必须真实存在；
    ② 清单文件的 import 闭包里的项目内模块，必须都在清单里（防反向漏拷）。
    """
    msgs = []
    declared = manifest_paths()
    decl_norm = {os.path.normcase(p) for p in declared}

    for p, tag in sorted(declared.items()):
        if not os.path.isfile(p):
            msgs.append('%s 声明了不存在的文件：%s'
                        % (tag, os.path.relpath(p, BASE)))

    entries = [os.path.join(BASE, n) for n in ROOT_PY] \
        + [os.path.join(BASE, 'py32', n) for n in PY32_PY] \
        + [os.path.join(BASE, 'tools', n) for n in TOOLS_PY]
    entries = [p for p in entries if os.path.isfile(p)]
    for p in sorted(_closure(entries)):
        if os.path.normcase(p) not in decl_norm:
            msgs.append('被 import 的项目内模块没有进拷贝清单（打包会漏掉它）：%s'
                        % os.path.relpath(p, BASE))
    return (not msgs), msgs


def main(argv=None):
    # ★ 2026-10-20：加 --check-only，让清单守卫能进 SELFTEST。
    #   以前它只藏在 main() 开头 ⇒ "漏拷模块"这种事只能等下次打包才暴露，
    #   而打包是要连 发布包 一起删掉重建的重动作，不会天天跑。
    ap = argparse.ArgumentParser(description='打包 / 只跑清单守卫')
    ap.add_argument('--check-only', action='store_true',
                    help='只跑拷贝清单守卫，不打包（供 SELFTEST 调用）')
    # ★ 2026-12-06：CI 在公开仓库构建时用。Andor DLL 许可禁止再分发，
    #   公开下载的包不能含 dll\；调用方自行从 Shamrock SDK 取两个 DLL 放进去。
    #   本参数只跳过 DLL 拷贝并在 dll\ 写说明，其余内容与完整包一致。
    ap.add_argument('--no-dll', action='store_true',
                    help='不拷 Andor DLL，生成可在公开渠道分发的"无 DLL 版"')
    args = ap.parse_args(argv)

    # 打包前先跑清单守卫：漏拷一旦进了包，check_dist_drift 也查不出来
    ok, msgs = check_manifest()
    if not ok:
        print('[FAIL] 拷贝清单不完整，拒绝打包：')
        for m in msgs:
            print('   - %s' % m)
        raise SystemExit(1)
    if args.check_only:
        print('[OK] 拷贝清单完整：三份清单 + import 闭包都齐')
        return 0

    # ★ 2026-12-15（第二轮审查 C 阶段）：staging 构建 —— 先建到同级
    #   .staging 目录，全部成功后再替换旧包。原来先 rmtree 旧包再往里写：
    #   中途任何异常（缺文件 / 清单不符 / 磁盘满）都会留下半个包，旧的也没了。
    #   失败时清掉 staging，旧包一个字节不动。
    global DIST
    _final = DIST
    _stage = _final + '.staging'
    _old = _final + '.old'
    if os.path.isdir(_stage):
        shutil.rmtree(_stage)
    os.makedirs(_stage)
    DIST = _stage
    try:
        rc = _build(args)
    except BaseException:
        DIST = _final
        shutil.rmtree(_stage, ignore_errors=True)
        raise
    # 成功：旧包 → .old，新包 → 正式位置，再删 .old
    # ★ 2026-12-16（P1-22）：第二步失败时旧包必须**自动回滚归位**，
    #   不能把现场留在"正式路径没有包"的状态——那比构建失败本身更糟。
    _old_moved = False
    try:
        if os.path.isdir(_old):
            shutil.rmtree(_old)
        if os.path.isdir(_final):
            os.replace(_final, _old)
            _old_moved = True
        os.replace(_stage, _final)
    except OSError as e:
        DIST = _final
        if _old_moved and not os.path.exists(_final):
            try:
                os.replace(_old, _final)
                _old_moved = False
            except OSError as e2:
                raise SystemExit(
                    '[FAIL] 新包替换失败（%s），且旧包回滚也失败（%s）：'
                    '旧包在 %s，新包在 %s —— 需人工恢复'
                    % (e, e2, _old, _stage))
        raise SystemExit('[FAIL] 新包已建好但替换旧包失败（%s）；'
                         '旧包已恢复原位，新包仍在 %s' % (e, _stage))
    DIST = _final
    shutil.rmtree(_old, ignore_errors=True)
    print('  ✓ 新包已就位（旧包在构建期间未动）')
    return rc


def _build(args):
    """往当前 DIST（main 已指向 staging 目录）建包。返回 0。"""
    # ---------- 1) 64 位侧 ----------
    for name in ROOT_PY:
        src = os.path.join(BASE, name)
        if not os.path.isfile(src):
            raise SystemExit('[FAIL] 缺文件：%s' % src)
        shutil.copy2(src, os.path.join(DIST, name))
        print('  + %s' % name)

    # ★ 2026-11-11：VERSION 必须进包。`sp_paths.version_text()` 读的是**根目录
    #   的 `VERSION`**（首行），而这里原来只写了 `runtime64/VERSION.txt`（解释器
    #   版本说明，两回事）。开发机上有 VERSION 所以本地一切正常，**只有装到现场
    #   才会显示 `ver=?`、数据头 `ver=?`** —— 正是"本地测不到、部署才暴露"那一类。
    _vsrc = os.path.join(BASE, 'VERSION')
    if not os.path.isfile(_vsrc):
        raise SystemExit('[FAIL] 缺 VERSION（数据头与界面版本号都要读它）：%s' % _vsrc)
    shutil.copy2(_vsrc, os.path.join(DIST, 'VERSION'))
    print('  + VERSION  (%s)' % _read_version())

    # ★ 2026-11-30：界面图标字体（Lucide 子集，13 个字形 / 约 5 KB）。
    #   漏拷的后果和少一个 .py **不一样**：sp_icons 会静默降级成纯文字 ——
    #   界面照常能用、不报错、不红字，只是阶段列没了图标。正因为"看不出坏"，
    #   更得写进构建清单，而不是靠人记得拷。
    _icon = os.path.join(BASE, 'assets', 'icons', 'lucide-subset.ttf')
    if not os.path.isfile(_icon):
        raise SystemExit('[FAIL] 缺图标字体：%s' % _icon)
    os.makedirs(os.path.join(DIST, 'assets', 'icons'), exist_ok=True)
    shutil.copy2(_icon, os.path.join(DIST, 'assets', 'icons', 'lucide-subset.ttf'))
    print('  + assets\\icons\\lucide-subset.ttf  (%d B)' % os.path.getsize(_icon))

    # ---------- 2) 32 位侧 ----------
    d32 = os.path.join(DIST, 'py32')
    os.makedirs(d32)
    n_py = 0
    n_bin = 0
    for name in sorted(os.listdir(os.path.join(BASE, 'py32'))):
        src = os.path.join(BASE, 'py32', name)
        if not os.path.isfile(src):
            continue                                   # 跳过 __pycache__ 等目录
        if _skip(name):
            print('  - py32\\%s  （开发残留，不进包）' % name)
            continue
        if name in RUNTIME_SKIP:
            print('  - py32\\%s  （实测未加载，不进包）' % name)
            continue
        if name.endswith('.py'):
            if name in PY32_PY:
                shutil.copy2(src, os.path.join(d32, name))
                n_py += 1
        elif py32_nonpy_ok(name):
            shutil.copy2(src, os.path.join(d32, name))
            n_bin += 1
        else:
            print('  - py32\\%s  （非白名单文件，不进包）' % name)
    print('  + py32\\  (%d 个运行时 .py + %d 个解释器文件)' % (n_py, n_bin))
    missing = [x for x in PY32_PY if not os.path.isfile(os.path.join(d32, x))]
    if missing:
        raise SystemExit('[FAIL] py32 缺运行时脚本：%s' % missing)

    # ---------- 2b) 64 位界面运行时 ----------
    build_runtime64()

    # ---------- 3) DLL ----------
    ddll = os.path.join(DIST, 'dll')
    os.makedirs(ddll)
    if args.no_dll:
        # 公开版：Andor 许可禁止再分发，这里只放说明，不放二进制。
        # 现场补齐后 CHECK_ENV.bat 的 [MISSING] 会自动变成 [OK]。
        with io.open(os.path.join(ddll, 'README.txt'), 'w',
                     encoding='utf-8', newline='\r\n') as f:
            f.write(u'本包**不含** Andor 厂商 DLL，这是刻意的。\r\n'
                    u'\r\n'
                    u'原因：ShamrockCIF.dll / atshamrock.dll 的许可只允许随\r\n'
                    u'配套仪器（SR-500i）使用，禁止再分发。公开渠道下载的包\r\n'
                    u'因此不能携带它们。\r\n'
                    u'\r\n'
                    u'补齐办法（二选一）：\r\n'
                    u'  1. 从随机附带的 Shamrock SDK 里找到这两个文件，\r\n'
                    u'     拷到本目录（与 CHECK_ENV.bat 同级）；\r\n'
                    u'  2. 从同一课题组的完整发布包里拷贝 dll\\ 整个目录过来。\r\n'
                    u'\r\n'
                    u'补齐前：界面与干跑自检可用，但连不上单色仪（CHECK_ENV.bat\r\n'
                    u'会报 dll\\ShamrockCIF.dll [MISSING]）。\r\n')
        print('  + dll\\README.txt  （--no-dll：不含厂商 DLL）')
    else:
        for name in DLL_NAMES:
            src = os.path.join(DLL_SRC, name)
            if not os.path.isfile(src):
                raise SystemExit('[FAIL] 缺 DLL：%s' % src)
            shutil.copy2(src, os.path.join(ddll, name))
            print('  + dll\\%s' % name)

    # ---------- 4) tools ----------
    os.makedirs(os.path.join(DIST, 'tools'), exist_ok=True)
    for name in TOOLS_PY:
        src = os.path.join(BASE, 'tools', name)
        if not os.path.isfile(src):
            raise SystemExit('[FAIL] 缺工具脚本：%s' % src)
        shutil.copy2(src, os.path.join(DIST, 'tools', name))
    print('  + tools\\  (%d 个)' % len(TOOLS_PY))

    # ---------- 5) 文档 ----------
    os.makedirs(os.path.join(DIST, '文档'), exist_ok=True)
    for name in DOCS:
        src = os.path.join(BASE, name)
        if not os.path.isfile(src):
            raise SystemExit('[FAIL] 缺文档：%s' % src)
        shutil.copy2(src, os.path.join(DIST, '文档', name))
    print('  + 文档\\  (%d 个)' % len(DOCS))

    # ---------- 5b) 图示（md 里的 ![](图示/x.svg) 引用的是它）----------
    fig_src = os.path.join(BASE, '图示')
    if not os.path.isdir(fig_src):
        raise SystemExit('[FAIL] 缺 图示\\ —— 先跑 _tmp_merge\\assemble.py')
    os.makedirs(os.path.join(DIST, '文档', '图示'), exist_ok=True)
    n_fig = 0
    for name in sorted(os.listdir(fig_src)):
        if name.endswith('.svg'):
            shutil.copy2(os.path.join(fig_src, name),
                         os.path.join(DIST, '文档', '图示', name))
            n_fig += 1
    print('  + 文档\\图示\\  (%d 张)' % n_fig)

    # ---------- 6) 数据目录 ----------
    snap = os.path.join(DIST, '现场验证_SR430快照')
    os.makedirs(snap, exist_ok=True)
    with io.open(os.path.join(snap, '_说明.txt'), 'w', encoding='utf-8') as f:
        f.write(u'所有测量数据落在这一层：\n'
                u'  spectrum_*.csv   波长扫描谱\n'
                u'  timescan_*.csv   单波长时间序列\n'
                u'  monitor_*.csv    光路监测\n'
                u'  wlcal_*.csv      波长标定\n'
                u'  darkbase_*.csv   暗本底\n'
                u'  darkscan_*.csv   逐波长暗本底归档\n'
                u'  discscan_*.csv   鉴别器阈值扫描\n'
                u'程序会自动建这个目录；这里的 _说明.txt 只是为了方便拷包时目录不丢。\n')
    print('  + 现场验证_SR430快照\\')

    # 诊断日志目录（sp_log.py 会按需自动建；这里预建一个，拷包时目录不会丢）
    logd = os.path.join(DIST, '日志')
    os.makedirs(logd, exist_ok=True)
    with io.open(os.path.join(logd, '_说明.txt'), 'w', encoding='utf-8') as f:
        f.write(u'诊断日志落在这一层：sp_log.py 自动写，按天分文件，保留 180 天。\n'
                u'与上一层的测量数据分开存放，清空间时不必担心误删数据。\n')
    print('  + 日志\\')

    # ---------- 7) .bat ----------
    w('_find_python.bat', FIND_PY_HOOK)
    w('FIND_PYTHON.bat', FIND_PY_BAT)
    w('CHECK_ENV.bat', CHECK_ENV_BAT)
    w('START_GUI.bat', START_GUI_BAT)
    w('START_GUI_DEBUG.bat', START_GUI_DEBUG_BAT)
    w('START_CONSOLE.bat', START_CONSOLE_BAT)
    w('START_SERVICE.bat', START_SERVICE_BAT)
    w('STOP_SERVICE.bat', STOP_SERVICE_BAT)
    w('UNINSTALL.bat', UNINSTALL_BAT)
    w('SELFTEST.bat', SELFTEST_BAT)
    for b in WRITTEN:
        print('  + %s' % b)

    # ---------- 8) README（UTF-8，可以含中文）----------
    with io.open(os.path.join(DIST, 'README.md'), 'w', encoding='utf-8') as f:
        f.write(README)
    print('  + README.md')

    # ---------- 8b) 构建凭据（版本号 / git 提交 / 源码 SHA256 清单）----------
    ver, short, n_src = write_build_info()

    # ---------- 8c) 反向守卫：包内 VERSION 必须存在且首行等于构建版本 ----------
    _vdst = os.path.join(DIST, 'VERSION')
    if not os.path.isfile(_vdst):
        raise SystemExit('[FAIL] 包里缺 VERSION —— 现场会显示 ver=?')
    with io.open(_vdst, encoding='utf-8') as f:
        _vline = f.readline().strip()
    if _vline != ver:
        raise SystemExit('[FAIL] 包内 VERSION 首行 %r ≠ 构建版本 %r' % (_vline, ver))
    print('  ✓ VERSION 校验通过：%s' % _vline)

    # ---------- 9) 体积 ----------
    total = 0
    nfile = 0
    for root, dirs, files in os.walk(DIST):
        for fn in files:
            total += os.path.getsize(os.path.join(root, fn))
            nfile += 1
    print('\n完成：%s' % DIST)
    print('  版本 %s（git %s）  %d 个文件，%.1f MB'
          % (ver, short, nfile, total / 1048576.0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
