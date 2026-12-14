"""Compare vertex preparation policies on captured draw ranges, in bytes."""
import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import re
import struct
import zlib

from mk7_romfs_hints import index_romfs


RANGE = re.compile(r'\[vertex-range\] (\d+) (\d+) ([a-fA-F0-9]+) (\d+)(?: layout (\d+) (\d+) (\d+) (\d+))?(?: pages (\d+)((?: [a-fA-F0-9]{8})*))?')
CAPTURE = re.compile(r'\[vertex-ranges\] frame (\d+) count (\d+) overflow (\d+)')
VRAM_START = 0x18000000
VRAM_END = VRAM_START + 0x600000
LINEAR_FCRAM_START = 0x20000000
LINEAR_FCRAM_END = LINEAR_FCRAM_START + 0x08000000


def captures(log):
    current = None
    with log.open(errors="replace") as lines:
        for line in lines:
            if entry := CAPTURE.search(line):
                if current:
                    yield current
                frame, count, overflow = map(int, entry.groups())
                current = (frame, count, overflow, [])
            elif current and (entry := RANGE.search(line)):
                command, epoch, address, size, stride, count, kind, upload, page_count, tokens = entry.groups()
                shape = tuple(map(int, (stride, count, kind, upload))) if stride is not None else ()
                address, size = int(address, 16), int(size)
                pages = tuple(int(token, 16) for token in (tokens or '').split())
                expected = (address % 4096 + size + 4095) // 4096
                if page_count is None or len(pages) != int(page_count) or len(pages) != expected or not all(pages):
                    pages = ()
                current[3].append((int(command), int(epoch), address, size, shape, pages))
    if current:
        yield current


