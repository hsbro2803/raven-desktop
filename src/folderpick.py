# -*- coding: utf-8 -*-
"""Нативный выбор папки: диалог Проводника (IFileOpenDialog) на чистом ctypes.

Слоты vtable IFileDialog определены эмпирически на этой машине (зондами в
изолированных процессах с автонажатием ОК в открытом диалоге):
  Show=3 · SetOptions=9 · GetOptions=10 · GetFolder=13 · GetResult=20
Проверено поведением: GetOptions после SetOptions возвращает установленные
флаги; GetResult до Show — катастрофический сбой, после успешного Show —
S_OK и файловая папка; GetFolder pre-show — S_OK и дефолтная (виртуальная)
папка, FILESYSPATH на ней E_INVALIDARG.
"""
import ctypes
import ctypes.wintypes as wt
import os

S_OK = 0
COINIT_APARTMENTTHREADED = 2
CLSCTX_INPROC_SERVER = 1
FOS_PICKFOLDERS = 0x20
FOS_FORCEFILESYSTEM = 0x40
FOS_NOCHANGEDIR = 0x8
SIGDN_FILESYSPATH = 0x80058000
HRESULT_FROM_WIN32_CANCELLED = 0x800704C7

SLOT_SHOW = 3
SLOT_RELEASE = 2
SLOT_SET_OPTIONS = 9
SLOT_GET_FOLDER = 13
SLOT_GET_RESULT = 20

# ВАЖНО: без FOS_FORCEFILESYSTEM — с ним на виртуальной стартовой папке
# («Этот компьютер»/Рабочий стол) кнопка ОК неактивна и диалог не закрыть
# программно; FOS_PICKFOLDERS|FOS_NOCHANGEDIR проверены зондами. Выбор
# виртуальной папки отсеивается в _path_of (нет файлового пути → None).
FOLDER_FLAGS = FOS_PICKFOLDERS | FOS_NOCHANGEDIR


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(s):
    import uuid
    u = uuid.UUID(s.strip("{}"))
    g = _GUID()
    g.Data1 = u.time_low
    g.Data2 = u.time_mid
    g.Data3 = u.time_hi_version
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


_CLSID_DIALOG = _guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")
_IID_DIALOG = _guid("{D57C7288-D4AD-4768-BE02-9D969532D960}")

ole32 = ctypes.windll.ole32
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32


def _vtbl(d):
    return ctypes.cast(
        ctypes.cast(d, ctypes.POINTER(ctypes.c_void_p)).contents,
        ctypes.POINTER(ctypes.c_void_p))


def _slot(d, i, restype, *argtypes):
    fn_t = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return ctypes.cast(_vtbl(d)[i], fn_t)


def _path_of(item):
    """IShellItem::GetDisplayName(SIGDN_FILESYSPATH) -> str | None."""
    name = ctypes.c_wchar_p()
    try:
        hr = _slot(item, 5, ctypes.HRESULT, ctypes.c_uint,
                   ctypes.POINTER(ctypes.c_wchar_p))(
            item, SIGDN_FILESYSPATH, ctypes.byref(name))
    except OSError:
        return None
    return name.value if hr == S_OK and name.value else None


def find_raven_window():
    """HWND видимого окна «Raven» (для владельца диалога). Больший по
    площади — главное окно, не помощник 136×39."""
    hits = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _l):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, buf, 64)
        if buf.value == "Raven" and user32.IsWindowVisible(hwnd):
            rect = wt.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                area = (rect.right - rect.left) * (rect.bottom - rect.top)
                hits.append((area, hwnd))
        return True

    try:
        user32.EnumWindows(cb, 0)
    except Exception:
        return None
    return max(hits)[1] if hits else None


def pick_folder(owner=None):
    """Диалог «Выбор папки» (стиль Проводника). Блокирует до выбора.

    owner — HWND окна-владельца (None: найти окно Raven самим).
    Возвращает путь или None (отмена/ошибка/COM недоступен).
    """
    if owner is None:
        try:
            owner = find_raven_window()
        except Exception:
            owner = None

    cookie = None
    try:
        cookie = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    except OSError:
        cookie = None  # уже инициализирован в этой нити

    dlg = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_DIALOG), None, CLSCTX_INPROC_SERVER,
            ctypes.byref(_IID_DIALOG), ctypes.byref(dlg))
        if hr != S_OK or not dlg.value:
            return None
        try:
            _slot(dlg, SLOT_SET_OPTIONS, ctypes.HRESULT, ctypes.c_uint)(
                dlg, FOLDER_FLAGS)
            hr_show = _slot(dlg, SLOT_SHOW, ctypes.HRESULT,
                            ctypes.c_void_p)(dlg, owner)
            if hr_show != S_OK:
                return None  # отмена (0x800704C7) или сбой
            # GetResult; fallback GetFolder (после ОК это та же папка)
            for slot in (SLOT_GET_RESULT, SLOT_GET_FOLDER):
                out = ctypes.c_void_p()
                try:
                    hr_r = _slot(dlg, slot, ctypes.HRESULT,
                                 ctypes.POINTER(ctypes.c_void_p))(
                        dlg, ctypes.byref(out))
                except OSError:
                    continue
                if hr_r == S_OK and out.value:
                    p = _path_of(out)
                    if p and os.path.isdir(p):
                        return p
            return None
        finally:
            try:
                _slot(dlg, SLOT_RELEASE, ctypes.HRESULT)(dlg)
            except OSError:
                pass
    finally:
        try:
            if cookie == S_OK:
                ole32.CoUninitialize()
        except Exception:
            pass


def drive_roots():
    r"""Список дисков вида C:\ (GetLogicalDriveStringsW)."""
    kernel32 = ctypes.windll.kernel32
    n = kernel32.GetLogicalDriveStringsW(0, None)
    if not n:
        return []
    buf = ctypes.create_unicode_buffer(n + 1)
    kernel32.GetLogicalDriveStringsW(n + 1, buf)
    # .value обрезал бы по первому \x00 — читаем весь буфер по длине
    raw = ctypes.wstring_at(buf, n)
    return [p for p in raw.split("\x00") if p]


def shell_folders():
    """Реальные пути Рабочего стола / Документов / Загрузок из реестра."""
    import winreg
    out = {}
    keys = {"desktop": "Desktop", "docs": "Personal",
            "downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows"
                            r"\CurrentVersion\Explorer\User Shell Folders") as k:
            for name, val in keys.items():
                try:
                    raw, _ = winreg.QueryValueEx(k, val)
                    out[name] = os.path.expandvars(raw)
                except OSError:
                    pass
    except OSError:
        pass
    return out
