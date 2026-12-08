from analyze_frame_timing import analyze
text='''
 100 [pace] 6 frames in 2000 ms; max gap 180000 us; gaps <=20/35/50/67/100/>100 ms: 1 1 1 1 1 1
 101 [glsl] vertex aabb compiled in 900 ms
 102 [glsl] pixel ccdd compiled in 10 ms, from the cache
 200 [pace] 6 frames in 2100 ms; max gap 160000 us; gaps <=20/35/50/67/100/>100 ms: 1 1 1 1 1 1
 201 [fallback-route] missing vertex 4; forced CPU 0; missing geometry 1; GPU resource limit 0
 202 [pace] 99 frames in 0 ms; max gap 0 us; gaps <=20/35/50/67/100/>100 ms: 1 1 1 1 1 1
'''
a=analyze(text);assert a['frames']==12 and a['measured_ms']==4100
assert a['gaps_over_50ms']==6 and a['gaps_over_100ms']==2
assert a['cold_compiles']['vertex']['count']==1 and a['cold_compiles']['pixel']['count']==0
assert a['cpu_fallback']['missing_vertex']==4 and a['rejected_or_boundary_windows']==1
b=analyze(text,150,201);assert b['frames']==0 # interval crossing scene start is excluded
assert analyze(text,100,201)['frames']==6
assert analyze('')['presentations_per_second'] is None
assert analyze('')['cpu_fallback'] is None
print('PASS: weighted frame windows, hitch buckets, cached compilation exclusion, bounded scene comparisons and malformed report rejection')

from analyze_frame_timing import trace_overlaps

trace = """
 44 [frame-trace] romfs start=12 end=68 offset=10
 45 [frame-trace] present-gap start=20 end=80 present-start=79
 46 [frame-trace] wait start=30 end=110 thread=1
 47 [frame-trace] submit-gap start=10 end=20 queued=0
 49 [frame-trace] present-gap start=80 end=130 present-start=129
"""
first, second = trace_overlaps(trace)
assert [(event['kind'], event['overlap_us']) for event in first['overlaps']] == [('romfs', 48), ('wait', 50)]
assert [(event['kind'], event['overlap_us']) for event in second['overlaps']] == [('wait', 30)]
assert trace_overlaps(trace, 45, 45) == [first]
print('PASS: shared clock overlap, out-of-order delivery, and exact interval boundaries')

geometry_log = """
 10 [geometry-hot] key 000000000000aaaa entry 1 reason 2 vertices 20 draws 2 elapsed-ms 8.500 max-draw-ms 5.100
 20 [geometry-hot] key 000000000000bbbb entry 2 reason 2 vertices 100 draws 5 elapsed-ms 9.000 max-draw-ms 3.000
 25 [geometry-hot] key 000000000000aaaa entry 1 reason 2 vertices 30 draws 3 elapsed-ms 1.000 max-draw-ms 0.500
 40 [geometry-hot] key 000000000000bbbb entry 2 reason 2 vertices 200 draws 9 elapsed-ms 30.000 max-draw-ms 8.000
"""
first, second = analyze(geometry_log, 10, 30)['geometry_hotspots']
assert (first['key'], first['draws'], first['vertices'], first['elapsed_ms'], first['max_draw_ms']) == (
    '000000000000aaaa', 5, 50, 9.5, 5.1,
)
assert second['key'] == '000000000000bbbb' and second['draws'] == 5
print('PASS: bounded geometry hotspot aggregation and ranking')

memory_log = """
 10 [prof] memory the renderer holds: textures 75 KB, vertex cache 10 KB (3 buffers let go), surfaces outside MEM1 3 KB (2 surfaces)
 20 [prof] memory the renderer holds: textures 60 KB, vertex cache 25 KB (4 buffers let go), surfaces outside MEM1 12 KB (2 surfaces)
 40 [prof] memory the renderer holds: textures 100 KB, vertex cache 10 KB (0 buffers let go), surfaces outside MEM1 20 KB (4 surfaces)
"""
memory = analyze(memory_log, 10, 30)['renderer_memory']
assert memory == {'samples': 2, 'peak_sample': {
    'frame': 20, 'total_kib': 97, 'textures_kib': 60, 'vertex_cache_kib': 25, 'surfaces_outside_mem1_kib': 12,
}}
assert analyze('')['renderer_memory']['peak_sample'] is None
print('PASS: sampled renderer memory peak and capture boundaries')

queue_trace = """
 75 [frame-trace] present-gap start=20000 end=72000 present-start=71700
 76 [frame-trace] gx-list start=17000 end=46000 pickup=39000 bytes=4096
"""
event, = trace_overlaps(queue_trace)[0]['overlaps']
assert (event['queue_us'], event['list_work_us'], event['overlap_us']) == (22000, 7000, 26000)
print('PASS: GX list queue time, work time and presentation overlap')
assert 'command_processing_us' not in event and 'list_finish_us' not in event
split_trace = queue_trace.replace('bytes=4096', 'bytes=4096 commands-done=45000')
event, = trace_overlaps(split_trace)[0]['overlaps']
assert (event['command_processing_us'], event['list_finish_us']) == (6000, 1000)
for invalid_stamp in (38999, 46001):
    malformed = split_trace.replace('commands-done=45000', f'commands-done={invalid_stamp}')
    event, = trace_overlaps(malformed)[0]['overlaps']
    assert 'command_processing_us' not in event and 'list_finish_us' not in event
print('PASS: split GX list stages, legacy compatibility, and invalid boundary rejection')
