# -*- coding: utf-8 -*-
"""
Фоновые задачи Raven: заголовок диалога, извлечение памяти, гигиена.

Раньше каждая такая работа стартовала своим threading.Thread(...).start():
без лимита, без имён, без отмены. В норме это выглядело как две лишних нити,
а под нагрузкой — как десяток одновременных обращений к ОДНОЙ модели, которая
как раз отвечала пользователю. Пул скромен по числу ядер с хвостом очереди:
лишняя задача не начинается, а ждёт, и её всегда видно в /api/status.
"""
import logging
import queue
import threading

log = logging.getLogger("raven.tasks")

MAX_WORKERS = 4          # фоновая работа не должна плодить параллельные модели
QUEUE_MAX = 64           # дальше — отбрасывать с записью в лог, а не копить

_pool = None
_lock = threading.Lock()
_cancel = threading.Event()
_names = {"running": [], "queued": [], "dropped": 0}


class _Job:
    __slots__ = ("name", "fn", "args", "kwargs")

    def __init__(self, name, fn, args, kwargs):
        self.name = name
        self.fn = fn
        self.args = args
        self.kwargs = kwargs


def _worker(q):
    while True:
        job = q.get()
        if job is None:                      # сигнал «пул сворачивается»
            q.task_done()
            return
        if _cancel.is_set():
            q.task_done()
            continue
        with _lock:
            _names["running"].append(job.name)
            # в очереди может лежать sentinel None (сигнал сворачивания) —
            # у него нет .name, и без фильтра воркер падал в фоне
            _names["queued"] = [j.name for j in list(q.queue)
                                if isinstance(j, _Job)]
        try:
            job.fn(*job.args, **job.kwargs)
        except Exception as e:               # фон не должен ронять приложение
            log.warning("задача %s упала: %s", job.name, e)
        finally:
            with _lock:
                if job.name in _names["running"]:
                    _names["running"].remove(job.name)
            q.task_done()


def _pool_start():
    global _pool
    if _pool is not None:
        return _pool
    q = queue.Queue(maxsize=QUEUE_MAX)
    threads = []
    for i in range(MAX_WORKERS):
        t = threading.Thread(target=_worker, args=(q,),
                             name=f"raven-task-{i}", daemon=True)
        t.start()
        threads.append(t)
    _pool = (q, threads)
    return _pool


def spawn(name, fn, *args, **kwargs):
    """
    Поставить задачу в пул. Возвращает True, если поставила, False — если
    очередь забита (тогда в логе остаётся запись, а не молчаливая потеря).
    """
    q, _threads = _pool_start()
    job = _Job(name, fn, args, kwargs)
    try:
        q.put_nowait(job)
    except queue.Full:
        with _lock:
            _names["dropped"] += 1
        log.warning("очередь фоновых задач полна (%s) — задача «%s» отброшена",
                    QUEUE_MAX, name)
        return False
    return True


def cancel_all():
    """
    Сбросить то, что ещё НЕ началось. Висеть в очереди после «стопа» смысла
    нет; начатые задачи не прерываются — они могут дописывать базу, и обрывать
    их на полуслове опаснее, чем дать им закончить.
    """
    q, _ = _pool_start()
    dropped = 0
    _cancel.set()
    try:
        while True:
            try:
                job = q.get_nowait()
            except queue.Empty:
                break
            q.task_done()
            if job is None:               # сигнал сворачивания — вернуть
                q.put(None)
                break
            dropped += 1
    finally:
        _cancel.clear()
    if dropped:
        log.info("отменено фоновых задач: %s", dropped)
    return dropped


def snapshot():
    """Что пул делает прямо сейчас — для /api/status и отладки."""
    q, threads = _pool_start()
    with _lock:
        return {
            "running": list(_names["running"]),
            "queued": [j.name for j in list(q.queue) if isinstance(j, _Job)],
            "workers": len(threads),
            "dropped": _names["dropped"],
        }


def drain(timeout=2.0):
    """Дождаться конца очереди (для тестов и аккуратной остановки)."""
    q, _ = _pool_start()
    done = threading.Event()

    def waiter():
        q.join()
        done.set()

    threading.Thread(target=waiter, daemon=True).start()
    return done.wait(timeout)


def shutdown():
    """Остановить воркеров. После этого spawn() поднимет новый пул."""
    global _pool
    with _lock:
        if _pool is None:
            return
        q, threads = _pool
        _pool = None
    for _ in threads:
        try:
            q.put_nowait(None)
        except queue.Full:
            pass
    for t in threads:
        t.join(timeout=1.0)
