Unicode true
RequestExecutionLevel user
SetCompressor /SOLID lzma

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"

!ifndef BUNDLE_DIR
  !error "Set BUNDLE_DIR to the built ALC Learn folder."
!endif
!ifndef RELEASE_EXE
  !error "Set RELEASE_EXE to the setup EXE path."
!endif
!ifndef APP_VERSION
  !error "Set APP_VERSION to the release version."
!endif

!ifndef TEST_ROOT
  !define INSTALL_ROOT "$LOCALAPPDATA\Programs\ALC Learn"
  !define DESKTOP_LINK "$DESKTOP\ALC Learn.lnk"
  !define START_LINK "$SMPROGRAMS\ALC Learn.lnk"
  !define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ALCLearn"
  !define SETUP_MUTEX "Local\ALCLearnSetup"
!else
  !define INSTALL_ROOT "${TEST_ROOT}\Programs\ALC Learn"
  !define DESKTOP_LINK "${TEST_ROOT}\Desktop\ALC Learn.lnk"
  !define START_LINK "${TEST_ROOT}\Start Menu\ALC Learn.lnk"
  !define UNINSTALL_KEY "Software\ALCLearnSetupTest\${TEST_ID}"
  !define SETUP_MUTEX "Local\ALCLearnSetupTest-${TEST_ID}"
!endif

Name "ALC Learn"
OutFile "${RELEASE_EXE}"
InstallDir "${INSTALL_ROOT}"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "ALC Learn"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "ALC Learn Windows Setup"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "CompanyName" "Aveti"
VIAddVersionKey "LegalCopyright" "Copyright Aveti"
ShowInstDetails show

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "Setup installs ALC Learn for your Windows account and creates a desktop shortcut.$\r$\n$\r$\nClose ALC Learn before installing an update. Your answer keys and batch history stay in your Windows user data folder."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\app\ALC Learn.exe"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!macro InitializeSetup
  SetShellVarContext current
  StrCpy $INSTDIR "${INSTALL_ROOT}"
  SetRegView 64
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "${SETUP_MUTEX}") p .r0 ?e'
  Pop $1
  ${If} $0 == 0
  ${OrIf} $1 == 183
    MessageBox MB_OK|MB_ICONEXCLAMATION "Another ALC Learn setup is already running." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
!macroend

!macro RequireClosed Executable HoldLabel
  ${If} ${FileExists} "${Executable}"
    StrCpy $0 "${Executable}"
    System::Call 'kernel32::CreateFileW(w r0, i 0x40000000, i 7, p 0, i 3, i 128, p 0) p .r1'
    ${If} $1 == -1
      Goto ${HoldLabel}
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r1)'
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "ALC Learn requires 64-bit Windows." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  !insertmacro InitializeSetup
FunctionEnd

Function un.onInit
  !insertmacro InitializeSetup
FunctionEnd

Section "Install ALC Learn"
  !insertmacro RequireClosed "$INSTDIR\app\ALC Learn.exe" busy
  !insertmacro RequireClosed "$INSTDIR\app\ALC Grade Worker.exe" busy

  SetOutPath "$INSTDIR"
  ${If} ${FileExists} "$INSTDIR\app.old\*.*"
    ${IfNot} ${FileExists} "$INSTDIR\app\ALC Learn.exe"
      ClearErrors
      Rename "$INSTDIR\app.old" "$INSTDIR\app"
      IfErrors failed
    ${Else}
      ClearErrors
      RMDir /r "$INSTDIR\app.old"
      IfErrors failed
    ${EndIf}
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\app.new\*.*"
    ClearErrors
    RMDir /r "$INSTDIR\app.new"
    IfErrors failed
  ${EndIf}

  ClearErrors
  SetOutPath "$INSTDIR\app.new"
  File "${BUNDLE_DIR}\ALC Learn.exe"
  File "${BUNDLE_DIR}\ALC Grade Worker.exe"
  File "/oname=Start here.txt" "${__FILEDIR__}\windows-setup.md"
  SetOutPath "$INSTDIR\app.new\_internal"
  File /r "${BUNDLE_DIR}\_internal\*"
  SetOutPath "$INSTDIR\app.new\Third-party notices"
  File /r "${BUNDLE_DIR}\Third-party notices\*"
  IfErrors failed
  SetOutPath "$INSTDIR"

  !insertmacro RequireClosed "$INSTDIR\app\ALC Learn.exe" busy
  !insertmacro RequireClosed "$INSTDIR\app\ALC Grade Worker.exe" busy
  ${If} ${FileExists} "$INSTDIR\app\*.*"
    ClearErrors
    Rename "$INSTDIR\app" "$INSTDIR\app.old"
    IfErrors failed
  ${EndIf}
  ClearErrors
  Rename "$INSTDIR\app.new" "$INSTDIR\app"
  IfErrors restore

  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors failed
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "ALC Learn"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "Aveti"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\app\ALC Learn.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  IfErrors failed
  SetOutPath "$INSTDIR\app"
  CreateShortCut "${DESKTOP_LINK}" "$INSTDIR\app\ALC Learn.exe"
  IfErrors failed
  CreateShortCut "${START_LINK}" "$INSTDIR\app\ALC Learn.exe"
  IfErrors failed
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\app.old"
  Goto finished

restore:
  Rename "$INSTDIR\app.old" "$INSTDIR\app"
failed:
  MessageBox MB_OK|MB_ICONSTOP "Setup could not finish. Check free space and folder access, then run Setup again." /SD IDOK
  SetErrorLevel 1
  Abort
busy:
  MessageBox MB_OK|MB_ICONEXCLAMATION "Close ALC Learn and let any active grading finish, then run Setup again." /SD IDOK
  SetErrorLevel 1
  Abort
finished:
SectionEnd

Section "Uninstall"
  !insertmacro RequireClosed "$INSTDIR\app\ALC Learn.exe" uninstall_busy
  !insertmacro RequireClosed "$INSTDIR\app\ALC Grade Worker.exe" uninstall_busy
  SetOutPath "$LOCALAPPDATA"
  ClearErrors
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\app.old"
  RMDir /r "$INSTDIR\app.new"
  Delete "${DESKTOP_LINK}"
  Delete "${START_LINK}"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Goto uninstall_finished
uninstall_busy:
  MessageBox MB_OK|MB_ICONEXCLAMATION "Close ALC Learn and let any active grading finish before uninstalling." /SD IDOK
  SetErrorLevel 1
  Abort
uninstall_finished:
SectionEnd
