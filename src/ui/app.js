/* ============ Raven UI (волна 1) ============ */
"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  privateMode: false,
  conversations: [],
  currentId: null,
  generating: false,
  status: null,
  overlayDone: false,
  settings: null,      // кэш настроек для фона/озвучки
  recording: false,
  audio: null,         // текущий <audio> TTS
  thinkOverride: null, // thinking-чип: null = как в настройках, true/false
};

/* доступ с телефона: ссылка приходит с ?key=... — запоминаем ключ
   и убираем его из адресной строки, чтобы не остался в истории вкладки */
(function captureLanKey() {
  try {
    const k = new URLSearchParams(location.search).get("key");
    if (k) {
      localStorage.setItem("ravenLanKey", k);
      history.replaceState(null, "", location.pathname);
    }
  } catch (e) {}
})();

function lanKey() { return localStorage.getItem("ravenLanKey") || ""; }

/* для <audio>/<img>/download-ссылок заголовки задать нельзя — ключ едет
   в адресе (привратник принимает оба варианта) */
function withKey(url) {
  const k = lanKey();
  if (!k || !url || String(url).includes("key=")) return url;
  return url + (String(url).includes("?") ? "&" : "?") + "key=" + encodeURIComponent(k);
}

/* ---------- markdown ---------- */
marked.setOptions({ gfm: true, breaks: true });

function renderMd(raw) {
  const html = marked.parse(raw || "");
  return DOMPurify.sanitize(html, { ADD_ATTR: ["target", "rel"] });
}

function renderMath(scope) {
  if (window.renderMathInElement) {
    try {
      renderMathInElement(scope, {
        delimiters: [
          {left: "$$", right: "$$", display: true},
          {left: "\[", right: "\]", display: true},
          {left: "\(", right: "\)", display: false},
        ],
        throwOnError: false,
      });
    } catch (e) {}
    return;
  }
  // KaTeX теперь ленивый: пока едет — формулы остаются сырым текстом,
  // догрузка дорисовывает то, что ещё в DOM
  ensureKatex().then(() => {
    if (scope.isConnected) renderMath(scope);
  }).catch(() => {});
}

function enhanceCode(scope, cacheEl) {
  // cacheEl — стриминговое сообщение: DOM пересобирается каждый тик, и без
  // кэша highlight гонял все блоки кода заново каждый кадр
  const cache = cacheEl ? (cacheEl._hlCache || (cacheEl._hlCache = [])) : null;
  scope.querySelectorAll("pre code").forEach((block, idx) => {
    const src = block.textContent;
    const cached = cache && cache[idx];
    if (cached && cached.src === src) {
      block.innerHTML = cached.html;
      block.dataset.hl = "1";
    } else if (!block.dataset.hl) {
      try { hljs.highlightElement(block); } catch (e) {}
      block.dataset.hl = "1";
      if (cache) cache[idx] = { src, html: block.innerHTML };
    }
    const pre = block.parentElement;
    if (!pre.querySelector(".copy-code")) {
      const btn = document.createElement("button");
      btn.className = "copy-code";
      btn.textContent = "копировать";
      btn.onclick = () => {
        navigator.clipboard.writeText(block.innerText).then(() => {
          btn.textContent = "скопировано ✓";
          setTimeout(() => (btn.textContent = "копировать"), 1500);
        });
      };
      pre.appendChild(btn);
    }
  });
  scope.querySelectorAll("a").forEach((a) => {
    a.target = "_blank";
    a.rel = "noopener";
  });
}

/* ---------- rich-карточки (паттерн einstein-bots: YOUTUBE:/IMAGE:/URL:) ---------- */
function extractRichCards(raw) {
  return (raw || "")
    .replace(
      /^(YOUTUBE|IMAGE|URL):\s*(\S+)(?:\s+(.*))?\s*$/gm,
      (_m, kind, arg, title) => `⟦rich:${kind}|${arg}|${(title || "").replace(/\|/g, "/")}⟧`,
    )
    // старые ответы могли содержать выдуманные теги [art:…] (интерфейс их
    // не рисует) — при отрисовке вычищаем, чтобы чаты из базы были чистыми
    .replace(/\[(?:art|файл|картинка|image):[^\]\n]{1,80}\]/g, " ");
}

function ytId(s) {
  const m = String(s).match(/(?:youtu\.be\/|v=|embed\/|shorts\/)([\w-]{11})/) ||
    (String(s).match(/^[\w-]{11}$/) ? [null, s] : null);
  return m ? m[1] : null;
}

function applyRichCards(containerEl) {
  const walker = document.createTreeWalker(containerEl, NodeFilter.SHOW_TEXT);
  const targets = [];
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (n.nodeValue.includes("⟦rich:")) targets.push(n);
  }
  for (const node of targets) {
    const frag = document.createDocumentFragment();
    const re = /⟦rich:(YOUTUBE|IMAGE|URL)\|([^|⟧]+)\|([^⟧]*)⟧/g;
    const s = node.nodeValue;
    let last = 0, m;
    while ((m = re.exec(s)) !== null) {
      if (m.index > last) frag.appendChild(document.createTextNode(s.slice(last, m.index)));
      const [, kind, arg, title] = m;
      if (kind === "YOUTUBE") {
        const id = ytId(arg);
        const d = document.createElement("div");
        d.className = "rich-media";
        if (id) {
          d.innerHTML = `<iframe width="480" height="270" src="https://www.youtube.com/embed/${id}" ` +
            `frameborder="0" allow="encrypted-media" allowfullscreen></iframe>`;
        } else {
          d.textContent = "не понял ссылку на YouTube";
        }
        frag.appendChild(d);
      } else if (kind === "IMAGE") {
        const d = document.createElement("div");
        d.className = "rich-media";
        const img = document.createElement("img");
        // API-маршруты (сгенерированные картинки) — через withKey для LAN
        img.src = arg.startsWith("/") ? withKey(arg) : arg;
        img.alt = title || "изображение"; img.loading = "lazy";
        d.appendChild(img);
        // «Сохранить в папку…» — только для наших API-картинок
        if (arg.startsWith("/api/")) {
          const row = document.createElement("div");
          row.className = "rich-media-actions";
          const save = document.createElement("button");
          save.className = "act";
          save.textContent = "💾 Сохранить в папку…";
          save.onclick = () => saveArtifactAs(
            { url: arg, name: decodeURIComponent(arg.split("/").pop()) });
          row.appendChild(save);
          d.appendChild(row);
        }
        frag.appendChild(d);
      } else {
        const a = document.createElement("a");
        a.className = "rich-card";
        a.href = arg; a.target = "_blank"; a.rel = "noopener";
        a.innerHTML = `<span class="ic">🔗</span><span class="t"></span>`;
        a.querySelector(".t").textContent = title || arg;
        frag.appendChild(a);
      }
      last = m.index + m[0].length;
    }
    if (last < s.length) frag.appendChild(document.createTextNode(s.slice(last)));
    node.parentNode.replaceChild(frag, node);
  }
}

/* ---------- аватар I.R. (гексагон + глаз, без «животного») ---------- */
const MOOD_META = {
  calm:        { label: "спокоен",      eye: "#FFB27A", glow: "rgba(255,107,44,0.45)" },
  focused:     { label: "сосредоточен", eye: "#FF6B2C", glow: "rgba(255,107,44,0.65)" },
  excited:     { label: "в огне",       eye: "#FFD166", glow: "rgba(255,209,102,0.6)" },
  mischievous: { label: "хитрый блеск", eye: "#C77DFF", glow: "rgba(199,125,255,0.5)" },
  sleepy:      { label: "дремлет",      eye: "#8A8A8A", glow: "rgba(138,138,138,0.35)" },
};

function makeAvatar(container, size) {
  const wrap = document.createElement("div");
  wrap.style.cssText = `width:${size}px;height:${size}px;position:relative;`;
  wrap.innerHTML = `
    <div class="avatar-glow"></div>
    <svg viewBox="0 0 100 100" style="position:relative;width:100%;height:100%">
      <defs>
        <linearGradient id="av-hex" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#1d1d1f"/>
          <stop offset="100%" stop-color="#111111"/>
        </linearGradient>
      </defs>
      <circle class="ring" cx="50" cy="50" r="47" fill="none" stroke="#ff7a1c"
        stroke-width="1.5" style="opacity:0"/>
      <polygon points="50,3 91,26.5 91,73.5 50,97 9,73.5 9,26.5"
        fill="url(#av-hex)" stroke="#FF6B2C" stroke-width="2.5"/>
      <polygon points="50,14 81,32 81,68 50,86 19,68 19,32"
        fill="none" stroke="#3a3a3d" stroke-width="1.2"/>
      <g class="avatar-eye" style="transform-origin:50px 46px">
        <ellipse cx="50" cy="46" rx="13" ry="15" fill="#0a0a0a" stroke="#FFB27A" stroke-width="2"/>
        <circle class="pupil" cx="50" cy="46" r="5.5" fill="#FFB27A"/>
      </g>
    </svg>`;
  container.appendChild(wrap);
  const glow = wrap.querySelector(".avatar-glow");
  const eye = wrap.querySelector(".avatar-eye");
  const ring = wrap.querySelector(".ring");
  const pupil = wrap.querySelector(".pupil");
  const svg = wrap.querySelector("svg");

  // моргание: случайные одиночные и двойные
  let alive = true;
  (function schedule() {
    if (!alive) return;
    const delay = 1800 + Math.random() * 3800;
    setTimeout(() => {
      if (!alive) return;
      eye.parentNode.classList.add("avatar-blink");
      setTimeout(() => {
        eye.parentNode.classList.remove("avatar-blink");
        if (Math.random() < 0.25) {
          setTimeout(() => {
            if (alive) {
              eye.parentNode.classList.add("avatar-blink");
              setTimeout(() => {
                eye.parentNode.classList.remove("avatar-blink");
                schedule();
              }, 120);
            }
          }, 160);
        } else schedule();
      }, 130);
    }, delay);
  })();

  return {
    el: wrap,
    setMood(mood) {
      const m = MOOD_META[mood] || MOOD_META.calm;
      wrap.querySelector("ellipse").setAttribute("stroke", m.eye);
      pupil.setAttribute("fill", m.eye);
      pupil.style.filter = `drop-shadow(0 0 6px ${m.glow})`;
      glow.style.background = m.glow;
      wrap.title = "I.R. " + m.label;
    },
    setState(st) {
      glow.classList.toggle("on", st !== "idle");
      svg.classList.toggle("thinking-pulse", st === "thinking");
      svg.classList.toggle("speaking-scale", st === "speaking");
      svg.classList.toggle("waiting-dim", st === "waiting");
      ring.style.opacity = st === "listening" ? 1 : 0;
      ring.classList.toggle("listening-ring", st === "listening");
    },
    destroy() { alive = false; wrap.remove(); },
  };
}

const topAvatar = makeAvatar($("avatarSlot"), 38);
topAvatar.setMood("calm");

/* ---------- фон ---------- */
/* Canvas #bg не может держать два контекста: как только блоб взял WebGL,
   getContext("2d") возвращает null, и наоборот. Поэтому при смене режима
   canvas пересоздаётся чистым клоном, а неактивный движок останавливается. */
let particlesRAF = 0;
let particlesCtx = null;
let particlesResize = null;

function freshBgCanvas() {
  const old = $("bg");
  const fresh = old.cloneNode(false);
  old.parentNode.replaceChild(fresh, old);
  return fresh;
}

function stopParticles() {
  if (particlesRAF) cancelAnimationFrame(particlesRAF);
  particlesRAF = 0;
  particlesCtx = null;
  if (particlesResize) {
    removeEventListener("resize", particlesResize);
    particlesResize = null;
  }
}

function startParticles() {
  stopParticles();
  let cv = $("bg");
  let ctx = cv.getContext("2d");
  if (!ctx) {  // канвас уже занят WebGL-блобом — пересоздаём
    cv = freshBgCanvas();
    ctx = cv.getContext("2d");
  }
  if (!ctx) return;
  particlesCtx = ctx;
  let W, H;
  const resize = () => { W = cv.width = innerWidth; H = cv.height = innerHeight; };
  particlesResize = resize;
  addEventListener("resize", resize); resize();
  const P = Array.from({ length: 46 }, () => spawn(true));
  function spawn(anywhere) {
    return {
      x: Math.random() * innerWidth, y: anywhere ? Math.random() * innerHeight : innerHeight + 20,
      r: Math.random() * 2.2 + 0.6, s: Math.random() * 0.45 + 0.12,
      sway: Math.random() * 1.4, ph: Math.random() * Math.PI * 2,
      a: Math.random() * 0.5 + 0.15, warm: Math.random() < 0.45,
    };
  }
  let t = 0;
  (function frame() {
    t += 0.016;
    ctx.clearRect(0, 0, W, H);
    for (let i = 0; i < P.length; i++) {
      const p = P[i];
      p.y -= p.s;
      p.x += Math.sin(t * 0.8 + p.ph) * p.sway * 0.3;
      if (p.y < -20) P[i] = spawn(false);
      const glow = p.warm ? "255,122,28" : "139,147,161";
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, 7);
      ctx.fillStyle = `rgba(${glow},${p.a * (0.6 + 0.4 * Math.sin(t + p.ph))})`;
      ctx.fill();
    }
    if (state.bgMode === "particles" && particlesCtx === ctx) {
      particlesRAF = requestAnimationFrame(frame);
    }
  })();
}

state.bgMode = "blob";
function applyBackground(mode) {
  state.bgMode = mode;
  let cv = $("bg");
  cv.style.display = mode === "off" ? "none" : "";
  if (mode !== "particles") stopParticles();
  if (mode !== "blob" && window.BgBlob) BgBlob.stop();
  if (mode === "blob") {
    if (window.BgBlob && !BgBlob.active) {
      // 2d-контекст мог остаться от искр: чистим canvas пересозданием
      if (cv.getContext("2d")) cv = freshBgCanvas();
      cv.style.display = "";
      BgBlob.start(cv);
    }
  } else if (mode === "particles") {
    startParticles();
  }
}

/* ---------- API ---------- */
async function api(path, opts) {
  const headers = Object.assign({}, (opts && opts.headers) || {});
  const k = lanKey();
  if (k) headers["X-Raven-Key"] = k;
  const r = await fetch(path, Object.assign({}, opts, { headers }));
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

async function pollStatus() {
  try {
    state.status = await api("/api/status");
    state.pollFails = 0;
    updateBrainChip();
    if (window._browserOnStatus) window._browserOnStatus(state.status);
    return state.status;
  } catch (e) {
    // бэкенд недоступен дольше ~20 с: страница пережила смерть/перезапуск
    // сервера — надёжнее перезагрузиться, чем висеть с замороженным состоянием
    state.pollFails = (state.pollFails || 0) + 1;
    if (state.pollFails === 15) location.reload();
    return null;
  }
}

state.prevGenerating = false;

/* Пульс и опрос статуса живут ЗДЕСЬ, а не внизу файла: если какой-то
   обработчик ниже упадёт на верхнем уровне, «Пробуждаю I.R.…» всё равно
   скроется, как только модель будет готова. */
setInterval(() => {
  // с телефона тоже держим Raven живым (окно на ПК может быть закрыто)
  fetch(withKey("/api/heartbeat")).catch(() => {});
}, 5000);
setInterval(pollStatus, 1500);
pollStatus();

function updateBrainChip() {
  const s = state.status;
  if (!s) return;
  // генерация переживает закрытие окна: предупреждаем и подхватываем результат
  if (s.generating && !state.prevGenerating && state.overlayDone) {
    showToast(t("toast.busy", {}, "I.R. отвечает — ответ появится в диалоге, даже если закрыть окно"), "✍");
  }
  if (!s.generating && state.prevGenerating) {
    loadConversations();
    showToast(t("toast.done", {}, "I.R. закончил — обновляю диалоги"), "✍");
  }
  state.prevGenerating = !!s.generating;
  const dot = $("statusDot"), st = $("brainState");
  dot.className = "dot " + (s.model_state === "ready" ? "ready"
    : s.model_state === "error" ? "error" : "loading");
  const map = {
    stopped: t("brain.stopped", {}, "остановлен"),
    starting: t("brain.starting", {}, "запуск…"),
    loading: t("brain.loading", {}, "загрузка модели…"),
    ready: t("brain.ready", {}, "готов"),
    error: t("brain.error", {}, "ошибка"),
  };
  st.textContent = map[s.model_state] || s.model_state;
  if (typeof updateHealthDots === "function") updateHealthDots();
  $("brainChip").title = s.model_state === "ready"
    ? `I.R. · ${s.model_file} · ${s.backend_kind.toUpperCase()}${s.gpu_used ? " (GPU)" : " (CPU)"} · контекст ${s.n_ctx}`
    : (s.model_detail || "модель загружается");

  if (!state.overlayDone) {
    if (s.model_state === "ready") {
      $("loadingOverlay").classList.add("hidden");
      state.overlayDone = true;
      topAvatar.setState("idle");
      $("input").focus();
      if (state.settings && state.settings.sound_ready !== false) {
        // мягкий двухтоновый сигнал «мозг проснулся» (WebAudio, без файлов)
        try {
          const ctx = new (window.AudioContext || window.webkitAudioContext)();
          const seq = [[660, 0], [880, 0.14]];
          for (const [freq, delay] of seq) {
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "sine";
            osc.frequency.value = freq;
            const t0 = ctx.currentTime + delay;
            gain.gain.setValueAtTime(0, t0);
            gain.gain.linearRampToValueAtTime(0.12, t0 + 0.02);
            gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.22);
            osc.connect(gain); gain.connect(ctx.destination);
            osc.start(t0); osc.stop(t0 + 0.25);
          }
          setTimeout(() => ctx.close(), 700);
        } catch (e) {}
      }
    } else if (s.model_state === "error") {
      $("loadingOverlay").classList.add("hidden");
      $("errorDetail").textContent = s.model_detail || "Неизвестная ошибка";
      $("errorOverlay").classList.remove("hidden");
      state.overlayDone = true;
    } else {
      $("loadingDetail").textContent = s.model_detail || "Загрузка модели в память";
      topAvatar.setState("thinking");
    }
  }
}

/* ---------- разговоры ---------- */
const CONV_PAGE = 100;

async function loadConversations() {
  const d = await api("/api/conversations?limit=" + CONV_PAGE);
  state.conversations = d.conversations;
  state.convTotal = (d.total !== undefined) ? d.total : d.conversations.length;
  renderConversations();
}

async function loadMoreConversations() {
  const d = await api(`/api/conversations?limit=${CONV_PAGE}&offset=${state.conversations.length}`);
  state.conversations = state.conversations.concat(d.conversations || []);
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
      el.onclick = () => selectConversation(r.conversation_id,
                                            { targetId: r.message_id });
      box.appendChild(el);
    }
  } catch (e) {}
}

