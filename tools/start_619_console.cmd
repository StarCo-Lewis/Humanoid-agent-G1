@echo off
setlocal
cd /d "%~dp0.."
if defined FIELD_UI_PYTHON goto run
where python >nul 2>&1
if not errorlevel 1 (
    set "FIELD_UI_PYTHON=python"
    goto run
)
py -3 -B -m embodied_pipeline field-console --g1-619 %*
goto done
:run
"%FIELD_UI_PYTHON%" -B -m embodied_pipeline field-console --g1-619 %*
:done
set "field_rc=%errorlevel%"
if not "%field_rc%"=="0" if "%~1"=="" pause
exit /b %field_rc%
