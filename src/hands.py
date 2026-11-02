# -*- coding: utf-8 -*-
"""Руки Raven (волна 11): управление мышью и клавиатурой.

Чистый ctypes + SendInput — никаких pip-зависимостей (то, что pyautogui
делает под капотом на Windows). Все действия подтверждаются пользователем
на уровне tools_def.PERMISSIONS, координаты всегда зажимаются в границы
виртуального экрана.

Система координат — виртуальный экран (как в скриншоте через PowerShell
VirtualScreen): на одном мониторе это просто пиксели экрана, при нескольких
мониторах начало координат может быть отрицательным — скриншот и курсор
используют одно и то же пространство, так что координаты от VL-модели
накладываются напрямую.

Ограничение type_text: ввод через KEYEVENTF_UNICODE — работает в обычных
окнах и с кириллицей, но не в приложениях, читающих скан-коды (игры, RDP).
"""
import ctypes
import re
import subprocess
import time
from ctypes import wintypes
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

user32 = ctypes.WinDLL("user32", use_last_error=True)

# ---------- константы WinAPI ----------
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
WHEEL_DELTA = 120

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

MAX_TYPE_CHARS = 4000
CLICK_PAUSE = 0.03      # между нажатием и отпусканием
TYPE_PAUSE = 0.004      # между символами


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send_mouse(flags, dx=0, dy=0, data=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(dx, dy, data, flags, 0, None)
    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
        err = ctypes.get_last_error()
        raise OSError(
            f"SendInput не сработал (код {err}); вероятно, активное окно "
            "запущено с правами администратора — запусти Raven тоже от админа")


def _send_key(vk=0, scan=0, flags=0):
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.u.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
        err = ctypes.get_last_error()
        raise OSError(
            f"SendInput не сработал (код {err}); вероятно, активное окно "
            "запущено с правами администратора — запусти Raven тоже от админа")


# ---------- экран ----------
def screen_size() -> dict:
    """Границы виртуального экрана: {'x': left, 'y': top, 'w': width, 'h': height}."""
    return {
        "x": user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        "y": user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        "w": user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        "h": user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    }


def _clamp(x, y):
    b = screen_size()
    cx = min(max(int(x), b["x"]), b["x"] + b["w"] - 1)
    cy = min(max(int(y), b["y"]), b["y"] + b["h"] - 1)
    return cx, cy


def active_window_title() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def capture_screen(shots_dir) -> Path:
    """Скриншот виртуального экрана через PowerShell (как инструмент screenshot).

    Имя файла — screenshot_ГГГГММДД_ЧЧММСС.png, чтобы UI сам показал
    картинку в карточке инструмента.
    """
    shots_dir = Path(shots_dir)
    shots_dir.mkdir(parents=True, exist_ok=True)
    out = shots_dir / time.strftime("screenshot_%Y%m%d_%H%M%S.png")
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
          "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen;"
          "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height;"
          "$g = [System.Drawing.Graphics]::FromImage($bmp);"
          "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size);"
          "$bmp.Save('" + str(out).replace("\\", "/") + "',"
          "[System.Drawing.Imaging.ImageFormat]::Png)")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   check=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    return out


# ---------- мышь ----------
def move_to(x, y):
    cx, cy = _clamp(x, y)
    if not user32.SetCursorPos(cx, cy):
        raise OSError("SetCursorPos не сработал")
    return cx, cy


_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def click(x, y, button="left", double=False):
    if button not in _BUTTONS:
        raise ValueError(f"кнопка мыши: left/right/middle, а не {button!r}")
    cx, cy = move_to(x, y)
    time.sleep(0.05)
    down, up = _BUTTONS[button]
    taps = 2 if double else 1
    for i in range(taps):
        _send_mouse(down)
        time.sleep(CLICK_PAUSE)
        _send_mouse(up)
        if i < taps - 1:
            time.sleep(0.08)
    return cx, cy


