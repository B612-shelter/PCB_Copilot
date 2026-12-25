Option Explicit
' Stop the background PCB Copilot server recorded in data\runtime.json.

Dim fso, shell, baseDir, f, stream, text, re, matches, pid

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
f = baseDir & "\data\runtime.json"

If Not fso.FileExists(f) Then
  MsgBox "PCB Copilot server is not running (runtime.json not found).", vbInformation, "PCB Copilot"
  WScript.Quit 0
End If

On Error Resume Next
Set stream = fso.OpenTextFile(f, 1, False)
text = stream.ReadAll
stream.Close
If Err.Number <> 0 Then
  MsgBox "Could not read runtime.json.", vbExclamation, "PCB Copilot"
  WScript.Quit 1
End If
Set re = New RegExp
re.Pattern = """pid""\s*:\s*(\d+)"
Set matches = re.Execute(text)
If Err.Number <> 0 Then
  MsgBox "Could not parse runtime.json.", vbExclamation, "PCB Copilot"
  WScript.Quit 1
End If
If matches.Count = 0 Then
  MsgBox "Could not read the server PID from runtime.json.", vbExclamation, "PCB Copilot"
  WScript.Quit 1
End If
pid = matches(0).SubMatches(0)
Err.Clear
On Error GoTo 0
shell.Run "taskkill /PID " & pid & " /T /F", 0, True
fso.DeleteFile f, True
MsgBox "PCB Copilot server stopped (PID " & pid & ")." & vbCrLf & "You can close the app window now.", vbInformation, "PCB Copilot"