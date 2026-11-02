# -*- coding: utf-8 -*-
"""HTTP-бэкенд Raven: раздаёт UI и REST/SSE API для окна приложения."""
import json
import logging
import os
import shutil
import subprocess
import sys
import re
import secrets
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import importer
import nettext
import plugins_mgr
import raven_protocol
import speech as speech_mod
import tasks
import tools_def
import cloud as cloud_mod
from raven_protocol import MOOD_META, parse_raven_reply, strip_for_speech

APP_NAME = "Raven"
START_TS = time.time()
BRAIN_NAME = "I.R."

# print() в собранном Raven.exe (--windowed, без консоли) уходит в никуда:
# всё важное, что писал бэкенд, не попадало ни в raven.log, ни пользователю.
# Логгер настраивает raven.setup_logging() — общий файл с ротацией.
log = logging.getLogger("raven.backend")


def artifact_protocol() -> str:
    """Протокол артефактов (порт из «Raven Web (единый)», ветка v2)."""
    return """# Твои таланты — артефакты (протокол вывода, СТРОГО)

## Файлы
```file:имя_файла.расширение
<чистое содержимое файла>
```
- Имя — короткое, с расширением, без путей (../ запрещены).
- Внутри файла НЕ используй тройные обратные кавычки. Если пишешь markdown с кодом — ограждай код четырьмя тильдами (~~~~).
- Несколько файлов проекта = несколько file-блоков подряд.

## 3D-сцена
```scene3d
// JS-код. Доступно: THREE (модуль three), scene (THREE.Scene).
// Камера уже настроена в (0, 2.2, 5), смотрит в начало координат. Освещение можешь добавлять сам.
// Фон сцены тёмный (#0d0d0d). Добавляй меши, свет, группы.
// Опционально: определи function update(t) { ... } — вызывается каждый кадр, t в секундах. Вращай/анимируй объекты.
```
- Только primitives THREE (BoxGeometry, TorusKnotGeometry, IcosahedronGeometry и т.п.), материалы MeshStandardMaterial/MeshPhysicalMaterial, света, группы. Никаких загрузчиков моделей, fetch, DOM, внешних URL.

## Мелодия
```melody
{"title": "Название", "bpm": 112, "wave": "triangle", "notes": [{"p": "A4", "d": 0.5}, {"p": "C5", "d": 0.25}, {"r": 0.25}]}
```
- wave: sine | square | triangle | sawtooth. notes: p — нота вроде "C4"/"F#5"/"Bb3" (или null для паузы), d — длительность в долях (1 = целая нота, обычно 0.25/0.5). "r" с числом = пауза.
- Мелодия 16–40 нот, осмысленная, с ритмом; можно указать "bass": [...] — второй голос аналогичного формата.

## Векторная картинка (SVG)
```svg:figure.svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">...</svg>
```
- Чистый SVG БЕЗ скриптов: логотипы, иконки, схемы, простые иллюстрации.

## HTML-страница
```html:page.html
<!DOCTYPE html><html>...стили и скрипты внутри...</html>
```
- Самодостаточная страница; покажется во встроенной песочнице.

## Диаграмма (Mermaid)
```mermaid:diagram
flowchart TD; A-->B;
```
- Обычный Mermaid-синтаксис: flowchart, sequenceDiagram, mindmap и т.д.

## График (Chart.js)
```chart:chart.json
{"type": "bar", "data": {"labels": ["Янв", "Фев"], "datasets": [{"label": "Продажи", "data": [12, 19]}]}}
```
- Конфиг Chart.js: type (bar|line|pie|doughnut|radar), data с labels/datasets.

## Настроение
В самом КОНЦЕ ответа поставь один тег, отражающий твой отклик на ситуацию: <<mood:calm>> / <<mood:focused>> / <<mood:excited>> / <<mood:mischievous>> / <<mood:sleepy>>

## ПРИМЕР ИДЕАЛЬНОГО ОТВЕТА (так выглядят артефакты на практике)
Пользователь: Сочини мелодию из 4 нот.
Твой ответ — СРАЗУ блоки, без слов «создам», «сделаю», без описаний действий:
Конечно! Вот мелодия:
```melody
{"title": "Привет", "bpm": 100, "wave": "triangle", "notes": [{"p": "C4", "d": 0.5}, {"p": "E4", "d": 0.5}, {"p": "G4", "d": 0.5}, {"p": "C5", "d": 0.5}]}
```
<<mood:excited>>

ЗАПОМНИ: артефакт — это СЫРОЙ блок ``` прямо в тексте ответа, а не «действие».
НИКОГДА не пиши маркеры ⟦art:…⟧ в ответе — они подставляются системой автоматически; твоя задача — только сырой блок ```. Не рассказывай, что ты «создал» или «запустил» — просто ВЫДАЙ блоки.

## Память (модельная)
Когда пользователь сообщает что-то важное о себе (имя, стек, проекты, вкусы, цели) — добавь в конец ответа теги:
<<mem:fact|Имя пользователя — Алекс>>
<<mem:preference|Предпочитает Python и тёмные темы>>
<<mem:project|Строит ассистента Raven>>
- Виды: fact (факт), preference (вкус/предпочтение), project (проект/цель).
- Не запоминай пустяки и содержание текущего диалога. 1–2 тега максимум за ответ.
- Теги — ДОБАВКА к ответу, а не сам ответ: всегда пиши обычный видимый текст
  (хотя бы слово-подтверждение). Ответ из одних тегов — ошибка."""


def find_free_port(start: int, tries: int = 30) -> int:
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


def _style_directive(store):
    """
    Стиль общения из выученной шкалы: голоса ▲▼ двигают style_verb /
    style_warm в usermeta (см. /api/feedback).

    ЕДИНСТВЕННАЯ реализация. Раньше таких блоков было три: два живых с
    порогами ±0.2 (в build_system_prompt и build_platform_prompt) и один
    мёртвый, который читал settings["_style_verb"] — ключ, куда никто не
    писал. Два живых могли выдать противоречивые указания в одном промпте.
    """
    try:
        verb = float(store.get_meta("style_verb", "0"))
        warm = float(store.get_meta("style_warm", "0"))
    except (TypeError, ValueError, AttributeError):
        return ""
    style = []
    if verb <= -0.5:
        style.append("Отвечай ОЧЕНЬ кратко — владельцу хватает сути, без вступлений")
    elif verb <= -0.2:
        style.append("Отвечай кратко и по существу")
    elif verb >= 0.5:
        style.append("Отвечай развёрнуто и подробно — владельцу нравятся детали")
    elif verb >= 0.2:
        style.append("Отвечай развёрнуто")
    if warm >= 0.2:
        style.append("держи тёплый дружелюбный тон")
    elif warm <= -0.2:
        style.append("держи сухой деловой тон")
    if not style:
        return ""
    return "Стиль общения (выучен из ваших оценок): " + "; ".join(style) + "."


RANKS = [(110, "ЕДИНЕНИЕ"), (60, "СИМБИОЗ"), (30, "ДОВЕРИЕ"),
         (12, "ПРИСМОТР"), (0, "ЗНАКОМСТВО")]


def rank_of(xp: int) -> str:
    for need, name in RANKS:
        if xp >= need:
            return name
    return "ЗНАКОМСТВО"


PERSONAS = {
    "ir": "",
    "coder": "Отвечай как опытный senior-разработчик: код первым, краткие пояснения, "
             "указывай подводные камни и edge-кейсы.",
    "writer": "Отвечай как литературный редактор: живой язык, точные слова, "
              "избегай канцелярита и штампов.",
    "operator": "Отвечай как системный оператор: только команды, пути и "
                "последовательности действий. Максимум конкретики, минимум прозы.",
}


def build_platform_prompt(settings, store, query, knowledge):
    """Системный промпт для внешних клиентов: персона + стиль + память +
    знания. Без артефакт-протокола и mood/mem-тегов — наружу чистый текст.

    Тот же порядок, что в build_system_prompt: сперва всё, что не зависит от
    вопроса, в хвосте — подобранная по смыслу память и фрагменты знаний.
    """
    head = [settings.get("system_prompt", "")]
    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        head.append(persona)
    head.append(f"Текущая дата: {time.strftime('%d.%m.%Y')}.")
    tail = []
    try:
        directive = _style_directive(store)
        if directive:
            tail.append(directive)
        lessons = store.list_lessons(limit=5)
        if lessons:
            tail.append("Уроки от владельца (следуй им):" + chr(10)
                        + chr(10).join("- " + l["content"] for l in lessons))
        memories = store.list_memories()
        if memories:
            if knowledge is not None and len(memories) > 12 and query:
                memories = knowledge.rank_memories(query, memories, top_k=12)
            tail.append("Память о пользователе:" + chr(10)
                        + chr(10).join("- " + m["content"] for m in memories[:20]))
        if knowledge is not None and query:
            hits = knowledge.search(query, top_k=3)
            if hits:
                tail.append("Фрагменты из базы знаний (используй, если уместно):"
                            + chr(10) + chr(10).join(
                                f"[{h['doc']}]\n{h['text'][:900]}" for h in hits))
    except Exception:
        pass
    return "\n".join(head + tail)


MAX_QUEUE = 4        # дальше — честное 409: очередь не бесконечна
SLOT_WAIT_S = 900    # сколько запрос готов ждать своё место у одной модели
PLATFORM_WAIT_S = 10  # у внешнего OpenAI-клиента терпение короткое
AUX_WAIT_S = 60      # фоновая мелочь (заголовок, память, урок) не вечнождущая
MAX_RESTORE_BYTES = 2_000_000_000   # бэкап с артефактами весит сотни мегабайт


def gen_state_fill(state):
    """Поля очереди, которых может не быть в state, собранном вызывающим кодом."""
    state.setdefault("gen_cond", threading.Condition())
    state.setdefault("gen_queue", [])
    state.setdefault("gen_busy", False)
    state.setdefault("gen_owner", None)
    state.setdefault("running_ticket", None)
    return state


def slot_acquire(state, cid, notify, owner=None, wait_s=None):
    """
    Модель одна, но второй вопрос больше не получает «мозг уже отвечает».

    Запрос встаёт в FIFO-очередь, сообщает позицию в UI и ждёт слота.
    Позиция важна: без неё «думание» длительностью в минуту выглядит
    зависшим, и пользователь отправляет вопрос ещё раз — а это удвоенная
    очередь.

    Возвращает (слот_взят, причина_отказа). Ожидание слушает собственный
    флаг отмены билета, а не глобальный state["cancel"]: «стоп» относится к
    тому, что генерируется прямо сейчас, и висящий в очереди вопрос чужой
    запрос убивать не должен. Хочем снять и очередь — slot_cancel_queue().

    wait_s — сколько готов ждать именно этот клиент. Чат подождёт и
    пятнадцать минут, внешний OpenAI-клиент нет: висящий без ответа сокет
    для него хуже, чем честное «занято».
    """
    gen_state_fill(state)
    cond = state["gen_cond"]
    ticket = {"cid": cid, "t0": time.time(), "cancel": threading.Event()}
    with cond:
        if state["gen_busy"] or state["gen_queue"]:
            if len(state["gen_queue"]) >= MAX_QUEUE:
                return False, "queue_full"
            state["gen_queue"].append(ticket)
            position = len(state["gen_queue"])
            waiting = True
        else:
            state["gen_busy"] = True
            state["gen_owner"] = owner
            state["running_ticket"] = ticket
            state["generating"] = True
            waiting = False
    if not waiting:
        return True, ""
    try:
        notify({"type": "queued", "position": position, "conversation_id": cid})
    except Exception:
        pass
    deadline = time.time() + (SLOT_WAIT_S if wait_s is None else wait_s)
    announced = position
    with cond:
        while True:
            if ticket["cancel"].is_set():
                if ticket in state["gen_queue"]:
                    state["gen_queue"].remove(ticket)
                cond.notify_all()
                return False, "cancelled"
            if state["gen_queue"] and state["gen_queue"][0] is ticket \
                    and not state["gen_busy"]:
                state["gen_queue"].pop(0)
                state["gen_busy"] = True
                state["gen_owner"] = owner
                state["running_ticket"] = ticket
                state["generating"] = True
                cond.notify_all()
                # «всё, моя очередь» — UI убирает плашку и включает пульс.
                # Событие шлём всегда, даже если пользователь стоял первым:
                # иначе первая позиция неотличима от «ничего не происходит».
                try:
                    notify({"type": "queue_start", "conversation_id": cid})
                except Exception:
                    pass
                return True, ""
            left = deadline - time.time()
            if left <= 0:
                if ticket in state["gen_queue"]:
                    state["gen_queue"].remove(ticket)
                cond.notify_all()
                return False, "timeout"
            cond.wait(min(left, 2.0))
            if ticket in state["gen_queue"]:
                position = state["gen_queue"].index(ticket) + 1
                if position != announced:
                    announced = position
                    try:
                        notify({"type": "queued", "position": position,
                                "conversation_id": cid})
                    except Exception:
                        pass


def slot_cancel_queue(state):
    """Снять всё, что ждёт своей очереди. Возвращает число снятых билетов."""
    gen_state_fill(state)
    cond = state["gen_cond"]
    with cond:
        n = len(state["gen_queue"])
        for ticket in list(state["gen_queue"]):
            ticket["cancel"].set()
        cond.notify_all()
    return n


def gen_queue_info(state):
    """
    Снимок очереди для /api/status.

    Раньше наружу торчал только bool «генерируем», и по нему нельзя было
    понять, занят ли мозг собой или кто-то ждёт. Диалог, стоящий в очереди,
    UI показывает как «ждёт N» — это ровно та информация, которой не хватало,
    чтобы не отправлять вопрос второй раз.
    """
    gen_state_fill(state)
    cond = state["gen_cond"]
    with cond:
        return {
            "busy": bool(state["gen_busy"]),
            "queue": len(state["gen_queue"]),
            "waiting": [t["cid"] for t in state["gen_queue"]],
            "running": (state["running_ticket"] or {}).get("cid"),
        }


