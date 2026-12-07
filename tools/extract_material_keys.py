#!/usr/bin/env python3
"""Export sampled Wii U fragment-state keys in measured GPU cost and observation frequency order."""
import argparse
from pathlib import Path
import re
import struct

from analyze_fallback_materials import describe, fnv64


def extract(log):
    gpu_ms = {}
    for line in log.splitlines():
        if b'[prof] GPU per flip:' not in line:
            continue
        for key, ms in re.findall(rb'\| shader ([0-9a-f]{8,16}) ([0-9]+\.[0-9]+) ms', line):
            key = key.zfill(16)
            gpu_ms[key] = max(gpu_ms.get(key, 0), float(ms))
    states = {}
    for match in re.finditer(rb'\[material-key\] ([0-9a-f]{16}) ([0-9a-f]+)(?=\s|$)', log):
        expected, payload = match.groups()
        key = bytes.fromhex(payload.decode('ascii'))
        if not 4 <= len(key) <= 256 or len(key) % 4 or fnv64(key).encode() != expected:
            raise ValueError(f'Corrupt material record {expected.decode()}')
        if describe(key) is not None:
            states[key] = states.get(key, 0) + 1
    if not states:
        raise ValueError('No complete shaded material records found')
    ranked = sorted(states, key=lambda key: (-gpu_ms.get(fnv64(key).encode(), 0), -states[key]))
    return b''.join(struct.pack('<I', len(key)) + key for key in ranked), len(states)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    payload, count = extract(args.log.read_bytes())
    args.output.write_bytes(payload)
    print(f'Exported {count} unique fragment states')
