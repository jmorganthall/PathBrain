@echo off
rem Starts Chrome as PathBrain's test browser: its own profile, and pages that still paint
rem while their window is covered or the screen is locked.
setlocal
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" (
  echo Google Chrome was not found on this computer.
  pause
  exit /b 1
)
start "" "%CHROME%" --user-data-dir="%LOCALAPPDATA%\PathBrainLab" --no-first-run --no-default-browser-check --disable-features=CalculateNativeWinOcclusion --disable-backgrounding-occluded-windows chrome://extensions/
