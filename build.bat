@echo off
REM Build DukaanPro.exe and the Windows installer.
REM Needs: Python 3.11+ and Inno Setup 6 (https://jrsoftware.org/isdl.php)

python -m pip install -r requirements-dev.txt || exit /b 1
python -m pytest -q || exit /b 1

pyinstaller --noconfirm --clean --windowed --name DukaanPro ^
  --icon installer\dukaanpro.ico ^
  --add-data "dukaanpro\locales;dukaanpro\locales" ^
  run_dukaanpro.py || exit /b 1

"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" installer\DukaanPro.iss || exit /b 1

echo.
echo Done: installer\Output\DukaanProSetup.exe
echo Remember to code-sign it before selling (see README, "Code signing").
