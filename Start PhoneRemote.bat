@echo off
title PhoneRemote
cd /d "%~dp0"
rem PhoneRemote keeps its libraries in its own .venv folder, so it never changes the versions other Python projects use.
set "PY=.venv\Scripts\python.exe"
rem While this copy sits in its own folder inside the PhoneRemote folder, it borrows that one's .venv.
if not exist "%PY%" if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
if exist "%PY%" goto :run

echo First start: setting up PhoneRemote's own Python folder...
set "CLEAR="

:create
rem Its libraries ship ready-made for Python 3.10 to 3.13: prefer one of those when several are installed.
for %%v in (3.12 3.13 3.11 3.10) do (
  py -%%v -c "" >nul 2>nul && (
    py -%%v -m venv %CLEAR% .venv || goto :fail
    goto :install
  )
)
python -m venv %CLEAR% .venv || goto :fail
goto :install

:run
rem No separate check of the libraries before every start (that loaded all of them twice): PhoneRemote itself
rem stops with code 3 when one is missing, and only then are they installed.
set PHONEREMOTE_SETUP=1
"%PY%" server.py %*
set "CODE=%errorlevel%"
if "%CODE%"=="0" goto :end
rem Something went wrong. Is it the Python folder itself (the Python it was made from is gone, or its setup was
rem interrupted)? Then it can't even load pip.
"%PY%" -c "import pip" >nul 2>nul || goto :repair
if not "%CODE%"=="3" goto :end
goto :install

:repair
echo PhoneRemote's Python folder is broken: making a new one...
rem Always this folder's own .venv: the one next door may be in use by another copy.
set "PY=.venv\Scripts\python.exe"
set "CLEAR=--clear"
goto :create

:install
echo Installing the libraries PhoneRemote needs (a few minutes the first time)...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || echo Not everything could be installed (is the PC online?). Trying to start anyway...
rem Started again once. Without PHONEREMOTE_SETUP it runs even if an optional library (fast capture, H.264, sound,
rem the QR code) still couldn't be installed, using its slower fallbacks. It only gives up (code 3) without a required one.
set PHONEREMOTE_SETUP=
"%PY%" server.py %*
if "%errorlevel%"=="3" goto :fail

:end
pause
exit /b

:fail
echo Could not set up PhoneRemote. It needs Python 3.10 to 3.13 (from python.org) installed.
pause
