@echo off
call "%~dp0assistantctl.cmd" serve --open
if errorlevel 1 pause
