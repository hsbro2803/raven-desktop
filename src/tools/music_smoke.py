# -*- coding: utf-8 -*-
"""Прямая проверка конвейера музыки: MusicGen-воркер → WAV."""
import sys
import wave
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
from musicgen import MusicGen  # noqa: E402

out = SRC.parent / "_build" / "music_test.wav"
mg = MusicGen(SRC.parent / "app" / "musicgen")
res = mg.generate("lo-fi hip hop beat, warm piano, mellow", 6, out, {})
print("результат:", res)
with wave.open(str(out)) as w:
    print("длительность:", round(w.getnframes() / w.getframerate(), 1), "с,",
          w.getframerate(), "Гц")
print("=== MUSIC OK ===")