def drag(x1, y1, x2, y2, button="left", steps=12):
    cx1, cy1 = move_to(x1, y1)
    time.sleep(0.05)
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    _send_mouse(down)
    time.sleep(CLICK_PAUSE)
    cx2, cy2 = _clamp(x2, y2)
    for i in range(1, steps + 1):
        xi = cx1 + (cx2 - cx1) * i // steps
        yi = cy1 + (cy2 - cy1) * i // steps
        user32.SetCursorPos(xi, yi)
        time.sleep(0.015)
    time.sleep(0.05)
    _send_mouse(up)
    return (cx1, cy1), (cx2, cy2)


def scroll(dx, dy, x=None, y=None):
    if x is not None and y is not None:
        move_to(x, y)
        time.sleep(0.05)
    if dy:
        _send_mouse(MOUSEEVENTF_WHEEL, data=int(dy) * WHEEL_DELTA)
    if dx:
        _send_mouse(MOUSEEVENTF_HWHEEL, data=int(dx) * WHEEL_DELTA)


# ---------- клавиатура ----------
# VK-коды именованных клавиш (модификаторы помечены отдельно)
MOD_VK = {"ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
          "alt": 0x12, "lalt": 0xA4, "ralt": 0xA5,
          "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
          "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C}

KEY_VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B,
          "escape": 0x1B, "space": 0x20, "spacebar": 0x20,
          "backspace": 0x08, "bksp": 0x08, "delete": 0x2E, "del": 0x2E,
          "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
          "pgup": 0x21, "pageup": 0x21, "pgdn": 0x22, "pagedown": 0x22,
          "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
          "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
          "printscreen": 0x2C, "prtsc": 0x2C, "prtscr": 0x2C,
          "menu": 0x5D, "apps": 0x5D, "pause": 0x13, "plus": 0xBB,
          "minus": 0xBD, "multiply": 0x6A, "divide": 0x6F, "decimal": 0x6E}

def _vk_for_token(tok: str):
    """(vk, нужен ли shift) для токена сочетания. Учитывает раскладку."""
    tok = tok.strip().lower()
    if not tok:
        raise ValueError("пустая клавиша в сочетании")
    if tok in MOD_VK:
        return MOD_VK[tok], False
    if tok in KEY_VK:
        return KEY_VK[tok], False
    m = re.fullmatch(r"f([1-9]|1\d|2[0-4])", tok)
    if m:
        return 0x70 + int(m.group(1)) - 1, False
    # одиночный символ. Латиница и цифры — фиксированные VK (не зависят от
    # раскладки, иначе Ctrl+S в русской раскладке не найти: VkKeyScanW вернёт -1)
    if len(tok) == 1:
        code = ord(tok)
        if ord("a") <= code <= ord("z"):
            return 0x41 + code - ord("a"), False
        if ord("A") <= code <= ord("Z"):
            return 0x41 + code - ord("A"), False
        if ord("0") <= code <= ord("9"):
            return 0x30 + code - ord("0"), False
        res = user32.VkKeyScanW(code)  # кириллица и знаки — по раскладке
        if res == -1:
            raise ValueError(f"нет клавиши для символа {tok!r} в текущей раскладке")
        vk = res & 0xFF
        shift = bool(res & 0x0100)  # старший байт: 1 = нужен Shift
        return vk, shift
    raise ValueError(f"не знаю клавишу {tok!r} (примеры: enter, ctrl+s, "
                     "alt+f4, win, ctrl+shift+esc)")


def parse_combo(combo: str):
    """Разобрать сочетание 'ctrl+s' → (модификаторы [vk], клавиши [(vk, shift)])."""
    parts = [p for p in str(combo).strip().lower().replace(" ", "").split("+") if p]
    if not parts:
        raise ValueError("пустое сочетание")
    mods, keys = [], []
    for p in parts:
        if p in MOD_VK:
            vk = MOD_VK[p]
            if vk not in mods:
                mods.append(vk)
        else:
            keys.append(_vk_for_token(p))
    if not keys:
        # только модификаторы — просто нажмём и отпустим (win, ctrl…)
        keys = [(mods.pop(0), False)] if mods else []
        mods = [m for m in mods]
    return mods, keys


