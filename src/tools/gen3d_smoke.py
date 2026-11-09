# -*- coding: utf-8 -*-
"""Смоук generate_3d через tools_def: полный путь до GLB в артефактах."""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
import tools_def  # noqa: E402
import trimesh  # noqa: E402
import triposr  # noqa: E402

ctx = {
    "settings": {},
    "conv_art": SRC.parent / "app" / "data" / "artifacts" / "smoke3d",
    "sd": None,   # без SD: даём готовую картинку-стул из репродукса
    "triposr": triposr.TripoSR(SRC.parent / "app" / "triposr"),
    "spawn_task": None,
    "notify": lambda t, x: print("уведомление:", t),
}
out = tools_def.execute_tool(
    "generate_3d", {"image_path": str(SRC.parent / "_build" / "test_chair.png"),
                    "resolution": 96}, ctx)
print(out)
glbs = list((SRC.parent / "app" / "data" / "artifacts" / "smoke3d").glob("*.glb"))
assert glbs, "GLB не появился"
m = trimesh.load(str(glbs[0]), force="mesh")
print("GLB в артефактах: вершин", len(m.vertices),
      "· треугольников", len(m.faces))
print("=== GENERATE_3D OK ===")
