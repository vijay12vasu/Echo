$manifestPath = Join-Path $PSScriptRoot "com.echoai.chrome.host.json"
$registryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.echoai.chrome.host"

if (!(Test-Path $registryPath)) {
    New-Item -Path $registryPath -Force | Out-Null
}

Set-ItemProperty -Path $registryPath -Name "(Default)" -Value $manifestPath
Write-Host "EchoAI Native Messaging Host registered successfully."
