Option Explicit
Dim fso, sh, baseDir, portablePyw, venvPyw, venvReady, bgScript, setupPs1
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
portablePyw = baseDir & "\runtime\python\pythonw.exe"
venvPyw = baseDir & "\.coton-venv\Scripts\pythonw.exe"
venvReady = baseDir & "\.coton-venv\.coton-ready"
bgScript = baseDir & "\scripts\panel_bg.py"
setupPs1 = baseDir & "\scripts\first_run_setup.ps1"

If fso.FileExists(portablePyw) Then
    sh.Run """" & portablePyw & """ """ & bgScript & """ start", 0, False
ElseIf fso.FileExists(venvPyw) And fso.FileExists(venvReady) Then
    sh.Run """" & venvPyw & """ """ & bgScript & """ start", 0, False
ElseIf fso.FileExists(setupPs1) Then
    sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & setupPs1 & """", 1, False
Else
    MsgBox "Runtime environment not found. Please re-extract the Coton release package.", 16, "Coton (Course to Notes)"
    WScript.Quit 1
End If
