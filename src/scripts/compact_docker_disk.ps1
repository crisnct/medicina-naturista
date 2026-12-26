$vhdx = "$env:LOCALAPPDATA\Docker\wsl\disk\docker_data.vhdx"

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
if (-not $admin) { "STOP: deschide PowerShell ca administrator."; exit 1 }
if (Get-Process 'Docker Desktop', 'com.docker.backend' -ErrorAction SilentlyContinue) {
  "STOP: Docker Desktop inca ruleaza. Iconita din tray -> Quit Docker Desktop, apoi ruleaza din nou."
  exit 1
}

"inainte: {0:N1} GB" -f ((Get-Item $vhdx).Length / 1GB)
wsl --shutdown
Start-Sleep -Seconds 10
@"
select vdisk file="$vhdx"
attach vdisk readonly
compact vdisk
detach vdisk
"@ | diskpart
"dupa: {0:N1} GB, liber pe C: {1:N1} GB" -f ((Get-Item $vhdx).Length / 1GB), ((Get-PSDrive C).Free / 1GB)
