# -*- coding: utf-8 -*-
"""MCP-клиент Raven (волна 8): stdio-транспорт на чистом stdlib.

MCP (Model Context Protocol) stdio: JSON-RPC 2.0, по одному сообщению на
строку stdin/stdout. Поддержан минимум: initialize -> tools/list -> tools/call.
"""
import json
import queue
import re
import subprocess
import threading
import time

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


class MCPClient:
    def __init__(self, name: str, command: str):
        self.name = name
        self.command = command
        self.proc = None
        self.tools = []
        self.last_error = ""
        self._req_id = 0
        self._queue = queue.Queue()

    # ---------- транспорт ----------
    def _start_proc(self):
        self.proc = subprocess.Popen(
            self.command, shell=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", bufsize=1,
            creationflags=CREATE_NO_WINDOW)
        threading.Thread(target=self._read_loop, daemon=True).start()

    def _read_loop(self):
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._queue.put(json.loads(line))
            except Exception:
                continue

    def _request(self, method: str, params: dict = None, timeout: float = 20):
        self._req_id += 1
        rid = self._req_id
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                obj = self._queue.get(timeout=0.3)
            except queue.Empty:
                continue
            if obj.get("id") == rid:
                if "error" in obj:
                    raise RuntimeError(f"{self.name}: {obj['error'].get('message', '?')}")
                return obj.get("result", {})
            # нотификации/чужие ответы — пропускаем
        raise TimeoutError(f"{self.name}: {method} не ответил за {timeout} c")

    def _notify(self, method: str, params: dict = None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    # ---------- lifecycle ----------
    def start(self):
        try:
            self._start_proc()
            self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "raven", "version": "1.0"}},
                timeout=25)
            self._notify("notifications/initialized")
            res = self._request("tools/list", {}, timeout=20)
            self.tools = res.get("tools") or []
            return True
        except Exception as e:
            self.last_error = str(e)
            self.stop()
            return False

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None

    # ---------- вызов ----------
    def call_tool(self, tool_name: str, args: dict) -> str:
        res = self._request("tools/call",
                            {"name": tool_name, "arguments": args},
                            timeout=120)
        parts = []
        for item in (res.get("content") or []):
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
        text = "\n".join(parts).strip()
        if res.get("isError"):
            return "Ошибка: " + (text or "инструмент сообщил об ошибке")
        return text or "(пустой результат)"


class MCPManager:
    """Несколько MCP-серверов -> реестр инструментов для агента."""

    def __init__(self):
        self.clients = {}
        self.tool_map = {}   # safe_name -> (client_name, original_name, schema)

    @staticmethod
    def safe_name(server: str, tool: str) -> str:
        return "mcp_" + re.sub(r"\W+", "_", f"{server}_{tool}")[:48]

    def apply_config(self, servers: list) -> dict:
        for c in self.clients.values():
            c.stop()
        self.clients.clear()
        self.tool_map.clear()
        errors = {}
        for srv in servers[:8]:
            name = re.sub(r"\W+", "_", str(srv.get("name", "")))[:24] or f"srv{len(self.clients)}"
            cmd = str(srv.get("command", "")).strip()
            if not cmd:
                continue
            client = MCPClient(name, cmd)
            if client.start():
                self.clients[name] = client
                for t in client.tools:
                    tname = t.get("name", "")
                    safe = self.safe_name(name, tname)
                    self.tool_map[safe] = (name, tname, t)
            else:
                errors[name] = client.last_error
        return {"servers": len(self.clients), "tools": len(self.tool_map),
                "errors": errors}

    def get_tools_schema(self) -> list:
        out = []
        for safe, (_cname, _tname, t) in self.tool_map.items():
            out.append({
                "type": "function",
                "function": {
                    "name": safe,
                    "description": (t.get("description") or safe)[:500],
                    "parameters": t.get("inputSchema") or {"type": "object",
                                                           "properties": {}},
                },
            })
        return out

    def call(self, safe_name: str, args: dict) -> str:
        entry = self.tool_map.get(safe_name)
        if not entry:
            return f"Ошибка: MCP-инструмент {safe_name} не найден"
        cname, tname, _ = entry
        client = self.clients.get(cname)
        if not client or not client.alive():
            return f"Ошибка: MCP-сервер {cname} не запущен"
        try:
            return client.call_tool(tname, args)[:4000]
        except Exception as e:
            return f"Ошибка: {e}"

    def stop_all(self):
        for c in self.clients.values():
            c.stop()
        self.clients.clear()
        self.tool_map.clear()
