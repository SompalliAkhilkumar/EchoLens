@echo off
setlocal
cd /d "%~dp0"
if not defined TESSERACT_CMD if exist "%ProgramFiles%\Tesseract-OCR\tesseract.exe" set "TESSERACT_CMD=%ProgramFiles%\Tesseract-OCR\tesseract.exe"
if not defined TESSERACT_CMD set "TESSERACT_CMD=tesseract"
"%TESSERACT_CMD%" --list-langs 2>nul | findstr /x "eng" >nul
if errorlevel 1 (
 echo Install Tesseract with English data and see README.md for the path setting.
 goto fail
)
if not exist ".venv\Scripts\python.exe" (
 echo Creating a Python 3.12 virtual environment.
 py -3.12 -m venv .venv
 if errorlevel 1 goto fail
)
if not exist ".venv\echolens-ready" (
 ".venv\Scripts\python.exe" -m pip install -r requirements.txt
 if errorlevel 1 goto fail
 ".venv\Scripts\python.exe" -m playwright install chromium
 if errorlevel 1 goto fail
 echo Ready>".venv\echolens-ready"
)
if /i "%~1"=="mic" (
 ".venv\Scripts\python.exe" -m echolens --mic
) else (
 ".venv\Scripts\python.exe" -m echolens --hold
)
if errorlevel 1 goto fail
exit /b 0

:fail
echo EchoLens could not start. See the error above and README.md.
pause
exit /b 1
