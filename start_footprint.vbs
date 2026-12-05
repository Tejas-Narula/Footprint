Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = baseDir & "\.venv\Scripts\pythonw.exe"
script = baseDir & "\main.py"
shell.CurrentDirectory = baseDir
shell.Run """" & pythonw & """ """ & script & """", 0, False
