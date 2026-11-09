# -*- coding: utf-8 -*-
"""Картинки Raven (волна 15): stable-diffusion.cpp (SD-Turbo) по требованию.

sd.exe (Vulkan) живёт в app/sd, модель — app/sd/models/*.safetensors
(SD-Turbo: 1-4 шага, 512x512). --offload-to-cpu держит веса в RAM, GPU
считает — влезает рядом с мозгом на 8 ГБ.

Пути с кириллицей sd.cpp читает нормально (проверено: и модель, и вывод).
"""
import subprocess
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


class SD:
    def __init__(self, sd_dir: Path, out_dir: Path):
        self.dir = Path(sd_dir).resolve()
        self.out_dir = Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.exe = None
        self.model = None
        self._ensure()

    def _ensure(self):
        for name in ("sd-cli.exe", "sd.exe"):
            exes = list(self.dir.glob(f"**/{name}"))
            if exes:
                self.exe = exes[0]
                break
        if self.exe is None:
            return
        models = sorted(self.models_dir().glob("*.safetensors"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
        self.model = models[0] if models else None
        # Flux Schnell (GGUF): каталог models/flux — модель + кодировщики + VAE.
        # Качество заметно выше SD-Turbo (~88 против ~65), но тяжелее и медленнее.
        self.flux_dir = self.models_dir() / "flux"
        self.flux_model = None
        self.clip_l = self.t5xxl = self.vae = None
        if self.flux_dir.is_dir():
            self.flux_model = next(iter(self.flux_dir.glob("flux*.gguf")), None)
            self.clip_l = next(iter(self.flux_dir.glob("clip_l*.safetensors")),
                               None)
            self.t5xxl = next(iter(self.flux_dir.glob("t5xxl*.gguf")), None)
            self.vae = next(iter(self.flux_dir.glob("ae*.safetensors")), None)

    def models_dir(self) -> Path:
        return self.dir / "models"

    @property
    def flux_ok(self) -> bool:
        return bool(self.exe and self.flux_model and self.clip_l
                    and self.t5xxl and self.vae)

    @property
    def ok(self) -> bool:
        return bool(self.exe and (self.flux_ok
                                  or (self.model and self.model.exists())))

    def generate(self, prompt: str, width: int = 512, height: int = 512,
                 steps: int = 0, seed: int = -1) -> dict:
        """Сгенерировать картинку. Возвращает {"path": ..., "seconds": ...}."""
        if not self.ok:
            raise RuntimeError("SD не установлен (нужен app/sd/bin/sd-cli.exe "
                               "и app/sd/models/*.safetensors)")
        prompt = " ".join(str(prompt).split())[:900]
        stamp = time.strftime("%Y%m%d_%H%M%S")
        out = self.out_dir / f"image_{stamp}.png"
        n = 1
        while out.exists():
            out = self.out_dir / f"image_{stamp}_{n}.png"
            n += 1

        if self.flux_ok:
            # Flux Schnell: 4 шага, cfg 1.0 — фирменный рецепт Schnell
            steps = steps or 4
            cmd = [
                str(self.exe),
                "-m", str(self.flux_model),
                "--clip_l", str(self.clip_l),
                "--t5xxl", str(self.t5xxl),
                "--vae", str(self.vae),
                "--vae-format", "flux",
                "-p", prompt,
                "--steps", str(steps),
                "--cfg-scale", "1.0",
                "--sampling", "euler",
                "-W", str(width), "-H", str(height),
                "-o", str(out),
                "--offload-to-cpu",         # кодировщики в RAM, VRAM не рвём
                "--vae-tiling",
            ]
        else:
            steps = steps or 4
            cmd = [
                str(self.exe),
                "-m", str(self.model),
                "-p", prompt,
                "--steps", str(steps),
                "--cfg-scale", "1.0",       # SD-Turbo: без классификатора
                "-W", str(width), "-H", str(height),
                "-o", str(out),
                "--offload-to-cpu",         # веса в RAM — VRAM хватает при мозге
                "--vae-tiling",
            ]
        if seed >= 0:
            cmd += ["--seed", str(seed)]

        t0 = time.time()
        proc = subprocess.run(
            cmd, capture_output=True, timeout=900,
            creationflags=CREATE_NO_WINDOW, cwd=str(self.exe.parent))
        dt = time.time() - t0
        if not out.exists() or out.stat().st_size < 1000:
            err = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
            raise RuntimeError(f"SD не сгенерировал: {err[-400:]}")

        return {"path": str(out), "seconds": round(dt, 1),
                "prompt": prompt}
