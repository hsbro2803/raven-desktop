# -*- coding: utf-8 -*-
"""Чинит сломанный перенос в main.js: реальный LF внутри JS-строки → \\n."""

TARGETS = [
    r"L:\проекты\Raven\Raven Desktop\_build\desktop-shell\main.js",
    r"L:\проекты\Raven\Raven Desktop\app\Desktop\resources\app\main.js",
]
BROKEN = b'new Date().toISOString() + " " + msg + "\n"); } catch (e) {}'
FIXED = b'new Date().toISOString() + " " + msg + "\\n"); } catch (e) {}'

for p in TARGETS:
    data = open(p, "rb").read()
    if FIXED in data:
        print("уже починен:", p)
        continue
    if BROKEN in data:
        data = data.replace(BROKEN, FIXED)
        open(p, "wb").write(data)
        print("починен:", p)
    else:
        print("фрагмент не найден:", p)