def slot_release(state, owner=None):
    """
    Освободить слот и разбудить голову очереди. Идемпотентно и безопасно:
    чужой слот не освобождается, поэтому dispatcher может вызвать её в
    finally на все случаи, включая исключение до начала генерации.
    """
    gen_state_fill(state)
    cond = state["gen_cond"]
    with cond:
        if owner is not None and state["gen_owner"] != owner:
            return False
        state["gen_owner"] = None
        state["gen_busy"] = False
        state["running_ticket"] = None
        state["generating"] = bool(state["gen_queue"])
        cond.notify_all()
    return True


def slot_call(state, cid, fn, wait_s=None, fallback=None):
    """
    Один короткий вызов модели в общем слоте.

    Заголовок диалога, извлечение памяти, урок из «палец вниз» — всё это
    раньше шло в модель параллельно с ответом пользователю. Модель одна, и
    «параллельно» означало борьбу двух запросов за один слот llama-server.
    Не дождались слота — fallback, а не гонка.
    """
    owner = threading.get_ident()
    got, _why = slot_acquire(state, cid, lambda ev: None,
                             owner=owner, wait_s=wait_s)
    if not got:
        return fallback
    try:
        return fn()
    finally:
        slot_release(state, owner)


def _ctx_counter(llama, chars_per_token=2.0):
    """
    count(text) → размер в токенах.

    Если llama-server отвечает на /tokenize — считаем точно. Если нет (сервер
    ещё не поднялся, эндпоинта нет в этой сборке, запрос не дождался ответа) —
    возвращаем символьную оценку: для кириллицы примерно 2 символа на токен, та
    же оценка, что стояла в коде раньше. Оценка грубая, но монотонная: хуже
    недооценить бюджет, чем переоценить, — поэтому делитель не занижаем.
    """
    def count(text):
        n = None
        try:
            if text and hasattr(llama, "count_tokens"):
                n = llama.count_tokens(text)
        except Exception:
            n = None
        if n is None:
            return max(1, int(len(text or "") / chars_per_token))
        return n
    return count


def build_system_prompt(settings, store, query="", knowledge=None):
    """
    Системный промпт для диалога.

    Порядок блоков — часть механизма, а не косметика:

    1. Протокол артефактов обязан идти ПЕРВЫМ: проверено на ir-7b, дальше по
       тексту модель его теряет.
    2. Затем всё, что НЕ зависит от вопроса: уроки, инструкции инструментов,
       персона, границы папок, дата, требование mood-тега. llama-server
       переиспользует KV-кэш по общему префиксу, а агентский цикл зовёт
       модель до 12 раз с одним и тем же префиксом — лишняя перечтайка начала
       промпта стоит дороже самого ответа.
    3. В хвост — только то, что меняется от запроса к запросу: подобранная по
       смыслу память и выученный стиль. Они не должны разрывать префикс.

    Раньше блоки шли вперемешку (память — между протоколом и инструментами),
    а уроки добавлялись ДВАЖДЫ разными читателями, каждый со своим фильтром.
    """
    head = [artifact_protocol(), settings.get("system_prompt", "")]
    try:
        lessons = store.list_lessons(limit=10)
        if lessons:
            head.append("УРОКИ (что владелец просил учесть — соблюдай строго):"
                        + chr(10)
                        + chr(10).join("- " + l["content"] for l in lessons))
    except Exception:
        pass
    if settings.get("agent_tools", True):
        head.append(
            "У тебя есть инструменты (файлы, команды, калькулятор, поиск по знаниям). "
            "Пользуйся ими, когда нужно узнать что-то с компьютера пользователя, точно "
            "посчитать или выполнить действие. ЛЮБУЮ арифметику с числами делай ТОЛЬКО "
            "инструментом calculate, никогда не считай в уме — даже «2+2»: "
            "спросили посчитать, сразу вызывай calculate с выражением. Опасные действия "
            "пользователь подтвердит сам.\n"
            "ВАЖНО о границах: если просят ПОКАЗАТЬ что-то в чате — сочинить мелодию, "
            "нарисовать 3D-сцену, сделать пример кода/файла для просмотра — используй "
            "ПРОТОКОЛ АРТЕФАКТОВ (блоки file:/scene3d/melody), а НЕ инструменты. "
            "Инструменты — только для реальных действий на диске этого компьютера "
            "(сохранить файл пользователю, выполнить команду)."
        )
        head.append(
            "Для картинок по описанию есть generate_image (локальный Stable "
            "Diffusion): вызови её с детальным промптом на английском — "
            "картинка сама появится в чате, дублировать её в ответе не нужно."
        )
        if settings.get("hands_enabled", True):
            head.append(
                "У тебя есть «руки» — инструменты экрана: screen_find находит элемент "
                "по описанию и возвращает координаты центра, screen_click / screen_type / "
                "screen_key / screen_scroll / screen_drag выполняют действие. Схема: "
                "сначала screen_find с кратким описанием цели, затем действие по её "
                "координатам. Координаты бери ТОЛЬКО из screen_find или скриншота — "
                "никогда не придумывай. Клик, печать и клавиши выполняются только с "
                "одобрения пользователя. После действия можешь сделать screenshot и "
                "проверить результат глазами."
            )
    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        head.append(persona)
    if settings.get("project_dir"):
        head.append("Активный проект пользователя: "
                    + settings["project_dir"]
                    + " — файлы этой папки можно читать инструментами "
                      "read_file/list_dir/search_files.")
    # Модель должна знать свои границы, иначе лезет в случайные пути и
    # получает PermissionError, которого можно было избежать одним предложением.
    _roots = tools_def._allowed_roots(settings)
    if _roots:
        head.append("Разрешённые папки для чтения и записи: "
                    + ", ".join(_roots)
                    + " — за их пределы инструменты файла не выпускают.")
    else:
        head.append("Разрешённых папок для файлов сейчас нет (Настройки → "
                    "«Разрешённые папки»). Если просят поработать с файлами — "
                    "объясни это и предложи их указать, не угадывай пути.")
    if settings.get("_extra_roots"):
        head.append("Прикреплённые файлы лежат в: "
                    + ", ".join(settings["_extra_roots"]))
    head.append(f"Текущая дата: {time.strftime('%d.%m.%Y')}.")
    head.append("Обязательно: в самом конце КАЖДОГО ответа ставь ровно один тег "
                "настроения по своим чувствам от запроса: <<mood:calm>> / "
                "<<mood:focused>> / <<mood:excited>> / <<mood:mischievous>> / <<mood:sleepy>>")

    # хвост: зависит от запроса — он специально после стабильного префикса
    tail = []
    memories = store.list_memories()
    if memories:
        # память 2.0: при эмбеддингах — топ по смыслу, иначе свежие;
        # уроки идут отдельным блоком в начале и не вытесняются памятью
        regular = [m for m in memories
                   if m.get("source") != "lesson" and m.get("kind") != "lesson"]
        if knowledge is not None and len(regular) > 12 and query:
            regular = knowledge.rank_memories(query, regular, top_k=12)
        if regular:
            tail.append("Долговременная память (факты о пользователе, учитывай их):")
            for m in regular[:40]:
                tail.append(f"- {m['content']}")
    style = _style_directive(store)
    if style:
        tail.append(style)
    if not tail:
        return "\n".join(head)
    return "\n".join(head) + "\n\n" + "\n".join(tail)


AUTO_ON = ("код", "скрипт", "баг", "ошибк", "функци", "api", "sql", "regex",
           "python", "напиши", "напиши", "реализуй", "отлад", "исправ")
AUTO_ANALYZE = ("проанализир", "сравни", "почему", "объясни", "стратег",
                "архитектур", "разбери", "подробно")


def _fetch_weather(city: str) -> str:
    """Открытый open-meteo (без ключей): текущая погода + прогноз на день."""
    try:
        import urllib.parse as _up
        g = urllib.request.urlopen(
            "https://geocoding-api.open-meteo.com/v1/search?name="
            + _up.quote(city) + "&count=1&language=ru", timeout=8)
        gl = json.loads(g.read()).get("results") or []
        if not gl:
            return "город не найден"
        lat, lon = gl[0]["latitude"], gl[0]["longitude"]
        f = urllib.request.urlopen(
            "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
            "&current=temperature_2m,weather_code,wind_speed_10m"
            "&daily=temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max&timezone=auto&forecast_days=1"
            % (lat, lon), timeout=8)
        w = json.loads(f.read())
        cur, day = w["current"], w["daily"]
        codes = {0: "ясно", 1: "почти ясно", 2: "переменная облачность",
                 3: "облачно", 45: "туман", 48: "изморозь", 51: "морось",
                 53: "морось", 55: "морось", 61: "дождь", 63: "дождь",
                 65: "ливень", 66: "ледяной дождь", 67: "ледяной дождь",
                 71: "снег", 73: "снег", 75: "снегопад", 77: "снежные зёрна",
                 80: "ливни", 81: "ливни", 82: "сильные ливни",
                 85: "снегопад", 86: "снегопад", 95: "гроза",
                 96: "гроза с градом", 99: "гроза с градом"}
        desc = codes.get(int(cur.get("weather_code") or 0), "нет данных")
        out = (f"сейчас {cur['temperature_2m']:+.0f}°, {desc}, "
               f"ветер {(cur.get('wind_speed_10m') or 0):.0f} км/ч")
        tmax = (day.get("temperature_2m_max") or [None])[0]
        tmin = (day.get("temperature_2m_min") or [None])[0]
        if tmax is not None and tmin is not None:
            out += f"; днём {tmax:+.0f}°…{tmin:+.0f}°"
        pmax = (day.get("precipitation_probability_max") or [None])[0]
        if pmax is not None:
            out += f", вероятность осадков {pmax}%"
        return out
    except Exception as e:
        return "не удалось получить (" + str(e) + ")"


def memory_graph_data(store, limit=80):
    """Граф памяти: узлы — воспоминания, связи — общие редкие слова.
    Lite-версия Graphiti: тот же принцип (сущности+связи), но на SQLite
    без внешней графоразы."""
    mems = store.list_memories(limit=limit)
    stop = {"который", "которая", "которое", "потому", "чтобы", "тогда",
            "сейчас", "время", "пользователь", "владелец", "наприм"}
    bags = []
    for m in mems:
        words = {w for w in re.findall(r"[а-яёa-z]{5,}", m["content"].lower())
                 if w not in stop}
        bags.append((m, words))
    nodes = [{"id": m["id"], "label": m["content"][:70],
              "kind": m.get("kind", "fact"),
              "ts": m.get("created_at")} for m, _ in bags]
    links = []
    for i in range(len(bags)):
        for j in range(i + 1, len(bags)):
            shared = bags[i][1] & bags[j][1]
            if len(shared) >= 2:
                links.append({"source": bags[i][0]["id"],
                              "target": bags[j][0]["id"],
                              "w": len(shared)})
    links.sort(key=lambda l: -l["w"])
    return {"nodes": nodes, "links": links[:150]}


def memory_consolidate(store, threshold=0.62, preview=False):
    """Слияние почти-дублей памяти: остаётся самая полная формулировка.
    preview=True — вернуть пары, ничего не удаляя."""
    mems = store.list_memories(limit=400)
    bags = []
    for m in mems:
        words = {w for w in re.findall(r"[а-яёa-z]{4,}", m["content"].lower())}
        bags.append((m, words))

    pairs = []
    for i in range(len(bags)):
        for j in range(i + 1, len(bags)):
            wi, wj = bags[i][1], bags[j][1]
            if not wi or not wj:
                continue
            inter = len(wi & wj)
            jac = inter / len(wi | wj)
            if jac >= threshold and bags[i][0]["id"] != bags[j][0]["id"]:
                keep, drop = ((bags[i], bags[j])
                              if len(bags[i][0]["content"]) >=
                              len(bags[j][0]["content"]) else (bags[j], bags[i]))
                pairs.append({"keep": keep[0]["content"],
                              "keep_id": keep[0]["id"],
                              "drop": drop[0]["content"],
                              "drop_id": drop[0]["id"]})

    if preview:
        return {"pairs": [{"keep": p["keep"], "drop": p["drop"]}
                          for p in pairs], "merged": 0}

    # удаляем drop-версии, кроме тех, что кто-то оставил как keep
    keeps = {p["keep_id"] for p in pairs}
    removed = 0
    for p in pairs:
        if p["drop_id"] in keeps:
            continue
        store.delete_memory(p["drop_id"])
        removed += 1
    return {"merged": removed, "pairs": len(pairs)}


def bump_stat(store, key, n=1):
    store.set_meta("stat_" + key, int(store.get_meta("stat_" + key, "0")) + n)


def auto_thinking(text: str):
    """Эвристика авто-глубины: True/False/None (None — дефолт настроек)."""
    t = (text or "").lower()
    if any(k in t for k in AUTO_ON):
        return True
    if any(k in t for k in AUTO_ANALYZE):
        return True
    if len(text) < 60 and t.rstrip().endswith(("?", "!", ".")):
        return False
    return None


def resolve_thinking(value, probe: str = "") -> bool:
    """
    В настройках thinking = False | True | "auto". Ниже по стеку
    (llama-server, облако) нужен честный bool — иначе "auto" превращается
    в "всегда думаем" просто потому, что непустая строка истинна.
    """
    if isinstance(value, str) and value.strip().lower() == "auto":
        return bool(auto_thinking(probe))
    return bool(value)


