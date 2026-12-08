#!/usr/bin/env python3
"""Summarize matched Wii U runtime windows without inventing frame percentiles.

Pass --start-frame/--end-frame for the same scene in each recording. Reports
presentation cadence, not the game's simulation rate. Screenshots and menu
activity must be excluded by the experiment operator.
"""
import argparse
import json
from pathlib import Path
import re

PACE = re.compile(r'\[pace\] (\d+) frames in (\d+) ms; max gap (\d+) us; gaps <=20/35/50/67/100/>100 ms: ((?:\d+\s*){6})')
COMPILE = re.compile(r'\[glsl\] (vertex|pixel) [0-9a-f]+ compiled in (\d+) ms(.*)')
FALLBACK = re.compile(r'\[fallback-route\] missing vertex (\d+); forced CPU (\d+); missing geometry (\d+); GPU resource limit (\d+)')

GEOMETRY = re.compile(
    r'\[geometry-hot\] key ([0-9a-f]{16}) entry (\d+) reason (\d+) vertices (\d+) draws (\d+) elapsed-ms (\d+(?:\.\d+)?) max-draw-ms (\d+(?:\.\d+)?)'
)

RENDERER_MEMORY = re.compile(
    r'\[prof\] memory the renderer holds: textures (\d+) KB, vertex cache (\d+) KB '
    r'\(\d+ buffers let go\), surfaces outside MEM1 (\d+) KB'
)

def analyze(text, start=0, end=None):
    buckets = [0]*6
    frames = milliseconds = longest = 0
    compile_ms = dict(vertex=[], pixel=[])
    routes = [0]*4
    geometry = {}
    memory_samples = 0
    peak_renderer = None
    route_rows = 0
    skipped = windows = 0
    previous_pace_frame = None
    for line in text.splitlines():
        prefix = re.match(r'\s*(\d+) ', line)
        if not prefix:
            continue
        frame = int(prefix[1])
        pace = PACE.search(line)
        # Each pace row covers the preceding interval. Never include a row
        # straddling the requested scene boundary.
        prior = previous_pace_frame
        if pace:
            previous_pace_frame = frame
        if frame < start or end is not None and frame > end:
            continue
        if pace:
            n, duration, gap = map(int, pace.group(1,2,3))
            counts = list(map(int, pace[4].split()))
            if sum(counts)!=n or duration<=0 or prior is not None and frame<=prior:
                skipped += 1
                continue
            if start and (prior is None or prior < start):
                skipped += 1
                continue
            windows += 1
            frames += n; milliseconds += duration; longest = max(longest,gap)
            buckets = [a+b for a,b in zip(buckets,counts)]
        compile = COMPILE.search(line)
        if compile and ', from the cache' not in compile[3]:
            compile_ms[compile[1]].append(int(compile[2]))
        route = FALLBACK.search(line)
        if route:
            route_rows += 1
            routes = [a+int(b) for a,b in zip(routes,route.groups())]
        memory = RENDERER_MEMORY.search(line)
        if memory:
            textures, vertices, surfaces = map(int, memory.groups())
            total = textures + vertices + surfaces
            memory_samples += 1
            if peak_renderer is None or total > peak_renderer['total_kib']:
                peak_renderer = dict(frame=frame, total_kib=total, textures_kib=textures,
                                     vertex_cache_kib=vertices, surfaces_outside_mem1_kib=surfaces)
        hotspot = GEOMETRY.search(line)
        if hotspot:
            key, entry, reason, vertices, draws, elapsed, longest_draw = hotspot.groups()
            identity = (key, int(entry), int(reason))
            row = geometry.setdefault(identity, dict(
                key=key, entry=int(entry), reason=int(reason), vertices=0, draws=0,
                elapsed_ms=0.0, max_draw_ms=0.0,
            ))
            row['vertices'] += int(vertices)
            row['draws'] += int(draws)
            row['elapsed_ms'] += float(elapsed)
            row['max_draw_ms'] = max(row['max_draw_ms'], float(longest_draw))
    geometry_rows = sorted(geometry.values(), key=lambda row: (
        -row['elapsed_ms'], -row['vertices'], -row['draws'], row['key'], row['entry'], row['reason'],
    ))
    return dict(pace_windows=windows, rejected_or_boundary_windows=skipped,
                frames=frames, measured_ms=milliseconds,
                presentations_per_second=1000*frames/milliseconds if milliseconds else None,
                max_gap_ms=longest/1000 if frames else None,
                gaps_over_50ms=sum(buckets[3:]), gaps_over_100ms=buckets[5],
                gap_buckets=buckets,
                cold_compiles={k:dict(count=len(v),max_ms=max(v,default=0),total_wall_ms=sum(v)) for k,v in compile_ms.items()},
                fallback_report_rows=route_rows,
                geometry_hotspots=geometry_rows,
                renderer_memory=dict(samples=memory_samples, peak_sample=peak_renderer),
                cpu_fallback=dict(zip(('missing_vertex','forced','missing_geometry','resource_limit'),routes)) if route_rows else None,
                warning='Presentation cadence is not simulation FPS; compile wall time may overlap rendering. No frame percentiles are inferred from buckets.')

TRACE = re.compile(r'\[frame-trace\] (wait|romfs|submit-gap|present-gap|gx-list) start=(\d+) end=(\d+)(.*)')


