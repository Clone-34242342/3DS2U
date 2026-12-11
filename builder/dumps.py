"""What a 3DS dump is, and the files a port is built from. A dump can come as .3ds/.cci (NCSD), .cxi/.app (NCCH) or .cia. This reads plain
ones; decrypt.py makes encrypted ones plain first (your converter: makerom and pyctr with your own 3DS's keys). Every part is checked against
the hashes in its own header, so a bad decryption or a damaged dump stops here instead of making a broken game. Some tools decrypt a dump
and leave its "encrypted" flags on: the hashes decide, not the flags.

A game's folder gets what tools/win/build3ds.py and the runtime read: exheader.bin, code.bin, romfs.bin (the RomFS level 3 image), exefs/<name>.bin,
info.json. An update adds its own code and exheader and update_romfs.bin, which the game lays over the base RomFS itself (SelfNCCH path type 5).
DLC adds dlc_<content index>.romfs per content and the records am:app hands out (runtime/services/misc.cpp).
Download Play's optional content 2 is retained as dlp_child.romfs, for a future service; it is not executable support."""
import hashlib
import importlib.util
import zlib
import json
import os
import shutil
import struct
import tempfile
from pathlib import Path

import decrypt

MU = 0x200
CODE_ROOM = 0x08000000 - 0x00100000  # mem::HEAP_BASE - mem::CODE_BASE (runtime/rt.h)
DEVICE_NAMES = {'con', 'prn', 'aux', 'nul', 'conin$', 'conout$'} | {f'{p}{n}' for p in ('com', 'lpt') for n in range(1, 10)}
HOME_MENU_ID = 0x0004003000008F02
HOME_MENU_WIIU_ID = 0x000500003D008F02
BUILDABLE_KINDS = ('game', 'demo', 'home')
KINDS = {0x00040000: 'game', 0x00040002: 'demo', 0x0004000E: 'update', 0x0004008C: 'dlc'}
OWNED, DOWNLOADED = 2, 1  # a DLC content's ownership bits, as am:app reports them
SIG_SIZES = {0x10000: 0x240, 0x10001: 0x140, 0x10002: 0x80, 0x10003: 0x240, 0x10004: 0x140, 0x10005: 0x80}  # signature type -> bytes, type included


class DumpError(Exception):
    pass


def u32(b, o):
    return struct.unpack_from('<I', b, o)[0]


class FileSlice:
    """part of an open file, read with pread"""
    def __init__(self, f, off, size):
        self.f, self.off, self.size = f, off, size

    def pread(self, pos, n):
        self.f.seek(self.off + pos)
        return self.f.read(max(0, min(n, self.size - pos)))


def blz_decompress(data):
    """Nintendo's backward LZ, used for the ExeFS .code section (tools/extract_game.py)"""
    if len(data) < 8:
        raise DumpError('The compressed code has no BLZ footer.')
    top_bottom, extra = struct.unpack('<II', data[-8:])
    size = len(data) + extra
    if size > CODE_ROOM:
        raise DumpError('The compressed code expands beyond the guest code region.')
    header, packed = top_bottom >> 24, top_bottom & 0xFFFFFF
    if not 8 <= header <= packed <= len(data):
        if not extra:  # MakeROM stores incompressible code followed by a zero word.
            return bytes(data)
        raise DumpError('The compressed code has invalid BLZ bounds.')
    index, stop = len(data) - header, len(data) - packed
    out = bytearray(size)
    out[:len(data)] = data
    at = len(out)
    while index > stop:
        index -= 1
        control = data[index]
        for _ in range(8):
            if index <= stop:
                break
            if control & 0x80:
                if index - 2 < stop:
                    raise DumpError('The compressed code has a truncated BLZ back-reference.')
                index -= 2
                pair = data[index] | (data[index + 1] << 8)
                count = ((pair >> 12) & 15) + 3
                back = (pair & 0x0FFF) + 3  # distance from the byte about to be written, after at -= 1
                if at - count < stop or at - 1 + back >= size:
                    raise DumpError('The compressed code has an invalid BLZ back-reference.')
                for _ in range(count):
                    at -= 1
                    out[at] = out[at + back]
            else:
                if at <= stop:
                    raise DumpError('The compressed code exceeds its BLZ bounds.')
                index -= 1
                at -= 1
                out[at] = data[index]
            control = (control << 1) & 0xFF
    if at != stop:
        raise DumpError('The code didn\'t decompress: a damaged dump.')
    return bytes(out)


