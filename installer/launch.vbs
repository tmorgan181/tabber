' Opens Tabber without a console window. If the libraries aren't installed yet, installs them first.
Set sh = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
here = fs.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = here
py = here & "\.venv\Scripts\pythonw.exe"
If Not fs.FileExists(py) Then
  sh.Run "cmd /c """"" & here & "\setup-libraries.bat""""", 1, True
End If
If fs.FileExists(py) Then
  sh.Run """" & py & """ run.py", 0, False
Else
  MsgBox "Tabber could not finish installing its libraries. Check your internet connection and try again.", 16, "Tabber"
End If
