$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = 'utf-8'
$taskPythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
# 在任务所属的真实 Windows 用户下保存 DPAPI 登录会话。
$ErrorActionPreference = 'Continue'
& $taskPythonPath -u (Join-Path $PSScriptRoot 'daily_book.py') --prepare --mfa sms
$ErrorActionPreference = 'Stop'
if ($LASTEXITCODE -ne 0) { throw 'Login preparation failed; scheduled task was not registered.' }
$taskPrincipalSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$taskTimeZone = [System.TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
$taskNowShanghai = [System.TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow, $taskTimeZone)
$taskFirstRun = $taskNowShanghai.Date.AddHours(8).AddMinutes(35)
if ($taskFirstRun -le $taskNowShanghai) { $taskFirstRun = $taskFirstRun.AddDays(1) }
$taskStartBoundary = $taskFirstRun.ToString('yyyy-MM-ddTHH:mm:ss') + '+08:00'
$taskScriptPath = [System.Security.SecurityElement]::Escape((Join-Path $PSScriptRoot 'run_daily.ps1'))
$taskDirectory = [System.Security.SecurityElement]::Escape($PSScriptRoot)
$taskXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>XJTU innovation port building 2: newest date, one court, 20:00-21:00; refresh at 08:40 Asia/Shanghai.</Description></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>$taskStartBoundary</StartBoundary><Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>$taskPrincipalSid</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>false</StartWhenAvailable><RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable><Enabled>true</Enabled><Hidden>true</Hidden><WakeToRun>true</WakeToRun><ExecutionTimeLimit>PT10M</ExecutionTimeLimit></Settings>
  <Actions Context="Author"><Exec><Command>powershell.exe</Command><Arguments>-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File &quot;$taskScriptPath&quot;</Arguments><WorkingDirectory>$taskDirectory</WorkingDirectory></Exec></Actions>
</Task>
"@
$taskXmlPath = Join-Path $PSScriptRoot '.local\daily-task.xml'
[System.IO.File]::WriteAllText($taskXmlPath, $taskXml, [System.Text.Encoding]::Unicode)
& schtasks.exe /Create /TN 'BadmintonXJTU-Daily20' /XML $taskXmlPath /F
if ($LASTEXITCODE -ne 0) { throw 'Task registration failed.' }
& schtasks.exe /Query /TN 'BadmintonXJTU-Daily20' /FO LIST /V
