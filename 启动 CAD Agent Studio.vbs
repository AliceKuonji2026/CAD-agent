' Pure-ASCII launcher for CAD Agent Studio (windowless on Windows).
Option Explicit

Dim fso, shell, rootDir, pywPath, entryPath, cmdLine
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = rootDir

pywPath = rootDir & "\.venv\Scripts\pythonw.exe"
entryPath = rootDir & "\CAD_Studio.pyw"

If fso.FileExists(pywPath) And fso.FileExists(entryPath) Then
    cmdLine = """" & pywPath & """ """ & entryPath & """"
    shell.Run cmdLine, 1, False
Else
    cmdLine = "cmd.exe /c """ & rootDir & "\run_desktop.cmd"""
    shell.Run cmdLine, 1, False
End If
