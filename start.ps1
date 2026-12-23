# 在 PowerShell 里启动：.\start.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$python = "python"
try { & $python -c "import sys" *> $null } catch { $python = "py" }
& $python run.py @args
