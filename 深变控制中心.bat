@echo off
cd /d "%~dp0"
"%~dp0python\python.exe" -B -m WebUI.launch_center --open
if errorlevel 1 pause
