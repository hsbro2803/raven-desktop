# -*- coding: utf-8 -*-
"""Волна 17 UI: кнопка 📎, чипы вложений, drag&drop, 📂 проект, диалоги окна."""
import io

# ---------- index.html ----------
p = "index.html"
s = io.open(p, encoding="utf-8").read()

old = '''        <button class="mic" id="btnMemo" title="Диктофон — голосовая заметка в память">⏺</button>'''
new = '''        <button class="mic" id="btnAttach" title="Прикрепить файл">📎</button>
        <input type="file" id="fileInput" multiple class="hidden">
        <button class="mic" id="btnMemo" title="Диктофон — голосовая заметка в память">⏺</button>'''
assert s.count(old) == 1, "btnMemo"
s = s.replace(old, new)

old = '''      <div class="composer-meta" id="composerMeta"></div>
    </footer>'''
new = '''      <div class="attach-chips hidden" id="attachChips"></div>
      <div class="composer-meta" id="composerMeta"></div>
    </footer>'''
assert s.count(old) == 1, "composer meta"
s = s.replace(old, new)

# кнопка проекта в хедере (рядом с btnTodo)
old = '''      <button class="icon-btn" id="btnTodo" title="Дела и напоминания">⏰</button>'''
new = '''      <button class="icon-btn" id="btnTodo" title="Дела и напоминания">⏰</button>
      <button class="icon-btn" id="btnProject" title="Открыть папку проекта">📂</button>'''
assert s.count(old) == 1, "btnTodo"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("index.html: 📎 + чипы + 📂")

# ---------- raven_window.py: диалоги ----------
p = "raven_window.py"
s = io.open(p, encoding="utf-8").read()
old = '''    def hide_window(self):
        if self.win:
            try:
                self.win.hide()
            except Exception:
                pass
        return "ok"'''
new = '''    def hide_window(self):
        if self.win:
            try:
                self.win.hide()
            except Exception:
                pass
        return "ok"

    def pick_file(self):
        # нативный диалог выбора файлов (можно несколько)
        try:
            res = self.win.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=True)
            return list(res or [])
        except Exception:
            return []

    def pick_folder(self):
        try:
            res = self.win.create_file_dialog(webview.FOLDER_DIALOG)
            return (res[0] if res else "")
        except Exception:
            return ""'''
assert s.count(old) == 1, "hide_window"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("raven_window.py: pick_file/pick_folder")

# ---------- app.js: вложения, drag&drop, проект ----------
p = "app.js"
s = io.open(p, encoding="utf-8").read()

# состояние + рендер чипов + функции
old = '''/* ---------- диктофон ---------- */'''
attach = '''/* ---------- вложения и проект ---------- */
state.attached = [];

function renderAttachChips() {
  const box = $("attachChips");
  if (!state.attached.length) { box.classList.add("hidden"); box.innerHTML = ""; return; }
  box.classList.remove("hidden");
  box.innerHTML = "";
  for (const a of state.attached) {
    const chip = document.createElement("span");
    chip.className = "attach-chip";
    chip.innerHTML = `📄 ${a.name} <b data-p="${a.path}">✕</b>`;
    chip.querySelector("b").onclick = () => {
      state.attached = state.attached.filter((x) => x.path !== a.path);
      renderAttachChips();
    };
    box.appendChild(chip);
  }
}

async function attachByPath(path) {
  const meta = await api("/api/attach_path", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
  state.attached.push(meta);
  renderAttachChips();
}

async function attachByBytes(file) {
  const buf = await file.arrayBuffer();
  const meta = await api("/api/attach", {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream",
               "X-Filename": encodeURIComponent(file.name) },
    body: buf,
  });
  state.attached.push(meta);
  renderAttachChips();
}

$("btnAttach").onclick = async () => {
  try {
    if (window.pywebview && window.pywebview.api &&
        window.pywebview.api.pick_file) {
      const paths = await window.pywebview.api.pick_file();
      for (const p of paths || []) await attachByPath(p);
    } else {
      $("fileInput").click();
      return;
    }
  } catch (e) { $("composerMeta").textContent = "📎 " + e.message; }
};

$("fileInput").onchange = async () => {
  for (const f of $("fileInput").files) {
    try { await attachByBytes(f); }
    catch (e) { $("composerMeta").textContent = "📎 " + e.message; }
  }
  $("fileInput").value = "";
};

["dragover", "drop"].forEach((evName) => {
  document.addEventListener(evName, (e) => e.preventDefault());
});
document.addEventListener("drop", async (e) => {
  for (const f of e.dataTransfer?.files || []) {
    try { await attachByBytes(f); }
    catch (err) { $("composerMeta").textContent = "📎 " + err.message; }
  }
});

$("btnProject").onclick = async () => {
  try {
    let path = "";
    if (window.pywebview && window.pywebview.api &&
        window.pywebview.api.pick_folder) {
      path = await window.pywebview.api.pick_folder();
    }
    if (!path) { $("composerMeta").textContent = "Папка не выбрана"; return; }
    const res = await api("/api/project", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    $("composerMeta").textContent = "Проект открыт: " + res.path;
    showToast("Проект открыт: " + res.path, "📂");
  } catch (e) {
    $("composerMeta").textContent = "Проект: " + e.message;
  }
};

/* ---------- диктофон ---------- */'''
assert s.count(old) == 1, "dictophone anchor"
s = s.replace(old, attach)

# отправка: добавить вложения к сообщению
old = '''async function send(text) {'''
new = '''async function send(text) {
  if (state.attached.length) {
    const list = state.attached.map((a) => a.path).join("; ");
    text = text + "\\n\\n[Пользователь прикрепил файлы — прочитай их "
         + "инструментом read_file: " + list + "]";
    state.attached = [];
    renderAttachChips();
  }'''
assert s.count(old) == 1, "send anchor"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("app.js: вложения + drag&drop + проект")
