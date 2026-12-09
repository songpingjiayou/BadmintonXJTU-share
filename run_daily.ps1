$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = 'utf-8'
$taskLogDirectory = Join-Path $PSScriptRoot '.local'
[System.IO.Directory]::CreateDirectory($taskLogDirectory) | Out-Null
$taskLogStem = Join-Path $taskLogDirectory ('daily-' + (Get-Date -Format 'yyyy-MM-dd-HHmmss'))
$taskRunnerPath = Join-Path $PSScriptRoot 'direct_book.py'
$taskProcess = Start-Process -FilePath (Join-Path $PSScriptRoot '.venv\Scripts\python.exe') -ArgumentList @('-u', ('"' + $taskRunnerPath + '"')) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput ($taskLogStem + '.stdout.log') -RedirectStandardError ($taskLogStem + '.log')
exit $taskProcess.ExitCode
