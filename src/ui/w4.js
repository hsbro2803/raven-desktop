/* ============ Волна 4: оценки, ветвление, дела, health, capture ============ */
"use strict";

/* ---------- тосты ---------- */
function showToast(text, title = "") {
  const box = $("toasts");
  const t = document.createElement("div");
  t.className = "toast";
  t.innerHTML = (title ? '<div class="tt"></div>' : "") + '<div class="tx"></div>';
  if (title) t.querySelector(".tt").textContent = title;
  t.querySelector(".tx").textContent = text;
  box.appendChild(t);
  setTimeout(() => t.remove(), 6000);
}

/* ---------- health-точки ---------- */
function updateHealthDots() {
  const s = state.status;
  if (!s) return;
  const set = (id, ok, tip) => {
    const d = $(id);
    d.className = "hdot " + (ok ? "ok" : "bad");
    d.title = tip;
  };
  set("hdBrain", s.model_state === "ready",
      "Мозг: " + (s.model_state === "ready" ? "готов (" + s.backend_kind.toUpperCase() + ")" : s.model_state));
  // «н/д» (disk_free_gb < 0) — не «всё хорошо»: точка серой не бывает, оставим
  // красной, чтобы странность метрики бросалась в глаза
  set("hdDisk", s.disk_free_gb > 5,
      "Диск: " + (s.disk_free_gb < 0 ? "н/д" : s.disk_free_gb + " ГБ свободно"));
  set("hdRam", s.ram_load < 0 || s.ram_load < 92,
      "ОЗУ загружено: " + (s.ram_load < 0 ? "н/д" : s.ram_load + "%"));
  // VRAM: устройство-уровень виден и vulkan-мозгу; per-process — только CUDA
  const v = s.vram;
  if (v && v.available) {
    const gb = (mb) => (mb / 1024).toFixed(1);
    const who = (v.apps || []).map(
      (a) => a.label + " " + gb(a.mb) + " ГБ").join(", ");
    set("hdVram", v.free_mb >= 1024,
        "VRAM: занято " + gb(v.used_mb) + " из " + gb(v.total_mb)
        + " ГБ, свободно " + gb(v.free_mb)
        + (who ? " · " + who : "")
        + (v.note ? " · " + v.note : ""));
  } else {
    set("hdVram", true,
        "VRAM: н/д (" + (v && v.error ? v.error : "нет данных") + ")");
  }
  set("hdBase", true, "Знания и память: работают");
}

/* клик по VRAM-точке: раскладка памяти тостом (кто сколько держит) */
$("hdVram").onclick = async () => {
  const s = state.status && state.status.vram;
  if (!s) return;
  if (!s.available) {
    showToast("VRAM: н/д (" + (s.error || "нет данных") + ")", "🧠");
    return;
  }
  const gb = (mb) => (mb / 1024).toFixed(1);
  const who = (s.apps || []).length
    ? s.apps.map((a) => a.label + " " + gb(a.mb) + " ГБ").join(", ")
    : "CUDA-воркеров нет";
  showToast("VRAM: занято " + gb(s.used_mb) + " из " + gb(s.total_mb)
    + " ГБ, свободно " + gb(s.free_mb) + " · " + who, "🧠");
};

/* ---------- ▲▼ оценки ---------- */
async function vote(m, vote, btn) {
  try {
    const d = await api("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message_id: m.id || "",
        conversation_id: state.currentId,
        vote,
        answer_length: (m.content || "").length,
        answer_text: (m.content || "").slice(0, 600),
      }),
    });
    btn.classList.add("voted");
    if (d.lesson) showToast(d.lesson, "⌦ Урок записан (+" + d.xp + " XP)");
    else showToast(vote === 1 ? "Спасибо! (+" + d.xp + " XP)" : "Учту (+" + d.xp + " XP)");
  } catch (e) {
    showToast("Оценка не сохранена: " + e.message);
  }
}

