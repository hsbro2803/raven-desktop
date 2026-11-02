# -*- coding: utf-8 -*-
"""UI волны 10, часть 2: приват-тоггл, поиск-результаты, A/B, выделение, папки."""
from pathlib import Path

# ── index.html ──
p = Path(__file__).resolve().parents[1] / "ui" / "index.html"
s = p.read_text("utf-8")
if "btnPrivate" not in s:
    old = '''      <div class="topbar-spacer"></div>'''
    new = '''      <div class="topbar-spacer"></div>
      <button class="icon-btn" id="btnPrivate" title="Приватный режим — диалог не сохраняется">🕶</button>'''
    assert old in s, "private html"
    s = s.replace(old, new, 1)
if "miAb" not in s:
    old2 = '''        <button id="miBackup">⭳ Бэкап всего (ZIP)</button>'''
    new2 = '''        <button id="miBackup">⭳ Бэкап всего (ZIP)</button>
        <button id="miAb">⚖ A/B: локальная vs облако</button>'''
    assert old2 in s, "ab html"
    s = s.replace(old2, new2, 1)
p.write_text(s, "utf-8")
print("HTML2_OK")

# ── app.js ──
p = Path(__file__).resolve().parents[1] / "ui" / "app.js"
s = p.read_text("utf-8")

# приват-тоггл
if "$(\"btnPrivate\")" not in s:
    old = '''$("btnMic").onclick = toggleMic;'''
    new = '''$("btnMic").onclick = toggleMic;
$("btnPrivate").onclick = () => {
  state.privateMode = !state.privateMode;
  $("btnPrivate").style.color = state.privateMode ? "var(--accent)" : "";
  $("btnPrivate").title = state.privateMode
    ? "Приватный режим ВКЛЮЧЁН — диалог не сохраняется"
    : "Приватный режим — диалог не сохраняется";
  showToast(state.privateMode ? "🕶 Приватный режим включён" : "Приватный режим выключен");
};'''
    assert old in s, "private js"
    s = s.replace(old, new, 1)

# поиск по чатам: расширяем renderConversations
if "searchMessages" not in s:
    old = '''async function loadConversations() {
  const d = await api("/api/conversations");
  state.conversations = d.conversations;
  renderConversations();
}'''
    new = '''async function loadConversations() {
  const d = await api("/api/conversations");
  state.conversations = d.conversations;
  renderConversations();
}

async function searchMessages(q) {
  const box = $("convList");
  if (q.length < 3) return renderConversations();
  try {
    const d = await api("/api/search?q=" + encodeURIComponent(q));
    box.innerHTML = "";
    if (!d.results.length) {
      box.innerHTML = '<p class="panel-hint">Ничего не найдено по сообщениям.</p>';
      return;
    }
    const head = document.createElement("p");
    head.className = "panel-hint";
    head.textContent = `Найдено в сообщениях: ${d.results.length}`;
    box.appendChild(head);
    const seen = new Set();
    for (const r of d.results) {
      if (seen.has(r.conversation_id)) continue;
      seen.add(r.conversation_id);
      const el = document.createElement("div");
      el.className = "conv";
      el.innerHTML = '<span class="t"></span>';
      el.querySelector(".t").textContent = "🔍 " + r.title;
      el.onclick = () => selectConversation(r.conversation_id);
      box.appendChild(el);
    }
  } catch (e) {}
}'''
    assert old in s, "search anchor"
    s = s.replace(old, new, 1)
    s = s.replace('''$("search").addEventListener("input", renderConversations);''',
'''$("search").addEventListener("input", (e) => {
  const q = e.target.value.trim();
  if (q.length >= 3) searchMessages(q);
  else renderConversations();
});''')

# A/B через меню
if "miAb).onclick" not in s:
    old = '''$("miBackup").onclick = () => {'''
    new = '''$("miAb").onclick = async () => {
  const v = $("input").value.trim();
  if (!v) { $("composerMeta").textContent = "Напишите вопрос — сравню ответы"; return; }
  $("input").value = ""; autosize();
  $("composerMeta").textContent = "A/B: опрашиваю обе модели…";
  try {
    const d = await api("/api/ab", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: v }),
    });
    if (!state.currentId) await newConversation();
    appendMessage({ role: "assistant",
      content: "**I.R. (локально):**\\n\\n" + d.local }, false);
    if (d.cloud) appendMessage({ role: "assistant",
      content: `**☁ ${d.cloud_model}:**\\n\\n` + d.cloud }, false);
    scrollBottom(true);
  } catch (e) {
    $("composerMeta").textContent = "A/B: " + e.message;
  }
};
$("miBackup").onclick = () => {'''
    assert old in s, "ab anchor"
    s = s.replace(old, new, 1)

# выделение → мини-меню
if "selMenu" not in s:
    old = '''/* ---------- heartbeat + статус ---------- */'''
    new = '''/* ---------- выделение → объясни/переведи ---------- */
const selMenu = document.createElement("div");
selMenu.id = "selMenu";
selMenu.style.cssText = "position:absolute;z-index:150;display:none;gap:6px;" +
  "background:var(--panel2);border:1px solid var(--accent);border-radius:10px;padding:4px";
selMenu.innerHTML = '<button class="act" data-a="explain">Объясни</button>' +
  '<button class="act" data-a="en">Переведи на EN</button>' +
  '<button class="act" data-a="ru">Переведи на RU</button>';
document.body.appendChild(selMenu);

document.addEventListener("mouseup", (e) => {
  if (selMenu.contains(e.target)) return;
  const sel = window.getSelection().toString().trim();
  const chatBox = $("chat").contains(e.target) || $("chat").matches(e.target);
  if (sel.length > 2 && sel.length < 2000 && chatBox) {
    selMenu.style.display = "flex";
    selMenu.style.left = Math.min(e.clientX, innerWidth - 280) + "px";
    selMenu.style.top = (e.clientY + 8) + "px";
    selMenu.dataset.text = sel;
  } else {
    selMenu.style.display = "none";
  }
});
selMenu.addEventListener("click", (e) => {
  const a = e.target.dataset.a;
  const text = selMenu.dataset.text;
  if (!a || !text) return;
  selMenu.style.display = "none";
  const prompts = {
    explain: "Объясни простыми словами:\\n\\n«" + text + "»",
    en: "Переведи на английский:\\n\\n«" + text + "»",
    ru: "Переведи на русский:\\n\\n«" + text + "»",
  };
  send(prompts[a]);
});

/* ---------- heartbeat + статус ---------- */'''
    assert old in s, "sel anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("APPJS_W10_OK")

# ── style.css ──
p = Path(__file__).resolve().parents[1] / "ui" / "style.css"
s = p.read_text("utf-8")
s += """

#selMenu { position: fixed; }
#selMenu .act { border: 1px solid var(--border); }
#btnPrivate.on { color: var(--accent); }
"""
p.write_text(s, "utf-8")
print("CSS_W10_OK")
