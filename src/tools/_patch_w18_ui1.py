# -*- coding: utf-8 -*-
"""Волна 18 UI1 (исправление): без регекс-поиска save-вызова."""
import io

p = "app.js"
s = io.open(p, encoding="utf-8").read()

# 1a) openSettings: загрузка новых полей
old = '''  $("stBriefingCity").value = cfg.briefing_city || "";'''
new = '''  $("stBriefingCity").value = cfg.briefing_city || "";
  $("stProjectDir").value = cfg.project_dir || "";
  $("stSttEngine").value = cfg.stt_engine || "auto";
  $("stWakeAlways").checked = !!state.wakeAlways;'''
assert s.count(old) == 1, "openSettings load"
s = s.replace(old, new)

# 1b) save payload: stt_engine
old = '''      briefing_city: $("stBriefingCity").value.trim(),'''
new = '''      briefing_city: $("stBriefingCity").value.trim(),
      stt_engine: $("stSttEngine").value,'''
assert s.count(old) == 1, "save payload"
s = s.replace(old, new)

# 1c) синк wake при сохранении + очистка проекта
old2 = '''$("btnRestartBrain").onclick = async () => {'''
sync_block = '''const _syncWakeFromSettings = () => {
  const want = $("stWakeAlways").checked;
  if (want !== !!state.wakeAlways) toggleWakeAlways();
};
$("btnSaveSettings").addEventListener("click", _syncWakeFromSettings);
$("stProjectClear").onclick = async () => {
  try {
    await api("/api/project", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: "" }),
    });
    $("stProjectDir").value = "";
    $("composerMeta").textContent = "Проект очищен";
  } catch (e) { $("composerMeta").textContent = "Проект: " + e.message; }
};
async function setWakeTray(on) {
  try {
    await api("/api/wake_state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on }),
    });
  } catch (e) {}
}
const _origToggleWake = toggleWakeAlways;
toggleWakeAlways = function () {
  _origToggleWake();
  setWakeTray(!!state.wakeAlways);
};

$("btnRestartBrain").onclick = async () => {'''
assert s.count(old2) == 1, "restart anchor"
s = s.replace(old2, sync_block)

# 1d) boot wake уведомляет трей
old3 = '''if (state.wakeAlways) {
  setTimeout(() => {
    $("btnWake").classList.add("on");
    wakeAlwaysRun();
  }, 3000);
}'''
new3 = '''if (state.wakeAlways) {
  setTimeout(() => {
    $("btnWake").classList.add("on");
    wakeAlwaysRun();
    fetch("/api/wake_state", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on: true }) }).catch(() => {});
  }, 3000);
}'''
assert s.count(old3) == 1, "boot wake"
s = s.replace(old3, new3)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("app.js: настройки + wake-трей синк")
