# -*- coding: utf-8 -*-
"""Патч 2 (волна 4): health в статусе, DEL напоминаний, notifications state."""
from pathlib import Path

# ── backend.py ──
p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# health: диск/RAM/знания/XP в статус
if "disk_free_gb" not in s:
    old = '''            try:
                vision_info = vision.status()
            except Exception:
                vision_info = {"available": False, "state": "off"}
            return self._json({
                "app": APP_NAME,
                "brain": BRAIN_NAME,
                "version": state["version"],
                "backend_ok": True,
                "vision": vision_info,'''
    new = '''            try:
                vision_info = vision.status()
            except Exception:
                vision_info = {"available": False, "state": "off"}
            import shutil as _sh
            try:
                disk_free = round(_sh.disk_usage(str(artifacts_root.anchor)).free / 1e9, 1)
            except Exception:
                disk_free = -1
            try:
                import ctypes

                class _MEM(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong),
                                ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong),
                                ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong),
                                ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong),
                                ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                m = _MEM()
                m.dwLength = ctypes.sizeof(_MEM)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
                ram_load = m.dwMemoryLoad
            except Exception:
                ram_load = -1
            xp = int(store.get_meta("xp", "0"))
            return self._json({
                "app": APP_NAME,
                "brain": BRAIN_NAME,
                "version": state["version"],
                "backend_ok": True,
                "vision": vision_info,
                "disk_free_gb": disk_free,
                "ram_load": ram_load,
                "xp": xp,
                "rank": rank_of(xp),'''
    assert old in s, "status anchor"
    s = s.replace(old, new, 1)

# DELETE напоминаний
if "/api/reminders/" not in s:
    old = '''                if path.startswith("/api/knowledge/"):
                    knowledge.delete_document(int(path.split("/")[3]))
                    return self._json({"ok": True})'''
    new = '''                if path.startswith("/api/knowledge/"):
                    knowledge.delete_document(int(path.split("/")[3]))
                    return self._json({"ok": True})
                if path.startswith("/api/reminders/"):
                    store.reminders_delete(int(path.split("/")[3]))
                    return self._json({"ok": True})'''
    assert old in s, "delete anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("BACKEND_P2_OK")

# ── raven.py: notifications + XP state ──
p2 = Path(__file__).resolve().parents[1] / "raven.py"
s2 = p2.read_text("utf-8")
if '"notifications"' not in s2:
    old = '''        "pending": {},   # одобрения инструментов: id -> {event, approved}'''
    new = '''        "pending": {},   # одобрения инструментов: id -> {event, approved}
        "notifications": [],  # очередь напоминаний для UI'''
    assert old in s2, "state anchor"
    s2 = s2.replace(old, new, 1)
p2.write_text(s2, "utf-8")
print("RAVEN_P2_OK")