def press_keys(combo: str):
    mods, keys = parse_combo(combo)
    for vk in mods:
        _send_key(vk=vk)
        time.sleep(0.03)
    for vk, need_shift in keys:
        if need_shift and 0x10 not in mods:
            _send_key(vk=0x10)
            time.sleep(0.02)
        _send_key(vk=vk)
        time.sleep(CLICK_PAUSE)
        _send_key(vk=vk, flags=KEYEVENTF_KEYUP)
        if need_shift and 0x10 not in mods:
            _send_key(vk=0x10, flags=KEYEVENTF_KEYUP)
            time.sleep(0.02)
    for vk in reversed(mods):
        _send_key(vk=vk, flags=KEYEVENTF_KEYUP)
        time.sleep(0.02)
    return combo


def type_text(text: str):
    """Печать текста как с клавиатуры (Unicode — кириллица работает)."""
    text = str(text)
    if len(text) > MAX_TYPE_CHARS:
        raise ValueError(f"текст слишком длинный ({len(text)} > {MAX_TYPE_CHARS})")
    for ch in text:
        if ch == "\n":
            _send_key(vk=0x0D)
            time.sleep(TYPE_PAUSE)
            _send_key(vk=0x0D, flags=KEYEVENTF_KEYUP)
        elif ch == "\t":
            _send_key(vk=0x09)
            time.sleep(TYPE_PAUSE)
            _send_key(vk=0x09, flags=KEYEVENTF_KEYUP)
        else:
            _send_key(scan=ord(ch), flags=KEYEVENTF_UNICODE)
            time.sleep(TYPE_PAUSE)
            _send_key(scan=ord(ch), flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
        time.sleep(TYPE_PAUSE)
    return len(text)


# ---------- зрение: найти цель на экране ----------
# Официальная формулировка grounding из cookbook Qwen2.5-VL — с ней 3B-модель
# выдаёт точные bbox в пикселях. Свободные переформулировки («If not present…»)
# ломают режим: модель начинает отвечать пустым списком.
GROUNDING_PROMPT = (
    "Locate {target} and output the bbox coordinates in JSON format."
)
GROUNDING_PROMPT_NORM = (
    "Locate {target} and output the bbox coordinates in JSON format, "
    "normalized to 0-1000."
)


def _grounding_question(vision, target: str) -> str:
    target = str(target).replace('"', "'")
    fmt = GROUNDING_PROMPT_NORM if getattr(
        vision, "grounding_normalized", False) else GROUNDING_PROMPT
    return fmt.format(target=target)


def parse_grounding(answer: str, w: int, h: int, normalized: bool = False):
    """Достать bbox из ответа VL. Возвращает (x1, y1, x2, y2, note) или None.

    Qwen2.5-VL отвечает в пикселях изображения, Qwen3-VL — в нормализованном
    0–1000 (задаётся маркер-файлом coords-normalized-0-1000 в папке модели);
    на всякий случай умеем и автоопределение нормализованного формата.
    """
    if not answer:
        return None
    text = re.sub(r"```(?:json)?|```", " ", answer)
    box = None
    m = re.search(
        r"bbox_2d\"?\s*:\s*\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,"
        r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]", text)
    if m:
        box = [float(g) for g in m.groups()]
    else:
        # любой 4-числовой массив либо пара [x, y]
        for pat in (r"\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,"
                    r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]",
                    r"\[\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\]"):
            m = re.search(pat, text)
            if m:
                box = [float(g) for g in m.groups()]
                break
    if not box:
        return None
    note = ""
    if len(box) == 2:  # точка → квадрат 1x1
        box = [box[0], box[1], box[0], box[1]]
    x1, y1, x2, y2 = box
    if normalized and max(abs(v) for v in box) <= 1000:
        x1, y1, x2, y2 = (x1 / 1000 * w, y1 / 1000 * h,
                          x2 / 1000 * w, y2 / 1000 * h)
    # выброс дальше 15% за край — модель hallucinирует, не верим
    if not all(-0.15 * lim <= v <= 1.15 * lim
               for v, lim in ((x1, w), (x2, w), (y1, h), (y2, h))):
        return None
    if not (0 <= x1 <= w and 0 <= x2 <= w and 0 <= y1 <= h and 0 <= y2 <= h):
        if max(abs(v) for v in box) <= 1000 and (w > 1100 or h > 1100):
            x1, y1, x2, y2 = (x1 / 1000 * w, y1 / 1000 * h,
                              x2 / 1000 * w, y2 / 1000 * h)
            note = "координаты были нормализованы 0–1000, пересчитаны в пиксели"
    # лёгкий вылет за край (панель задач и т.п.) — подрезаем
    x1, x2 = min(max(x1, 0), w), min(max(x2, 0), w)
    y1, y2 = min(max(y1, 0), h), min(max(y2, 0), h)
    if x1 > x2:
        x1, x2 = x2, x1
    if y1 > y2:
        y1, y2 = y2, y1
    return int(x1), int(y1), int(x2), int(y2), note


