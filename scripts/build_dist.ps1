# Build a distributable Windows folder (dist\KES\KES.exe) using PyInstaller.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\pyinstaller.exe `
    --noconfirm `
    --windowed `
    --name KES `
    main.py

Write-Host "Build complete: dist\KES\KES.exe"
