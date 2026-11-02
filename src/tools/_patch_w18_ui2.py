# -*- coding: utf-8 -*-
"""Волна 18 UI1-fix: хук вместо обёртки + вызов из voice.js."""
import io

# 1) app.js: убрать wrapper-переопределение, оставить хук
p = "app.js"
s = io.open(p, encoding="utf-8").read()
old = '''const _origToggleWake = toggleWakeAlways;
toggleWakeAlways = function () {
  _origToggleWake();
  setWakeTray(!!state.wakeAlways);
};

'''
new = '''window.__onWakeToggle = (on) => setWakeTray(on);

'''
assert s.count(old) == 1, "wrapper"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("app.js: хук __onWakeToggle")

# 2) voice.js: toggleWakeAlways вызывает хук в конце
p = "voice.js"
s = io.open(p, encoding="utf-8").read()
old = '''  $("btnWake").classList.toggle("on", state.wakeAlways);
  $("composerMeta").textContent = state.wakeAlways
    ? "🌙 Спящий режим: жду «Рэйвен» из трея"
    : "Спящий режим выключен";
  if (state.wakeAlways) wakeAlwaysRun();
  else if (state.wakeStopFn) state.wakeStopFn();
}'''
new = '''  $("btnWake").classList.toggle("on", state.wakeAlways);
  $("composerMeta").textContent = state.wakeAlways
    ? "🌙 Спящий режим: жду «Рэйвен» из трея"
    : "Спящий режим выключен";
  if (state.wakeAlways) wakeAlwaysRun();
  else if (state.wakeStopFn) state.wakeStopFn();
  if (window.__onWakeToggle) {
    try { window.__onWakeToggle(state.wakeAlways); } catch (e) {}
  }
}'''
assert s.count(old) == 1, "toggle tail"
s = s.replace(old, new)
io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("voice.js: хук вызывается")
