# -*- coding: utf-8 -*-
"""Фикс области видимости: tg/mcp сервисы -> services dict -> make_handler."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# 1) в serve(): добавить в services
old = '''        "knowledge": knowledge,
        "vision": vision,
        "shots_dir": Path(data_dir) / "screenshots",
    }'''
new = '''        "knowledge": knowledge,
        "vision": vision,
        "shots_dir": Path(data_dir) / "screenshots",
        "tg": tg_service,
        "mcp": mcp,
        "tg_reply": tg_reply,
        "apply_mcp": apply_mcp,
    }'''
assert old in s, "services anchor"
s = s.replace(old, new, 1)

# 2) в make_handler(): извлечь
old2 = '''    knowledge = services["knowledge"]
    vision = services.get("vision")
    shots_dir = Path(services.get("shots_dir") or artifacts_root.parent / "screenshots")'''
new2 = '''    knowledge = services["knowledge"]
    vision = services.get("vision")
    shots_dir = Path(services.get("shots_dir") or artifacts_root.parent / "screenshots")
    tg_service = services.get("tg")
    mcp = services.get("mcp")
    tg_reply = services.get("tg_reply")
    apply_mcp = services.get("apply_mcp")'''
assert old2 in s, "handler anchor"
s = s.replace(old2, new2, 1)

p.write_text(s, "utf-8")
print("SCOPE_FIXED")
