Unicode true
!include "MUI2.nsh"
!include "x64.nsh"
Name "RUDRA-AI"
OutFile "../../Rudra-release/Rudra-AI-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\RudraAI"
RequestExecutionLevel user
!define MUI_ICON "..\assets\rudra-ai.ico"
!define MUI_WELCOMEPAGE_TEXT "Setup installs RUDRA-AI, the Freefall desktop engine and Rudra EYE. Allow internet access and several minutes for downloads. Missing prerequisites may request administrator permission."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$SMPROGRAMS\RUDRA-AI Desktop.lnk"
!define MUI_FINISHPAGE_RUN_TEXT "Launch RUDRA-AI"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\RudraAI"
Section
  ${IfNot} ${RunningX64}
    Abort "Windows x64 is required."
  ${EndIf}
  IfFileExists "$INSTDIR\.rudra-install" owned
  IfFileExists "$INSTDIR\*.*" 0 owned
  Abort "The destination already contains unrelated files."
owned:
  SetOutPath "$INSTDIR"
  FileOpen $0 "$INSTDIR\.rudra-install" w
  FileClose $0
  File "../rudra_*.py"
  File "../generate_rudra_icon.py"
  File "../requirements.txt"
  SetOutPath "$INSTDIR\assets"
  File "../assets/*.png"
  File "../assets/*.ico"
  SetOutPath "$INSTDIR\ui"
  File /r /x "*.from-computer" "../ui/*.*"
  SetOutPath "$INSTDIR\deploy"
  File "install-windows.ps1"
  File "brand-rudra-eye.py"
  File "prerequisites.ps1"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "RUDRA-AI"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\assets\rudra-ai.ico"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  DetailPrint "Checking prerequisites and building Rudra EYE..."
  ${DisableX64FSRedirection}
  nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\deploy\prerequisites.ps1"'
  Pop $0
  ${EnableX64FSRedirection}
  StrCmp $0 0 success
  SetErrorLevel 1
  Abort "Setup failed. Check $INSTDIR\setup.log and retry."
success:
  CreateShortcut "$SMPROGRAMS\RUDRA-AI Desktop.lnk" "$INSTDIR\.venv\Scripts\pythonw.exe" '"$INSTDIR\rudra_app.py"' "$INSTDIR\assets\rudra-ai.ico"
  CreateShortcut "$DESKTOP\RUDRA-AI Desktop.lnk" "$INSTDIR\.venv\Scripts\pythonw.exe" '"$INSTDIR\rudra_app.py"' "$INSTDIR\assets\rudra-ai.ico"
SectionEnd
Section "Uninstall"
  IfFileExists "$INSTDIR\.rudra-install" 0 done
  Delete "$SMPROGRAMS\RUDRA-AI Desktop.lnk"
  Delete "$DESKTOP\RUDRA-AI Desktop.lnk"
  DeleteRegKey HKCU "${KEY}"
  RMDir /r "$INSTDIR\.venv"
  RMDir /r "$INSTDIR\rudra-eye"
  RMDir /r "$INSTDIR\deploy"
  RMDir /r "$INSTDIR\assets"
  RMDir /r "$INSTDIR\ui"
  RMDir /r "$INSTDIR\__pycache__"
  Delete "$INSTDIR\rudra_*.py"
  Delete "$INSTDIR\generate_rudra_icon.py"
  Delete "$INSTDIR\requirements.txt"
  Delete "$INSTDIR\setup.log"
  Delete "$INSTDIR\.rudra-install"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
done:
SectionEnd
