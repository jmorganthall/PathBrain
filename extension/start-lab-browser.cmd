@echo off
rem Starts PathBrain's test browser: Microsoft Edge, or Chrome with "start-lab-browser.cmd chrome".
rem It has its own profile, apart from everyday browsing, and its pages still paint while their
rem window is covered or the screen is locked.
setlocal
if /i "%~1"=="chrome" goto chrome
set "NAME=Microsoft Edge"
set "APP=Microsoft\Edge\Application\msedge.exe"
set "DATA=%LOCALAPPDATA%\PathBrainLab"
set "PAGE=edge://extensions/"
goto find
:chrome
set "NAME=Google Chrome"
set "APP=Google\Chrome\Application\chrome.exe"
set "DATA=%LOCALAPPDATA%\PathBrainLabChrome"
set "PAGE=chrome://extensions/"
:find
set "EXE=%ProgramFiles(x86)%\%APP%"
if not exist "%EXE%" set "EXE=%ProgramFiles%\%APP%"
if not exist "%EXE%" set "EXE=%LOCALAPPDATA%\%APP%"
if not exist "%EXE%" goto missing
start "" "%EXE%" --user-data-dir="%DATA%" --no-first-run --no-default-browser-check --disable-features=CalculateNativeWinOcclusion --disable-backgrounding-occluded-windows %PAGE%
exit /b 0
:missing
echo %NAME% was not found on this computer.
pause
exit /b 1