def auto_extract_memory(store, llama, cid, brain, cloud_model, settings, state):
    """Память 2.0: тихо извлекаем 1-2 устойчивых факта из последнего обмена."""
    try:
        msgs = store.get_messages(cid)
        user_text = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
        if len(user_text) < 20:
            return
        existing = {m["content"] for m in store.list_memories(60)}
        raw = slot_call(state, cid, lambda: llama.chat_once([
            {"role": "system", "content":
                "Извлеки из СООБЩЕНИЯ ПОЛЬЗОВАТЕЛЯ до 2 устойчивых фактов о нём "
                "лично (имя, профессия, проекты, предпочтения, цели, окружение). "
                "НИКОГДА не извлекай факты об ассистенте, программе Raven или "
                "модели I.R. — только о пользователе. Только явные и полезные "
                "для персонализации. Верни строго JSON "
                '{"facts": ["...", "..."]} или {"facts": []} без markdown.'},
            {"role": "user", "content": user_text[:2000]},
        ], max_tokens=150, temperature=0.2), wait_s=AUX_WAIT_S, fallback="")
        if not raw:
            return
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return
        facts = json.loads(m.group(0)).get("facts") or []
        for fact in facts[:2]:
            if isinstance(fact, str) and len(fact.strip()) > 3 and fact.strip() not in existing:
                store.add_memory(fact.strip(), source="auto")
                existing.add(fact.strip())
    except Exception:
        pass


def make_lesson(store, llama, state, user_text, answer_text, answer_len=0):
    """
    ▼-фидбэк: I.R. сам формулирует урок, который войдёт в промпт.

    Раньше урок писали в двух местах и по-разному («Урок: …» с source=lesson
    здесь и голая строка с source=model в маршруте фидбэка), поэтому каждый
    читатель видел только половину уроков. Теперь запись одна.
    """
    try:
        lesson = slot_call(state, "урок", lambda: llama.chat_once([
            {"role": "system", "content":
                "Владелец оценил ответ ассистента как неудачный. Сформулируй ОДИН "
                "короткий урок для ассистента (1 предложение, что делать иначе). "
                "Опирайся на причину: длинно/коротко/не по делу/неполно/неверно. "
                "Верни только текст урока без кавычек."},
            {"role": "user", "content":
                "Запрос: " + user_text[:400] + chr(10) + chr(10) +
                "Ответ (был неудачным): " + answer_text[:600] +
                (chr(10) + "Длина ответа: " + str(answer_len) + " символов."
                 if answer_len else "")},
        ], max_tokens=80, temperature=0.3), wait_s=AUX_WAIT_S, fallback="")
        lesson = (lesson or "").strip().strip(chr(34)).strip()
        if not (10 <= len(lesson) <= 200):
            return ""
        full = "Урок: " + lesson
        # kind="lesson" обязательно: без него урок находился только фильтром
        # по source, а читатель вида list_memories(kind="lesson") его не видел
        if store.find_memory_by_text(full):
            return lesson
        store.add_memory(full, source="lesson", kind="lesson")
        return lesson
    except Exception:
        return ""


def generate_title_async(store, llama, cid, state):
    """Авто-заголовок диалога силами I.R. (короткий, осмысленный)."""
    try:
        if store.get_conv_field(cid, "titled"):
            return
        first_user = next((m["content"] for m in store.get_messages(cid)
                           if m["role"] == "user"), "")
        if not first_user:
            return
        title = slot_call(state, cid, lambda: llama.chat_once([
            {"role": "system", "content":
                "Придумай очень короткий заголовок диалога (3-5 слов, на языке "
                "пользователя). Без кавычек и точки в конце. Верни только заголовок."},
            {"role": "user", "content": first_user[:500]},
        ], max_tokens=24, temperature=0.3), wait_s=AUX_WAIT_S, fallback="")
        if not title:
            return
        for ch in ('"', "'", "«", "»", "\n", "\r", "."):
            title = title.replace(ch, " ")
        title = title.strip()[:60]
        if title and len(title) >= 3:
            store.rename_conversation(cid, title)
        store.mark_titled(cid)
    except Exception:
        pass


