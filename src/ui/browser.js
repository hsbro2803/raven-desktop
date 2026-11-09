/* ============ Волна 24: 🌐 встроенный браузер (вдохновлено ZCode) ============
   Настоящие страницы — через <webview> оболочки Electron (своя изоляция
   процессов, без node). В Edge --app / RavenWindow webview нет — панель
   честно предлагает системный браузер. Мост агента: инструмент
   browser_open ставит browser_open_url в /api/status — панель сама
   открывается и едет на адрес. Порядок скриптов: … → w4 → browser
   (инвариант, см. ARCHITECTURE «не сломать»). */
"use strict";

(function () {
  const IS_ELECTRON = /Electron/i.test(navigator.userAgent);
  let view = null;
  let viewReady = false;
  let lastAgentUrl = "";
  let pendingUrl = "";

  const $id = (id) => document.getElementById(id);
  const panel = () => $id("browserPanel");
  const urlBox = () => $id("browUrl");

  function normalize(input) {
    let u = String(input || "").trim();
    if (!u) return "";
    if (/^(https?:\/\/|about:|file:)/i.test(u)) return u;
    // «что-то точка что-то» — домен; иначе это поисковый запрос
    if (/^[\w-]+(\.[\w-]+)+(\/|$|\?|:)/.test(u)) return "https://" + u;
    return "https://duckduckgo.com/?q=" + encodeURIComponent(u);
  }

  function navigate(url) {
    const u = normalize(url);
    if (!u) return;
    urlBox().value = u;
    if (!IS_ELECTRON) return;          // fallback-режим: только адресная строка
    view = view || $id("browserView");
    if (!viewReady) {
      pendingUrl = u;                  // доедет на dom-ready
      view.addEventListener("dom-ready", () => {
        viewReady = true;
        if (pendingUrl) { view.loadURL(pendingUrl); pendingUrl = ""; }
      }, { once: true });
      return;
    }
    view.loadURL(u);
  }

  function showPanel() {
    panel().classList.remove("hidden");
    if (IS_ELECTRON) {
      $id("browHost").style.display = "";
      $id("browHint").textContent = "Настоящие страницы в оболочке Raven " +
        "Desktop. Внешние сайты изолированы: они не видят ваши чаты и не " +
        "могут вызывать API Raven.";
    } else {
      // честный fallback: webview есть только у Electron-оболочки
      $id("browHost").style.display = "none";
      $id("browHint").innerHTML =
        "Режим без Electron (Edge --app / RavenWindow): встроенные страницы " +
        "недоступны. <button id='browExternal' class='btn-new'>" +
        "Открыть в системном браузере</button>";
      const ext = document.getElementById("browExternal");
      if (ext) ext.onclick = () => {
        const u = normalize(urlBox().value);
        if (u) window.open(u, "_blank");
      };
    }
    const u = urlBox().value;
    if (u) navigate(u);
  }

  function hidePanel() { panel().classList.add("hidden"); }

  /* ---------- навигация и кнопки ---------- */
  $id("btnBrowser").onclick = showPanel;
  $id("btnBrowserClose").onclick = hidePanel;
  $id("browGo").onclick = () => navigate(urlBox().value);
  urlBox().addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.stopPropagation(); navigate(urlBox().value); }
  });
  $id("browBack").onclick = () => { if (viewReady) view.goBack(); };
  $id("browFwd").onclick = () => { if (viewReady) view.goForward(); };
  $id("browReload").onclick = () => { if (viewReady) view.reload(); };

  if (IS_ELECTRON) {
    view = $id("browserView");
    // адресная строка следует за страницей (переходы внутри сайтов)
    view.addEventListener("did-navigate", (e) => {
      if (e.url) urlBox().value = e.url;
    });
    view.addEventListener("did-navigate-in-page", (e) => {
      if (e.url) urlBox().value = e.url;
    });
  }

  /* ---------- мост агента: browser_open → панель едет на адрес ---------- */
  window._browserOnStatus = (s) => {
    const u = s && s.browser_open_url;
    if (!u || u === lastAgentUrl) return;
    lastAgentUrl = u;
    showPanel();
    navigate(u);
  };
})();
