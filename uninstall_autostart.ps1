# uninstall_autostart.ps1
#
# Run this script to remove Echo from Windows automatic startup.

$StartupFolder = [Environment]::GetFolderPath("Startup")
$Targets = @(
    (Join-Path $StartupFolder "Echo.lnk"),
    (Join-Path $StartupFolder "Echo.vbs"),
    (Join-Path $StartupFolder "EchoAI.lnk"),
    (Join-Path $StartupFolder "EchoAI.vbs")
)
$Removed = $false

foreach ($target in $Targets) {
    if (Test-Path $target) {
        Remove-Item -Path $target -Force
        Write-Host "Removed Echo from Windows startup: $target"
        $Removed = $true
    }
}

if (-not $Removed) {
    Write-Host "Echo is not currently configured for Windows startup."
}
