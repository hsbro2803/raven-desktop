# -*- coding: utf-8 -*-
"""Секреты Raven в settings.json — шифрование средствами Windows (DPAPI).

CryptProtectData привязывает данные к учётной записи Windows: скопированный
в бэкап settings.json не раскрывает ключи на другой машине (честный отказ,
не утечка). Формат значения: "dpapi:<base64>". Открытый текст читается как
раньше — миграция бесшовная, при записи секреты переписываются зашифрованными.

На не-Windows (или при сбое CryptoAPI) модуль деградирует честно: защита
пропускается с записью в лог, ничего не теряется.
"""
import base64
import ctypes
import logging
import os

log = logging.getLogger("raven.secrets")

PREFIX = "dpapi:"
# ключи settings.json, которые никогда не должны лежать открытым текстом
SECRET_KEYS = ("openrouter_key", "platform_key", "tg_token", "lan_key",
               "webdav_token")

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _is_windows() -> bool:
    return os.name == "nt"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint), ("pbData", ctypes.c_void_p)]


# Прототипы обязательны: без argtypes ctypes превращает 64-битные указатели
# в 32-битные c_int и падает OverflowError на каждом вызове.
if _is_windows():
    _crypt32 = ctypes.WinDLL("crypt32")
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.c_wchar_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
        ctypes.POINTER(_DATA_BLOB)]
    _crypt32.CryptProtectData.restype = ctypes.c_int
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
        ctypes.POINTER(_DATA_BLOB)]
    _crypt32.CryptUnprotectData.restype = ctypes.c_int
    _kernel32 = ctypes.WinDLL("kernel32")
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
else:
    _crypt32 = None
    _kernel32 = None


def _protect(raw: bytes) -> bytes:
    if not _is_windows():
        raise OSError("DPAPI доступен только на Windows")
    buf_in = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), ctypes.cast(buf_in, ctypes.c_void_p))
    blob_out = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in), "Raven", None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise OSError(f"CryptProtectData failed: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def _unprotect(enc: bytes) -> bytes:
    if not _is_windows():
        raise OSError("DPAPI доступен только на Windows")
    buf_in = ctypes.create_string_buffer(enc, len(enc))
    blob_in = _DATA_BLOB(len(enc), ctypes.cast(buf_in, ctypes.c_void_p))
    blob_out = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise OSError(f"CryptUnprotectData failed: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def is_protected(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def protect_value(value: str) -> str:
    """Открытый секрет → "dpapi:…". Уже зашифрованное и пустое — как есть."""
    if not value or is_protected(value):
        return value
    try:
        return PREFIX + base64.b64encode(_protect(value.encode("utf-8"))).decode("ascii")
    except Exception as e:
        # не теряем секрет из-за сбоя CryptoAPI — просто оставляем как есть
        log.warning("не удалось зашифровать секрет (останется открытым): %s", e)
        return value


def unprotect_value(value: str) -> str:
    """"dpapi:…" → открытый текст. Чужой ключ/мусор → "" (честный отказ)."""
    if not is_protected(value):
        return value
    try:
        raw = base64.b64decode(value[len(PREFIX):], validate=True)
        return _unprotect(raw).decode("utf-8")
    except Exception as e:
        log.warning("не удалось расшифровать секрет (чужая машина/профиль?): %s", e)
        return ""


def protect_settings(settings: dict) -> dict:
    """Перед записью settings.json: секреты — за шифр, остальное как есть."""
    out = dict(settings)
    for key in SECRET_KEYS:
        v = out.get(key)
        if isinstance(v, str) and v:
            out[key] = protect_value(v)
    return out


def unprotect_settings(settings: dict) -> dict:
    """После чтения settings.json: рабочие значения для приложения."""
    out = dict(settings)
    for key in SECRET_KEYS:
        v = out.get(key)
        if isinstance(v, str) and v:
            out[key] = unprotect_value(v)
    return out
