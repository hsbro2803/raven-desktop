# -*- coding: utf-8 -*-
"""Менеджер «мозга» I.R.: управляет процессом llama-server с моделью ir-7b."""
import json
import logging
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


_log = logging.getLogger("raven.llama")


def log(*args):
    """Общий печать-совместимый хелпер: раньше print() в --windowed exe
    пропадал в никуда, теперь то же самое едет в raven.log."""
    _log.info(" ".join(str(a) for a in args))


def normalize_thinking(value) -> bool:
    """
    В настройках thinking может быть False/True/"auto". Непустая строка
    "auto" — истина, поэтому bool("auto") молча включал «думать вслух»
    на каждом запросе. Здесь трактуем строку явно: истина только для
    явных включателей; «auto» должен разрешить backend.resolve_thinking
    до того, как дело дойдёт до llama-server.
    """
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("on", "true", "1", "yes", "вкл")


def find_nvidia_smi():
    p = shutil.which("nvidia-smi")
    if p:
        return p
    for c in (r"C:\Windows\System32\nvidia-smi.exe",
              r"C:\Windows\SysWOW64\nvidia-smi.exe"):
        if Path(c).exists():
            return c
    return None


def gpu_available():
    smi = find_nvidia_smi()
    if not smi:
        return False
    try:
        out = subprocess.run([smi], capture_output=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW)
        return out.returncode == 0 and b"NVIDIA" in out.stdout
    except Exception:
        return False


