# -*- coding: utf-8 -*-
"""Мини-DAW Raven: бит/трек из JSON → WAV (numpy-синтез, без зависимостей).

Идея после разбора Suno и DAW (FL Studio/Ableton/Cubase/REAPER): Suno
генерирует музыку целиком из текста (тяжёлые облака), DAW дают ручной
пошаговый секвенсор. Raven берёт середину: модель (или человек) описывает
бит КОМПАКТНЫМ JSON'ом, Raven синтезирует настоящий WAV локально.

Формат (артефакт ```beats:имя```):
{
  "bpm": 120, "bars": 2, "swing": 0.0..0.6,
  "tracks": [
    {"role": "kick",  "steps": "x..x..x...x.x...", "gain": 0.9},
    {"role": "snare", "steps": "....x.......x...", },
    {"role": "hat",   "steps": "x.x.x.x.x.x.x.xx."},
    {"role": "bass",  "notes": [[0,"A1",2],[4,"A1",1],[8,"C2",2],[12,"G1",2]]},
    {"role": "lead",  "notes": [[0,"E4",1],[2,"G4",1],[4,"A4",2]], "wave": "square"},
    {"role": "pad",   "chords": [[0,["A3","C4","E4"],8]]}
  ]
}
steps — 16 шагов на такт (x=удар, .=пауза, 2/3… = форшлаг на шаг k*0.5? нет:
только x/X и .); notes — [шаг, нота, длина в шагах]; chords — [шаг, [ноты], длина].
"""
import re
import wave

import numpy as np

SR = 32000                    # как MusicGen — 32 кГц моно
STEPS_PER_BAR = 16
NOTE_RE = re.compile(r"^([A-G])([#bB]?)(-?\d)$")

# интервалы от A4 в полутонах для имён нот
_SEMITONE = {"C": -9, "D": -7, "E": -5, "F": -4, "G": -2, "A": 0, "B": 2}


def note_freq(name: str) -> float:
    """A4=440. 'A4' → 440.0, 'C#2' → 69.3, 'Bb3' → 233.08."""
    m = NOTE_RE.match(name.strip().upper().replace("♯", "#").replace("♭", "B"))
    if not m:
        return 0.0
    letter, acc, oct_s = m.group(1), m.group(2), int(m.group(3))
    semi = _SEMITONE[letter] + (1 if acc == "#" else -1 if acc == "B" else 0)
    return 440.0 * 2.0 ** ((semi + (oct_s - 4) * 12) / 12.0)


def _osc(wave: str, freq: float, n: int) -> np.ndarray:
    t = np.arange(n) / SR
    if wave == "square":
        return np.sign(np.sin(2 * np.pi * freq * t)) * 0.6
    if wave == "sawtooth":
        return (2 * ((t * freq) % 1.0) - 1) * 0.7
    if wave == "triangle":
        return (2 * np.abs(2 * ((t * freq) % 1.0) - 1) - 1) * 0.8
    return np.sin(2 * np.pi * freq * t)


def _kick(n: int) -> np.ndarray:
    t = np.arange(n) / SR
    f = 120 * np.exp(-t * 28) + 42          # быстрый питч-дроп
    body = np.sin(2 * np.pi * np.cumsum(f) / SR)
    click = np.exp(-np.arange(n) / (SR * 0.002)) * 0.4 * np.random.randn(n) * 0.05
    return (body * np.exp(-t * 9) + click)


def _snare(n: int) -> np.ndarray:
    t = np.arange(n) / SR
    noise = np.random.randn(n) * np.exp(-t * 22)
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30) * 0.5
    return noise * 0.8 + tone


def _hat(n: int) -> np.ndarray:
    t = np.arange(n) / SR
    noise = np.random.randn(n)
    # грубый «хай-пасс»: разность соседних сэмплов
    hp = np.diff(noise, prepend=0.0)
    return hp * np.exp(-t * 60) * 0.5


_ROLES = {"kick": _kick, "snare": _snare, "hat": _hat}


