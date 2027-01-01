@echo off
rem Runs the factory program from cmd.exe or PowerShell: factory.cmd <command> [arguments]. Orca runs prechecks in cmd.exe.
setlocal
rem Advisory GHSA-3h66-66xg-xqfm, section A. Before the first lookup.
set "NoDefaultCurrentDirectoryInExePath=1"
set "PYW=python"
where $PATH:py >nul 2>nul && set "PYW=py -3"
if defined FACTORY_PYTHON goto chosen
%PYW% -I "%~dp0..\py\run.py" %*
exit /b %ERRORLEVEL%
rem Quoted, so a path with spaces (C:\Program Files\...) works.
:chosen
"%FACTORY_PYTHON%" -I "%~dp0..\py\run.py" %*
exit /b %ERRORLEVEL%
