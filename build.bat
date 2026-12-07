@echo off
rem Build dist\PromiliaSweepRadar\PromiliaSweepRadar.exe (folder build) and a release zip with its SHA256.
setlocal
cd /d %~dp0
for /f "tokens=2 delims==" %%v in ('findstr /b "VERSION" app\paths.py') do set VER=%%~v
set VER=%VER: =%
set VER=%VER:"=%
if not exist .venv (python -m venv .venv || exit /b 1)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements.txt pyinstaller || exit /b 1
pyinstaller --noconfirm --clean --windowed --name PromiliaSweepRadar ^
  --add-data "data;data" --add-data "assets;assets" main.py || exit /b 1
powershell -NoProfile -Command "Compress-Archive -Force -Path dist\PromiliaSweepRadar -DestinationPath dist\PromiliaSweepRadar-v%VER%.zip"
powershell -NoProfile -Command "(Get-FileHash dist\PromiliaSweepRadar-v%VER%.zip -Algorithm SHA256).Hash | Out-File -Encoding ascii dist\PromiliaSweepRadar-v%VER%.zip.sha256"
echo built dist\PromiliaSweepRadar-v%VER%.zip
endlocal
