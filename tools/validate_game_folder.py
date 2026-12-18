#!/usr/bin/env python3
"""Validate an imported Amagami game folder for the iOS port.

Usage: validate_game_folder.py <game_folder>
Checks required XP3 archives (index parses, entry count > 0 unless the
archive is known-empty) and font.ttf. Exits non-zero on any failure.
This mirrors the checks the iOS folder-picker import will run.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xp3_list import load

REQUIRED = [
    'data.xp3', 'bgm.xp3', 'se.xp3', 'sys_sound.xp3', 'sys_voice.xp3',
    'voice.xp3',  # known-empty archive, must still parse
]
for i in range(1, 7):
    for kind in ('bgimage', 'fgimage', 'scenario', 'sys_graphic', 'voice'):
        REQUIRED.append(f'EX{i}/{kind}EX{i}.xp3')
    if i >= 2:
        REQUIRED.append(f'EX{i}/imageEX{i}.xp3')
EMPTY_OK = {'voice.xp3'}


def main(folder):
    failures = []
    for rel in REQUIRED:
        path = os.path.join(folder, rel)
        if not os.path.isfile(path):
            failures.append(f'missing: {rel}')
            continue
        try:
            entries = load(path)
        except Exception as exc:  # noqa: BLE001 - report and continue
            failures.append(f'unparseable: {rel}: {exc}')
            continue
        if not entries and rel not in EMPTY_OK:
            failures.append(f'empty index: {rel}')
        else:
            print(f'ok: {rel} ({len(entries)} entries, '
                  f'{os.path.getsize(path)} bytes)')
    font = os.path.join(folder, 'font.ttf')
    if os.path.isfile(font) and os.path.getsize(font) > 0:
        print(f'ok: font.ttf ({os.path.getsize(font)} bytes)')
    else:
        failures.append('missing: font.ttf')
    # Files the port deliberately ignores; warn only if the folder looks
    # like it contains nothing but the Windows executable.
    if failures:
        print('\nFAILURES:')
        for failure in failures:
            print(' -', failure)
        return 1
    print(f'\nAll {len(REQUIRED)} archives + font present and parseable.')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
