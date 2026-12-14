# Package File Picker for Windows into an LZMA2 installer: dist\FilePicker-Setup.exe
# (PySide6 one-folder bundle + Go engine, compressed with Inno Setup 6 LZMA2/ultra64;
# starts immediately after install with no per-launch unpacking).
#
# Easiest: double-click package.cmd.
# Or:      powershell -NoProfile -ExecutionPolicy Bypass -File .\package.ps1 [-OneFolder | -OneFile]
#
#   (default)    build dist\FilePicker\ (one-folder) and package dist\FilePicker-Setup.exe (LZMA2 installer).
#   -OneFolder   build dist\FilePicker\FilePicker.exe + files only (skip the installer).
#   -OneFile     build a legacy single-file dist\FilePicker.exe (unpacks on every launch).
#
# Needs: Go 1.22+, Python 3.10+ (from python.org), and Inno Setup 6 for the installer
# (winget install --id JRSoftware.InnoSetup -e --scope user). Python packages are
# installed into a private .venv-build folder, not into your system Python.
# Keep this file plain ASCII (Windows PowerShell 5.1 misreads UTF-8 without BOM).

param(
    [switch]$OneFolder,
    [switch]$OneFile
)

$ErrorActionPreference = "Stop"
if ($OneFolder -and $OneFile) {
    Write-Host "PACKAGING FAILED: use either -OneFolder or -OneFile, not both." -ForegroundColor Red
    exit 1
}

$root = $PSScriptRoot
$gui  = Join-Path $root "gui"
$buildInstaller = (-not $OneFolder) -and (-not $OneFile)
$useOneDir      = -not $OneFile
$totalSteps     = if ($buildInstaller) { 6 } else { 5 }

function Fail($message) {
    Write-Host ""
    Write-Host "PACKAGING FAILED: $message" -ForegroundColor Red
    exit 1
}
function Step($n, $text) { Write-Host ""; Write-Host "[$n/$totalSteps] $text" -ForegroundColor Cyan }

function Find-InnoSetup {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Join-Path $env:USERPROFILE "scoop\apps\innosetup\current\ISCC.exe")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

if ($buildInstaller) {
    $iscc = Find-InnoSetup
    if (-not $iscc) {
        Fail ("Inno Setup 6 (ISCC.exe) was not found.`n" +
              "  Install it with:  winget install --id JRSoftware.InnoSetup -e --scope user`n" +
              "  Or run .\package.ps1 -OneFolder to build dist\FilePicker\ without an installer.")
    }
}

# 1. Engine -------------------------------------------------------------------
Step 1 "Building the engine"
& (Join-Path $root "build.ps1")
if ($LASTEXITCODE -ne 0) { Fail "the engine build failed (see above)." }
$engineExe = Join-Path $gui "bin\picker.exe"
$appVersion = (& $engineExe version).Trim()
if (-not $appVersion) { $appVersion = "0.0.0" }

# 2. Python -------------------------------------------------------------------
Step 2 "Finding Python"
$python = $null
foreach ($candidate in @(@("py", "-3"), @("python"))) {
    if (Get-Command $candidate[0] -ErrorAction SilentlyContinue) {
        $exeArgs = @($candidate | Select-Object -Skip 1)
        $v = & $candidate[0] @exeArgs -c "import sys; print('%d.%d' % sys.version_info[:2])"
        if ($LASTEXITCODE -eq 0 -and $v) { $python = $candidate; break }
    }
}
if (-not $python) {
    Fail ("Python was not found.`n" +
          "  Install Python 3.10+ from https://www.python.org/downloads/ and tick`n" +
          "  'Add python.exe to PATH'. (The 'python' that opens the Microsoft Store`n" +
          "  is only a shortcut and does not count.)")
}
if ([version]$v -lt [version]"3.9") { Fail "Python $v is too old; 3.9 or newer is needed." }
Write-Host "Using Python $v"

# 3. Private build environment -------------------------------------------------
Step 3 "Preparing the build environment (.venv-build) - first time takes a few minutes"
$venv = Join-Path $root ".venv-build"
$vpy  = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    $exeArgs = @($python | Select-Object -Skip 1)
    & $python[0] @exeArgs -m venv $venv
    if ($LASTEXITCODE -ne 0) { Fail "could not create $venv" }
}
& $vpy -m pip install --quiet --disable-pip-version-check -r (Join-Path $gui "requirements.txt") pyinstaller
if ($LASTEXITCODE -ne 0) { Fail "installing PySide6 / PyInstaller failed (check your internet connection)." }

# 4. Bundle -------------------------------------------------------------------
$mode = if ($useOneDir) { "one folder" } else { "one file" }
Step 4 "Bundling with PyInstaller ($mode)"
$dist = Join-Path $root "dist"
$work = Join-Path $root "build\pyinstaller"
# gui\FilePicker.spec holds the whole recipe, including the list of unused Qt parts that are left out to keep
# the program small. It reads PICKER_ONEDIR to choose between one folder and one file.
if ($useOneDir) { $env:PICKER_ONEDIR = "1" } else { Remove-Item Env:PICKER_ONEDIR -ErrorAction SilentlyContinue }
& $vpy -m PyInstaller --noconfirm --clean --distpath $dist --workpath $work (Join-Path $gui "FilePicker.spec")
if ($LASTEXITCODE -ne 0) { Fail "PyInstaller failed (see above)." }

# 5. Verify -------------------------------------------------------------------
Step 5 "Checking the result"
$exe = if ($useOneDir) { Join-Path $dist "FilePicker\FilePicker.exe" } else { Join-Path $dist "FilePicker.exe" }
if (-not (Test-Path $exe)) { Fail "expected $exe but it was not created." }
# --check starts the bundled app without a window and exits 0 if it finds and runs its engine.
$p = Start-Process -FilePath $exe -ArgumentList "--check" -Wait -PassThru -WindowStyle Hidden
if ($p.ExitCode -ne 0) { Fail "the packaged app could not find or run its engine (exit $($p.ExitCode))." }

# 6. Installer (default) ------------------------------------------------------
if ($buildInstaller) {
    Step 6 "Building LZMA2 installer with Inno Setup ($iscc)"
    $iss       = Join-Path $gui "FilePicker.iss"
    $sourceDir = Join-Path $dist "FilePicker"
    & $iscc "/DAppVersion=$appVersion" "/DSourceDir=$sourceDir" "/DOutputDir=$dist" $iss
    if ($LASTEXITCODE -ne 0) { Fail "Inno Setup failed (exit $LASTEXITCODE)." }
    $setupExe = Join-Path $dist "FilePicker-Setup.exe"
    if (-not (Test-Path $setupExe)) { Fail "expected $setupExe but it was not created." }
    $sizeMb = [math]::Round((Get-Item $setupExe).Length / 1MB, 1)
    Write-Host ""
    Write-Host "Done: $setupExe ($sizeMb MB, v$appVersion)" -ForegroundColor Green
    Write-Host "Share this installer. It installs File Picker with instant start-up (no unpacking per launch)."
} else {
    $sizeMb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
    Write-Host ""
    Write-Host "Done: $exe ($sizeMb MB)" -ForegroundColor Green
    if ($useOneDir) {
        Write-Host "Share the whole dist\FilePicker folder (zip it); run FilePicker.exe inside."
    } else {
        Write-Host "Copy this single file anywhere and double-click it. Nothing else is needed."
    }
}