class Cia:
    """A CIA's ticket, TMD and every content it holds"""
    def __init__(self, f):
        hdr = f.read(0x2020)
        hdr_size, _, _, cert_size, tik_size, tmd_size, _ = struct.unpack_from('<IHHIIII', hdr)
        bitmap = hdr[0x20:0x2020]
        al = lambda n: (n + 63) & ~63
        tik_off = al(hdr_size) + al(cert_size)
        tmd_off = tik_off + al(tik_size)
        content_off = tmd_off + al(tmd_size)
        f.seek(tik_off)
        tik = f.read(tik_size)
        self.ticket = tik[SIG_SIZES.get(struct.unpack_from('>I', tik)[0], 0x140):]
        self.ticket_size = tik_size
        f.seek(tmd_off)
        tmd = f.read(tmd_size)
        self.tmd = tmd[SIG_SIZES.get(struct.unpack_from('>I', tmd)[0], 0x140):]
        self.title_id = struct.unpack_from('>Q', self.tmd, 0x4C)[0]
        self.title_type = struct.unpack_from('>I', self.tmd, 0x54)[0]
        self.version = struct.unpack_from('>H', self.tmd, 0x9C)[0]
        self.f = f
        self.contents = []  # (content id, index, type, size, offset in the file or None if this CIA leaves it out)
        off = content_off
        for i in range(struct.unpack_from('>H', self.tmd, 0x9E)[0]):
            cid, index, ctype, size = struct.unpack_from('>IHHQ', self.tmd, 0xC4 + 64 * 36 + 0x30 * i)
            present = bitmap[index >> 3] & (0x80 >> (index & 7))
            self.contents.append((cid, index, ctype, size, off if present else None))
            if present:
                off += al(size)

    def content(self, n):
        """content n of the TMD as it's stored: plain only if the CIA was decrypted"""
        return FileSlice(self.f, self.contents[n][4], self.contents[n][3])


def plain(src, nh):
    """whether an NCCH's data is plain, whatever its flags say: the first region with a hash decides"""
    regions = [(0x200, 0x400, nh[0x160:0x180])] if u32(nh, 0x180) else []
    regions += [(u32(nh, o) * MU, u32(nh, o + 8) * MU, nh[h:h + 32]) for o, h in ((0x1A0, 0x1C0), (0x1B0, 0x1E0)) if u32(nh, o + 8)]
    return bool(regions) and hashlib.sha256(src.pread(regions[0][0], regions[0][1])).digest() == regions[0][2]


def ncch(src):
    """a plain NCCH; an encrypted one is decrypt.py's job first"""
    nh = src.pread(0, 0x200)
    if nh[0x100:0x104] != b'NCCH' or not (nh[0x18F] & 4 or plain(src, nh)):
        raise DumpError('This dump is still encrypted.')
    return src


def homebrew_metadata(stream, header):
    """Read the 3DSX segment and optional asset bounds before extraction."""
    if len(header) < 32:
        raise DumpError('The 3DSX header is truncated.')
    header_size, reloc_size, _, _, code, rodata, data, bss = struct.unpack_from('<HHIIIIII', header, 4)
    size = os.fstat(stream.fileno()).st_size
    if header_size not in (32, 44) or reloc_size != 8 or data < bss or not code or not rodata:
        raise DumpError('Unsupported 3DSX segment layout.')
    if sum((segment + 4095) & ~4095 for segment in (code, rodata, data)) > CODE_ROOM:
        raise DumpError('The 3DSX segments exceed the guest code area.')
    end = header_size + 3 * reloc_size + code + rodata + data - bss
    if end > size or len(header) < header_size + 3 * reloc_size:
        raise DumpError('The 3DSX segments are truncated.')
    end += 4 * sum(struct.unpack_from('<6I', header, header_size))
    if end > size:
        raise DumpError('The 3DSX relocations are truncated.')
    icon = None
    if header_size == 44:
        icon_at, icon_size, romfs_at = struct.unpack_from('<III', header, 32)
        if icon_size:
            if icon_size != 0x36c0 or icon_at < end or icon_at + icon_size > size:
                raise DumpError('Invalid 3DSX icon bounds.')
            stream.seek(icon_at)
            icon = stream.read(icon_size)
            if not icon.startswith(b'SMDH'):
                raise DumpError('Invalid 3DSX icon.')
        if romfs_at and not max(end, icon_at + icon_size) <= romfs_at < size:
            raise DumpError('Invalid 3DSX RomFS bounds.')
    return icon


