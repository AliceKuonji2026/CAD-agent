$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "CAD Agent Studio.lnk"
$VbsPath = Join-Path $Root "启动 CAD Agent Studio.vbs"
$IconPath = Join-Path $Root "cadagent\static\sail.ico"

if (-not (Test-Path $VbsPath)) {
    throw "Launcher not found: $VbsPath"
}

$WScriptShell = New-Object -ComObject WScript.Shell
$Shortcut = $WScriptShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "$env:SystemRoot\System32\wscript.exe"
$Shortcut.Arguments = "`"$VbsPath`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.Description = "Launch CAD Agent Studio"
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Save()
Write-Output "Created desktop shortcut: $ShortcutPath"