class LlamaManager:
    """Запускает llama-server и следит за его состоянием.

    Состояния: stopped -> starting -> loading -> ready | error
    """

    def __init__(self, llama_dir: Path, models_dir: Path, port=8768,
                 log_dir=None):
        self.llama_dir = Path(llama_dir)
        self.models_dir = Path(models_dir)
        # лог сервера — в data/: раньше он сваливался в корень приложения
        self.log_dir = Path(log_dir) if log_dir else models_dir.parent
        self.port = port
        self.api_key = secrets.token_urlsafe(24)
        self.proc = None
        self.state = "stopped"
        self.detail = ""
        self.backend_kind = ""   # cuda | vulkan
        self.gpu_used = False
        self.model_path = ""
        self.started_at = 0
        self._server_log = None
        self._lock = threading.Lock()
        self._last_settings = {}
        self._auto_restarts = 0
        self.on_event = None  # callback(text) — тосты для UI
        # /tokenize: точный размер контекста. Кэш по тексте, флаг «не трогать»
        # ставится после первого сбоя, чтобы не бить таймаутами по каждому
        # сообщению на сервере, где эндпоинта нет.
        self._tok_cache = {}
        self._tokenize_works = True
        threading.Thread(target=self._watch_loop, daemon=True).start()

    def count_tokens(self, text):
        """
        Сколько токенов занимает текст — по-настоящему, через /tokenize
        запущенного llama-server.

        Раньше бюджет контекста мерился СИМВОЛАМИ (n_ctx * 2). Для кириллицы
        у Qwen это 1.5–2 символа на токен, то есть оценка оптимистичная в
        разы: диалог «влезал» по расчёту, а резал его уже сервер, молча
        съедая начало. None — если /tokenize недоступен; вызывающий код тогда
        возвращается к символьной оценке.
        """
        if not text:
            return 0
        if not self._tokenize_works or self.state != "ready":
            return None
        key = (len(text), hash(text))
        hit = self._tok_cache.get(key)
        if hit is not None:
            return hit
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/tokenize",
                data=json.dumps({"content": text, "add_special": False,
                                 "special": False}).encode("utf-8"),
                headers=self._headers(), method="POST")
            with urllib.request.urlopen(req, timeout=3) as r:
                obj = json.loads(r.read())
            n = int(obj.get("count") or len(obj.get("tokens") or []))
        except Exception as e:
            _log.info("/tokenize недоступен (%s) — считаем бюджет по символам", e)
            self._tokenize_works = False
            return None
        if len(self._tok_cache) >= 512:
            self._tok_cache.clear()
        self._tok_cache[key] = n
        return n

    def _notify(self, text):
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:
                pass

    def _watch_loop(self):
        """Сторож: смерть llama-server -> один автоперезапуск -> тост."""
        while True:
            time.sleep(3)
            try:
                if self.state == "ready" and self.proc \
                        and self.proc.poll() is not None:
                    if time.time() - self.started_at > 120:
                        self._auto_restarts = 0  # работал стабильно — счётчик заново
                    if self._auto_restarts >= 1:
                        self.state = "error"
                        self.detail = "llama-server упал повторно — нажмите «Перезапустить мозг»"
                        self._notify("Мозг упал повторно — нужен ручной перезапуск")
                        continue
                    self._auto_restarts += 1
                    self.state = "starting"
                    self.detail = "Мозг упал — перезапускаю…"
                    self._notify("llama-server завершился — перезапускаю мозг")
                    log("сторож: процесс умер — автоперезапуск")
                    self.start(self._last_settings)
            except Exception as e:
                log("сторож:", e)

    # ------------- бинарники -------------
    def _exe(self, kind):
        return self.llama_dir / kind / "llama-server.exe"

    def available_backends(self):
        return [k for k in ("cuda", "vulkan") if self._exe(k).exists()]

    @staticmethod
    def _ngl_for(model, use_gpu):
        """Сколько слоёв отдать на GPU. 99 = все. Тяжёлые модели (>6.5 ГБ
        весов при 8 ГБ VRAM) не влезают целиком — llama.cpp отдаёт ~половину
        слоёв на GPU, остальное CPU: медленнее, но стабильно и без OOM."""
        if not use_gpu:
            return "0"
        try:
            gb = Path(model).stat().st_size / 2**30
        except OSError:
            return "99"
        return "99" if gb <= 6.5 else "28"

    def find_model(self, model_path=""):
        # голое имя из настроек резолвится в models/: find_model("X.gguf")
        # ищет и по CWD, и в папке моделей, иначе настройка молча игнорится
        if model_path:
            p = Path(model_path)
            if p.exists():
                return p
            p2 = self.models_dir / Path(model_path).name
            if p2.exists():
                return p2
        if self.models_dir.exists():
            ggufs = sorted(self.models_dir.glob("*.gguf"))
            if ggufs:
                return ggufs[0]
        return None

    # ------------- запуск/остановка -------------
    def _kill_port_orphan(self):
        """Осиротевший llama-server на нашем порту (после краша основного
        процесса) отвечает со старым ключом — вся проверка генерации ловит
        401. Прибиваем того, кто держит порт."""
        try:
            import subprocess as _sp
            out = _sp.run(["netstat", "-ano"], capture_output=True,
                          timeout=15).stdout.decode("utf-8", "ignore")
            pids = set()
            for line in out.splitlines():
                if f":{self.port}" in line and "LISTENING" in line:
                    parts = line.split()
                    if parts and parts[-1].isdigit():
                        pids.add(parts[-1])
            for pid in pids:
                _sp.run(["taskkill", "/F", "/PID", pid], capture_output=True,
                        timeout=15)
                log("порт", self.port, "был занят процессом", pid,
                    "— прибит (сирота-сервер)")
        except Exception as e:
            log("очистка порта не удалась:", e)

    def start(self, settings):
        self._last_settings = dict(settings)
        with self._lock:
            if self.proc and self.proc.poll() is None:
                self.stop_locked()
            model = self.find_model(settings.get("model_path", ""))
            if not model:
                self.state = "error"
                self.detail = "Модель не найдена: положите *.gguf в папку models"
                return False
            self.model_path = str(model)

            mode = settings.get("gpu_mode", "auto")
            ctx = int(settings.get("n_ctx", 8192))
            # vulkan первым: на части машин CUDA-сборка не видит GPU и зависает
            variants = []
            if mode in ("auto", "gpu"):
                variants.append(("vulkan", True))
                variants.append(("cuda", True))
            if mode in ("auto", "cpu"):
                variants.append(("cuda", False))

            self.state = "starting"
            self.detail = "Запуск сервера модели…"
            self._kill_port_orphan()

            self.state = "starting"
            self.detail = "Запуск сервера модели…"
            for kind, use_gpu in variants:
                exe = self._exe(kind)
                if not exe.exists():
                    continue
                if use_gpu and not gpu_available():
                    continue
                cmd = [
                    str(exe),
                    "-m", str(model),
                    "--host", "127.0.0.1",
                    "--port", str(self.port),
                    "-c", str(ctx),
                    # модель тяжелее свободной VRAM (например, 14B Q4 = 8.4 ГБ
                    # при 8 ГБ карты) — все слои на GPU не влезут: часть слоёв
                    # оставляем на CPU, иначе OOM на аллокации весов
                    "-ngl", self._ngl_for(model, use_gpu),
                    # квантованный KV-кэш: вдвое меньше VRAM — на 8 ГБ впритык
                    # иначе виден OOM на аллокации KV (ErrorOutOfDeviceMemory)
                    "-ctk", "q8_0", "-ctv", "q8_0",
                    "--parallel", "1",
                    "--threads", "2",
                    "--jinja",
                    "--no-webui",
                    "--api-key", self.api_key,
                ]
                log("запуск:", kind, "GPU" if use_gpu else "CPU", model.name)
                _t0 = time.time()
                # GPU-вариант пробуем дважды: VRAM после убийства предыдущего
                # llama-процесса освобождается не мгновенно, первый спавн
                # может словить OOM на аллокации KV-кэша
                for attempt in range(2 if use_gpu else 1):
                    try:
                        # вывод сервера — в файл: иначе причины падений теряются.
                        # прежний хэндл закрываем: каждая попытка запуска
                        # открывала новый файл и протекала дескрипторами
                        try:
                            if self._server_log and not self._server_log.closed:
                                self._server_log.close()
                        except Exception:
                            pass
                        self.log_dir.mkdir(parents=True, exist_ok=True)
                        self._server_log = open(
                            self.log_dir / "llama_server.log", "ab")
                        self.proc = subprocess.Popen(
                            cmd,
                            stdout=self._server_log,
                            stderr=subprocess.STDOUT,
                            creationflags=CREATE_NO_WINDOW,
                            cwd=str(exe.parent),
                        )
                    except Exception as e:
                        log(kind, "Popen не удался:", repr(e), "| exe:", str(exe))
                        self.detail = f"Не удалось запустить llama-server: {e}"
                        break

                    if self._wait_health(300) and self._probe():
                        self.state = "ready"
                        self.detail = ""
                        self.backend_kind = kind
                        self.gpu_used = use_gpu
                        self.started_at = time.time()
                        log("готов:", kind, "GPU" if use_gpu else "CPU")
                        return True
                    # не поднялся или не генерирует — убираем и пробуем снова
                    log(f"{kind} (попытка {attempt + 1}) не поднялся за "
                        f"{time.time()-_t0:.1f}с: "
                        f"{self.detail or 'без деталей'}")
                    self._terminate()
                    if attempt == 0 and use_gpu:
                        time.sleep(6)  # даём драйверу вернуть VRAM
                self.detail = "Сервер модели не прошёл проверку генерации"
            self.state = "error"
            if not self.detail:
                self.detail = "Не найдено подходящего бэкенда (llama/llama-server.exe)"
            log("ошибка запуска:", self.detail)
            return False

    def start_async(self, settings):
        self.state = "starting"
        self.detail = "Инициализация…"
        threading.Thread(target=self.start, args=(settings,), daemon=True).start()

    def stop_locked(self):
        self._terminate()
        self.state = "stopped"
        self.detail = ""

    def stop(self):
        with self._lock:
            self.stop_locked()

    def _terminate(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            except Exception:
                pass
        self.proc = None

    def _wait_health(self, timeout_s):
        """Ждём /health: 200 -> готов; 503 -> ещё грузится; конец по timeout."""
        deadline = time.time() + timeout_s
        url = f"http://127.0.0.1:{self.port}/health"
        last_err = ""
        while time.time() < deadline:
            if self.proc is None or self.proc.poll() is not None:
                last_err = "процесс завершился"
                break
            try:
                with urllib.request.urlopen(url, timeout=2) as r:
                    if r.status == 200:
                        return True
            except urllib.error.HTTPError as e:
                # 503 во время загрузки модели — норма
                self.state = "loading"
                try:
                    body = json.loads(e.read().decode("utf-8", "ignore"))
                    msg = body.get("error", {}).get("message", "")
                except Exception:
                    msg = ""
                self.detail = msg or "Загрузка модели в память…"
            except Exception as e:
                last_err = str(e)
            time.sleep(0.5)
        self.detail = self.detail or last_err
        return False

    def _headers(self):
        return {"Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}"}

    def chat_once(self, messages, max_tokens=8, temperature=0.0):
        """Короткий нестриминговый вызов (классификация, выжимки)."""
        body = {
            "messages": messages, "stream": False,
            "max_tokens": int(max_tokens), "temperature": float(temperature),
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"), headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                obj = json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:500]
            raise RuntimeError(f"llama-server {e.code}: {body}") from None
        return obj["choices"][0]["message"].get("content") or ""

    def _probe(self):
        """Короткая генерация: проверяет, что бэкенд реально работает, и греет шейдеры."""
        try:
            payload = json.dumps({
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
                "stream": False,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/v1/chat/completions",
                data=payload, headers=self._headers(), method="POST",
            )
            with urllib.request.urlopen(req, timeout=180) as r:
                return r.status == 200
        except Exception as e:
            log("проба не прошла:", e)
            self.detail = "Проверочная генерация не удалась"
            return False

    def restart_async(self, settings):
        self.stop()
        self.start_async(settings)

    # ------------- HTTP к llama-server -------------
    def chat_stream(self, messages, temperature, top_p, n_predict, thinking,
                    on_token, cancel_event, tools=None):
        """Стриминг ответа. on_token(delta, kind) где kind: content|reasoning.

        Поддерживает tool-calls (agent-режим). Возвращает dict:
        {content, tool_calls: [{id, name, arguments}], stopped}
        """
        if self.state != "ready":
            raise RuntimeError(self.detail or "Модель ещё не готова")
        body = {
            "messages": messages,
            "stream": True,
            "temperature": float(temperature),
            "top_p": float(top_p),
            "max_tokens": int(n_predict),
        }
        # thinking обязан приехать честным bool (см. backend.resolve_thinking)
        body["chat_template_kwargs"] = {"enable_thinking": normalize_thinking(thinking)}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        # DEBUG: дамп запроса к модели
        try:
            import os
            if os.environ.get("RAVEN_DEBUG_PAYLOAD"):
                Path(os.environ["RAVEN_DEBUG_PAYLOAD"]).write_text(
                    json.dumps(body, ensure_ascii=False, indent=1), "utf-8")
        except Exception:
            pass
        payload = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=payload, headers=self._headers(), method="POST",
        )
        chunks = []
        tool_calls = {}
        stopped = False
        think_leak = True  # Qwen3 при thinking-off иногда отдаёт литеральный </think>
        import os as _os
        _dbg = _os.environ.get("RAVEN_DEBUG_RESP")
        _raw = [] if _dbg else None
        try:
            resp = urllib.request.urlopen(req, timeout=300)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")[:500]
            raise RuntimeError(f"llama-server {e.code}: {body}") from None
        try:
            for raw in resp:
                if cancel_event.is_set():
                    stopped = True
                    break
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if _raw is not None and len(_raw) < 400:
                    _raw.append(data[:300])
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                    delta = obj["choices"][0]["delta"]
                    reason = delta.get("reasoning_content") or ""
                    if reason:
                        on_token(reason, "reasoning")
                    content = delta.get("content") or ""
                    if content:
                        if think_leak:
                            content = re.sub(r"^(?:\s*</think>\s*)+", "", content)
                            if content:
                                think_leak = False
                        if content:
                            chunks.append(content)
                            on_token(content, "content")
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        slot = tool_calls.setdefault(
                            idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["arguments"] += fn["arguments"]
                except Exception:
                    continue
        finally:
            resp.close()
        if cancel_event.is_set():
            stopped = True
        if _raw is not None:
            try:
                Path(_dbg).write_text(chr(10).join(_raw), "utf-8")
            except Exception:
                pass
        return {
            "content": "".join(chunks),
            "tool_calls": [tool_calls[i] for i in sorted(tool_calls)],
            "stopped": stopped,
        }