def _render_track(track: str, spec: dict, step_sec: float, total_n: int,
                  rng_seed: int) -> np.ndarray:
    out = np.zeros(total_n)
    role = (spec.get("role") or track).lower()
    gain = min(1.0, max(0.05, float(spec.get("gain", 0.8))))
    wave = spec.get("wave") or ("sine" if role in ("bass", "pad") else "square")

    def put(buf: np.ndarray, start_step: float):
        i0 = int(start_step * step_sec * SR)
        if i0 >= total_n:
            return
        k = min(len(buf), total_n - i0)
        out[i0:i0 + k] += buf[:k] * gain

    if role in _ROLES:
        pat = str(spec.get("steps", ""))
        for s, ch in enumerate(pat[:STEPS_PER_BAR * 64]):
            if ch in "xX":
                n = int(step_sec * SR * (0.5 if role == "hat" else 1.2))
                put(_ROLES[role](n), s)
        return out

    if role in ("bass", "lead") and spec.get("notes"):
        for item in spec["notes"][:512]:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            step = float(item[0])
            freq = note_freq(str(item[1])) if len(item) > 1 else 0.0
            dur_steps = float(item[2]) if len(item) > 2 else 1.0
            if freq <= 0:
                continue
            n = max(int(step_sec * SR * dur_steps * 0.95), 64)
            buf = _osc(wave, freq, n)
            if role == "bass":
                buf *= np.exp(-np.linspace(0, 4.0, n))
            else:
                buf *= np.exp(-np.linspace(0, 3.0, n))
            put(buf, step)
        return out

    if role == "pad" and spec.get("chords"):
        for item in spec["chords"][:256]:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            step = float(item[0])
            chord = item[1] if isinstance(item[1], list) else [item[1]]
            dur_steps = float(item[2]) if len(item) > 2 else 8.0
            n = max(int(step_sec * SR * dur_steps), 256)
            buf = np.zeros(n)
            for nm in chord[:6]:
                f = note_freq(str(nm))
                if f > 0:
                    buf += _osc("triangle", f, n) / max(1, len(chord))
            buf *= np.exp(-np.linspace(0, 2.0, n))  # мягкая подушка
            put(buf, step)
        return out
    return out


def _norm_tracks(tracks):
    """Дорожки в едином виде: список dict'ов с role.

    Модель выдаёт варианты: [{role, steps}, …] или {kick: {…}, snare: …}
    (или даже {kick: "x..x"}), steps строкой «x..x» или массивом токенов
    ["x", " ", "x"]. Принимаем всё.
    """
    out = []
    if isinstance(tracks, dict):
        for role, spec in tracks.items():
            if isinstance(spec, dict):
                spec = dict(spec)
                spec.setdefault("role", str(role))
                out.append(spec)
            elif isinstance(spec, str):
                out.append({"role": str(role), "steps": spec})
    elif isinstance(tracks, list):
        out = [tr for tr in tracks if isinstance(tr, dict)]
    for tr in out:
        steps = tr.get("steps")
        if isinstance(steps, (list, tuple)):
            tr["steps"] = "".join(
                "x" if str(c).strip().lower() == "x" else "."
                for c in steps)
    return out


def render(spec: dict) -> tuple:
    """JSON бита → (samples float32 0..1, инфо-строка). Бросает ValueError."""
    bpm = float(spec.get("bpm", 120))
    if not 40 <= bpm <= 220:
        raise ValueError(f"bpm {bpm} вне 40..220")
    bars = int(spec.get("bars", 2))
    if not 1 <= bars <= 8:
        raise ValueError(f"bars {bars} вне 1..8")
    swing = spec.get("swing", 0.0)
    if swing and not 0 <= float(swing) <= 0.6:
        raise ValueError("swing вне 0..0.6 (пока это метка: сдвиг синтезом "
                         "не применяется)")
    tracks = _norm_tracks(spec.get("tracks") or [])
    if not tracks:
        raise ValueError("нет tracks — опиши дорожки (kick/snare/hat/bass/lead/pad)")

    step_sec = 60.0 / bpm / 4.0        # 16 шагов на такт
    total_steps = bars * STEPS_PER_BAR
    total_n = int(total_steps * step_sec * SR) + SR // 10
    mix = np.zeros(total_n)
    used = []
    for i, tr in enumerate(tracks[:8]):
        if not isinstance(tr, dict):
            continue
        mix += _render_track(f"t{i}", tr, step_sec, total_n, i)
        used.append((tr.get("role") or f"t{i}"))

    # свинг: не сдвигаем после факта (сложно), поэтому swing учитывается
    # только как пометка в мете — честно укажем в описании формата.
    peak = float(np.max(np.abs(mix)) or 0.0)
    if peak > 0.98:
        mix *= 0.98 / peak
    elif peak < 1e-6:
        raise ValueError("бит пустой: ни один шаг не попал в длину такта")
    info = f"{bpm:g} BPM · {bars} такта · дорожки: {', '.join(used)}"
    return mix.astype(np.float32), info


def write_wav(path, spec: dict) -> str:
    """Синтезировать и записать 16-бит WAV. Возвращает инфо-строку."""
    samples, info = render(spec)
    pcm = (samples * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return info


if __name__ == "__main__":
    demo = {"bpm": 100, "bars": 1, "tracks": [
        {"role": "kick", "steps": "x..x..x...x.x..."},
        {"role": "snare", "steps": "....x.......x..."},
        {"role": "hat", "steps": "x.x.x.x.x.x.x.x."},
        {"role": "bass", "notes": [[0, "A1", 4], [8, "C2", 4]]},
        {"role": "lead", "notes": [[0, "E4", 2], [4, "G4", 2], [8, "A4", 4]]},
    ]}
    print(write_wav("_build/demo_beat.wav", demo))
