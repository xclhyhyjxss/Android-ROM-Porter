@echo off
setlocal
cd /d "%~dp0"
py -3 -B -X utf8 ui.py
if errorlevel 1 pause
