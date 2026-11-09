/* ============ Голос: STT-запись с VAD и режим «Поговорим» ============ */
"use strict";

function encodeWav(pcm, rate = 16000) {
  const totalLen = pcm.length;
  const buf = new ArrayBuffer(44 + totalLen * 2);
  const v = new DataView(buf);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  ws(0, "RIFF"); v.setUint32(4, 36 + totalLen * 2, true); ws(8, "WAVE");
  ws(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  ws(36, "data"); v.setUint32(40, totalLen * 2, true);
  for (let i = 0; i < totalLen; i++) {
    const s = Math.max(-1, Math.min(1, pcm[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return buf;
}

/* Запись одной фразы. Простой VAD: конец — 1.1 c тишины после речи.
   manual=true — стоп по повторному нажатию 🎤.
   resolve({text, seconds, device} | {error} | {text: ""}) */
function recordUtterance(opts = {}) {
  return new Promise(async (resolve) => {
    const manual = !!opts.manual;
    let stream, ctx;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      ctx = new AudioContext({ sampleRate: 16000 });
    } catch (e) {
      resolve({ error: "Нет доступа к микрофону: " + e.message });
      return;
    }
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    let spoke = false, silenceMs = 0, manualStop = false;
    const started = performance.now();
    const stopFn = () => { manualStop = true; };
    // один и тот же стоп для 🎤/🎧 (voiceStopFn) и спящего режима
    // (wakeStopFn): раньше wakeStopFn никогда не назначался, и выключение 🌙
    // не останавливало текущую запись — микрофон слушал ещё до 9 секунд
    state.voiceStopFn = stopFn;
    state.wakeStopFn = stopFn;
    proc.onaudioprocess = (e) => {
      const d = e.inputBuffer.getChannelData(0);
      chunks.push(new Float32Array(d));
      let sum = 0;
      for (let i = 0; i < d.length; i++) sum += d[i] * d[i];
      const rms = Math.sqrt(sum / d.length);
      if (rms > 0.012) { spoke = true; silenceMs = 0; }
      else if (spoke) silenceMs += (4096 / 16000) * 1000;
    };
    src.connect(proc);
    // ScriptProcessor работает только с выходным соединением; гейн 0 глушит
    // мониторинг — иначе микрофон звучит в колонках (риск самозахвата)
    const mute = ctx.createGain();
    mute.gain.value = 0;
    proc.connect(mute);
    mute.connect(ctx.destination);
    state.recording = true;
    topAvatar.setState("listening");

    const finish = async () => {
      state.recording = false;
      state.voiceStopFn = null;
      state.wakeStopFn = null;
      try {
        proc.disconnect();
        stream.getTracks().forEach((t) => t.stop());
        ctx.close();
      } catch (e) {}
      const totalLen = chunks.reduce((a, c) => a + c.length, 0);
      if (totalLen / 16000 < 0.35) { resolve({ text: "" }); return; }
      const pcm = new Float32Array(totalLen);
      let off = 0;
      for (const c of chunks) { pcm.set(c, off); off += c.length; }
      try {
        const r = await fetch(opts.endpoint || "/api/stt", {
          method: "POST",
          headers: Object.assign(
            { "Content-Type": "application/octet-stream" },
            opts.headers || {},
            lanKey() ? { "X-Raven-Key": lanKey() } : {}),
          body: encodeWav(pcm),
        });
        const d2 = await r.json();
        if (!r.ok) throw new Error(d2.error || "STT error");
        resolve(opts.endpoint ? d2 : { text: d2.text || "", seconds: d2.seconds, device: d2.device });
      } catch (e) {
        resolve({ error: "Распознавание не удалось: " + e.message });
      }
    };

    const timer = setInterval(() => {
      const elapsed = performance.now() - started;
      if (manualStop) { clearInterval(timer); finish(); return; }
      if (!manual && spoke && silenceMs > 1100 && elapsed > 900) {
        clearInterval(timer); finish(); return;
      }
      if (elapsed > (opts.maxMs || 20000)) { clearInterval(timer); finish(); return; }
    }, 120);
  });
}

async function toggleMic() {
  if (state.recording) {
    if (state.voiceStopFn) state.voiceStopFn();
    $("btnMic").classList.remove("rec");
    return;
  }
  $("btnMic").classList.add("rec");
  topAvatar.setState("listening");
  $("composerMeta").textContent = "Слушаю… нажмите 🎤 ещё раз, чтобы распознать";
  const res = await recordUtterance({ manual: true });
  $("btnMic").classList.remove("rec");
  topAvatar.setState("idle");
  if (res.error) { $("composerMeta").textContent = res.error; return; }
  if (!res.text) { $("composerMeta").textContent = "Слишком коротко — попробуйте ещё раз"; return; }
  const ta = $("input");
  ta.value = (ta.value ? ta.value + " " : "") + res.text;
  autosize();
  ta.focus();
  $("composerMeta").textContent =
    `Распознано за ${res.seconds} c (${res.device === "cuda" ? "GPU" : "CPU"})`;
}

/* ---------- голосовой режим «Поговорим» ---------- */
state.voiceLoop = false;
state.ttsDone = null;

async function voiceLoopRun() {
  while (state.voiceLoop) {
    $("composerMeta").textContent = "🎧 Слушаю… (пауза — конец фразы)";
    const res = await recordUtterance();
    if (!state.voiceLoop) break;
    if (res.error) { $("composerMeta").textContent = res.error; break; }
    if (!res.text) continue;
    if (state.settings && state.settings.wake_filter &&
        !/^(рэйвен|рейвен|raven)/i.test(res.text.trim())) {
      showToast("Жду слово «Рэйвен»…", "⌦");
      continue;
    }
    // wake-word сработал: поднимаем окно из трея (RavenWindow js_api)
    try {
      if (window.pywebview && window.pywebview.api &&
          window.pywebview.api.show_window) {
        window.pywebview.api.show_window();
      }
    } catch (e) {}
    const cmd = res.text.replace(/^(рэйвен|рейвен|raven)[,:.\s]*/i, "").trim();
    state.ttsDone = new Promise((r) => { state._ttsResolve = r; });
    await send(cmd || res.text);
    if (!state.voiceLoop) break;
    // страховка от вечного ожидания: любой несработавший путь резолва
    // (пустой ответ, ошибка TTS) не должен останавливать цикл навсегда
    try { await Promise.race([state.ttsDone, new Promise((r) => setTimeout(r, 90000))]); } catch (e) {}
  }
  state.voiceLoop = false;
  $("btnVoice").classList.remove("on");
  topAvatar.setState("idle");
}

function toggleVoice() {
  if (state.voiceLoop) {
    state.voiceLoop = false;
    if (state.voiceStopFn) state.voiceStopFn();
    stopSpeaking();
    $("btnVoice").classList.remove("on");
    $("composerMeta").textContent = "Голосовой режим выключен";
    return;
  }
  state.voiceLoop = true;
  $("btnVoice").classList.add("on");
  $("composerMeta").textContent = "Голосовой режим включён";
  voiceLoopRun();
}

/* ---------- wake-word из трея (спящий режим) ---------- */
state.wakeAlways = localStorage.getItem("ravenWakeAlways") === "1";
state.wakeStopFn = null;

async function wakeAlwaysRun() {
  while (state.wakeAlways) {
    if (state.voiceLoop || state.generating || state.recording) {
      await new Promise((r) => setTimeout(r, 800));
      continue;
    }
    const res = await recordUtterance({ wakeOnly: true, maxMs: 9000 });
    if (!state.wakeAlways) break;
    if (res.error || !res.text) continue;
    const t = res.text.trim();
    if (!/^(рэйвен|рейвен|raven)/i.test(t)) continue;
    try {
      if (window.pywebview && window.pywebview.api &&
          window.pywebview.api.show_window) {
        await window.pywebview.api.show_window();
      }
    } catch (e) {}
    const cmd = t.replace(/^(рэйвен|рейвен|raven)[,:.\s]*/i, "").trim();
    if (cmd) {
      state.ttsDone = new Promise((r) => { state._ttsResolve = r; });
      await send(cmd);
      try { await Promise.race([state.ttsDone, new Promise((r) => setTimeout(r, 90000))]); } catch (e) {}
    } else {
      showToast("Слушаю, хозяин.", "🦅");
    }
  }
}

$("btnWake").onclick = toggleWakeAlways;

function toggleWakeAlways() {
  state.wakeAlways = !state.wakeAlways;
  localStorage.setItem("ravenWakeAlways", state.wakeAlways ? "1" : "0");
  $("btnWake").classList.toggle("on", state.wakeAlways);
  $("composerMeta").textContent = state.wakeAlways
    ? "🌙 Спящий режим: жду «Рэйвен» из трея"
    : "Спящий режим выключен";
  if (state.wakeAlways) wakeAlwaysRun();
  else if (state.wakeStopFn) state.wakeStopFn();
  if (window.__onWakeToggle) {
    try { window.__onWakeToggle(state.wakeAlways); } catch (e) {}
  }
}

/* ---------- привязки кнопок и восстановление режима при старте ---------- */
/* Этот файл грузится ПОСЛЕ app.js: state.wakeAlways здесь уже определён,
   поэтому восстановление спящего режима живёт здесь, а не в app.js. */
(function bindVoiceButtons() {
  const mic = $("btnMic");
  if (mic) mic.onclick = () => toggleMic().catch((e) => {
    $("composerMeta").textContent = "Микрофон: " + (e.message || e);
  });
  const voice = $("btnVoice");
  if (voice) voice.onclick = () => toggleVoice();
})();

if (state.wakeAlways) {
  setTimeout(() => {
    if (!state.wakeAlways) return;
    $("btnWake").classList.add("on");
    wakeAlwaysRun();
    fetch("/api/wake_state", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on: true }) }).catch(() => {});
  }, 3000);
}
