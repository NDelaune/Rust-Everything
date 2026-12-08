@echo off
where py >nul 2>&1
if errorlevel 1 (
    python "%~dp0dashboard.py" --open
) else (
    py -3 "%~dp0dashboard.py" --open
)
if errorlevel 1 pause
