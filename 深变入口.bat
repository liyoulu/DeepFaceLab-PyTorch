@echo off
rem DeepFaceLab-PyTorch single-port entry.
rem Double-click: runs the gateway detached (no console window) and opens it.
rem Clicking again only opens the already-running gateway.
cd /d "%~dp0"
"%~dp0python\python.exe" -B -m WebUI.launch_gateway --open
if errorlevel 1 pause
