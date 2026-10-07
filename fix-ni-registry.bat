@echo off
title Fix NI Registry Paths
echo ============================================================
echo  NI registry path migration
echo  Old: C:\Users\15418\OneDrive\Desktop\ (CJK folder name)
echo  New: C:\National Instruments
echo ============================================================
echo.
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo [ERROR] Not running as Administrator.
  echo         Right-click this file and choose 'Run as administrator'.
  pause
  exit /b 1
)
echo [OK] Running as Administrator. Applying 170 changes...
echo.
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Assistants" /v "Path" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\DSC Shared" /v "icuDir" /t REG_SZ /d "C:\National Instruments\Shared\icu" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v "NIDIR" /t REG_SZ /d "C:\National Instruments\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v "NISHAREDDIR" /t REG_SZ /d "C:\National Instruments\Shared\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v "NIERRORSDIR" /t REG_SZ /d "C:\National Instruments\Shared\Errors\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v "NILEGALROOTDIR" /t REG_SZ /d "C:\National Instruments\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MDF" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MDF\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MDF\EULAs" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MDF\EULAs\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MDF\Manifests" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MDF\Manifests\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MIF\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\AutoPlaySuppress" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MIF\AutoPlaySuppress\NIAutoPlaySuppress.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\CodeSignAPI" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MIF\CodeSignAPI\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\MetaSuite" /v "SetupExePath" /t REG_SZ /d "C:\National Instruments\Shared\MIF\MetaSuite\setup.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\MetaSuite" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MIF\MetaSuite\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\MetaUninstaller" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\NIUninstaller\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\MetaUninstaller\NIARPFixup" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\NIUninstaller\InstallValidator.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\MIF\MetaUninstaller\NIARPFixup" /v "RunCommand" /t REG_SZ /d "C:\National Instruments\Shared\NIUninstaller\InstallValidator.exe -s" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache" /v "NIProductCacheDir" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{075CA8A9-25A1-4EA7-885C-8A92AED7DB3A}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 Run-Time Engine (Updated) [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{075CA8A9-25A1-4EA7-885C-8A92AED7DB3A}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{1478F207-677B-443B-B305-E924A6289F1B}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Run-Time Engine 2010 SP1 [10.1.114.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{1478F207-677B-443B-B305-E924A6289F1B}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{231D0E11-0313-49FD-95CE-1D0264C7F1F5}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\Math Kernel Libraries [1.0.10.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{231D0E11-0313-49FD-95CE-1D0264C7F1F5}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{292382C0-61F7-458A-9008-55F272A4DD9C}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI_Logos_5.3.0 [5.3.223.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{292382C0-61F7-458A-9008-55F272A4DD9C}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2ADC660A-77C9-4A6C-9D4B-5E48A27BCA10}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\HelpAsst [1.0.11]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2ADC660A-77C9-4A6C-9D4B-5E48A27BCA10}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2B1D39F8-477A-4B40-B062-F5E0C4D42B9B}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 Low-Level Driver [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2B1D39F8-477A-4B40-B062-F5E0C4D42B9B}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2BC9B2CE-D569-4ADC-A8A0-170F2FD57139}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2010 Real-Time NBFifo [10.0.214.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2BC9B2CE-D569-4ADC-A8A0-170F2FD57139}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2CB15350-C073-4A5B-A706-59E1F69DE11C}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Xalan Delay Load Software [1.10.72.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{2CB15350-C073-4A5B-A706-59E1F69DE11C}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{3174B721-5400-4259-900D-C804356B0010}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Run-Time Engine 2009 SP1 [9.1.5]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{3174B721-5400-4259-900D-C804356B0010}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Run-Time Engine 2009 SP1 [9.1.5]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{3B25189D-6D51-4834-9143-B2CFE5AE52E6}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Web Interface Framework 11.5 [2.0.288.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{3B25189D-6D51-4834-9143-B2CFE5AE52E6}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{41F6CA61-82CB-4615-9A97-252C5D58FA4B}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 Run-Time Engine [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{41F6CA61-82CB-4615-9A97-252C5D58FA4B}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{451F962A-92A1-407C-AFA0-A29C0349A76F}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\MDF Support [3.0.408]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{451F962A-92A1-407C-AFA0-A29C0349A76F}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{4655A04E-ACAA-4B97-ABB9-48246BF9642E}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Error Reporting 2011 SP1 [11.0.191.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{4655A04E-ACAA-4B97-ABB9-48246BF9642E}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{52252F5C-58CD-48ED-8C88-9AAD6FE887B4}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Trace Engine [11.0.213.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{52252F5C-58CD-48ED-8C88-9AAD6FE887B4}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{555B2ADE-B3CB-4C95-A789-8A7C03A004B7}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2011 Deployment Framework [11.0.64.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{555B2ADE-B3CB-4C95-A789-8A7C03A004B7}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{58BB37E3-AAC0-413C-9031-7F7AE0509B6D}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Curl 11.5 [1.1.290.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{58BB37E3-AAC0-413C-9031-7F7AE0509B6D}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{5C0BBD9F-2D3F-4093-AD7B-3F7377E0EDCA}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Real-Time NBFifo [9.0.1]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{5C0BBD9F-2D3F-4093-AD7B-3F7377E0EDCA}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Real-Time NBFifo [9.0.1]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{5F123C21-A5E2-4CFB-A6A7-034C9087099F}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Logos XT Support [5.3.222.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{5F123C21-A5E2-4CFB-A6A7-034C9087099F}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{63FE9993-4420-47E9-B321-E6C6FA2F0997}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI DataSocket 4.9.1 [4.9.230.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{63FE9993-4420-47E9-B321-E6C6FA2F0997}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{6597AEF5-DA68-4A96-A5DF-20FB61C1F6CC}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Web Application Server 11.5 [2.0.286.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{6597AEF5-DA68-4A96-A5DF-20FB61C1F6CC}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{712723FB-BF99-4406-8F91-A2DB766AB2C9}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI VC2008MSMs [9.0.301]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{712723FB-BF99-4406-8F91-A2DB766AB2C9}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7888F38C-E534-473D-B029-562173EEA2C8}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI-Mesa [11.0.11.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7888F38C-E534-473D-B029-562173EEA2C8}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7C6869BF-6CBE-4CB0-8869-2743B419343C}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2011 Real-Time NBFifo [11.0.250.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7C6869BF-6CBE-4CB0-8869-2743B419343C}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7FB07065-F547-448A-A1C3-1F2EF5EB834F}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 Network Variable Library [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{7FB07065-F547-448A-A1C3-1F2EF5EB834F}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{8063690D-9E7F-4879-87F8-CD140194C62A}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW Run-Time Engine 2011 SP1 [11.0.442.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{8063690D-9E7F-4879-87F8-CD140194C62A}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{94AEBDCC-159F-4CBB-ABDE-B16483D2CF6C}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 Analysis Library [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{94AEBDCC-159F-4CBB-ABDE-B16483D2CF6C}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{9A87DA58-1C1C-4305-BD69-231886F03191}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI MetaUninstaller [3.0.408]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{9A87DA58-1C1C-4305-BD69-231886F03191}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{9FD901EF-E9E0-42AD-B957-C691E020DD6A}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Authentication 2011 SP1 [2.0.296.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{9FD901EF-E9E0-42AD-B957-C691E020DD6A}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{A06A7065-FCA1-4D3C-BE65-2837ACCB135D}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabWindows_CVI 2010 TDM Streaming Library [10.0.1434]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{A06A7065-FCA1-4D3C-BE65-2837ACCB135D}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{A363C314-2242-4BBE-9ADE-B427AF646EFF}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI mDNS Responder [1.60.49155]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{A363C314-2242-4BBE-9ADE-B427AF646EFF}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AB55A100-AAC9-43EA-845E-2DCDC0D4D2B8}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\Math Kernel Libraries [1.0.25.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AB55A100-AAC9-43EA-845E-2DCDC0D4D2B8}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AB972FD3-1B17-4592-9C47-4C732A018B48}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI System Web Server 11.5 [11.0.288.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AB972FD3-1B17-4592-9C47-4C732A018B48}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{ABD79E99-F9E3-413B-8D18-11070754355F}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\Math Kernel Libraries [9.0.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{ABD79E99-F9E3-413B-8D18-11070754355F}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\Math Kernel Libraries [9.0.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AE8AAF21-4EE9-4A47-9A1F-3975113C4DD4}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2011 SP1 Run-Time Engine Non-English Support [11.0.299.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{AE8AAF21-4EE9-4A47-9A1F-3975113C4DD4}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{B2BDA3BC-29BE-49C1-A30E-15DA8D041601}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI License Manager [3.6.85]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{B2BDA3BC-29BE-49C1-A30E-15DA8D041601}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{BCC373FE-227D-46D9-827F-05BA296E2602}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2011 SP1 Run-Time Engine Web Server [11.0.375.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{BCC373FE-227D-46D9-827F-05BA296E2602}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{BD1BC53C-412D-4CFC-A380-36D21F0BE034}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Variable Engine 2.5.1 [2.5.296.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{BD1BC53C-412D-4CFC-A380-36D21F0BE034}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{C1457A9E-3745-4026-BF81-4332AA695644}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI System Web Server Base 11.5 [2.0.291.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{C1457A9E-3745-4026-BF81-4332AA695644}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{C1E72FD5-CB50-4DA9-ADB8-A483A2421D5B}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\MAX Remote Configuration [5.10.49152]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{C1E72FD5-CB50-4DA9-ADB8-A483A2421D5B}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{D361B9E5-E918-48CB-BEC3-8E44A5F6E624}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2009 SP1 Run-Time Engine Web Services [9.0.1]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{D361B9E5-E918-48CB-BEC3-8E44A5F6E624}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2009 SP1 Run-Time Engine Web Services [9.0.1]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{D5BB7AAE-62F4-4C4F-B272-F27AEE16BA7F}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI TDM Streaming 2.3 [2.3.175.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{D5BB7AAE-62F4-4C4F-B272-F27AEE16BA7F}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{DAA441A4-464F-4E1C-96BC-697746F61482}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2011 SP1 Deployable License [11.0.399.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{DAA441A4-464F-4E1C-96BC-697746F61482}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{DB68B420-5382-48EE-9A2A-CB984FEBB192}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2010 Run-Time Engine Web Server [10.0.235.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{DB68B420-5382-48EE-9A2A-CB984FEBB192}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E0D8CD4E-4771-4848-A09D-60A31D883883}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI VC2005MSMs [8.04.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E0D8CD4E-4771-4848-A09D-60A31D883883}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E6068691-1FBC-4EF0-87E8-609CDB32038A}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI Xerces Delay Load Software [2.7.180.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E6068691-1FBC-4EF0-87E8-609CDB32038A}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E9030CD3-1707-4149-B3CA-794582116E23}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI SSL Support [11.0.295.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{E9030CD3-1707-4149-B3CA-794582116E23}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{EA37AB72-EC8C-432C-A1C6-186850FB0559}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI System State Publisher [11.0.306.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{EA37AB72-EC8C-432C-A1C6-186850FB0559}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{F6C682B6-7714-41CC-80B6-3288364910AF}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI GMP Windows Installer [11.0.22.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{F6C682B6-7714-41CC-80B6-3288364910AF}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{FE24BCDF-9231-450D-AA08-D3550B81EE41}" /v "FullProductPath" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2009 Run-Time Engine Web Server [9.0.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer\ProductCache\{FE24BCDF-9231-450D-AA08-D3550B81EE41}" /v "UserProductRoot" /t REG_SZ /d "C:\National Instruments\Shared\ProductCache\NI LabVIEW 2009 Run-Time Engine Web Server [9.0.0]\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\TDM Excel Add-In\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\TDM Excel Add-In\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\USI" /v "usiDir" /t REG_SZ /d "C:\National Instruments\Shared\USI\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\USI" /v "binDir" /t REG_SZ /d "C:\National Instruments\Shared\USI\bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\USI\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\USI" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Xml\XalanDelayLoad\1.10" /v "DllPath" /t REG_SZ /d "C:\National Instruments\Shared\Xml\Xerces\nixalan110.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Xml\XercesDelayLoad\2.7" /v "DllPath" /t REG_SZ /d "C:\National Instruments\Shared\Xml\Xerces\nixerces27.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\DataSocket" /v "Path" /t REG_SZ /d "C:\National Instruments\DataSocket\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\DataSocket\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\DataSocket\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Distributed System Manager\11.0" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\System Manager\11.0\SystemManager.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LabView Broker" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LabVIEW Broker\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LabVIEW C Interface" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LabVIEW C Interface\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LabVIEW Run-Time\10.0" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LabVIEW Run-Time\2010\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LabVIEW Run-Time\11.0" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LabVIEW Run-Time\2011\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LabVIEW Run-Time\9.0" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LabVIEW Run-Time\2009\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\License Manager" /v "RootPath" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\License Manager" /v "Executable" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\Bin\nilmUtil.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\License Manager" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\Bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\License Manager" /v "ClientPath" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\Bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\License Manager\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\Bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Logos\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Logos\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LogosXT" /v "installDir" /t REG_SZ /d "C:\National Instruments\Shared\LogosXT" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\LVDB" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\LVDB\lvdb.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\mDNS Responder" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\mDNS Responder\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer" /v "CurrentPath" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer" /v "Command" /t REG_SZ /d "C:\National Instruments\MAX\nimax.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer" /v "CurrentMxsPath" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer\2.0" /v "Help Files Path" /t REG_SZ /d "C:\National Instruments\MAX\Help\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer\2.0" /v "Path" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer\5.1.0" /v "CurrentPath" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Measurement & Automation Explorer\5.1.0" /v "Path" /t REG_SZ /d "C:\National Instruments\MAX\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Network Discovery" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\NI Network Discovery\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\NI Example Finder" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Example Finder\1.0" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\NI-TDMS\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\TDMS" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Pipeline" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Pipeline\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Pipeline\2.0" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Pipeline\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Portable Configuration" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Portable Configuration\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Registration\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\RegistrationWizard\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Registration\CurrentVersion" /v "RegDLL" /t REG_SZ /d "C:\National Instruments\Shared\RegistrationWizard\Bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Registration\CurrentVersion" /v "BinPath" /t REG_SZ /d "C:\National Instruments\Shared\RegistrationWizard\Bin\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Registration\CurrentVersion" /v "RegEXE" /t REG_SZ /d "C:\National Instruments\Shared\RegistrationWizard\Bin\RegistrationWizard.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Reset NI Config\CurrentVersion" /v "EXEPath" /t REG_SZ /d "C:\National Instruments\Shared\Reset NI Config\ResetNIConfig.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\RT Images" /v "Path" /t REG_SZ /d "C:\National Instruments\RT Images\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\System API\niDiscExp" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\NI Network Discovery\niDiscExp.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Tagger" /v "LastPath" /t REG_SZ /d "C:\National Instruments\Shared\Tagge" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\TraceEngine" /v "installDir" /t REG_SZ /d "C:\National Instruments\Shared\TraceEngine" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Update Service\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Update Service\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Update Service\CurrentVersion" /v "UpdateServiceExe" /t REG_SZ /d "C:\National Instruments\Shared\Update Service\NIUpdateService.exe" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Update Service\CurrentVersion" /v "LaunchConditionsDir" /t REG_SZ /d "C:\National Instruments\Shared\Update Service\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Update Service\CurrentVersion\Plugins\niuspllc" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Update Service\Plugins\niuspllc.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Update Service\CurrentVersion\Plugins\niusplmsi" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Update Service\Plugins\niusplmsi.dll" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\Variable Engine\CurrentVersion" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\Tagger\\" /f >nul
reg add "HKLM\SOFTWARE\WOW6432Node\National Instruments\VIPM" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\VIPM Helper" /f >nul
reg add "HKLM\SOFTWARE\National Instruments\Common\Installer\MIF\CodeSignAPI" /v "Path" /t REG_SZ /d "C:\National Instruments\Shared\MIF\CodeSignAPI\\" /f >nul
reg add "HKLM\SOFTWARE\National Instruments\License Manager" /v "ClientPath" /t REG_SZ /d "C:\National Instruments\Shared\License Manager\Bin\\" /f >nul
echo.
echo Done. 170 registry values updated.
echo.
echo [VERIFY] Run this in a NEW command prompt:
echo   reg query "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v NIDIR
echo   Expected: C:\National Instruments\
echo.
pause