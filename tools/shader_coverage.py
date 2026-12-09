"""Fail a build if any supplied fragment state has no compiled lookup.

Counts alone are insufficient: canonical aliases may share a program. Check
each state's canonical key as well as its exact key, and retain an audit report.
"""
import csv
import json
import re
from pathlib import Path
import struct
from tev_to_log import records, decode, encode, normal


def fnv64(data):
    value = 0xcbf29ce484222325
    for byte in data:
        value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return value


def check(logs, output, pipelines=None):
    output = Path(output)
    data = (output / 'shaders.idx').read_bytes()
    if len(data) < 32:
        raise ValueError('Truncated shader index')
    header = struct.unpack_from('>8I', data)
    np, nv = header[2:4]
    if header[:2] != (0x53484458, 1) or len(data) != 32 + 16 * (np + nv):
        raise ValueError('Invalid shader index')
    entries = [struct.unpack_from('>QII', data, 32 + 16 * i) for i in range(np)]
    names = (output / 'glsl/list.txt').read_text().split()
    programs = sum(name.endswith('.frag') for name in names)
    if any(index >= programs for _, index, _ in entries):
        raise ValueError('Fragment lookup points outside the generated program list')
    keys = {key for key, _, _ in entries}
    if len(keys) != len(entries):
        raise ValueError('Duplicate fragment lookup keys')
    states = set()
    inputs = {}
    for path in sorted(Path(logs).glob('*.bin')):
        found = records(str(path))
        inputs[path.name] = len(found)
        states.update(found)
    if pipelines:
        raw = Path(pipelines).read_bytes()
        at = 8
        while at < len(raw):
            if at + 4 > len(raw):
                raise ValueError('Truncated pipeline fragment state')
            size = struct.unpack_from('<I', raw, at)[0]
            if size < 4 or size > 4096 or size % 4 or at + 4 + size > len(raw):
                raise ValueError('Invalid pipeline fragment state')
            states.add(raw[at + 4:at + 4 + size])
            at += 4 + size
    missing = [f'{fnv64(state):016x}' for state in sorted(states)
               if fnv64(state) not in keys and fnv64(encode(normal(decode(state)))) not in keys]
    report = dict(version=1, input_files=inputs, distinct_input_states=len(states),
                  fragment_lookup_keys=np, fragment_programs=programs, missing=missing,
                  scope='Input-state lookup coverage, not proof of exhaustive gameplay or visual/performance equivalence')
    (output / 'shader-coverage-report.json').write_text(json.dumps(report, indent=2) + '\n')
    if missing:
        raise ValueError(f'Shader coverage regression: {len(missing)} input states lack a compiled lookup; see shader-coverage-report.json')
    print(f'Shader coverage: all {len(states)} input fragment states have compiled lookups', flush=True)
    return report

def write_geometry_report(output, runtime_log=None):
    """Rank observed geometry cost and check which variants have final GX2 lookups."""
    output = Path(output)
    raw = (output / 'shaders.idx').read_bytes()
    magic, version, np, nv = struct.unpack_from('>4I', raw)
    if (magic, version) != (0x53484458, 1) or len(raw) != 32 + 16 * (np + nv):
        raise ValueError('Invalid shader index for geometry coverage')
    keys = {key for key, _, _ in struct.iter_unpack('>QII', raw[32 + 16 * np:])}
    with (output / 'geometry-translation.tsv').open(encoding='utf-8', newline='') as source:
        rows = list(csv.DictReader(source, delimiter='\t'))
    submitted = {}
    if runtime_log and Path(runtime_log).is_file():
        pattern = re.compile(r'\[geometry-gpu\] key ([0-9a-f]{16}) draws (\d+) instances (\d+)')
        with Path(runtime_log).open(encoding='utf-8', errors='replace') as profile:
            for line in profile:
                match = pattern.search(line)
                if match:
                    key, draws, instances = match.groups()
                    previous = submitted.get(key, (0, 0))
                    submitted[key] = (previous[0] + int(draws), previous[1] + int(instances))
    for row in rows:
        if row['key'] in submitted:
            row['recorded_gpu_draws'], row['recorded_gpu_instances'] = submitted[row['key']]
        row.update(cpu_ms=float(row['cpu_ms']), vertices=int(row['vertices']), draws=int(row['draws']))
        outcome = row['translation']
        if outcome in {'generated', 'predicted_generated'}:
            outcome = 'packed' if int(row['key'], 16) in keys else 'removed_during_pack_validation'
        row['outcome'] = outcome
    rows.sort(key=lambda row: (-row['cpu_ms'], -row['vertices'], -row['draws'], row['key']))
    report = {'version': 1, 'variants': rows,
              'runtime_gpu_submissions': [
                  {'key': key, 'draws': draws, 'instances': instances}
                  for key, (draws, instances) in sorted(submitted.items())
              ]}
    (output / 'geometry-coverage-report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report