/* Группы сайдбара: «Проекты» (folder=projects) и «Недавние» (всё остальное).
   Секции сворачиваются (localStorage), диалог перемещается кнопкой 📁
   при наведении (маршрут /folder). Аналог Z.ai-сайдбара. */
function grpCollapsed(key) {
  return localStorage.getItem("ravenGrp_" + key) === "1";
}

function moveConversation(conv, folder) {
  // берём актуальный объект из state: между рендерами loadConversations
  // пересоздаёт объекты, и замыкание могло устареть
  const cur = state.conversations.find((c) => c.id === conv.id) || conv;
  cur.folder = folder;
  api("/api/conversations/" + conv.id + "/folder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder }),
  }).catch(() => {});
  const name = String(folder).replace(/[\\/]$/, "").split(/[\\/]/).pop();
  showToast(folder === "general"
    ? t("side.movedRecent", {}, "Перемещено в общие чаты")
    : t("side.movedTo", { folder: name }, "Перемещено в проект: {folder}"), "📁");
  renderConversations();
}

function renderWorkspaceSection(box, items) {
  if (!state.settings) return;
  const roots = String(state.settings.agent_roots || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  const projDir = state.settings.project_dir || "";

  if (!roots.length) {
    const hint = document.createElement("p");
    hint.className = "group-empty";
    hint.textContent = t("ws.empty", {},
      "Папки, где И.R. может работать. Добавьте первую — кнопкой ниже.");
    box.appendChild(hint);
  }
  for (const f of roots) {
    // проект — контейнер: внутри лежат его чаты (как в Z.ai/ChatLLM)
    const chats = items.filter((c) => c.folder === f);
    const open = wsExpanded(f);
    const row = document.createElement("div");
    row.className = "ws-item" + (f === projDir ? " active" : "");
    row.innerHTML = '<span class="chev"></span><span class="ic">📁</span>' +
      '<span class="c"><span class="t"></span><span class="p"></span></span>' +
      '<span class="gc"></span>' +
      '<button class="ws-new" title="' + t("ws.newChatIn", {},
        "Новый чат в проекте") + '">＋</button>' +
      (f === projDir ? '<span class="ws-star" title="' +
        t("ws.activeT", {}, "Активное рабочее пространство") + '">★</span>' : "") +
      '<button class="del" title="' + t("ws.removeT", {}, "Убрать") + '">✕</button>';
    row.querySelector(".chev").textContent = open ? "▾" : "▸";
    row.querySelector(".t").textContent = projName(f);
    row.querySelector(".p").textContent = f;
    row.querySelector(".gc").textContent = chats.length || "";
    row.title = f + (f === projDir ? " — " + t("ws.activeT", {}, "активное") : "");
    // dblclick по имени проекта — переименовать (алиас, localStorage)
    row.querySelector(".t").ondblclick = (e) => {
      e.stopPropagation();
      clearTimeout(actTimer);
      startRenameProject(f, e.currentTarget);
    };
    row.querySelector(".ws-new").onclick = (e) => {
      e.stopPropagation();
      createConversationIn(f);
    };
    // drag&drop: чат, брошенный на проект, переезжает в него
    row.addEventListener("dragover", (e) => {
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      row.classList.add("drop");
    });
    row.addEventListener("dragleave", () => row.classList.remove("drop"));
    row.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      row.classList.remove("drop");
      const cid = e.dataTransfer.getData("text/raven-conv");
      const conv = state.conversations.find((x) => x.id === cid);
      if (conv && conv.folder !== f) {
        localStorage.setItem("ravenWs_" + f, "1");
        moveConversation(conv, f);
      }
    });
    // активация по клику — с задержкой 250 мс: двойной клик (переименовать
    // алиас) отменяет её, иначе перерисовка убивала бы редактор
    let actTimer = null;
    const activate = () => {
      localStorage.setItem("ravenWs_" + f, "1");
      api("/api/project", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: f }),
      }).then(() => {
        state.settings.project_dir = f;
        showToast(t("ws.activated", { folder: projName(f) },
                  "Рабочее пространство: {folder}"), "📂");
        if (!document.querySelector(".ws-item .rn")) renderConversations();
      }).catch((err) => showToast("📂 " + err.message, "⚠"));
    };
    row.onclick = (e) => {
      if (e.target.classList.contains("del") ||
          e.target.tagName === "INPUT") return;
      clearTimeout(actTimer);
      actTimer = setTimeout(activate, 250);
    };
    row.querySelector(".chev").onclick = (e) => {
      e.stopPropagation();
      clearTimeout(actTimer);
      localStorage.setItem("ravenWs_" + f, open ? "0" : "1");
      renderConversations();
    };
    row.querySelector(".del").onclick = async (e) => {
      e.stopPropagation();
      const left = roots.filter((x) => x !== f);
      await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: { agent_roots: left.join(";") } }),
      });
      state.settings.agent_roots = left.join(";");
      if (state.settings.project_dir === f) state.settings.project_dir = "";
      showToast(t("ws.removed", { folder: name }, "Убрано из рабочего пространства"), "📂");
      renderConversations();
    };
    box.appendChild(row);

    if (open) {
      const kids = document.createElement("div");
      kids.className = "ws-children";
      if (!chats.length) {
        const p = document.createElement("p");
        p.className = "ws-empty-kids";
        p.textContent = t("ws.noChatsYet", {},
          "В проекте пока нет чатов — переместите кнопкой 📁");
        kids.appendChild(p);
      }
      for (const c of chats) kids.appendChild(makeConvRow(c, true));
      box.appendChild(kids);
    }
  }
  const add = document.createElement("button");
  add.className = "ws-add";
  add.textContent = t("ws.add", {}, "＋ Добавить папку");
  add.onclick = wsAddFolder;
  box.appendChild(add);
}

/* ---------- выбор папки рабочего пространства ----------
   Одна модалка, три способа — как в Cursor/Claude:
   1) нативный Проводник (pywebview-мост или /api/pick-folder),
   2) встроенный браузер папок (/api/fs/list: диски → вложенные папки),
   3) ручной путь с проверкой существования. */
let wsCwd = ""; // текущая папка встроенного браузера ("" = диски)

function wsAddFolder() { openWsPicker(); }

function openWsPicker() {
  wsCwd = "";
  $("wsQuick").innerHTML = "";
  $("wsCrumbs").innerHTML = "";
  $("wsGrid").innerHTML = "";
  $("wsManual").value = "";
  $("btnWsAddHere").disabled = true;
  $("wsPickerOverlay").classList.remove("hidden");
  wsNavigate("");
}

async function wsNavigate(p) {
  const grid = $("wsGrid"), crumbs = $("wsCrumbs"), quick = $("wsQuick");
  let d;
  try {
    d = await api("/api/fs/list" + (p ? "?path=" + encodeURIComponent(p) : ""));
  } catch (err) {
    showToast("📂 " + err.message, "⚠");
    return;
  }
  wsCwd = d.path || "";
  $("btnWsAddHere").disabled = !wsCwd;

  // быстрые ссылки — рисуем один раз на корне
  if (!wsCwd) {
    quick.innerHTML = "";
    for (const q of d.quick || []) {
      const chip = document.createElement("button");
      chip.className = "ws-chip";
      chip.textContent = q.name;
      chip.title = q.path;
      chip.onclick = () => wsNavigate(q.path);
      quick.appendChild(chip);
    }
  }

  // хлебные крошки: «Этот компьютер» → диск → … → папка
  crumbs.innerHTML = "";
  const mkCrumb = (label, path, last) => {
    const b = document.createElement("button");
    b.className = "ws-crumb" + (last ? " cur" : "");
    b.textContent = label;
    b.onclick = () => { if (!last) wsNavigate(path); };
    crumbs.appendChild(b);
  };
  mkCrumb(t("ws.computer", {}, "Этот компьютер"), "", !wsCwd);
  if (wsCwd) {
    // крошки режут ИСХОДНЫЙ путь, сохраняя разделители (L:\проекты → …)
    const segs = wsCwd.replace(/[\\/]+$/, "").split(/[\\/]/);
    let idx = 0;
    segs.forEach((seg, i) => {
      if (!seg) return;
      idx = wsCwd.indexOf(seg, idx) + seg.length;
      mkCrumb(seg, wsCwd.slice(0, idx), i === segs.length - 1);
    });
  }

  grid.innerHTML = "";
  if (d.parent) {
    const up = document.createElement("button");
    up.className = "ws-dir up";
    up.textContent = "↰ …";
    up.onclick = () => wsNavigate(d.parent);
    grid.appendChild(up);
  }
  for (const dir of d.dirs || []) {
    const el = document.createElement("button");
    el.className = "ws-dir";
    el.innerHTML = '<span class="ic">📁</span><span class="n"></span>';
    el.querySelector(".n").textContent = dir.name;
    el.title = dir.path;
    el.onclick = () => wsNavigate(dir.path);
    grid.appendChild(el);
  }
  if (!(d.dirs || []).length && !d.parent) {
    const p = document.createElement("p");
    p.className = "group-empty";
    p.textContent = t("ws.noDrives", {}, "Диски не найдены");
    grid.appendChild(p);
  }
}

async function wsAddRoot(path) {
  path = String(path || "").trim();
  if (!path) return;
  const roots = String(state.settings.agent_roots || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  if (roots.includes(path)) {
    showToast(t("ws.exists", {}, "Эта папка уже в рабочем пространстве"), "📂");
    return;
  }
  roots.push(path);
  const joined = roots.join(";");
  await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ settings: { agent_roots: joined } }),
  });
  state.settings.agent_roots = joined;
  showToast(t("ws.added", {}, "Папка добавлена — И.R. может в ней работать"), "📂");
  $("wsPickerOverlay").classList.add("hidden");
  renderConversations();
}

$("btnWsClose").onclick = () => $("wsPickerOverlay").classList.add("hidden");
$("btnWsAddHere").onclick = () => wsAddRoot(wsCwd);
$("btnWsManual").onclick = async () => {
  const p = $("wsManual").value.trim();
  if (!p) return;
  try {
    await api("/api/fs/list?path=" + encodeURIComponent(p)); // 400 = нет
  } catch (err) {
    showToast(t("ws.badPath", {}, "Папка не найдена") + ": " + p, "⚠");
    return;
  }
  wsAddRoot(p);
};
$("wsManual").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("btnWsManual").onclick();
});
$("btnWsNative").onclick = async () => {
  const btn = $("btnWsNative");
  const old = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = "⏳ " + t("ws.waiting", {}, "Жду выбора…");
  let path = "";
  try {
    if (window.pywebview && window.pywebview.api &&
        window.pywebview.api.pick_folder) {
      path = await window.pywebview.api.pick_folder() || "";
    } else {
      const r = await api("/api/pick-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      path = (r && r.path) || "";
    }
  } catch (e) { /* отмена/нет диалога */ }
  btn.disabled = false;
  btn.innerHTML = old;
  if (path) wsAddRoot(path);
  else showToast(t("ws.pickCancel", {}, "Папка не выбрана"), "📂");
};

function wsExpanded(f) {
  // проекты раскрыты по умолчанию — чаты должны быть видны внутри
  const v = localStorage.getItem("ravenWs_" + f);
  return v === null ? true : v === "1";
}

/* ---------- закреплённые чаты (localStorage, без БД) ---------- */
function pins() {
  try { return JSON.parse(localStorage.getItem("ravenPins") || "[]"); }
  catch (e) { return []; }
}
function isPinned(id) { return pins().includes(id); }
function togglePin(id) {
  const p = pins().filter((x) => x !== id);
  if (!isPinned(id)) p.unshift(id);
  try { localStorage.setItem("ravenPins", JSON.stringify(p.slice(0, 20))); }
  catch (e) {}
  renderConversations();
}

/* ---------- черновики: у каждого чата свой недописанный текст ---------- */
function draftKey(id) { return "ravenDraft_" + (id || ""); }
function getDraft(id) {
  try { return localStorage.getItem(draftKey(id)) || ""; }
  catch (e) { return ""; }
}
function clearDraft(id) {
  try { localStorage.removeItem(draftKey(id || state.currentId)); }
  catch (e) {}
}
let draftTimer = null;
function saveDraftSoon() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => {
    if (!state.currentId) return;
    try {
      localStorage.setItem(draftKey(state.currentId), $("input").value);
    } catch (e) {}
  }, 250);
}

function closeCtxMenu() {
  const m = $("ctxMenu");
  if (!m) return false;
  const was = !m.classList.contains("hidden");
  m.classList.add("hidden");
  return was;
}

/* ---------- контекстное меню сообщения (правый клик по пузырю) ---------- */
function closeMsgMenu() {
  const m = $("msgMenu");
  if (!m) return false;
  const was = !m.classList.contains("hidden");
  m.classList.add("hidden");
  return was;
}

