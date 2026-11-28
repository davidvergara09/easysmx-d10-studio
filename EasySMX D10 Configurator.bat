@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw -m d10_configurator.main
) else (
    python -m d10_configurator.main
)
