@echo off
setlocal EnableExtensions DisableDelayedExpansion

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"

set "ORQ_MAIN=%~dp0..\lib\orquesta_main.py"
set "ORQ_PY="
set "ORQ_PYFLAG="

if defined ORQUESTA_PYTHON call :check "%ORQUESTA_PYTHON%"
if defined ORQ_PY goto run
call :search py -3
if defined ORQ_PY goto run
call :search python
if defined ORQ_PY goto run
call :search python3
if defined ORQ_PY goto run

>&2 echo orquesta: Python 3.8+ not found ^(set ORQUESTA_PYTHON^)
exit /b 127

:run
"%ORQ_PY%" %ORQ_PYFLAG% "%ORQ_MAIN%" %*
exit /b %errorlevel%

:search
rem where lists every match in PATH order, so a real Python behind the Store alias is still found
for /f "delims=" %%P in ('where %1 2^>nul') do (
  if not defined ORQ_PY call :candidate "%%P" %2
)
exit /b 0

:candidate
set "ORQ_PATH=%~1"
set "ORQ_STRIPPED=%ORQ_PATH:WindowsApps=%"
if not "%ORQ_STRIPPED%"=="%ORQ_PATH%" exit /b 0
call :check "%~1" %2
exit /b 0

:check
rem call, so that a .cmd wrapper in ORQUESTA_PYTHON returns here
call "%~1" %2 -c "import sys; sys.exit(sys.version_info < (3, 8))" >nul 2>nul
if errorlevel 1 exit /b 0
set "ORQ_PY=%~1"
set "ORQ_PYFLAG=%2"
exit /b 0
