# -*- coding: utf-8 -*-
"""Датасет-пары волны 21: новые инструменты (музыка, 3D, миссии, хуки,
анализ таблиц) — чтобы после дообучения выбор инструмента был устойчивым.

Запуск: python tools/build_v16_tool_pairs.py
Дописывает в app/data/v15_curated.jsonl с дедупом (как build_v15_curated3).

Правила пар: у assistant пустой content + точные tool_calls (как их ждёт
llama-server --jinja), tool-ответ — правдоподобный текст результата,
финал — короткий человеческий ответ. Пары-уточнения (нет tool_calls)
учат НЕ дёргать инструмент при невалидных аргументах.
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

# ---------- generate_music (3) ----------
add({'messages': [
    user('Погенерируй какой-нибудь спокойный lo-fi для фона'),
    assistant('', [tc('m1', 'generate_music',
                      {'prompt': 'lo-fi hip hop beat, warm piano, soft '
                                 'drums, 80 bpm', 'seconds': 10})]),
    tool('m1', '🎧 Музыка ушла в фоновую очередь (MusicGen, локально). '
               'Готовый файл появится в артефактах, придёт уведомление.'),
    assistant('Поставил генерацию: тёплый lo-fi с пианино на 80 bpm, '
              '10 секунд. Сообщу, когда файл будет готов.'),
]})

add({'messages': [
    user('Мне нужна 25-секундная энергичная мелодия — драм-н-бейс'),
    assistant('', [tc('m2', 'generate_music',
                      {'prompt': 'energetic drum and bass, fast breakbeats, '
                                 'deep bassline, 170 bpm', 'seconds': 25})]),
    tool('m2', '🎧 Музыка ушла в фоновую очередь (MusicGen). Уведомлю, '
               'когда файл будет готов.'),
    assistant('Запустил: драм-н-бейс на 170 bpm, ровно 25 секунд. '
              'Файл появится в артефактах — уведомлю.'),
]})

add({'messages': [
    user('Сделай музыку: зимнее утро, пианино и струнные, неспешно'),
    assistant('Промпт для генератора пишется на английском — перевёл и '
              'запустил.', [tc('m3', 'generate_music',
                                {'prompt': 'calm winter morning, soft '
                                           'piano with strings, slow '
                                           'tempo, 70 bpm', 'seconds': 10})]),
    tool('m3', '🎧 Музыка ушла в фоновую очередь (MusicGen).'),
    assistant('Генерирую «зимнее утро»: мягкое пианино со струнными, '
              'медленный темп. Файл придёт в артефакты.'),
]})

# ---------- generate_3d (3 + 1 уточнение) ----------
add({'messages': [
    user('Смоделируй 3D-модель деревянного стула'),
    assistant('', [tc('d1', 'generate_3d',
                      {'prompt': 'a wooden chair, plain background, '
                                 'product shot', 'resolution': 256})]),
    tool('d1', '🧊 3D-модель готова: chair.glb, 22 244 вершины. '
               'Прикрепил вращающийся 3D-просмотр в чат.'),
    assistant('Готово — деревянный стул в 3D (chair.glb), сетка 256. '
              'Модель крутится мышью в чате и лежит в артефактах.'),
]})

add({'messages': [
    user('Тот же стул, но максимально детальный'),
    assistant('Поднимаю детальность сетки до максимума — будет дольше.',
              [tc('d2', 'generate_3d',
                  {'prompt': 'a wooden chair, plain background, product '
                             'shot', 'resolution': 320})]),
    tool('d2', '🧊 3D-модель готова (resolution 320). Файл в артефактах.'),
    assistant('Детальная версия готова: та же модель, но сетка 320 '
              'вместо 256. Смотрится плотнее, весит больше.'),
]})

add({'messages': [
    user('Вот скриншот из чата — сделай из этой картинки 3D-модель'),
    assistant('', [tc('d3', 'generate_3d',
                      {'image_path': 'artifacts/screenshots/'
                                     'shot_20261108_1030.png'})]),
    tool('d3', '🧊 3D-модель из картинки готова: mesh.glb. '
               'Просмотр прикреплён в чат.'),
    assistant('Из скриншота вышел mesh.glb — вращайте в чате. '
              'Если хочется детальнее — скажите, подниму resolution.'),
]})

add({'messages': [
    user('Сделай мне что-нибудь в 3D'),
    assistant('С удовольствием. Что смоделировать? Дайте описание словами '
              '(например «красный спортивный автомобиль») или путь к '
              'картинке — соберу 3D-модель из неё.'),
]})

# ---------- миссии (4 + 1 уточнение) ----------
add({'messages': [
    user('Каждое утро в 9:00 собирай сводку новостей по llama.cpp и '
         'записывай в файл summary.md в папке заметок'),
    assistant('', [tc('s1', 'mission_schedule',
                      {'text': 'Собери сводку свежих новостей по llama.cpp '
                               'и запиши в L:\\заметки\\summary.md',
                       'time': '09:00', 'days': 'daily'})]),
    tool('s1', '🎭 Миссия #7 поставлена: ежедневно в 09:00. Результат '
               'придёт в беседу «Миссии» и уведомлением.'),
    assistant('Миссия стоит: каждое утро в 9:00 соберу новости по '
              'llama.cpp и допишу summary.md. О результатах уведомлю.'),
]})

add({'messages': [
    user('По будням в 18:30 проверяй папку Загрузки и пересказывай, что '
         'там новое'),
    assistant('', [tc('s2', 'mission_schedule',
                      {'text': 'Проверь папку C:\\Users\\владелец\\Downloads '
                               'и перечисли, какие файлы появились за день',
                       'time': '18:30', 'days': 'пн,вт,ср,чт,пт'})]),
    tool('s2', '🎭 Миссия #8 поставлена: пн–пт в 18:30.'),
    assistant('Готово: по будням в 18:30 посмотрю Загрузки и перескажу '
              'новое. В выходные — тихо.'),
]})

add({'messages': [
    user('Какие миссии у меня стоят?'),
    assistant('', [tc('s3', 'mission_list', {})]),
    tool('s3', 'Миссии:\n1. [daily 09:00] Собери сводку свежих новостей '
               'по llama.cpp…\n2. [пн,вт,ср,чт,пт 18:30] Проверь папку '
               'Downloads…'),
    assistant('Две активные: сводка llama.cpp — каждое утро в 9:00, и '
              'проверка Загрузок — по будням в 18:30. Хотите что-то '
              'поменять или снять?'),
]})

add({'messages': [
    user('Миссия 3 больше не нужна, убери её'),
    assistant('', [tc('s4', 'mission_delete', {'id': 3})]),
    tool('s4', 'Миссия #3 удалена.'),
    assistant('Снял миссию #3 — больше не напомнит.'),
]})

add({'messages': [
    user('Поставь миссию на 25:70 — пусть сделает зарядку'),
    assistant('25:70 — такого времени нет: часы до 23, минуты до 59. '
              'Скажите корректное время (например 07:30), и я поставлю '
              'миссию.'),
]})

# ---------- хуки (5 + 1 уточнение) ----------
add({'messages': [
    user('Когда Raven запустится — напомни мне размяться'),
    assistant('', [tc('h1', 'hook_set',
                      {'event': 'startup', 'action': 'notify',
                       'action_text': 'Пора размяться — 5 минут разминки',
                       'cooldown_min': 120})]),
    tool('h1', '🪝 Хук #2 поставлен: startup → notify (кулдаун 120 мин).'),
    assistant('Хук стоит: при каждом запуске Raven напомнит размяться, '
              'но не чаще раза в два часа.'),
]})

add({'messages': [
    user('Следи за папкой C:\\Отчёты: как только появится новый файл — '
         'скажи мне сразу'),
    assistant('', [tc('h2', 'hook_set',
                      {'event': 'folder_change', 'action': 'notify',
                       'action_text': 'В «C:\\Отчёты» появился новый файл',
                       'match': 'C:\\Отчёты', 'cooldown_min': 10})]),
    tool('h2', '🪝 Хук #3 поставлен: folder_change C:\\Отчёты → notify '
               '(кулдаун 10 мин).'),
    assistant('Слежу за «C:\\Отчёты»: новый файл — сразу тост. Между '
              'срабатываниями минимум 10 минут, чтобы не засыпать '
              'уведомлениями.'),
]})

add({'messages': [
    user('Если в папке Договоры появится файл — запомни, что я его ждал'),
    assistant('', [tc('h3', 'hook_set',
                      {'event': 'folder_change', 'action': 'memory',
                       'action_text': 'Владелец ждал файл в папке '
                                      '«Договоры» — файл появился',
                       'match': 'C:\\Договоры'})]),
    tool('h3', '🪝 Хук #4 поставлен: folder_change C:\\Договоры → memory.'),
    assistant('Сделано: как только в «Договорах» появится файл, я запишу '
              'в память, что вы его ждали — и буду учитывать.'),
]})

add({'messages': [
    user('Если какой-то инструмент упадёт с ошибкой сети — сразу повтори '
         'задание заново'),
    assistant('', [tc('h4', 'hook_set',
                      {'event': 'tool_error', 'action': 'mission',
                       'action_text': 'Повтори инструмент, который упал с '
                                      'ошибкой сети',
                       'match': 'сеть', 'cooldown_min': 15})]),
    tool('h4', '🪝 Хук #5 поставлен: tool_error (match «сеть») → mission '
               '(кулдаун 15 мин).'),
    assistant('Настроил: при ошибке сети у любого инструмента я запущу '
              'повтор как отдельный ход. Кулдаун 15 минут — без '
              'шторма повторов.'),
]})

add({'messages': [
    user('Сделай хук: когда наступит ночь — включи ночник'),
    assistant('Такого события у хуков нет: они срабатывают на startup '
              '(запуск Raven), tool_error (ошибка инструмента) и '
              'folder_change (новые файлы в папке). «Включить ночник» я '
              'тоже не умею — нет такого инструмента. Ближе всего миссия '
              'по расписанию: поставлю на нужное время уведомление. '
              'Сделать?'),
]})

add({'messages': [
    user('Покажи, какие хуки активны'),
    assistant('', [tc('h5', 'hook_list', {})]),
    tool('h5', 'Хуки:\n2. [startup → notify, кулдаун 120] Пора размяться…'
               '\n3. [folder_change C:\\Отчёты → notify]'),
    assistant('Два активных: напоминание о разминке при запуске и '
              'слежка за «C:\\Отчёты». Список можно посмотреть и в '
              'настройках.'),
]})

add({'messages': [
    user('Хук 2 удали'),
    assistant('', [tc('h6', 'hook_delete', {'id': 2})]),
    tool('h6', 'Хук #2 удалён.'),
    assistant('Убрал хук #2 — при запуске больше не напомню про '
              'разминку.'),
]})

# ---------- analyze_table (2) ----------
add({'messages': [
    user('Проанализируй L:\\данные\\sales.csv — что там по цифрам?'),
    assistant('', [tc('t1', 'analyze_table',
                      {'path': 'L:\\данные\\sales.csv'})]),
    tool('t1', 'Таблица: 120 строк × 6 колонок. Колонки: месяц (текст), '
               'выручка (число, среднее 84 200, мин 51 300, макс 132 900), '
               'расходы, прибыль, регион (топ: Север 45%), менеджер. '
               'Дубликатов нет, пропуски: расходы — 2 шт.'),
    assistant('Кратко по sales.csv: 120 строк за месяцы и регионы. '
              'Средняя выручка 84 200, лучший месяц — 132 900. '
              'Прибыль сильнее всего коррелирует с выручкой. Могу '
              'построить график по месяцам — сказать «сделай график»?'),
]})

add({'messages': [
    user('Какие колонки в L:\\данные\\клиенты.xlsx'),
    assistant('', [tc('t2', 'analyze_table',
                      {'path': 'L:\\данные\\клиенты.xlsx',
                       'max_columns': 10})]),
    tool('t2', 'Таблица: 340 строк × 8 колонок: id, имя, телефон, '
               'email, город, сегмент, оборот, последний_контакт.'),
    assistant('В клиенты.xlsx восемь колонок: id, имя, телефон, email, '
              'город, сегмент, оборот и последний контакт — 340 строк.'),
]})

# ---------- запись с дедупом (как в build_v15_curated3) ----------
existing = set()
if OUT.exists():
    with open(OUT, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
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