def read_homebrew_program(dump, destination, progress, retained):
    directory = Path(os.environ.get('THREEDII_ROOT') or Path(__file__).resolve().parent.parent)
    tools_dir = directory / 'third_party' / '3dsrecomp' / 'tools'
    spec = importlib.util.spec_from_file_location('builder_3dsx_extract', tools_dir / 'extract.py')
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    dump.f.seek(0)
    try:
        extractor.extract_3dsx(dump.f.read(), destination, Path(dump.path).stem,
                              'sdmc:/3ds/' + Path(dump.path).name, unpack_romfs=False)
    except (struct.error, UnicodeError, SystemExit) as error:
        raise DumpError(f'Could not relocate the 3DSX: {error}') from None
    romfs = Path(destination) / 'romfs.bin'
    if not romfs.is_file():
        from mods import Dir, write_romfs
        write_romfs(Dir(''), None, str(romfs))
    if retained is not None:
        retained.mkdir(parents=True)
        shutil.copyfile(dump.path, retained / 'original.3dsx')
    exheader = Path(destination) / 'exheader.bin'
    ex = bytearray(exheader.read_bytes())
    for offset in (0x1c8, 0x200):
        struct.pack_into('<Q', ex, offset, dump.title_id)
    exheader.write_bytes(ex)
    info = program_info(ex)
    (Path(destination) / 'info.json').write_text(json.dumps(info, indent=1), encoding='utf-8')
    if progress:
        progress(dump.size, dump.size)
    return info


class Dump:
    """A 3DS dump: what it is, read from its headers"""
    def __init__(self, path):
        self.path = path
        self.f = open(path, 'rb')
        head = self.f.read(0x200)
        self.cia = None
        self.version = 0
        self.homebrew = head.startswith(b'3DSX')
        if self.homebrew:
            try:
                self.homebrew_icon = homebrew_metadata(self.f, head)
            except DumpError:
                self.f.close()
                raise
            self.size = os.fstat(self.f.fileno()).st_size
            identity = self.homebrew_icon[8:0x208] if self.homebrew_icon else Path(path).stem.casefold().encode()
            self.title_id = 0x000400000f000000 | ((zlib.crc32(identity) & 0xffff) << 8)
        elif len(head) >= 4 and u32(head, 0) == 0x2020:
            self.f.seek(0)
            self.cia = Cia(self.f)
            self.title_id, self.version = self.cia.title_id, self.cia.version
            if not any(c[4] is not None for c in self.cia.contents):
                raise DumpError('This CIA holds no contents.')
            self.size = sum(c[3] for c in self.cia.contents if c[4] is not None)
        elif head[0x100:0x104] == b'NCSD':
            self._offset, self.size = u32(head, 0x120) * MU, u32(head, 0x124) * MU  # partition 0: the program
            self.f.seek(self._offset)
            self.title_id = struct.unpack_from('<Q', self.f.read(0x200), 0x118)[0]
        elif head[0x100:0x104] == b'NCCH':
            self._offset, self.size = 0, u32(head, 0x104) * MU
            self.title_id = struct.unpack_from('<Q', head, 0x118)[0]
        else:
            raise DumpError('Not a 3DS file this can read (.3ds, .cci, .cxi, .app, .cia or .3dsx).')
        self.kind = 'home' if self.title_id == HOME_MENU_ID else KINDS.get(self.title_id >> 32, 'other')
        self.name, self.publisher, self.product, self.icon = None, None, None, None

    @property
    def unique(self):
        """the low half of the title id, shared by a game, its update and its DLC"""
        return self.title_id & 0xFFFFFFFF

    def program_source(self):
        """the program as it's stored: content 0 of a CIA, partition 0 of a card image"""
        if self.cia:
            return self.cia.content(next(i for i, c in enumerate(self.cia.contents) if c[4] is not None))
        return FileSlice(self.f, self._offset, self.size)

    def encrypted(self):
        """whether this needs decrypt.py first: the CIA's layer or the NCCH's is still on"""
        if self.homebrew:
            return False
        try:
            if self.kind == 'dlc' and self.cia:
                for i, (_, _, _, _, offset) in enumerate(self.cia.contents):
                    if offset is not None:
                        ncch(self.cia.content(i))
            else:
                ncch(self.program_source())
            return False
        except DumpError:
            return True

    def program(self):
        return ncch(self.program_source())

    def optional_content_source(self, index, label):
        """Read the named NCSD partition or CIA content index."""
        if self.homebrew:
            return None
        if self.cia:
            matches = [c for c in self.cia.contents if c[1] == index and c[4] is not None]
            if not matches:
                return None
            if len(matches) != 1:
                raise DumpError(f'The {label} content index is repeated.')
            _, _, _, size, off = matches[0]
        else:
            self.f.seek(0)
            head = self.f.read(0x200)
            if head[0x100:0x104] != b'NCSD':
                return None
            off, size = (u32(head, n) * MU for n in (0x120 + 8 * index, 0x124 + 8 * index))
            if not off and not size:
                return None
        if off < MU or size < MU or off + size > os.fstat(self.f.fileno()).st_size:
            raise DumpError(f'The {label} content lies outside the dump.')
        return FileSlice(self.f, off, size)

    def read_names(self):
        """name, publisher, product code and icon, from the program's header and ExeFS (decrypted on the fly if needed)"""
        if self.homebrew:
            self.name, self.product = Path(self.path).stem, 'HB-'
            smdh = self.homebrew_icon
        elif self.encrypted():
            try:
                self.product, smdh = decrypt.program_icon(self.path)
            except decrypt.DecryptError as e:
                raise DumpError(str(e)) from None
        else:
            p = self.program()
            nh = p.pread(0, 0x200)
            self.product = nh[0x150:0x160].rstrip(b'\0').decode('ascii', 'replace')
            smdh = exefs_files(p, nh, only=('icon',)).get('icon')
        if smdh and smdh[:4] == b'SMDH':
            for lang in (1, 0):  # English, else Japanese
                short = smdh[8 + lang * 0x200:8 + lang * 0x200 + 0x80].decode('utf-16-le', 'replace').split('\0')[0]
                long_ = smdh[8 + lang * 0x200 + 0x80:8 + lang * 0x200 + 0x180].decode('utf-16-le', 'replace').split('\0')[0]
                if short:
                    self.name = long_.replace('\n', ' ') if len(long_) > len(short) else short
                    self.publisher = smdh[8 + lang * 0x200 + 0x180:8 + lang * 0x200 + 0x200].decode('utf-16-le', 'replace').split('\0')[0]
                    break
            self.icon = smdh_icon(smdh)
        return self


