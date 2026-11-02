# -*- coding: utf-8 -*-
"""Патч: редактор датасета V14 (бэкенд-роуты + UI-панель в настройках)."""
from pathlib import Path

# ── backend.py: роуты /api/v14/* ──
p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

if '"/api/v14/build"' not in s:
    old = '''                if path == "/api/hygiene":'''
    new = '''                if path == "/api/v14/build":
                    state["v14_pairs"] = store.export_dialogue_pairs()
                    return self._json({"pairs": len(state["v14_pairs"])})
                if path == "/api/v14/save":
                    out = Path(artifacts_root.parent) / "v14_dataset.jsonl"
                    with out.open("w", encoding="utf-8") as f:
                        for r in state["v14_pairs"]:
                            f.write(json.dumps(r, ensure_ascii=False) + "\\n")
                    return self._json({"saved": len(state["v14_pairs"]),
                                       "path": str(out)})
                if path == "/api/hygiene":'''
    assert old in s, "v14 post anchor"
    s = s.replace(old, new, 1)

if 'path.startswith("/api/v14/pairs")' not in s:
    old = '''                if path == "/api/tg/status":'''
    new = '''                if path == "/api/v14/pairs":
                    return self._json({"pairs": state.get("v14_pairs", [])})
                if path.startswith("/api/v14/pairs/"):
                    idx = int(path.rsplit("/", 1)[1])
                    if 0 <= idx < len(state.get("v14_pairs", [])):
                        removed = state["v14_pairs"].pop(idx)
                        return self._json({"ok": True, "removed": removed["messages"][1]["content"][:60]})
                    return self._json({"error": "нет такой пары"}, 404)
                if path == "/api/tg/status":'''
    assert old in s, "v14 get anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("BACKEND_V14_OK")

# ── index.html: панель датасета ──
p = Path(__file__).resolve().parents[1] / "ui" / "index.html"
s = p.read_text("utf-8")
if "Датасет V14" not in s:
    old = '''    <hr class="sep">
    <h3 class="st-h">Платформа — Raven как локальный API</h3>'''
    new = '''    <hr class="sep">
    <h3 class="st-h">Датасет V14 (дообучение)</h3>
    <div class="settings-actions" style="justify-content:flex-start">
      <button class="foot-btn" id="btnDsBuild">Собрать из диалогов</button>
      <button class="foot-btn" id="btnDsSave">Сохранить JSONL</button>
    </div>
    <p class="panel-hint" id="stDsStatus">Соберите пары вопрос-ответ, вычеркните плохие —
      и отдайте файл обучению (src/tools/train_v14_qlora.py).</p>
    <div class="memory-list" id="dsList" style="max-height:180px"></div>
    <hr class="sep">
    <h3 class="st-h">Платформа — Raven как локальный API</h3>'''
    assert old in s, "ds html anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("HTML_V14_OK")

# ── app.js: логика панели ──
p = Path(__file__).resolve().parents[1] / "ui" / "app.js"
s = p.read_text("utf-8")
if "btnDsBuild" not in s:
    old = '''  $("btnRestartBrain").onclick = async () => {'''
    new = '''  $("btnDsBuild").onclick = async () => {
    const d = await api("/api/v14/build", { method: "POST" });
    $("stDsStatus").textContent = `Собрано пар: ${d.pairs}`;
    renderDs();
  };
  $("btnDsSave").onclick = async () => {
    const d = await api("/api/v14/save", { method: "POST" });
    $("stDsStatus").textContent = `Сохранено ${d.saved} пар → ${d.path}`;
    showToast(`Датасет сохранён: ${d.saved} пар`, "⌦ V14");
  };
  function renderDs() {
    api("/api/v14/pairs").then((d) => {
      const box = $("dsList");
      box.innerHTML = "";
      d.pairs.forEach((pr, idx) => {
        const el = document.createElement("div");
        el.className = "memory-item";
        el.innerHTML = '<div class="c"></div><button class="del" title="Вычеркнуть">✕</button>';
        el.querySelector(".c").textContent =
          pr.messages[1]["content"].slice(0, 70);
        el.querySelector(".del").onclick = async () => {
          await api("/api/v14/pairs/" + idx, { method: "DELETE" });
          renderDs();
        };
        box.appendChild(el);
      });
    });
  }
  $("btnRestartBrain").onclick = async () => {'''
    assert old in s, "ds js anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("APPJS_V14_OK")
