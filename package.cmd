@echo off
rem Double-click to build dist\FilePicker-Setup.exe (one-folder bundle + LZMA2 installer).
rem Pass -OneFolder for the unpacked dist\FilePicker\ folder only, or -OneFile for a single portable .exe.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0package.ps1" %*
set CODE=%ERRORLEVEL%
echo.
pause
exit /b %CODE%
