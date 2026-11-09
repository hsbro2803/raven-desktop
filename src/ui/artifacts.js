/* ============ Артефакты Raven: 3D-сцены, мелодии, файлы, «гнездо» ============
   Порты компонентов из «Raven Web (единый)»: SceneViewer.tsx, MelodyPlayer.tsx,
   ArtifactCard/ArtifactPanel. THREE r128 — глобально, OrbitControls — vendor. */
"use strict";

/* ---------- «Сохранить в папку…» для сгенерированного ---------- */
/* Нативный диалог выбора папки + копия файла из артефактов/скриншотов
   Raven на диск владельца (источники ограничены на бэкенде). */
async function saveArtifactAs(a) {
  try {
    const pick = await api("/api/pick-folder", { method: "POST",
      headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!pick.ok || !pick.path) return;      // владелец отменил
    const res = await api("/api/save-file", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: a.url, dir: pick.path, name: a.name }) });
    if (res.ok) showToast("Сохранено: " + res.path, "💾");
    else showToast("Не сохранилось: " + (res.error || "неизвестно"), "💾");
  } catch (e) {
    showToast("Не сохранилось: " + e.message, "💾");
  }
}

/* ---------- 3D-просмотрщик ---------- */
/*
 Код сцены пишет модель, поэтому исполняется в sandbox-iframe
 (allow-scripts, БЕЗ allow-same-origin): у фрейма opaque-origin, и его
 fetch к локальному API уходит с Origin: null — привратник бэкенда такие
 запросы отклоняет. localStorage в opaque-origin бросает SecurityError.
 Раньше код исполнялся через new Function прямо на странице с полным
 доступом к DOM, cookies/localStorage и нашему же API — одна prompt-инъекция
 в ответе модели компрометировала окно Raven.
*/
function mountScene3d(container, code, height) {
  height = height || 380;
  const mount = document.createElement("div");
  mount.style.height = height + "px";
  mount.style.width = "100%";
  mount.style.position = "relative";
  container.appendChild(mount);

  const frame = document.createElement("iframe");
  frame.style.cssText = "width:100%;height:100%;border:0;display:block";
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("title", "3D-сцена");

  const safeCode = String(code).replace(/<\/(script)/gi, "<\\/$1");
  frame.srcdoc = [
    "<!DOCTYPE html><html><head><meta charset='utf-8'><style>",
    "html,body{margin:0;height:100%;overflow:hidden;background:#0d0d0d}",
    "canvas{display:block}",
    ".err{color:#ff8f8f;font:12px/1.5 monospace;padding:10px;white-space:pre-wrap}",
    ".bar{position:absolute;top:6px;right:6px;display:flex;gap:6px;z-index:5}",
    ".bar button{background:#1a1f28;color:#e9e6df;border:1px solid #262d38;",
    "border-radius:8px;padding:3px 8px;cursor:pointer;font-size:12px}",
    "</style></head><body>",
    "<script src='/vendor/three.min.js'></" + "script>",
    "<script src='/vendor/OrbitControls.js'></" + "script>",
    "<script>",
    "(function(){",
    "function fail(e){var d=document.createElement('div');d.className='err';",
    "d.textContent='Сцена треснула: '+(e&&e.message||e);document.body.appendChild(d);}",
    "try{",
    "var scene=new THREE.Scene();",
    "scene.background=new THREE.Color('#0d0d0d');",
    "scene.fog=new THREE.Fog('#0d0d0d',8,30);",
    "var camera=new THREE.PerspectiveCamera(55,innerWidth/innerHeight,0.1,100);",
    "camera.position.set(0,2.2,5);camera.lookAt(0,0,0);",
    "var renderer=new THREE.WebGLRenderer({antialias:true});",
    "renderer.setSize(innerWidth,innerHeight);",
    "renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,2));",
    "document.body.appendChild(renderer.domElement);",
    "var controls=new THREE.OrbitControls(camera,renderer.domElement);",
    "controls.enableDamping=true;controls.dampingFactor=0.08;",
    "scene.add(new THREE.AmbientLight('#404040',1.4));",
    "var key=new THREE.DirectionalLight('#ffffff',2.2);key.position.set(4,6,3);",
    "scene.add(key);",
    "var grid=new THREE.GridHelper(20,20,0x333333,0x1e1e1e);grid.position.y=-0.02;",
    "scene.add(grid);",
    "addEventListener('resize',function(){camera.aspect=innerWidth/innerHeight;",
    "camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight);});",
    "var update=null;",
    "var wrapper=new Function('THREE','scene',CODE_IN_SCENE+",
    "\"\\n;if (typeof update === 'function') { return update; } return null;\");",
    "update=wrapper(THREE,scene);",
    "var clock=new THREE.Clock();var paused=false;",
    "var bar=document.createElement('div');bar.className='bar';",
    "var bp=document.createElement('button');bp.textContent='\\u23F8';",
    "bp.onclick=function(){paused=!paused;bp.textContent=paused?'\\u25B6':'\\u23F8';};",
    "var br=document.createElement('button');br.textContent='\\u27F3';",
    "br.onclick=function(){paused=false;bp.textContent='\\u23F8';clock.stop();clock.start();};",
    "bar.appendChild(bp);bar.appendChild(br);document.body.appendChild(bar);",
    "(function animate(){requestAnimationFrame(animate);",
    "if(!paused){if(update)update(clock.getElapsedTime());",
    "controls.update();renderer.render(scene,camera);}})();",
    "}catch(e){fail(e);}",
    "})();",
    "</" + "script></body></html>",
  ].join("\n");
  // Код сцены встраивается в inline-скрипт srcdoc. Единственная надёжная
  // защита от разрыва тега — убрать из литерала ВСЕ сырые '<': комбинации
  // вида "<!-- <script>" в коде от модели «проглатывали» настоящий
  // закрывающий </script> и открывали дыру. \\u003c в JS-строке — тот же '<'.
  const codeLiteral = JSON.stringify(safeCode).replace(/</g, "\\u003c");
  frame.srcdoc = frame.srcdoc.replace("CODE_IN_SCENE", () => codeLiteral);

  mount.appendChild(frame);
  const hint = document.createElement("p");
  hint.className = "art-hint";
  hint.textContent = "зажми и вращай · колесо — зум";
  container.appendChild(hint);

  // удаление iframe останавливает его скрипты и RAF — dispose тривиален
  return () => { try { frame.remove(); } catch (e) {} };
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

/* ---------- GLB-просмотрщик (TripoSR: картинка → 3D) ---------- */
/* Модель придёт как файл-артефакт .glb: родитель качает бинарник (с ключом
   LAN), внутрь sandbox-iframe передаёт base64 — фрейм без allow-same-origin
   сам fetch делать не может (привратник отклоняет Origin: null). */
async function mountGLB(container, url, height) {
  height = height || 380;
  const mount = document.createElement("div");
  mount.style.cssText = `height:${height}px;width:100%;position:relative`;
  container.appendChild(mount);
  const note = document.createElement("div");
  note.className = "art-error";
  note.textContent = "загружаю модель…";
  mount.appendChild(note);
  let b64 = "";
  try {
    const r = await fetch(withKey(url));
    if (!r.ok) throw new Error("HTTP " + r.status);
    const buf = new Uint8Array(await r.arrayBuffer());
    let s = "";
    for (let i = 0; i < buf.length; i += 0x8000) {
      s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    }
    b64 = btoa(s);
  } catch (e) {
    note.textContent = "модель не скачалась: " + e.message;
    return;
  }

  const frame = document.createElement("iframe");
  frame.style.cssText = "width:100%;height:100%;border:0;display:block";
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("title", "3D-модель");
  frame.srcdoc = [
    "<!DOCTYPE html><html><head><meta charset='utf-8'><style>",
    "html,body{margin:0;height:100%;overflow:hidden;background:#0d0d0d}",
    "canvas{display:block}",
    ".err{color:#ff8f8f;font:12px/1.5 monospace;padding:10px}",
    "</style></head><body>",
    "<script src='/vendor/three.min.js'></" + "script>",
    "<script src='/vendor/OrbitControls.js'></" + "script>",
    "<script src='/vendor/GLTFLoader.js'></" + "script>",
    "<script>",
    "const B64='" + b64 + "';",
    "(function(){try{",
    "var scene=new THREE.Scene();",
    "scene.background=new THREE.Color('#0d0d0d');",
    "var camera=new THREE.PerspectiveCamera(50,innerWidth/innerHeight,0.01,100);",
    "var renderer=new THREE.WebGLRenderer({antialias:true});",
    "renderer.setSize(innerWidth,innerHeight);",
    "renderer.setPixelRatio(Math.min(devicePixelRatio||1,2));",
    "document.body.appendChild(renderer.domElement);",
    "var controls=new THREE.OrbitControls(camera,renderer.domElement);",
    "controls.enableDamping=true;",
    "scene.add(new THREE.AmbientLight('#ffffff',1.1));",
    "var key=new THREE.DirectionalLight('#ffffff',2.0);key.position.set(3,5,4);",
    "scene.add(key);var fill=new THREE.DirectionalLight('#8899ff',0.7);",
    "fill.position.set(-4,2,-3);scene.add(fill);",
    "var bin=atob(B64),n=bin.length,bytes=new Uint8Array(n);",
    "for(var i=0;i<n;i++)bytes[i]=bin.charCodeAt(i);",
    "new THREE.GLTFLoader().parse(bytes.buffer,'',function(gltf){",
    "document.body.querySelectorAll('.err').forEach(function(e){e.remove();});",
    "var obj=gltf.scene;",
    "var box=new THREE.Box3().setFromObject(obj);",
    "var size=box.getSize(new THREE.Vector3());",
    "var center=box.getCenter(new THREE.Vector3());",
    "var maxDim=Math.max(size.x,size.y,size.z)||1;",
    "obj.position.sub(center);",
    "obj.scale.setScalar(2/maxDim);",
    "scene.add(obj);",
    "camera.position.set(0,1.2,3);camera.lookAt(0,0,0);",
    "},function(e){document.body.innerHTML=",
    "'<div class=\"err\">GLB не разобрался: '+e.message+'</div>';});",
    "(function loop(){requestAnimationFrame(loop);controls.update();",
    "renderer.render(scene,camera);})();",
    "}catch(e){document.body.innerHTML=",
    "'<div class=\"err\">'+(e&&e.message||e)+'</div>';}})();",
    "</" + "script></body></html>",
  ].join("\n");
  mount.removeChild(note);
  mount.appendChild(frame);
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
    audio: ["♫", "Аудио"], glb: ["⬢", "3D-модель"],
    file: ["⎘", "Файл"],
  };
  const [icon, label] = META[a.kind] || META.file;
  head.innerHTML = `<span class="art-ico">${icon}</span><span class="art-name"></span>` +
    `<span class="art-kind">${label}</span>` +
    `<button class="act art-save" title="Сохранить в папку…">💾</button>` +
    `<button class="act art-dl" title="Скачать">⭳</button>`;
  head.querySelector(".art-name").textContent = a.name;
  head.querySelector(".art-dl").onclick = () => location.href = withKey(a.url);
  head.querySelector(".art-save").onclick = () => saveArtifactAs(a);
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
    // mermaid — 3.3 МБ: грузим только когда диаграмма реально появилась
    ensureMermaid().then(() => {
      if (!holder.isConnected) return;
      try {
        mermaid.initialize({ startOnLoad: false, theme: "dark",
                             fontFamily: "Segoe UI", securityLevel: "strict" });
        mermaid.run({ nodes: [holder] }).catch(() => {});
      } catch (e) {
        holder.classList.add("art-error");
        holder.textContent = "Mermaid: " + e.message;
      }
    }).catch((e) => {
      holder.classList.add("art-error");
      holder.textContent = "Mermaid: " + e.message;
    });
  } else if (a.kind === "chart") {
    const canvas = document.createElement("canvas");
    canvas.height = 240;
    body.appendChild(canvas);
    ensureChart().then(() => {
      if (!canvas.isConnected || !window.Chart) return;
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
    }).catch((e) => {
      body.classList.add("art-error");
      body.textContent = "Chart: " + e.message;
    });
  } else if (a.kind === "scene3d") {
    // three грузится внутри sandbox-iframe, основной THREE не нужен
    wrap._dispose = mountScene3d(body, a.content, 340);
  } else if (a.kind === "glb") {
    mountGLB(body, a.url, 340);
  } else if (a.kind === "audio") {
    const player = document.createElement("audio");
    player.className = "art-audio";
    player.controls = true;
    player.src = withKey(a.url);
    player.preload = "metadata";
    body.appendChild(player);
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
    el.querySelector(".del").onclick = () => location.href = withKey(a.url);
    list.appendChild(el);
  }
}

async function downloadNestZip() {
  if (!state.currentId) return;
  const d = await api(`/api/artifacts/${state.currentId}`);
  if (!d.artifacts.length) return;
  await ensureJSZip();
  const zip = new JSZip();
  for (const a of d.artifacts) {
    const r = await fetch(withKey(a.url));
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
