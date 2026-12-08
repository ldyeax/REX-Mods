@echo off
setlocal
if defined REX_PYTHON (
    "%REX_PYTHON%" -B -X utf8 "%~dp0Build.py" %*
) else (
    py -3 -B -X utf8 "%~dp0Build.py" %*
)
exit /b %errorlevel%
