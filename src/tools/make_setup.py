# -*- coding: utf-8 -*-
"""Сборка дистрибутива Raven: Setup-ZIP из app/ без личных данных.
Запуск: python src/tools/make_setup.py  →  dist/Raven-Setup-<версия>.zip
"""
import os
import zipfile
from pathlib import Path

APP = Path(r"L:\проекты\Raven\Raven Desktop\app")
OUTDIR = Path(r"L:\проекты\Raven\Raven Desktop\dist")
VERSION = "1.39.0"
OUT = OUTDIR / f"Raven-Setup-{VERSION}.zip"
TOP = "Raven"  # верхний каталог внутри архива

# личное и мусор — никогда
EXCLUDE_DIRS = {"data", "__pycache__"}
EXCLUDE_FILES = {"hello.txt", "shell_debug.log"}
EXCLUDE_SUFFIXES = (".log", ".port", ".pyc")

# тяжёлое опциональное — не включаем (владелец копирует руками):
# 14B-мозг, Flux (фича не дожата — роадмап §14 п.4), XL-вариант
# (sd_gen берёт ПЕРВЫЙ по алфавиту safetensors — это sd_turbo)
EXCLUDE_FILES |= {
    "Qwen3-14B-Q4_K_M.gguf",
    "sd_xl_turbo_1.0_fp16.safetensors",
}
EXCLUDE_DIRS |= {"flux"}   # app/sd/models/flux — 9.5 ГБ

INSTALL_TXT = f"""Raven {VERSION} — личный ИИ-ассистент (полностью офлайн)
================================================================

УСТАНОВКА
1. Распакуйте папку Raven в любой каталог (например C:\\Raven).
   Внутри уже есть: мозг I.R. (ir-v15, Qwen3-8B), llama-server,
   оболочка Raven Desktop, голос, зрение, знании, 3D и музыка.
2. Запустите Raven Desktop.exe — оболочка сама поднимет мозг
   (10-30 секунд на первый запуск) и откроет окно чата.
3. Windows SmartScreen может спросить подтверждение (файл без
   цифровой подписи): «Подробнее -> Выполнить в любом случае».

ТРЕБОВАНИЯ
- Windows 10/11 x64
- NVIDIA 8+ ГБ VRAM для мозга (RTX 5060 даёт ~40-50 ток/с);
  без NVIDIA мозг уйдёт на CPU (медленно)
- ~20 ГБ на диске после распаковки

ЧЕГО НЕТ В АРХИВЕ
- Тяжёлый 14B-вариант мозга (Qwen3-14B-Q4_K_M.gguf) — опционально,
  скопируйте в models\\ из прежней установки при желании.
- Личные данные (data\\) — они не переносятся: чаты, память,
  знания и настройки остаются на исходной машине. Перенос: меню
  «⋮ -> Бэкап всего (ZIP)» на старой машине и восстановление на новой.

БЕЗОПАСНОСТЬ
- Наружу ничего не отправляется; API закрыт проверками Origin/Host.
- Секреты (ключи) шифруются DPAPI и привязаны к учётной записи Windows.

Полная документация: ТЕХДОК.md, README.md (в исходниках проекта).
"""


def iter_app_files():
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for name in sorted(files):
            if name in EXCLUDE_FILES:
                continue
            if name.endswith(EXCLUDE_SUFFIXES):
                continue
            full = Path(root) / name
            rel = full.relative_to(APP)
            yield full, str(Path(TOP) / rel)


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    files = list(iter_app_files())
    total = sum(f.stat().st_size for f, _ in files)
    print(f"файлов: {len(files)} | объём: {total / 2**30:.1f} ГБ", flush=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=1, allowZip64=True) as z:
        # инструкция установки — первой в архиве
        z.writestr(f"{TOP}/УСТАНОВКА.txt",
                   INSTALL_TXT.encode("utf-8-sig"))
        done = 0
        for full, arc in files:
            z.write(full, arc)
            done += 1
            if done % 500 == 0:
                print(f"  {done}/{len(files)} файлов…", flush=True)
    size = OUT.stat().st_size
    print(f"ГОТОВО: {OUT} | {size / 2**30:.2f} ГБ", flush=True)


if __name__ == "__main__":
    main()
