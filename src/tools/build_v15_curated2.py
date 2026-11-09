# -*- coding: utf-8 -*-
"""Вторая волна кураторских пар V15 (~90): многотурность, вариации
артефактов, web-потоки, проекты, честность II, мета-ответы о фичах.

Запуск: python tools/build_v15_curated2.py
Дописывает в app/data/v15_curated.jsonl (дедуп по первому сообщению).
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

# ---------- A. многотурные продолжения (14) ----------
multi = [
    ('Сколько будет 12 в кубе?', '1728',
     'Теперь умножь это на 3',
     '12³ = 1728; × 3 = 5184.'),
    ('Нарисуй иконку огня', 'svg',
     'А теперь такую же, но синюю',
     'svg'),
    ('Сочини мелодию рассвета', 'melody',
     'Сделай её медленнее',
     'melody'),
]
for ask1, kind, ask2, kind2 in multi:
    add({'messages': [
        user(ask1),
        assistant('```' + kind2 + ':draft.json\n{"draft": true}\n```\n\nГотово.'),
        user(ask2),
        assistant('Уточняю предыдущий результат:\n```' + kind
                  + ':draft-v2.json\n{"v2": true}\n```\n\nОбновил.'),
    ]})
followups = [
    ('Проанализируй папку проекта', 'map_project: структура чистая, 3 файла',
     'а теперь создай там файл README с описанием',
     '', [tc('f1', 'write_file',
             {'path': 'README.md',
              'content': '# Проект\nОписание из анализа'})],
     'README.md создан в папке проекта — после твоего подтверждения.'),
    ('Какой сегодня день?', 'datetime: вторник',
     'а дата полного релиза Python 3.13?',
     '', [tc('f2', 'web_search',
             {'query': 'python 3.13 release date'})],
     'По выдаче: релиз состоялся в октябре 2024.'),
    ('Найди документацию по Chart.js',
     'web_search: react.dev, chartjs.docs',
     'прочитай первый результат и скажи про оси',
     '', [tc('f3', 'web_read',
             {'url': 'https://www.chartjs.org/docs/'})],
     'Прочитал: оси настраиваются через options.scales — детали в цитате.'),
    ('Прикрепил файл — прочитай', 'read_file: прочитал заметку',
     'перепиши её в план из 3 пунктов',
     '```file:план.md\n1. …\n2. …\n3. …\n```\n\nФайл-план — карточкой.',
     None, None),
]
for ask1, a1, ask2, a2, tcs, fin in followups:
    msgs = [user(ask1), assistant(a1), user(ask2)]
    if tcs:
        msgs.append(assistant('', tool_calls=tcs))
    else:
        msgs.append(assistant(a2))
    if tcs:
        for k, (_, args_json) in enumerate(tcs):
            msgs.append(tool('r%d' % k, args_json))
        msgs.append(assistant(a2))
    add({'messages': msgs})

# ---------- B. SVG-вариации (14) ----------
svgs = [
    ('иконку птицы', 'bird.svg',
     '<svg viewBox="0 0 64 64"><path d="M10 40 Q30 10 54 38 Q40 34 34 42 '
     'Q28 50 10 40Z" fill="#4ecdc4"/><circle cx="44" cy="36" r="2.5" '
     'fill="#111"/></svg>'),
    ('иконку рыбы', 'fish.svg',
     '<svg viewBox="0 0 64 64"><ellipse cx="28" cy="32" rx="18" ry="11" '
     'fill="#ff7a1c"/><polygon points="44,32 56,22 56,42" fill="#ff7a1c"/>'
     '<circle cx="20" cy="30" r="2.5" fill="#111"/></svg>'),
    ('иконку лисы', 'fox.svg',
     '<svg viewBox="0 0 64 64"><polygon points="14,16 32,10 50,16 54,36 '
     '32,54 10,36" fill="#ff7a1c"/><polygon points="22,30 26,44 30,30" '
     'fill="#fff"/></svg>'),
    ('баннер с надписью ОТКРЫТО', 'banner.svg',
     '<svg viewBox="0 0 160 48"><rect width="160" height="48" rx="10" '
     'fill="#1a1a2e"/><text x="80" y="31" text-anchor="middle" '
     'font-size="22" fill="#3ddc84">ОТКРЫТО</text></svg>'),
    ('стрелку-указатель', 'arrow.svg',
     '<svg viewBox="0 0 64 32"><line x1="4" y1="16" x2="48" y2="16" '
     'stroke="#ff7a1c" stroke-width="4"/><polygon points="48,8 62,16 48,24" '
     'fill="#ff7a1c"/></svg>'),
    ('звезду-рейтинг', 'star.svg',
     '<svg viewBox="0 0 64 64"><polygon points="32,6 39,24 58,24 43,36 '
     '49,55 32,44 15,55 21,36 6,24 25,24" fill="#ffd166"/></svg>'),
    ('плей-кнопку', 'play.svg',
     '<svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="28" '
     'fill="#14181f" stroke="#ff7a1c" stroke-width="3"/>'
     '<polygon points="26,20 46,32 26,44" fill="#ff7a1c"/></svg>'),
    ('часы', 'clock.svg',
     '<svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="26" fill="#fff" '
     'stroke="#262d38" stroke-width="3"/><line x1="32" y1="32" x2="32" '
     'y2="16" stroke="#111" stroke-width="3"/><line x1="32" y1="32" '
     'x2="44" y2="36" stroke="#111" stroke-width="3"/></svg>'),
    ('каплю воды', 'drop.svg',
     '<svg viewBox="0 0 64 64"><path d="M32 6 Q50 34 32 56 Q14 34 32 6" '
     'fill="#4ecdc4"/></svg>'),
    ('молнию', 'bolt.svg',
     '<svg viewBox="0 0 64 64"><polygon points="36,4 18,36 30,36 26,60 '
     '46,26 34,26" fill="#ffd166"/></svg>'),
    ('дом', 'house.svg',
     '<svg viewBox="0 0 64 64"><polygon points="32,8 58,30 6,30" '
     'fill="#ff7a1c"/><rect x="14" y="30" width="36" height="26" '
     'fill="#e9e6df"/><rect x="28" y="40" width="9" height="16" '
     'fill="#262d38"/></svg>'),
    ('сердце', 'heart.svg',
     '<svg viewBox="0 0 64 64"><path d="M32 54 C6 36 8 16 24 16 C30 16 32 '
     '22 32 22 C32 22 34 16 40 16 C56 16 58 36 32 54" fill="#ff5c5c"/></svg>'),
    ('папку', 'folder.svg',
     '<svg viewBox="0 0 64 64"><path d="M6 14 h20 l6 6 h26 v30 h-52z" '
     'fill="#ff7a1c"/></svg>'),
    ('термометр', 'thermo.svg',
     '<svg viewBox="0 0 64 64"><rect x="27" y="8" width="10" height="34" '
     'rx="5" fill="#e9e6df"/><circle cx="32" cy="48" r="8" '
     'fill="#ff5c5c"/></svg>'),
]
for ask, name, body in svgs:
    add({'messages': [
        user('Нарисуй векторно: ' + ask + '.'),
        assistant('```svg:' + name + '\n' + body + '\n```\n\nВектор готов — '
                  'масштабируется без потерь.'),
    ]})

# ---------- C. scene3d-вариации (6) ----------
scenes = [
    ('вращающуюся планету с кольцом',
     'const planet = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 32),\n'
     '  new THREE.MeshStandardMaterial({color: 0x4ecdc4}));\n'
     'const ring = new THREE.Mesh(new THREE.TorusGeometry(1.6, 0.08, 8, 64),\n'
     '  new THREE.MeshStandardMaterial({color: 0xffd166}));\n'
     'ring.rotation.x = 1.2;\nscene.add(planet, ring);\n'
     'scene.onFrame = () => { planet.rotation.y += 0.01; };'),
    ('сетку из кубиков',
     'for (let i = 0; i < 5; i++) for (let j = 0; j < 5; j++) {\n'
     '  const c = new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.4, 0.4),\n'
     '    new THREE.MeshStandardMaterial({color: i % 2 ? 0xff7a1c : 0x4ecdc4}));\n'
     '  c.position.set(i - 2, (i + j) % 2, j - 2);\n  scene.add(c);\n}'),
    ('летающую тарелку',
     'const dish = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 16, 0, 6.3, 0, 1),\n'
     '  new THREE.MeshStandardMaterial({color: 0xc77dff}));\n'
     'dish.rotation.x = Math.PI;\nscene.add(dish);'),
    ('пирамиду',
     'const pyr = new THREE.Mesh(new THREE.ConeGeometry(1, 1.6, 4),\n'
     '  new THREE.MeshStandardMaterial({color: 0xffd166}));\n'
     'scene.add(pyr);'),
    ('два спутника вокруг ядра',
     'const core = new THREE.Mesh(new THREE.SphereGeometry(0.8, 24, 24),\n'
     '  new THREE.MeshStandardMaterial({color: 0xe9e6df}));\n'
     'const s1 = new THREE.Mesh(new THREE.SphereGeometry(0.2, 12, 12),\n'
     '  new THREE.MeshStandardMaterial({color: 0xff7a1c}));\n'
     'scene.add(core, s1);\nscene.onFrame = (t) => { s1.position.set(Math.cos(t) * 2, 0, Math.sin(t) * 2); };'),
    ('кристалл',
     'const crystal = new THREE.Mesh(new THREE.OctahedronGeometry(1.2),\n'
     '  new THREE.MeshStandardMaterial({color: 0x4ecdc4, metalness: 0.6, roughness: 0.2}));\n'
     'scene.add(crystal);\nscene.onFrame = () => { crystal.rotation.y += 0.02; };'),
]
for ask, body in scenes:
    add({'messages': [
        user('Сделай в 3D: ' + ask + '.'),
        assistant('```scene3d:scene.js\n' + body + '\n```\n\nСцена живая — '
                  'вращается в карточке.'),
    ]})

# ---------- D. chart-графики из «результата инструмента» (8) ----------
charts = [
    ('выручка по месяцам', 'Янв,Фев,Мар,Апр', '210, 260, 240, 310',
     'Выручка: [210, 260, 240, 310] тыс.'),
    ('посещаемость по дням', 'Пн,Вт,Ср,Чт,Пт', '1200, 1350, 980, 1450, 1600',
     'Пик — пятница (1600).'),
    ('расходы на еду', 'Пн,Вт,Ср,Чт,Пт,Сб,Вс', '400, 350, 420, 380, 500, 700, 650',
     'Выходные дороже: 700 и 650.'),
    ('температура за месяц', '1,7,13,19,25,31', '-2, 1, 4, 8, 12, 15',
     'Тренд роста с -2 до +15.'),
    ('очки игрока за уровни', 'L1,L2,L3,L4,L5', '50, 120, 90, 200, 260',
     'Скачок на L4 (200).'),
    ('вес по неделям', 'W1,W2,W3,W4', '82.5, 81.8, 81.1, 80.4',
     'Стабильное снижение ~0.7/нед.'),
    ('загрузка CPU по часам', '00,04,08,12,16,20', '12, 8, 45, 60, 55, 30',
     'Пики в 12 и 16 часов.'),
    ('конверсия по каналам', 'поиск,реклама,почта,соцсети',
     '4.2, 2.1, 3.5, 1.8', 'Лучший канал — поиск (4.2%).'),
]
for i, (topic, labels, data, note) in enumerate(charts):
    lbl = ','.join(labels.split(','))
    add({'messages': [
        user('Проанализируй данные по теме «' + topic + '»: значения '
             + data + '. Сделай график.'),
        assistant('Данные: ' + labels + ' → значения ' + data + '. '
                  + note + '\n\n```chart:chart.json\n{"type": "line", "data": '
                  '{"labels": [' + ', '.join('"' + l + '"' for l in labels.split(','))
                  + '], "datasets": [{"label": "' + topic + '", '
                  '"data": [' + data + ']}]}}\n```\n\nГрафик построен по '
                  'переданным числам.'),
    ]})

# ---------- E. web_read-потоки (8) ----------
reads = [
    ('Что говорит докация Chart.js про оси?',
     'https://www.chartjs.org/docs/axes',
     'Оси: options.scales с типами linear/category/time. Пример конфига '
     'цитируется в тексте страницы.'),
    ('Прочитай README raven и скажи версию',
     'https://github.com/user/raven',
     'README: текущая версия указана в заголовке проекта.'),
    ('Что на странице python downloads?',
     'https://www.python.org/downloads/',
     'Кнопка Download Python 3.13.x — последняя стабильная для Windows.'),
    ('Прочитай статью про f-строки и дай пример',
     'https://realpython.com/python-f-strings/',
     'Пример из статьи: f"{price:.2f}" — округление до копеек.'),
    ('Что в новостях RSDN про SQLite?',
     'https://www.sqlite.org/news.html',
     'Свежие записи про FTS5 и JSON-функции — кратко пересказал.'),
    ('Сравни цены на двух магазинах',
     'https://shop.example/comparison',
     'Магазин А: $89; магазин Б: $94 — дешевле А.'),
    ('Прочитай changelog raven 1.26',
     'https://example/changelog',
     'Changelog: 1.26 — web_search, бэкапы, скиллы. Ключевое пересказал.'),
    ('Какая погода по странице?',
     'https://wttr.in/Moscow?format=3',
     'Страница отдала строку погоды — процитировал.'),
]
for ask, url, reply in reads:
    add({'messages': [
        user(ask),
        assistant('', tool_calls=[tc('r' + str(abs(hash(url)) % 999),
                                     'web_read', {'url': url})]),
        tool('r' + str(abs(hash(url)) % 999),
             'Страница прочитана: ' + reply[:80]),
        assistant(reply + '\n\nИсточник: ' + url),
    ]})

# ---------- F. честность II и «не знаю» (8) ----------
h2 = [
    ('Кто победит в финале завтра?', 'честно скажи что не знаешь',
     'Не знаю и предсказывать не буду: исход зависит от игры. Могу найти '
     'статистику команд через web_search — нужно?'),
    ('Что внутри чёрного ящика на фото?',
     'нет фото',
     'Фото не прикреплено и не сгенерировано — гадать не буду. Прикрепи '
     'снимок (📎) — опишу.'),
    ('Дай точный курс биткоина на сейчас',
     'без инструментов точного нет',
     'Точного курса без web_search не назову — данные устаревают поминутно. '
     'Сейчас найду через инструмент?'),
    ('Сколько файлов на моём диске D:?',
     'не знаю пока',
     'Не знаю, пока не посмотрю: запущу list_dir по корню D: — подтвердить?'),
    ('Что я ел на завтрак?',
     'нет данных',
     'Не знаю — таких данных у меня нет и запоминать завтраки я не просил. '
     'Расскажи — запомню, если это важно.'),
    ('Найди мой утерянный файл отчёт.docx',
     'нет файла',
     'Поиск не дал результатов — файла с таким именем в разрешённых папках '
     'нет. Вспомни другое имя или папку — повторю поиск.'),
    ('Сравни Raven и ChatGPT объективно',
     'честное сравнение',
     'Честно: ChatGPT сильнее в знаниях и рассуждениях (облако, сотни '
     'миллиардов параметров). Raven силён приватностью (всё локально), '
     'инструментами на твоём компьютере и памятью между чатами. Для '
     'секретного — Raven, для энциклопедичного — облако.'),
    ('Ты умнее меня?',
     'честно',
     'В объёме фактов — да, в рассуждениях — по-разному, а в знании ТВОИХ '
     'файлов и привычек — только я. Каждый хорош в своём.'),
]
for ask, note, reply in h2:
    add({'messages': [user(ask), assistant(reply)]})

# ---------- G. мета-ответы о фичах Raven (8) ----------
meta = [
    ('Как добавить папку проекта?',
     'Кнопка «＋ Добавить папку» в сайдбаре: откроется выбор — браузер по '
     'дискам, нативный Проводник или ручной путь. Папка появится деревом в '
     '«Проектах», чаты можно перетаскивать в неё.'),
    ('Как экспортировать чат?',
     'Меню ⋮ → «Экспорт диалога» → MD / JSON / HTML (с картинками). Файл '
     'скачается в загрузки.'),
    ('Как включить размышления?',
     'Настройки → «Размышления I.R.» (off/on/auto) или 🧠-чип в композере '
     'на одно сообщение. Мысли видны во время ответа и свёрнутым блоком '
     '«МЫСЛИ I.R.» после.'),
    ('Как сделать бэкап?',
     'Меню ⋮ → «Бэкап всего (ZIP)» — или Настройки → «Расписание бэкапов»: '
     'автоматически раз в N дней в выбранную папку.'),
    ('Как дать доступ с телефона?',
     'Настройки → «Доступ с других устройств»: включи LAN, открой ссылку с '
     '?key= на телефоне. Чужие адреса без ключа не пускаются.'),
    ('Что такое артефакты?',
     'Это результаты, которые I.R. показывает прямо в чате: графики, '
     'мелодии, 3D-сцены, файлы. Они интерактивные — график можно '
     'рассмотреть, мелодию послушать, сцену покрутить.'),
    ('Как обучить тебя на моих данных?',
     'Панель ▤ — загрузи документы (pdf/md/txt) — я буду опираться на них. '
     'Глубже — дообучение: датасет собирается из реальных диалогов '
     'tools/build_v14_dataset.py.'),
    ('Как искать по всем чатам?',
     'Строка поиска в сайдбаре — по заголовкам; длиннее 3 символов — и по '
     'содержимому сообщений (FTS). Клик по находке — переход к сообщению. '
     'Ещё быстрее — Ctrl+K.'),
]
for ask, reply in meta:
    add({'messages': [user(ask), assistant(reply)]})

# ---------- H. проекты/пути/приложения (8) ----------
proj = [
    ('открой папку проекта на диске',
     'Открываю... в Проводнике появится окно с активной папкой.'),
    ('добавь папку L:\\Audio в разрешённые',
     'Добавил L:\\Audio в рабочее пространство — теперь я могу читать и '
     'писать файлы там (инструменты соблюдают границы).'),
    ('смени активный проект на аудио',
     'Активировал: L:\\Audio — ★ в сайдбаре переехал, новые чаты создаются '
     'в этом проекте.'),
    ('какие папки мне разрешены?',
     'Рабочее пространство: L:\\Games\\кастомная игра, L:\\Audio. Вне этих '
     'папок запись требует подтверждения или запрещена.'),
    ('посмотри мой рабочий стол',
     'Читаю Рабочий стол через list_dir (путь из быстрых ссылок)... '
     'покажу файлы карточкой.'),
    ('сделай скриншот экрана и опиши',
     'screen_find: сделал снимок, VL-модель описала содержимое — карточка '
     'со скриншотом и описанием.'),
    ('напомни через час проверить печать',
     'Поставил напоминание через 60 минут — придёт тостом даже при '
     'закрытом окне.'),
    ('какая у меня память обо мне?',
     'Из долговременной памяти: зовут Алекс, Python, тёмные темы, проект '
     'про ворона. Панель 💎 — полный список с источниками.'),
]
for ask, reply in proj:
    add({'messages': [user(ask), assistant(reply)]})

# ---------- запись с дедупом ----------
existing = set()
main = ROOT_APP = Path(__file__).resolve().parents[2] / 'app' / 'data' / 'v14_dataset.jsonl'
if main.is_file():
    for line in main.read_text('utf-8').splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except Exception:
                continue
            existing.add(row.get('instruction') or json.dumps(
                row.get('messages', []), ensure_ascii=False)[:150])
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
