# install_autostart.ps1
#
# Run this ONCE — right-click the file → "Run with PowerShell" —
# to make Echo start automatically every time you sign in to Windows.

$ScriptRoot = $PSScriptRoot
$ParentRoot = Split-Path -Parent $ScriptRoot
if ((Split-Path -Leaf $ScriptRoot) -ieq "echo_stable") {
    $StableRoot = $ScriptRoot
    $DevRoot = Join-Path $ParentRoot "echo"
} else {
    $DevRoot = $ScriptRoot
    $SiblingStable = Join-Path $ParentRoot "echo_stable"
    if (Test-Path (Join-Path $SiblingStable "main.py")) {
        $StableRoot = $SiblingStable
    } else {
        $StableRoot = $ScriptRoot
    }
}

$RuntimeVenvPythonw = Join-Path $ParentRoot "echo_runtime\venv\Scripts\pythonw.exe"
$StableVenvPythonw = Join-Path $StableRoot ".venv\Scripts\pythonw.exe"
$DevVenvPythonw = Join-Path $DevRoot ".venv\Scripts\pythonw.exe"

if (Test-Path $RuntimeVenvPythonw) {
    $PythonwPath = $RuntimeVenvPythonw
} elseif (Test-Path $StableVenvPythonw) {
    $PythonwPath = $StableVenvPythonw
} elseif (Test-Path $DevVenvPythonw) {
    $PythonwPath = $DevVenvPythonw
} else {
    $PythonwPath = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
}

if (-not $PythonwPath) {
    Write-Host "Could not find pythonw.exe. Is Python installed and on PATH?"
    exit 1
}

$TargetScript  = Join-Path $StableRoot "main.py"
$StartupFolder = [Environment]::GetFolderPath("Startup")
$LnkPath  = Join-Path $StartupFolder "Echo.lnk"
$VbsPath  = Join-Path $StartupFolder "Echo.vbs"
$OldLnkPath = Join-Path $StartupFolder "EchoAI.lnk"
$OldVbsPath = Join-Path $StartupFolder "EchoAI.vbs"

# Clean up old and current shortcuts before recreating
if (Test-Path $LnkPath) { Remove-Item -Path $LnkPath -Force }
if (Test-Path $VbsPath) { Remove-Item -Path $VbsPath -Force }
if (Test-Path $OldLnkPath) { Remove-Item -Path $OldLnkPath -Force }
if (Test-Path $OldVbsPath) { Remove-Item -Path $OldVbsPath -Force }

$WScriptShell = New-Object -ComObject WScript.Shell
$Shortcut = $WScriptShell.CreateShortcut($LnkPath)
$Shortcut.TargetPath       = $PythonwPath
$Shortcut.Arguments        = "`"$TargetScript`""
$Shortcut.WorkingDirectory = $StableRoot
$Shortcut.WindowStyle      = 7  # Minimized
$Shortcut.Save()

Write-Host "Done. Echo will start automatically next time you sign in."
Write-Host "Shortcut: $LnkPath"
Write-Host "Target:   $PythonwPath $TargetScript"