function openMsgMenu(m, at) {
  const menu = $("msgMenu");
  menu.innerHTML = "";
  const mk = (label, fn, cls) => {
    const b = document.createElement("button");
    if (cls) b.className = cls;
    b.textContent = label;
    b.onclick = () => { closeMsgMenu(); fn(); };
    menu.appendChild(b);
  };
  mk(t("msg.copy", {}, "✎ Копировать текст"), async () => {
    try {
      await navigator.clipboard.writeText(m.content);
      showToast(t("msg.copied", {}, "Скопировано"), "✎");
    } catch (err) { showToast("✎ " + err.message, "⚠"); }
  });
  mk(t("msg.quote", {}, "↩ Ответить цитированием"), () => {
    const ta = $("input");
    const quote = String(m.content).replace(/\s+/g, " ").trim().slice(0, 200);
    ta.value = (ta.value ? ta.value + "\n\n" : "") + "> " + quote + "\n\n";
    autosize();
    ta.focus();
    saveDraftSoon();
  });
  mk(t("msg.rerollFrom", {}, "⟳ Заново отсюда"), async () => {
    if (state.generating || !state.currentId) return;
    try {
      await api(`/api/conversations/${state.currentId}/truncate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ after_id: m.id }),
      });
    } catch (err) { showToast("⟳ " + err.message, "⚠"); return; }
    send("", true);
  });
  mk(t("msg.del", {}, "🗑 Удалить сообщение"), async () => {
    if (!confirm(t("msg.delQ", {}, "Удалить это сообщение?"))) return;
    try {
      await api("/api/messages/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: m.id }),
      });
    } catch (err) { showToast("🗑 " + err.message, "⚠"); return; }
    const el = $("messages").querySelector(`.msg[data-id="${m.id}"]`);
    if (el) el.remove();
    const i = feedAll.findIndex((x) => x.id === m.id);
    if (i >= 0) feedAll.splice(i, 1);
    showToast(t("msg.deleted", {}, "Сообщение удалено"), "🗑");
  }, "danger");
  menu.classList.remove("hidden");
  menu.style.top = Math.max(8, Math.min(at.clientY + 4,
    window.innerHeight - 12)) + "px";
  menu.style.left = Math.max(8, Math.min(at.clientX,
    window.innerWidth - 230)) + "px";
}

$("messages").addEventListener("contextmenu", (e) => {
  const el = e.target.closest(".msg");
  if (!el || !el.dataset.id) return;
  const m = (feedAll || []).find((x) => x.id === el.dataset.id);
  if (!m) return;
  e.preventDefault();
  e.stopPropagation();
  openMsgMenu(m, e);
});

/* кнопка «вниз» при отскролле от свежих сообщений */
$("messages").addEventListener("scroll", () => {
  const box = $("messages");
  const far = box.scrollHeight - box.scrollTop - box.clientHeight > 240;
  $("scrollDown").classList.toggle("hidden", !far);
});
$("scrollDown").onclick = () => scrollBottom(true);

/* перетаскивание файлов в композер — как вставка из буфера */
const composerBox = document.querySelector(".composer-box");
["dragenter", "dragover"].forEach((ev) =>
  composerBox.addEventListener(ev, (e) => {
    e.preventDefault();
    composerBox.classList.add("fileover");
  }));
["dragleave", "drop"].forEach((ev) =>
  composerBox.addEventListener(ev, (e) => {
    e.preventDefault();
    composerBox.classList.remove("fileover");
  }));
composerBox.addEventListener("drop", (e) => {
  for (const f of (e.dataTransfer.files || [])) {
    attachByBytes(f).catch((err) => showToast("📎 " + err.message, "⚠"));
  }
});

/* Контекстное меню диалога (правый клик или 📁): переименовать,
   переместить в проект, закрепить, удалить — единая точка жестов. */
function openCtxMenu(c, anchor, at) {
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  const m = $("ctxMenu");
  m.innerHTML = "";
  const mk = (label, fn, cls, title) => {
    const b = document.createElement("button");
    if (cls) b.className = cls;
    b.textContent = label;
    if (title) b.title = title;
    b.onclick = () => { closeCtxMenu(); fn(); };
    m.appendChild(b);
  };
  mk(t("ctx.rename", {}, "✎ Переименовать"), () => startRename(c));

  const title = document.createElement("p");
  title.className = "mm-title";
  title.textContent = t("side.moveTo", {}, "Переместить в…");
  m.appendChild(title);
  const mkMove = (label, folder, cur) => {
    const b = document.createElement("button");
    b.className = "mm-item" + (cur ? " cur" : "");
    b.textContent = label;
    b.title = folder === "general" ? "" : folder;
    b.onclick = () => {
      closeCtxMenu();
      if (cur) return;
      if (folder !== "general") {
        localStorage.setItem("ravenWs_" + folder, "1"); // показать, куда легло
      }
      moveConversation(c, folder);
    };
    m.appendChild(b);
  };
  for (const f of roots) {
    mkMove(f.replace(/[\\/]$/, "").split(/[\\/]/).pop() || f, f,
           c.folder === f);
  }
  mkMove(t("side.toGeneral", {}, "Общие чаты"), "general",
         !c.folder || c.folder === "general" ||
         (c.folder !== "projects" && !roots.includes(c.folder)));

  mk(isPinned(c.id) ? t("ctx.unpin", {}, "📌 Открепить")
                    : t("ctx.pin", {}, "📌 Закрепить"),
     () => togglePin(c.id));
  mk(t("ctx.del", {}, "🗑 Удалить"), async () => {
    if (!confirm("Удалить диалог «" + c.title + "»?")) return;
    await api("/api/conversations/" + c.id, { method: "DELETE" });
    clearDraft(c.id);
    try {
      localStorage.setItem("ravenPins", JSON.stringify(
        pins().filter((x) => x !== c.id)));
    } catch (e) {}
    if (state.currentId === c.id) { state.currentId = null; showWelcome(); }
    loadConversations();
  }, "danger");

  m.classList.remove("hidden");
  const r = anchor && anchor.getBoundingClientRect
    ? anchor.getBoundingClientRect()
    : { left: (at && at.clientX) || 100, right: (at && at.clientX) || 100,
        bottom: (at && at.clientY) || 100, top: (at && at.clientY) || 100 };
  m.style.top = Math.max(8, Math.min(r.bottom + 4,
    window.innerHeight - 12)) + "px";
  m.style.left = Math.max(8, Math.min(r.left - 40,
    window.innerWidth - 220)) + "px";
}

/* Инлайн-переименование: двойной клик по названию или пункт меню. */
function startRename(c) {
  const row = document.querySelector(`.conv[data-cid="${c.id}"]`);
  const tEl = row && row.querySelector(".t");
  if (!tEl) return;
  const inp = document.createElement("input");
  inp.className = "rn";
  inp.value = c.title;
  tEl.replaceWith(inp);
  inp.focus();
  inp.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const v = inp.value.trim();
    if (save && v && v !== c.title) {
      try {
        const res = await api(`/api/conversations/${c.id}/rename`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: v }),
        });
        c.title = res.title || v;
        const cur = state.conversations.find((x) => x.id === c.id);
        if (cur) cur.title = c.title;
        showToast(t("ctx.renamed", {}, "Переименовано"), "✎");
      } catch (err) {
        showToast("✎ " + err.message, "⚠");
      }
    }
    renderConversations();
  };
  inp.onkeydown = (e) => {
    e.stopPropagation();
    if (e.key === "Enter") finish(true);
    else if (e.key === "Escape") finish(false);
  };
  inp.onblur = () => finish(true);
  inp.onclick = (e) => e.stopPropagation();
}

function makeConvRow(c, sub) {
  const el = document.createElement("div");
  el.className = "conv" + (sub ? " sub" : "") +
    (c.id === state.currentId ? " active" : "") +
    (isPinned(c.id) ? " pinned" : "") +
    ((c.title || "").startsWith("⑂") ? " fork" : "");
  el.dataset.cid = c.id;
  el.innerHTML = `<span class="t"></span><span class="n"></span>` +
    `<button class="fbtn" title="${t("side.move", {}, "Действия с чатом")}">📁</button>` +
    `<button class="del" title="Удалить">✕</button>`;
  el.querySelector(".t").textContent = c.title;
  el.querySelector(".n").textContent = c.message_count || "";
  el.onclick = (e) => {
    if (e.target.classList.contains("del") ||
        e.target.classList.contains("fbtn")) return;
    selectConversation(c.id);
  };
  // двойной клик по названию — переименовать на месте
  el.querySelector(".t").ondblclick = (e) => {
    e.stopPropagation();
    startRename(c);
  };
  // правый клик — то же меню, что и у 📁
  el.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    e.stopPropagation();
    openCtxMenu(c, null, e);
  });
  el.querySelector(".fbtn").onclick = (e) => {
    e.stopPropagation();
    openCtxMenu(c, e.currentTarget);
  };
  // drag&drop чата в проект (см. drop-обработчики в renderWorkspaceSection)
  el.draggable = true;
  el.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData("text/raven-conv", c.id);
    e.dataTransfer.effectAllowed = "move";
  });
  el.querySelector(".del").onclick = async () => {
    if (!confirm("Удалить диалог «" + c.title + "»?")) return;
    await api("/api/conversations/" + c.id, { method: "DELETE" });
    clearDraft(c.id);
    try {
      localStorage.setItem("ravenPins", JSON.stringify(
        pins().filter((x) => x !== c.id)));
    } catch (err) {}
    if (state.currentId === c.id) { state.currentId = null; showWelcome(); }
    loadConversations();
  };
  return el;
}

/* Привязка чата к проекту: чат проекта → проект активен, общий чат →
   от проекта отключаемся. Меняется только если реально differs. */
function bindProjectForChat(id) {
  const conv = state.conversations.find((c) => c.id === id);
  if (!conv) return;
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  const want = (conv.folder && roots.includes(conv.folder)) ? conv.folder : "";
  const cur = (state.settings && state.settings.project_dir) || "";
  if (want === cur) { updateProjBar(); updateForkBar(); return; }
  api("/api/project", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: want }),
  }).then(() => {
    // гонка быстрой смены чатов: пока /api/project летел, выбрали другой
    // чат — просроченному ответу здесь делать нечего (иначе project_dir
    // застынет на проекте чата, которого уже нет)
    if (state.currentId !== id) return;
    state.settings.project_dir = want;
    if (want) showToast("Проект: " + projName(want), "📂");
  }).catch(() => {}).finally(() => {
    updateProjBar();
    updateForkBar();
    // перерисовать ДЕРЕВО: выбор чата из «Чатов» должен гасить подсветку
    // проекта (иначе класс active застывает с прошлого рендера — гонка
    // с loadConversations, который отрисовывает раньше ответа /api/project)
    renderConversations();
  });
}

/* Шапка активного проекта над лентой: имя папки, «＋ чат», «Сменить». */
function updateProjBar() {
  const bar = $("projBar");
  if (!bar || !state.settings) return;
  const proj = state.settings.project_dir || "";
  const welcomeShown = $("welcome").style.display !== "none";
  if (!proj || welcomeShown) {
    bar.classList.add("hidden");
    return;
  }
  const roots = String(state.settings.agent_roots || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  if (!roots.includes(proj)) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  bar.querySelector(".pb-name").textContent = projName(proj);
  bar.title = proj + " — " + t("ws.activeT", {}, "активное рабочее пространство");
}

$("pbNew").onclick = () => {
  const proj = (state.settings && state.settings.project_dir) || "";
  if (proj) createConversationIn(proj);
};
$("pbChange").onclick = () => openWsPicker();

/* баннер ветки-форка: показывает оригинал и возвращает к нему */
function updateForkBar() {
  const bar = $("forkBar");
  if (!bar) return;
  const c = state.conversations.find((x) => x.id === state.currentId);
  const pid = c && c.parent_id;
  if (!pid) {
    bar.classList.add("hidden");
    return;
  }
  const p = state.conversations.find((x) => x.id === pid);
  bar.classList.remove("hidden");
  bar.querySelector(".fb-t").textContent =
    p ? p.title : t("fk.unknown", {}, "оригинал");
  bar.title = pid;
}
$("fbOpen").onclick = () => {
  const c = state.conversations.find((x) => x.id === state.currentId);
  if (c && c.parent_id) selectConversation(c.parent_id);
};

/* ---------- алиасы проектов: «L:\проекты» можно звать «Raven» ---------- */
function projName(f) {
  try {
    const m = JSON.parse(localStorage.getItem("ravenProjAlias") || "{}");
    if (m && m[f]) return m[f];
  } catch (e) {}
  return f.replace(/[\\/]$/, "").split(/[\\/]/).pop() || f;
}
function setProjAlias(f, name) {
  try {
    const m = JSON.parse(localStorage.getItem("ravenProjAlias") || "{}") || {};
    if (name) m[f] = name; else delete m[f];
    localStorage.setItem("ravenProjAlias", JSON.stringify(m));
  } catch (e) {}
  renderConversations();
}
/* двойной клик по названию проекта — переименовать алиас */
function startRenameProject(f, tEl) {
  if (!tEl) return;
  const inp = document.createElement("input");
  inp.className = "rn";
  inp.value = projName(f);
  tEl.replaceWith(inp);
  inp.focus();
  inp.select();
  let done = false;
  const finish = (save) => {
    if (done) return;
    done = true;
    if (save) setProjAlias(f, inp.value.trim());
    else renderConversations();
  };
  inp.onkeydown = (e) => {
    e.stopPropagation();
    if (e.key === "Enter") finish(true);
    else if (e.key === "Escape") finish(false);
  };
  inp.onblur = () => finish(true);
  inp.onclick = (e) => e.stopPropagation();
}

function renderConversations() {
  const q = $("search").value.trim().toLowerCase();
  const box = $("convList");
  box.innerHTML = "";
  updateProjBar();
  const items = state.conversations
    .filter((c) => !q || c.title.toLowerCase().includes(q));
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  const inProject = (c) => c.folder && c.folder !== "general" &&
    (c.folder === "projects" || roots.includes(c.folder));

  // закреплённые — быстрый доступ над всеми группами (чат остаётся и
  // в своей группе: пин — закладка, а не перемещение)
  const pinned = items.filter((c) => isPinned(c.id));
  if (pinned.length) {
    const ph = document.createElement("p");
    ph.className = "pin-head";
    ph.textContent = t("side.pinned", {}, "📌 Закреплённые");
    box.appendChild(ph);
    for (const c of pinned) box.appendChild(makeConvRow(c, false));
  }

  const groups = [
    { key: "projects", label: t("side.projects", {}, "Проекты"),
      items: items.filter(inProject) },
    { key: "recent", label: t("side.chats", {}, "Чаты"),
      items: items.filter((c) => !inProject(c)) },
  ];
  for (const g of groups) {
    const collapsed = grpCollapsed(g.key);
    const head = document.createElement("button");
    head.className = "group-head" + (collapsed ? " collapsed" : "");
    head.innerHTML = '<span class="chev">▸</span><span class="gl"></span>' +
      '<span class="gc"></span>';
    head.querySelector(".gl").textContent = g.label;
    head.querySelector(".gc").textContent = g.items.length || "";
    head.title = collapsed ? t("side.expand", {}, "Развернуть")
                           : t("side.collapse", {}, "Свернуть");
    head.onclick = () => {
      localStorage.setItem("ravenGrp_" + g.key,
                           grpCollapsed(g.key) ? "0" : "1");
      renderConversations();
    };
    box.appendChild(head);
    if (collapsed) continue;
    // дерево проектов рендерится всегда — даже если папок ещё нет
    if (g.key === "projects") renderWorkspaceSection(box, items);

    if (!g.items.length) {
      // при существующих проектах ветки сами говорят «нет чатов» —
      // общая подсказка группы задвоила бы смысл
      if (g.key === "projects" && roots.length) continue;
      const hint = document.createElement("p");
      hint.className = "group-empty";
      hint.textContent = g.key === "projects"
        ? t("side.noProjects", {}, "Переместите диалог кнопкой 📁")
        : t("side.noChats", {}, "Диалогов пока нет");
      box.appendChild(hint);
      continue;
    }
    // в «Проектах» верхним уровнем остаются только легаси-чаты (folder
    // === "projects") — чаты реальных проектов уже лежат в своих ветках;
    // в «Чатах» рендерится всё, что не попало в проект
    const top = g.key === "projects"
      ? g.items.filter((x) => x.folder === "projects")
      : g.items;
    for (const c of top) {
      box.appendChild(makeConvRow(c, false));
    }
  }
  // поиск по заголовкам фильтрует только загруженную страницу — дозагрузка
  // продолжит список (полнотекстовый поиск по сообщениям и так серверный)
  if (!q && state.conversations.length < (state.convTotal || 0)) {
    const more = document.createElement("button");
    more.className = "conv-more";
    more.textContent = t("conv.more", { n: state.convTotal - state.conversations.length },
      `↓ Показать ещё диалоги (${state.convTotal - state.conversations.length})`);
    more.onclick = loadMoreConversations;
    box.appendChild(more);
  }
}

function showWelcome() {
  $("welcome").style.display = "";
  updateProjBar();
  updateForkBar();
  disposeArtifactsIn($("messages"));
  $("messages").innerHTML = "";
  $("composerMeta").textContent = "";
  // быстрые старты по проектам — как карточки недавнего в Z.ai
  const box = $("wcProjects");
  box.innerHTML = "";
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  for (const f of roots.slice(0, 4)) {
    const b = document.createElement("button");
    b.className = "chip proj";
    b.textContent = "📁 " + projName(f);
    b.title = f;
    b.onclick = async () => {
      try {
        await api("/api/project", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: f }),
        });
        state.settings.project_dir = f;
      } catch (err) { /* не критично: чат всё равно откроется */ }
      createConversationIn(f);
    };
    box.appendChild(b);
  }
}

/* Остановка живых 3D-сцен/плееров перед очисткой ленты: без этого RAF
   крутится вечно, а WebGL-контексты копятся до лимита браузера. */
function disposeArtifactsIn(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll(".artifact").forEach((el) => {
    if (typeof el._dispose === "function") {
      try { el._dispose(); } catch (e) {}
    }
  });
}

async function createConversationIn(folder) {
  const d = await api("/api/conversations", { method: "POST" });
  state.currentId = d.conversation.id;
  if (folder) {
    d.conversation.folder = folder;
    api("/api/conversations/" + d.conversation.id + "/folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder }),
    }).catch(() => {});
  }
  showWelcome();
  loadConversations();
  $("input").value = "";
  clearDraft(d.conversation.id);
  $("input").focus();
  return d.conversation;
}

async function newConversation() {
  // новый чат рождается внутри активного проекта — как в Z.ai/Codex
  const proj = (state.settings && state.settings.project_dir) || "";
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  return createConversationIn(proj && roots.includes(proj) ? proj : null);
}

let convSeq = 0;

/* Лента чанками: весь диалог в DOM тормозит на длинных переписках. Держим
   последние FEED_CHUNK сообщений, старые докручиваются кнопкой сверху. */
const FEED_CHUNK = 60;
let feedAll = [];   // все сообщения открытого диалога
let feedShown = 0;  // сколько из них уже в DOM (хвост)

function feedOlderCount() {
  return Math.max(0, feedAll.length - feedShown);
}

function renderOlderBar() {
  const box = $("messages");
  let bar = document.getElementById("olderBar");
  const n = feedOlderCount();
  if (n > 0) {
    if (!bar) {
      bar = document.createElement("button");
      bar.id = "olderBar";
      bar.className = "older-bar";
      bar.onclick = showOlderMessages;
      box.insertBefore(bar, box.firstChild);
    }
    bar.textContent = t("feed.older", { n }, `↑ Показать ещё ${n} сообщ. из начала диалога`);
  } else if (bar) bar.remove();
}

function showOlderMessages() {
  const box = $("messages");
  const take = Math.min(FEED_CHUNK, feedOlderCount());
  if (take <= 0) return;
  const anchor = box.firstChild;
  const prevH = box.scrollHeight;
  const start = feedAll.length - feedShown - take;
  // предыдущее поведение scroll-behavior:smooth анимировало бы правку
  // scrollTop и дёргало ленту — на время вставки выключаем
  box.style.scrollBehavior = "auto";
  for (const m of feedAll.slice(start, start + take)) {
    box.insertBefore(buildMessageEl(m, false), anchor);
  }
  feedShown += take;
  renderOlderBar();
  box.scrollTop += box.scrollHeight - prevH;
  box.style.scrollBehavior = "";
}

async function selectConversation(id, opts) {
  const seq = ++convSeq;
  state.currentId = id;
  // привязка к проекту (как в ZCode/Qoder): выбрал чат проекта — работаешь
  // в его папке; выбрал общий чат — от проекта отключаешься
  bindProjectForChat(id);
  // черновик этого чата возвращается в поле (у каждого чата — свой)
  $("input").value = getDraft(id);
  autosize();
  const d = await api(`/api/conversations/${id}/messages`);
  if (seq !== convSeq) return;  // кликнули в другой диалог, пока летел ответ
  disposeArtifactsIn($("messages"));
  feedAll = d.messages || [];
  feedShown = Math.min(FEED_CHUNK, feedAll.length);
  const box = $("messages");
  box.innerHTML = "";
  $("welcome").style.display = "none";
  updateProjBar();
  updateForkBar();
  const frag = document.createDocumentFragment();
  for (const m of feedAll.slice(feedAll.length - feedShown)) {
    frag.appendChild(buildMessageEl(m, false));
  }
  box.appendChild(frag);
  // «Заново» — только у последнего ответа, который теперь в DOM
  const lastMsg = feedAll[feedAll.length - 1];
  if (lastMsg && box.lastElementChild) {
    attachAssistantActions(box.lastElementChild, lastMsg);
  }
  renderOlderBar();
  const target = opts && opts.targetId;
  if (target) {
    // переход из поиска: сообщение может лежать в недогруженных чанках —
    // докручиваем их, пока не появится, и подсвечиваем
    let guard = 0;
    while (!$("messages").querySelector(`.msg[data-id="${target}"]`)
           && feedOlderCount() > 0 && guard++ < 100) {
      showOlderMessages();
    }
    const el = $("messages").querySelector(`.msg[data-id="${target}"]`);
    if (el) {
      el.scrollIntoView({ block: "center" });
      el.classList.add("msg-flash");
      setTimeout(() => el.classList.remove("msg-flash"), 2500);
      renderConversations();
      return;
    }
  }
  scrollBottom(true);
  // подсветка активного чата БЕЗ перерисовки списка: rebuild убивал бы
  // dblclick-переименование (второй клик попадал в пересозданный узел)
  document.querySelectorAll("#convList .conv").forEach((el) => {
    el.classList.toggle("active", el.dataset.cid === id);
  });
}

/* ---------- сообщения ---------- */
function miniAvatarSvg() {
  return `<svg viewBox="0 0 64 64"><polygon points="32,3 57,17.5 57,46.5 32,61 7,46.5 7,17.5" fill="#14181f" stroke="#FF6B2C" stroke-width="3.2"/><ellipse cx="32" cy="31" rx="8" ry="9.5" fill="#0a0a0a" stroke="#FFB27A" stroke-width="1.6"/><circle cx="32" cy="31" r="3.4" fill="#FFB27A"/></svg>`;
}

function buildMessageEl(m, streaming) {
  /* Построить элемент сообщения, не вставляя в ленту. Так лента может
     отдавать старую историю чанками (prepend) и не держать в DOM весь
     диалог целиком. */
  const el = document.createElement("div");
  el.className = "msg " + m.role;
  el.dataset.id = m.id || "";
  const who = m.role === "assistant"
    ? `<div class="avatar">${miniAvatarSvg()}</div>`
    : `<div class="avatar"><svg viewBox="0 0 34 34"><circle cx="17" cy="17" r="15" fill="#ff7a1c" opacity=".85"/><text x="17" y="22" text-anchor="middle" font-size="14" fill="#14100a" font-weight="700">Я</text></svg></div>`;
  el.innerHTML = `${who}<div class="bubble"></div>`;
  const bubble = el.querySelector(".bubble");
  el._stepsBox = document.createElement("div");
  el._stepsBox.className = "steps-box";

  if (streaming) {
    bubble.innerHTML = `<span class="typing-dots"><i></i><i></i><i></i></span>`;
    el.dataset.buffer = "";
    el.dataset.reason = "";
  } else {
    // сохранённые мысли I.R. — сворачиваемый след, как Thought в ZCode
    if (m.reasoning) {
      let msecs = "";
      try {
        const mt = (JSON.parse(m.trace || "[]") || [])
          .find((s) => s.tool === "_meta");
        const mm = mt && mt.summary.match(/мысли ([\d.,]+) с/);
        if (mm) msecs = " · " + mm[1].replace(".", ",") + " сек";
      } catch (err) {}
      const th = document.createElement("details");
      th.className = "thinking kept";
      const sum = document.createElement("summary");
      sum.className = "t-label";
      sum.textContent = "МЫСЛИ I.R." + msecs + " · " + m.reasoning.length
        + " симв.";
      th.appendChild(sum);
      const body = document.createElement("div");
      body.className = "t-body";
      body.textContent = m.reasoning;
      th.appendChild(body);
      if (localStorage.getItem("ravenKeepThoughts") === "1") th.open = true;
      bubble.appendChild(th);
    }
    // след действий инструментов — «что я делал», как Terminal-строки
    let trace = [];
    try { trace = JSON.parse(m.trace || "[]") || []; } catch (e) {}
    if (trace.length) {
      const tr = document.createElement("details");
      tr.className = "thinking kept trace";
      const meta = trace.find((s) => s.tool === "_meta");
      const rows = trace.filter((s) => s.tool !== "_meta");
      const sum = document.createElement("summary");
      sum.className = "t-label";
      sum.textContent = "ДЕЙСТВИЯ I.R. (" + rows.length + ")"
        + (meta ? " · " + meta.summary : "");
      tr.appendChild(sum);
      trace = rows;
      const body = document.createElement("div");
      body.className = "t-body";
      for (const s of trace) {
        const row = document.createElement("div");
        row.className = "tr-row" + (s.ok ? "" : " bad");
        row.textContent = (s.ok ? "✓ " : "✗ ") + s.summary;
        body.appendChild(row);
      }
      tr.appendChild(body);
      bubble.appendChild(tr);
    }
    const content = document.createElement("div");
    content.innerHTML = renderMd(extractRichCards(m.content));
    bubble.appendChild(content);
    enhanceCode(bubble);
    renderMath(content);
    applyRichCards(bubble);
    if (m.id) {
      const row2 = document.createElement("div");
      row2.className = "meta-row";
      if (m.role === "user") {
        const ed = document.createElement("button");
        ed.className = "act"; ed.textContent = "✎ Правка";
        ed.onclick = () => editMessage(m);
        row2.appendChild(ed);
      }
      const fk = document.createElement("button");
      fk.className = "act"; fk.textContent = "⑂ Форк";
      fk.onclick = () => forkFrom(m);
      row2.appendChild(fk);
      bubble.appendChild(row2);
    }
    if (m.stopped) {
      const tag = document.createElement("span");
      tag.className = "tag-stopped";
      tag.textContent = " · остановлено";
      bubble.appendChild(tag);
    }
  }
  return el;
}

function attachAssistantActions(el, m) {
  if (m && m.role === "assistant") addAssistantActions(el, m);
}

function appendMessage(m, streaming) {
  $("welcome").style.display = "none";
  const box = $("messages");
  const el = buildMessageEl(m, streaming);
  // в DOM вставляем ДО addAssistantActions: тот ищет «последнее сообщение»
  // по ленте, и раньше el ещё не был в DOM — кнопка «Заново» не появлялась
  box.appendChild(el);
  attachAssistantActions(el, m);
  scrollBottom();
  return el;
}

/* лента инструментов внутри сообщения */
function stepsBox(el) {
  if (!el._stepsBox) {
    el._stepsBox = document.createElement("div");
    el._stepsBox.className = "steps-box";
  }
  const bubble = el.querySelector(".bubble");
  if (el._stepsBox.parentElement !== bubble) bubble.appendChild(el._stepsBox);
  return el._stepsBox;
}

function addToolStep(el, ev) {
  const box = stepsBox(el);
  let step = box.querySelector(`[data-call="${ev.id}"]`);
  if (ev.phase === "call") {
    step = document.createElement("div");
    step.className = "tool-step";
    step.dataset.call = ev.id;
    step.innerHTML = `<span class="ic">🔧</span><div class="s"></div><span class="st">работаю…</span>`;
    step.querySelector(".s").textContent = `${ev.tool}: ${ev.summary}`;
    box.appendChild(step);
  } else if (step) {
    step.classList.add(ev.ok === false ? "fail" : "ok");
    const st = step.querySelector(".st");
    st.textContent = ev.ok === false ? "ошибка" : "готово";
    if (ev.tool === "screenshot") {
      const m = (ev.result || "").match(/(?:screenshot_|image_)\d{8}_\d{6}.*?\.png/);
      if (m) {
        const img = document.createElement("img");
        img.className = "tool-shot";
        img.src = withKey("/api/screenshots/" + m[0]);
        img.alt = "скриншот";
        step.appendChild(img);
      }
    }
    const det = document.createElement("details");
    const sum = document.createElement("summary");
    sum.textContent = "результат";
    const pre = document.createElement("pre");
    pre.textContent = ev.result || "";
    det.appendChild(sum); det.appendChild(pre);
    step.appendChild(det);
  }
  scrollBottom();
}

function addApproval(el, ev) {
  const box = stepsBox(el);
  const card = document.createElement("div");
  card.className = "approval";
  card.dataset.call = ev.id;
  // имя инструмента может прийти из плагина/MCP-сервера — собираем карточку
  // DOM-апи, а не innerHTML с интерполяцией
  const q = document.createElement("div");
  q.className = "q";
  const b = document.createElement("b");
  b.textContent = "I.R. просит разрешение: ";
  q.appendChild(b);
  q.appendChild(document.createTextNode(ev.tool || ""));
  const code = document.createElement("div");
  code.className = "code";
  code.textContent = ev.summary || "";
  q.appendChild(code);
  const btns = document.createElement("div");
  btns.className = "btns";
  const yes = document.createElement("button");
  yes.className = "yes"; yes.textContent = "Разрешить";
  const no = document.createElement("button");
  no.className = "no"; no.textContent = "Отклонить";
  btns.appendChild(yes); btns.appendChild(no);
  card.appendChild(q); card.appendChild(btns);
  const decide = async (approved) => {
    yes.disabled = no.disabled = true;
    card.style.opacity = ".6";
    yes.textContent = approved ? "✓ разрешено" : "✗ отклонено";
    try {
      await api("/api/approve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: ev.id, approved }),
      });
    } catch (e) {}
  };
  yes.onclick = () => decide(true);
  no.onclick = () => decide(false);
  box.appendChild(card);
  scrollBottom();
  topAvatar.setState("listening");
}

function addAssistantActions(el, m) {
  const bubble = el.querySelector(".bubble");
  const row = document.createElement("div");
  row.className = "meta-row";
  const copy = document.createElement("button");
  copy.className = "act";
  copy.textContent = "Копировать";
  copy.onclick = () => navigator.clipboard.writeText(m.content);
  row.appendChild(copy);
  const speak = document.createElement("button");
  speak.className = "act";
  speak.textContent = "🔊 Озвучить";
  speak.onclick = () => speakText(m.content, speak);
  row.appendChild(speak);
  const vr = document.createElement("span");
  vr.className = "vote-row";
  const up = document.createElement("button");
  up.className = "act"; up.textContent = "▲"; up.title = "Понравилось";
  up.onclick = () => vote(m, 1, up);
  const dn = document.createElement("button");
  dn.className = "act"; dn.textContent = "▼"; dn.title = "Не понравилось — I.R. сделает урок";
  dn.onclick = () => vote(m, -1, dn);
  vr.appendChild(up); vr.appendChild(dn);
  row.appendChild(vr);
  const last = [...$("messages").querySelectorAll(".msg.assistant")].pop();
  if (el === last) {
    const regen = document.createElement("button");
    regen.className = "act";
    regen.textContent = "Заново";
    regen.onclick = regenerate;
    row.appendChild(regen);
  }
  // действия всегда ПЕРВЫМ рядом: при отложенной привязке (лента чанками)
  // row2 с форком уже может лежать в пузыре
  bubble.insertBefore(row, bubble.querySelector(".meta-row"));
}

function scrollBottom(force) {
  const box = $("messages");
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  // behavior:"instant" перекрывает CSS scroll-behavior:smooth — иначе
  // анимация на каждый тик стрима делает автоскролл дёрганым
  if (near || force) box.scrollTo({ top: box.scrollHeight, behavior: "instant" });
}

/* ---------- стриминг ---------- */
/* Полный re-parse markdown каждый кадр (rAF) на длинном ответе съедал CPU:
   рендерим не чаще STREAM_MS и не рендерим вовсе, если буфер не менялся. */
const STREAM_MS = 120;
let streamTimer = 0;
let lastStreamTs = 0;

function renderStreaming(el) {
  if (streamTimer) return;
  const now = performance.now();
  const wait = Math.max(0, STREAM_MS - (now - lastStreamTs));
  if (wait > 0) {
    streamTimer = setTimeout(() => {
      streamTimer = 0;
      lastStreamTs = performance.now();
      renderStreaming(el);
    }, wait);
    return;
  }
  lastStreamTs = now;
  requestAnimationFrame(() => {
    const bubble = el.querySelector(".bubble");
    if (!bubble || !el.isConnected) return;  // узел уже заменён финальным
    const buf = el.dataset.buffer || "";
    const reason = el.dataset.reason || "";
    if (buf === el._lastBuf && reason === el._lastReason) return;
    el._lastBuf = buf;
    el._lastReason = reason;
    const steps = el._stepsBox;
    bubble.innerHTML = "";
    if (reason) {
      const th = document.createElement("div");
      th.className = "thinking";
      const lbl = document.createElement("div");
      lbl.className = "t-label";
      lbl.textContent = "МЫСЛИ I.R.";
      th.appendChild(lbl);
      th.appendChild(document.createTextNode(reason));
      bubble.appendChild(th);
      th.scrollTop = th.scrollHeight;
    }
    const content = document.createElement("div");
    content.innerHTML = renderMd(buf) + '<span class="cursor"></span>';
    bubble.appendChild(content);
    enhanceCode(bubble, el);
    renderMath(content);
    if (steps && steps.children.length) bubble.appendChild(steps);
    scrollBottom();
  });
}

/* ---------- TTS ---------- */
function stripForSpeech(md) {
  return (md || "")
    .replace(/⟦art:[^\]⟧]+⟧/g, " ")
    .replace(/⟦rich:[^⟧]+⟧/g, " ")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/[*_~>|]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 950);
}

async function speakText(md, btn) {
  // у прошлого проигрывания могли остаться висящая кнопка и промис
  // голосового цикла — освобождаем, иначе «Поговорим» встаёт навсегда
  stopSpeaking();
  const text = stripForSpeech(md);
  if (!text) {
    if (state._ttsResolve) { const r = state._ttsResolve; state._ttsResolve = null; r(); }
    return;
  }
  state._ttsBtn = btn || null;
  if (btn) { btn.textContent = "… готовлю голос"; btn.disabled = true; }
  topAvatar.setState("speaking");
  try {
    const s = state.settings || {};
    const d = await api("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice: s.tts_voice || "", rate: s.tts_rate || 0 }),
    });
    const audio = new Audio(withKey(d.url));
    state.audio = audio;
    const finish = () => {
      topAvatar.setState(state.voiceLoop ? "listening" : "idle");
      if (state._ttsBtn) {
        state._ttsBtn.textContent = "🔊 Озвучить";
        state._ttsBtn.disabled = false;
        state._ttsBtn = null;
      }
      if (state._ttsResolve) { state._ttsResolve(); state._ttsResolve = null; }
    };
    audio.onended = finish;
    audio.onerror = finish;
    await audio.play();
    if (state.voiceLoop) startBargeIn(audio);
  } catch (e) {
    topAvatar.setState("idle");
    $("composerMeta").textContent = "Озвучка не удалась: " + e.message;
    if (btn) { btn.textContent = "🔊 Озвучить"; btn.disabled = false; }
    if (state._ttsBtn === btn) state._ttsBtn = null;
    if (state._ttsResolve) { const r = state._ttsResolve; state._ttsResolve = null; r(); }
  }
}

function stopSpeaking() {
  if (state.audio) {
    try { state.audio.pause(); } catch (e) {}
    state.audio = null;
  }
  if (state._ttsBtn) {
    state._ttsBtn.textContent = "🔊 Озвучить";
    state._ttsBtn.disabled = false;
    state._ttsBtn = null;
  }
  if (!state.generating) topAvatar.setState(state.recording ? "listening" : "idle");
}

/* barge-in: во время озвучки слушаем микрофон; громкая речь — стоп */
async function startBargeIn(audio) {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ctx = new AudioContext({ sampleRate: 16000 });
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    let loud = 0;
    proc.onaudioprocess = (e) => {
      if (state.audio !== audio) { cleanup(); return; }
      const d = e.inputBuffer.getChannelData(0);
      let sum = 0;
      for (let i = 0; i < d.length; i++) sum += d[i] * d[i];
      const rms = Math.sqrt(sum / d.length);
      loud = rms > 0.05 ? loud + 1 : 0;
      if (loud >= 2) {
        cleanup();
        stopSpeaking();
        api("/api/stop", { method: "POST" }).catch(() => {});
        showToast("Перебила — слушаю вас", "⌦");
      }
    };
    function cleanup() {
      try {
        proc.onaudioprocess = null; proc.disconnect();
        stream.getTracks().forEach((t) => t.stop()); ctx.close();
      } catch (e) {}
    }
    src.connect(proc);
    // ScriptProcessor обязан дотягиваться до destination, чтобы работал, но
    // прямой прок бросает микрофон в колонки (самоперехват). Гейн 0 глушит.
    const mute = ctx.createGain();
    mute.gain.value = 0;
    proc.connect(mute);
    mute.connect(ctx.destination);
  } catch (e) {}
}

/* ---------- чат: отправка ---------- */
async function send(text, regenerate = false) {
  // guard ДО разбора вложений и создания диалога: иначе второй Enter во
  // время генерации создавал второй диалог и терял прикреплённые файлы
  if (state.generating) return;
  if (state.attached?.length) {
    const list = state.attached.map((a) => a.path).join("; ");
    // пути в обратных кавычках: подчёркивания в именах файлов ломают
    // markdown (курсив/зачёркивание съедали путь на скрине владельца)
    text = text + "\n\n[Пользователь прикрепил файлы — прочитай их "
         + "инструментом read_file: `" + list + "`]";
    state.attached = [];
    renderAttachChips();
  }
  if (!state.currentId) {
    const d = await api("/api/conversations", { method: "POST" });
    state.currentId = d.conversation.id;
    loadConversations();
  }
  let payload = { conversation_id: state.currentId };
  // thinking-чип: override настроек на это сообщение (null = как в настройках)
  if (state.thinkOverride === true || state.thinkOverride === false) {
    payload.thinking = state.thinkOverride;
  }
  if (regenerate) {
    payload.regenerate = true;
    const msgs = $("messages").querySelectorAll(".msg.assistant");
    if (msgs.length) msgs[msgs.length - 1].remove();
  } else {
    payload.content = text;
    appendMessage({ role: "user", content: text }, false);
    $("input").value = "";
    clearDraft();
    autosize();
  }
  $("welcome").style.display = "none";
  stopSpeaking();

  state.generating = true;
  setComposerMode(true);
  topAvatar.setState("thinking");
  const ael = appendMessage({ role: "assistant", content: "" }, true);
  let doneData = null;
  // аварийный обрыв чтения SSE: сервер и так пишет ответ в базу, если окно
  // закроется, — AbortController нужен против зависшего соединения
  state.chatAbort = new AbortController();

  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: Object.assign({ "Content-Type": "application/json" },
        lanKey() ? { "X-Raven-Key": lanKey() } : {}),
      body: JSON.stringify({...payload, private: state.privateMode}),
      signal: state.chatAbort.signal,
    });
    if (!resp.ok) {
      const e = await resp.json().catch(() => ({}));
      throw new Error(e.error || `HTTP ${resp.status}`);
    }
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let sse = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      sse += dec.decode(value, { stream: true });
      let idx;
      while ((idx = sse.indexOf("\n\n")) >= 0) {
        const chunk = sse.slice(0, idx); sse = sse.slice(idx + 2);
        const line = chunk.split("\n").find((l) => l.startsWith("data:"));
        if (!line) continue;
        const ev = JSON.parse(line.slice(5).trim());
        if (ev.type === "token") {
          ael.dataset.buffer = (ael.dataset.buffer || "") + ev.text;
          renderStreaming(ael);
        } else if (ev.type === "reasoning") {
          ael.dataset.reason = (ael.dataset.reason || "") + ev.text;
          renderStreaming(ael);
        } else if (ev.type === "tool") {
          addToolStep(ael, ev);
        } else if (ev.type === "approval") {
          addApproval(ael, ev);
        } else if (ev.type === "meta") {
          if (!regenerate && ev.user_message) state.currentId = ev.conversation_id;
        } else if (ev.type === "queued") {
          setQueueNotice(ael, ev.position);
        } else if (ev.type === "status") {
          $("composerMeta").textContent = "I.R.: " + (ev.text || "");
        } else if (ev.type === "queue_start") {
          setQueueNotice(ael, 0);
        } else if (ev.type === "done") {
          doneData = ev;
        } else if (ev.type === "error") {
          throw new Error(ev.message);
        }
      }
    }

    const finalText = ael.dataset.buffer || "";
    const m = doneData && doneData.message
      ? doneData.message
      : { role: "assistant", content: finalText, stopped: doneData && doneData.stopped };
    ael.remove();
    let stepsTransfer = null;
    if (ael._stepsBox && ael._stepsBox.children.length) {
      stepsTransfer = ael._stepsBox;
    }
    if (m.content && m.content.trim()) {
      const el = appendMessage(m, false);
      const bubble = el.querySelector(".bubble");
      if (stepsTransfer) {
        bubble.insertBefore(stepsTransfer, bubble.querySelector(".meta-row"));
      }
      if (doneData && doneData.artifacts && doneData.artifacts.length) {
        applyArtifacts(bubble, doneData.artifacts);
      }
      renderSources(bubble, doneData && doneData.sources);
    } else if (stepsTransfer) {
      // агент отработал инструментами, но финальный текст пуст: не теряем
      // историю шагов — прикрепляем её к последнему сообщению диалога
      const box2 = $("messages");
      const anchor = box2.querySelector(".msg:last-child .bubble");
      if (anchor) anchor.appendChild(stepsTransfer);
      else {
        const stub = appendMessage({ role: "assistant",
          content: "(I.R. ответил только действиями инструментов)" }, false);
        stub.querySelector(".bubble").appendChild(stepsTransfer);
      }
    }
    if (doneData) {
      topAvatar.setMood(doneData.mood || "calm");
      topAvatar.setState(state.recording ? "listening" : "idle");
      const parts = [];
      if (doneData.brain === "cloud") {
        parts.push(`☁ ${(doneData.cloud_model || "").split("/").pop()}`);
      }
      if (doneData.rounds > 1) parts.push(`${doneData.rounds} шагов`);
      if (doneData.reflected) parts.push(t("done.reflected", {}, "✎ переписано после самопроверки"));
      if (doneData.knowledge_used) parts.push(`знаний: ${doneData.knowledge_used}`);
      if (doneData.tps) parts.push(`${doneData.tokens} ток · ${doneData.tps} ток/с`);
      if (doneData.ctx && doneData.ctx.limit) {
        parts.push(`${t("done.ctx", {}, "контекст")} ≈${doneData.ctx.used}/${doneData.ctx.limit}`);
      }
      $("composerMeta").textContent = "I.R.: " + parts.join(" · ");
      if (doneData.memories_added && doneData.memories_added.length) {
        $("composerMeta").textContent += ` · запомнил: «${doneData.memories_added[0]}»`;
        loadMemories();
      }
      if (((state.settings || {}).auto_tts || state.voiceLoop) && m.content) speakText(m.content);
      // голосовой цикл ждёт ttsDone: если озвучка не стартовала (пустой
      // ответ, выключена настройка), промис надо закрыть — иначе «Поговорим»
      // встанет навсегда
      if (state._ttsResolve && !state.audio) {
        const r = state._ttsResolve; state._ttsResolve = null; r();
      }
    }
    loadConversations();
  } catch (e) {
    if (e && e.name === "AbortError") {
      // соединение оборвали сами (кнопка ■ при зависшем SSE): что пришло —
      // то пришло, сервер допишет в базу сам
      const buf = ael.dataset.buffer || "";
      ael.remove();
      if (buf.trim()) appendMessage({ role: "assistant", content: buf, stopped: true }, false);
      $("composerMeta").textContent = "Остановлено";
    } else {
      topAvatar.setState("idle");
      const buf = ael.dataset.buffer || "";
      ael.remove();
      if (buf.trim()) appendMessage({ role: "assistant", content: buf, stopped: true }, false);
      const errEl = document.createElement("div");
      errEl.className = "msg assistant";
      errEl.innerHTML = `<div class="avatar">${miniAvatarSvg()}</div><div class="bubble" style="border-color: var(--err);">⚠ ${String(e.message || e).replace(/</g, "&lt;")}</div>`;
      $("messages").appendChild(errEl);
      scrollBottom();
    }
  } finally {
    state.generating = false;
    state.chatAbort = null;
    setComposerMode(false);
    renderConversations();
  }
}

async function regenerate() {
  if (state.generating || !state.currentId) return;
  send("", true);
}

/*
 Очередь к модели. Модель одна, поэтому второй вопрос не получает «мозг
 занят» — он ждёт слота, и backend присылает позицию. Без неё пустое
 «думание» выглядит зависшим, и вопрос отправляют ещё раз: очередь только
 растёт. position === 0 значит «слот наш, ждём первый токен».
*/
function setQueueNotice(el, position) {
  const bubble = el.querySelector(".bubble");
  if (!bubble) return;
  let box = bubble.querySelector(".queue-notice");
  if (!position) {
    if (box) box.remove();
    $("composerMeta").textContent = t("queue.start", {}, "I.R.: думаю…");
    topAvatar.setState("thinking");
    return;
  }
  if (!box) {
    box = document.createElement("div");
    box.className = "queue-notice";
    bubble.appendChild(box);
  }
  box.textContent = t("queue.waiting", { n: position },
    `⏳ I.R. отвечает на другой вопрос — ваша очередь: ${position}`);
  $("composerMeta").textContent = t("queue.position", { n: position },
    `I.R.: в очереди, позиция ${position}`);
  topAvatar.setState("waiting");
}

function setComposerMode(busy) {
  $("btnSend").classList.toggle("hidden", busy);
  $("btnStop").classList.toggle("hidden", !busy);
  $("input").disabled = false;
  $("input").placeholder = busy
    ? t("composer.busy", {}, "I.R. отвечает… можно остановить кнопкой ■")
    : t("composer.ph", {}, "Напишите I.R. сообщение…  (Enter — отправить, Shift+Enter — новая строка)");
  // пульс на чате, который прямо сейчас генерирует
  const row = document.querySelector("#convList .conv.active");
  if (row) row.classList.toggle("working", busy);
}

/* ---------- композер ---------- */
function autosize() {
  const ta = $("input");
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 180) + "px";
}

$("input").addEventListener("input", autosize);
$("input").addEventListener("input", saveDraftSoon);
// Ctrl+V с картинкой в буфере — прикрепляем как вложение
$("input").addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.files || [])];
  if (!files.length) return;
  e.preventDefault();
  for (const f of files) {
    attachByBytes(f).catch((err) => {
      $("composerMeta").textContent = "📎 " + err.message;
    });
  }
});
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    const v = $("input").value.trim();
    if (v) send(v);
  }
});
/* ---------- сворачивание сайдбара в рельс (как в Z.ai) ---------- */
function applyRail(on) {
  document.body.classList.toggle("rail", on);
  $("btnRail").textContent = on ? "»" : "◧";
  $("btnRail").title = on
    ? t("tt.unrail", {}, "Развернуть панель (Ctrl+B)")
    : t("tt.rail", {}, "Свернуть панель (Ctrl+B)");
}
$("btnRail").onclick = () => {
  const on = !document.body.classList.contains("rail");
  localStorage.setItem("ravenRail", on ? "1" : "0");
  applyRail(on);
};
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && !e.shiftKey && !e.altKey &&
      (e.key === "b" || e.key === "B" || e.key === "и" || e.key === "И")) {
    e.preventDefault();
    $("btnRail").onclick();
  }
});
applyRail(localStorage.getItem("ravenRail") === "1");

/* ---------- шаблоны промптов (ИДЕИ_СВЕЖИЕ п.10) ---------- */
function tplLoad() {
  try { return JSON.parse(localStorage.getItem("ravenTemplates") || "[]"); }
  catch (e) { return []; }
}
function tplSaveAll(list) {
  localStorage.setItem("ravenTemplates", JSON.stringify(list.slice(0, 50)));
  renderTplList();
}
function renderTplList() {
  const box = $("tplList");
  box.innerHTML = "";
  const list = tplLoad();
  if (!list.length) {
    const hint = document.createElement("p");
    hint.className = "panel-hint";
    hint.textContent = t("tpl.empty", {},
      "Пусто. Напишите в поле ввода повторно используемый промпт и нажмите «Сохранить».");
    box.appendChild(hint);
    return;
  }
  list.forEach((tpl, idx) => {
    const row = document.createElement("div");
    row.className = "tpl-item";
    const txt = document.createElement("div");
    txt.className = "c";
    txt.textContent = tpl.name || tpl.text.slice(0, 60);
    txt.title = tpl.text;
    txt.onclick = () => {
      $("input").value = tpl.text;
      autosize();
      $("tplPanel").classList.add("hidden");
      $("input").focus();
    };
    const del = document.createElement("button");
    del.className = "del"; del.textContent = "✕"; del.title = "Удалить";
    del.onclick = () => {
      const l = tplLoad();
      l.splice(idx, 1);
      tplSaveAll(l);
    };
    row.appendChild(txt); row.appendChild(del);
    box.appendChild(row);
  });
}
$("btnTpl").onclick = () => {
  renderTplList();
  $("tplPanel").classList.toggle("hidden");
};
$("btnTplClose").onclick = () => $("tplPanel").classList.add("hidden");
$("btnTplSave").onclick = () => {
  const text = $("input").value.trim();
  if (!text) {
    $("composerMeta").textContent = t("tpl.needText", {},
      "Напишите промпт в поле ввода — его сохраню как шаблон");
    return;
  }
  const list = tplLoad();
  const name = text.split("\n")[0].slice(0, 60);
  list.unshift({ name, text });
  tplSaveAll(list);
  $("composerMeta").textContent = t("tpl.saved", {}, "Шаблон сохранён");
};

$("btnSend").onclick = () => {
  const v = $("input").value.trim();
  if (v) send(v);
};
$("btnStop").onclick = () => {
  api("/api/stop", { method: "POST" }).catch(() => {});
  // нормальный путь: сервер останавливается и шлёт done. Если SSE завис
  // (пол-соединения мертво), через 10 с рвём чтение на нашей стороне
  setTimeout(() => {
    if (state.generating && state.chatAbort) {
      try { state.chatAbort.abort(); } catch (e) {}
    }
  }, 10000);
};
document.querySelectorAll(".chip").forEach((c) => {
  c.onclick = () => send(c.dataset.q);
});
$("btnNew").onclick = newConversation;
$("btnPrivate").onclick = () => {
  state.privateMode = !state.privateMode;
  $("btnPrivate").style.color = state.privateMode ? "var(--accent)" : "";
  $("btnPrivate").title = state.privateMode
    ? "Приватный режим ВКЛЮЧЁН — диалог не сохраняется"
    : "Приватный режим — диалог не сохраняется";
  showToast(state.privateMode ? "🕶 Приватный режим включён" : "Приватный режим выключен");
};
let _searchTimer = 0;
$("search").addEventListener("input", (e) => {
  const q = e.target.value.trim();
  // раньше запрос уходил на каждую клавишу — при FTS это лишняя работа
  clearTimeout(_searchTimer);
  _searchTimer = setTimeout(() => {
    if (q.length >= 3) searchMessages(q);
    else renderConversations();
  }, 250);
});

/* ---------- память ---------- */
async function loadMemories() {
  const d = await api("/api/memories");
  const box = $("memoryList");
  box.innerHTML = "";
  if (!d.memories.length) {
    box.innerHTML = `<p class="panel-hint">Пока пусто. Добавьте факты — и I.R. будет учитывать их во всех диалогах.</p>`;
    return;
  }
  for (const m of d.memories) {
    const el = document.createElement("div");
    el.className = "memory-item";
    const badge = m.source === "auto" ? `<span class="kb-src auto">авто</span>` :
                  m.source === "model" ? `<span class="kb-src model">I.R.</span>` : "";
    el.innerHTML = `<div class="c"></div>${badge}<button class="del" title="Забыть">✕</button>`;
    el.querySelector(".c").textContent = m.content;
    el.querySelector(".del").onclick = async () => {
      await api("/api/memories/" + m.id, { method: "DELETE" });
      loadMemories();
    };
    box.appendChild(el);
  }
}
$("btnMemory").onclick = () => {
  $("memoryPanel").classList.toggle("hidden");
  $("nestPanel").classList.add("hidden");
  loadMemories();
};
$("btnMemoryClose").onclick = () => $("memoryPanel").classList.add("hidden");
$("btnMemoryAdd").onclick = addMemory;
$("memoryInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter") addMemory();
});
async function addMemory() {
  const v = $("memoryInput").value.trim();
  if (!v) return;
  await api("/api/memories", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: v }),
  });
  $("memoryInput").value = "";
  loadMemories();
}

/* ---------- гнездо ---------- */
$("btnNest").onclick = () => {
  $("memoryPanel").classList.add("hidden");
  $("knowledgePanel").classList.add("hidden");
  openNest();
};
$("btnNestClose").onclick = () => $("nestPanel").classList.add("hidden");
$("btnNestZip").onclick = () => downloadNestZip();

/* ---------- база знаний ---------- */
async function loadKnowledge() {
  try {
    const d = await api("/api/knowledge");
    $("knowledgeStatus").textContent =
      `${d.docs_count} докум. · ${d.chunks_count} фрагментов · ` +
      (d.semantic ? "семантический поиск (эмбеддинги)" : "ключевой поиск (FTS)");
    const box = $("knowledgeList");
    box.innerHTML = "";
    if (!d.docs.length) {
      box.innerHTML = `<p class="panel-hint">Пока пусто. Загрузите инструкции, заметки, документацию — I.R. будет опираться на них в ответах.</p>`;
      return;
    }
    for (const doc of d.docs) {
      const el = document.createElement("div");
      el.className = "memory-item";
      el.innerHTML = `<div class="c"><b></b><div class="panel-hint"></div></div>` +
        `<button class="del" title="Удалить">✕</button>`;
      el.querySelector("b").textContent = doc.name;
      el.querySelector(".panel-hint").textContent =
        `${doc.chunks} фрагм. · ${(doc.size / 1024).toFixed(1)} КБ`;
      el.querySelector(".del").onclick = async () => {
        await api("/api/knowledge/" + doc.id, { method: "DELETE" });
        loadKnowledge();
      };
      box.appendChild(el);
    }
  } catch (e) {
    $("knowledgeStatus").textContent = "Ошибка: " + e.message;
  }
}
$("btnKnowledge").onclick = () => {
  $("memoryPanel").classList.add("hidden");
  $("nestPanel").classList.add("hidden");
  $("knowledgePanel").classList.remove("hidden");
  loadKnowledge();
  if (typeof srsStatusRefresh === "function") srsStatusRefresh();
};
$("btnKnowledgeClose").onclick = () => $("knowledgePanel").classList.add("hidden");

/* ---------- SRS-повторения знаний ---------- */
let srsCardId = null;
async function srsStatusRefresh() {
  try {
    const st = await api("/api/srs/enroll");
    $("srsStatus").textContent = t("srs.status", { due: st.due, total: st.total },
      "Карточек: {total}, к повторению сейчас: {due}");
  } catch (e) {}
}
async function srsNext() {
  $("srsQuestion").textContent = t("srs.thinking", {}, "Придумываю вопрос…");
  $("srsHint").textContent = "";
  try {
    const d = await api("/api/srs/quiz", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    if (d.done) {
      $("srsDoc").textContent = "";
      $("srsQuestion").textContent = t("srs.done", {},
        "На сейчас всё повторено — заглядывайте, когда появятся новые документы.");
      $("btnSrsGood").disabled = $("btnSrsForgot").disabled = true;
      srsStatusRefresh();
      return;
    }
    srsCardId = d.card.id;
    $("srsDoc").textContent = "📄 " + d.card.doc_name;
    $("srsQuestion").textContent = d.question;
    $("btnSrsGood").disabled = $("btnSrsForgot").disabled = false;
  } catch (e) {
    $("srsQuestion").textContent = t("srs.error", { msg: e.message },
      "Ошибка: {msg}");
  }
}
async function srsAnswer(good) {
  if (!srsCardId) return;
  $("btnSrsGood").disabled = $("btnSrsForgot").disabled = true;
  try {
    const d = await api("/api/srs/answer", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ card_id: srsCardId, quality: good ? "good" : "again" }),
    });
    $("srsHint").textContent = t("srs.next", { days: d.interval_days },
      "Следующий показ через {days} дн.");
    setTimeout(srsNext, 900);
  } catch (e) {
    $("srsHint").textContent = e.message;
  }
}
$("btnSrsQuiz").onclick = () => {
  $("srsQuizOverlay").classList.remove("hidden");
  $("btnSrsGood").disabled = $("btnSrsForgot").disabled = false;
  srsNext();
};
$("btnSrsClose").onclick = () => $("srsQuizOverlay").classList.add("hidden");
$("btnSrsGood").onclick = () => srsAnswer(true);
$("btnSrsForgot").onclick = () => srsAnswer(false);
$("knowledgeFile").addEventListener("change", async () => {
  const files = [...$("knowledgeFile").files];
  for (const f of files) {
    $("knowledgeStatus").textContent = `Загружаю ${f.name}…`;
    try {
      const r = await fetch("/api/knowledge", {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream",
                   "X-Filename": encodeURIComponent(f.name) },
        body: await f.arrayBuffer(),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
    } catch (e) {
      $("knowledgeStatus").textContent = `${f.name}: ${e.message}`;
      return;
    }
  }
  $("knowledgeFile").value = "";
  loadKnowledge();
});

/* ---------- настройки ---------- */
const CLOUD_PRESETS = [
  ["anthropic/claude-3.5-haiku", "Claude 3.5 Haiku — быстрый и умный"],
  ["openai/gpt-4o-mini", "GPT-4o mini — дешёвый универсальный"],
  ["google/gemini-2.0-flash-001", "Gemini 2.0 Flash — быстрый"],
  ["meta-llama/llama-3.3-70b-instruct", "Llama 3.3 70B — открытая"],
  ["deepseek/deepseek-chat", "DeepSeek V3 — сильная открытая"],
];

/* ---------- панель миссий в настройках ---------- */
async function loadMissionsPanel() {
  const box = $("stMissions");
  if (!box) return;
  const { missions } = await api("/api/missions");
  box.innerHTML = "";
  if (!missions.length) {
    box.innerHTML = '<p class="panel-hint">Миссий нет — добавь сверху или попроси I.R. в чате.</p>';
    return;
  }
  for (const m of missions) {
    const row = document.createElement("div");
    row.className = "mission-row";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = m.enabled;
    chk.title = "Включена";
    chk.onchange = async () => {
      await api("/api/missions/toggle", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: m.id, enabled: chk.checked }) });
    };
    const label = document.createElement("span");
    label.className = "mission-text";
    label.textContent = `№${m.id} · ${m.time} · ${m.days} — ${m.text}`;
    const del = document.createElement("button");
    del.className = "act";
    del.textContent = "✕";
    del.title = "Удалить";
    del.onclick = async () => {
      await api("/api/missions/delete", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: m.id }) });
      loadMissionsPanel().catch(() => {});
    };
    row.appendChild(chk);
    row.appendChild(label);
    row.appendChild(del);
    box.appendChild(row);
  }
}

async function openSettings() {
  const [s, st, voices] = await Promise.all([
    api("/api/settings"),
    pollStatus(),
    api("/api/tts/voices").catch(() => ({ voices: [] })),
  ]);
  state.settings = s.settings;
  const cfg = s.settings;
  loadMissionsPanel().catch(() => {});
  $("stSystem").value = cfg.system_prompt;
  $("stTemp").value = cfg.temperature;
  $("stTempVal").textContent = (+cfg.temperature).toFixed(2);
  $("stNPredict").value = cfg.n_predict;
  $("stCtx").value = String(cfg.n_ctx);
  $("stGpu").value = cfg.gpu_mode;
  $("stThinking").value = cfg.thinking === "auto" ? "auto" : (cfg.thinking ? "on" : "off");
  $("stAutoTts").checked = !!cfg.auto_tts;
  $("stSoundReady").checked = cfg.sound_ready !== false;
  if ($("stWake")) $("stWake").checked = !!cfg.wake_filter;
  $("stRate").value = cfg.tts_rate || 0;
  $("stRateVal").textContent = String(cfg.tts_rate || 0);
  $("stBg").value = cfg.background || "blob";
  $("stTray").value = cfg.tray === false ? "0" : "1";
  $("stAutostart").checked = !!cfg.autostart;
  $("stPersona").value = cfg.persona || "ir";
  $("stLang").value = cfg.language || i18nLang();
  $("stTheme").value = localStorage.getItem("ravenTheme") || "dark";
  $("stZoom").value = localStorage.getItem("ravenZoom") || "1";
  $("stAgent").checked = cfg.agent_tools !== false;
  $("stHands").checked = cfg.hands_enabled !== false;
  $("stRoots").value = cfg.agent_roots || "";
  $("stBriefingCity").value = cfg.briefing_city || "";
  $("stWatchPaths").value = cfg.watch_paths || "";
  $("stBriefingEnabled").checked = !!cfg.briefing_enabled;
  $("stBriefingTime").value = cfg.briefing_time || "09:00";
  $("stDaySummary").checked = !!cfg.day_summary_enabled;
  $("stDaySummaryTime").value = cfg.day_summary_time || "21:00";
  $("stReflect").checked = !!cfg.self_reflection;
  $("stMachineCare").checked = cfg.machine_care !== false;
  $("stRecall").checked = cfg.recall_similar !== false;
  $("stProjectDir").value = cfg.project_dir || "";
  $("stSttEngine").value = cfg.stt_engine || "auto";
  $("stSttModel").value = cfg.stt_model || "base";
  $("stWakeAlways").checked = !!state.wakeAlways;
  $("stAutoMem").checked = cfg.auto_memory !== false;
  $("stKnowInject").checked = cfg.knowledge_inject !== false;
  $("stRouter").value = cfg.router_mode || "local";
  $("stKey").value = "";
  $("stKey").dataset.clear = "";
  $("stKeyHint").innerHTML = cfg.has_cloud_key
    ? `Ключ сохранён (${cfg.openrouter_key}) · <span id="stKeyClear" style="cursor:pointer;color:var(--err)">стереть</span>`
    : "Ключ не задан — облачный мозг недоступен";
  const clearEl = $("stKeyClear");
  if (clearEl) clearEl.onclick = () => { $("stKey").dataset.clear = "1"; $("stKeyHint").textContent = "Ключ будет удалён после сохранения"; };

  const sel = $("stCloudModel");
  sel.innerHTML = "";
  for (const [v, label] of CLOUD_PRESETS) {
    const o = document.createElement("option");
    o.value = v; o.textContent = label;
    sel.appendChild(o);
  }
  if (($("stCloudBase").value || "").trim()) {
    const o = document.createElement("option");
    o.value = "deepseek-chat"; o.textContent = "deepseek-chat (свой провайдер)";
    sel.appendChild(o);
  }
  if (cfg.cloud_model && !CLOUD_PRESETS.some(([v]) => v === cfg.cloud_model)) {
    const o = document.createElement("option");
    o.value = cfg.cloud_model; o.textContent = cfg.cloud_model;
    sel.appendChild(o);
  }
  $("stCloudBase").value = cfg.cloud_base_url || "";
  $("stCloudModelCustom").value = cfg.cloud_base_url ? (cfg.cloud_model || "") : "";
  // свой провайдер → имя модели берём из ручного поля
  const syncCloudCustom = () => {
    const custom = ($("stCloudBase").value || "").trim();
    if (custom) sel.disabled = true;
    else sel.disabled = false;
  };
  $("stCloudBase").oninput = syncCloudCustom;
  const pickFree = (base, model) => {
    $("stCloudBase").value = base;
    $("stCloudModelCustom").value = model;
    syncCloudCustom();
    $("stKeyHint").textContent = "Адрес и модель подставлены — вставь ключ "
      + "провайдера и сохрани.";
  };
  $("btnCloudHf").onclick = () =>
    pickFree("https://router.huggingface.co/v1",
             "deepseek-ai/DeepSeek-V3-0324");
  $("btnCloudSf").onclick = () =>
    pickFree("https://api.siliconflow.cn/v1",
             "Qwen/Qwen2.5-7B-Instruct");
  syncCloudCustom();

  const selV = $("stVoice");
  selV.innerHTML = "";
  const vs = (voices.voices || []).sort((a, b) =>
    (a.culture.startsWith("ru") ? -1 : 1) - (b.culture.startsWith("ru") ? -1 : 1));
  if (!vs.length) {
    const o = document.createElement("option");
    o.textContent = "голоса не найдены (SAPI)";
    selV.appendChild(o);
  }
  for (const v of vs) {
    const o = document.createElement("option");
    o.value = v.name;
    o.textContent = `${v.name} (${v.culture})`;
    selV.appendChild(o);
  }
  selV.value = cfg.tts_voice || (vs[0] && vs[0].name) || "";
  $("stTtsEngine").value = cfg.tts_engine || "auto";
  if (!Array.from(selV.options).some((o) => o.value === selV.value) && cfg.tts_voice) {
    const o = document.createElement("option");
    o.value = o.textContent = cfg.tts_voice;
    selV.appendChild(o);
  }

  $("stLanEnabled").checked = !!cfg.lan_enabled;
  $("stLanKey").value = cfg.lan_key || "";
  const lanUrls = (st && st.lan && st.lan.urls) || [];
  $("stLanHint").textContent = cfg.lan_enabled
    ? (lanUrls.length
        ? t("st.lan.hintOn", { url: lanUrls[0] },
            "Откройте на телефоне: {url}")
        : t("st.lan.hintFw", {},
            "Включено. Если телефон не подключается — разрешите Raven в брандмауэре Windows (частная сеть)."))
    : t("st.lan.hintOff", {}, "Выключено — Raven отвечает только на этом компьютере.");
  $("stTgToken").value = cfg.tg_token || "";
  $("stTgToken").placeholder = cfg.has_tg_token
    ? "сохранён (" + (cfg.tg_token || "") + ") — введите новый, чтобы заменить"
    : "123456:AA…";
  $("stTgUsers").value = cfg.tg_allowed_users || "";
  $("stTgEnabled").checked = !!cfg.tg_enabled;
  $("stTgStatus").textContent = st && st.tg_status && st.tg_status.running
    ? "— работает" : "— не запущен";
  $("stMcpServers").value = cfg.mcp_servers || "[]";
  $("stBackupEn").checked = !!cfg.backup_enabled;
  api("/api/models").then((r) => {
    const sel = $("stModel");
    sel.innerHTML = "";
    for (const m of r.models || []) {
      const o = document.createElement("option");
      o.value = m.name;
      o.textContent = m.name + " (" + m.size_gb + " ГБ)";
      sel.appendChild(o);
    }
    const cur = cfg.model_path || "";
    if (cur && ![...sel.options].some((o) => o.value === cur)) {
      const o = document.createElement("option");
      o.value = cur; o.textContent = cur + " (текущая)";
      sel.appendChild(o);
    }
    sel.value = cur || "";
    const m14 = (r.models || []).find((m) => m.name.includes("14B"));
    if (m14 && cur !== m14.name) {
      $("stModelHint").textContent = "Доступна 14B (умнее, но ~1 ток/с на "
        + "8 ГБ VRAM — для редких тяжёлых задач). Выбор перезапустит мозг.";
    }
  }).catch(() => {});
  $("stBackupDays").value = String(cfg.backup_days || 7);
  $("stBackupDir").value = cfg.backup_dir || "";
  $("stWebdavEn").checked = !!cfg.webdav_enabled;
  $("stWebdavUrl").value = cfg.webdav_url || "https://webdav.yandex.ru";
  $("stWebdavFolder").value = cfg.webdav_folder || "/Raven-бэкап/";
  $("stWebdavKeep").value = String(cfg.webdav_keep || 10);
  $("stWebdavToken").value = cfg.webdav_token || "";
  $("stKeepThoughts").checked =
    localStorage.getItem("ravenKeepThoughts") === "1";
  $("stBackupEn").checked = !!cfg.backup_enabled;
  $("stBackupDays").value = String(cfg.backup_days || 7);
  $("stBackupDir").value = cfg.backup_dir || "";
  $("stKeepThoughts").checked =
    localStorage.getItem("ravenKeepThoughts") === "1";
  $("stMcpStatus").textContent = st ? `MCP-инструментов у агента: ${st.mcp_tools || 0}` : "";
  renderPlugins();
  const pk = cfg.platform_key || "";
  $("stApiKey").value = pk;
  $("stApiUrlHint").textContent = location.origin + "/v1";

  $("stModelInfo").textContent = st && st.model_file
    ? `Модель: ${st.model_file} · бэкенд: ${st.backend_kind}${st.gpu_used ? " (GPU)" : " (CPU)"}`
    : "Модель не найдена — положите *.gguf в папку models рядом с Raven.exe";
  if (typeof refreshProfileLine === "function") refreshProfileLine();
  $("settingsOverlay").classList.remove("hidden");
}
$("btnSettings").onclick = openSettings;
$("btnSettingsClose").onclick = () => $("settingsOverlay").classList.add("hidden");
$("stTemp").addEventListener("input", () => {
  $("stTempVal").textContent = (+$("stTemp").value).toFixed(2);
});
$("stRate").addEventListener("input", () => {
  $("stRateVal").textContent = String($("stRate").value);
});
$("btnSaveSettings").onclick = async () => {
  const payload = {
    settings: {
      system_prompt: $("stSystem").value,
      temperature: +$("stTemp").value,
      n_predict: +$("stNPredict").value,
      n_ctx: +$("stCtx").value,
      gpu_mode: $("stGpu").value,
      // у <select> нет свойства .checked — брали .checked, получали undefined,
      // JSON.stringify выбрасывал ключ и настройка никогда не сохранялась
      thinking: (() => {
        const t = $("stThinking").value;
        return t === "auto" ? "auto" : t === "on";
      })(),
      auto_tts: $("stAutoTts").checked,
      sound_ready: $("stSoundReady").checked,
      tts_voice: $("stVoice").value,
      tts_engine: $("stTtsEngine").value,
      tts_rate: +$("stRate").value,
      background: $("stBg").value,
      tray: $("stTray").value === "1",
      agent_tools: $("stAgent").checked,
      hands_enabled: $("stHands").checked,
      agent_roots: $("stRoots").value.trim(),
      briefing_city: $("stBriefingCity").value.trim(),
      watch_paths: $("stWatchPaths").value.trim(),
      machine_care: $("stMachineCare").checked,
      recall_similar: $("stRecall").checked,
      self_reflection: $("stReflect").checked,
      briefing_enabled: $("stBriefingEnabled").checked,
      briefing_time: $("stBriefingTime").value || "09:00",
      day_summary_enabled: $("stDaySummary").checked,
      day_summary_time: $("stDaySummaryTime").value || "21:00",
      stt_engine: $("stSttEngine").value,
      stt_model: $("stSttModel").value,
      auto_memory: $("stAutoMem").checked,
      knowledge_inject: $("stKnowInject").checked,
      router_mode: $("stRouter").value,
      cloud_model: (($("stCloudBase").value || "").trim()
        ? $("stCloudModelCustom").value.trim()
        : $("stCloudModel").value) || "deepseek/deepseek-chat",
      cloud_base_url: $("stCloudBase").value.trim(),
      // это поколение ключей раньше в payload не попадало: UI показывал
      // настройку, а после «Сохранить» она молча откатывалась
      persona: $("stPersona").value,
      language: $("stLang").value,
      wake_filter: !!($("stWake") && $("stWake").checked),
      autostart: $("stAutostart").checked,
      lan_enabled: $("stLanEnabled").checked,
      tg_allowed_users: $("stTgUsers").value.trim(),
      tg_enabled: $("stTgEnabled").checked,
      mcp_servers: $("stMcpServers").value.trim() || "[]",
      backup_enabled: $("stBackupEn").checked,
      backup_days: Math.max(1, +$("stBackupDays").value || 7),
      backup_dir: $("stBackupDir").value.trim(),
      webdav_enabled: $("stWebdavEn").checked,
      webdav_url: $("stWebdavUrl").value.trim(),
      webdav_folder: $("stWebdavFolder").value.trim() || "/Raven-бэкап/",
      webdav_keep: Math.max(1, +$("stWebdavKeep").value || 10),
    },
  };
  const kv = $("stKey").value.trim();
  if (kv) payload.settings.openrouter_key = kv;
  else if ($("stKey").dataset.clear === "1") payload.settings.openrouter_key = "";
  // токен бота приходит с бэкенда замаскированным («••••1234»): пустое поле —
  // стереть, замаскированное — не трогать, иначе сохранение затирало секрет
  const tg = $("stTgToken").value.trim();
  if (tg.includes("••••")) { /* оставляем хранившийся токен */ }
  else payload.settings.tg_token = tg;
  // OAuth-токен WebDAV — тот же контракт секретов, что и у бота
  const wdt = $("stWebdavToken").value.trim();
  if (wdt.includes("••••")) { /* оставляем хранившийся токен */ }
  else payload.settings.webdav_token = wdt;
  const d = await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  state.settings = d.settings;
  setLang(d.settings.language || "ru");
  applyBackground(d.settings.background || "blob");
  $("settingsOverlay").classList.add("hidden");
  pollStatus();
  if (d.lan_applied) {
    showToast(d.settings.lan_enabled
      ? t("st.lan.on", {}, "Доступ с других устройств открыт — ссылка в настройках")
      : t("st.lan.off", {}, "Доступ с других устройств закрыт"), "📶");
  }
  if ($("stTestVoice").checked) {
    speakText("Привет! Я — Ай-Эр, интеллект Raven. Слышно меня хорошо?");
  }
  $("stTestVoice").checked = false;
};
$("btnLanShow").onclick = () => {
  const f = $("stLanKey");
  f.type = f.type === "password" ? "text" : "password";
};
$("btnLanCopy").onclick = async () => {
  pollStatus();
  const urls = (state.status && state.status.lan && state.status.lan.urls) || [];
  if (!urls.length) {
    showToast(t("st.lan.needOn", {}, "Сначала включите доступ и сохраните"), "📶");
    return;
  }
  try {
    await navigator.clipboard.writeText(urls[0]);
    showToast(t("st.lan.copied", {}, "Ссылка скопирована — откройте её на телефоне"), "📶");
  } catch (e) {
    showToast(urls[0], "📶");
  }
};
$("btnLanRegen").onclick = async () => {
  const d = await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ settings: { regenerate_lan_key: true } }),
  });
  $("stLanKey").value = d.settings.lan_key || "";
  pollStatus();
  showToast(t("st.lan.regenDone", {}, "Новый ключ готов — старая ссылка больше не работает"), "📶");
};
$("btnApiShow").onclick = () => {
  const f = $("stApiKey");
  f.type = f.type === "password" ? "text" : "password";
};
$("btnApiRegen").onclick = async () => {
  if (!confirm("Сгенерировать новый ключ? Старые подключения перестанут работать.")) return;
  const d = await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ settings: { regenerate_platform_key: true } }),
  });
  $("stApiKey").value = d.settings.platform_key || "";
  $("stApiKey").type = "text";
  showToast("Новый ключ платформы готов", "⌦");
};
$("btnApiCopy").onclick = () => {
  const curl = 'curl ' + location.origin + '/v1/chat/completions '
    + '-H "Content-Type: application/json" '
    + '-H "Authorization: Bearer ' + $("stApiKey").value + '" '
    + '-d "{\\"model\\":\\"raven-ir\\",\\"messages\\":[{\\"role\\":\\"user\\",\\"content\\":\\"привет\\"}]}"';
  navigator.clipboard.writeText(curl).then(() => showToast("curl скопирован", "⌦"));
};
$("btnDsBuild").onclick = async () => {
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
      el.querySelector(".c").textContent = pr.messages[1]["content"].slice(0, 70);
      el.querySelector(".del").onclick = async () => {
        await api("/api/v14/pairs/" + idx, { method: "DELETE" });
        renderDs();
      };
      box.appendChild(el);
    });
  });
}
/*
 Плагины: что поднялось и что не загрузилось. Без списка правка файла в
 plugins/ выглядит как «ничего не произошло», а сломанный синтаксис — как
 исчезнувший инструмент.
*/
function renderPlugins() {
  api("/api/plugins").then((d) => {
    const bad = Object.keys(d.errors || {}).length;
    $("stPluginsStatus").textContent =
      `инструментов из plugins: ${(d.tools || []).length}` +
      (bad ? ` · с ошибками: ${bad}` : "") + ` · папка: ${d.dir}`;
    const box = $("pluginsList");
    box.innerHTML = "";
    (d.tools || []).forEach((t) => {
      const el = document.createElement("div");
      el.className = "memory-item";
      el.title = t.file;
      const c = document.createElement("div");
      c.className = "c";
      c.textContent = `${t.name} — ${t.permission === "auto"
        ? "без подтверждения" : "с подтверждением"}: ${t.description}`;
      el.appendChild(c);
      box.appendChild(el);
    });
    Object.entries(d.errors || {}).forEach(([f, e]) => {
      const el = document.createElement("div");
      el.className = "memory-item";
      el.style.borderColor = "var(--err)";
      const c = document.createElement("div");
      c.className = "c";
      c.textContent = `${f}: ${e}`;
      el.appendChild(c);
      box.appendChild(el);
    });
  }).catch(() => {
    $("stPluginsStatus").textContent = "список плагинов не загружен";
  });
}

$("btnPluginsRescan").onclick = async () => {
  try {
    await api("/api/plugins", { method: "POST" });
  } catch (e) {
    $("stPluginsStatus").textContent = "не удалось перечитать: " + e.message;
  }
  renderPlugins();
};

const _syncWakeFromSettings = () => {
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

$("stMissionAdd").onclick = async () => {
  const text = ($("stMissionText").value || "").trim();
  const time = $("stMissionTime").value || "09:00";
  const days = ($("stMissionDays").value || "daily").trim() || "daily";
  if (!text) { $("stMissionText").focus(); return; }
  try {
    await api("/api/missions", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, time, days }) });
    $("stMissionText").value = "";
    $("stMissionDays").value = "";
    loadMissionsPanel().catch(() => {});
  } catch (e) {
    showToast("Миссия не добавилась: " + e.message, "🎭");
  }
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
window.__onWakeToggle = (on) => setWakeTray(on);

$("btnRestartBrain").onclick = async () => {
  $("settingsOverlay").classList.add("hidden");
  state.overlayDone = false;
  $("loadingOverlay").classList.remove("hidden");
  await api("/api/restart-brain", { method: "POST" });
};

/* ---------- wake-word из трея ---------- */
/* Восстановление спящего режима и binding кнопки 🌙 живут в voice.js:
   state.wakeAlways и функция toggleWakeAlways определяются там, а voice.js
   грузится позже app.js — иначе ReferenceError убивал весь хвост app.js
   (список диалогов, меню, вложения, диктофон). */

/* ---------- вложения и проект ---------- */
state.attached = [];

function renderAttachChips() {
  const box = $("attachChips");
  if (!state.attached.length) { box.classList.add("hidden"); box.innerHTML = ""; return; }
  box.classList.remove("hidden");
  box.innerHTML = "";
  for (const a of state.attached) {
    const chip = document.createElement("span");
    chip.className = "attach-chip";
    chip.appendChild(document.createTextNode("📄 "));
    const nm = document.createElement("span");
    nm.textContent = a.name;
    chip.appendChild(nm);
    const del = document.createElement("b");
    del.textContent = "✕";
    del.title = "Убрать вложение";
    del.onclick = () => {
      state.attached = state.attached.filter((x) => x.path !== a.path);
      renderAttachChips();
    };
    chip.appendChild(del);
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

/* ---------- 🧰 меню инструментов композера ---------- */
function closeToolsMenu() {
  const m = $("toolsMenu");
  if (m) m.classList.add("hidden");
}
function openToolsMenu(anchor) {
  const m = $("toolsMenu");
  m.innerHTML = "";
  const mk = (label, fn, cur) => {
    const b = document.createElement("button");
    b.textContent = label;
    if (cur) b.className = "mm-item cur";
    b.onclick = () => { closeToolsMenu(); fn(); };
    m.appendChild(b);
  };
  const rm = state.settings && state.settings.router_mode || "local";
  const t1 = document.createElement("p");
  t1.className = "mm-title";
  t1.textContent = "Мозг";
  m.appendChild(t1);
  mk("🖥 Локальная — авто", async () => {
    state.settings.router_mode = "local";
    try {
      await api("/api/settings", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: { router_mode: "local" } }) });
      showToast("Мозг: локальная — авто", "🖥");
    } catch (err) { showToast("🖥 " + err.message, "⚠"); }
  }, rm === "local");
  mk("☁ Облачная — авто (недоступна → локальный)",
     async () => {
    state.settings.router_mode = "cloud";
    try {
      await api("/api/settings", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings: { router_mode: "cloud" } }) });
      showToast("Мозг: облачная — авто (фолбэк на локальную)", "☁");
    } catch (err) { showToast("☁ " + err.message, "⚠"); }
  }, rm === "cloud");
  const t2 = document.createElement("p");
  t2.className = "mm-title";
  t2.textContent = "Инструменты";
  m.appendChild(t2);
  mk("📎 Прикрепить файл", () => $("btnAttach").click());
  mk("⏺ Диктофон — заметка в память", () => $("btnMemo").click());
  mk("🎤 Голосовой ввод", () => $("btnMic").click());
  mk("📐 Шаблоны промптов", () => $("btnTpl").click());
  mk($("btnThink").title, () => $("btnThink").click());
  m.classList.remove("hidden");
  const r = anchor.getBoundingClientRect();
  m.style.left = Math.max(8, r.left - 4) + "px";
  m.style.top = "";
  m.style.bottom = (window.innerHeight - r.top + 8) + "px";
}
$("btnTools").onclick = (e) => {
  e.stopPropagation();
  const m = $("toolsMenu");
  if (m.classList.contains("hidden")) openToolsMenu(e.currentTarget);
  else closeToolsMenu();
};
document.addEventListener("click", (e) => {
  if (!e.target.closest("#toolsMenu") && !e.target.closest("#btnTools"))
    closeToolsMenu();
});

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

$("btnProject").onclick = () => openWsPicker();

/* ---------- thinking-чип: цикл «как в настройках → вкл → выкл» ---------- */
function thinkTitle() {
  return state.thinkOverride === true
    ? t("tt.think.on", {}, "Режим размышления: ВКЛ для следующего сообщения")
    : state.thinkOverride === false
      ? t("tt.think.off", {}, "Режим размышления: ВЫКЛ для следующего сообщения")
      : t("tt.think", {}, "Режим размышления: как в настройках");
}
$("btnThink").onclick = () => {
  state.thinkOverride = state.thinkOverride === null ? true
    : state.thinkOverride === true ? false : null;
  const b = $("btnThink");
  b.classList.toggle("on", state.thinkOverride === true);
  b.classList.toggle("off", state.thinkOverride === false);
  b.title = thinkTitle();
};

/* ---------- палитра команд (Ctrl+K): чаты, проекты, действия ---------- */
let palItems = [];
let palIdx = 0;

function openPalette() {
  $("paletteOverlay").classList.remove("hidden");
  $("paletteInput").value = "";
  renderPalette("");
  $("paletteInput").focus();
}

function renderPalette(q) {
  q = q.trim().toLowerCase();
  const items = [];
  for (const c of state.conversations) {
    if (!q || c.title.toLowerCase().includes(q)) {
      items.push({ icon: isPinned(c.id) ? "📌" : "💬", label: c.title,
        hint: t("pal.chat", {}, "чат"),
        fn: () => selectConversation(c.id) });
    }
  }
  const roots = String((state.settings && state.settings.agent_roots) || "")
    .split(";").map((s) => s.trim()).filter(Boolean);
  for (const f of roots) {
    if (!q || f.toLowerCase().includes(q) ||
        projName(f).toLowerCase().includes(q)) {
      items.push({ icon: "📁", label: projName(f), hint: f,
        fn: async () => {
          try {
            await api("/api/project", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ path: f }),
            });
            state.settings.project_dir = f;
          } catch (err) { /* чат всё равно откроется в проекте */ }
          createConversationIn(f);
        } });
    }
  }
  const cmds = [
    ["＋ " + t("pal.newChat", {}, "Новый диалог"), () => newConversation()],
    ["📂 " + t("pal.openFolder", {}, "Открыть папку (рабочее пространство)"),
     () => openWsPicker()],
    ["🧠 " + t("tt.memory", {}, "Долговременная память"),
     () => $("btnMemory").click()],
    ["▤ " + t("tt.knowledge", {}, "База знаний"),
     () => $("btnKnowledge").click()],
    ["⏰ " + t("tt.todo", {}, "Дела и напоминания"),
     () => $("btnTodo").click()],
    ["⚙ " + t("tt.settings", {}, "Настройки"), () => $("btnSettings").click()],
    ["☀ " + t("menu.briefing", {}, "Утренний брифинг"),
     () => $("miBriefing").click()],
    ["🕶 " + t("tt.private", {}, "Приватный режим"),
     () => $("btnPrivate").click()],
    ["⌨ " + t("menu.hotkeys", {}, "Горячие клавиши"),
     () => $("hotkeysOverlay").classList.remove("hidden")],
  ];
  for (const [label, fn] of cmds) {
    if (!q || label.toLowerCase().includes(q)) {
      items.push({ icon: "⚡", label, hint: t("pal.action", {}, "действие"),
        fn });
    }
  }
  palItems = items.slice(0, 40);
  palIdx = 0;
  const list = $("paletteList");
  list.innerHTML = "";
  if (!palItems.length) {
    const p = document.createElement("p");
    p.className = "pal-empty";
    p.textContent = t("pal.empty", {}, "Ничего не найдено");
    list.appendChild(p);
    return;
  }
  palItems.forEach((it, i) => {
    const el = document.createElement("button");
    el.className = "pal-item" + (i === palIdx ? " sel" : "");
    el.innerHTML = '<span class="ic"></span><span class="lb"></span>' +
      '<span class="hint"></span>';
    el.querySelector(".ic").textContent = it.icon;
    el.querySelector(".lb").textContent = it.label;
    el.querySelector(".hint").textContent = it.hint;
    el.onclick = () => { $("paletteOverlay").classList.add("hidden"); it.fn(); };
    list.appendChild(el);
  });
}

function palMove(d) {
  if (!palItems.length) return;
  palIdx = (palIdx + d + palItems.length) % palItems.length;
  const rows = $("paletteList").querySelectorAll(".pal-item");
  rows.forEach((el, i) => el.classList.toggle("sel", i === palIdx));
  if (rows[palIdx]) rows[palIdx].scrollIntoView({ block: "nearest" });
}

$("paletteInput").addEventListener("input", () =>
  renderPalette($("paletteInput").value));
$("paletteInput").addEventListener("keydown", (e) => {
  e.stopPropagation();
  if (e.key === "ArrowDown") { e.preventDefault(); palMove(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); palMove(-1); }
  else if (e.key === "Enter") {
    e.preventDefault();
    if (palItems[palIdx]) {
      $("paletteOverlay").classList.add("hidden");
      palItems[palIdx].fn();
    }
  } else if (e.key === "Escape") {
    $("paletteOverlay").classList.add("hidden");
  }
});
$("paletteOverlay").addEventListener("click", (e) => {
  if (e.target === $("paletteOverlay")) {
    $("paletteOverlay").classList.add("hidden");
  }
});
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    openPalette();
  } else if (e.key === "F1") {
    e.preventDefault();
    $("hotkeysOverlay").classList.remove("hidden");
  }
});
$("miHotkeys").onclick = () => {
  $("menu").classList.add("hidden");
  $("hotkeysOverlay").classList.remove("hidden");
};
$("btnHotkeysClose").onclick = () =>
  $("hotkeysOverlay").classList.add("hidden");

/* Ctrl+колесо — масштаб интерфейса (как в браузере, но наш zoom) */
document.addEventListener("wheel", (e) => {
  if (!(e.ctrlKey || e.metaKey)) return;
  e.preventDefault();
  const cur = parseFloat(localStorage.getItem("ravenZoom") || "1") || 1;
  const next = Math.min(1.5, Math.max(0.8,
    Math.round((cur + (e.deltaY < 0 ? 0.1 : -0.1)) * 10) / 10));
  localStorage.setItem("ravenZoom", String(next));
  applyZoom();
}, { passive: false });
$("miPalette").onclick = () => {
  $("menu").classList.add("hidden");
  openPalette();
};

/* ---------- тема и масштаб (localStorage, применяются сразу) ---------- */function applyTheme() {
  const t = localStorage.getItem("ravenTheme") || "dark";
  document.documentElement.classList.toggle("light", t === "light");
}
function applyZoom() {
  const z = parseFloat(localStorage.getItem("ravenZoom") || "1") || 1;
  document.body.style.zoom = String(z);
  const s = $("stZoom");
  if (s && [...s.options].some((o) => o.value === String(z))) s.value = String(z);
}
applyTheme();
applyZoom();
$("stTheme").onchange = () => {
  localStorage.setItem("ravenTheme", $("stTheme").value);
  applyTheme();
};
$("stZoom").onchange = () => {
  localStorage.setItem("ravenZoom", $("stZoom").value);
  applyZoom();
};
$("stKeepThoughts").onchange = () => {
  localStorage.setItem("ravenKeepThoughts",
                       $("stKeepThoughts").checked ? "1" : "0");
};
$("btnDbCheck").onclick = async () => {
  const st = $("stDataStatus");
  st.textContent = "Проверяю базу…";
  try {
    const r = await api("/api/db_check");
    st.textContent = r.integrity === "ok"
      ? "База цела: " + r.conversations + " диалогов, " + r.messages
        + " сообщений, FTS " + (r.fts_ok ? "синхронен" : "РАССИНХРОНЕН")
      : "ПРОБЛЕМА: " + r.integrity;
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};
$("btnSkillsImport").onclick = async () => {
  const st = $("stDataStatus");
  st.textContent = "Выбери папку с плагинами…";
  let path = "";
  try {
    if (window.pywebview && window.pywebview.api &&
        window.pywebview.api.pick_folder) {
      path = await window.pywebview.api.pick_folder() || "";
    } else {
      const r = await api("/api/pick-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      path = (r && r.path) || "";
    }
  } catch (err) { /* отмена */ }
  if (!path) { st.textContent = "Папка не выбрана"; return; }
  try {
    const r = await api("/api/skills/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    st.textContent = "Скиллов импортировано: " + r.added
      + (r.skipped ? " (дубликатов: " + r.skipped + ")" : "");
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};
$("stModel").onchange = async () => {
  const name = $("stModel").value;
  if (!name) return;
  $("stModelHint").textContent = "Сохраняю и перезапускаю мозг на " + name + "…";
  try {
    await api("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ settings: { model_path: name } }),
    });
    await api("/api/restart-brain", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    $("stModelHint").textContent = "Мозг перезапускается на " + name +
      " (1-2 минуты, следи за статусом в шапке)";
  } catch (err) {
    $("stModelHint").textContent = "Ошибка: " + err.message;
  }
};
$("btnWebdavTest").onclick = async () => {
  const st = $("stWebdavStatus");
  st.textContent = "Соединяюсь с облаком…";
  try {
    const r = await api("/api/webdav/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    st.textContent = r.ok
      ? `Связь есть: папка готова, ZIP'ов в ней ${r.zips}`
      : "Не связался: " + (r.error || "неизвестная ошибка");
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};
$("btnWebdavNow").onclick = async () => {
  const st = $("stWebdavStatus");
  st.textContent = "Собираю ZIP и выгружаю… (может занять минуту)";
  try {
    const r = await api("/api/webdav/backup_now", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (r.ok) {
      st.textContent = "Выгружено: " + r.name
        + (r.removed ? ` (убрано старых: ${r.removed})` : "");
      showToast("Облачный бэкап: " + r.name, "☁️");
    } else {
      st.textContent = "Не выгрузилось: " + (r.error || "неизвестная ошибка");
    }
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};
$("stKeepThoughts").onchange = () => {
  localStorage.setItem("ravenKeepThoughts",
                       $("stKeepThoughts").checked ? "1" : "0");
};
$("btnDbCheck").onclick = async () => {
  const st = $("stDataStatus");
  st.textContent = "Проверяю базу…";
  try {
    const r = await api("/api/db_check");
    st.textContent = r.integrity === "ok"
      ? "База цела: " + r.conversations + " диалогов, " + r.messages
        + " сообщений, FTS " + (r.fts_ok ? "синхронен" : "РАССИНХРОНЕН")
      : "ПРОБЛЕМА: " + r.integrity;
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};
$("btnSkillsImport").onclick = async () => {
  const st = $("stDataStatus");
  st.textContent = "Выбери папку с плагинами…";
  let path = "";
  try {
    if (window.pywebview && window.pywebview.api &&
        window.pywebview.api.pick_folder) {
      path = await window.pywebview.api.pick_folder() || "";
    } else {
      const r = await api("/api/pick-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      path = (r && r.path) || "";
    }
  } catch (err) { /* отмена */ }
  if (!path) { st.textContent = "Папка не выбрана"; return; }
  try {
    const r = await api("/api/skills/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    st.textContent = "Скиллов импортировано: " + r.added
      + (r.skipped ? " (дубликатов: " + r.skipped + ")" : "");
  } catch (err) { st.textContent = "Ошибка: " + err.message; }
};

/* ---------- 3D-граф памяти ---------- */
let graphState = null;  // {scene, camera, renderer, nodes, running}

const GRAPH_KIND_COLORS = {
  fact: 0x4da3ff, preference: 0xffb347, project: 0x7cffb2,
  note: 0xd9a7ff, lesson: 0xff6b6b,
};

function graphOverlay(show) {
  $("graphOverlay").classList.toggle("hidden", !show);
}

$("btnMemoryGraph").onclick = async () => {
  try {
    const g = await api("/api/memory_graph");
    graphOverlay(true);
    $("graphStats").textContent = "гружу three.js…";
    await ensureThree();  // 0.7 МБ — только тем, кто открыл граф
    initMemoryGraph(g);
  } catch (e) {
    graphOverlay(false);
    $("composerMeta").textContent = "Граф: " + e.message;
  }
};
$("btnGraphClose").onclick = () => {
  graphOverlay(false);
  closeMemoryGraph();
};

function closeMemoryGraph() {
  if (!graphState) return;
  graphState.running = false;
  try { graphState.controls && graphState.controls.dispose(); } catch (e) {}
  try { graphState.renderer && graphState.renderer.dispose(); } catch (e) {}
  try { graphState.ac && graphState.ac.abort(); } catch (e) {}
  graphState = null;
}

$("btnMemoryConsolidate").onclick = async () => {
  $("btnMemoryConsolidate").textContent = "🧹 …";
  try {
    const prev = await api("/api/memory_consolidate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preview: true }),
    });
    const pairs = prev.pairs || [];
    if (!pairs.length) {
      showToast("Почти-дублей не найдено", "🧹");
      return;
    }
    const list = pairs.slice(0, 6).map(
      (p) => `• «${p.keep.slice(0, 40)}» ← «${p.drop.slice(0, 40)}»`).join("\n");
    if (!confirm(`Найдено почти-дублей: ${pairs.length}. Слить, оставив "
      + "самые полные формулировки?\n\n` + list)) return;
    const res = await api("/api/memory_consolidate", { method: "POST" });
    showToast("Слито почти-дублей: " + (res.merged || 0), "🧹");
    loadMemories();
  } catch (e) { showToast("Консолидация: " + e.message, "⚠"); }
  $("btnMemoryConsolidate").textContent = "🧹";
};

function initMemoryGraph(g) {
  if (typeof THREE === "undefined") {
    $("graphStats").textContent = "three.js не загружен";
    return;
  }
  closeMemoryGraph();  // прошлое открытие: останавливаем RAF и освобождаем контекст
  const ac = new AbortController();  // все слушатели снимаются одним abort()
  const canvas = $("graphCanvas");
  const renderer = new THREE.WebGLRenderer(
    { canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(60, 1, 0.1, 3000);
  camera.position.set(0, 0, 420);

  const controls = new THREE.OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;

  const nodes = g.nodes.map((n) => ({
    id: n.id, label: n.label, kind: n.kind || "fact",
    pos: new THREE.Vector3(
      (Math.random() - 0.5) * 700,
      (Math.random() - 0.5) * 500,
      (Math.random() - 0.5) * 500),
    mesh: null,
  }));
  const byId = {}; nodes.forEach((n) => { byId[n.id] = n; });
  const links = g.links.filter((l) => byId[l.source] && byId[l.target])
    .map((l) => ({ s: byId[l.source], t: byId[l.target], w: l.w }));

  const sphereGeo = new THREE.SphereGeometry(9, 14, 12);
  const nodeMeshes = nodes.map((n) => {
    const mesh = new THREE.Mesh(sphereGeo, new THREE.MeshBasicMaterial({
      color: GRAPH_KIND_COLORS[n.kind] || 0x9aa0b5 }));
    mesh.position.copy(n.pos);
    mesh.scale.setScalar(0.8 + Math.min(1.2, (n.label || "").length / 90));
    mesh.userData.node = n;
    scene.add(mesh);
    n.mesh = mesh;
    return mesh;
  });

  const lineGeo = new THREE.BufferGeometry();
  const linePos = new Float32Array(links.length * 6);
  lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
  const lines = new THREE.LineSegments(lineGeo,
    new THREE.LineBasicMaterial({ color: 0x2f3b52, transparent: true,
                                  opacity: 0.85 }));
  scene.add(lines);

  // подписи узлов — спрайты с текстом
  const labelSprites = [];
  const canvas2d = document.createElement("canvas");
  canvas2d.width = 512; canvas2d.height = 96;
  const ctx2d = canvas2d.getContext("2d");
  for (const n of nodes) {
    ctx2d.clearRect(0, 0, 512, 96);
    ctx2d.font = "600 34px system-ui";
    ctx2d.fillStyle = "rgba(230,230,240,0.92)";
    ctx2d.textAlign = "center";
    ctx2d.fillText(n.label.slice(0, 34), 256, 60);
    const tex = new THREE.CanvasTexture(canvas2d);
    const sp = new THREE.Sprite(new THREE.SpriteMaterial(
      { map: tex, transparent: true, depthTest: false, opacity: 0.85 }));
    sp.scale.set(150, 28, 1);
    n.sprite = sp;
    scene.add(sp);
    labelSprites.push(sp);
  }

  $("graphStats").textContent =
    `узлов ${nodes.length} · связей ${links.length}`;

  // клик по узлу → карточка воспоминания
  const ray = new THREE.Raycaster();
  const mouse = new THREE.Vector2();
  let picked = null;
  function showNodeCard(n) {
    picked = n;
    const card = $("graphNodeCard");
    card.classList.remove("hidden");
    // n.label — содержимое памяти (текст владельца + авто-извлечение LLM):
    // только DOM-апи, никаких интерполяций в innerHTML
    card.innerHTML = "";
    const kind = document.createElement("div");
    kind.className = "nc-kind";
    kind.textContent = `${n.kind} · ${new Date(n.ts * 1000).toLocaleString("ru-RU")}`;
    const txt = document.createElement("div");
    txt.className = "nc-text";
    txt.textContent = n.label;
    const btns = document.createElement("div");
    btns.className = "nc-btns";
    const mkBtn = (id, label) => {
      const el2 = document.createElement("button");
      el2.id = id; el2.textContent = label;
      btns.appendChild(el2);
      return el2;
    };
    mkBtn("ncCopy", "Копировать").onclick = () => navigator.clipboard.writeText(n.label);
    mkBtn("ncOpen", "В панели памяти").onclick = () => { $("btnMemory").click(); };
    mkBtn("ncDel", "Удалить").classList.add("danger");
    $("ncDel").onclick = async () => {
      if (!confirm("Удалить это воспоминание?")) return;
      try {
        await api("/api/memories/" + n.id, { method: "DELETE" });
        card.classList.add("hidden");
        scene.remove(n.mesh);
        scene.remove(n.sprite);
        n.mesh.visible = false;
        n.sprite.visible = false;
        showToast("Воспоминание удалено", "🕸");
        loadMemories();
      } catch (e) { showToast("Не удалось удалить: " + e.message, "⚠"); }
    };
    card.appendChild(kind); card.appendChild(txt); card.appendChild(btns);
  }
  canvas.addEventListener("click", (e) => {
    if (!graphState) return;
    const rect = canvas.getBoundingClientRect();
    mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
    ray.setFromCamera(mouse, camera);
    const hit = ray.intersectObjects(
      nodes.filter((n) => n.mesh.visible).map((n) => n.mesh));
    if (hit.length) showNodeCard(hit[0].object.userData.node);
    else $("graphNodeCard").classList.add("hidden");
  }, { signal: ac.signal });

  // фильтр по типам: чекбоксы скрывают узлы и их подписи
  function applyKindFilter() {
    const off = new Set(
      [...document.querySelectorAll("#graphOverlay .graph-filter input")]
        .filter((c) => !c.checked).map((c) => c.dataset.kind));
    for (const n of nodes) {
      const vis = !off.has(n.kind);
      if (n.mesh) n.mesh.visible = vis;
      if (n.sprite) n.sprite.visible = vis;
      n.hidden = !vis;
    }
  }
  document.querySelectorAll("#graphOverlay .graph-filter input")
    .forEach((c) => { c.addEventListener("change", applyKindFilter,
                                        { signal: ac.signal }); });
  applyKindFilter();

  graphState = { scene, camera, renderer, nodes, links, running: true,
                 controls, linePos, lineGeo, sprites: labelSprites, ac };

  // 3D force-simulation: отталкивание + пружины связей + притяжение к центру
  function simulate() {
    const N = nodes;
    for (let i = 0; i < N.length; i++) {
      const a = N[i];
      for (let j = i + 1; j < N.length; j++) {
        const b = N[j];
        const d = new THREE.Vector3().subVectors(b.pos, a.pos);
        const dist = Math.max(d.length(), 1);
        const f = (22000) / (dist * dist);
        d.normalize().multiplyScalar(Math.min(f, 4));
        a.pos.sub(d.clone().multiplyScalar(0.5));
        b.pos.add(d.multiplyScalar(0.5));
      }
      a.pos.multiplyScalar(0.995);  // к центру
    }
    for (const l of links) {
      const d = new THREE.Vector3().subVectors(l.t.pos, l.s.pos);
      const dist = Math.max(d.length(), 1);
      const f = (dist - 180) * 0.02;
      d.normalize().multiplyScalar(f);
      l.s.pos.add(d.clone().multiplyScalar(0.5));
      l.t.pos.sub(d.multiplyScalar(0.5));
    }
  }

  function frame() {
    if (!graphState || graphState.running === false) return;
    simulate();
    for (const n of nodes) {
      n.mesh.position.copy(n.pos);
      n.sprite.position.copy(n.pos).add(new THREE.Vector3(0, 16, 0));
    }
    const arr = graphState.linePos;
    const visLinks = links.filter((l) => l.s.mesh && l.t.mesh &&
      l.s.mesh.visible !== false && l.t.mesh.visible !== false);
    visLinks.forEach((l, i) => {
      arr[i * 6] = l.s.pos.x; arr[i * 6 + 1] = l.s.pos.y;
      arr[i * 6 + 2] = l.s.pos.z;
      arr[i * 6 + 3] = l.t.pos.x; arr[i * 6 + 4] = l.t.pos.y;
      arr[i * 6 + 5] = l.t.pos.z;
    });
    graphState.lineGeo.setDrawRange(0, visLinks.length * 2);
    graphState.lineGeo.attributes.position.needsUpdate = true;
    controls.update();
    renderer.render(scene, camera);
    requestAnimationFrame(frame);
  }
  function resize() {
    if (!graphState) return;
    const w = canvas.clientWidth || innerWidth;
    const h = canvas.clientHeight || innerHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  resize();
  window.addEventListener("resize", resize, { signal: ac.signal });
  frame();
}

/* ---------- диктофон ---------- */
state.memoBusy = false;
state.memoRecording = false;
$("btnMemo").onclick = async () => {
  if (state.memoRecording || state.memoBusy) return;
  state.memoRecording = true;
  $("btnMemo").textContent = "■";
  $("btnMemo").classList.add("rec");
  try {
    if (!state.currentId) await newConversation();
    const d = await recordUtterance({
      manual: true,
      endpoint: "/api/voice_memo",
      headers: { "X-Cid": state.currentId },
      maxMs: 300000,
    });
    if (d.error) showToast(d.error, "⚠");
    else if (!d.summary && !d.text) showToast("Слишком короткая запись", "📝");
    else {
      appendMessage({ role: "assistant", content: "📝 " + (d.summary || d.text) }, false);
      showToast("Заметка сохранена в память", "📝");
      scrollBottom(true);
    }
  } catch (e) {
    showToast("Диктофон: " + e.message, "⚠");
  }
  state.memoRecording = false;
  $("btnMemo").textContent = "⏺";
  $("btnMemo").classList.remove("rec");
};

/* ---------- меню / экспорт ---------- */
$("btnMenu").onclick = (e) => {
  e.stopPropagation();
  $("menu").classList.toggle("hidden");
};
document.addEventListener("click", () => {
  $("menu").classList.add("hidden");
  closeCtxMenu();
});
// Escape закрывает верхний открытый оверлей/панель
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const stack = ["paletteOverlay", "hotkeysOverlay", "settingsOverlay",
                 "wsPickerOverlay", "graphOverlay", "captureOverlay",
                 "aboutOverlay", "menu"];
  for (const id of stack) {
    const el = $(id);
    if (el && !el.classList.contains("hidden")) {
      if (id === "graphOverlay") closeMemoryGraph();
      else el.classList.add("hidden");
      return;
    }
  }
  // меню — следующие кандидаты; закрыли одно — на этом стоп
  if (closeCtxMenu() || closeMsgMenu()) return;
  ["memoryPanel", "knowledgePanel", "nestPanel", "todoPanel"]
    .forEach((id) => $(id).classList.add("hidden"));
  // Esc при активной генерации и без открытого — стоп, как в ChatGPT
  if (state.generating) {
    api("/api/stop", { method: "POST" }).catch(() => {});
  }
});
// хоткеи: Ctrl+N — новый диалог, Ctrl+F — поиск, Ctrl+K — палитра
document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey)) return;
  const k = e.key.toLowerCase();
  if (k === "k") { e.preventDefault(); openPalette(); }
  else if (k === "n") {
    e.preventDefault();
    if (!state.generating) newConversation();
  } else if (k === "f") {
    e.preventDefault();
    $("search").focus();
    $("search").select();
  }
});
$("miOpenBrowser").onclick = () => window.open(location.href, "_blank");
$("miExportMd").onclick = () => exportConv("md");
$("miExportJson").onclick = () => exportConv("json");
$("miExportHtml").onclick = () => exportConv("html");
$("miBriefing").onclick = async () => {
  $("menu").classList.add("hidden");
  try {
    if (!state.currentId) await newConversation();
    $("composerMeta").textContent = "Собираю брифинг…";
    const d = await api("/api/briefing", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cid: state.currentId }),
    });
    $("composerMeta").textContent = "";
    appendMessage({ role: "assistant", content: d.text }, false);
    scrollBottom(true);
  } catch (e) {
    $("composerMeta").textContent = "Брифинг: " + e.message;
  }
};
$("miPerspectives").onclick = async () => {
  const v = $("input").value.trim();
  if (!v) { $("composerMeta").textContent = "Напишите вопрос — соберу три точки зрения"; return; }
  $("input").value = ""; clearDraft(); autosize();
  $("menu").classList.add("hidden");
  $("composerMeta").textContent = "Собираю три точки зрения…";
  topAvatar.setState("thinking");
  try {
    const d = await api("/api/perspectives", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: v }),
    });
    topAvatar.setState("idle");
    appendMessage({ role: "user", content: v }, false);
    appendMessage({ role: "assistant", content: d.text }, false);
    scrollBottom(true);
    $("composerMeta").textContent = "";
  } catch (e) {
    topAvatar.setState("idle");
    $("composerMeta").textContent = "Три точки зрения: " + e.message;
  }
};

