#!/usr/bin/env python3
"""margin: what Margin asks of Python.

  margin.py image PATH CACHE_DIR    copy an image where Herdr can show it;
                                    prints {"file", "w", "h"}
"""
import hashlib
import json
import os
import re
import shutil
import struct
import sys


def image_size(path):
    """Width and height from the file header: PNG, GIF, JPEG, WebP, SVG."""
    with open(path, "rb") as f:
        head = f.read(64 * 1024)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", head[16:24])
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", head[6:10])
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        kind = head[12:16]
        if kind == b"VP8X":
            return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
        if kind == b"VP8L":
            b = int.from_bytes(head[21:25], "little")
            return 1 + (b & 0x3FFF), 1 + ((b >> 14) & 0x3FFF)
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", head[26:30])
            return w & 0x3FFF, h & 0x3FFF
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker, length = head[i + 1], struct.unpack(">H", head[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", head[i + 5:i + 9])
                return w, h
            i += 2 + length
    text = head.decode("utf-8", "ignore")
    if "<svg" in text:
        tag = re.search(r"<svg\b[^>]*>", text, re.S).group(0)
        num = lambda k: re.search(k + r'\s*=\s*["\']([\d.]+)(px)?["\']', tag)
        w, h = num("width"), num("height")
        if w and h:
            return round(float(w.group(1))), round(float(h.group(1)))
        vb = re.search(r'viewBox\s*=\s*["\'][\d.\s,-]*?([\d.]+)[\s,]+([\d.]+)["\']', tag)
        if vb:
            return round(float(vb.group(1))), round(float(vb.group(2)))
        return 300, 150
    return None


def image(path, cache):
    """Herdr shows images only from inside its own folder, so keep a copy
    there, named by the file's path, size and time so edits show up."""
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:16]
    ext = os.path.splitext(path)[1].lower() or ".img"
    os.makedirs(cache, exist_ok=True)
    dest = os.path.join(cache, key + ext)
    if not os.path.exists(dest):
        shutil.copyfile(path, dest + ".tmp")
        os.replace(dest + ".tmp", dest)
    size = image_size(path) or (0, 0)
    print(json.dumps({"file": key + ext, "w": size[0], "h": size[1]}))


def main(argv):
    if len(argv) == 3 and argv[0] == "image":
        image(argv[1], argv[2])
        return 0
    print(__doc__.strip(), file=sys.stderr if argv else sys.stdout)
    return 2 if argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
