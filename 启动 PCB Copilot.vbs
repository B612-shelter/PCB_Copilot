Option Explicit
' PCB Copilot launcher: starts the local server hidden and opens a standalone app window.
' All UI text lives in the web app; this script stays ASCII-only for maximum compatibility.

Dim fso, shell, baseDir, port, pythonw, url, i, p, ready

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)

Function ReadPort(defaultPort)
  Dim f, stream, text, re, matches
  ReadPort = defaultPort
  f = baseDir & "\data\runtime.json"
  If Not fso.FileExists(f) Then Exit Function
  On Error Resume Next
  Set stream = fso.OpenTextFile(f, 1, False)
  text = stream.ReadAll
  stream.Close
  Set re = New RegExp
  re.Pattern = """port""\s*:\s*(\d+)"
  Set matches = re.Execute(text)
  If matches.Count > 0 Then ReadPort = CLng(matches(0).SubMatches(0))
  Err.Clear
  On Error GoTo 0
End Function

Function HealthOk(p)
  Dim xhr, txt
  HealthOk = False
  If p <= 0 Then Exit Function
  On Error Resume Next
  Set xhr = CreateObject("MSXML2.XMLHTTP")
  Err.Clear
  xhr.open "GET", "http://127.0.0.1:" & p & "/api/health", False
  If Err.Number = 0 Then xhr.send
  If Err.Number = 0 Then
    If xhr.status = 200 Then
      txt = xhr.responseText
      If InStr(txt, "PCB Copilot") > 0 Then HealthOk = True
    End If
  End If
  Err.Clear
  On Error GoTo 0
End Function

Function FindPythonw()
  Dim env, folder, subf, exec, line
  FindPythonw = ""
  On Error Resume Next
  env = shell.ExpandEnvironmentStrings("%PCB_COPILOT_PYTHONW%")
  If env <> "" And env <> "%PCB_COPILOT_PYTHONW%" Then
    If fso.FileExists(env) Then
      FindPythonw = env
      Exit Function
    End If
  End If
  env = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\Python"
  If fso.FolderExists(env) Then
    Set folder = fso.GetFolder(env)
    For Each subf In folder.SubFolders
      If fso.FileExists(subf.Path & "\pythonw.exe") Then
        FindPythonw = subf.Path & "\pythonw.exe"
        Exit Function
      End If
    Next
  End If
  If fso.FolderExists("C:\Python312") Then
    If fso.FileExists("C:\Python312\pythonw.exe") Then
      FindPythonw = "C:\Python312\pythonw.exe"
      Exit Function
    End If
  End If
  Err.Clear
  Set exec = shell.Exec("cmd /c where pythonw.exe 2>nul")
  Do While Not exec.StdOut.AtEndOfStream
    line = Trim(exec.StdOut.ReadLine)
    If line <> "" And fso.FileExists(line) Then
      FindPythonw = line
      Exit Function
    End If
  Loop
  On Error GoTo 0
End Function

Sub OpenApp(targetUrl)
  Dim pf, pf86, chrome, edge, profile, args
  pf = shell.ExpandEnvironmentStrings("%ProgramFiles%")
  pf86 = shell.ExpandEnvironmentStrings("%ProgramFiles(x86)%")
  profile = baseDir & "\data\browser_profile"
  chrome = pf & "\Google\Chrome\Application\chrome.exe"
  If Not fso.FileExists(chrome) Then chrome = pf86 & "\Google\Chrome\Application\chrome.exe"
  If Not fso.FileExists(chrome) Then chrome = ""
  If chrome <> "" Then
    args = " --app=" & targetUrl & " --window-size=1480,940 --user-data-dir=""" & profile & """ --no-first-run --no-default-browser-check"
    shell.Run """" & chrome & """" & args, 1, False
    Exit Sub
  End If
  edge = pf86 & "\Microsoft\Edge\Application\msedge.exe"
  If Not fso.FileExists(edge) Then edge = pf & "\Microsoft\Edge\Application\msedge.exe"
  If fso.FileExists(edge) Then
    args = " --app=" & targetUrl & " --window-size=1480,940 --user-data-dir=""" & profile & """ --no-first-run --no-default-browser-check"
    shell.Run """" & edge & """" & args, 1, False
    Exit Sub
  End If
  shell.Run targetUrl, 1, False
End Sub

port = ReadPort(8765)
If HealthOk(port) Then
  ready = True
Else
  pythonw = FindPythonw()
  If pythonw = "" Then
    MsgBox "Python 3 (pythonw.exe) was not found. Please install Python 3.10 or newer from python.org, then run this launcher again.", vbCritical, "PCB Copilot"
    WScript.Quit 1
  End If
  shell.CurrentDirectory = baseDir
  shell.Run """" & pythonw & """ """ & baseDir & "\app.py"" --port " & port, 0, False
  ready = False
  For i = 1 To 60
    WScript.Sleep 300
    p = ReadPort(port)
    If HealthOk(p) Then
      port = p
      ready = True
      Exit For
    End If
    If HealthOk(port) Then
      ready = True
      Exit For
    End If
  Next
End If

If Not ready Then
  MsgBox "PCB Copilot server did not start within 20 seconds." & vbCrLf & vbCrLf & _
         "Please open a terminal in:" & vbCrLf & baseDir & vbCrLf & _
         "and run:  python app.py --port 8765" & vbCrLf & _
         "to see the error details.", vbCritical, "PCB Copilot"
  WScript.Quit 1
End If

url = "http://127.0.0.1:" & port & "/"
OpenApp url