/* Помодоро: таймер в строке состояния, сигнал тостом и голосом.
   Чисто клиентский цикл работа 25 / перерыв 5. */
let pomo = null;
$("miPomodoro").onclick = () => {
  $("menu").classList.add("hidden");
  if (pomo) {
    clearInterval(pomo.timer);
    pomo = null;
    $("miPomodoro").textContent = t("menu.pomodoro", {}, "🍅 Помодоро");
    $("composerMeta").textContent = "Помодоро остановлен";
    return;
  }
  const WORK = 25 * 60, BREAK = 5 * 60;
  pomo = { phase: "work", left: WORK, cycle: 1, timer: 0 };
  $("miPomodoro").textContent = t("menu.pomodoroStop", {}, "■ Остановить помодоро");
  const tick = () => {
    if (!pomo) return;
    pomo.left -= 1;
    const mm = Math.max(0, Math.floor(pomo.left / 60));
    const ss = String(Math.max(0, pomo.left % 60)).padStart(2, "0");
    $("composerMeta").textContent =
      `🍅 ${pomo.phase === "work" ? t("pomo.work", {}, "работа") : t("pomo.break", {}, "перерыв")} ` +
      `${mm}:${ss} · ${t("pomo.cycle", {}, "цикл")} ${pomo.cycle}`;
    if (pomo.left > 0) return;
    const wasWork = pomo.phase === "work";
    pomo.phase = wasWork ? "break" : "work";
    pomo.left = wasWork ? BREAK : WORK;
    if (wasWork) {
      pomo.cycle += 1;
      showToast(t("pomo.doneWork", {}, "25 минут работы — перерыв 5 минут"), "🍅");
      speakText(t("pomo.sayBreak", {}, "Перерыв пять минут."));
    } else {
      showToast(t("pomo.doneBreak", {}, "Перерыв закончен — за работу"), "🍅");
      speakText(t("pomo.sayWork", {}, "За работу."));
    }
  };
  pomo.timer = setInterval(tick, 1000);
  tick();
};

