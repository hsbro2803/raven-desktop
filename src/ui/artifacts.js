/* ============ Артефакты Raven: 3D-сцены, мелодии, файлы, «гнездо» ============
   Порты компонентов из «Raven Web (единый)»: SceneViewer.tsx, MelodyPlayer.tsx,
   ArtifactCard/ArtifactPanel. THREE r128 — глобально, OrbitControls — vendor. */
"use strict";

/* ---------- 3D-просмотрщик ---------- */
function mountScene3d(container, code, height) {
  height = height || 380;
  const mount = document.createElement("div");
  mount.style.height = height + "px";
  mount.style.width = "100%";
  container.appendChild(mount);

  let renderer, raf = 0, updateFn = null, disposed = false;
  try {
    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#0d0d0d");
    scene.fog = new THREE.Fog("#0d0d0d", 8, 30);

    const camera = new THREE.PerspectiveCamera(55, mount.clientWidth / height, 0.1, 100);
    camera.position.set(0, 2.2, 5);
    camera.lookAt(0, 0, 0);

    renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setSize(mount.clientWidth, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);

    const controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    scene.add(new THREE.AmbientLight("#404040", 1.4));
    const key = new THREE.DirectionalLight("#ffffff", 2.2);
    key.position.set(4, 6, 3);
    scene.add(key);

    const grid = new THREE.GridHelper(20, 20, 0x333333, 0x1e1e1e);
    grid.position.y = -0.02;
    scene.add(grid);

    // код сцены Raven: function update(t) попадает в замыкание
    const wrapper = new Function(
      "THREE", "scene",
      `${code}\n;if (typeof update === "function") { return update; } return null;`
    );
    const maybeUpdate = wrapper(THREE, scene);
    if (typeof maybeUpdate === "function") updateFn = maybeUpdate;

    const clock = new THREE.Clock();
    let paused = false;
    (function animate() {
      if (disposed) return;
      raf = requestAnimationFrame(animate);
      if (!paused) {
        updateFn && updateFn(clock.getElapsedTime());
        controls.update();
        renderer.render(scene, camera);
      }
    })();

    // кнопки: пауза / сброс
    const bar = document.createElement("div");
    bar.className = "art-toolbar";
    const btnPause = document.createElement("button");
    btnPause.className = "act"; btnPause.textContent = "⏸";
    btnPause.title = "Пауза/продолжить";
    btnPause.onclick = () => { paused = !paused; btnPause.textContent = paused ? "▶" : "⏸"; };
    const btnReset = document.createElement("button");
    btnReset.className = "act"; btnReset.textContent = "⟳"; btnReset.title = "Сброс";
    btnReset.onclick = () => { paused = false; btnPause.textContent = "⏸"; clock.stop(); clock.start(); };
    bar.appendChild(btnPause); bar.appendChild(btnReset);
    container.appendChild(bar);

    const hint = document.createElement("p");
    hint.className = "art-hint";
    hint.textContent = "зажми и вращай · колесо — зум";
    container.appendChild(hint);

    const onResize = () => {
      if (disposed || !mount.clientWidth) return;
      camera.aspect = mount.clientWidth / height;
      camera.updateProjectionMatrix();
      renderer.setSize(mount.clientWidth, height);
    };
    window.addEventListener("resize", onResize);

    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      controls.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  } catch (e) {
    const err = document.createElement("div");
    err.className = "art-error";
    err.innerHTML = `<b>Сцена треснула</b><span></span>`;
    err.querySelector("span").textContent = e.message || "код с ошибкой";
    container.appendChild(err);
    return () => {};
  }
}

