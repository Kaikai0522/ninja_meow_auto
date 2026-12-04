@echo off
rem Keep this file ASCII-only: cmd misparses multi-byte (Chinese) lines in .bat files.
rem Chinese messages live in ninja_auto\launch.py and ninja_auto\no_python.txt.
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" ninja_auto\launch.py
    goto done
)

py -3.12 -c "pass" >nul 2>&1
if not errorlevel 1 (
    py -3.12 ninja_auto\launch.py
    goto done
)

python -c "import sys; sys.exit(not (3,10) <= sys.version_info[:2] <= (3,13))" >nul 2>&1
if not errorlevel 1 (
    python ninja_auto\launch.py
    goto done
)

chcp 65001 >nul
type ninja_auto\no_python.txt
pause
exit /b 1

:done
if errorlevel 1 pause
