# sandbox.ps1 [zip]: try the packaged zip on a clean Windows (Windows Sandbox).
#
# The Sandbox starts with no OBS, no ffmpeg, no Python and no settings, like a friend's new PC.
# Inside it the zip is unpacked and the same checks as smoke.py run; their results land in
# %TEMP%\laqta-sandbox\out on this PC. Then Laqta starts normally, so its first-run screen can
# be looked at in the Sandbox window. Closing the Sandbox throws everything in it away.
# Needs the Windows Sandbox feature (Windows Pro): Containers-DisposableClientVM.
param([string]$Zip)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Zip) { $Zip = (Get-ChildItem "$root\dist\Laqta-*-win64.zip" | Sort-Object LastWriteTime | Select-Object -Last 1).FullName }
if (-not (Get-Command WindowsSandbox.exe -ErrorAction SilentlyContinue)) { throw "Windows Sandbox is not turned on (Containers-DisposableClientVM)." }

$work = Join-Path $env:TEMP "laqta-sandbox"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$work\in", "$work\out" | Out-Null
Copy-Item $Zip "$work\in\Laqta.zip"
Copy-Item "$root\tests\fixtures\voice\laugh.ogg" "$work\in\laugh.ogg"

# Runs inside the Sandbox, where C:\in is read-only and C:\out is this PC's out folder.
@"
@echo off
tar -xf C:\in\Laqta.zip -C C:\Users\WDAGUtilityAccount\Desktop
for /d %%d in (C:\Users\WDAGUtilityAccount\Desktop\Laqta*) do set APP=%%d
if exist "%APP%\Laqta.exe" (set EXE="%APP%\Laqta.exe") else (set EXE="%APP%\Laqta\Laqta.exe")
%EXE% --version > C:\out\version.txt 2>&1
%EXE% selftest --out C:\out\selftest.txt > C:\out\selftest-console.txt 2>&1
echo %errorlevel% > C:\out\selftest-exit.txt
%EXE% voice C:\in\laugh.ogg --track 1 > C:\out\voice.txt 2>&1
%EXE% diagnose --out C:\out\diagnose.zip > C:\out\diagnose.txt 2>&1
echo done > C:\out\done.txt
start "" %EXE%
"@ | Set-Content -Encoding ascii "$work\in\run.cmd"

@"
<Configuration>
  <MappedFolders>
    <MappedFolder><HostFolder>$work\in</HostFolder><SandboxFolder>C:\in</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>$work\out</HostFolder><SandboxFolder>C:\out</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
  <LogonCommand><Command>C:\in\run.cmd</Command></LogonCommand>
</Configuration>
"@ | Set-Content -Encoding utf8 "$work\laqta.wsb"

Write-Host "Testing $Zip in Windows Sandbox; results go to $work\out"
Start-Process "$work\laqta.wsb"
