# Save the TP-Link (Kasa app) account login for MoBetter, encrypted on THIS machine only.
# Run it yourself on MINI (Remote Desktop), in PowerShell as Administrator:
#     powershell -ExecutionPolicy Bypass -File C:\MediaTools\save-kasa-login.ps1
# You type the email and password here; nobody else sees them. The file is encrypted with Windows DPAPI
# (machine scope: it can only be decrypted on this PC) and readable only by Administrators, SYSTEM and 'claude'
# (the account MoBetter runs as). To remove it: delete C:\MediaTools\secrets\kasa-login.bin.
$ErrorActionPreference = 'Stop'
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
"Saved (encrypted): $file"

# Test it on the plugs that need a login (prints only names and on/off, never the login).
python C:\MediaTools\test-kasa-login.py

# Restart the Office page so it picks up the login (it reads the file once, at start).
powershell -ExecutionPolicy Bypass -File C:\MediaTools\restart-mobetter-office.ps1
