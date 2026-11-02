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
};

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
  }
}

function enhanceCode(scope) {
  scope.querySelectorAll("pre code").forEach((block) => {
    if (!block.dataset.hl) {
      try { hljs.highlightElement(block); } catch (e) {}
      block.dataset.hl = "1";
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
  return (raw || "").replace(
    /^(YOUTUBE|IMAGE|URL):\s*(\S+)(?:\s+(.*))?\s*$/gm,
    (_m, kind, arg, title) => `⟦rich:${kind}|${arg}|${(title || "").replace(/\|/g, "/")}⟧`,
  );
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
        img.src = arg; img.alt = title || "изображение"; img.loading = "lazy";
        d.appendChild(img);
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
function startParticles() {
  const cv = $("bg");
  const ctx = cv.getContext("2d");
  let W, H;
  const resize = () => { W = cv.width = innerWidth; H = cv.height = innerHeight; };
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
    if (state.bgMode === "particles") requestAnimationFrame(frame);
  })();
}

state.bgMode = "blob";
function applyBackground(mode) {
  state.bgMode = mode;
  const cv = $("bg");
  cv.style.display = mode === "off" ? "none" : "";
  if (mode === "blob" && window.BgBlob) {
    if (!BgBlob.active) { cv.getContext("2d").clearRect(0, 0, cv.width, cv.height); BgBlob.start(cv); }
  } else if (mode === "particles") {
    startParticles();
  }
}

/* ---------- API ---------- */
async function api(path, opts) {
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

async function pollStatus() {
  try {
    state.status = await api("/api/status");
    state.pollFails = 0;
    updateBrainChip();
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
  fetch("/api/heartbeat").catch(() => {});
}, 5000);
setInterval(pollStatus, 1500);
pollStatus();

function updateBrainChip() {
  const s = state.status;
  if (!s) return;
  // генерация переживает закрытие окна: предупреждаем и подхватываем результат
  if (s.generating && !state.prevGenerating && state.overlayDone) {
    showToast("I.R. отвечает — ответ появится в диалоге, даже если закрыть окно", "✍");
  }
  if (!s.generating && state.prevGenerating) {
    loadConversations();
    showToast("I.R. закончил — обновляю диалоги", "✍");
  }
  state.prevGenerating = !!s.generating;
  const dot = $("statusDot"), st = $("brainState");
  dot.className = "dot " + (s.model_state === "ready" ? "ready"
    : s.model_state === "error" ? "error" : "loading");
  const map = {
    stopped: "остановлен", starting: "запуск…", loading: "загрузка модели…",
    ready: "готов", error: "ошибка",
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
async function loadConversations() {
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
}

function renderConversations() {
  const q = $("search").value.trim().toLowerCase();
  const box = $("convList");
  box.innerHTML = "";
  state.conversations
    .filter((c) => !q || c.title.toLowerCase().includes(q))
    .forEach((c) => {
      const el = document.createElement("div");
      el.className = "conv" + (c.id === state.currentId ? " active" : "");
      el.innerHTML = `<span class="t"></span><span class="n"></span><button class="del" title="Удалить">✕</button>`;
      el.querySelector(".t").textContent = c.title;
      el.querySelector(".n").textContent = c.message_count || "";
      el.onclick = (e) => {
        if (e.target.classList.contains("del")) return;
        selectConversation(c.id);
      };
      el.querySelector(".del").onclick = async () => {
        if (!confirm("Удалить диалог «" + c.title + "»?")) return;
        await api("/api/conversations/" + c.id, { method: "DELETE" });
        if (state.currentId === c.id) { state.currentId = null; showWelcome(); }
        loadConversations();
      };
      box.appendChild(el);
    });
}

function showWelcome() {
  $("welcome").style.display = "";
  $("messages").innerHTML = "";
  $("composerMeta").textContent = "";
}

async function newConversation() {
  const d = await api("/api/conversations", { method: "POST" });
  state.currentId = d.conversation.id;
  showWelcome();
  loadConversations();
  $("input").focus();
}

async function selectConversation(id) {
  state.currentId = id;
  const d = await api(`/api/conversations/${id}/messages`);
  const box = $("messages");
  box.innerHTML = "";
  $("welcome").style.display = "none";
  for (const m of d.messages) appendMessage(m, false);
  scrollBottom(true);
  renderConversations();
}

/* ---------- сообщения ---------- */
function miniAvatarSvg() {
  return `<svg viewBox="0 0 64 64"><polygon points="32,3 57,17.5 57,46.5 32,61 7,46.5 7,17.5" fill="#14181f" stroke="#FF6B2C" stroke-width="3.2"/><ellipse cx="32" cy="31" rx="8" ry="9.5" fill="#0a0a0a" stroke="#FFB27A" stroke-width="1.6"/><circle cx="32" cy="31" r="3.4" fill="#FFB27A"/></svg>`;
}

function appendMessage(m, streaming) {
  $("welcome").style.display = "none";
  const box = $("messages");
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
    bubble.innerHTML = renderMd(extractRichCards(m.content));
    enhanceCode(bubble);
    renderMath(bubble);
    applyRichCards(bubble);
    if (m.role === "assistant") addAssistantActions(el, m);
  if (m.id) {
    const acts = el.querySelector(".bubble");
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
    acts.appendChild(row2);
  }
    if (m.stopped) {
      const tag = document.createElement("span");
      tag.className = "tag-stopped";
      tag.textContent = " · остановлено";
      bubble.appendChild(tag);
    }
  }
  box.appendChild(el);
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
        img.src = "/api/screenshots/" + m[0];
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
  card.innerHTML = `<div class="q"><b>I.R. просит разрешение:</b> ${ev.tool}` +
    `<div class="code"></div></div>` +
    `<div class="btns"><button class="yes">Разрешить</button><button class="no">Отклонить</button></div>`;
  card.querySelector(".code").textContent = ev.summary || "";
  const [yes, no] = card.querySelectorAll("button");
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
  if (el === last && !state.generating) {
    const regen = document.createElement("button");
    regen.className = "act";
    regen.textContent = "Заново";
    regen.onclick = regenerate;
    row.appendChild(regen);
  }
  bubble.appendChild(row);
}

function scrollBottom(force) {
  const box = $("messages");
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  if (near || force) box.scrollTop = box.scrollHeight;
}

/* ---------- стриминг ---------- */
let renderQueued = false;

function renderStreaming(el) {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    const bubble = el.querySelector(".bubble");
    const buf = el.dataset.buffer || "";
    const reason = el.dataset.reason || "";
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
    enhanceCode(bubble);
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
  stopSpeaking();
  const text = stripForSpeech(md);
  if (!text) return;
  if (btn) { btn.textContent = "… готовлю голос"; btn.disabled = true; }
  topAvatar.setState("speaking");
  try {
    const s = state.settings || {};
    const d = await api("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice: s.tts_voice || "", rate: s.tts_rate || 0 }),
    });
    const audio = new Audio(d.url);
    state.audio = audio;
    audio.onended = () => {
      topAvatar.setState(state.voiceLoop ? "listening" : "idle");
      if (btn) { btn.textContent = "🔊 Озвучить"; btn.disabled = false; }
      if (state._ttsResolve) { state._ttsResolve(); state._ttsResolve = null; }
    };
    audio.onerror = () => {
      topAvatar.setState("idle");
      if (btn) { btn.textContent = "🔊 Озвучить"; btn.disabled = false; }
      if (state._ttsResolve) { state._ttsResolve(); state._ttsResolve = null; }
    };
    await audio.play();
    if (state.voiceLoop) startBargeIn(audio);
  } catch (e) {
    topAvatar.setState("idle");
    $("composerMeta").textContent = "Озвучка не удалась: " + e.message;
    if (btn) { btn.textContent = "🔊 Озвучить"; btn.disabled = false; }
  }
}

function stopSpeaking() {
  if (state.audio) {
    try { state.audio.pause(); } catch (e) {}
    state.audio = null;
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
    proc.connect(ctx.destination);
  } catch (e) {}
}

/* ---------- чат: отправка ---------- */
async function send(text, regenerate = false) {
  if (state.attached?.length) {
    const list = state.attached.map((a) => a.path).join("; ");
    text = text + "\n\n[Пользователь прикрепил файлы — прочитай их "
         + "инструментом read_file: " + list + "]";
    state.attached = [];
    renderAttachChips();
  }
  if (state.generating) return;
  if (!state.currentId) {
    const d = await api("/api/conversations", { method: "POST" });
    state.currentId = d.conversation.id;
    loadConversations();
  }
  let payload = { conversation_id: state.currentId };
  if (regenerate) {
    payload.regenerate = true;
    const msgs = $("messages").querySelectorAll(".msg.assistant");
    if (msgs.length) msgs[msgs.length - 1].remove();
  } else {
    payload.content = text;
    appendMessage({ role: "user", content: text }, false);
    $("input").value = "";
    autosize();
  }
  $("welcome").style.display = "none";
  stopSpeaking();

  state.generating = true;
  setComposerMode(true);
  topAvatar.setState("thinking");
  const ael = appendMessage({ role: "assistant", content: "" }, true);
  let doneData = null;

  try {
    const resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({...payload, private: state.privateMode}),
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
    }
    if (doneData) {
      topAvatar.setMood(doneData.mood || "calm");
      topAvatar.setState(state.recording ? "listening" : "idle");
      const parts = [];
      if (doneData.brain === "cloud") {
        parts.push(`☁ ${(doneData.cloud_model || "").split("/").pop()}`);
      }
      if (doneData.rounds > 1) parts.push(`${doneData.rounds} шагов`);
      if (doneData.knowledge_used) parts.push(`знаний: ${doneData.knowledge_used}`);
      if (doneData.tps) parts.push(`${doneData.tokens} ток · ${doneData.tps} ток/с`);
      $("composerMeta").textContent = "I.R.: " + parts.join(" · ");
      if (doneData.memories_added && doneData.memories_added.length) {
        $("composerMeta").textContent += ` · запомнил: «${doneData.memories_added[0]}»`;
        loadMemories();
      }
      if (((state.settings || {}).auto_tts || state.voiceLoop) && m.content) speakText(m.content);
    }
    loadConversations();
  } catch (e) {
    topAvatar.setState("idle");
    const buf = ael.dataset.buffer || "";
    ael.remove();
    if (buf.trim()) appendMessage({ role: "assistant", content: buf, stopped: true }, false);
    const errEl = document.createElement("div");
    errEl.className = "msg assistant";
    errEl.innerHTML = `<div class="avatar">${miniAvatarSvg()}</div><div class="bubble" style="border-color: var(--err);">⚠ ${String(e.message || e).replace(/</g, "&lt;")}</div>`;
    $("messages").appendChild(errEl);
    scrollBottom();
  } finally {
    state.generating = false;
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
    $("composerMeta").textContent = "I.R.: думаю…";
    topAvatar.setState("thinking");
    return;
  }
  if (!box) {
    box = document.createElement("div");
    box.className = "queue-notice";
    bubble.appendChild(box);
  }
  box.textContent = `⏳ I.R. отвечает на другой вопрос — ваша очередь: ${position}`;
  $("composerMeta").textContent = `I.R.: в очереди, позиция ${position}`;
  topAvatar.setState("waiting");
}

function setComposerMode(busy) {
  $("btnSend").classList.toggle("hidden", busy);
  $("btnStop").classList.toggle("hidden", !busy);
  $("input").disabled = false;
  $("input").placeholder = busy
    ? "I.R. отвечает… можно остановить кнопкой ■"
    : "Напишите I.R. сообщение…  (Enter — отправить, Shift+Enter — новая строка)";
}

/* ---------- композер ---------- */
function autosize() {
  const ta = $("input");
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 180) + "px";
}

$("input").addEventListener("input", autosize);
$("input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    const v = $("input").value.trim();
    if (v) send(v);
  }
});
$("btnSend").onclick = () => {
  const v = $("input").value.trim();
  if (v) send(v);
};
$("btnStop").onclick = () => api("/api/stop", { method: "POST" }).catch(() => {});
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
$("search").addEventListener("input", (e) => {
  const q = e.target.value.trim();
  if (q.length >= 3) searchMessages(q);
  else renderConversations();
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
};
$("btnKnowledgeClose").onclick = () => $("knowledgePanel").classList.add("hidden");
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

async function openSettings() {
  const [s, st, voices] = await Promise.all([
    api("/api/settings"),
    pollStatus(),
    api("/api/tts/voices").catch(() => ({ voices: [] })),
  ]);
  state.settings = s.settings;
  const cfg = s.settings;
  $("stSystem").value = cfg.system_prompt;
  $("stTemp").value = cfg.temperature;
  $("stTempVal").textContent = (+cfg.temperature).toFixed(2);
  $("stNPredict").value = cfg.n_predict;
  $("stCtx").value = String(cfg.n_ctx);
  $("stGpu").value = cfg.gpu_mode;
  $("stThinking").value = cfg.thinking === "auto" ? "auto" : (cfg.thinking ? "on" : "off");
  $("stAutoTts").checked = !!cfg.auto_tts;
  if ($("stWake")) $("stWake").checked = !!cfg.wake_filter;
  $("stRate").value = cfg.tts_rate || 0;
  $("stRateVal").textContent = String(cfg.tts_rate || 0);
  $("stBg").value = cfg.background || "blob";
  $("stTray").value = cfg.tray === false ? "0" : "1";
  $("stAutostart").checked = !!cfg.autostart;
  $("stPersona").value = cfg.persona || "ir";
  $("stAgent").checked = cfg.agent_tools !== false;
  $("stHands").checked = cfg.hands_enabled !== false;
  $("stRoots").value = cfg.agent_roots || "";
  $("stBriefingCity").value = cfg.briefing_city || "";
  $("stProjectDir").value = cfg.project_dir || "";
  $("stSttEngine").value = cfg.stt_engine || "auto";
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
  if (cfg.cloud_model && !CLOUD_PRESETS.some(([v]) => v === cfg.cloud_model)) {
    const o = document.createElement("option");
    o.value = cfg.cloud_model; o.textContent = cfg.cloud_model;
    sel.appendChild(o);
  }
  sel.value = cfg.cloud_model || CLOUD_PRESETS[0][0];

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

  $("stTgToken").value = cfg.tg_token || "";
  $("stTgUsers").value = cfg.tg_allowed_users || "";
  $("stTgEnabled").checked = !!cfg.tg_enabled;
  $("stTgStatus").textContent = st && st.tg_status && st.tg_status.running
    ? "— работает" : "— не запущен";
  $("stMcpServers").value = cfg.mcp_servers || "[]";
  $("stMcpStatus").textContent = st ? `MCP-инструментов у агента: ${st.mcp_tools || 0}` : "";
  renderPlugins();
  const pk = cfg.platform_key || "";
  $("stApiKey").value = pk;
  $("stApiUrlHint").textContent = location.origin + "/v1";

  $("stModelInfo").textContent = st && st.model_file
    ? `Модель: ${st.model_file} · бэкенд: ${st.backend_kind}${st.gpu_used ? " (GPU)" : " (CPU)"}`
    : "Модель не найдена — положите *.gguf в папку models рядом с Raven.exe";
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
      tts_voice: $("stVoice").value,
      tts_engine: $("stTtsEngine").value,
      tts_rate: +$("stRate").value,
      background: $("stBg").value,
      tray: $("stTray").value === "1",
      agent_tools: $("stAgent").checked,
      hands_enabled: $("stHands").checked,
      agent_roots: $("stRoots").value.trim(),
      briefing_city: $("stBriefingCity").value.trim(),
      stt_engine: $("stSttEngine").value,
      auto_memory: $("stAutoMem").checked,
      knowledge_inject: $("stKnowInject").checked,
      router_mode: $("stRouter").value,
      cloud_model: $("stCloudModel").value,
    },
  };
  const kv = $("stKey").value.trim();
  if (kv) payload.settings.openrouter_key = kv;
  else if ($("stKey").dataset.clear === "1") payload.settings.openrouter_key = "";
  const d = await api("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  state.settings = d.settings;
  applyBackground(d.settings.background || "blob");
  $("settingsOverlay").classList.add("hidden");
  pollStatus();
  if ($("stTestVoice").checked) {
    speakText("Привет! Я — Ай-Эр, интеллект Raven. Слышно меня хорошо?");
  }
  $("stTestVoice").checked = false;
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
if (state.wakeAlways) {
  setTimeout(() => {
    $("btnWake").classList.add("on");
    wakeAlwaysRun();
    fetch("/api/wake_state", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on: true }) }).catch(() => {});
  }, 3000);
}
$("btnWake").onclick = toggleWakeAlways;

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
    initMemoryGraph(g);
  } catch (e) { $("composerMeta").textContent = "Граф: " + e.message; }
};
$("btnGraphClose").onclick = () => {
  graphOverlay(false);
  if (graphState) { graphState.running = false; graphState = null; }
};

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
  if (graphState) { graphState.running = false; }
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
    card.innerHTML =
      `<div class="nc-kind">${n.kind} · ${new Date(n.ts * 1000)
        .toLocaleString("ru-RU")}</div>` +
      `<div class="nc-text">${n.label}</div>` +
      `<div class="nc-btns">` +
      `<button id="ncCopy">Копировать</button>` +
      `<button id="ncOpen">В панели памяти</button>` +
      `<button id="ncDel" class="danger">Удалить</button></div>`;
    $("ncCopy").onclick = () => navigator.clipboard.writeText(n.label);
    $("ncOpen").onclick = () => {
      $("btnMemory").click();
    };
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
  });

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
    .forEach((c) => { c.addEventListener("change", applyKindFilter); });
  applyKindFilter();

  graphState = { scene, camera, renderer, nodes, links, running: true,
                 controls, linePos, lineGeo, sprites: labelSprites };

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
  window.addEventListener("resize", resize, { once: true });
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
document.addEventListener("click", () => $("menu").classList.add("hidden"));
$("miOpenBrowser").onclick = () => window.open(location.href, "_blank");
$("miExportMd").onclick = () => exportConv("md");
$("miExportJson").onclick = () => exportConv("json");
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
$("miAb").onclick = async () => {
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
  a.href = "/api/backup";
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
  a.href = `/api/export/${state.currentId}?fmt=${fmt}`;
  a.click();
}
$("miAbout").onclick = async () => {
  const s = state.status || (await pollStatus());
  $("aboutText").innerHTML =
    `Личный ИИ-ассистент <b>Raven</b> v${s ? s.version : "?"}<br>` +
    `Мозг — <b>I.R.</b>: локальная модель ${s && s.model_file ? `<code>${s.model_file}</code>` : "не найдена"}<br>` +
    `Инференс: llama.cpp · ${s ? s.backend_kind.toUpperCase() : "?"}${s && s.gpu_used ? " (видеокарта)" : " (процессор)"}<br>` +
    `Артефакты, голос, память — всё на вашем компьютере, без облака.`;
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
pollStatus();
loadConversations();
showWelcome();
