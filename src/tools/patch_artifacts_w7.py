# -*- coding: utf-8 -*-
"""Патч artifacts.js: рендеры SVG/HTML/Mermaid/Chart + скриншоты в ленте."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "ui" / "artifacts.js"
s = p.read_text("utf-8")

# ── 1) иконки и подписи новых типов в карточке ──
old = '''  const icon = a.kind === "scene3d" ? "⬡" : a.kind === "melody" ? "♪" : "⎘";
  const label = a.kind === "scene3d" ? "3D-сцена" : a.kind === "melody" ? "Мелодия" : "Файл";'''
new = '''  const META = {
    scene3d: ["⬡", "3D-сцена"], melody: ["♪", "Мелодия"],
    svg: ["✦", "Векторная картинка"], html: ["⌘", "HTML-страница"],
    mermaid: [" diagram", "Диаграмма"], chart: ["▟", "График"],
    file: ["⎘", "Файл"],
  };
  const [icon, label] = META[a.kind] || META.file;'''
assert old in s, "icon anchor"
s = s.replace(old, new, 1)

# ── 2) рендеры новых типов ──
old2 = '''  if (a.kind === "scene3d") {'''
new2 = '''  if (a.kind === "svg") {
    // через <img>: скрипты внутри SVG гарантированно не исполняются
    const b64 = btoa(unescape(encodeURIComponent(a.content)));
    const img = document.createElement("img");
    img.className = "art-svg";
    img.src = "data:image/svg+xml;base64," + b64;
    img.alt = a.name;
    body.appendChild(img);
  } else if (a.kind === "html") {
    const frame = document.createElement("iframe");
    frame.className = "art-html";
    frame.setAttribute("sandbox", "allow-scripts");
    frame.srcdoc = a.content;
    body.appendChild(frame);
  } else if (a.kind === "mermaid") {
    const holder = document.createElement("div");
    holder.className = "art-mermaid";
    holder.textContent = a.content;
    body.appendChild(holder);
    if (window.mermaid) {
      try {
        mermaid.initialize({ startOnLoad: false, theme: "dark",
                             fontFamily: "Segoe UI" });
        mermaid.run({ nodes: [holder] }).catch(() => {});
      } catch (e) {
        holder.classList.add("art-error");
        holder.textContent = "Mermaid: " + e.message;
      }
    }
  } else if (a.kind === "chart") {
    const canvas = document.createElement("canvas");
    canvas.height = 240;
    body.appendChild(canvas);
    if (window.Chart) {
      try {
        const cfg = JSON.parse(a.content);
        cfg.options = Object.assign({ responsive: true,
          plugins: { legend: { labels: { color: "#e9e6df" } } } },
          cfg.options || {});
        if (cfg.options.scales === undefined) cfg.options.scales = {};
        for (const ax of Object.values(cfg.options.scales)) {
          ax.ticks = Object.assign({ color: "#8b93a1" }, ax.ticks || {});
        }
        new Chart(canvas, cfg);
      } catch (e) {
        body.classList.add("art-error");
        body.textContent = "Chart: " + e.message;
      }
    }
  } else if (a.kind === "scene3d") {'''
assert old2 in s, "render anchor"
s = s.replace(old2, new2, 1)

# ── 3) гнездо: иконки новых типов ──
old3 = '''    el.innerHTML = `<span class="art-ico">${a.kind === "scene3d" ? "⬡" : a.kind === "melody" ? "♪" : "⎘"}</span>` +'''
new3 = '''    const ico = a.kind === "scene3d" ? "⬡" : a.kind === "melody" ? "♪"
      : a.kind === "svg" ? "✦" : a.kind === "html" ? "⌘"
      : a.kind === "mermaid" ? " diagram" : a.kind === "chart" ? "▟" : "⎘";
    el.innerHTML = `<span class="art-ico">${ico}</span>` +'''
assert old3 in s, "nest anchor"
s = s.replace(old3, new3, 1)

p.write_text(s, "utf-8")
print("ARTIFACTS_W7_OK")

# ── 4) app.js: скриншот картинкой в ленте инструментов ──
p = Path(__file__).resolve().parents[1] / "ui" / "app.js"
s = p.read_text("utf-8")
old4 = '''  } else if (step) {
    step.classList.add(ev.ok === false ? "fail" : "ok");
    const st = step.querySelector(".st");
    st.textContent = ev.ok === false ? "ошибка" : "готово";'''
new4 = '''  } else if (step) {
    step.classList.add(ev.ok === false ? "fail" : "ok");
    const st = step.querySelector(".st");
    st.textContent = ev.ok === false ? "ошибка" : "готово";
    if (ev.tool === "screenshot") {
      const m = (ev.result || "").match(/screenshot_\\d{8}_\\d{6}\\.png/);
      if (m) {
        const img = document.createElement("img");
        img.className = "tool-shot";
        img.src = "/api/screenshots/" + m[0];
        img.alt = "скриншот";
        step.appendChild(img);
      }
    }'''
assert old4 in s, "shot anchor"
s = s.replace(old4, new4, 1)
p.write_text(s, "utf-8")
print("APP_SHOT_OK")
