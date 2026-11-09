# -*- coding: utf-8 -*-
"""Распаковать PYZ из PyInstaller-архива и найти строку в модулях."""
import marshal
import struct
import sys
import zlib

pyz_path, needle = sys.argv[1], sys.argv[2].encode("utf-8")
data = open(pyz_path, "rb").read()
assert data[:4] == b"PYZ\0", "не PYZ"
toc_pos = struct.unpack("!I", data[8:12])[0]
toc = marshal.loads(data[toc_pos:])
hits = []
for name, (typ, pos, length) in toc:
    blob = data[pos:pos + length]
    try:
        mod = zlib.decompress(blob)
    except Exception:
        continue
    if needle in mod:
        hits.append(name)
print("модулей:", len(toc), "| попаданий:", len(hits))
for h in hits:
    print("  ", h)