/* ---------- мелодия ---------- */
const NOTE_RE = /^([A-Ga-g])([#b]?)(\d)$/;
function freqOf(note) {
  const m = NOTE_RE.exec((note || "").trim());
  if (!m) return null;
  const base = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  let semi = base[m[1].toUpperCase()];
  if (m[2] === "#") semi += 1;
  if (m[2] === "b") semi -= 1;
  const midi = (parseInt(m[3], 10) + 1) * 12 + semi;
  return 440 * Math.pow(2, (midi - 69) / 12);
}

function buildVoice(notes, secPerBeat) {
  if (!notes || !notes.length) return null;
  let t = 0;
  const events = [];
  for (const n of notes) {
    let dur, freq = null;
    if (n && typeof n.r === "number" && n.r > 0) dur = n.r;
    else if (n && n.p) {
      dur = (typeof n.d === "number" && n.d > 0) ? n.d : 0.25;
      freq = freqOf(n.p);
      if (freq === null) dur = 0;
    } else dur = (n && typeof n.d === "number" && n.d > 0) ? n.d : 0.25;
    if (dur > 0) events.push({ time: t, dur, freq, index: events.length });
    t += dur;
  }
  return { events, total: t };
}

function mountMelody(container, data) {
  const bpm = data.bpm >= 30 && data.bpm <= 300 ? data.bpm : 100;
  const wave = ["sine", "square", "triangle", "sawtooth"].includes(data.wave)
    ? data.wave : "triangle";
  const notes = data.notes || [];
  const secPerBeat = 60 / bpm;

  const head = document.createElement("div");
  head.className = "melody-head";
  const title = document.createElement("span");
  title.className = "melody-title";
  title.textContent = data.title || "Мелодия без названия";
  const meta = document.createElement("span");
  meta.className = "melody-meta";
  meta.textContent = `${bpm} BPM · ${wave}`;
  head.appendChild(title); head.appendChild(meta);
  container.appendChild(head);

  const ribbon = document.createElement("div");
  ribbon.className = "melody-ribbon";
  const bars = notes.map((n) => (n && n.p ? ((typeof n.d === "number" && n.d > 0) ? n.d : 0.25) : 0.25));
  const maxBar = Math.max(...bars, 0.25);
  const cells = notes.slice(0, 64).map((n, i) => {
    const c = document.createElement("i");
    c.style.height = (n && n.p ? 30 + (bars[i] / maxBar) * 55 : 6) + "%";
    if (!n || !n.p) c.className = "pause";
    ribbon.appendChild(c);
    return c;
  });
  container.appendChild(ribbon);

  const row = document.createElement("div");
  row.className = "melody-row";
  const btn = document.createElement("button");
  btn.className = "act melody-play";
  btn.textContent = "▶ Играть";
  const info = document.createElement("span");
  info.className = "melody-meta";
  info.textContent = `${notes.filter((n) => n && n.p).length} нот${data.bass && data.bass.length ? " + бас" : ""}`;
  row.appendChild(btn); row.appendChild(info);
  container.appendChild(row);

  let ctx = null, timer = null, playing = false;
  const cleanup = () => {
    if (timer) { clearInterval(timer); timer = null; }
    if (ctx) { try { ctx.close(); } catch (e) {} ctx = null; }
    playing = false;
    btn.textContent = "▶ Играть";
    cells.forEach((c) => c.classList.remove("active"));
  };
  btn.onclick = () => {
    if (playing) return cleanup();
    ctx = new (window.AudioContext || window.webkitAudioContext)();
    const master = ctx.createGain();
    master.gain.value = 0.5;
    master.connect(ctx.destination);

    const main = buildVoice(notes, secPerBeat);
    const bass = buildVoice(data.bass, secPerBeat);
    if (!main && !bass) return cleanup();

    const schedule = (seq, w, vol) => {
      if (!seq) return 0;
      const g = ctx.createGain(); g.gain.value = vol; g.connect(master);
      const beatSec = (60 / bpm) * 4;
      for (const ev of seq.events) {
        if (ev.freq === null) continue;
        const osc = ctx.createOscillator();
        osc.type = w; osc.frequency.value = ev.freq;
        const env = ctx.createGain();
        const when = ctx.currentTime + 0.08 + ev.time * beatSec;
        const durS = Math.max(0.08, ev.dur * beatSec * 0.92);
        env.gain.setValueAtTime(0, when);
        env.gain.linearRampToValueAtTime(1, when + 0.015);
        env.gain.setValueAtTime(0.85, when + durS * 0.6);
        env.gain.exponentialRampToValueAtTime(0.001, when + durS);
        osc.connect(env); env.connect(g);
        osc.start(when); osc.stop(when + durS + 0.05);
      }
      return seq.total;
    };
    const start = ctx.currentTime + 0.08;
    const total = Math.max(schedule(main, wave, 0.55), schedule(bass, "sine", 0.35));
    const stopAt = start + total * secPerBeat * 4 + 0.3;
    playing = true;
    btn.textContent = "■ Стоп";

    if (main) {
      timer = setInterval(() => {
        const el = ctx.currentTime - start;
        if (el < 0) return;
        const b = el / (secPerBeat * 4);
        let active = null;
        for (const ev of main.events) {
          if (b >= ev.time && b < ev.time + ev.dur && ev.freq !== null) { active = ev.index; break; }
        }
        cells.forEach((c, i) => c.classList.toggle("active", i === active));
        if (ctx.currentTime > stopAt) cleanup();
      }, 60);
    }
  };
}

/* ---------- карточка артефакта ---------- */
function renderArtifactCard(a /* {name,kind,content,url} */) {
  const wrap = document.createElement("div");
  wrap.className = "artifact " + a.kind;

  const head = document.createElement("div");
  head.className = "artifact-head";
  const META = {
    scene3d: ["⬡", "3D-сцена"], melody: ["♪", "Мелодия"],
    svg: ["✦", "Векторная картинка"], html: ["⌘", "HTML-страница"],
    mermaid: [" diagram", "Диаграмма"], chart: ["▟", "График"],
    file: ["⎘", "Файл"],
  };
  const [icon, label] = META[a.kind] || META.file;
  head.innerHTML = `<span class="art-ico">${icon}</span><span class="art-name"></span>` +
    `<span class="art-kind">${label}</span>` +
    `<button class="act art-dl" title="Скачать">⭳</button>`;
  head.querySelector(".art-name").textContent = a.name;
  head.querySelector(".art-dl").onclick = () => location.href = a.url;
  wrap.appendChild(head);

  const body = document.createElement("div");
  body.className = "artifact-body";
  wrap.appendChild(body);

  if (a.kind === "svg") {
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
  } else if (a.kind === "scene3d") {
    if (window.THREE) mountScene3d(body, a.content, 340);
    else body.innerHTML = `<p class="art-error">three.js не загрузился</p>`;
  } else if (a.kind === "melody") {
    let data = null;
    try { data = JSON.parse(a.content); } catch (e) {}
    if (data && (data.notes || data.bass)) mountMelody(body, data);
    else body.innerHTML = `<p class="art-error">мелодия не разобралась</p>`;
  } else {
    const pre = document.createElement("pre");
    const code = document.createElement("code");
    code.textContent = a.content.length > 1500 ? a.content.slice(0, 1500) + "\n…" : a.content;
    pre.appendChild(code);
    body.appendChild(pre);
    enhanceCode(body);
  }
  return wrap;
}

/* Заменяет маркеры ⟦art:name⟧ в контейнере сообщений карточками.
   arts: массив {name,kind,content,url} */
function applyArtifacts(containerEl, arts) {
  if (!arts || !arts.length) return;
  const byName = Object.fromEntries(arts.map((a) => [a.name, a]));
  const walker = document.createTreeWalker(containerEl, NodeFilter.SHOW_TEXT);
  const targets = [];
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (n.nodeValue.includes("⟦art:")) targets.push(n);
  }
  for (const node of targets) {
    const frag = document.createDocumentFragment();
    let rest = node.nodeValue;
    let m;
    const re = /⟦art:([^\]⟧]+)⟧/g;
    let last = 0;
    while ((m = re.exec(rest)) !== null) {
      if (m.index > last) frag.appendChild(document.createTextNode(rest.slice(last, m.index)));
      const a = byName[m[1]];
      if (a) {
        const holder = document.createElement("div");
        holder.appendChild(renderArtifactCard(a));
        frag.appendChild(holder);
      } else {
        frag.appendChild(document.createTextNode(m[0]));
      }
      last = m.index + m[0].length;
    }
    if (last < rest.length) frag.appendChild(document.createTextNode(rest.slice(last)));
    node.parentNode.replaceChild(frag, node);
  }
}

