# deploy.ps1 -- run once on the industrial PC (account G104), pasted into PowerShell.
#
# What it does:
#   download -> extract -> rename old folder to a backup (never delete) -> put new
#   package in place -> migrate baselines/config -> run self-tests -> upload results.
#
# Safety:
#   - Stopping the resident service is MANUAL (see step 0). If the lock file is
#     still there, this script refuses to continue.
#   - The old folder is RENAMED, never deleted. Field data stays in the backup.
#
# NOTE: intentionally ASCII-only. A .ps1 with Chinese text that goes through
# DownloadString gets decoded as GBK and breaks the parser (seen 2026-11-12).
# All self-test output is written to FILES, not piped through the console:
# CHECK_ENV runs on code page 437 and SELFTEST on 65001, so any console-side
# decoding of those bytes turns into a screen full of garbage.

$base = 'http://192.168.1.10:8000'
$tmp  = Join-Path $env:TEMP 'spectro_deploy'
$py32 = 'C:\SpectroConsole\py32\python.exe'
$zip  = Join-Path $tmp 'final.zip'
$new  = Join-Path $tmp 'SpectroConsole_new'
$old  = 'C:\SpectroConsole'
$logEnv  = Join-Path $tmp 'check_env.log'
$logSelf = Join-Path $tmp 'selftest.log'

Write-Host ''
Write-Host '============================================================'
Write-Host ' SpectroConsole upgrade'
Write-Host '============================================================'

# 0) The old folder must exist - this is an upgrade, not a first install.
if (-not (Test-Path $py32)) {
    Write-Host "[FAIL] $py32 not found."
    Write-Host '       This script only upgrades an existing install.'
    return
}

# 1) HV safety confirmation. With Local (front-panel) HV control, stopping the
#    service does NOT remove the real high voltage - a human must look at the meter.
$ans = Read-Host 'HV on the front panel is OFF / was not applied this time? (type Y to continue)'
if ($ans -ne 'Y') { Write-Host 'Cancelled. Nothing was changed.'; return }

# 2) The resident service must be stopped already (lock file gone).
$lock = Join-Path $old '.spectro_lock.json'
if (Test-Path $lock) {
    Write-Host "[STOP] Lock file still present: $lock"
    Write-Host '       The resident service is RUNNING. Double-click STOP_SERVICE.bat'
    Write-Host '       in C:\SpectroConsole first, then run this script again.'
    return
}

# 3) Download
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
Write-Host '[1/6] Downloading final.zip ...'
try {
    $wc = New-Object Net.WebClient; $wc.Proxy = $null
    $wc.DownloadFile("$base/final.zip", $zip)
} catch {
    Write-Host "[FAIL] download failed: $_"
    return
}
Write-Host ('      size {0} MB' -f [math]::Round((Get-Item $zip).Length/1e6,1))

# 4) Extract with the bundled py32 zipfile (avoids the .NET Chinese-filename bug)
Write-Host '[2/6] Extracting ...'
if (Test-Path $new) { Remove-Item $new -Recurse -Force }
& $py32 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" $zip $new
if (-not (Test-Path (Join-Path $new 'sp_gui.py'))) {
    Write-Host '[FAIL] sp_gui.py missing after extract - package is broken.'
    return
}

# 5) Rename the old folder to a backup (keeps the old version in the name)
$stamp  = Get-Date -Format 'yyyyMMdd_HHmm'
$oldVer = 'unknown'
$vf = Join-Path $old 'VERSION'
if (Test-Path $vf) { $oldVer = (Get-Content $vf -TotalCount 1).Trim() }
$bak = "C:\SpectroConsole_bak_$($oldVer)_$stamp"
if (Test-Path $old) {
    Write-Host "[3/6] Old folder -> $bak"
    try { Move-Item $old $bak } catch { Write-Host "[FAIL] rename failed: $_"; return }
}

# 6) Put the new package in place
Write-Host '[4/6] Installing new package ...'
try { Move-Item $new $old } catch { Write-Host "[FAIL] install failed: $_"; return }

# 7) Migrate baselines / config from the backup (measured data - losing it means re-measuring)
$baselines = @('光学条件.json', '波长标定.json', '暗本底扫描基线.csv', '暗本底基线.json', 'gui_prefs.json')
foreach ($b in $baselines) {
    $src = Join-Path $bak $b; $dst = Join-Path $old $b
    if ((Test-Path $src) -and -not (Test-Path $dst)) {
        Copy-Item $src $dst
        Write-Host "      migrated: $b"
    }
}
# Self-check: if the Chinese file names above ever get decoded wrong, nothing is
# migrated and no error is raised - so print how many are actually present.
$found = 0
foreach ($b in $baselines) { if (Test-Path (Join-Path $old $b)) { $found++ } }
Write-Host ('      baselines/config in new package: {0}/{1}' -f $found, $baselines.Count)
if ($found -eq 0) {
    Write-Host '      [WARN] none found - check the backup folder manually:'
    Write-Host "             $bak"
}

# 8) Self-tests -> files. Never pipe child output through PowerShell: the child
#    code pages differ (437 / 65001) and PS would decode those bytes as GBK.
Write-Host '[5/6] CHECK_ENV ...'
& cmd /c "pushd `"$old`" && CHECK_ENV.bat < nul > `"$logEnv`" 2>&1"
Write-Host '[5/6] SELFTEST  ...'
& cmd /c "pushd `"$old`" && SELFTEST.bat < nul > `"$logSelf`" 2>&1"

$selfTxt = ''
if (Test-Path $logSelf) {
    try { $selfTxt = [IO.File]::ReadAllText($logSelf, [Text.Encoding]::UTF8) } catch { $selfTxt = '' }
}
if ($selfTxt -match 'ALL PASSED')      { $verdict = 'PASS' }
elseif ($selfTxt -match '\[FAIL\]')    { $verdict = 'FAIL' }
else                                  { $verdict = 'UNKNOWN (log incomplete)' }
Write-Host ''
Write-Host "      SELFTEST verdict : $verdict"
Write-Host "      check_env log    : $logEnv"
Write-Host "      selftest log     : $logSelf"
Write-Host '      (open them in Notepad if you need the details)'

$newVer = 'unknown'
$nvf = Join-Path $old 'VERSION'
if (Test-Path $nvf) { $newVer = (Get-Content $nvf -TotalCount 1).Trim() }

# 9) Upload the verdict + both logs to the dev machine (failure does not affect the install)
Write-Host '[6/6] Uploading results ...'
try {
    $body = "DEPLOY $verdict $newVer @ $stamp`nold=$bak`n`n--- CHECK_ENV ---`n"
    if (Test-Path $logEnv)  { $body += [IO.File]::ReadAllText($logEnv,  [Text.Encoding]::UTF8) }
    $body += "`n--- SELFTEST ---`n" + $selfTxt
    $up = New-Object Net.WebClient; $up.Proxy = $null
    $up.Headers.Add('X-Deploy-Name', 'deploy_result.txt')
    $up.UploadString("$base/upload", $body) | Out-Null
    Write-Host '      done.'
} catch {
    Write-Host "      upload failed (install is still fine): $_"
}

Write-Host ''
Write-Host '============================================================'
Write-Host " Done. Installed $newVer. Backup of the old version: $bak"
Write-Host ' Rollback: stop the service, then rename that backup back to'
Write-Host '           C:\SpectroConsole'
Write-Host ' Next    : double-click START_GUI.bat for a short dry run'
Write-Host '           (connect + read status only, no long scan).'
Write-Host '============================================================'