def smdh_icon(smdh):
    """the 48x48 icon as rows of (r, g, b): 8x8 tiles of RGB565 in Morton order"""
    icon = [[(0, 0, 0)] * 48 for _ in range(48)]
    for t in range(36):
        for k in range(64):
            x = sum(((k >> (2 * b)) & 1) << b for b in range(3))
            y = sum(((k >> (2 * b + 1)) & 1) << b for b in range(3))
            v = struct.unpack_from('<H', smdh, 0x24C0 + (t * 64 + k) * 2)[0]
            icon[t // 6 * 8 + y][t % 6 * 8 + x] = ((v >> 11 & 31) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31)
    return icon


def exefs_files(p, nh, only=None):
    off, size, hashed = u32(nh, 0x1A0) * MU, u32(nh, 0x1A4) * MU, u32(nh, 0x1A8) * MU
    if not size:
        return {}
    if not MU <= hashed <= size or off < MU or off + size > p.size:
        raise DumpError('The ExeFS section lies outside its NCCH.')
    head = p.pread(off, 0x200)
    if hashlib.sha256(p.pread(off, hashed)).digest() != nh[0x1C0:0x1E0]:
        raise DumpError('The ExeFS fails its hash: a bad decryption or a damaged dump.')
    files, names = {}, set()
    for i in range(10):
        raw = head[i * 16:i * 16 + 8].rstrip(b'\0')
        if not raw:
            continue
        if any(b < 32 or b >= 127 or b in b'<>:"/\\|?*' for b in raw):
            raise DumpError('The ExeFS contains an invalid file name.')
        name = raw.decode('ascii')
        flat = name.lstrip('.').lower()
        stem = flat.partition('.')[0].rstrip()
        if not flat or stem in DEVICE_NAMES:
            raise DumpError(f'The ExeFS contains an invalid file name: {name!r}.')
        if flat in names:
            raise DumpError(f'The ExeFS contains a duplicate file name: {name!r}.')
        names.add(flat)
        if only and name not in only:
            continue
        foff, fsize = struct.unpack_from('<II', head, i * 16 + 8)
        if foff + fsize > size - MU:
            raise DumpError(f'ExeFS {name} lies outside its section.')
        if name == '.code' and fsize > CODE_ROOM:
            raise DumpError('The ExeFS code exceeds the guest code region.')
        data = p.pread(off + 0x200 + foff, fsize)
        if hashlib.sha256(data).digest() != head[0x200 - 32 * (i + 1):0x200 - 32 * i]:
            raise DumpError(f'ExeFS {name} fails its hash: a bad decryption or a damaged dump.')
        files[name] = data
    return files


def copy_romfs(p, nh, out_path, progress=None):
    """The RomFS's level 3 image (what fs reads), checked against the header's hash. Returns False if there's no RomFS."""
    off, size, hashed = u32(nh, 0x1B0) * MU, u32(nh, 0x1B4) * MU, u32(nh, 0x1B8) * MU
    if not size:
        return False
    available = min(p.size, os.fstat(p.f.fileno()).st_size - p.off)
    declared = u32(nh, 0x104) * MU
    if not MU <= declared <= available or off < MU or off + size > declared or not 0 < hashed <= size:
        raise DumpError('The RomFS section lies outside its NCCH.')
    if hashlib.sha256(p.pread(off, hashed)).digest() != nh[0x1E0:0x200]:
        raise DumpError('The RomFS fails its hash: a bad decryption or a damaged dump.')
    ivfc = p.pread(off, 0x60)
    if len(ivfc) != 0x60 or ivfc[:4] != b'IVFC':
        raise DumpError('The RomFS has no IVFC header.')
    block_bits = u32(ivfc, 0x4C)
    if block_bits > 31:
        raise DumpError('The RomFS block size is invalid.')
    block = 1 << block_bits
    l3_size = struct.unpack_from('<Q', ivfc, 0x44)[0]
    l3_off = off + ((0x60 + u32(ivfc, 8) + block - 1) & ~(block - 1))
    if l3_off > off + size or l3_size > off + size - l3_off:
        raise DumpError('The RomFS level 3 image lies outside its section.')
    tmp = out_path + '.part'
    try:
        with open(tmp, 'wb') as o:
            done = 0
            while done < l3_size:
                n = min(8 << 20, l3_size - done)
                data = p.pread(l3_off + done, n)
                if len(data) != n:
                    raise DumpError('The RomFS ended before its declared size.')
                o.write(data)
                done += n
                if progress:
                    progress(done, l3_size)
        os.replace(tmp, out_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return True


def copy_dlp(dump, out_dir):
    """Preserve DLP's opaque RomFS for a future service, not working Download Play.

    Checks the NCCH envelope, RomFS superblock hash and image bounds, not the full
    IVFC tree or the inner child CIA. A future distributor must validate that child.
    """
    return copy_optional_romfs(dump, 2, 'Download Play', out_dir, 'dlp_child.romfs')


def copy_manual(dump, out_dir):
    """Preserve the electronic manual from content index 1, when present."""
    return copy_optional_romfs(dump, 1, 'electronic manual', out_dir, 'manual.romfs')


def copy_optional_romfs(dump, index, label, out_dir, filename):
    p = dump.optional_content_source(index, label)
    if p is None:
        return False
    output = os.path.join(out_dir, filename)
    try:
        p = ncch(p)
    except DumpError:
        with tempfile.TemporaryDirectory(prefix='.content-', dir=out_dir) as tmp:
            path = os.path.join(tmp, 'content.ncch')
            decrypt._full_decrypted(dump.path, index, path)
            with open(path, 'rb') as f:
                p = ncch(FileSlice(f, 0, os.fstat(f.fileno()).st_size))
                return copy_romfs(p, p.pread(0, MU), output)
    return copy_romfs(p, p.pread(0, MU), output)


def ncch_logo(p, header):
    """Read the optional launch logo stored outside the ExeFS."""
    offset, size = (u32(header, at) * MU for at in (0x198, 0x19C))
    if not size:
        return None
    if offset < MU or offset + size > min(p.size, u32(header, 0x104) * MU):
        raise DumpError('The launch logo lies outside its NCCH.')
    logo = p.pread(offset, size)
    if len(logo) != size or hashlib.sha256(logo).digest() != header[0x130:0x150]:
        raise DumpError('The NCCH launch logo fails its hash.')
    return logo


def extract_program(dump, out_dir, progress=None, romfs_name='romfs.bin', *, preserve_program=None):
    """A game's or an update's program, from a plain dump, into out_dir. Returns the info written to info.json."""
    if getattr(dump, 'homebrew', False):
        return read_homebrew_program(dump, out_dir, progress, preserve_program)
    p = dump.program()
    nh = p.pread(0, 0x200)
    ex = p.pread(0x200, 0x800)
    if hashlib.sha256(ex[:0x400]).digest() != nh[0x160:0x180]:
        raise DumpError('The extended header fails its hash: a bad decryption or a damaged dump.')
    files = exefs_files(p, nh)
    if '.code' not in files:
        raise DumpError('This program has no code (.code missing from its ExeFS).')
    code = blz_decompress(files['.code']) if ex[0xD] & 1 else files['.code']
    text, rodata, data = (struct.unpack_from('<III', ex, o) for o in (0x10, 0x20, 0x30))
    if len(code) < (text[1] + rodata[1]) * 0x1000 + data[2]:
        raise DumpError('The code is shorter than its own layout says.')
    logo = ncch_logo(p, nh) if not any(name.lstrip('.').lower() == 'logo' for name in files) else None
    os.makedirs(os.path.join(out_dir, 'exefs'), exist_ok=True)
    if logo is not None:
        Path(out_dir, 'exefs', 'logo.bin').write_bytes(logo)
    for name, d in files.items():
        if name != '.code':
            with open(os.path.join(out_dir, 'exefs', name.lstrip('.') + '.bin'), 'wb') as o:
                o.write(d)
    with open(os.path.join(out_dir, 'code.bin'), 'wb') as o:
        o.write(code)
    with open(os.path.join(out_dir, 'exheader.bin'), 'wb') as o:
        o.write(ex)
    if preserve_program is not None:
        preserve_program.mkdir(parents=True)
        (preserve_program / 'exheader.bin').write_bytes(ex)
        (preserve_program / 'code.bin').write_bytes(code)
        # Preserve the original ExeFS payloads, including .code before BLZ decompression.
        exefs = preserve_program / 'exefs'
        exefs.mkdir()
        for index, (name, payload) in enumerate(sorted(files.items())):
            (exefs / f'{index:02d}.bin').write_bytes(payload)
        (preserve_program / 'exefs.json').write_text(json.dumps(sorted(files)), encoding='utf-8')
    copy_romfs(p, nh, os.path.join(out_dir, romfs_name), progress)
    info = program_info(ex)
    with open(os.path.join(out_dir, 'info.json'), 'w') as o:
        json.dump(info, o, indent=1)
    return info


def program_info(ex):
    """info.json from an extended header, as tools/extract_game.py writes it (mods.py rewrites it after a mod changes the header)"""
    text, rodata, data = (struct.unpack_from('<III', ex, o) for o in (0x10, 0x20, 0x30))
    return {
        'program_id': '%016X' % struct.unpack_from('<Q', ex, 0x200)[0],
        'text': {'addr': text[0], 'size': text[2], 'pages': text[1]},
        'rodata': {'addr': rodata[0], 'size': rodata[2], 'pages': rodata[1]},
        'data': {'addr': data[0], 'size': data[2], 'pages': data[1]},
        'bss': u32(ex, 0x3C),
        'stack': u32(ex, 0x1C),
    }


def title_info(dump):
    """am:app's title info: title id, size, version, type"""
    return struct.pack('<QQHHI', dump.title_id, dump.size, dump.version, 0, dump.cia.title_type if dump.cia else 0x40)


def add_update(update, plain_update, game_dir, progress=None, *, preserve_program=None):
    """The update's code, exheader and ExeFS in place of the base's, and its RomFS beside the base's. update is the dump as given (for its
    version), plain_update a plain copy of it (the same dump if it was plain already)."""
    info = extract_program(plain_update, game_dir, progress, romfs_name='update_romfs.bin', preserve_program=preserve_program)
    with open(os.path.join(game_dir, 'update_title.bin'), 'wb') as o:
        o.write(title_info(update))
    return info


def add_dlc(dlc, sources, game_dir, progress=None):
    """Every content the DLC's CIA holds, as RomFS images, and the records am:app reads. sources: content index -> a plain NCCH (a file
    path) for each content in the CIA. Returns how many contents came out."""
    if not dlc.cia:
        raise DumpError('DLC comes as a CIA: this one is another kind of file.')
    records, n = [], 0
    for i, (cid, index, ctype, size, off) in enumerate(dlc.cia.contents):
        owned = 0
        if index in sources:
            with open(sources[index], 'rb') as f:
                p = ncch(FileSlice(f, 0, os.path.getsize(sources[index])))
                if copy_romfs(p, p.pread(0, 0x200), os.path.join(game_dir, f'dlc_{index:08x}.romfs')):
                    owned, n = OWNED | DOWNLOADED, n + 1
        records.append(struct.pack('<HHIQB7x', index, ctype, cid, size, owned))
        if progress:
            progress(i + 1, len(dlc.cia.contents))
    t = dlc.cia.ticket
    with open(os.path.join(game_dir, 'dlc_contents.bin'), 'wb') as o:
        o.write(b''.join(records))
    with open(os.path.join(game_dir, 'dlc_title.bin'), 'wb') as o:
        o.write(title_info(dlc))
    with open(os.path.join(game_dir, 'dlc_ticket.bin'), 'wb') as o:
        o.write(struct.pack('<QQHHI', dlc.title_id, struct.unpack_from('>Q', t, 0x90)[0], struct.unpack_from('>H', t, 0xA6)[0], 0, dlc.cia.ticket_size))
    return n


def plain_dlc_sources(dlc, work_dir):
    """a plain DLC CIA's contents as files, for add_dlc: {content index: path}"""
    out = {}
    for i, (cid, index, ctype, size, off) in enumerate(dlc.cia.contents):
        if off is not None:
            out[index] = os.path.join(work_dir, f'dlc_content_{index:08x}.ncch')
            src = dlc.cia.content(i)
            with open(out[index], 'wb') as o:
                for at in range(0, size, 8 << 20):
                    o.write(src.pread(at, 8 << 20))
    return out


SYSTEM_ARCHIVES = ('0004009b00010202', '0004009b00010402', '0004009b00014002', '0004009b00014102', '0004009b00014202', '0004009b00014302', '000400db00010302')


ESSENTIAL_ARCHIVES = ('0004009b00010202', '0004009b00014002')  # the Mii data, without which Mii games stop (Miitopia, Nov 9), and the shared font
ARCHIVE_NAMES = {'0004009b00010202': 'the Mii data', '0004009b00010402': 'the list of regions', '000400db00010302': 'the bad-word list'}  # the others are fonts
NAND_ID = '00000000000000000000000000000000'


def archives_named(code):
    """The system archives a game's code names. A game mounts one by its title ID, which lies in the code as two words side by side, in
    either order; the shared font isn't found this way, as games ask the system for it. Tomodachi Life mounts the bad-word list as it
    starts and stops when it isn't there: three testers' builds did (2026-11-10 to 12), made from GodMode9's copy of title/0004009b alone,
    which never holds it (it's title/000400db)."""
    return [t for t in SYSTEM_ARCHIVES
            if any(struct.pack('<II', *pair) in code for pair in ((int(t[8:], 16), int(t[:8], 16)), (int(t[:8], 16), int(t[8:], 16))))]


def have_system_archives(folder, required=ESSENTIAL_ARCHIVES):
    return all(os.path.isfile(p) and is_romfs(p) for p in (os.path.join(folder, t + '.romfs') for t in required))


def install_system_fallbacks(out_dir, required, root=None):
    """Supply redistributable archives only where a valid user copy is absent."""
    bundled = {'0004009b00010402'}
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    installed = []
    for tid in required:
        if tid not in bundled: continue
        dst = os.path.join(out_dir, tid + '.romfs')
        if os.path.isfile(dst) and is_romfs(dst): continue
        src = os.path.join(root, 'third_party', 'system_archives', tid + '.romfs')
        if not os.path.isfile(src) or not is_romfs(src):
            raise DumpError('The bundled open-source country list is missing or damaged. Reinstall the Builder.')
        os.makedirs(out_dir, exist_ok=True)
        shutil.copyfile(src, dst + '.part')
        os.replace(dst + '.part', dst)
        installed.append(tid)
    return installed


def nand_titles(folder):
    """The title folder of a 3DS NAND in what the user points at: an emulator's user folder (Azahar's and Citra's user/nand/<32 zeros>/title,
    or a copy of one by any name), the nand folder in it, the title folder of a NAND dumped from a 3DS, or the 0004009b and 000400db folders
    GodMode9 copies off a 3DS (title in CTRNAND): either of them, or the folder holding them. None if there's none."""
    kinds = {t[:8] for t in SYSTEM_ARCHIVES}
    if os.path.basename(os.path.normpath(folder)).lower() in kinds:
        folder = os.path.dirname(os.path.normpath(folder))
    for sub in (('nand', NAND_ID, 'title'), (NAND_ID, 'title'), ('title',), ('user', 'nand', NAND_ID, 'title'),
                ('user_directory', 'nand', NAND_ID, 'title'), ()):
        p = os.path.join(folder, *sub)
        if any(os.path.isdir(os.path.join(p, k)) for k in kinds):
            return p
    return None


def installed_programs(folder, *, unreadable_home=None):
    """Find executable NCCHs in an extracted NAND or emulator SD title tree."""
    root = Path(folder)
    title_roots = (root, root / 'title', root / NAND_ID / 'title',
                   root / 'nand' / NAND_ID / 'title', root / 'sdmc' / 'title')
    for nand in (root, root / 'nand'):
        title_roots += tuple(path for path in nand.glob('*/title')
                             if len(path.parent.name) == 32 and all(c in '0123456789abcdefABCDEF' for c in path.parent.name))
    for sd in (root, root / 'sdmc'):
        title_roots += tuple((sd / 'Nintendo 3DS').glob('*/*/title'))
    for titles in dict.fromkeys(title_roots):
        for category, low in (('00040000', '*'), ('00040002', '*'), ('00040030', f'{HOME_MENU_ID & 0xffffffff:08x}')):
            for content in sorted((titles / category).glob(low + '/content')):
                try:
                    expected = int(category + content.parent.name, 16)
                except ValueError:
                    continue
                for app in sorted((*content.glob('*.app'), *content.glob('*.cxi'))):
                    try:
                        with app.open('rb') as source:
                            header = source.read(MU)
                        if (len(header) == MU and header[0x100:0x104] == b'NCCH' and
                                struct.unpack_from('<Q', header, 0x118)[0] == expected and u32(header, 0x180)):
                            yield str(app)
                            break
                    except OSError:
                        continue
                else:
                    if expected == HOME_MENU_ID and unreadable_home is not None:
                        unreadable_home.append(str(content))



def is_romfs(path):
    """a RomFS level 3 image, as a system archive is kept: its header is 0x28 bytes"""
    with open(path, 'rb') as f:
        return os.path.getsize(path) > 0x28 and struct.unpack('<I', f.read(4))[0] == 0x28


def unpack_system_app(app, tid, dst, work_dir):
    with open(app, 'rb') as f:
        p = FileSlice(f, 0, os.fstat(f.fileno()).st_size)
        head = p.pread(0, MU)
        if len(head) != MU or head[0x100:0x104] != b'NCCH' or struct.unpack_from('<Q', head, 0x118)[0] != int(tid, 16):
            raise DumpError('The NCCH header does not match the system title.')
        encrypted = not (head[0x18F] & 4 or plain(p, head))
    staged = dst + '.candidate'
    try:
        with tempfile.TemporaryDirectory(prefix='sysarc-', dir=work_dir) as work:
            path = decrypt.to_plain(app, os.path.join(work, 'plain')) if encrypted else app
            with open(path, 'rb') as f:
                p = ncch(FileSlice(f, 0, os.fstat(f.fileno()).st_size))
                if not copy_romfs(p, p.pread(0, MU), staged) or not is_romfs(staged):
                    raise DumpError('The system title has no usable RomFS.')
        os.replace(staged, dst)
    finally:
        if os.path.exists(staged):
            os.remove(staged)


def import_system_archives(source, out_dir, work_dir):
    """The shared font, Mii data and the other system archives games read, into out_dir as <title id>.romfs. They come from a 3DS NAND (see
    nand_titles): as NCCH contents (<n>.app, Azahar and Citra) or as their RomFS already (<n>.app.romfs), or from a folder of
    <title id>.romfs files, as this builder keeps them. Returns which came out."""
    got, locked = [], None
    os.makedirs(out_dir, exist_ok=True)
    titles = nand_titles(source)
    for tid in SYSTEM_ARCHIVES:
        dst = os.path.join(out_dir, tid + '.romfs')
        flat = os.path.join(source, tid + '.romfs')
        content = os.path.join(titles, tid[:8], tid[8:], 'content') if titles else ''
        names = sorted(os.listdir(content)) if os.path.isdir(content) else []
        ready = [os.path.join(content, n) for n in names if n.endswith('.app.romfs')] + ([flat] if os.path.isfile(flat) else [])
        ready = [p for p in ready if os.path.isfile(p) and is_romfs(p)]
        if ready:
            if os.path.abspath(ready[0]) != os.path.abspath(dst):
                shutil.copyfile(ready[0], dst + '.part')  # whole or not at all: a copy cut short would pass for the archive from then on
                os.replace(dst + '.part', dst)
            got.append(tid)
            continue
        failed = None
        for app in (n for n in names if n.endswith('.app') and os.path.isfile(os.path.join(content, n))):
            try:
                unpack_system_app(os.path.join(content, app), tid, dst, work_dir)
            except decrypt.DecryptError as e:
                failed = decrypt.DecryptError(f'{tid}/{app}: {e}')
                continue
            except DumpError as e:
                print(f'Skipping unusable 3DS system content {tid}/{app}: {e}', flush=True)
                continue
            got.append(tid)
            break
        else:
            if failed:
                locked = failed
                print(f'Could not decrypt 3DS system content {failed}', flush=True)
    if locked and (not got or not have_system_archives(out_dir)):
        raise locked
    return got
