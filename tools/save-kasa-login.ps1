# Save the TP-Link (Kasa app) account login for MoBetter, encrypted on THIS machine only.
# Run it yourself on MINI (Remote Desktop), in PowerShell as Administrator:
#     powershell -ExecutionPolicy Bypass -File C:\MediaTools\save-kasa-login.ps1
# You type the email and password here; nobody else sees them. The file is encrypted with Windows DPAPI
# (machine scope: it can only be decrypted on this PC) and readable only by Administrators, SYSTEM and 'claude'
# (the account MoBetter runs as). To remove it: delete C:\MediaTools\secrets\kasa-login.bin.
# Needs Windows PowerShell 5.1 (PowerShell 7 lacks the DPAPI class): relaunch in it if needed.
if ($PSVersionTable.PSEdition -eq 'Core') {
  & "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath
  return
}
$log = 'C:\MediaTools\save-kasa-login.log'   # progress only, never the login
function Note($m) { $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '  ' + $m; Add-Content -Path $log -Value $line; Write-Host $m }
function Done($m) { Note $m; Read-Host 'Press Enter to close' | Out-Null; exit }
Note "started as $env:USERNAME, PowerShell $($PSVersionTable.PSVersion)"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Done 'STOPPED: not running as Administrator. Right-click Start > Terminal (Admin), then run the command again.' }
$ErrorActionPreference = 'Stop'
trap { Done ("STOPPED with an error: " + $_.Exception.Message) }
Add-Type -AssemblyName System.Security
$dir  = 'C:\MediaTools\secrets'
$file = Join-Path $dir 'kasa-login.bin'
New-Item -ItemType Directory -Force $dir | Out-Null

$user = Read-Host 'TP-Link / Kasa app email'
$sec  = Read-Host 'TP-Link / Kasa app password' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try {
  $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
  $json  = @{ username = $user.Trim(); password = $plain } | ConvertTo-Json -Compress
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $enc   = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, [Security.Cryptography.DataProtectionScope]::LocalMachine)
  [IO.File]::WriteAllBytes($file, $enc)
} finally {
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
  $plain = $null; $json = $null; if ($bytes) { [Array]::Clear($bytes, 0, $bytes.Length) }
}

# Lock the folder down: no inherited access, only these accounts.
icacls $dir /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' 'claude:(OI)(CI)R' | Out-Null
icacls $file /inheritance:r /grant:r 'SYSTEM:F' 'Administrators:F' 'claude:R' | Out-Null
Note "Saved (encrypted): $file"

# Test it on the plugs that need a login (prints only names and on/off, never the login).
python C:\MediaTools\test-kasa-login.py

# Restart the Office page so it picks up the login (it reads the file once, at start).
powershell -ExecutionPolicy Bypass -File C:\MediaTools\restart-mobetter-office.ps1
Done 'Finished. Tell Claude it is done.'
