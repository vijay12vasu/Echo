$manifestPath = Join-Path $PSScriptRoot "com.echo.chrome.host.json"
$registryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.echo.chrome.host"

# Clean up old EchoAI registry key if it exists
$oldRegistryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.echoai.chrome.host"
if (Test-Path $oldRegistryPath) {
    Remove-Item -Path $oldRegistryPath -Force
    Write-Host "Removed old com.echoai.chrome.host registry entry."
}

if (!(Test-Path $registryPath)) {
    New-Item -Path $registryPath -Force | Out-Null
}

Set-ItemProperty -Path $registryPath -Name "(Default)" -Value $manifestPath
Write-Host "Echo Native Messaging Host registered successfully."
