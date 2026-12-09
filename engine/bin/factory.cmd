@echo off
rem Runs the factory program from cmd.exe or PowerShell: factory.cmd <command> [arguments]. Orca runs prechecks in cmd.exe.
setlocal
set "PYW=python"
where py >nul 2>nul && set "PYW=py -3"
if defined FACTORY_PYTHON set "PYW=%FACTORY_PYTHON%"
%PYW% -I "%~dp0..\py\run.py" %*
exit /b %ERRORLEVEL%
