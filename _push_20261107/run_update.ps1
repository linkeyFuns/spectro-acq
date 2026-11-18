# Spectro update pull script (ASCII only, PowerShell 4.0 safe).
# Industrial PC side: download -> verify -> extract -> install -> POST report.
# Does NOT touch instruments, does NOT start services or the GUI.
#
# Reliability notes (Win8.1):
#  - .NET 4.5 ZipFile extraction of the boot py32 proved unreliable, so we
#    extract with the ALREADY-INSTALLED py32 (known good) whenever present.
#  - The helper runs from a separate Temp boot py32, so renaming/moving the
#    old install dir and the pkg dir never touches a running interpreter.
# EAP=Continue so native-command stderr redirected with 2> is captured to file
# instead of being turned into a terminating error on its first line. .NET
# method calls and explicit `throw` still terminate and land in catch.
$ErrorActionPreference = 'Continue'
$base = 'http://192.168.1.10:8000'
$root = Join-Path $env:TEMP '_spectro_update'
$report = Join-Path $root 'report.txt'
$extErr = Join-Path $root 'extract_err.txt'
$bootErr = Join-Path $root 'boot_err.txt'
$helpErr = Join-Path $root 'helper_err.txt'

function Post-Text($path) {
    $wc = New-Object Net.WebClient
    $wc.Proxy = $null
    [void]$wc.UploadData("$base/upload", 'POST', [IO.File]::ReadAllBytes($path))
}
function Tail-File($path) {
    if (Test-Path $path) { return (Get-Content $path -Raw -ErrorAction SilentlyContinue) }
    return ''
}
function Extract-Zip($py, $zip, $dest, $errFile) {
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force -ErrorAction Stop }
    & $py -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" $zip $dest 2> $errFile
    if ($LASTEXITCODE -ne 0) { throw "extract failed rc=$LASTEXITCODE ($zip) :: $(Tail-File $errFile)" }
}

try {
    New-Item -ItemType Directory -Force -Path $root | Out-Null
    $wc = New-Object Net.WebClient
    $wc.Proxy = $null
    foreach ($f in @('update.zip', 'update.zip.sha256', 'update_helper.py', 'boot.zip')) {
        Write-Host "downloading $f ..."
        $wc.DownloadFile("$base/$f", (Join-Path $root $f))
    }
    $want = ((Get-Content (Join-Path $root 'update.zip.sha256') -Raw -ErrorAction Stop).Trim() -split '\s+')[0].ToLower()
    $got = (Get-FileHash (Join-Path $root 'update.zip') -Algorithm SHA256 -ErrorAction Stop).Hash.ToLower()
    if ($want -ne $got) { throw "SHA256 mismatch: got $got want $want" }
    Write-Host "sha256 ok: $got"

    $zipUpd = Join-Path $root 'update.zip'
    $zipBoot = Join-Path $root 'boot.zip'
    $pkg = Join-Path $root 'pkg'
    $boot = Join-Path $root 'boot'
    $oldPy = 'C:\SpectroConsole\py32\python.exe'

    # 1) pick a reliable extractor
    $exPy = $null
    if (Test-Path $oldPy) {
        & $oldPy -c "import zipfile; print('zipfile ok')" 2> $extErr
        if ($LASTEXITCODE -eq 0) { $exPy = $oldPy; Write-Host 'extractor: installed py32' }
    }
    if (-not $exPy) {
        Write-Host 'extractor: .NET boot fallback (fresh machine)'
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        if (Test-Path $boot) { Remove-Item $boot -Recurse -Force -ErrorAction Stop }
        [IO.Compression.ZipFile]::ExtractToDirectory($zipBoot, $boot)
        $exPy = Join-Path $boot 'py32\python.exe'
        & $exPy -c "import zipfile; print('zipfile ok')" 2> $bootErr
        if ($LASTEXITCODE -ne 0) { throw "boot python unusable :: $(Tail-File $bootErr)" }
    }

    # 2) extract the full package
    Extract-Zip $exPy $zipUpd $pkg $extErr
    Write-Host 'update.zip extracted'

    # 3) stable runner py32 in Temp (never moved/renamed by the helper)
    $runPy = $null
    if ($exPy -eq $oldPy) {
        Extract-Zip $oldPy $zipBoot $boot $bootErr
        $cand = Join-Path $boot 'py32\python.exe'
        if (Test-Path $cand) { $runPy = $cand }
    } else {
        $runPy = $exPy
    }
    if (-not $runPy) { $runPy = Join-Path $pkg 'py32\python.exe' }
    Write-Host "helper runner: $runPy"

    # 4) install + verify + report
    & $runPy (Join-Path $root 'update_helper.py') --pkg $pkg --report $report --expect-version '1.22.0-rc1' --expect-git '6a7988a' 2> $helpErr
    $rc = $LASTEXITCODE
    if (-not (Test-Path $report)) { throw "helper produced no report (rc=$rc) :: $(Tail-File $helpErr)" }
    Post-Text $report
    Write-Host "DONE rc=$rc report=$report"
    if ($rc -ne 0) { exit 1 }
} catch {
    $msg = 'UPDATE SCRIPT ERROR: ' + $_.Exception.Message
    $msg += "`n--- extract stderr ---`n$(Tail-File $extErr)"
    $msg += "`n--- boot stderr ---`n$(Tail-File $bootErr)"
    $msg += "`n--- helper stderr ---`n$(Tail-File $helpErr)"
    try {
        New-Item -ItemType Directory -Force -Path $root | Out-Null
        [IO.File]::WriteAllText($report, $msg, [Text.Encoding]::UTF8)
        Post-Text $report
    } catch {}
    Write-Host $msg
    exit 1
}
