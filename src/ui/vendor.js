/* ============ Ленивая загрузка тяжёлых вендорских библиотек ============
   ~4.5 МБ (mermaid 3.3, three 0.6, katex 0.28, chart 0.2, jszip 0.1) раньше
   качались и исполнялись при КАЖДОМ старте окна, хотя нужны только под
   конкретный артефакт или граф памяти. Остались синхронными только те, без
   которых первый рендер чата невозможен: marked, DOMPurify, highlight.js. */
"use strict";

const VENDOR_LOADERS = {};

function loadVendor(name, srcs) {
  if (VENDOR_LOADERS[name]) return VENDOR_LOADERS[name];
  VENDOR_LOADERS[name] = new Promise((resolve, reject) => {
    let i = 0;
    const next = () => {
      if (i >= srcs.length) { resolve(); return; }
      const s = document.createElement("script");
      s.src = srcs[i++];
      s.onload = next;
      s.onerror = () => reject(new Error("не загрузился " + s.src));
      document.head.appendChild(s);
    };
    next();
  });
  return VENDOR_LOADERS[name];
}

const ensureKatex = () => loadVendor("katex", ["/vendor/katex.min.js", "/vendor/auto-render.min.js"]);
const ensureThree = () => loadVendor("three", ["/vendor/three.min.js", "/vendor/OrbitControls.js"]);
const ensureMermaid = () => loadVendor("mermaid", ["/vendor/mermaid.min.js"]);
const ensureChart = () => loadVendor("chart", ["/vendor/chart.umd.js"]);
const ensureJSZip = () => loadVendor("jszip", ["/vendor/jszip.min.js"]);
