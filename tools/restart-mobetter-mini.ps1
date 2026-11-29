# Restart the main MoBetter (:8780) cleanly. The Office page (:8781) is never touched.
# Only pythonw.exe processes are matched, so this script can never stop its own PowerShell window.
Stop-ScheduledTask MoBetter
Start-Sleep 2
Get-Process pythonw -ErrorAction SilentlyContinue | ForEach-Object {
  $cl = (Get-CimInstance Win32_Process -Filter ("ProcessId=" + $_.Id)).CommandLine
  if ($cl -and $cl.Contains('MediaTools\MoBetter\server.py')) { Stop-Process -Id $_.Id -Force }
}
Start-Sleep 2
for ($i = 0; $i -lt 3; $i++) {
  Start-ScheduledTask MoBetter
  Start-Sleep 15
  if ((Get-ScheduledTask MoBetter).State -eq 'Running') { break }
}
"MoBetter task: " + (Get-ScheduledTask MoBetter).State
Select-String -Path C:\MediaTools\MoBetter\data\server.log -Pattern 'starting MoBetter' | Select-Object -Last 1 | ForEach-Object { $_.Line }