def compare_ranges(draws, page_versions=None):
    """Use exact layout where available. Older traces only identify ranges."""
    first = set()
    current_epoch = set()
    prior_epoch = None
    work = Counter()
    if page_versions is None:
        page_versions = {}
    resident_bytes = sum(region[2][-1] for region in page_versions)
    peak_resident_bytes = resident_bytes
    consecutive_page_changes = Counter()
    for _, epoch, address, size, shape, pages in draws:
        if epoch != prior_epoch:
            current_epoch.clear()
            prior_epoch = epoch
        region = (address, size, shape)
        work['fresh_copy_bytes'] += size
        source_class = None
        if shape:
            work['captured_upload_bytes'] += shape[-1]
            if shape[2] == 0x80:
                source_class = 'gx2_native_fetch'
            elif shape[2] & 0x100:
                source_class = 'gx2_packed_integer'
            elif shape[2] in (0x90, 0x91):
                source_class = 'index'
            else:
                source_class = 'cpu_attribute'
                operation = 'float_repack' if shape[2] & 15 == 3 else 'integer_conversion'
                work[f'{operation}_source_bytes'] += size
                work[f'{operation}_upload_bytes'] += shape[-1]
            previous_pages = page_versions.get(region)
            if source_class == 'cpu_attribute' and operation == 'integer_conversion':
                # GX2 needs word-aligned strides. The existing 16-bit fetch
                # uses four lanes for hardware and emulator compatibility.
                packed_stride = 8 if shape[2] & 15 == 2 else 4
                packed_bytes = shape[1] * packed_stride
                components = shape[1] * (shape[2] >> 4)
                work['cpu_integer_components_fresh'] += components
                work['packed_integer_upload_bytes'] += packed_bytes
                if not pages or previous_pages != pages:
                    work['packed_integer_with_page_reuse_upload_bytes'] += packed_bytes
                    work['cpu_integer_components_after_reuse'] += components
                    work['integer_conversion_output_after_reuse'] += shape[-1]
            if pages:
                work['page_tracked_ranges'] += 1
                if previous_pages == pages:
                    work['page_reused_upload_bytes'] += shape[-1]
                    work[f'{source_class}_page_reused_upload_bytes'] += shape[-1]
                    if source_class == 'cpu_attribute':
                        work[f'{operation}_page_reused_upload_bytes'] += shape[-1]
                    consecutive_page_changes.pop(region, None)
                elif previous_pages is not None:
                    work['page_changed_upload_bytes'] += shape[-1]
                    consecutive_page_changes[region] += 1
                    if consecutive_page_changes[region] > 2:
                        work['repeated_page_change_source_bytes'] += size
                        work['repeated_page_change_upload_bytes'] += shape[-1]
                else:
                    work['page_unproven_upload_bytes'] += shape[-1]
            else:
                work['untracked_upload_bytes'] += shape[-1]
                if VRAM_START <= address < address + size <= VRAM_END:
                    page_span = (address % 4096 + size + 4095) // 4096
                    work['untracked_vram_upload_bytes'] += shape[-1]
                    if 32 < page_span <= 128:
                        work['untracked_vram_33_to_128_page_upload_bytes'] += shape[-1]
                else:
                    work['outside_vram_upload_bytes'] += shape[-1]
                consecutive_page_changes.pop(region, None)
            if pages:
                if previous_pages is None:
                    resident_bytes += shape[-1]
                    peak_resident_bytes = max(peak_resident_bytes, resident_bytes)
                page_versions[region] = pages
            elif previous_pages is not None:
                del page_versions[region]
                resident_bytes -= shape[-1]
            work[f'{source_class}_source_bytes'] += size
            work[f'{source_class}_upload_bytes'] += shape[-1]
        if region not in first:
            work['optimistic_copy_bytes'] += size
            if shape:
                work['distinct_upload_payload_bytes'] += shape[-1]
                work['largest_distinct_upload_bytes'] = max(
                    work['largest_distinct_upload_bytes'], shape[-1])
            first.add(region)
        if region not in current_epoch:
            work['global_epoch_copy_bytes'] += size
            if source_class:
                work[f'{source_class}_epoch_source_bytes'] += size
                work[f'{source_class}_epoch_upload_bytes'] += shape[-1]
            current_epoch.add(region)
    if work['page_tracked_ranges']:
        work['page_version_upload_bytes'] = work['captured_upload_bytes'] - work['page_reused_upload_bytes']
    result = dict(work, draw_ranges=len(draws), distinct_ranges=len(first))
    if draws and all(draw[4] for draw in draws):
        fresh = work['captured_upload_bytes']
        resident = fresh - work['page_reused_upload_bytes']
        # A changed or unproven source still needs a fresh GPU allocation.
        # Packed integer fetch changes that allocation's layout, so charge
        # every miss at the new stride and leave native, float and index work intact.
        result['policy_estimates'] = {
            'fresh': dict(upload_bytes=fresh,
                          cpu_integer_components=work['cpu_integer_components_fresh']),
            'resident_with_streaming_misses': dict(
                upload_bytes=resident,
                cpu_integer_components=work['cpu_integer_components_after_reuse']),
            'resident_with_packed_gpu_fetch': dict(
                upload_bytes=resident - work['integer_conversion_output_after_reuse']
                + work['packed_integer_with_page_reuse_upload_bytes'],
                cpu_integer_components=0),
        }
        result['peak_proven_resident_payload_bytes'] = peak_resident_bytes
    return result


def arc_member_at(image, archive_start, archive_size, relative_offset):
    """Identify the ARC v19 member containing a ROMFS read's start."""
    with image.open('rb') as stream:
        stream.seek(archive_start)
        header = stream.read(min(12, archive_size))
        if len(header) != 12 or not header.startswith(b'ARC\x00\x13\x00'):
            return None
        count = struct.unpack_from('<H', header, 6)[0]
        directory_size = count * 80
        if directory_size > archive_size - 12:
            return None
        directory = stream.read(directory_size)
        if len(directory) != directory_size:
            return None
        for row in range(0, directory_size, 80):
            _, compressed_size, _, offset = struct.unpack_from('<4I', directory, row + 64)
            if not 12 + directory_size <= offset <= offset + compressed_size <= archive_size:
                continue
            if offset <= relative_offset < offset + compressed_size:
                name = directory[row:row + 64].split(b'\x00', 1)[0].decode(errors='replace')
                stream.seek(archive_start + offset)
                try:
                    magic = zlib.decompressobj().decompress(stream.read(min(4096, compressed_size)), 4)
                except zlib.error:
                    magic = b''
                return dict(name=name, compressed_size=compressed_size,
                            offset=relative_offset - offset, magic=magic.hex())
    return None


