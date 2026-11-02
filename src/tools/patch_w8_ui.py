# -*- coding: utf-8 -*-
"""Патч волны 8 (UI): логика Telegram/MCP/импорта в app.js."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "ui" / "app.js"
s = p.read_text("utf-8")

# 1) заполнение полей при открытии настроек
if "stTgToken" not in s:
    old = '''  const pk = cfg.platform_key || "";'''
    new = '''  $("stTgToken").value = cfg.tg_token || "";
  $("stTgUsers").value = cfg.tg_allowed_users || "";
  $("stTgEnabled").checked = !!cfg.tg_enabled;
  $("stTgStatus").textContent = st && st.tg_status && st.tg_status.running
    ? "— работает" : "— не запущен";
  $("stMcpServers").value = cfg.mcp_servers || "[]";
  $("stMcpStatus").textContent = st ? `MCP-инструментов у агента: ${st.mcp_tools || 0}` : "";
  const pk = cfg.platform_key || "";'''
    assert old in s, "fill anchor"
    s = s.replace(old, new, 1)

# 2) сохранение полей
if "tg_token" not in s:
    old = '''        thinking: $("stThinking").value === "on" ? true :'''
    new = '''        tg_token: $("stTgToken").value.trim(),
        tg_enabled: $("stTgEnabled").checked,
        tg_allowed_users: $("stTgUsers").value.trim(),
        mcp_servers: $("stMcpServers").value.trim() || "[]",
        thinking: $("stThinking").value === "on" ? true :'''
    assert old in s, "save anchor"
    s = s.replace(old, new, 1)

# 3) импорт файла
if "importFile" not in s:
    old = '''/* ---------- heartbeat + статус ---------- */'''
    new = '''/* ---------- импорт переписок ---------- */
$("importFile").addEventListener("change", async () => {
  const f = $("importFile").files[0];
  if (!f) return;
  $("stImportStatus").textContent = `Читаю ${f.name}…`;
  try {
    const r = await fetch("/api/import", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream",
                 "X-Filename": encodeURIComponent(f.name) },
      body: await f.arrayBuffer(),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
    if (d.source === "ravenos") {
      $("stImportStatus").textContent = `Знания RAVEN OS: +${d.memories} фактов в память`;
    } else {
      $("stImportStatus").textContent =
        `${d.source}: импортировано диалогов ${d.conversations}, сообщений ${d.messages}`;
    }
    loadConversations();
    showToast($("stImportStatus").textContent, "⭳ Импорт");
  } catch (e) {
    $("stImportStatus").textContent = "Ошибка: " + e.message;
  }
  $("importFile").value = "";
});

/* ---------- heartbeat + статус ---------- */'''
    assert old in s, "hb anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("APPJS_W8_OK")
