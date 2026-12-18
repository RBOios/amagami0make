#!/usr/bin/env python3
"""Generate the iOS script overlay from the user's own data.xp3.

Usage: make_overlay.py <game_folder> <output_folder>

The overlay contains patched copies of startup.tjs and system/Config.tjs
that take precedence over the archive versions at runtime:
  - startup.tjs: disable the Windows self-relaunch (-debugwin) branch
  - Config.tjs:  point the font face at the bundled Korean font and hide
                 the engine menu bar (the iOS shell draws its own sheet)

Generated files are derived from the user's game data; they are created
on-device at import time and must not be committed to a public repo.
Every replacement must match exactly once, otherwise the script fails
so a different game version is caught instead of silently mis-patched.
"""
import os
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xp3_list import load

PATCHES = {
    'startup.tjs': [
        ('.getArgument("-debugwin") != "no"', 'false'),
    ],
    'system/Config.tjs': [
        (';userFace = "ＭＳ Ｐゴシック";', ';userFace = "Pyeojin Gothic";'),
        (';fontName = "ＭＳ Ｐゴシック";', ';fontName = "Pyeojin Gothic";'),
        (';menu.visible = true;', ';menu.visible = false;'),
    ],
}


def extract_entry(xp3_path, name):
    entry = [e for e in load(xp3_path) if e['name'] == name][0]
    out = b''
    with open(xp3_path, 'rb') as f:
        for flags, off, _orig, arch in entry['segments']:
            f.seek(off)
            raw = f.read(arch)
            out += zlib.decompress(raw) if flags & 1 else raw
    return out


def main(game_folder, out_folder):
    xp3 = os.path.join(game_folder, 'data.xp3')
    for rel, replacements in PATCHES.items():
        raw = extract_entry(xp3, rel)
        if not raw.startswith(b'\xff\xfe'):
            raise SystemExit(f'{rel}: expected UTF-16LE BOM script')
        text = raw.decode('utf-16')
        for old, new in replacements:
            count = text.count(old)
            if count != 1:
                raise SystemExit(
                    f'{rel}: pattern matched {count} times, expected 1: {old}')
            text = text.replace(old, new)
            print(f'patched {rel}: {old} -> {new}')
        dest = os.path.join(out_folder, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, 'wb') as f:
            f.write(b'\xff\xfe' + text.encode('utf-16le'))
        print(f'wrote {dest}')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
