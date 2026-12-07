"""Build the DLC records and level-3 RomFS images that US 3DS HOME's picker reads."""
from pathlib import Path
import struct

TITLE_ID = 0x0004008C00008F00
MAX_THEMES = 255
END = 0xFFFFFFFF


def romfs(files):
    """Pack root files and one level of folders for the HOME theme archives."""
    groups = {'': []}
    for path, data in files.items():
        parent, _, name = path.rpartition('/')
        groups.setdefault(parent, []).append((name, data))

    directories, file_entries, data = bytearray(), bytearray(), bytearray()
    dir_offsets = {}
    for name in groups:
        encoded = name.encode('utf-16le')
        dir_offsets[name] = len(directories)
        directories += bytes(24) + encoded + bytes(-len(encoded) % 4)

    file_nodes = []
    for i, (name, members) in enumerate(groups.items()):
        offset = dir_offsets[name]
        next_dir = list(dir_offsets.values())[i + 1] if i + 1 < len(groups) else END
        struct.pack_into('<6I', directories, offset, 0, next_dir if name else END,
                         next_dir if not name else END, len(file_entries) if members else END,
                         END, len(name.encode('utf-16le')))
        for j, (leaf, payload) in enumerate(members):
            encoded = leaf.encode('utf-16le')
            padding = bytes(-len(encoded) % 4)
            data += bytes(-len(data) % 16)
            file_nodes.append((len(file_entries), offset, leaf))
            sibling = len(file_entries) + 32 + len(encoded) + len(padding)
            file_entries += struct.pack('<IIQQII', offset, sibling if j + 1 < len(members) else END,
                                        len(data), len(payload), END, len(encoded))
            file_entries += encoded + padding
            data += payload

    def hash_table(metadata, nodes, link_offset):
        buckets = [END] * max(3, len(nodes) | 1)
        for offset, parent, name in nodes:
            value = parent ^ 123456789
            for (unit,) in struct.iter_unpack('<H', name.encode('utf-16le')):
                value = ((value >> 5) | ((value << 27) & END)) ^ unit
            bucket = value % len(buckets)
            struct.pack_into('<I', metadata, offset + link_offset, buckets[bucket])
            buckets[bucket] = offset
        return struct.pack(f'<{len(buckets)}I', *buckets)

    regions = (
        hash_table(directories, [(offset, 0, name) for name, offset in dir_offsets.items()], 16),
        directories, hash_table(file_entries, file_nodes, 24), file_entries,
    )
    header, offset = [0x28], 0x28
    for region in regions:
        header.extend((offset, len(region)))
        offset += len(region)
    padding = bytes(-offset % 16)
    header.append(offset + len(padding))
    return struct.pack('<10I', *header) + b''.join(regions) + padding + data


def write_catalog(destination, themes):
    """Write an isolated, complete catalog. themes maps stable indices to imported folders."""
    count = max(themes, default=0) + 1
    if count > MAX_THEMES + 1 or 0 in themes:
        raise ValueError('Invalid HOME Menu theme indices.')
    destination = Path(destination)
    destination.mkdir()
    metadata = struct.pack('<5I', 1, len(themes), count, 0x300030, 0xDEADBEEF)
    metadata += struct.pack('<14H', 0, 0, 1, 1, 2, 1, 3, 1, 4, 1, 5, 1, 6, 1)
    metadata += struct.pack('<I8H', 4, 1, 1, 1, 5, 1, 2, 1, 9)
    control_files = {'MetaDataContentHeader.bin': metadata}
    listing = bytearray(8 + count * 0xC8)
    struct.pack_into('<2I', listing, 0, 1, count)
    sizes = {}
    for index, theme in sorted(themes.items()):
        title = (theme / 'name.txt').read_text(encoding='utf-8').strip()
        label = title.encode('utf-8')[:63].decode('utf-8', errors='ignore').encode('utf-8')
        struct.pack_into('<64s128sII', listing, 8 + index * 0xC8, label, b'', index, 1)
        icon_path = theme / 'info.smdh'
        icon = icon_path.read_bytes()[0x24C0:0x36C0] if icon_path.is_file() else b''
        control_files[f'icons/{index}.icn'] = icon.ljust(0x1200, b'\0')
        files = {'body_LZ.bin': (theme / 'body_LZ.bin').read_bytes()}
        music = theme / 'bgm.bcstm'
        if music.is_file():
            files['bgm.bcstm'] = music.read_bytes()
        image = romfs(files)
        (destination / f'dlc_{index:08x}.romfs').write_bytes(image)
        sizes[index] = len(image)
    for language in ('en', 'es', 'fr', 'pt'):
        control_files[f'ContentInfoArchive_USA_{language}.bin'] = listing
    control = romfs(control_files)
    (destination / 'dlc_00000000.romfs').write_bytes(control)
    sizes[0] = len(control)
    (destination / 'dlc_contents.bin').write_bytes(b''.join(
        struct.pack('<HHIQB7x', index, 0, index, sizes.get(index, 0), 3 if index in sizes else 0)
        for index in range(count)))
    (destination / 'dlc_title.bin').write_bytes(struct.pack('<QQHHI', TITLE_ID, sum(sizes.values()), 0, 0, 0x40))
    (destination / 'dlc_ticket.bin').write_bytes(struct.pack('<QQHHI', TITLE_ID, 1, 0, 0, 0))
