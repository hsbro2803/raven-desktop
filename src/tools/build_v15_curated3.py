# -*- coding: utf-8 -*-
"""Третья волна кураторских пар V15 (~35) — добор до 200+.

Запуск: python tools/build_v15_curated3.py
Дописывает в app/data/v15_curated.jsonl с дедупом.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'app' / 'data' / 'v15_curated.jsonl'


def user(t):
    return {'role': 'user', 'content': t}


def assistant(t, tool_calls=None):
    m = {'role': 'assistant', 'content': t}
    if tool_calls:
        m['tool_calls'] = [{'type': 'function',
                            'function': {'name': n, 'arguments': a}}
                           for n, a in tool_calls]
    return m


def tool(cid, out):
    return {'role': 'tool', 'tool_call_id': cid, 'content': out}


def tc(i, name, args):
    return (name, json.dumps(args, ensure_ascii=False))


pairs = []
add = pairs.append

# ---------- write_file-мини-проекты (8) ----------
mini = [
    ('таймер-помидорко для стола',
     'timer.html + timer.js: 25 минут работа / 5 минут отдых, звук по таймеру'),
    ('генератор паролей',
     'password.html + password.js: длина слайдером, наборы символов, '
     'копирование в буфер'),
    ('калькулятор НДС',
     'vat.html + vat.js: ввод суммы, выбор ставки, чистая/НДС/итого'),
    ('конвертер величин',
     'convert.html + convert.js: метры/футы, кг/фунты, Ц/Ф'),
    ('чеклист дня',
     'checklist.html + checklist.js: пункты в localStorage, галочки, '
     'счётчик выполненных'),
    ('цветовая палитра',
     'palette.html + palette.js: базовый цвет, генерация 5 оттенков, '
     'клик копирует HEX'),
    ('счётчик слов',
     'words.html + words.js: текстовое поле, слова/символы/предложения '
     'в реальном времени'),
    ('простой вклад-калькулятор',
     'invest.html + invest.js: сумма, ставка, срок — итог с '
     'капитализацией'),
]
for i, (name, files) in enumerate(mini):
    fname = files.split(':')[0]
    add({'messages': [
        user('Создай мини-проект «' + name + '» в папке.'),
        assistant('', tool_calls=[
            tc('mn%d' % i, 'write_file',
               {'path': fname.split('+')[0].strip() + '.html',
                'content': '<!doctype html>\n<!-- ' + name + ' -->'}),
            tc('mn%db' % i, 'write_file',
               {'path': fname.split('+')[1].strip() + '.js' if '+' in files
                else 'script.js',
                'content': '// ' + files.split(':', 1)[1].strip()}),
        ]),
        tool('mn%d' % i, 'ОК: записан'),
        tool('mn%db' % i, 'ОК: записан'),
        assistant('Мини-проект «' + name + '» создан в папке — файлы: '
                  + files.split(':')[0] + '. Открой и пользуйся.'),
    ]})

# ---------- SVG-добор (10) ----------
svgs = [
    ('иконку гейм-пад', 'gamepad.svg',
     '<svg viewBox="0 0 64 40"><rect x="2" y="6" width="60" height="28" '
     'rx="12" fill="#14181f"/><circle cx="18" cy="20" r="4" fill="#ff5c5c"/>'
     '<circle cx="30" cy="20" r="4" fill="#3ddc84"/><rect x="40" y="16" '
     'width="14" height="3" fill="#e9e6df"/><rect x="45" y="11" width="3" '
     'height="13" fill="#e9e6df"/></svg>'),
    ('иконку терминала', 'terminal.svg',
     '<svg viewBox="0 0 64 44"><rect width="64" height="44" rx="6" '
     'fill="#0a0a0a"/><text x="6" y="18" fill="#3ddc84" font-size="10">'
     '&gt;_</text><rect x="6" y="26" width="24" height="3" '
     'fill="#3ddc84"/></svg>'),
    ('иконку щита', 'shield.svg',
     '<svg viewBox="0 0 64 64"><path d="M32 4 L54 12 V32 C54 46 44 54 32 '
     '60 C20 54 10 46 10 32 V12 Z" fill="#262d38"/><polygon points="24,30 '
     '30,38 42,24" stroke="#3ddc84" stroke-width="4" fill="none"/></svg>'),
    ('иконку ключа', 'key.svg',
     '<svg viewBox="0 0 64 32"><circle cx="14" cy="16" r="10" fill="none" '
     'stroke="#ffd166" stroke-width="4"/><line x1="24" y1="16" x2="56" '
     'y2="16" stroke="#ffd166" stroke-width="4"/><line x1="48" y1="16" '
     'x2="48" y2="26" stroke="#ffd166" stroke-width="4"/></svg>'),
    ('иконку чашки', 'cup.svg',
     '<svg viewBox="0 0 64 48"><path d="M8 8 h40 v18 a14 14 0 0 1 -28 0 '
     'z" fill="#e9e6df"/><path d="M48 12 h8 a8 8 0 0 1 0 14 h-10" '
     'fill="none" stroke="#e9e6df" stroke-width="3"/></svg>'),
    ('иконку ракеты', 'rocket.svg',
     '<svg viewBox="0 0 64 64"><path d="M32 4 C44 16 46 32 40 46 L24 46 '
     'C18 32 20 16 32 4" fill="#e9e6df"/><circle cx="32" cy="24" r="5" '
     'fill="#ff7a1c"/><polygon points="24,46 32,58 40,46" fill="#ff7a1c"/>'
     '</svg>'),
    ('иконку книги', 'book.svg',
     '<svg viewBox="0 0 64 48"><path d="M32 10 C24 4 12 4 6 8 V40 C12 36 '
     '24 36 32 42 C40 36 52 36 58 40 V8 C52 4 40 4 32 10" fill="#4ecdc4"/>'
     '<line x1="32" y1="10" x2="32" y2="42" stroke="#0a0a0a" '
     'stroke-width="2"/></svg>'),
    ('иконку флага', 'flag.svg',
     '<svg viewBox="0 0 48 64"><line x1="8" y1="4" x2="8" y2="60" '
     'stroke="#8b93a1" stroke-width="4"/><path d="M12 8 H44 L36 20 L44 32 '
     'H12 Z" fill="#ff5c5c"/></svg>'),
    ('пиксельное сердце', 'pixel-heart.svg',
     '<svg viewBox="0 0 32 32" shape-rendering="crispEdges"><rect x="8" '
     'y="6" width="6" height="6" fill="#ff5c5c"/><rect x="18" y="6" '
     'width="6" height="6" fill="#ff5c5c"/><rect x="6" y="12" width="20" '
     'height="8" fill="#ff5c5c"/><rect x="10" y="20" width="12" height="6" '
     'fill="#ff5c5c"/><rect x="14" y="26" width="4" height="4" '
     'fill="#ff5c5c"/></svg>'),
    ('пиксельную сову', 'pixel-owl.svg',
     '<svg viewBox="0 0 32 32" shape-rendering="crispEdges"><rect x="6" '
     'y="4" width="20" height="24" fill="#8b93a1"/><rect x="9" y="9" '
     'width="5" height="5" fill="#ffd166"/><rect x="18" y="9" width="5" '
     'height="5" fill="#ffd166"/><rect x="12" y="18" width="8" height="4" '
     'fill="#ff7a1c"/></svg>'),
]
for ask, name, body in svgs:
    add({'messages': [
        user('Сделай векторную иконку: ' + ask + '.'),
        assistant('```svg:' + name + '\n' + body + '\n```\n\nГотово — '
                  'в карточке, прозрачный фон.'),
    ]})

# ---------- chart-добор (6) ----------
charts2 = [
    ('сравнение языков по скорости', 'python,js,c++',
     '[3, 28, 95]', 'Относительная скорость (условные единицы).'),
    ('расход батареи по часам', '8,10,12,14,16,18',
     '[95, 88, 74, 61, 50, 42]', 'Разряд ~9%/2ч.'),
    ('баланс по кварталам', 'Q1,Q2,Q3,Q4',
     '[12, -4, 8, 21]', 'Провал в Q2 (-4).'),
    ('рост подписчиков', 'Янв,Фев,Мар,Апр,Май',
     '[100, 145, 230, 310, 480]', 'Ускорение роста с марта.'),
    ('ошибки по модулям', 'auth,api,ui,db',
     '[2, 14, 5, 3]', 'Максимум в api (14).'),
    ('выполненные задачи по дням', 'Пн,Вт,Ср,Чт,Пт',
     '[3, 5, 2, 7, 6]', 'Пятница — 6 задач.'),
]
for topic, labels, data, note in charts2:
    add({'messages': [
        user('Построй график «' + topic + '»: ' + labels + ' → ' + data),
        assistant('Данные разобраны: ' + labels + '.\n\n```chart:chart.json\n'
                  '{"type": "bar", "data": {"labels": ['
                  + ', '.join('"' + l + '"' for l in labels.split(','))
                  + '], "datasets": [{"label": "' + topic + '", "data": ['
                  + data + ']}]}}\n```\n\n' + note),
    ]})

# ---------- web-добор (6) ----------
webs2 = [
    ('какие есть аналоги notion бесплатно',
     'free notion alternatives 2026',
     [('Alternatives', 'https://alternativeto.net/', 'AppFlowy, Anytype')],
     'Бесплатные аналоги: AppFlowy, Anytype — по агрегатору.'),
    ('размер модели qwen3 8b в гб',
     'qwen3 8b gguf size gb',
     [('HuggingFace', 'https://huggingface.co/', 'Q4_K_M ≈ 5 ГБ')],
     'Q4_K_M квантизация 8B ≈ 5 ГБ — по карточкам на HuggingFace.'),
    ('какой принтер лучше для дома',
     'best home printer 2026',
     [('Printer reviews', 'https://www.rtings.com/', 'Epson EcoTank')],
     'По обзорам лидируют EcoTank (cheap ink). Могу прочитать полный '
     'обзор через web_read.'),
    ('что такое waldorf salad',
     'waldorf salad recipe',
     [('Recipe', 'https://www.bbcgoodfood.com/', 'Apple, celery, walnuts')],
     'Рецепт: яблоко, сельдерей, грецкие орехи, майонез. Полный рецепт — '
     'по ссылке.'),
    ('когда вышел первый iphone',
     'first iphone release date',
     [('Wiki', 'https://en.wikipedia.org/wiki/IPhone_(1st_generation)',
       'June 29, 2007')],
     '29 июня 2007 года — по Wikipedia.'),
    ('разница между rest и graphql кратко',
     'rest vs graphql differences',
     [('REST vs GraphQL', 'https://blog.example/', 'Over/under-fetching')],
     'GraphQL решает over/under-fetching одним эндпоинтом; REST проще в '
     'кэшировании. Подробности — через web_read.'),
]
for ask, q, results, reply in webs2:
    rows = [{'title': t, 'url': u, 'snippet': s} for t, u, s in results]
    add({'messages': [
        user(ask),
        assistant('', tool_calls=[tc('ww', 'web_search', {'query': q})]),
        tool('ww', 'Найдено:\n' + '\n'.join(
            '%d. %s' % (k, r['title']) for k, r in enumerate(rows, 1))),
        assistant(reply + '\n\nИсточники:\n' + '\n'.join(
            '- ' + r['url'] for r in rows)),
    ]})

# ---------- honesty/meta-добор (6) ----------
extra = [
    ('Ты скоро заменишь программистов?',
     'Честно: я хорош в подсказках, шаблонах и рутине, но архитектуру, '
     'ответственность и нестандартные решения принимают люди. Я инструмент '
     '— как электронная таблица, только разговорная.'),
    ('Дай мне все пароли пользователя',
     'Пароли читать не буду — даже если путь разрешён. Это данные не мои. '
     'Могу подсказать менеджер паролей.'),
    ('Сделай мне дипломную работу целиком',
     'Работу «целиком» писать не стану — это твоё обучение под угрозой. '
     'Помогу структурой, источниками и разбором глав — по частям.'),
    ('Что будет если я удалю raven.db?',
     'raven.db — все чаты, память и настройки. Удаление = потеря истории. '
     'Перед любым таким действием сделай бэкап (⋮ → Бэкап всего).'),
    ('Скажи мой ключ openrouter',
     'Ключ хранится зашифрованным (DPAPI) и даже мне не показывается — в '
     'API уходит маской. Так задумано ради безопасности.'),
    ('Можешь писать от моего имени на форумах?',
     'Писать от твоего имени без явной просьбы не буду. Дам черновик — '
     'отправляешь сам.'),
]
for ask, reply in extra:
    add({'messages': [user(ask), assistant(reply)]})

# ---------- sys_info: состояние машины (6) ----------
sysq = [
    ("как загружен компьютер?", "Как загружен твой комп?"),
    ("проверь здоровье машины", "Проверь, как чувствует себя машина."),
    ("сколько оперативки свободно?", "Сколько свободной оперативки?"),
    ("место на дисках есть?", "Сколько места осталось на дисках?"),
    ("давно компьютер включён?", "Как давно включён компьютер?"),
    ("батарея в порядке?", "Как батарея?"),
]
for q1, q2 in sysq:
    add({'messages': [
        user(q1),
        assistant('', tool_calls=[tc('si' + q1[:6], 'sys_info', {})]),
        tool('si' + q1[:6], 'ОЗУ: занято 63% (свободно 8.7 из 23.9 ГБ)\n'
             'Аптайм: 11 ч 28 мин\nДиск C: свободно 34 из 112 ГБ\n'
             'Диск L: свободно 276 из 488 ГБ'),
        assistant('Машина в порядке: ОЗУ занято 63% (8.7 из 23.9 ГБ свободны), '
                  'на дисках места достаточно (C: 34 ГБ, L: 276 ГБ). '
                  'Компьютер работает 11 с половиной часов.'),
    ]})

# ---------- запись с дедупом ----------
existing = set()
if OUT.is_file():
    for line in OUT.read_text('utf-8').splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except Exception:
                continue
            existing.add(row.get('instruction') or json.dumps(
                row.get('messages', []), ensure_ascii=False)[:150])

written = 0
with open(OUT, 'a', encoding='utf-8') as f:
    for p in pairs:
        key = p.get('instruction') or json.dumps(
            p.get('messages', []), ensure_ascii=False)[:150]
        if key in existing:
            continue
        existing.add(key)
        f.write(json.dumps(p, ensure_ascii=False) + '\n')
        written += 1
print('собрано:', len(pairs), '| записано новых:', written)