def windows_autostart(enabled: bool, exe_path: str):
    """Ярлык в автозагрузке Windows."""
    startup = Path(os.path.expandvars(
        r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"))
    lnk = startup / "Raven.lnk"
    try:
        if enabled:
            ps = ("$ws = New-Object -ComObject WScript.Shell;"
                  "$lnk = $ws.CreateShortcut('" + str(lnk).replace("\\", "/") + "');"
                  "$lnk.TargetPath = '" + exe_path.replace("\\", "/") + "';"
                  "$lnk.WorkingDirectory = '" + str(Path(exe_path).parent).replace("\\", "/") + "';"
                  "$lnk.Save()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           check=True, timeout=30, creationflags=0x08000000)
        elif lnk.exists():
            lnk.unlink()
        return True
    except Exception:
        return False


def html_to_text(html: str) -> str:
    import re as _re
    html = _re.sub(r"(?is)<(script|style|noscript)[\s\S]*?</>", " ", html)
    html = _re.sub(r"(?i)<br\s*/?>", chr(10), html)
    html = _re.sub(r"(?i)</(p|div|h[1-6]|li|tr)>", chr(10), html)
    html = _re.sub(r"<[^>]+>", " ", html)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
                 ("&gt;", ">"), ("&quot;", chr(34)), ("&#39;", "'")):
        html = html.replace(a, b)
    return _re.sub(r"[ 	]+", " ", html).strip()[:60000]


def fetch_url_text(url: str) -> dict:
    """Страница → текст; YouTube → метаданные через yt-dlp (если стоит)."""
    from urllib.parse import urlparse
    host = (urlparse(url).netloc or "").lower()
    if "youtube.com" in host or "youtu.be" in host:
        exe = shutil.which("yt-dlp")
        if not exe:
            return {"error": "для YouTube нужен yt-dlp (pip install yt-dlp)"}
        out = subprocess.run([exe, "-J", "--no-playlist", url],
                             capture_output=True, timeout=120,
                             creationflags=0x08000000)
        try:
            meta = json.loads(out.stdout.decode("utf-8", "ignore"))
            text = (meta.get("title", "") + chr(10) + (meta.get("description") or ""))[:20000]
            return {"name": meta.get("title") or url, "text": text}
        except Exception as e:
            return {"error": f"yt-dlp: {e}"}
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 RavenOS"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read(3_000_000)
    ctype = (r.headers.get("Content-Type") or "").lower()
    if "html" in ctype:
        return {"name": url, "text": html_to_text(raw.decode("utf-8", "replace"))}
    return {"name": url, "text": raw.decode("utf-8", "replace")[:60000]}


def zip_text_members(raw: bytes, base_name: str):
    """Текстовые файлы ZIP-архива → [(имя, текст)]."""
    import io
    import zipfile
    text_ext = (".txt", ".md", ".json", ".csv", ".py", ".js", ".ts", ".html",
                ".css", ".log", ".xml", ".yaml", ".yml", ".ini", ".cfg")
    out = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            n = info.filename
            if n.startswith("__MACOSX") or "/." in n:
                continue
            if not n.lower().endswith(text_ext) or info.file_size > 1_500_000:
                continue
            try:
                text = z.read(info).decode("utf-8", "replace")
            except Exception:
                continue
            if len(text.strip()) > 20:
                out.append((f"{base_name} :: {n}", text))
            if len(out) >= 40:
                break
    return out


def _content_disposition(fname_ascii: str, fname_utf: str) -> str:
    """RFC 6266: ASCII-фолбэк + filename* в UTF-8 (заголовки не терпят кириллицу)."""
    quoted = urllib.parse.quote(fname_utf)
    return f'attachment; filename="{fname_ascii}"; filename*=UTF-8\'\'{quoted}'


def make_handler(ui_dir: Path, store, llama, state, services):
    """services: {"artifacts": Path, "tts": TTS, "stt": STT, "knowledge": Knowledge}"""
    ui_dir = Path(ui_dir)
    artifacts_root = Path(services["artifacts"])
    tts = services["tts"]
    piper_tts = services.get("piper")
    stt = services["stt"]
    knowledge = services["knowledge"]
    vision = services.get("vision")
    shots_dir = Path(services.get("shots_dir") or artifacts_root.parent / "screenshots")
    sd = services.get("sd")
    attachments_dir = Path(services.get("attachments") or
                           artifacts_root.parent / "attachments")
    asr_worker = services.get("asr")
    tg_service = services.get("tg")
    mcp = services.get("mcp")
    tg_reply = services.get("tg_reply")
    apply_mcp = services.get("apply_mcp")
    # папка plugins/ лежит рядом с данными приложения, а не внутри src/:
    # её правит пользователь, и она должна переживать сборку exe и обновление
    plugins = services.get("plugins") or plugins_mgr.Plugins(
        Path(services.get("plugins_dir")
             or artifacts_root.parent.parent / "plugins"))
    plugins.scan()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        # ---------- утилиты ----------
        def _client_gone_now(self):
            """True, если клиент закрыл соединение (FIN/RST уже в сокете)."""
            try:
                import select
                r, _, _ = select.select([self.connection], [], [], 0)
                if r:
                    data = self.connection.recv(1, 0x40)  # MSG_PEEK
                    if data == b"":
                        return True
            except (ConnectionResetError, OSError):
                return True
            return False

        def log_message(self, fmt, *args):
            pass

        # ---------- привратник ----------
        # До этого do_OPTIONS отвечал Access-Control-Allow-Origin: * на ЛЮБОЙ
        # путь, поэтому preflight проходил у любой страницы, а все /api/* были
        # без аутентификации. Итог: страница в браузере могла сама одобрить
        # карточку «Разрешить выполнить команду» (POST /api/approve с id вида
        # call_0) и получить run_command/write_file от имени пользователя.
        # Браузер не умеет подделать Origin — проверяем его и принимаем только
        # наш же интерфейс (127.0.0.1/localhost на нашем порту) или его
        # отсутствие (не-браузерные клиенты: RavenWindow-сторож, raven.bat,
        # Telegram-модуль, тесты).
        def _is_own_origin(self):
            origin = (self.headers.get("Origin") or "").strip()
            if not origin or origin == "null":
                return origin == ""
            try:
                parsed = urllib.parse.urlparse(origin)
            except ValueError:
                return False
            if parsed.scheme not in ("http", "https"):
                return False
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            return (parsed.hostname in ("127.0.0.1", "localhost", "::1")
                    and port == self.server.server_address[1])

        def _api_gate(self, path):
            """True — запрос отвергнут и ответ уже отправлен."""
            if not path.startswith("/api/"):
                return False
            if self._is_own_origin():
                return False
            log.warning("отклонён запрос к %s от чужого Origin: %r",
                        path, self.headers.get("Origin"))
            self._json({"error": "чужой источник запроса отклонён"}, 403)
            return True

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200, extra=None):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       extra=extra)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:
                return {}

        def _sse_start(self, cors=False):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            if cors:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

        def _platform_ok(self):
            key = (store.load_settings().get("platform_key") or "").strip()
            auth = self.headers.get("Authorization", "")
            return bool(key) and auth == f"Bearer {key}"

        def _sse(self, obj):
            self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        def _file(self, rel, ctype):
            p = (ui_dir / rel).resolve()
            try:
                p.relative_to(ui_dir.resolve())
            except ValueError:
                return self._json({"error": "forbidden"}, 403)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            self._send(200, p.read_bytes(), ctype, {"Cache-Control": "no-cache"})

        def do_OPTIONS(self):
            path = urllib.parse.urlparse(self.path).path
            self.send_response(204)
            # Раньше здесь стоял wildcard "*" на любой путь: preflight проходил
            # у любой страницы в интернете, и /api/* (без ключа) становились
            # доступными чужому JS. Preflight теперь только там, где он
            # задуман: платформа /v1 (она под ключом) и наш собственный UI.
            if path.startswith("/v1") or self._is_own_origin():
                origin = (self.headers.get("Origin") or "").strip()
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods",
                                 "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Authorization, Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ---------- роутинг ----------
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if self._api_gate(path):
                return
            if path == "/" or path == "/index.html":
                return self._file("index.html", "text/html; charset=utf-8")
            static = {
                "/style.css": "text/css; charset=utf-8",
                "/app.js": "application/javascript; charset=utf-8",
                "/artifacts.js": "application/javascript; charset=utf-8",
                "/voice.js": "application/javascript; charset=utf-8",
                "/w4.js": "application/javascript; charset=utf-8",
                "/blob.js": "application/javascript; charset=utf-8",
                "/vendor/marked.min.js": "application/javascript; charset=utf-8",
                "/vendor/dompurify.min.js": "application/javascript; charset=utf-8",
                "/vendor/highlight.min.js": "application/javascript; charset=utf-8",
                "/vendor/highlight-theme.css": "text/css; charset=utf-8",
                "/vendor/three.min.js": "application/javascript; charset=utf-8",
                "/vendor/OrbitControls.js": "application/javascript; charset=utf-8",
                "/vendor/jszip.min.js": "application/javascript; charset=utf-8",
                "/vendor/mermaid.min.js": "application/javascript; charset=utf-8",
                "/vendor/chart.umd.js": "application/javascript; charset=utf-8",
                "/vendor/katex.min.js": "application/javascript; charset=utf-8",
                "/vendor/katex.min.css": "text/css; charset=utf-8",
                "/vendor/auto-render.min.js": "application/javascript; charset=utf-8",
                "/favicon.ico": "image/x-icon",
                "/logo.png": "image/png",
            }
            if path in static:
                return self._file(path.lstrip("/"), static[path])
            try:
                if path == "/api/status":
                    return self.route_status()
                if path == "/api/conversations":
                    return self._json({"conversations": store.list_conversations()})
                if path == "/api/conversations/":
                    return self._json({"error": "not found"}, 404)
                if path.startswith("/api/artifacts/"):
                    # список артефактов диалога
                    cid = path.split("/")[3]
                    return self.route_artifact_list(cid)
                if path.startswith("/api/artifact/"):
                    parts = path.split("/")  # /api/artifact/<cid>/<name>
                    return self.route_artifact_file(parts[3], "/".join(parts[4:]))
                if path.startswith("/api/tts_file/"):
                    return self.route_tts_file(path.split("/")[3])
                if path.startswith("/api/export/"):
                    parts = path.split("/")
                    fmt = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("fmt", ["md"])[0]
                    return self.route_export(parts[3], fmt)
                if path.startswith("/api/conversations/"):
                    cid = path.split("/")[3]
                    msgs = store.get_messages(cid)
                    if msgs is None:
                        return self._json({"error": "not found"}, 404)
                    return self._json({"messages": msgs})
                if path == "/api/tts/voices":
                    return self._json({"voices": speech_mod.list_sapi_voices()})
                if path == "/api/memories":
                    return self._json({"memories": store.list_memories()})
                if path == "/api/reminders":
                    return self._json({"reminders": store.reminders_list()})
                if path == "/api/v14/pairs":
                    return self._json({"pairs": state.get("v14_pairs", [])})
                if path.startswith("/api/v14/pairs/"):
                    idx = int(path.rsplit("/", 1)[1])
                    if 0 <= idx < len(state.get("v14_pairs", [])):
                        removed = state["v14_pairs"].pop(idx)
                        return self._json({"ok": True, "removed": removed["messages"][1]["content"][:60]})
                    return self._json({"error": "нет такой пары"}, 404)
                if path == "/api/tg/status":
                    return self._json(tg_service.status())
                if path == "/api/mcp/status":
                    return self._json({"servers": list(mcp.clients.keys()),
                                       "tools": sorted(mcp.tool_map.keys())})
                if path == "/api/plugins":
                    return self._json(plugins.status())
                if path == "/api/notifications":
                    since = float(urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("since", ["0"])[0])
                    for r in store.reminders_due():
                        store.reminders_mark_fired(
                            r["id"],
                            next_at=time.time() + 86400 if r["every"] == "daily" else None)
                        state["notifications"].append(
                            {"id": "n" + str(time.time()), "title": "Напоминание",
                             "text": r["text"], "ts": time.time()})
                    return self._json({"notifications": [
                        n for n in state["notifications"] if n["ts"] > since]})
                if path == "/api/search":
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("q", [""])[0].strip()
                    if len(q) < 3:
                        return self._json({"results": []})
                    rows = store.search_messages(f"%{q}%", limit=25)
                    return self._json({"results": rows})
                if path == "/api/stats":
                    import time as _t
                    return self._json({
                        "requests": int(store.get_meta("stat_requests", "0")),
                        "tokens": int(store.get_meta("stat_tokens", "0")),
                        "tools": int(store.get_meta("stat_tools", "0")),
                        "uptime_s": int(_t.time() - START_TS),
                        "mcp_servers": len(mcp.clients),
                        "knowledge_docs": knowledge.doc_count()["docs"],
                        "memories": len(store.list_memories(200)),
                    })
                if path == "/api/profile":
                    xp = int(store.get_meta("xp", "0"))
                    return self._json({"xp": xp, "rank": rank_of(xp),
                                       "style_verb": float(store.get_meta("style_verb", "0")),
                                       "style_warm": float(store.get_meta("style_warm", "0")),
                                       "feedback": store.feedback_stats(),
                                       "memories": len(store.list_memories(200))})
                if path == "/api/knowledge":
                    counts = knowledge.doc_count()
                    return self._json({"docs": knowledge.list_documents(),
                                       "docs_count": counts["docs"],
                                       "chunks_count": counts["chunks"],
                                       "semantic": knowledge.semantic})
                if path == "/api/settings":
                    s = store.load_settings()
                    key = (s.get("openrouter_key") or "").strip()
                    s["openrouter_key"] = ("••••" + key[-4:]) if key else ""
                    s["has_cloud_key"] = bool(key)
                    pkey = (s.get("platform_key") or "").strip()
                    s["platform_key"] = ("••••" + pkey[-4:]) if pkey else ""
                    return self._json({"settings": s})
                if path == "/v1/models":
                    if not self._platform_ok():
                        return self._json({"error": {"message": "invalid api key",
                                                     "type": "auth_error"}}, 401)
                    s2 = store.load_settings()
                    models = [{"id": "raven-ir", "object": "model",
                               "owned_by": "raven"}]
                    if (s2.get("openrouter_key") or "").strip():
                        models.append({"id": s2.get("cloud_model") or "cloud",
                                       "object": "model", "owned_by": "openrouter"})
                    return self._json({"object": "list", "data": models},
                                      extra={"Access-Control-Allow-Origin": "*"})
                if path == "/api/heartbeat":
                    state["heartbeat"] = time.time()
                    return self._json({"ok": True})
                if path == "/api/backup":
                    return self.route_backup()
                if path.startswith("/api/screenshots/"):
                    name = path.split("/")[3]
                    if not re.fullmatch(r"(screenshot_|image_)[\w]+\.png", name or ""):
                        return self._json({"error": "bad name"}, 400)
                    p = shots_dir / name
                    if not p.is_file():
                        return self._json({"error": "not found"}, 404)
                    return self._send(200, p.read_bytes(), "image/png")
                if path == "/api/memory_graph":
                    return self._json(memory_graph_data(store))
            except BrokenPipeError:
                pass
            except Exception as e:
                return self._json({"error": str(e)}, 500)
            return self._json({"error": "not found"}, 404)

        def do_HEAD(self):
            self.do_GET()

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if self._api_gate(path):
                return
            try:
                if path == "/api/chat":
                    return self.route_chat()
                if path == "/api/stop":
                    state["cancel"].set()
                    # очередь снимаем тоже: пользователь сказал «стоп» всему,
                    # что он набрал, а не только текущему ответу
                    cleared = slot_cancel_queue(state)
                    # фоновые задачи (заголовок, память, урок) — та же модель;
                    # пусть ждут, пока пользователь разберётся с главным
                    dropped = tasks.cancel_all()
                    return self._json({"ok": True, "queue_cleared": cleared,
                                       "tasks_cancelled": dropped})
                if path == "/api/voice_memo":
                    # диктофон: wav → STT → саммари мозгом → память + диалог
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет аудио"}, 400)
                    cid = (self.headers.get("X-Cid") or "").strip()
                    if not cid:
                        return self._json({"error": "нет conversation_id"}, 400)
                    wav_bytes = self.rfile.read(n)
                    s = store.load_settings()
                    tmp = artifacts_root.parent / "memo_tmp.wav"
                    tmp.write_bytes(wav_bytes)
                    try:
                        heard = stt.transcribe(
                            tmp, language=s.get("stt_lang", "ru"),
                            size=s.get("stt_model", "small"))["text"].strip()
                    except Exception as e:
                        return self._json({"error": f"STT: {e}"}, 500)
                    finally:
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                    if len(heard) < 3:
                        return self._json({"error": "речь не разобрана"}, 400)
                    summary, facts = "", []
                    if llama.state == "ready":
                        try:
                            raw = slot_call(state, "заметка", lambda: llama.chat_once([
                                {"role": "system", "content":
                                    "Сжимай голосовые заметки владельца в "
                                    "короткую записку: 1-2 предложения по сути. "
                                    "Затем той же строкой через теги — факты для "
                                    "памяти: <<mem:fact|...>> или "
                                    "<<mem:preference|...>> (0-3 тега). Без "
                                    "вступлений и рассуждений."},
                                {"role": "user", "content": heard},
                            ], max_tokens=300, temperature=0.3),
                            wait_s=SLOT_WAIT_S, fallback="")
                            parsed = parse_raven_reply(raw or "")
                            summary = parsed.text.strip()
                            facts = parsed.memories
                        except Exception:
                            summary = ""
                    if not summary:
                        summary = heard[:400]
                    msg = store.add_message(
                        cid, "assistant", "📝 " + summary)
                    store.touch_conversation(cid)
                    store.add_memory(summary, source="memo", kind="note",
                                     conf=0.8)
                    for f in facts:
                        if not store.find_memory_by_text(f):
                            store.add_memory(f, source="memo", conf=0.7)
                    return self._json({"text": heard, "summary": summary,
                                       "facts": facts, "cid": cid,
                                       "message_id": msg})
                if path == "/api/briefing":
                    body = self._body()
                    cid = str(body.get("cid") or "")
                    if not cid:
                        return self._json({"error": "нет conversation_id"}, 400)
                    s = store.load_settings()
                    city = (s.get("briefing_city") or "").strip()
                    blocks = []
                    blocks.append("Погода: " + (_fetch_weather(city) if city
                                   else "город не задан (Настройки)"))
                    # живая схема напоминаний: at / every / fired
                    # (раньше читались due_at и done — колонок нет, поэтому
                    # даты в брифинге не показывались никогда, а fired не
                    # фильтровался: «выполненное» лезло в утреннюю сводку)
                    live = [r for r in store.reminders_list()
                            if not r.get("fired")]
                    live.sort(key=lambda r: (r["at"] is None,
                                             r["at"] or time.time()))
                    if live:
                        rows = []
                        for r in live[:5]:
                            when = (" (на " + time.strftime(
                                "%d.%m %H:%M", time.localtime(r["at"]))
                                + ")") if r.get("at") else ""
                            again = (" · каждые " + r["every"]) \
                                if r.get("every") else ""
                            rows.append("- " + r["text"] + when + again)
                        blocks.append("Дела и напоминания:\n" + "\n".join(rows))
                    else:
                        blocks.append("Дела: напоминаний нет.")
                    mems = store.list_memories(limit=8)
                    if mems:
                        blocks.append("Свежее из памяти:\n" + "\n".join(
                            "- " + m["content"][:120] for m in mems[:8]))
                    blocks.append("Сейчас: "
                                  + time.strftime("%d.%m.%Y %H:%M, %A"))
                    data = "\n\n".join(blocks)
                    text = ""
                    if llama.state == "ready":
                        try:
                            text = llama.chat_once([
                                {"role": "system", "content":
                                    "Собери из данных утренний брифинг "
                                    "владельца: погода, дела, заметки из "
                                    "памяти. 4-6 коротких строк, по-русски, "
                                    "без воды. В конце — один тег настроения."},
                                {"role": "user", "content": data},
                            ], max_tokens=300, temperature=0.5)
                        except Exception:
                            text = ""
                    parsed = parse_raven_reply(text or "")
                    if parsed.text.strip():
                        final = "☀ **Брифинг**\n\n" + parsed.text.strip()
                    else:
                        final = "☀ **Брифинг**\n\n" + data
                    store.add_message(cid, "assistant", final)
                    store.touch_conversation(cid)
                    return self._json({"text": final, "cid": cid})
                if path == "/api/approve":
                    body = self._body()
                    pid = str(body.get("id", ""))
                    # id подтверждения — теперь секрет, в лог только префикс
                    log.debug("approve: запрос %s… (ожидает %d)",
                              (pid or "")[:8], len(state["pending"]))
                    if pid in state["pending"]:
                        state["pending"][pid]["approved"] = bool(body.get("approved"))
                        state["pending"][pid]["event"].set()
                        return self._json({"ok": True})
                    return self._json({"error": "нет такого запроса"}, 404)
                if path == "/api/knowledge":
                    return self.route_knowledge_upload()
                if path == "/api/knowledge/url":
                    body = self._body()
                    url = (body.get("url") or "").strip()
                    if not url:
                        return self._json({"error": "нет ссылки"}, 400)
                    res = nettext.fetch_url_text(url)
                    if "error" in res:
                        return self._json({"error": res["error"]}, 400)
                    name_u = (res.get("title") or url)[:80]
                    return self._json({"document": knowledge.add_document(
                        name_u, res.get("text", ""))})
                if path == "/api/attach":
                    # прикрепление файла: байты + X-Filename → вложение
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет файла"}, 400)
                    if n > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    raw = self.rfile.read(n)
                    name = urllib.parse.unquote(
                        self.headers.get("X-Filename") or "файл")
                    name = re.sub(r'[\\/:*?"<>|]+', "-", name)[:80]
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = f"{stamp}_{name}"
                    dest = attachments_dir / safe_name
                    dest.write_bytes(raw)
                    meta = {"name": name, "path": str(dest),
                            "size": len(raw), "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \
                        if "." in name else ""
                    if ext == "pdf":
                        try:
                            from io import BytesIO
                            from pypdf import PdfReader
                            reader = PdfReader(BytesIO(raw))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    elif ext in ("txt", "md", "py", "js", "json", "html",
                                 "css", "csv", "log", "ini", "cfg", "toml",
                                 "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = raw.decode("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = raw.decode("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    return self._json(meta)

                if path == "/api/attach_path":
                    # прикрепление по локальному пути (файл уже на диске)
                    body = self._body()
                    src = Path(str(body.get("path") or "")).expanduser()
                    if not src.is_file():
                        return self._json({"error": "файл не найден"}, 400)
                    if src.stat().st_size > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    name = src.name
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    dest = attachments_dir / f"{stamp}_{name}"
                    shutil.copy2(src, dest)
                    meta = {"name": name, "path": str(dest),
                            "size": dest.stat().st_size, "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \
                        if "." in name else ""
                    if ext in ("txt", "md", "py", "js", "json", "html",
                               "css", "csv", "log", "ini", "cfg", "toml",
                               "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = dest.read_text("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = dest.read_text("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    elif ext == "pdf":
                        try:
                            from pypdf import PdfReader
                            reader = PdfReader(str(dest))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    return self._json(meta)

                if path == "/api/project":
                    body = self._body()
                    path_p = str(body.get("path") or "").strip()
                    if not path_p:
                        store.save_settings({"project_dir": ""})
                        return self._json({"ok": True, "cleared": True})
                    pp = Path(path_p).expanduser()
                    if not pp.is_dir():
                        return self._json({"error": "папка не найдена"}, 400)
                    pp = Path(os.path.realpath(str(pp)))
                    store.save_settings({"project_dir": str(pp)})
                    items = []
                    try:
                        for it in sorted(pp.iterdir(),
                                         key=lambda x: x.name.lower())[:40]:
                            kind = "dir" if it.is_dir() else "file"
                            size = ("" if kind == "dir"
                                    else f" {it.stat().st_size} байт")
                            items.append(f"[{kind}] {it.name}{size}")
                    except Exception as e:
                        items.append(f"(не читается: {e})")
                    return self._json({"ok": True, "path": str(pp),
                                       "top": items})

                if path == "/api/feedback":
                    body = self._body()
                    vote = 1 if body.get("vote") == 1 else -1
                    store.add_feedback(str(body.get("message_id") or ""),
                                       str(body.get("conversation_id") or ""), vote)
                    answer_len = int(body.get("answer_length") or 0)
                    verb = float(store.get_meta("style_verb", "0"))
                    warm = float(store.get_meta("style_warm", "0"))
                    if vote == -1:
                        verb += -0.12 if answer_len > 600 else 0.12
                    else:
                        warm = min(1.0, warm + 0.05)
                    verb = max(-1.0, min(1.0, verb))
                    store.set_meta("style_verb", round(verb, 2))
                    store.set_meta("style_warm", round(warm, 2))
                    lesson = ""
                    if vote == -1 and llama.state == "ready":
                        # общий слот + одна запись урока (см. make_lesson):
                        # голосовой ответ модели не должен стартовать, пока
                        # модель печатает ответ в окне
                        lesson = make_lesson(store, llama, state,
                                             str(body.get("question") or ""),
                                             str(body.get("answer_text") or ""),
                                             answer_len)
                    xp = int(store.get_meta("xp", "0")) + 2
                    store.set_meta("xp", xp)
                    return self._json({"ok": True, "lesson": lesson, "xp": xp,
                                       "rank": rank_of(xp)})
                if path == "/api/tg/status":
                    return self._json(tg_service.status())
                if path == "/api/mcp/status":
                    return self._json({"servers": list(mcp.clients.keys()),
                                       "tools": sorted(mcp.tool_map.keys())})
                if path == "/api/plugins":
                    # плагины правятся на лету: пользователь поправил файл —
                    # кнопка в настройках просит пересобрать реестр
                    return self._json(plugins.scan(force=True))
                if path == "/api/import":
                    return self.route_import()
                if path == "/api/restore":
                    return self.route_restore()
                if path == "/api/v14/build":
                    state["v14_pairs"] = store.export_dialogue_pairs()
                    return self._json({"pairs": len(state["v14_pairs"])})
                if path == "/api/v14/save":
                    out = Path(artifacts_root.parent) / "v14_dataset.jsonl"
                    with out.open("w", encoding="utf-8") as f:
                        for r in state["v14_pairs"]:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    return self._json({"saved": len(state["v14_pairs"]),
                                       "path": str(out)})
                if path == "/api/hygiene":
                    tasks.spawn("гигиена", hygiene_clean, artifacts_root.parent)
                    return self._json({"ok": True})
                if path == "/api/stats":
                    return self._json({
                        "requests": int(store.get_meta("stat_requests", "0")),
                        "tokens": int(store.get_meta("stat_tokens", "0")),
                        "tools": int(store.get_meta("stat_tools", "0")),
                        "uptime_s": int(time.time() - START_TS),
                        "mcp_servers": len(mcp.clients),
                        "knowledge_docs": knowledge.doc_count()["docs"],
                        "memories": len(store.list_memories(200)),
                    })
                if path == "/api/ab":
                    body = self._body()
                    content = (body.get("content") or "").strip()
                    if not content:
                        return self._json({"error": "пусто"}, 400)
                    settings = store.load_settings()
                    if llama.state != "ready":
                        return self._json({"error": "мозг не готов"}, 503)
                    sys_local = build_system_prompt(settings, store, content, knowledge)
                    res_local = llama.chat_stream(
                        [{"role": "system", "content": sys_local},
                         {"role": "user", "content": content}],
                        settings.get("temperature", 0.5), settings.get("top_p", 0.95),
                        settings.get("n_predict", 2048), False,
                        lambda d, k: None, threading.Event(), tools=None)
                    cloud_text = ""
                    key = (settings.get("openrouter_key") or "").strip()
                    if key:
                        try:
                            res_c = cloud_mod.chat_stream_openrouter(
                                [{"role": "user", "content": content}],
                                key, settings.get("cloud_model") or "anthropic/claude-3.5-haiku",
                                settings.get("temperature", 0.7), settings.get("top_p", 0.95),
                                settings.get("n_predict", 2048),
                                lambda d, k: None, threading.Event(), tools=None)
                            cloud_text = res_c["content"]
                        except Exception as e:
                            cloud_text = f"ошибка облака: {e}"
                    return self._json({"local": res_local["content"],
                                       "cloud": cloud_text,
                                       "cloud_model": settings.get("cloud_model", "")})
                if path == "/api/search":
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("q", [""])[0].strip()
                    if len(q) < 3:
                        return self._json({"results": []})
                    return self._json({"results": store.search_messages(f"%{q}%", limit=25)})
                if path == "/api/capture":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    cap = artifacts_root.parent / "capture.md"
                    with cap.open("a", encoding="utf-8") as f:
                        f.write(chr(10) + "## " + time.strftime("%Y-%m-%d %H:%M")
                                + chr(10) + text + chr(10))
                    return self._json({"ok": True})
                if path == "/api/reminders":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"reminder": store.reminders_add(
                        text, body.get("at"), body.get("every") or "")})
                if path == "/api/notifications":
                    since = float(urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("since", ["0"])[0])
                    for r in store.reminders_due():
                        store.reminders_mark_fired(
                            r["id"],
                            next_at=time.time() + 86400 if r["every"] == "daily" else None)
                        state["notifications"].append(
                            {"id": "n" + str(time.time()), "title": "Напоминание",
                             "text": r["text"], "ts": time.time()})
                    return self._json({"notifications": [
                        n for n in state["notifications"] if n["ts"] > since]})
                if path == "/api/profile":
                    xp = int(store.get_meta("xp", "0"))
                    return self._json({"xp": xp, "rank": rank_of(xp),
                                       "style_verb": float(store.get_meta("style_verb", "0")),
                                       "style_warm": float(store.get_meta("style_warm", "0")),
                                       "feedback": store.feedback_stats(),
                                       "memories": len(store.list_memories(200))})
                if path == "/api/knowledge/search":
                    body = self._body()
                    q = (body.get("query") or "").strip()
                    if not q:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"hits": knowledge.search(q, top_k=6)})
                if path == "/api/tts":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    try:
                        eng = (store.load_settings().get("tts_engine")
                               or "auto")
                        use_piper = (eng == "piper" or (
                            eng == "auto" and piper_tts
                            and getattr(piper_tts, "ok", False)))
                        if use_piper:
                            wav = piper_tts.synth_to_file(
                                text, rate=int(body.get("rate") or 0))
                            used = "piper"
                        else:
                            wav = tts.synth_to_file(
                                text,
                                body.get("voice") or "",
                                int(body.get("rate") or 0),
                            )
                            used = "sapi"
                        return self._json({"url": f"/api/tts_file/{wav.name}",
                                           "engine": used})
                    except Exception as e:
                        return self._json({"error": f"TTS: {e}"}, 500)
                if path == "/api/stt":
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет аудио"}, 400)
                    wav_bytes = self.rfile.read(n)
                    s = store.load_settings()
                    lang = s.get("stt_lang", "ru")
                    size = s.get("stt_model", "small")
                    engine = s.get("stt_engine", "auto")
                    tmp = artifacts_root.parent / "stt_tmp.wav"
                    tmp.write_bytes(wav_bytes)
                    try:
                        if engine == "gigaam" and asr_worker and \
                                getattr(asr_worker, "ok", False):
                            result = asr_worker.transcribe(tmp, language=lang)
                            result["engine"] = "gigaam"
                        else:
                            result = stt.transcribe(tmp, language=lang,
                                                    size=size)
                            result["engine"] = "whisper"
                        return self._json(result)
                    except Exception as e:
                        return self._json({"error": f"STT: {e}"}, 500)
                    finally:
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                if path.startswith("/api/conversations/") and path.endswith("/fork"):
                    cid_f = path.split("/")[3]
                    return self.route_fork(cid_f, self._body().get("message_id"))
                if path.startswith("/api/conversations/") and path.endswith("/folder"):
                    store.set_conv_folder(path.split("/")[3],
                                          self._body().get("folder") or "general")
                    return self._json({"ok": True})
                if path.startswith("/api/conversations/") and path.endswith("/truncate"):
                    cid_f = path.split("/")[3]
                    return self.route_truncate(cid_f, self._body().get("after_id"))
                if path == "/api/conversations":
                    conv = store.create_conversation(self._body().get("title") or "Новый диалог")
                    return self._json({"conversation": conv})
                if path == "/api/memories":
                    text = (self._body().get("content") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"memory": store.add_memory(text)})
                if path == "/api/settings":
                    return self.route_save_settings()
                if path == "/api/wake_state":
                    body = self._body()
                    on = bool(body.get("on"))
                    state["wake_listening"] = on
                    cb = state.get("wake_tray_cb")
                    if cb:
                        try:
                            cb(on)
                        except Exception:
                            pass
                    return self._json({"ok": True})
                if path == "/api/memory_consolidate":
                    body = self._body()
                    res = memory_consolidate(
                        store, preview=bool(body.get("preview")))
                    return self._json(res)
                if path == "/api/restart-brain":
                    tasks.spawn("перезапуск мозга", llama.restart_async,
                                store.load_settings())
                    return self._json({"ok": True})
                if path == "/v1/chat/completions":
                    return self.route_openai_chat()
                if path == "/api/shutdown":
                    state["shutdown"] = True
                    return self._json({"ok": True})
            except BrokenPipeError:
                pass
            except Exception as e:
                return self._json({"error": str(e)}, 500)
            finally:
                # Страховка для очереди: если маршрут упал между взятием слота
                # и его освобождением, мозг не должен навечно остаться
                # «занятым». slot_release знает своего владельца, чужой слот
                # не тронет, а повторный вызов после нормального освобождения
                # просто ничего не делает.
                owner = getattr(self, "_slot_owner", None)
                if owner is not None:
                    slot_release(state, owner)
            return self._json({"error": "not found"}, 404)

        def do_DELETE(self):
            path = urllib.parse.urlparse(self.path).path
            if self._api_gate(path):
                return

            def num_id(prefix):
                """id из пути как int или None: раньше int("abc") давало 500
                вместо честного 400 — кривая ссылка это плохой запрос, а не
                авария сервера."""
                raw = path[len(prefix):]
                try:
                    return int(raw)
                except ValueError:
                    return None

            try:
                if path.startswith("/api/conversations/"):
                    store.delete_conversation(path.split("/")[3])
                    return self._json({"ok": True})
                if path.startswith("/api/memories/"):
                    store.delete_memory(path.split("/")[3])
                    return self._json({"ok": True})
                if path.startswith("/api/knowledge/"):
                    did = num_id("/api/knowledge/")
                    if did is None:
                        return self._json({"error": "id должен быть числом"}, 400)
                    knowledge.delete_document(did)
                    return self._json({"ok": True})
                if path.startswith("/api/reminders/"):
                    rid = num_id("/api/reminders/")
                    if rid is None:
                        return self._json({"error": "id должен быть числом"}, 400)
                    store.reminders_delete(rid)
                    return self._json({"ok": True})
            except BrokenPipeError:
                pass
            except Exception as e:
                log.warning("DELETE %s упал: %s", path, e)
                return self._json({"error": str(e)}, 500)
            return self._json({"error": "not found"}, 404)

        # ---------- знания ----------
        def route_knowledge_upload(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return self._json({"error": "нет файла"}, 400)
            raw = self.rfile.read(n)
            name = urllib.parse.unquote(self.headers.get("X-Filename") or "документ.txt")
            name = re.sub(r'[\\/:*?"<>|]+', "-", name)[:80] or "документ.txt"
            if knowledge.doc_count()["docs"] >= 500:
                return self._json({"error": "достигнут лимит документов (500)"}, 400)
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            text = ""
            try:
                if ext == "pdf":
                    from io import BytesIO
                    from pypdf import PdfReader
                    reader = PdfReader(BytesIO(raw))
                    text = chr(10).join((pg.extract_text() or "") for pg in reader.pages)
                elif ext == "zip":
                    import io as _io
                    import zipfile
                    parts = []
                    with zipfile.ZipFile(_io.BytesIO(raw)) as z:
                        for info in z.infolist()[:60]:
                            if info.is_dir() or info.filename.startswith("__MACOSX") \
                                    or "/." in info.filename:
                                continue
                            base = info.filename.rsplit("/", 1)[-1]
                            if "." not in base or info.file_size > 1_500_000:
                                continue
                            if base.rsplit(".", 1)[-1].lower() not in (
                                    "txt", "md", "json", "csv", "py", "js", "ts", "html",
                                    "css", "log", "xml", "yaml", "yml", "ini", "cfg"):
                                continue
                            data = z.read(info).decode("utf-8", "replace")
                            parts.append("=== архив " + name + " :: " + info.filename
                                         + " ===" + chr(10) + data)
                    text = (chr(10) + chr(10)).join(parts[:40])
                else:
                    text = raw.decode("utf-8", "replace")
            except Exception as e:
                return self._json({"error": f"не смог прочитать: {e}"}, 400)
            text = text.strip()
            if len(text) < 20:
                return self._json({"error": "в файле нет текста"}, 400)
            doc = knowledge.add_document(name, text)
            return self._json({"document": doc})

        # ---------- handlers ----------
        # ---------- артефакты / tts / экспорт ----------
        def route_artifact_list(self, cid):
            d = artifacts_root / cid
            items = []
            if d.is_dir():
                for p in sorted(d.iterdir()):
                    if p.is_file():
                        ext = p.suffix.lower()
                        if ext == ".svg":
                            kind = "svg"
                        elif ext == ".html":
                            kind = "html"
                        elif ext == ".mmd":
                            kind = "mermaid"
                        elif ext == ".json" and p.stem.startswith("chart"):
                            kind = "chart"
                        elif ext == ".js" and p.stem.startswith("scene"):
                            kind = "scene3d"
                        elif ext == ".json" and p.stem.startswith("melody"):
                            kind = "melody"
                        else:
                            kind = "file"
                        items.append({
                            "name": p.name, "kind": kind, "size": p.stat().st_size,
                            "url": f"/api/artifact/{cid}/{p.name}",
                        })
            return self._json({"artifacts": items})

        def route_artifact_file(self, cid, name):
            if not name or "/" in name or ".." in name or "\\" in name:
                return self._json({"error": "bad name"}, 400)
            p = (artifacts_root / cid / name).resolve()
            try:
                p.relative_to(artifacts_root.resolve())
            except ValueError:
                return self._json({"error": "forbidden"}, 403)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            ctype = "text/plain; charset=utf-8"
            n = name.lower()
            if n.endswith(".json"):
                ctype = "application/json; charset=utf-8"
            elif n.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                ctype = "image/" + n.rsplit(".", 1)[1].replace("jpg", "jpeg")
            elif n.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            extra = {"Content-Disposition": _content_disposition(name.encode("ascii", "ignore").decode() or "artifact" + (p.suffix or ""), name)} \
                if n.endswith((".html", ".svg", ".css")) else {}
            return self._send(200, p.read_bytes(), ctype, extra)

        def route_tts_file(self, name):
            if not re.fullmatch(r"[0-9a-f]{20}\.wav", name or ""):
                return self._json({"error": "bad name"}, 400)
            p = (artifacts_root.parent / "tts_cache" / name)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            return self._send(200, p.read_bytes(), "audio/wav",
                              {"Accept-Ranges": "none"})

        def route_export(self, cid, fmt):
            msgs = store.get_messages(cid)
            convs = {c["id"]: c for c in store.list_conversations()}
            title = convs.get(cid, {}).get("title", "Диалог")
            # карты артефактов: name → (kind, content)
            art_map = {}
            d = artifacts_root / cid
            if d.is_dir():
                for p in sorted(d.iterdir()):
                    if p.is_file():
                        kind = ("melody" if p.suffix == ".json"
                                else "scene3d" if p.suffix == ".js" else "file")
                        try:
                            art_map[p.name] = (kind, p.read_text("utf-8", "ignore"))
                        except Exception:
                            pass

            def expand(text):
                def _sub(m):
                    name = m.group(1)
                    if name in art_map:
                        kind, body = art_map[name]
                        return f"```{kind if kind != 'file' else 'file:' + name}\n{body}\n```"
                    return "`[артефакт: " + name + "]`"
                return re.sub(r"⟦art:([^\]⟧]+)⟧", _sub, text)

            stamp = time.strftime("%d.%m.%Y %H:%M")
            if fmt == "json":
                payload = {
                    "title": title, "exported": stamp,
                    "messages": [{**m, "content": expand(m["content"])} for m in msgs],
                }
                body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
                fname = f"raven-{cid}.json"
                ctype = "application/json; charset=utf-8"
            else:
                lines = [f"# {title}", f"*Экспорт из Raven · {stamp}*", ""]
                for m in msgs:
                    who = "Я (пользователь)" if m["role"] == "user" else "I.R."
                    lines += [f"**{who}:**", "", expand(m["content"]), ""]
                body = "\n".join(lines).encode("utf-8")
                fname = f"raven-{cid}.md"
                ctype = "text/markdown; charset=utf-8"
            safe = re.sub(r'[\\/:*?"<>|]+', "-", title)[:40] or cid
            ext = ".json" if fmt == "json" else ".md"
            return self._send(200, body, ctype, {
                "Content-Disposition": _content_disposition(
                    f"raven-{cid[:8]}{ext}", f"{safe}{ext}"),
            })

        # ---------- бэкап всего ----------
        def route_backup(self):
            import io
            import zipfile
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                tmp_db = artifacts_root.parent / "backup_tmp.db"
                store.backup_to(tmp_db)
                z.write(tmp_db, "raven.db")
                tmp_db.unlink(missing_ok=True)
                if store.settings_path.exists():
                    z.write(store.settings_path, "settings.json")
                n_art = 0
                for p in artifacts_root.rglob("*"):
                    if p.is_file():
                        z.write(p, "artifacts/" + str(p.relative_to(artifacts_root)))
                        n_art += 1
                # манифест: «что это за бэкап» видно до разворачивания, а
                # восстановление может проверить, что ему принесли базу Raven,
                # а не попавшийся рядом .db
                z.writestr("manifest.json", json.dumps({
                    "app": APP_NAME,
                    "version": state["version"],
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "counts": store.counts(),
                    "artifacts": n_art,
                }, ensure_ascii=False))
            stamp = time.strftime("%Y%m%d_%H%M")
            return self._send(200, buf.getvalue(), "application/zip", {
                "Content-Disposition": _content_disposition(
                    f"raven-backup-{stamp}.zip", f"Бэкап Raven {stamp}.zip"),
            })

        def route_restore(self):
            """
            Развернуть бэкап ZIP (raven.db + settings.json + artifacts/).

            Дырка, которую нельзя сделать молча: восстановление заменяет всю
            жизнь Raven. Поэтому три привала — явный confirm в заголовке,
            проверка базы ДО прикосновения к живой, и снимок текущего состояния
            в data/pre_restore_<метка>/ перед применением.
            """
            import shutil
            import sqlite3
            import zipfile

            if (self.headers.get("X-Confirm") or "").strip() != "restore":
                return self._json({"error": "нужно подтверждение: "
                                            "заголовок X-Confirm: restore"}, 409)
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return self._json({"error": "нет файла"}, 400)
            if n > MAX_RESTORE_BYTES:
                return self._json({"error": f"слишком большой ({n} байт, "
                                            f"лимит {MAX_RESTORE_BYTES})"}, 400)

            work = artifacts_root.parent / "restore_tmp"
            shutil.rmtree(work, ignore_errors=True)
            stage = work / "stage"
            stage.mkdir(parents=True, exist_ok=True)
            tmp_zip = work / "upload.zip"
            try:
                remaining = n
                with open(tmp_zip, "wb") as f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                if remaining:
                    return self._json({"error": "файл долетел не целиком"}, 400)

                with zipfile.ZipFile(tmp_zip) as z:
                    names = z.namelist()
                    for name in names:
                        # zipfile чистит ../ в именах сам, но принимать это как
                        # должное нельзя: архив с обходом папок — это запись
                        # в любое место диска от имени пользователя
                        if name.startswith(("/", "\\")) or ".." in name \
                                or re.match(r"^[A-Za-z]:", name):
                            return self._json({"error": f"подозрный путь в zip: {name}"}, 400)
                    if "raven.db" not in names:
                        return self._json({"error": "в архиве нет raven.db — "
                                                    "это не бэкап Raven"}, 400)
                    z.extractall(stage)

                new_db = stage / "raven.db"
                # проверка до прикосновения к живой базе: битый или чужой
                # файл должен быть отвергнут, а не отрендерен в data/
                src = sqlite3.connect(str(new_db))
                try:
                    check = (src.execute("PRAGMA integrity_check").fetchone() or [None])[0]
                    if check != "ok":
                        return self._json({"error": f"база в архиве повреждена: {check}"}, 400)
                    tables = {r[0] for r in src.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")}
                    missing = {"conversations", "messages", "memories"} - tables
                    if missing:
                        return self._json({"error": "это не база Raven: нет таблиц "
                                                    + ", ".join(sorted(missing))}, 400)
                finally:
                    src.close()

                stamp = time.strftime("%Y%m%d_%H%M%S")
                safe = artifacts_root.parent / f"pre_restore_{stamp}"
                safe.mkdir(parents=True, exist_ok=True)
                store.backup_to(safe / "raven.db")
                if store.settings_path.exists():
                    shutil.copy2(store.settings_path, safe / "settings.json")

                manifest = {}
                if (stage / "manifest.json").is_file():
                    try:
                        manifest = json.loads((stage / "manifest.json")
                                              .read_text(encoding="utf-8"))
                    except Exception:
                        manifest = {}

                store.restore_from(new_db)
                if (stage / "settings.json").is_file():
                    shutil.copy2(stage / "settings.json", store.settings_path)
                arts = 0
                src_art = stage / "artifacts"
                if src_art.is_dir():
                    for p in src_art.rglob("*"):
                        if not p.is_file():
                            continue
                        dst = artifacts_root / p.relative_to(src_art)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, dst)
                        arts += 1

                log.info("восстановление из бэкапа готово: снимок в %s, "
                         "артефактов %s", safe.name, arts)
                return self._json({
                    "ok": True,
                    "manifest": manifest,
                    "counts": store.counts(),
                    "artifacts_restored": arts,
                    "safety_dir": str(safe),
                })
            except zipfile.BadZipFile:
                return self._json({"error": "это не ZIP-файл"}, 400)
            except Exception as e:
                log.warning("восстановление из бэкапа упало: %s", e)
                return self._json({"error": f"восстановление не удалось: {e}"}, 500)
            finally:
                shutil.rmtree(work, ignore_errors=True)

        def route_import(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 30_000_000:
                return self._json({"error": "нет файла или слишком большой"}, 400)
            raw = self.rfile.read(n)
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception as e:
                return self._json({"error": f"не JSON: {e}"}, 400)
            source, convs, facts = importer.parse_any(data)
            if source == "unknown":
                return self._json({"error": "формат не распознан (жду ChatGPT/Claude/RAVEN OS)"}, 400)
            if source == "ravenos":
                added = 0
                existing = {m["content"] for m in store.list_memories(200)}
                for f in facts:
                    if f["text"] not in existing:
                        store.add_memory(f["text"], source="import",
                                         kind=f.get("kind", "fact"), conf=f["conf"])
                        existing.add(f["text"])
                        added += 1
                return self._json({"source": source, "memories": added})
            n_conv, n_msg = importer.import_conversations(store, source, convs)
            return self._json({"source": source, "conversations": n_conv,
                               "messages": n_msg})

        def route_truncate(self, cid, after_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == after_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            store.delete_messages_from(cid, target["id"], inclusive=False)
            return self._json({"ok": True})

        def route_fork(self, cid, message_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == message_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            title = next((c["title"] for c in store.list_conversations()
                          if c["id"] == cid), "Диалог")
            conv = store.create_conversation("⑂ " + title[:40])
            # сравнение timestamp'ов с поправкой в 0.0001 теряло соседа с тем же
            # created_at: ветвь обрывалась на середине пары вопрос-ответ
            for m in store.messages_upto(cid, message_id):
                store.add_message(conv["id"], m["role"], m["content"],
                                  stopped=m["stopped"])
            return self._json({"conversation": conv})

        # ---------- платформа: OpenAI-совместимый API ----------
        def route_openai_chat(self):
            if not self._platform_ok():
                return self._json({"error": {"message": "invalid api key",
                                             "type": "auth_error"}}, 401,
                                  extra={"Access-Control-Allow-Origin": "*"})
            body = self._body()
            msgs = body.get("messages") or []
            if not msgs:
                return self._json({"error": {"message": "messages required",
                                             "type": "invalid_request_error"}}, 400)
            if llama.state != "ready":
                return self._json({"error": {"message":
                    f"мозг не готов ({llama.state}): {llama.detail}",
                    "type": "server_error"}}, 503)

            settings = store.load_settings()
            last_user = ""
            for m in reversed(msgs):
                if m.get("role") == "user":
                    c = m.get("content")
                    if isinstance(c, list):
                        c = " ".join(pp.get("text", "") for pp in c
                                     if isinstance(pp, dict))
                    last_user = c or ""
                    break
            sys_text = build_platform_prompt(settings, store, last_user, knowledge)
            clean = [{"role": m.get("role"), "content": m.get("content")}
                     for m in msgs if m.get("role") in ("user", "assistant", "system")]
            messages = [{"role": "system", "content": sys_text}] + clean

            # Одна модель — один слот: внешний OpenAI-вход стоит в той же
            # очереди, что и чат, иначе у чужого инструмента больше прав на
            # мозг, чем у самого Raven. Освобождает слот finally диспетчера:
            # у этого маршрута четыре разных выхода, и ловить их по одному —
            # способ один из них забыть.
            self._slot_owner = threading.get_ident()
            got, why = slot_acquire(state, "platform", lambda ev: None,
                                    owner=self._slot_owner,
                                    wait_s=PLATFORM_WAIT_S)
            if not got:
                return self._json({"error": {"message":
                            "Raven занят: " + why, "type": "server_error"}}, 503,
                                  extra={"Access-Control-Allow-Origin": "*"})

            omsg = {"id": "chatcmpl-raven-" + uuid.uuid4().hex[:8],
                    "created": int(time.time()),
                    "model": body.get("model") or "raven-ir"}
            stream = bool(body.get("stream"))
            cancel = threading.Event()
            ntok = 0
            if stream:
                self._sse_start(cors=True)

            def on_token(delta, kind):
                nonlocal ntok
                if kind != "content":
                    return
                ntok += 1
                if stream:
                    try:
                        chunk = dict(omsg)
                        chunk["object"] = "chat.completion.chunk"
                        chunk["choices"] = [{"index": 0,
                                             "delta": {"content": delta}}]
                        self._sse(chunk)
                    except Exception:
                        cancel.set()

            try:
                res = llama.chat_stream(
                    messages,
                    settings.get("temperature", 0.5),
                    settings.get("top_p", 0.95),
                    int(body.get("max_tokens") or settings.get("n_predict", 2048)),
                    resolve_thinking(settings.get("thinking", False), last_user),
                    on_token, cancel, tools=None)
            except Exception as e:
                if stream:
                    try:
                        self._sse({"error": {"message": str(e)}})
                        self.wfile.write(b"data: [DONE]\n\n")
                    except Exception:
                        pass
                    return
                return self._json({"error": {"message": str(e),
                                             "type": "server_error"}}, 500)

            text = res["content"]
            if stream:
                try:
                    chunk = dict(omsg)
                    chunk["object"] = "chat.completion.chunk"
                    chunk["choices"] = [{"index": 0, "delta": {},
                                         "finish_reason": "stop"}]
                    self._sse(chunk)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except Exception:
                    pass
                return
            return self._json({
                **omsg,
                "object": "chat.completion",
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": text},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0,
                          "completion_tokens": ntok,
                          "total_tokens": ntok},
            }, extra={"Access-Control-Allow-Origin": "*"})

        def route_status(self):
            s = store.load_settings()
            model = llama.find_model(s.get("model_path", ""))
            try:
                vision_info = vision.status()
            except Exception:
                vision_info = {"available": False, "state": "off"}
            import shutil as _sh
            try:
                disk_free = round(_sh.disk_usage(str(artifacts_root.anchor)).free / 1e9, 1)
            except Exception:
                disk_free = -1
            try:
                import ctypes

                class _MEM(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong),
                                ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong),
                                ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong),
                                ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong),
                                ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                m = _MEM()
                m.dwLength = ctypes.sizeof(_MEM)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
                ram_load = m.dwMemoryLoad
            except Exception:
                ram_load = -1
            xp = int(store.get_meta("xp", "0"))
            return self._json({
                "app": APP_NAME,
                "brain": BRAIN_NAME,
                "version": state["version"],
                "backend_ok": True,
                "vision": vision_info,
                "disk_free_gb": disk_free,
                "tg_status": tg_service.status(),
                "mcp_tools": len(mcp.tool_map),
                "plugins": len(plugins.schemas()),
                "ram_load": ram_load,
                "xp": xp,
                "rank": rank_of(xp),
                "model_state": llama.state,
                "model_detail": llama.detail,
                "model_file": model.name if model else None,
                "model_path": str(model) if model else None,
                "backend_kind": llama.backend_kind,
                "gpu_used": llama.gpu_used,
                "n_ctx": s.get("n_ctx"),
                "generating": state["generating"],
                "queue": gen_queue_info(state),
                "tasks": tasks.snapshot(),
            })

        def route_save_settings(self):
            body = self._body().get("settings", {})
            old = store.load_settings()
            if body.get("regenerate_platform_key"):
                body = dict(body)
                body["platform_key"] = secrets.token_urlsafe(24)
            new = store.save_settings(body)
            need_restart = (
                old.get("n_ctx") != new.get("n_ctx")
                or old.get("gpu_mode") != new.get("gpu_mode")
                or old.get("model_path") != new.get("model_path")
            )
            tg_service.apply()
            apply_mcp()
            if need_restart and llama.state != "starting":
                tasks.spawn("перезапуск мозга", llama.restart_async, new)
            # автозапуск с Windows
            if "autostart" in body:
                exe = Path(sys.executable) if getattr(sys, "frozen", False) \
                    else Path(new.get("_exe_hint") or "")
                if str(exe) and exe.exists():
                    windows_autostart(bool(body["autostart"]), str(exe))
                else:
                    exe_guess = Path(__file__).resolve().parents[1] / "app" / "Raven.exe"
                    if exe_guess.exists():
                        windows_autostart(bool(body["autostart"]), str(exe_guess))
            out = dict(new)
            key = (out.get("openrouter_key") or "").strip()
            out["openrouter_key"] = ("••••" + key[-4:]) if key else ""
            out["has_cloud_key"] = bool(key)
            pkey = (out.get("platform_key") or "").strip()
            out["platform_key"] = ("••••" + pkey[-4:]) if pkey else ""
            return self._json({"settings": out, "restarting": need_restart})

        def _register_approval(self, call_id):
            ev = threading.Event()
            state["pending"][call_id] = {"event": ev, "approved": False}
            log.debug("approve: карточка для %s… (в очереди %d)",
                      call_id[:8], len(state["pending"]))
            return ev

        def _wait_approval(self, call_id, cancel_event):
            """Ждёт решения пользователя по инструменту (до 10 минут)."""
            try:
                ev = state["pending"].get(call_id, {}).get("event")
                if ev is None:
                    return False
                while not ev.wait(0.5):
                    if cancel_event.is_set():
                        return False
                    if time.time() - state.get("approval_t0", time.time()) > 600:
                        return False
                return state["pending"].get(call_id, {}).get("approved", False)
            finally:
                state["pending"].pop(call_id, None)

        def _run_brain(self, messages, settings, tools, brain, cloud_model,
                       on_token, cancel_event):
            """Один проход через локальный или облачный мозг."""
            if brain == "cloud":
                key = (settings.get("openrouter_key") or "").strip()
                return cloud_mod.chat_stream_openrouter(
                    messages, key, cloud_model,
                    settings.get("temperature", 0.7), settings.get("top_p", 0.95),
                    settings.get("n_predict", 2048), on_token, cancel_event,
                    tools=tools,
                )
            if llama.state != "ready":
                raise RuntimeError(f"Модель не готова ({llama.state}): {llama.detail}")
            return llama.chat_stream(
                messages,
                settings.get("temperature", 0.7),
                settings.get("top_p", 0.95),
                settings.get("n_predict", 2048),
                settings.get("thinking", False),
                on_token, cancel_event, tools=tools,
            )

        def route_chat(self):
            body = self._body()
            cid = body.get("conversation_id")
            content = (body.get("content") or "").strip()
            regenerate = bool(body.get("regenerate"))
            if not cid:
                return self._json({"error": "нет conversation_id"}, 400)
            if not content and not regenerate:
                return self._json({"error": "пустое сообщение"}, 400)
            gen_state_fill(state)
            if state["gen_busy"] and len(state["gen_queue"]) >= MAX_QUEUE:
                # слот занят, а очередь забита — это единственный случай,
                # когда мы отказываем; раньше отказывали всегда
                return self._json({"error": "очередь к мозгу заполнена, "
                                            "дождитесь ответа"}, 409)

            settings = store.load_settings()
            # история нужна ДО решения о глубине мышления: до правки ниже
            # строки читались на line-1, где history ещё не была присвоена
            history = store.get_messages(cid)
            # авто-глубина мышления
            think_cfg = settings.get("thinking", False)
            if think_cfg == "auto":
                settings = dict(settings)
                probe = content or (history[-1]["content"] if history else "")
                settings["thinking"] = resolve_thinking("auto", probe)
            private_turn = bool(body.get("private")) or \
                bool(settings.get("private_mode"))
            if regenerate:
                while history and history[-1]["role"] == "assistant":
                    store.delete_messages_from(cid, history[-1]["id"])
                    history = store.get_messages(cid)
                if not history or history[-1]["role"] != "user":
                    return self._json({"error": "нечего перегенерировать"}, 400)
                user_msg = history[-1]
            else:
                if private_turn:
                    user_msg = {"id": "", "role": "user", "content": content,
                                "created_at": time.time()}
                    history = history + [user_msg]
                else:
                    user_msg = store.add_message(cid, "user", content)
                    history = store.get_messages(cid)
                    if len([m for m in history if m["role"] == "user"]) == 1:
                        title = content.replace("\n", " ")[:48].strip() or "Новый диалог"
                        store.rename_conversation(cid, title)
            store.touch_conversation(cid)

            # Очередь вместо отказа. SSE открываем ДО ожидания слота: позиция
            # в очереди должна уходить в UI, иначе минута ожидания выглядит
            # зависшим чатом, и пользователь отправляет вопрос повторно —
            # вдвое больше работы у той же одной модели.
            self._sse_start()
            cancel_event = state["cancel"]
            self._slot_owner = threading.get_ident()
            got, why = slot_acquire(state, cid, self._sse,
                                    owner=self._slot_owner)
            if not got:
                self._sse({"type": "error", "queued_out": True,
                           "message": {
                               "queue_full": "мозг занят, а очередь из %s "
                                             "вопросов заполнена — "
                                             "дождитесь ответа" % MAX_QUEUE,
                               "cancelled": "вопрос снят с очереди",
                               "timeout": "пока дошла очередь, прошло %s "
                                          "минут — вопрос снят"
                                          % (SLOT_WAIT_S // 60),
                           }.get(why, why)})
                return

            # гибридный мозг: локально или облако
            brain, cloud_model = cloud_mod.decide_brain(
                settings, llama, store, content or (history[-1]["content"] if history else ""))

            # ---------- контекст: бюджет в токенах, а не «на глаз» ----------
            # Порядок здесь принципиален: знания и определения инструментов
            # тоже занимают место, поэтому их считаем ДО решения, сколько
            # истории оставить. Раньше и то, и другое приклеивалось после
            # подсчёта — расчёт был оптимистичным, и первым обрезалось начало
            # диалога, причём молча.
            count = _ctx_counter(llama)
            system_text = build_system_prompt(settings, store,
                                              query=content, knowledge=knowledge)

            # знания: подмешиваем релевантные фрагменты к вопросу
            knowledge_used = 0
            knowledge_sources = []
            if settings.get("knowledge_inject", True) and content and knowledge is not None:
                try:
                    hits = knowledge.search(content, top_k=3)
                    if hits:
                        knowledge_used = len(hits)
                        knowledge_sources = [{"doc": h["doc"], "score": h["score"]}
                                             for h in hits]
                        system_text += "\n\nФрагменты из базы знаний пользователя " \
                                       "(используй, если уместно):\n" + "\n\n---\n\n".join(
                                           f"[{h['doc']}]\n{h['text'][:900]}" for h in hits)
                except Exception:
                    pass

            tools = None
            if settings.get("agent_tools", True):
                tools = (list(tools_def.TOOLS_SCHEMA) + mcp.get_tools_schema()
                         + plugins.schemas())
                if not settings.get("hands_enabled", True):
                    tools = [t for t in tools
                             if not t["function"]["name"].startswith("screen_")]

            n_ctx = int(settings.get("n_ctx", 8192))
            reserve = int(settings.get("n_predict", 2048)) + 512
            sys_tokens = count(system_text)
            tools_tokens = count(json.dumps(tools, ensure_ascii=False)) if tools else 0
            # компакция вместо грубой обрезки (референс deepseek-harness)
            budget = max(512, n_ctx - sys_tokens - tools_tokens - reserve)
            total = sum(count(m["content"]) for m in history)
            picked = list(history)
            summary_note = ""
            if total > budget:
                # свежие: с конца, пока влезает; последнее сообщение — всегда
                recent = []
                acc = 0
                for m in reversed(history):
                    t = count(m["content"])
                    if recent and acc + t > budget // 2:
                        break
                    recent.append(m)
                    acc += t
                recent.reverse()
                cut = max(0, len(history) - len(recent))
                old_msgs = history[:cut]
                prev_summary = store.get_conv_field(cid, "summary") or ""
                until = store.get_conv_field(cid, "summarized_until") or 0
                if old_msgs and prev_summary and until \
                        and old_msgs[-1]["created_at"] <= until:
                    summary_note = prev_summary
                elif old_msgs:
                    try:
                        convo = "\n".join(
                            ("> " if m["role"] == "user" else "< ") + m["content"][:600]
                            for m in old_msgs[-30:])
                        summary_note = llama.chat_once([
                            {"role": "system", "content":
                                "Сожми фрагмент диалога с ассистентом в выжимку: тема, "
                                "ключевые факты, решения, договорённости, имена. До 150 "
                                "слов, только суть, без вступлений."},
                            {"role": "user", "content": convo[:8000]},
                        ], max_tokens=300, temperature=0.2)
                        store.set_conv_summary(cid, summary_note,
                                               old_msgs[-1]["created_at"])
                    except Exception:
                        summary_note = ""
                # слишком длинное отдельное сообщение оставляем хвостом; длину
                # хвоста берём из пропорции символов к токенам этого же текста,
                # а не из универсального делителя
                limit = max(64, budget // 2)
                picked = []
                for m in recent:
                    t = count(m["content"])
                    if t > limit:
                        keep = max(1, int(len(m["content"]) * limit / t))
                        picked.append({**m, "content": "…начало обрезано…"
                                       + chr(10) + m["content"][-keep:]})
                    else:
                        picked.append(m)
                if not picked:
                    picked = history[-2:]

            if os.environ.get("RAVEN_DEBUG_CTX"):
                log.debug(
                    "[ctx] tokens: total=%s budget=%s hist=%s picked=%s sys=%s "
                    "tools=%s summary_chars=%s", total, budget, len(history),
                    len(picked), sys_tokens, tools_tokens, len(summary_note))
            messages = [{"role": "system", "content": system_text}]
            if summary_note:
                messages.append({
                    "role": "system",
                    "content": "Сводка ранней части этого диалога (свежие сообщения "
                               "идут ниже дословно):\n" + summary_note,
                })
            messages += [{"role": m["role"], "content": m["content"]} for m in picked
                         if m["role"] in ("user", "assistant")]

            self._sse({"type": "meta", "conversation_id": cid,
                       "user_message": user_msg, "brain": brain,
                       "cloud_model": cloud_model or ""})

            # слот уже взят (и SSE открыт) выше; сбрасывать флаг отмены можно
            # только теперь: иначе висящий в очереди запрос стёр бы отмену
            # генерации, которая идёт прямо сейчас
            cancel_event.clear()
            state["approval_t0"] = time.time()
            t0 = time.time()
            ntok = 0
            chunks = []

            client_gone = threading.Event()

            def on_token(delta, kind):
                nonlocal ntok
                if kind == "content":
                    ntok += 1
                    chunks.append(delta)
                if client_gone.is_set():
                    return
                try:
                    self._sse({"type": "token" if kind == "content" else "reasoning",
                               "text": delta})
                except Exception:
                    # окно закрылось — ДОписываем в базу молча, не отменяем
                    client_gone.set()

            err = None
            text = ""
            stopped = False
            try:
                for _round in range(tools_def.MAX_ROUNDS):
                    res = self._run_brain(messages, settings, tools, brain,
                                          cloud_model, on_token, cancel_event)
                    if res["stopped"]:
                        stopped = True
                        text = res["content"]
                        break
                    if res["tool_calls"]:
                        # id вызова — ключ к решению о подтверждении, значит он
                        # не должен быть угадываемым. Раньше это был "call_0",
                        # и внешний запрос мог подтвердить действие заранее,
                        # ещё до того, как пользователь увидел карточку.
                        call_ids = [(tc["id"] or f"call{i}") + "-"
                                    + secrets.token_urlsafe(10)
                                    for tc in res["tool_calls"]]
                        messages.append({
                            "role": "assistant",
                            "content": res["content"] or None,
                            "tool_calls": [
                                {"id": call_ids[i],
                                 "type": "function",
                                 "function": {"name": tc["name"],
                                              "arguments": tc["arguments"]}}
                                for i, tc in enumerate(res["tool_calls"])
                            ],
                        })
                        for i, tc in enumerate(res["tool_calls"]):
                            call_id = call_ids[i]
                            try:
                                args = json.loads(tc["arguments"] or "{}")
                            except Exception:
                                args = {}
                            name = tc["name"]
                            # резолв уровня разрешения — в одном месте: свои,
                            # MCP- и plugin-инструменты. Неизвестное имя = confirm
                            if plugins.knows(name):
                                perm = plugins.permission(name)
                                summary = plugins.summary(name, args)
                            else:
                                perm = tools_def.PERMISSIONS.get(name, "confirm")
                                summary = tools_def.tool_summary(name, args)
                            self._sse({"type": "tool", "phase": "call", "id": call_id,
                                       "tool": name, "summary": summary})
                            allowed = True
                            if perm == "confirm":
                                # регистрируем ДО отправки события — иначе гонка
                                self._register_approval(call_id)
                                self._sse({"type": "approval", "id": call_id,
                                           "tool": name, "summary": summary, "args": args})
                                allowed = self._wait_approval(call_id, cancel_event)
                                self._sse({"type": "approval_done", "id": call_id,
                                           "allowed": allowed})
                            if allowed:
                                settings["_extra_roots"] = [
                                    str(attachments_dir)]
                                if settings.get("project_dir"):
                                    settings["_extra_roots"].append(
                                        settings["project_dir"])
                                tool_ctx = {
                                    "settings": settings, "knowledge": knowledge,
                                    "vision": vision, "shots_dir": shots_dir,
                                    "sd": sd,
                                }
                                if name.startswith("mcp_"):
                                    out = mcp.call(name, args)
                                elif plugins.knows(name):
                                    out = plugins.call(name, args, tool_ctx)
                                else:
                                    out = tools_def.execute_tool(name, args, tool_ctx)
                                bump_stat(store, "tools")
                            else:
                                out = "Пользователь отклонил это действие."
                            self._sse({"type": "tool", "phase": "result", "id": call_id,
                                       "tool": name, "summary": summary,
                                       "ok": not out.startswith("Ошибка"),
                                       "result": out[:800]})
                            messages.append({"role": "tool", "tool_call_id": call_id,
                                             "content": out[:tools_def.MAX_OUTPUT_CHARS]})
                        text = "".join(chunks)  # уже отстрименный текст между раундами
                        chunks.clear()
                        continue
                    text = res["content"]
                    break
            except Exception as e:
                err = str(e)
            finally:
                slot_release(state, getattr(self, "_slot_owner", None))

            if err:
                if text.strip() and not private_turn:
                    store.add_message(cid, "assistant", text, stopped=True)
                self._sse({"type": "error", "message": err})
                return
            elapsed = max(time.time() - t0, 0.001)
            if text.strip() and not private_turn:
                parsed = parse_raven_reply(text)
                if not parsed.text.strip():
                    # модель ответила только протокольными блоками (mem/mood) —
                    # пустой пузырь в чате хуже короткого подтверждения
                    parsed.text = "Запомнил." if parsed.memories else "Готово."
                    text = parsed.text
                art_urls = []
                if parsed.artifacts:
                    from raven_protocol import save_artifacts
                    saved = save_artifacts(parsed.artifacts, artifacts_root / cid)
                    for a, s in zip(parsed.artifacts, saved):
                        s["url"] = f"/api/artifact/{cid}/{a.name}"
                        s["content"] = a.content
                        art_urls.append(s)
                memories_added = []
                existing = {m["content"] for m in store.list_memories()}
                for fact in parsed.memories:
                    if fact not in existing:
                        store.add_memory(fact, source="model")
                        memories_added.append(fact)
                        existing.add(fact)
                msg = store.add_message(cid, "assistant", parsed.text, stopped=stopped)
                store.touch_conversation(cid)
                mood = parsed.mood
                bump_stat(store, "requests")
                bump_stat(store, "tokens", ntok)
                xp = int(store.get_meta("xp", "0")) + 1
                store.set_meta("xp", xp)
                # авто-заголовок диалога силами I.R.
                tasks.spawn("заголовок", generate_title_async,
                            store, llama, cid, state)
                # авто-извлечение фактов (память 2.0)
                if settings.get("auto_memory", True) and not stopped:
                    tasks.spawn("память", auto_extract_memory,
                                store, llama, cid, brain, cloud_model,
                                settings, state)
            elif private_turn:
                msg = {"id": "", "role": "assistant", "content": text,
                       "stopped": stopped}
                art_urls, memories_added, mood = [], [], parsed.mood if text.strip() else "calm"
            else:
                msg, art_urls, memories_added, mood = None, [], [], "calm"
            if (client_gone.is_set() or self._client_gone_now()) and msg:
                try:
                    conv_title = next((c["title"] for c in store.list_conversations()
                                       if c["id"] == cid), cid)
                    state["notifications"].append({
                        "id": "g" + str(time.time()), "title": "I.R. дописал ответ",
                        "text": "Ответ появился в диалоге «" + conv_title + "»",
                        "ts": time.time()})
                except Exception:
                    pass
            try:
                self._sse({
                    "type": "done",
                    "message": msg,
                    "stopped": stopped,
                    "tokens": ntok,
                    "seconds": round(elapsed, 1),
                    "tps": round(ntok / elapsed, 1),
                    "mood": mood,
                    "artifacts": art_urls,
                    "memories_added": memories_added,
                    "brain": brain,
                    "cloud_model": cloud_model or "",
                    "knowledge_used": knowledge_used,
                    "sources": knowledge_sources,
                    "rounds": _round + 1 if text.strip() else 0,
                })
            except Exception:
                pass  # клиент ушёл — результат уже в базе

    return Handler


ATTACH_TTL_DAYS = 3


def hygiene_clean(data_dir: Path):
    """
    Гигиена данных: LRU кэша TTS (100 МБ), скриншоты (последние 50) и
    вложения.

    Вложения чистятся по возрасту особенно охотно: путь к ним живёт только в
    рабочей копии настроек запроса (_extra_roots в RUNTIME_ONLY_SETTINGS),
    то есть после перезапуска Raven файл уже недостижим ни для модели, ни для
    UI — он просто занимает диск.
    """
    removed = {"tts": 0, "shots": 0, "attachments": 0}
    try:
        tts_dir = Path(data_dir) / "tts_cache"
        if tts_dir.exists():
            files = sorted(tts_dir.glob("*.wav"), key=lambda f: f.stat().st_mtime,
                           reverse=True)
            total = 0
            for f in files:
                total += f.stat().st_size
                if total > 100_000_000:
                    f.unlink(missing_ok=True)
                    removed["tts"] += 1
        shots = Path(data_dir) / "screenshots"
        if shots.exists():
            sf = sorted(shots.glob("screenshot_*.png"),
                        key=lambda f: f.stat().st_mtime, reverse=True)
            for f in sf[50:]:
                f.unlink(missing_ok=True)
                removed["shots"] += 1
        att = Path(data_dir) / "attachments"
        if att.exists():
            cutoff = time.time() - ATTACH_TTL_DAYS * 86400
            for f in att.iterdir():
                try:
                    if f.is_file() and f.stat().st_mtime < cutoff:
                        f.unlink(missing_ok=True)
                        removed["attachments"] += 1
                except OSError:
                    continue
        if any(removed.values()):
            log.info("гигиена: удалено %s", removed)
    except Exception as e:
        # раньше молча проглатывалось всё — каталог мог не чиститься месяцами
        log.warning("гигиена %s упала: %s", data_dir, e)
    return removed


def serve(ui_dir: Path, store, llama, state, data_dir: Path, base_dir: Path,
          port=8767):
    from speech import STT, TTS, PiperTTS
    import sd_gen
    asr_worker = speech_mod.AsrWorker(
        Path(base_dir).parent / ".venv-train" / "Scripts" / "python.exe",
        Path(base_dir) / "asr")
    from knowledge import Knowledge
    knowledge = Knowledge(
        db_path=Path(data_dir) / "raven.db",
        llama_dir=Path(base_dir) / "llama",
        embed_dir=Path(base_dir) / "embedding-models",
    )
    from vision import VisionServer
    vision = VisionServer(Path(base_dir) / "llama", Path(base_dir) / "vision-models")
    cfg = store.load_settings()
    if not (cfg.get("platform_key") or "").strip():
        store.save_settings({"platform_key": secrets.token_urlsafe(24)})

    # ---- Telegram-бот (волна 8) ----
    import telegram as tg_mod

    class TGService:
        def __init__(self):
            self.bot = None

        def apply(self):
            cfg2 = store.load_settings()
            token = (cfg2.get("tg_token") or "").strip()
            enabled = bool(cfg2.get("tg_enabled")) and bool(token)
            if enabled and (self.bot is None or not self.bot.running):
                def on_message(chat_id, text):
                    return tg_reply(store, llama, knowledge, chat_id, text)
                self.bot = tg_mod.TelegramBot(
                    token, on_message,
                    api_base=(cfg2.get("tg_api_base") or "").strip(),
                    allowed_users=cfg2.get("tg_allowed_users", ""))
                self.bot.start()
            elif not enabled and self.bot:
                self.bot.stop()
                self.bot = None

        def stop(self):
            if self.bot:
                self.bot.stop()
                self.bot = None

        def status(self):
            return self.bot.status() if self.bot else {"running": False}

    tg_service = TGService()

    # ---- MCP-менеджер (волна 8) ----
    import mcp_client as mcp_mod
    mcp = mcp_mod.MCPManager()

    def apply_mcp():
        try:
            servers = json.loads(store.load_settings().get("mcp_servers", "[]") or "[]")
        except Exception:
            servers = []
        if isinstance(servers, list) and servers:
            res = mcp.apply_config(servers)
            on_brain_event(f"MCP: серверов {res['servers']}, инструментов {res['tools']}"
                           + (", ошибки: " + "; ".join(res["errors"]) if res["errors"] else ""))
        else:
            mcp.stop_all()
    def tg_reply(store_, llama_, knowledge_, chat_id, text):
        """Ответ Telegram-сообщения через мозг (платформенный промпт)."""
        settings_ = store_.load_settings()
        conv_title = f"Telegram · {chat_id}"
        conv = next((c for c in store_.list_conversations()
                     if c["title"] == conv_title), None)
        if not conv:
            conv = store_.create_conversation(conv_title)
        store_.add_message(conv["id"], "user", text)
        history = store_.get_messages(conv["id"])
        sys_text = build_platform_prompt(settings_, store_, text, knowledge_)
        # тот же честный бюджет, что и в диалоге: токены, а не «_symbols * 2»,
        # и системный промпт вычтен до решения, сколько истории оставить
        count = _ctx_counter(llama_)
        budget = max(512, int(settings_.get("n_ctx", 8192))
                     - count(sys_text) - int(settings_.get("n_predict", 2048)))
        picked = []
        total = 0
        for m in reversed(history):
            total += count(m["content"])
            picked.append(m)
            if total > budget:
                break
        picked.reverse()
        messages = [{"role": "system", "content": sys_text}]
        messages += [{"role": m["role"], "content": m["content"]} for m in picked
                     if m["role"] in ("user", "assistant")]
        if llama_.state != "ready":
            return "Мозг ещё просыпается — попробуй через минуту."
        # Один генеративный слот на все входы: иначе сообщение из Telegram
        # стартует параллельно с ответом в окне, и два клиента делят одну
        # модель как повезёт. Очередь здесь короткая: чат в мессенджере
        # переживёт «занято», но не зависший на минуты ответ.
        try:
            res = slot_call(state, conv["id"], lambda: llama_.chat_stream(
                messages, settings_.get("temperature", 0.5),
                settings_.get("top_p", 0.95),
                settings_.get("n_predict", 2048),
                resolve_thinking(settings_.get("thinking", False), text),
                lambda d, k: None, threading.Event(), tools=None),
                wait_s=PLATFORM_WAIT_S)
            if res is None:
                return ("Raven сейчас занят другим запросом — напиши ещё "
                        "раз через минуту.")
            reply = res["content"]
        except Exception as e:
            reply = f"Ошибка мозга: {e}"
        if reply.strip():
            store_.add_message(conv["id"], "assistant", reply)
        return reply or "(пусто)"

    def on_brain_event(text):
        state["notifications"].append(
            {"id": "b" + str(time.time()), "title": "Мозг", "text": text,
             "ts": time.time()})

    llama.on_event = on_brain_event

    def hygiene_loop():
        """Гигиена данных раз в час (первый проход сразу)."""
        hygiene_clean(data_dir)
        while True:
            time.sleep(3600)
            hygiene_clean(data_dir)

    threading.Thread(target=hygiene_loop, daemon=True).start()
    tg_service.apply()
    apply_mcp()

    services = {
        "artifacts": Path(data_dir) / "artifacts",
        "tts": TTS(Path(data_dir) / "tts_cache"),
        "piper": PiperTTS(Path(data_dir).parent / "piper",
                          Path(data_dir) / "tts_cache"),
        "asr": asr_worker,
        "sd": sd_gen.SD(Path(data_dir).parent / "sd",
                        Path(data_dir) / "screenshots"),
        "attachments": Path(data_dir) / "attachments",
        "plugins_dir": Path(data_dir).parent / "plugins",
        "stt": STT(Path(data_dir).parent / "whisper-models"),
        "knowledge": knowledge,
        "vision": vision,
        "shots_dir": Path(data_dir) / "screenshots",
        "tg": tg_service,
        "mcp": mcp,
        "tg_reply": tg_reply,
        "apply_mcp": apply_mcp,
    }
    handler = make_handler(ui_dir, store, llama, state, services)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    return httpd, knowledge, vision, tg_service, mcp