/* ---------- ✎ правка и ⑂ форк ---------- */
async function editMessage(m) {
  if (state.generating) return;
  try {
    await api(`/api/conversations/${state.currentId}/truncate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ after_id: m.id }),
    });
  } catch (e) {
    showToast("Не удалось править: " + e.message);
    return;
  }
  // убрать из DOM это сообщение и всё после — проще перезагрузить диалог,
  // затем подставить текст в поле ввода
  const ta = $("input");
  ta.value = m.content;
  autosize();
  ta.focus();
  await selectConversation(state.currentId);
}

async function forkFrom(m) {
  try {
    const d = await api(`/api/conversations/${state.currentId}/fork`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: m.id }),
    });
    showToast("Ветвь создана: «" + d.conversation.title + "»", "⑂ Форк");
    await loadConversations();
    await selectConversation(d.conversation.id);
  } catch (e) {
    showToast("Форк не удался: " + e.message);
  }
}

/* ---------- sources-чипы ---------- */
function renderSources(bubble, sources) {
  if (!sources || !sources.length) return;
  const row = document.createElement("div");
  row.className = "src-row";
  for (const src of sources) {
    const c = document.createElement("span");
    c.className = "src-chip";
    c.innerHTML = "▤ <b></b>";
    c.querySelector("b").textContent = src.doc;
    c.title = "Релевантность " + src.score;
    row.appendChild(c);
  }
  bubble.appendChild(row);
}

/* ---------- ⏰ Дела ---------- */
async function loadTodos() {
  const d = await api("/api/reminders").catch(() => ({ reminders: [] }));
  const box = $("todoList");
  box.innerHTML = "";
  if (!d.reminders.length) {
    box.innerHTML = '<p class="panel-hint">Пока пусто. Добавьте напоминание — Raven подскажет тостом.</p>';
    return;
  }
  for (const r of d.reminders) {
    const el = document.createElement("div");
    el.className = "todo-item";
    const when = r.at ? new Date(r.at * 1000).toLocaleString("ru-RU",
      { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
    el.innerHTML = '<div class="t"></div><span class="w"></span>' +
      '<button class="del" title="Удалить">✕</button>';
    el.querySelector(".t").textContent = r.text + (r.every === "daily" ? " · ежедневно" : "");
    el.querySelector(".w").textContent = when;
    el.querySelector(".del").onclick = async () => {
      await api("/api/reminders/" + r.id, { method: "DELETE" });
      loadTodos();
    };
    box.appendChild(el);
  }
}

$("btnTodo").onclick = () => {
  $("memoryPanel").classList.add("hidden");
  $("knowledgePanel").classList.add("hidden");
  $("nestPanel").classList.add("hidden");
  $("todoPanel").classList.toggle("hidden");
  loadTodos();
};
$("btnTodoClose").onclick = () => $("todoPanel").classList.add("hidden");
$("btnTodoAdd").onclick = addTodo;
$("todoText").addEventListener("keydown", (e) => { if (e.key === "Enter") addTodo(); });

async function addTodo() {
  const text = $("todoText").value.trim();
  if (!text) return;
  const timeVal = $("todoTime").value;
  const daily = $("todoDaily").checked;
  let at = null, every = "";
  if (timeVal) at = new Date(timeVal).getTime() / 1000;
  if (daily) {
    every = "daily";
    if (!at) {
      const [h, m] = (timeVal || "").split(":");
      const d = new Date();
      if (h !== undefined) { d.setHours(+h, +m || 0, 0, 0); }
      else d.setHours(9, 0, 0, 0);
      if (d.getTime() / 1000 < Date.now() / 1000) d.setDate(d.getDate() + 1);
      at = d.getTime() / 1000;
    }
  }
  await api("/api/reminders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, at, every }),
  });
  $("todoText").value = "";
  loadTodos();
}

/* уведомления: опрос каждые 20 с */
let lastNotifTs = Date.now() / 1000 - 5;

/* Системные уведомления: раньше только проверяли permission === granted,
   но никто не запрашивал разрешение — тосты Windows не приходили почти
   никогда. Просим при первом клике по документу (браузер даёт запросить
   только из пользовательского жеста) и перед первой отправкой. */
function ensureNotificationPermission() {
  if (!window.Notification || Notification.permission !== "default") return;
  try { Notification.requestPermission(); } catch (e) {}
}
document.addEventListener("click", ensureNotificationPermission, { once: true });

setInterval(async () => {
  try {
    const d = await api(`/api/notifications?since=${lastNotifTs}`);
    for (const n of d.notifications || []) {
      showToast(n.text, n.title);
      ensureNotificationPermission();
      if (window.Notification && Notification.permission === "granted") {
        try { new Notification(n.title, { body: n.text }); } catch (e) {}
      }
    }
    if ((d.notifications || []).length) lastNotifTs = Date.now() / 1000;
  } catch (e) {}
}, 20000);

/* ---------- ✎ быстрая заметка (Ctrl+Shift+K) ---------- */
$("btnCaptureSave").onclick = saveCapture;
$("btnCaptureClose").onclick = () => $("captureOverlay").classList.add("hidden");
$("captureText").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.ctrlKey) saveCapture();
});
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && e.shiftKey && (e.key === "K" || e.key === "k")) {
    e.preventDefault();
    $("captureOverlay").classList.remove("hidden");
    $("captureText").focus();
  }
});
async function saveCapture() {
  const text = $("captureText").value.trim();
  if (!text) return;
  try {
    await api("/api/capture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    $("captureText").value = "";
    $("captureOverlay").classList.add("hidden");
    showToast("Заметка сохранена в capture.md");
  } catch (e) {
    showToast("Не сохранилось: " + e.message);
  }
}

/* ---------- drag&drop ссылок в знания ---------- */
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", async (e) => {
  e.preventDefault();
  const url = e.dataTransfer.getData("text/uri-list") ||
              e.dataTransfer.getData("text/plain");
  if (!url || !/^https?:\/\//.test(url.trim())) return;
  if (!confirm("Добавить страницу в знания?\n" + url)) return;
  showToast("Читаю страницу…");
  try {
    const d = await api("/api/knowledge/url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: url.trim() }),
    });
    showToast("В знаниях: «" + (d.document.name || "страница") + "» (" +
              d.document.chunks + " фрагм.)");
  } catch (err) {
    showToast("Ссылка не прочиталась: " + err.message);
  }
});

/* ---------- XP/ранг в настройках и «О программе» ---------- */
async function refreshProfileLine() {
  try {
    const d = await api("/api/profile");
    const line = $("stXpLine");
    if (line) {
      line.textContent = `Ранг: ${d.rank} · ${d.xp} XP · оценки ▲${d.feedback.up} ▼${d.feedback.down}` +
        ` · фактов памяти: ${d.memories}`;
    }
    state.profile = d;
  } catch (e) {}
}
