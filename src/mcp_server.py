# -*- coding: utf-8 -*-
"""
MCP-сервер поверх инструментов Raven (Model Context Protocol).

Зачем: умения Raven (поиск по знаниям, файлы, веб, калькулятор, медиа)
становятся доступны другим MCP-клиентам — Claude Desktop, редакторам.
Один маршрут POST /mcp, транспорт Streamable HTTP по спецификации
2025-06-18, сервер без состояния: каждая пара запрос-ответ
самодостаточна, сессии и server-initiated потоки не нужны (GET — 405).

Авторизация — платформенный ключ (Bearer), как у /v1/*.

Политика инструментов: наружу выходят только «auto». У «confirm»
подтверждение — карточка в интерфейсе Raven; в headless-вызове
подтвердить некому, а молча исполнять чужому клиенту run_command или
write_file нельзя. mcp_*-инструменты (прокси к чужим MCP-серверам) тоже
не отдаются: цепочка клиент → Raven → другой сервер → Raven может
закольцеваться.
"""
import json

PROTOCOL_VERSION = "2025-06-18"
KNOWN_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# шире MAX_OUTPUT_CHARS из tools_def: MCP-клиенту (не модели в слоте
# контекста) полезнее получить файл целиком, чем первые 4К символов
MCP_MAX_OUTPUT = 20_000


def tool_schemas(plugins):
    """Схемы MCP (name/description/inputSchema) из auto-инструментов."""
    import tools_def
    out = []
    for t in tools_def.TOOLS_SCHEMA:
        f = t.get("function", {})
        name = f.get("name", "")
        if tools_def.PERMISSIONS.get(name, "confirm") != "auto":
            continue
        out.append({
            "name": name,
            "description": (f.get("description") or "")[:1000],
            "inputSchema": f.get("parameters")
                           or {"type": "object", "properties": {}},
        })
    for sch in plugins.schemas():
        f = sch.get("function", {})
        if (plugins.permission(f.get("name", "")) or "confirm") != "auto":
            continue
        out.append({
            "name": f.get("name", ""),
            "description": (f.get("description") or "")[:1000],
            "inputSchema": f.get("parameters")
                           or {"type": "object", "properties": {}},
        })
    return out


def _rpc(id_, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": id_}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    return msg


def handle_message(msg, *, plugins, run_tool, version, name="raven"):
    """
    Один JSON-RPC-объект -> ответ. None — уведомление (ответа не просит).
    run_tool(name, args) -> str — диспетчер инструментов бэкенда.
    """
    method = msg.get("method", "")
    id_ = msg.get("id")
    if id_ is None:
        return None
    if method == "initialize":
        requested = str((msg.get("params") or {}).get("protocolVersion") or "")
        proto = requested if requested in KNOWN_PROTOCOL_VERSIONS \
            else PROTOCOL_VERSION
        return _rpc(id_, {
            "protocolVersion": proto,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": name, "version": version},
        })
    if method == "ping":
        return _rpc(id_, {})
    if method == "tools/list":
        return _rpc(id_, {"tools": tool_schemas(plugins)})
    if method == "tools/call":
        params = msg.get("params") or {}
        tool = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        if not any(t["name"] == tool for t in tool_schemas(plugins)):
            return _rpc(id_, error={"code": -32602,
                                    "message": f"нет инструмента «{tool}»"})
        out = run_tool(tool, args)
        return _rpc(id_, {
            "content": [{"type": "text", "text": str(out)[:MCP_MAX_OUTPUT]}],
            "isError": str(out).startswith("Ошибка"),
        })
    return _rpc(id_, error={"code": -32601,
                            "message": f"метод не поддерживается: {method}"})


def handle_body(raw, *, plugins, run_tool, version, name="raven"):
    """
    Тело POST -> (http_status, payload|None). Payload None = тела нет
    (уведомления, пустой пакет). Массив обрабатывается поэлементно —
    клиент на спецификации 2025-03-26 мог слать пакет целиком.
    """
    try:
        msg = json.loads(raw.decode("utf-8"))
    except Exception:
        return 400, _rpc(None, error={"code": -32700,
                                      "message": "тело не JSON"})
    if isinstance(msg, list):
        out = []
        for part in msg:
            if isinstance(part, dict):
                res = handle_message(part, plugins=plugins, run_tool=run_tool,
                                     version=version, name=name)
                if res is not None:
                    out.append(res)
        return (200, out) if out else (202, None)
    if not isinstance(msg, dict):
        return 400, _rpc(None, error={"code": -32700,
                                      "message": "тело не JSON-RPC"})
    res = handle_message(msg, plugins=plugins, run_tool=run_tool,
                         version=version, name=name)
    return (200, res) if res is not None else (202, None)