def asset_and_code_map(game, offsets):
    files = index_romfs(game / 'romfs.bin')
    by_offset = sorted((start, length, name) for name, (start, length) in files.items())
    starts = [start for start, _, _ in by_offset]
    matched = {}
    for offset in offsets:
        i = bisect_right(starts, offset) - 1
        if i >= 0:
            start, length, name = by_offset[i]
            if offset < start + length:
                matched[hex(offset)] = dict(file=name, offset=offset - start, file_size=length)
                if name.lower().endswith('.arc'):
                    member = arc_member_at(game / 'romfs.bin', start, length, offset - start)
                    if member:
                        matched[hex(offset)]['arc_member'] = member
    info = json.loads((game / 'info.json').read_text())
    text = (game / 'code.bin').read_bytes()[:info['text']['size']]
    base = info['text']['addr']
    words = [word for (word,) in struct.iter_unpack('<I', text[:len(text) & ~3])]
    def mov_immediate(word):
        if word & 0x0FE00000 != 0x03A00000:
            return None
        value, rotation = word & 255, 2 * ((word >> 8) & 15)
        return ((value >> rotation) | (value << (32 - rotation))) & 0xFFFFFFFF

    # 0x000C0000 is the GSP TriggerCmdReqQueue header. This pattern finds
    # candidates for disassembly, since another service can use the same header.
    gsp_candidates = [hex(base + 4 * i) for i, word in enumerate(words)
                      if word == 0xEF000032 and
                      any(mov_immediate(previous) == 0x000C0000 for previous in words[max(0, i - 20):i])]
    return dict(program_id=info['program_id'], executable_text_bytes=len(text), gsp_trigger_candidates=gsp_candidates,
                romfs_files=len(files), common_extensions=Counter(Path(name).suffix for name in files).most_common(8),
                observed_romfs_offsets=matched)


def display_transfer_span(args):
    """Mirror the runtime's invalidation range, including scale and crop rules."""
    _, destination, input_dims, output_dims, flags = args
    in_w, in_h = input_dims & 0xFFFF, input_dims >> 16
    width, height = output_dims & 0xFFFF, output_dims >> 16
    in_format, out_format = (flags >> 8) & 7, (flags >> 12) & 7
    scale = (flags >> 24) & 3
    if flags & 8 or not all((in_w, in_h, width, height)) or max(in_format, out_format) > 4 or scale > 2:
        return None
    bytes_per_pixel = (4, 3, 2, 2, 2)[out_format]
    if flags & 5 == 5:
        destination += (in_w - width) * (height - 1) * bytes_per_pixel
        destination &= 0xFFFFFFFF
    size = (width >> bool(scale)) * (height >> (scale == 2)) * bytes_per_pixel
    return (destination, destination + size) if size else None


def texture_copy_span(args):
    """Conservative destination span, including the skipped bytes between rows."""
    _, destination, size, source_layout, destination_layout, _ = args
    size &= ~15
    source_gap = source_layout >> 16
    gap = (destination_layout >> 16) * 16
    width = (destination_layout & 0xFFFF) * 16 if gap else size
    if not size or not width or (source_gap and not (source_layout & 0xFFFF)):
        return None
    rows, last = divmod(size - 1, width)
    return destination, destination + rows * (width + gap) + last + 1


def initial_replay_registers(folder):
    state = folder / 'gpustate.bin'
    if not state.is_file():
        return {0x020: 0x12345678, 0x030: 0xFFFFFFF0, 0x034: 1}, False
    register_count = 0x300
    with state.open('rb') as stream:
        header = stream.read(8)
        if header == struct.pack('>II', 0x53504750, 1):
            endian = '>'
        elif header == struct.pack('<II', 0x53504750, 1):
            endian = '<'
        else:
            raise ValueError(f'Unsupported PICA state header in {state}')
        raw = stream.read(4 * register_count)
    if len(raw) != 4 * register_count:
        raise ValueError(f'Truncated PICA register state in {state}')
    return dict(enumerate(struct.unpack(f'{endian}{register_count}I', raw))), True