/* Режим презентации: сайдбар скрыт, шрифт крупнее — показать Raven с экрана */
function applyPresent(on) {
  document.body.classList.toggle("present", on);
  $("miPresent").textContent = on
    ? t("menu.presentOff", {}, "⛶ Выйти из режима презентации")
    : t("menu.present", {}, "⛶ Режим презентации");
}
$("miPresent").onclick = () => {
  const on = !document.body.classList.contains("present");
  localStorage.setItem("ravenPresent", on ? "1" : "0");
  applyPresent(on);
};
applyPresent(localStorage.getItem("ravenPresent") === "1");

$("miAb").onclick = async () => {
  const v = $("input").value.trim();
  if (!v) { $("composerMeta").textContent = "Напишите вопрос — сравню ответы"; return; }
  $("input").value = ""; clearDraft(); autosize();
  $("composerMeta").textContent = "A/B: опрашиваю обе модели…";
  try {
    const d = await api("/api/ab", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: v }),
    });
    if (!state.currentId) await newConversation();
    appendMessage({ role: "assistant",
      content: "**I.R. (локально):**\n\n" + d.local }, false);
    if (d.cloud) appendMessage({ role: "assistant",
      content: `**☁ ${d.cloud_model}:**\n\n` + d.cloud }, false);
    scrollBottom(true);
  } catch (e) {
    $("composerMeta").textContent = "A/B: " + e.message;
  }
};
$("miBackup").onclick = () => {
  const a = document.createElement("a");
  a.href = withKey("/api/backup");
  a.click();
};