def trace_overlaps(text, start_frame=0, end_frame=None):
    """Join events by their console clock. Overlap alone does not prove causation."""
    events = []
    presents = []
    for line in text.splitlines():
        match = TRACE.search(line)
        if not match:
            continue
        kind, begin, end, detail = match.groups()
        begin, end = int(begin), int(end)
        if begin >= end:
            continue
        event = dict(kind=kind, start_us=begin, end_us=end, detail=detail.strip())
        if kind == 'gx-list':
            pickup = re.search(r'\bpickup=(\d+)', detail)
            if pickup and begin <= int(pickup[1]) <= end:
                event['pickup_us'] = int(pickup[1])
                event['queue_us'] = event['pickup_us'] - begin
                event['list_work_us'] = end - event['pickup_us']
                commands_done = re.search(r'\bcommands-done=(\d+)', detail)
                if commands_done and event['pickup_us'] <= int(commands_done[1]) <= end:
                    event['command_processing_us'] = int(commands_done[1]) - event['pickup_us']
                    event['list_finish_us'] = end - int(commands_done[1])
        if kind == 'present-gap':
            frame_match = re.match(r'\s*(\d+) ', line)
            if frame_match:
                frame = int(frame_match[1])
                if frame < start_frame or end_frame is not None and frame > end_frame:
                    continue
                event['frame'] = frame
            presents.append(event)
        else:
            events.append(event)
    events.sort(key=lambda event: event['start_us'])
    active = []
    next_event = 0
    for present in sorted(presents, key=lambda event: event['start_us']):
        begin, end = present['start_us'], present['end_us']
        active = [event for event in active if event['end_us'] > begin]
        while next_event < len(events) and events[next_event]['start_us'] < end:
            event = events[next_event]
            if event['end_us'] > begin:
                active.append(event)
            next_event += 1
        present['overlaps'] = [
            dict(event, overlap_us=min(end, event['end_us']) - max(begin, event['start_us']))
            for event in active if event['start_us'] < end
        ]
    return presents


def warm_ranges(presents, budget=2 << 20):
    """Rank distinct reads overlapping slow presents and emit bounded RomFS ranges."""
    candidates = {}
    for present in presents:
        for event in present['overlaps']:
            if event['kind'] != 'romfs' or event['overlap_us'] < 8000:
                continue
            read = re.search(r'offset=([0-9a-f]+) length=(\d+)', event['detail'])
            if read is None:
                continue
            begin, length = int(read[1], 16), int(read[2])
            if not 0 < length <= budget:
                continue
            intervals = candidates.setdefault((begin, begin + length), {})
            key = event['start_us'], event['end_us']
            intervals[key] = max(intervals.get(key, 0), event['overlap_us'])
    selected = []
    used = 0
    for begin, end in sorted(candidates, key=lambda span: (-sum(candidates[span].values()), span)):
        if any(begin < hi and lo < end for lo, hi in selected):
            continue
        if end - begin <= budget - used:
            selected.append((begin, end))
            used += end - begin
        if len(selected) == 128:
            break
    return sorted(selected)


def compare_screenshots(before, after):
    """Compare recorder PNGs at the same coordinates without scaling."""
    from PIL import Image, ImageChops

    with Image.open(before) as original, Image.open(after) as candidate:
        if original.size != candidate.size:
            raise ValueError(f'Screenshot sizes differ: {original.size} vs {candidate.size}')
        delta = ImageChops.difference(original.convert('RGB'), candidate.convert('RGB'))
    changed = sum(pixel != (0, 0, 0) for pixel in delta.getdata())
    return dict(width=delta.width, height=delta.height, changed_pixels=changed,
                total_pixels=delta.width * delta.height,
                max_channel_delta=max(high for _, high in delta.getextrema()))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('log',type=Path);ap.add_argument('--start-frame',type=int,default=0)
    ap.add_argument('--end-frame',type=int);ap.add_argument('--output',type=Path)
    ap.add_argument('--trace', action='store_true', help='include timestamped events overlapping each slow presentation')
    ap.add_argument('--screenshots', nargs=2, type=Path, metavar=('BEFORE', 'AFTER'))
    ap.add_argument('--warm-ranges', type=Path, help='write ROMFS preload hints for the exact ROMFS in this trace')
    args=ap.parse_args()
    if args.start_frame<0 or args.end_frame is not None and args.end_frame<args.start_frame:
        ap.error('invalid frame window')
    log = args.log.read_text(errors='replace')
    result=analyze(log,args.start_frame,args.end_frame)
    if args.trace or args.warm_ranges:
        presents = trace_overlaps(log, args.start_frame, args.end_frame)
        if args.trace:
            result['presentation_traces'] = presents
        if args.warm_ranges:
            ranges = warm_ranges(presents)
            args.warm_ranges.write_text(''.join(f'{lo:x} {hi - lo:x}\n' for lo, hi in ranges), encoding='ascii')
            result['romfs_warm_ranges'] = {'count': len(ranges), 'bytes': sum(hi - lo for lo, hi in ranges)}
    if args.screenshots:
        try:
            result['screenshot_comparison'] = compare_screenshots(*args.screenshots)
        except (OSError, ValueError) as exc:
            ap.error(str(exc))
    text=json.dumps(result,indent=2)+'\n'
    if args.output:args.output.write_text(text)
    else:print(text,end='')
if __name__=='__main__':main()