/* ---------- «Гнездо» — панель артефактов диалога ---------- */
async function openNest() {
  if (!state.currentId) return;
  const d = await api(`/api/artifacts/${state.currentId}`);
  const list = $("nestList");
  list.innerHTML = "";
  $("nestPanel").classList.remove("hidden");
  if (!d.artifacts.length) {
    list.innerHTML = `<p class="panel-hint">Артефактов пока нет. Попроси I.R. нарисовать 3D-сцену, сочинить мелодию или сделать файл.</p>`;
    return;
  }
  for (const a of d.artifacts) {
    const el = document.createElement("div");
    el.className = "nest-item";
    const ico = a.kind === "scene3d" ? "⬡" : a.kind === "melody" ? "♪"
      : a.kind === "svg" ? "✦" : a.kind === "html" ? "⌘"
      : a.kind === "mermaid" ? " diagram" : a.kind === "chart" ? "▟" : "⎘";
    el.innerHTML = `<span class="art-ico">${ico}</span>` +
      `<span class="t"></span><span class="n">${a.size} Б</span>` +
      `<button class="del" title="Скачать">⭳</button>`;
    el.querySelector(".t").textContent = a.name;
    el.querySelector(".t").onclick = () => { $("nestPanel").classList.add("hidden"); };
    el.querySelector(".del").onclick = () => location.href = a.url;
    list.appendChild(el);
  }
}

async function downloadNestZip() {
  if (!state.currentId) return;
  const d = await api(`/api/artifacts/${state.currentId}`);
  if (!d.artifacts.length) return;
  const zip = new JSZip();
  for (const a of d.artifacts) {
    const r = await fetch(a.url);
    zip.file(a.name, await r.text());
  }
  const blob = await zip.generateAsync({ type: "blob" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `raven-artifacts-${state.currentId.slice(0, 6)}.zip`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
