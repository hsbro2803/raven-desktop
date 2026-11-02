# -*- coding: utf-8 -*-
"""Волна 18: Настройки догоняют бэкенд — STT-движок, wake, проект в UI."""
import io

p = "index.html"
s = io.open(p, encoding="utf-8").read()

# 1) STT-движок в секцию «Голос» (после блока движка озвучки)
old = '''      <label>Скорость речи: <span id="stRateVal">0</span>
        <input type="range" id="stRate" min="-5" max="5" step="1">
      </label>
    </div>
    <label class="check-row">
      <input type="checkbox" id="stAutoTts">'''
new = '''      <label>Скорость речи: <span id="stRateVal">0</span>
        <input type="range" id="stRate" min="-5" max="5" step="1">
      </label>
      <label>Распознавание речи (микрофон)
        <select id="stSttEngine">
          <option value="auto">Авто (Whisper CUDA)</option>
          <option value="whisper">Whisper — универсальный</option>
          <option value="gigaam">GigaAM — русский, в 7 раз быстрее</option>
        </select>
      </label>
    </div>
    <label class="check-row">
      <input type="checkbox" id="stAutoTts">'''
assert s.count(old) == 1, "voice section"
s = s.replace(old, new)

# 2) wake-режим в настройках (рядом с автозапуском)
old = '''      <input type="checkbox" id="stAutostart">'''
new = '''      <input type="checkbox" id="stWakeAlways">
      <input type="checkbox" id="stAutostart">'''
assert s.count(old) == 1, "autostart"
s = s.replace(old, new)
# подпись автозапуска не трогаем, подпись wake добавим после чекбокса —
# найдём строку с текстом автозапуска
import re
m = re.search(r'(<input type="checkbox" id="stWakeAlways">\n)(\s*<span>[^<]*</span>\n)?', s)
# безопаснее: добавить подпись сразу после чекбокса, если рядом нет span
if "Спящий режим" not in s:
    s = s.replace(
        '<input type="checkbox" id="stWakeAlways">\n',
        '<input type="checkbox" id="stWakeAlways">\n'
        '      <span>🌙 Спящий режим: слушать «Рэйвен» из трея (нажми 🌙 в шапке, чтобы включить сейчас)</span>\n')
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("index.html: stSttEngine + stWakeAlways")

# 3) проект в настройках: рядом с брифинг-городом
p = "index.html"
s = io.open(p, encoding="utf-8").read()
old = '''    <label>Город для утреннего брифинга (пусто — без погоды)
      <input type="text" id="stBriefingCity" placeholder="Москва">
    </label>'''
new = old + '''
    <label>Активный проект (папка, файлы которой I.R. может читать)
      <input type="text" id="stProjectDir" placeholder="L:\\проекты\\MyProject">
    </label>
    <div class="grid2">
      <button id="stProjectClear">Очистить проект</button>
    </div>'''
assert s.count(old) == 1, "briefing city"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("index.html: проект в настройках")
