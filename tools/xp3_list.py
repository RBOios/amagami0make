#!/usr/bin/env python3
"""List XP3 archive entries (including XP3 embedded in a Kirikiri exe).

Usage: xp3_list.py <file> [xp3_base_offset]
Prints: flags, original size, archived size, adler key, name per entry.
"""
import struct
import sys
import zlib

MAGIC = b'XP3\r\n \n\x1a\x8bg\x01'


def read_index(f, base):
    f.seek(base)
    head = f.read(19)
    if head[:11] != MAGIC:
        raise ValueError('not an XP3 archive')
    info_off = struct.unpack('<Q', head[11:19])[0]
    f.seek(base + info_off)
    flag = f.read(1)[0]
    if flag & 0x80:  # KirikiriZ-compatible extension header
        f.read(8)  # reserved / table size
        info_off = struct.unpack('<Q', f.read(8))[0]
        f.seek(base + info_off)
        flag = f.read(1)[0]
    method = flag & 0x07
    comp_size, orig_size = struct.unpack('<QQ', f.read(16))
    raw = f.read(comp_size)
    if method == 1:
        raw = zlib.decompress(raw)
    elif method != 0:
        raise ValueError(f'unknown index method {method}')
    if len(raw) != orig_size:
        raise ValueError(f'index size mismatch {len(raw)} != {orig_size}')
    return raw


def parse_entries(index):
    entries = []
    pos = 0
    while pos + 12 <= len(index):
        tag = index[pos:pos + 4]
        length = struct.unpack('<Q', index[pos + 4:pos + 12])[0]
        body = index[pos + 12:pos + 12 + length]
        if tag == b'File':
            entry = {'name': None, 'flags': 0, 'orig': 0, 'arch': 0,
                     'adler': None, 'segments': []}
            p = 0
            while p + 12 <= len(body):
                stag = body[p:p + 4]
                slen = struct.unpack('<Q', body[p + 4:p + 12])[0]
                sbody = body[p + 12:p + 12 + slen]
                if stag == b'info':
                    entry['flags'], entry['orig'], entry['arch'] = \
                        struct.unpack('<IQQ', sbody[:20])
                    nlen = struct.unpack('<H', sbody[20:22])[0]
                    entry['name'] = sbody[22:22 + nlen * 2].decode(
                        'utf-16le', 'replace')
                elif stag == b'segm':
                    for q in range(0, len(sbody) - 27, 28):
                        entry['segments'].append(
                            struct.unpack('<IQQQ', sbody[q:q + 28]))
                elif stag == b'adlr':
                    entry['adler'] = struct.unpack('<I', sbody[:4])[0]
                p += 12 + slen
            entries.append(entry)
        pos += 12 + length
    return entries


def load(path, base=0):
    with open(path, 'rb') as f:
        return parse_entries(read_index(f, base))


if __name__ == '__main__':
    path = sys.argv[1]
    base = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    for e in load(path, base):
        print(f"{e['flags']:#010x}\t{e['orig']}\t{e['arch']}\t"
              f"{(e['adler'] or 0):#010x}\t{e['name']}")
