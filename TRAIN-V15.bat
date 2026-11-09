@echo off
chcp 65001 >nul
title Raven V15 — дообучение
echo.
echo ============================================
echo   Raven V15 — дообучение (датасет v15_train.jsonl)
echo ============================================
echo.

REM 1) Raven должен быть закрыт — иначе GPU занят
tasklist /FI "IMAGENAME eq Raven.exe" | find /I "Raven.exe" >nul
if %errorlevel%==0 (
    echo [!] Raven.exe ЕЩЁ ЗАПУЩЕН — закрой через трей: Выход,
    echo     и запусти этот файл снова.
    pause
    exit /b 1
)

REM 2) зависимости (ставятся тихо, уже стоящие пропустятся)
echo [1/3] Проверяю зависимости (torch cu128, transformers, peft)...
cd /d "L:\проекты\Raven\Raven Desktop\src"
python -m pip install --quiet torch --index-url https://download.pytorch.org/whl/cu128
python -m pip install --quiet transformers peft bitsandbytes datasets accelerate
if %errorlevel% neq 0 (
    echo [!] pip упал — смотри сообщение выше.
    pause
    exit /b 1
)

REM 3) тренировка: база — текущий локальный GGUF (без скачивания с HF)
echo [2/3] Тренировка QLoRA (~4-8 часов, v15_train.jsonl)...
python tools\train_v14_qlora.py --dataset "..\app\data\v15_train.jsonl" --gguf "..\app\models\ir-v15-q4_k_m.gguf"
if %errorlevel% neq 0 (
    echo [!] Тренировка упала — смотри сообщение выше.
    pause
    exit /b 1
)

echo.
echo [3/3] Адаптер готов: src\ir_v14_lora\
echo Дальше — слияние с базой и GGUF:
echo   python tools\export_v15_manual.py   (нужен интернет: база с HuggingFace)
echo.
echo Готово! Новый GGUF положи в app\models\, запусти Raven и прогони гейт:
echo   cd src ^&^& python tools\ft_gate.py --candidate ..\app\models\<имя>.gguf
echo   (хуже эталона = автоматический откат на прежнюю модель)
pause
