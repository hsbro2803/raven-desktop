# -*- coding: utf-8 -*-
"""MCP-сервер SQLite для Raven (собственный, под mcp-SDK v2 / MCPServer).

Архивный mcp-server-sqlite несовместим с новым SDK — свой даёт нужное:
чтение, запись, список таблиц и импорт CSV прямо в базу (прикрепил CSV →
SQL-запросы).

Запуск: python raven_sqlite_mcp.py --db-path L:\\путь\\база.db
"""
import argparse
import csv
import sqlite3

from mcp.server.mcpserver import MCPServer

DB = ""
server = MCPServer(
    name="raven-sqlite",
    instructions=("SQLite-база данных владельца. read_query — для вопросов "
                  "данными, load_csv — импорт прикреплённых CSV, write_query — "
                  "изменения (требуют подтверждения владельца)."))


def _conn():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def list_tables() -> str:
    """Список таблиц в базе."""
    conn = _conn()
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    conn.close()
    return "\n".join(r["name"] for r in rows) or "(база пуста)"


def read_query(query: str) -> str:
    """Выполнить SELECT/PRAGMA/WITH-запрос и вернуть строки как текст."""
    q = query.strip().lstrip(";").strip()
    if not q.upper().startswith(("SELECT", "PRAGMA", "WITH")):
        return "Ошибка: read_query принимает только SELECT/PRAGMA/WITH"
    conn = _conn()
    try:
        rows = conn.execute(q).fetchmany(200)
    except Exception as e:
        return f"Ошибка запроса: {e}"
    conn.close()
    if not rows:
        return "(0 строк)"
    head = " | ".join(rows[0].keys())
    body = "\n".join(" | ".join(str(v) for v in r) for r in rows)
    return head + "\n" + body


def write_query(query: str) -> str:
    """Выполнить INSERT/UPDATE/CREATE/DELETE (изменяет данные)."""
    q = query.strip().lstrip(";").strip()
    if not q.upper().startswith(("INSERT", "UPDATE", "CREATE", "DELETE",
                                 "DROP", "ALTER")):
        return "Ошибка: write_query — только изменяющие запросы"
    conn = _conn()
    try:
        cur = conn.execute(q)
        conn.commit()
        n = cur.rowcount
    except Exception as e:
        return f"Ошибка: {e}"
    conn.close()
    return f"ОК, затронуто строк: {max(n, 0)}"


def load_csv(csv_path: str, table: str) -> str:
    """Импортировать CSV-файл (с заголовком) в таблицу базы."""
    safe = "".join(c for c in table if c.isalnum() or c == "_")[:60]
    if not safe:
        return "Ошибка: некорректное имя таблицы"
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            sample = f.read(4096)
            f.seek(0)
            dialect = csv.Sniffer().sniff(sample) if sample else csv.excel
            reader = csv.reader(f, dialect)
            head = next(reader)
            cols = ["".join(c if c.isalnum() else "_" for c in h)[:40]
                    or f"col{i}" for i, h in enumerate(head)]
            conn = _conn()
            conn.execute("DROP TABLE IF EXISTS " + safe)
            conn.execute("CREATE TABLE " + safe + " ("
                         + ", ".join('"' + c + '"' for c in cols) + ")")
            n = 0
            for row in reader:
                conn.execute(
                    "INSERT INTO " + safe + " VALUES ("
                    + ", ".join("?" * len(cols)) + ")",
                    [v[:2000] for v in row[:len(cols)]])
                n += 1
            conn.commit()
            conn.close()
            return f"ОК: {n} строк импортировано в таблицу {safe}"
    except Exception as e:
        return f"Ошибка импорта: {e}"


server.add_tool(list_tables, "list_tables",
                description="Список таблиц в базе")
server.add_tool(read_query, "read_query",
                description="SELECT/PRAGMA/WITH — читать данные")
server.add_tool(write_query, "write_query",
                description="INSERT/UPDATE/CREATE/DELETE — изменять данные")
server.add_tool(load_csv, "load_csv",
                description="Импорт CSV-файла в таблицу")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-path", required=True)
    args = parser.parse_args()
    DB = args.db_path
    import asyncio
    asyncio.run(server.run_stdio_async())
