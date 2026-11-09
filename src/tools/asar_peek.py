# -*- coding: utf-8 -*-
"""Мини-читалка asar (Electron): перечислить файлы / вытащить один файл.

Формат: [u32=4][u32=header_size][u32=4][u32=json_size][json][файлы...],
офсеты файлов — от 8 + header_size.
"""
import json
import struct
import sys


def read_header(path):
    with open(path, "rb") as f:
        f.seek(4)
        header_size = struct.unpack("<I", f.read(4))[0]
        f.seek(12)
        json_size = struct.unpack("<I", f.read(4))[0]
        header = json.loads(f.read(json_size).decode("utf-8", "replace"))
    return header, 8 + header_size


def walk(node, prefix=""):
    for name, child in (node.get("files") or {}).items():
        p = prefix + "/" + name
        if "files" in child:
            yield from walk(child, p)
        else:
            yield p, child.get("size", 0), child.get("offset", "0"), child.get(
                "unpacked", False)


def extract(path, inner, out):
    header, base = read_header(path)
    for p, size, offset, unpacked in walk(header):
        if p == inner:
            if unpacked:
                src = path.replace("app.asar", "app.asar.unpacked") + inner
                data = open(src, "rb").read()
            else:
                with open(path, "rb") as f:
                    f.seek(base + int(offset))
                    data = f.read(size)
            with open(out, "wb") as f:
                f.write(data)
            return size
    raise FileNotFoundError(inner)


def list_files(path, needle=""):
    header, _ = read_header(path)
    hits = [(p, s) for p, s, _, _ in walk(header)
            if needle.lower() in p.lower()]
    return sorted(hits, key=lambda x: -x[1])[:40]


if __name__ == "__main__":
    asar, cmd = sys.argv[1], sys.argv[2]
    arg = sys.argv[3] if len(sys.argv) > 3 else ""
    if cmd == "list":
        for p, s in list_files(asar, arg):
            print(f"{s:>9}  {p}")
    elif cmd == "get":
        print(extract(asar, arg, sys.argv[4]))
