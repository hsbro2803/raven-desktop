# -*- coding: utf-8 -*-
"""Генеративный слот Raven: одна модель — одна очередь.

Выделено из backend.py: все клиенты (чат, платформа /v1, Telegram, A/B,
фоновые задачи) встают в одну FIFO-очередь к единственному llama-server.
"""
import threading
import time

MAX_QUEUE = 4        # дальше — честное 409: очередь не бесконечна


SLOT_WAIT_S = 900    # сколько запрос готов ждать своё место у одной модели


PLATFORM_WAIT_S = 10  # у внешнего OpenAI-клиента терпение короткое


AUX_WAIT_S = 60      # фоновая мелочь (заголовок, память, урок) не вечнождущая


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