def _crop_zoom(src: Path, region, out: Path, zoom: int = 1) -> Path:
    """Вырезать фрагмент скриншота и увеличить (PowerShell System.Drawing)."""
    x0, y0, cw, ch = region
    ps = ("Add-Type -AssemblyName System.Drawing;"
          f"$src = [System.Drawing.Image]::FromFile('{str(src).replace(chr(92), '/')}');"
          f"$rect = New-Object System.Drawing.Rectangle {x0}, {y0}, {cw}, {ch};"
          f"$bmp = New-Object System.Drawing.Bitmap {cw * zoom}, {ch * zoom};"
          "$g = [System.Drawing.Graphics]::FromImage($bmp);"
          "$g.InterpolationMode = 'HighQualityBicubic';"
          f"$g.DrawImage($src, (New-Object System.Drawing.Rectangle 0,0,{cw * zoom},{ch * zoom}), $rect, 'Pixel');"
          f"$bmp.Save('{str(out).replace(chr(92), '/')}', [System.Drawing.Imaging.ImageFormat]::Png)")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   check=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    return out


def _verify_hit(target: str, vision, shot: Path, box, b: dict,
                shots_dir, normalized: bool = False) -> bool:
    """Проверка находки: locate на кропе с широким контекстом (×3).

    Контекст — главный дискриминатор: на зумнутой случайной иконке модель
    выдумывает цель, на кропе с окружением честно отвечает пустотой или
    боксом на весь кроп. Позиция ожидания считается геометрически (с учётом
    зажима у края экрана), а не «центр кропа».
    """
    x1, y1, x2, y2 = box
    bcx, bcy = (x1 + x2) / 2, (y1 + y2) / 2
    dim = max(x2 - x1, y2 - y1, 12)
    half = max(dim * 3, 60)
    half = min(half, b["w"] // 2, b["h"] // 2)
    x0 = min(max(round(bcx) - half, b["x"]), b["x"] + b["w"] - 2 * half)
    y0 = min(max(round(bcy) - half, b["y"]), b["y"] + b["h"] - 2 * half)
    cw = min(2 * half, b["x"] + b["w"] - x0)
    ch = min(2 * half, b["y"] + b["h"] - y0)
    out = Path(shots_dir) / "_verify.png"
    zoom = max(1, min(6, 900 // max(cw, ch)))
    try:
        _crop_zoom(shot, (x0, y0, cw, ch), out, zoom)
        ans = vision.describe(
            out, _grounding_question(vision, target), temp=0.1)
    except Exception:
        return True  # проверка не удалась — доверимся остальным фильтрам
    finally:
        try:
            out.unlink(missing_ok=True)
        except OSError:
            pass
    p = parse_grounding(ans, cw * zoom, ch * zoom, normalized)
    if not p:
        return False
    vx1, vy1, vx2, vy2 = p[:4]
    if (vx2 - vx1) * (vy2 - vy1) > 0.25 * (cw * zoom) * (ch * zoom):
        return False  # «нашёл» весь кроп — цели тут нет
    # ожидаемое место кандидата в координатах кропа
    ex, ey = (bcx - x0) * zoom, (bcy - y0) * zoom
    tol = max(dim * zoom, 0.3 * max(cw, ch) * zoom)
    vcx, vcy = (vx1 + vx2) / 2, (vy1 + vy2) / 2
    return abs(vcx - ex) <= tol and abs(vcy - ey) <= tol


def _in_region(box, region) -> bool:
    """Центр box внутри region c запасом 15% размеров region."""
    if not region:
        return True
    rx1, ry1, rx2, ry2 = region
    mx, my = (rx2 - rx1) * 0.15 + 5, (ry2 - ry1) * 0.15 + 5
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (rx1 - mx) <= cx <= (rx2 + mx) and (ry1 - my) <= cy <= (ry2 + my)


def _scan_fragments(vision, shot, question, frags, b, target, region,
                    shots_dir, normalized=False):
    """Прогнать список фрагментов (x0, y0, w, h, zoom), собрать кандидатов.

    Возвращает экранные bbox'ы, прошедшие регион и верификацию. Из всех
    подтверждённых вызываемая сторона выберет самый маленький — у 3B-модели
    галлюцинации почти всегда крупнее настоящей цели.
    """
    frag_path = Path(shots_dir) / "_frag.png"
    cands = []
    for x0, y0, fw, fh, zoom in frags:
        try:
            _crop_zoom(shot, (x0, y0, fw, fh), frag_path, zoom)
            ans = vision.describe(frag_path, question, temp=0.1)
        except Exception:
            continue
        p = parse_grounding(ans, fw * zoom, fh * zoom, normalized)
        if not p or (p[2] - p[0]) * (p[3] - p[1]) > 0.6 * (fw * zoom) * (fh * zoom):
            continue
        cand = (b["x"] + x0 + round(p[0] / zoom),
                b["y"] + y0 + round(p[1] / zoom),
                b["x"] + x0 + round(p[2] / zoom),
                b["y"] + y0 + round(p[3] / zoom))
        if not _in_region(cand, region):
            continue
        if _verify_hit(target, vision, shot, cand, b, shots_dir, normalized):
            cands.append(cand)
    try:
        frag_path.unlink(missing_ok=True)
    except OSError:
        pass
    return cands


def find_target(target: str, vision, shots_dir) -> dict:
    """Скриншот → VL-модель → координаты цели на экране.

    Grounding 3B-модели на полном кадре 1080p неточен: маленькую кнопку она
    теряет, а вместо неё обводит область или соседнюю иконку. Схема:
      1) полный кадр — если ответ компактный и верифицирован, это готовый
         ответ (типично для крупных элементов);
      2) иначе ответ с полного кадра — это всё равно подсказка ГДЕ искать;
      3) узкую область (панель задач) режем на сегменты с зумом, обычную —
         сканируем сеткой 3×3 фрагментов 960×540;
      4) из подтверждённых кандидатов берём самый маленький.
    """
    target = str(target or "").strip()
    if not target:
        raise ValueError("пустое описание цели")
    shot = capture_screen(shots_dir)
    b = screen_size()
    if vision is None:
        raise RuntimeError("Зрение недоступно (нет VL-модели в vision-models)")
    question = _grounding_question(vision, target)
    norm = bool(getattr(vision, "grounding_normalized", False))
    res = {"shot": str(shot), "raw": "", "screen": b}

    # два прохода по полному кадру: настоящие находки воспроизводятся,
    # галлюцинации перескакивают по иконкам — верим только согласию
    def _iou(a, c):
        ix1, iy1 = max(a[0], c[0]), max(a[1], c[1])
        ix2, iy2 = min(a[2], c[2]), min(a[3], c[3])
        inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
        union = ((a[2] - a[0]) * (a[3] - a[1])
                 + (c[2] - c[0]) * (c[3] - c[1]) - inter)
        return inter / union if union else 0.0

    full = None
    try:
        p1 = parse_grounding(vision.describe(shot, question, temp=0.1),
                             b["w"], b["h"], norm)
        p2 = parse_grounding(vision.describe(shot, question, temp=0.1),
                             b["w"], b["h"], norm)
    except Exception:
        p1 = p2 = None
    if p1 and p2 and _iou(p1[:4], p2[:4]) > 0.5:
        full = p1
        res["raw"] = "полный кадр согласился: " + str(full[:4])
    else:
        res["raw"] = (f"полный кадр разошёлся: {p1 and p1[:4]} / "
                      f"{p2 and p2[:4]}")

    def _compact(box):
        return (box and (box[2] - box[0]) <= 0.3 * b["w"]
                and (box[3] - box[1]) <= 0.3 * b["h"])

    region = None
    parsed = None
    if full and _compact(full[:4]):
        if _verify_hit(target, vision, shot, full[:4], b, shots_dir, norm):
            parsed = full[:4]
            res["raw"] = res["raw"] + " (подтверждён)"
        # компактный, но не подтверждённый ответ региону не доверяем
    elif full:
        region = full[:4]  # полоса/область — намёк, где искать
    if parsed is None:
        frags = []
        if region and (region[3] - region[1]) < 0.15 * b["h"]:
            # узкая горизонтальная полоса (панель задач) — сегменты с зумом
            rx1, ry1, rx2, ry2 = region
            ry1 = max(ry1 - 6, b["y"])
            ry2 = min(ry2 + 6, b["y"] + b["h"])
            sw = 480
            seg_h = ry2 - ry1
            zoom = max(2, min(4, 120 // max(seg_h, 1) + 1))
            xs = list(range(rx1, rx2, sw))
            if xs[-1] != rx2 - sw:
                xs.append(rx2 - sw)
            rcx = (rx1 + rx2) / 2
            xs.sort(key=lambda x: abs(x + sw / 2 - rcx))
            frags = [(x, ry1, min(sw, rx2 - x), seg_h, zoom) for x in xs]
        else:
            # сетка 3×3 с перекрытием 50%, порядок — по близости к региону
            tw, th = b["w"] // 2, b["h"] // 2
            tiles = [(x0, y0) for y0 in (0, (b["h"] - th) // 2, b["h"] - th)
                     for x0 in (0, (b["w"] - tw) // 2, b["w"] - tw)]
            if region:
                rcx, rcy = (region[0] + region[2]) / 2, (region[1] + region[3]) / 2
                tiles.sort(key=lambda t: (t[0] + tw / 2 - rcx) ** 2 +
                                         (t[1] + th / 2 - rcy) ** 2)
            frags = [(x0, y0, tw, th, 1) for x0, y0 in tiles]
        cands = _scan_fragments(vision, shot, question, frags, b, target,
                                region, shots_dir, norm)
        if cands:
            parsed = min(cands, key=lambda c: (c[2] - c[0]) * (c[3] - c[1]))
            res["raw"] += f" | кандидатов: {len(cands)}, выбран минимальный"
        else:
            parsed = None

    if parsed:
        x1, y1, x2, y2 = parsed
        cx = b["x"] + (x1 + x2) // 2
        cy = b["y"] + (y1 + y2) // 2
        res.update({"found": True, "center": (cx, cy),
                    "bbox": [x1, y1, x2, y2], "note": ""})
    else:
        res.update({"found": False, "center": None, "bbox": None, "note": ""})
    return res
