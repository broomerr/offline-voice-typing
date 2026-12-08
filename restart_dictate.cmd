@echo off
setlocal
cd /d "%~dp0"

rem Stop only this project's dictation process, not every Python process.
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$root = [IO.Path]::GetFullPath('%~dp0'); Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine -like ('*' + $root + '*dictate.py*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"

start "" /b "%~dp0venv\Scripts\pythonw.exe" "%~dp0dictate.py"
echo Dictation restarted. Check dictate.log for "local model ready".
endlocal
