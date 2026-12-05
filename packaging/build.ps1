# Builds dist\Laqta-<version>-win64.zip (the app folder inside it is built in the temp folder).
# Run from the repository root:  powershell -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$py = ".\.venv\Scripts\python.exe"

& $py -m pip install -q --disable-pip-version-check pyinstaller
& $py packaging\make_icon.py

# PyInstaller's scratch files go outside the project: its work folder contains a Laqta.exe that
# cannot run, and it was mistaken for the real one (which is dist\Laqta\Laqta.exe).
$work = Join-Path $env:TEMP "laqta-build"
# The fresh build also goes there, not into dist\Laqta: that folder is the copy you run from the
# Desktop shortcut, and a running Laqta locks its files. That copy updates itself like everyone's.
$out = Join-Path $work "dist"

# One folder, not one file: starts faster and trips fewer antivirus heuristics.
# LiteRT (the laugh recogniser) needs Visual C++ runtime files that a fresh Windows lacks and
# PyInstaller does not pick up; found in Windows Sandbox. They go next to the DLL that loads them.
$runtime = foreach ($dll in "vcruntime140_threads.dll", "msvcp140.dll") {
    $path = Join-Path $env:WINDIR "System32\$dll"
    if (-not (Test-Path $path)) { throw "$dll is missing; install the Visual C++ 2015-2022 redistributable (x64)" }
    "--add-binary"; "$path;ai_edge_litert"
}

& $py -m PyInstaller --noconfirm --clean --windowed --name Laqta `
    --icon (Resolve-Path packaging\laqta.ico) `
    @runtime `
    --collect-data laqta `
    --exclude-module tkinter --exclude-module pytest `
    --distpath $out --workpath $work --specpath $work `
    packaging\run_laqta.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$version = & $py -c "import laqta; print(laqta.__version__)"
$zip = "dist\Laqta-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
New-Item -ItemType Directory -Force dist | Out-Null
Compress-Archive -Path (Join-Path $out "Laqta") -DestinationPath $zip
"Built $zip ({0:N0} MB)" -f ((Get-Item $zip).Length / 1MB)