def replay_layouts(folder):
    """Decode recorded PICA register writes and inspect the fetch layout at each draw."""
    commands = (folder / 'commands.bin').read_bytes()
    regs, has_initial_state = initial_replay_registers(folder)
    counters = Counter()
    layouts = Counter()
    writes = {'fill': set(), 'transfer': set(), 'copy': set(), 'command_snapshot': set()}

    def visit_draw(indexed):
        count = regs.get(0x228, 0)
        if count > 1 << 20:
            counters['oversized_draws'] += 1
            return
        counters['indexed_draws' if indexed else 'array_draws'] += 1
        if indexed:
            wide = regs.get(0x227, 0) >> 31
            counters['u16_index_draws' if wide else 'u8_index_draws'] += 1
            counters['index_source_bytes'] += count * (2 if wide else 1)
        if any(reg not in regs for reg in (0x200, 0x201, 0x202)):
            counters['draws_missing_initial_layout'] += 1
            return
        fmt = regs[0x201] | ((regs[0x202] & 0xFFFF) << 32)
        defaults = (regs[0x202] >> 16) & 0xFFF
        base = ((regs[0x200] >> 1) & 0x0FFFFFFF) * 16
        layout = {}
        for loader in range(12):
            offset, low, high = (regs.get(0x203 + 3 * loader + i, 0) for i in range(3))
            offset &= 0x0FFFFFFF
            stride = (high >> 16) & 0xFF
            components = low | ((high & 0xFFFF) << 32)
            cursor = 0
            for channel in range(min(high >> 28, 12)):
                attr = (components >> (4 * channel)) & 15
                if attr >= 12:
                    cursor = (cursor + 3) & ~3
                    cursor += (attr - 11) * 4
                    continue
                fields = (fmt >> (4 * attr)) & 15
                format_id, elements = fields & 3, (fields >> 2) + 1
                width = (1, 1, 2, 4)[format_id]
                cursor = (cursor + width - 1) & ~(width - 1)
                if stride and not defaults & (1 << attr):
                    layout[attr] = (offset + cursor, stride, format_id, elements)
                cursor += elements * width
        if all(reg in regs for reg in (0x2B9, 0x2BB, 0x2BC)):
            inputs = (regs[0x2B9] & 15) + 1
            attributes = (regs[0x202] >> 28) + 1
            permutation = regs[0x2BB] | (regs[0x2BC] << 32)
            mapped = {(permutation >> (4 * attr)) & 15: attr if attr < attributes else -1
                      for attr in range(inputs)}
            layout = {attr: layout[attr] for attr in mapped.values() if attr in layout}
        else:
            counters['draws_missing_input_mapping'] += 1
        if not layout:
            counters['draws_without_array_layout'] += 1
            return
        layouts[(base, tuple(sorted(layout.items())))] += 1
        needs_conversion = False
        for offset, stride, format_id, elements in layout.values():
            native = (offset % 4 == 0 if format_id == 3 else
                      offset % 2 == 0 and (offset % 4) // 2 + elements <= 4 if format_id == 2 else
                      offset % 4 + elements <= 4)
            counters['native_layout_attributes' if native else 'fallback_layout_attributes'] += 1
            if not native or stride % 4:
                needs_conversion = True
        counters['draws_with_alignment_work' if needs_conversion else 'draws_with_aligned_layout'] += 1

    for line in (folder / 'ops.txt').read_text().splitlines():
        op, *fields = line.split()
        args = [int(field, 16) for field in fields]
        if op == 'fill':
            writes['fill'].add(tuple(args[:2]))
        elif op == 'transfer':
            if span := display_transfer_span(args):
                writes['transfer'].add(span)
                counters['mapped_transfer_writes'] += 1
            else:
                counters['unmapped_transfer_writes'] += 1
        elif op == 'copy':
            if span := texture_copy_span(args):
                writes['copy'].add(span)
                counters['mapped_copy_writes'] += 1
            else:
                counters['unmapped_copy_writes'] += 1
        elif op == 'cmdlist':
            address, size, offset = args
            if size:
                writes['command_snapshot'].add((address, address + size))
            data = commands[offset:offset + size]
            if len(data) != size or size % 4:
                raise ValueError('Invalid command list extent')
            words = tuple(word for (word,) in struct.iter_unpack('<I', data))
            i = 0
            while i + 1 < len(words):
                value, header = words[i:i + 2]
                register, mask = header & 0xFFFF, (header >> 16) & 15
                extra = (header >> 20) & 255
                values = (value,) + words[i + 2:i + 2 + extra]
                if len(values) != extra + 1:
                    raise ValueError('Truncated PICA register write')
                write_mask = sum(0xFF << (8 * lane) for lane in range(4) if mask & (1 << lane))
                for j, word in enumerate(values):
                    rid = register + j if header >> 31 else register
                    if rid >= 0x300:
                        continue
                    regs[rid] = (regs.get(rid, 0) & ~write_mask) | (word & write_mask)
                    if rid in (0x22E, 0x22F):
                        visit_draw(rid == 0x22F)
                    elif rid == 0x010 and regs[0x034] and not ((regs[0x010] ^ regs[0x020]) & regs[0x030]):
                        i = len(words)
                        break
                    elif rid in (0x23C, 0x23D):
                        counters['unmapped_command_jumps'] += 1
                        i = len(words)
                        break
                i += (2 + extra + 1) & ~1

    ranges_file = folder / 'vertex-copy-ranges.txt'
    overlaps = Counter()
    if ranges_file.is_file():
        for line in ranges_file.read_text().splitlines():
            address, size = line.split()
            address, size = int(address, 16), int(size)
            for kind, spans in writes.items():
                if any(address < end and address + size > start for start, end in spans):
                    overlaps[f'ranges_overlapping_a_recorded_{kind}'] += 1
                    overlaps[f'vertex_bytes_in_ranges_overlapping_{kind}'] += size
                elif size and any(address // 4096 <= (end - 1) // 4096
                                  and (address + size - 1) // 4096 >= start // 4096
                                  for start, end in spans if start < end):
                    overlaps[f'ranges_sharing_only_pages_with_{kind}'] += 1
                    overlaps[f'vertex_bytes_in_ranges_sharing_only_pages_with_{kind}'] += size
            overlaps['sampled_vertex_ranges'] += 1
    return dict(counters, **overlaps, initial_register_state=has_initial_state, distinct_configured_layouts=len(layouts),
                distinct_fill_spans=len(writes['fill']), distinct_transfer_spans=len(writes['transfer']),
                distinct_copy_spans=len(writes['copy']),
                distinct_command_snapshot_spans=len(writes['command_snapshot']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game', type=Path, help='unpacked title with code.bin, info.json and romfs.bin')
    parser.add_argument('--offset', action='append', default=[], type=lambda value: int(value, 0))
    parser.add_argument('--trace', action='append', default=[], type=Path)
    parser.add_argument('--carry-pages', action='store_true',
                        help='also model retained buffers across ordered captures from one uninterrupted run')
    parser.add_argument('--replay', action='append', default=[], type=Path)
    args = parser.parse_args()
    report = asset_and_code_map(args.game, args.offset)
    report['captures'] = []
    retained_pages = {}
    prior_frame = None
    for trace in args.trace:
        for frame, count, overflow, draws in captures(trace):
            row = dict(trace=trace.name, frame=frame, reported_count=count, overflow=overflow, parsed=len(draws))
            if not overflow and count == len(draws):
                row.update(compare_ranges(draws))
                if args.carry_pages:
                    if prior_frame is not None and frame <= prior_frame:
                        parser.error('--carry-pages requires captures in increasing order from one run')
                    row['retained_sampled_pages'] = compare_ranges(draws, retained_pages)
                    prior_frame = frame
                vram = [draw for draw in draws if VRAM_START <= draw[2] < draw[2] + draw[3] <= VRAM_END]
                linear = [draw for draw in draws
                          if LINEAR_FCRAM_START <= draw[2] < draw[2] + draw[3] <= LINEAR_FCRAM_END]
                row['tracked_vram'] = compare_ranges(vram)
                row['linear_fcram'] = compare_ranges(linear)
                row['outside_tracked_vram_bytes'] = row.get('fresh_copy_bytes', 0) - sum(draw[3] for draw in vram)
                row['hybrid_epoch_source_bytes'] = (row['outside_tracked_vram_bytes']
                                                    + row['tracked_vram'].get('global_epoch_copy_bytes', 0))
                row['hybrid_once_per_vram_range_source_bytes'] = (row['outside_tracked_vram_bytes']
                                                                  + row['tracked_vram'].get('optimistic_copy_bytes', 0))
                if draws and all(draw[4] for draw in draws):
                    # Charge every non-VRAM upload, and one VRAM upload per
                    # range and layout in each captured global write epoch.
                    tracked = row['tracked_vram']
                    outside_upload = row['captured_upload_bytes'] - tracked.get('captured_upload_bytes', 0)
                    row['hybrid_epoch_upload_bytes'] = outside_upload + sum(
                        size for name, size in tracked.items() if name.endswith('_epoch_upload_bytes')
                    )
            elif args.carry_pages:
                retained_pages.clear()
                prior_frame = None
            report['captures'].append(row)
    report['replays'] = [dict(folder=folder.name, **replay_layouts(folder)) for folder in args.replay]
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