/*
 Восстановление из бэкапа — парная кнопка к «Бэкап всего». Без неё бэкап это
 просто архив, который нечем открыть: перенести Raven на другую машину
 было нельзя. Замена необратима, поэтому кнопка сначала вооружается и ждёт
 второго нажатия (prompt() в окне pywebview ведёт себя по-разному, полагаться
 на него нельзя), а backend перед применением кладёт снимок в
 data/pre_restore_<метка>.
*/
let restoreArmed = 0;
$("miRestore").onclick = () => {
  const btn = $("miRestore");
  if (Date.now() - restoreArmed > 20000) {
    restoreArmed = Date.now();
    btn.textContent = "⭱ Точно развернуть? Нажмите ещё раз";
    setTimeout(() => {
      if (Date.now() - restoreArmed >= 19000) {
        btn.textContent = "⭱ Развернуть из бэкапа…";
      }
    }, 20000);
    return;
  }
  restoreArmed = 0;
  btn.textContent = "⭱ Развернуть из бэкапа…";
  $("restoreFile").click();
};

$("restoreFile").onchange = async () => {
  const f = $("restoreFile").files[0];
  $("restoreFile").value = "";
  $("menu").classList.add("hidden");
  if (!f) return;
  $("composerMeta").textContent = `Разворачиваю ${f.name}…`;
  try {
    const d = await api("/api/restore", {
      method: "POST",
      headers: { "X-Confirm": "restore" },
      body: f,
    });
    const c = d.counts || {};
    $("composerMeta").textContent =
      `Развернуто: диалогов ${c.conversations || 0}, сообщений ${c.messages || 0},`
      + ` памяти ${c.memories || 0}, артефактов ${d.artifacts_restored || 0}`;
    showToast(`Откат в ${d.safety_dir}`, "⭱ Готово");
    state.currentId = null;
    await loadConversations();
    loadMemories();
  } catch (e) {
    $("composerMeta").textContent = "Восстановление не удалось: " + e.message;
    showToast(e.message, "⚠ Бэкап не развернут");
  }
};
function exportConv(fmt) {
  if (!state.currentId) {
    $("composerMeta").textContent = "Нет открытого диалога для экспорта";
    return;
  }
  const a = document.createElement("a");
  a.href = withKey(`/api/export/${state.currentId}?fmt=${fmt}`);
  a.click();
}
$("miAbout").onclick = async () => {
  const s = state.status || (await pollStatus());
  const box = $("aboutText");
  box.innerHTML = "";
  const line = (parts) => {
    const p = document.createElement("p");
    for (const [text, isHtml] of parts) {
      if (isHtml) p.insertAdjacentHTML("beforeend", text);
      else p.appendChild(document.createTextNode(text));
    }
    box.appendChild(p);
  };
  line([["Личный ИИ-ассистент ", false], ["<b>Raven</b>", true],
        [` v${s ? s.version : "?"}`, false]]);
  const brain = document.createElement("p");
  brain.appendChild(document.createTextNode("Мозг — "));
  brain.insertAdjacentHTML("beforeend", "<b>I.R.</b>");
  brain.appendChild(document.createTextNode(
    ": локальная модель " + (s && s.model_file ? s.model_file : "не найдена")));
  box.appendChild(brain);
  line([[`Инференс: llama.cpp · ${s ? s.backend_kind.toUpperCase() : "?"}` +
        `${s && s.gpu_used ? " (видеокарта)" : " (процессор)"}`, false]]);
  line([["Артефакты, голос, память — всё на вашем компьютере, без облака.", false]]);
  $("aboutOverlay").classList.remove("hidden");
};
$("btnAboutClose").onclick = () => $("aboutOverlay").classList.add("hidden");
$("miExit").onclick = async () => {
  try { await api("/api/shutdown", { method: "POST" }); } catch (e) {}
  window.close();
};
$("btnRetry").onclick = async () => {
  $("errorOverlay").classList.add("hidden");
  state.overlayDone = false;
  $("loadingOverlay").classList.remove("hidden");
  await api("/api/restart-brain", { method: "POST" });
};

/* ---------- импорт переписок ---------- */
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

/* ---------- выделение → объясни/переведи ---------- */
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
  const chatBox = $("chat").contains(e.target);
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
    explain: "Объясни простыми словами:\n\n«" + text + "»",
    en: "Переведи на английский:\n\n«" + text + "»",
    ru: "Переведи на русский:\n\n«" + text + "»",
  };
  send(prompts[a]);
});

/* ---------- старт ---------- */
(async () => {
  try { state.settings = (await api("/api/settings")).settings; } catch (e) {}
  applyBackground((state.settings || {}).background || "blob");
})();
loadConversations();  // pollStatus уже запущен в блоке интервалов выше
showWelcome();
