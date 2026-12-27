; Tauri's installer copies a new version over the old one and its uninstaller deletes only the
; files it knows, so Python modules and FFmpeg libraries that a release no longer ships would stay
; on the disk for good. These hooks remove them first. The user's data is in the app data folders,
; which are never touched here.

!macro FRAMEFLOW_REMOVE_OLD_FILES
  ; Tauri's own check, which it repeats after this hook: close the app, or stop here if the user
  ; wants to keep it open, before anything is removed.
  !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  Push $0
  Push $1
  ; Only a folder FrameFlow was installed to: the user may pick one that holds other things.
  ReadRegStr $0 SHCTX "${MANUPRODUCTKEY}" ""
  ${If} $0 != ""
  ${AndIf} $0 == $INSTDIR
    RMDir /r "$INSTDIR\runtime\old"
    ; The engine may need a moment to exit after the app. Windows refuses to rename a folder with a
    ; file in use, so a runtime that is still running is never half deleted.
    ; If it stays in use, the update goes on without the clean-up and the next one does it.
    ${For} $1 1 20
      ${IfNot} ${FileExists} "$INSTDIR\runtime\python\*.*"
        ${ExitFor}
      ${EndIf}
      ClearErrors
      Rename "$INSTDIR\runtime\python" "$INSTDIR\runtime\old"
      ${IfNot} ${Errors}
        RMDir /r "$INSTDIR\runtime\old"
        ${If} ${FileExists} "$INSTDIR\ffmpeg\PINS.json"
          Delete "$INSTDIR\ffmpeg\*.dll"
        ${EndIf}
        ${ExitFor}
      ${EndIf}
      Sleep 500
    ${Next}
    ClearErrors
  ${EndIf}
  Pop $1
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro FRAMEFLOW_REMOVE_OLD_FILES
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro FRAMEFLOW_REMOVE_OLD_FILES
!macroend
