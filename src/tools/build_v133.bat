@echo off
chcp 65001 >nul
REM Пересборка бэкенда Raven (README «Пересборка exe»), v1.33.0
cd /d "L:\проекты\Raven\Raven Desktop\src"
python -m PyInstaller --noconfirm --clean --name Raven --windowed ^
  --icon "L:\проекты\Raven\Raven Desktop\src\assets\icon.ico" ^
  --add-data "L:\проекты\Raven\Raven Desktop\src\ui;ui" ^
  --add-data "L:\проекты\Raven\Raven Desktop\src\assets;assets" ^
  --add-data "L:\проекты\Raven\Raven Desktop\src\raven_asr_worker.py;." ^
  --add-binary "C:\Windows\System32\MSVCP140.dll;." ^
  --add-binary "C:\Windows\System32\VCRUNTIME140.dll;." ^
  --add-binary "C:\Windows\System32\VCRUNTIME140_1.dll;." ^
  --exclude-module torch --exclude-module torchvision --exclude-module torchaudio ^
  --exclude-module transformers --exclude-module datasets --exclude-module peft ^
  --exclude-module accelerate --exclude-module bitsandbytes --exclude-module unsloth ^
  --exclude-module sentencepiece --exclude-module mistral_common --exclude-module sympy ^
  --exclude-module tkinter --exclude-module PyQt5 --exclude-module matplotlib ^
  --exclude-module scipy --exclude-module IPython --exclude-module jupyter ^
  raven.py --distpath "..\_build\pyi" --workpath "..\_build\pyi-work" --specpath "..\_build\spec"
if %errorlevel% neq 0 (
  echo [!] PyInstaller упал
  exit /b 1
)
echo === BUILD OK, копирую в app\ ===
xcopy /E /Y /Q "..\_build\pyi\Raven\Raven.exe" "..\app\" 
xcopy /E /Y /Q /I "..\_build\pyi\Raven\_internal" "..\app\_internal"
echo === DEPLOY DONE ===
