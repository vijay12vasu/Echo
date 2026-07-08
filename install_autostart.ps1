# install_autostart.ps1
# Location: D:\echoAI_structure\echoAIfinal\install_autostart.ps1
#
# Run this ONCE — right-click the file → "Run with PowerShell" —
# to make Echo start automatically every time you sign in to Windows.

$ProjectRoot = $PSScriptRoot

# Prefer a project virtual environment if one exists, otherwise fall
# back to whatever pythonw.exe is on the system PATH.
$VenvPythonw = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"

if (Test-Path $VenvPythonw) {
    $PythonwPath = $VenvPythonw
} else {
    $PythonwPath = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
}

if (-not $PythonwPath) {
    Write-Host "Could not find pythonw.exe. Is Python installed and on PATH?"
    exit 1
}

$TargetScript  = Join-Path $ProjectRoot "echo_tray.py"
$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath  = Join-Path $StartupFolder "EchoAI.lnk"

$WScriptShell = New-Object -ComObject WScript.Shell
$Shortcut = $WScriptShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath       = $PythonwPath
$Shortcut.Arguments        = "`"$TargetScript`""
$Shortcut.WorkingDirectory = $ProjectRoot
$Shortcut.IconLocation     = "$PythonwPath,0"
$Shortcut.Save()

Write-Host "Done. Echo will start automatically next time you sign in."
Write-Host "Shortcut: $ShortcutPath"
Write-Host "Target:   $PythonwPath $TargetScript"