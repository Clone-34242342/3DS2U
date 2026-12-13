#!/usr/bin/env python3
"""Packs a title's code/content/meta folders into a WUP folder for WUP Installer GX2, then proves the result by decrypting
everything it wrote and comparing it back. Both go through the files a block at a time, so a game of any size packs in little memory. The layout follows NUSPacker's (Maschell, GPL-3.0), which I read but don't run.

pack_wup.py <title dir> <output dir>. The common key arrives as hex on stdin, so it's never in argv, a file or a log."""
from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import xml.etree.ElementTree as ET

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tools'))
from wup_safety import check_output, check_title_id, check_title_replacement, publication_lock

PAD_UNIT = 0x8000     # non-hashed contents are padded to this
BLOCK_DATA = 0xFC00   # hashed contents: data per block...
BLOCK_HASHES = 0x400  # ...after this much of hash tree
FST_ALIGN_FILE = 0x20
FLAGS_CODE, FLAGS_META, FLAGS_CONTENT = 0x0000, 0x0040, 0x0400
GROUP_META = 0x0400
TYPE_PLAIN, TYPE_HASHED = 0x2001, 0x2003


def cbc(key, iv, data, decrypt=False):
    c = Cipher(algorithms.AES(key), modes.CBC(iv))
    op = c.decryptor() if decrypt else c.encryptor()
    return op.update(data) + op.finalize()


def align(n, unit):
    return (n + unit - 1) & ~(unit - 1)


def sha1(b):
    return hashlib.sha1(b).digest()


def content_iv(content_id):
    return struct.pack('>H', content_id) + bytes(14)


# ---- the hash tree of a hashed content
def tree_level(lower, block_count, level):
    out = []
    for j in range(block_count // 16 ** level + 1):
        group = b''.join(lower[i] if i < len(lower) else bytes(20) for i in range(j * 16, j * 16 + 16))
        out.append(sha1(group))
    return out


def hash_tree(h0):
    h1 = tree_level(h0, len(h0), 1)
    h2 = tree_level(h1, len(h0), 2)
    h3 = tree_level(h2, len(h0), 3)
    return h1, h2, b''.join(h3)


def block_hashes(block, h0, h1, h2):
    def table(hashes, group):
        return b''.join(hashes[i] if i < len(hashes) else bytes(20) for i in range(group * 16, group * 16 + 16))
    out = table(h0, block // 16) + table(h1, block // 256) + table(h2, block // 4096)
    return out.ljust(BLOCK_HASHES, b'\0')


# ---- a content's bytes, a piece at a time: a game is gigabytes, and a PC with less free memory than that packed nothing (a tester's
# Pokemon Super Mystery Dungeon stopped here with MemoryError, 2026-11-12)
def pieces(title, files):
    """the files of a content one after another, each padded to the file table's alignment"""
    for d, n in files:
        size = 0
        with open(os.path.join(title, d, n), 'rb') as f:
            while chunk := f.read(1 << 20):
                size += len(chunk)
                yield chunk
        if size % FST_ALIGN_FILE:
            yield bytes(-size % FST_ALIGN_FILE)


def blocks(parts, size, never_none=False):
    """the same bytes cut into blocks of `size`, the last one padded with zeros (never_none: an empty content is one block of zeros)"""
    held, any_block = bytearray(), False
    for p in parts:
        held += p
        while len(held) >= size:
            yield bytes(held[:size])
            del held[:size]
            any_block = True
    if held or (never_none and not any_block):
        yield bytes(held).ljust(size, b'\0')


def encrypt_hashed(title_key, content_id, parts, out):
    """twice through the content: every block's hash first, as each block carries its neighbours' hashes"""
    h0 = [sha1(b) for b in blocks(parts(), BLOCK_DATA, True)]
    h1, h2, h3 = hash_tree(h0)
    for n, plain in enumerate(blocks(parts(), BLOCK_DATA, True)):
        hashes = bytearray(block_hashes(n, h0, h1, h2))
        data_iv = bytes(hashes[(n % 16) * 20:(n % 16) * 20 + 16])  # this block's own H0 is its data IV
        hashes[1] ^= content_id & 0xFF
        out.write(cbc(title_key, content_iv(content_id), bytes(hashes)))
        out.write(cbc(title_key, data_iv, plain))
    return len(h0) * (BLOCK_HASHES + BLOCK_DATA), h3


# ---- which file goes in which content: NUSPacker's standard rules, in its order
class Content:
    def __init__(self, cid, hashed, group, parent, flags):
        self.id, self.hashed, self.group, self.parent, self.flags = cid, hashed, group, parent, flags
        self.content_id = cid  # FST/index and installed content identity are separate.
        self.files, self.size, self.h3, self.digest = [], 0, None, b''  # size: of the encrypted content

    @property
    def type(self):
        return TYPE_HASHED if self.hashed else TYPE_PLAIN


def files_under(folder):
    """the files under a folder as paths relative to it, '/' between parts, in the file table's order: sorted, each subfolder's in its place"""
    out = []
    for n in sorted(os.listdir(folder)):
        p = os.path.join(folder, n)
        out += [f'{n}/{f}' for f in files_under(p)] if os.path.isdir(p) else [n]
    return out


def assign_contents(title, group, parent_id):
    tree = {d: files_under(os.path.join(title, d)) for d in ('code', 'content', 'meta')}
    for d, names in tree.items():
        assert names, f'{d} must not be empty'
        # content may have folders (a 3DS save packed into a build is content/save_import); code's and meta's files each have a rule below
        assert d == 'content' or all('/' not in n for n in names), f'{d} takes no subfolders: {names}'
    fst = Content(0, False, 0, 0, FLAGS_CODE)
    contents = [fst]

    def new(hashed, g, parent, flags):
        c = Content(len(contents), hashed, g, parent, flags)
        contents.append(c)
        return c

    assert {'app.xml', 'cos.xml'} <= set(tree['code']) and 'meta.xml' in tree['meta']
    new(False, 0, 0, FLAGS_CODE).files.append(('code', 'app.xml'))
    new(False, 0, 0, FLAGS_CODE).files.append(('code', 'cos.xml'))
    new(True, GROUP_META, 0, FLAGS_META).files.append(('meta', 'meta.xml'))
    special = {'meta.xml', 'bootMovie.h264', 'bootLogoTex.tga'}
    rest = new(True, GROUP_META, 0, FLAGS_META)
    rest.files += [('meta', n) for n in tree['meta'] if n not in special]
    for n in ('bootMovie.h264', 'bootLogoTex.tga'):
        assert n in tree['meta'], n
        new(True, GROUP_META, 0, FLAGS_META).files.append(('meta', n))
    for n in tree['code']:
        if n.endswith(('.rpx', '.rpl')):
            new(False, 0, 0, FLAGS_CODE).files.append(('code', n))
    other_code = [n for n in tree['code'] if n not in ('app.xml', 'cos.xml') and not n.endswith(('.rpx', '.rpl'))]
    assert not other_code, f'no rule for {other_code}'
    data = new(True, group, parent_id, FLAGS_CONTENT)
    data.files += [('content', n) for n in tree['content']]
    return contents, tree


@contextmanager
def pack_file(path):
    try:
        with open(path, 'wb') as stream:
            yield stream
    except OSError as error:
        try:
            free = f'{shutil.disk_usage(os.path.dirname(path)).free:,} bytes available'
        except OSError:
            free = 'free space unavailable'
        raise OSError(f'Writing {path} failed ({free}): {error}') from error


def plan_contents(title, contents):
    offsets = {}
    hash_sizes = []
    for c in contents[1:]:
        at = 0
        for d, n in c.files:
            size = os.path.getsize(os.path.join(title, d, n))
            offsets[(d, n)] = (c, at, size)
            at += align(size, FST_ALIGN_FILE)
        if c.hashed:
            count = max(1, (at + BLOCK_DATA - 1) // BLOCK_DATA)
            c.size = count * (BLOCK_DATA + BLOCK_HASHES)
            hash_sizes.append(20 * (count // 4096 + 1))
        else:
            c.size = align(at, PAD_UNIT)
    return offsets, hash_sizes


def build_contents(title, contents, title_key, out_dir):
    for c in contents[1:]:
        parts = lambda: pieces(title, c.files)
        with pack_file(os.path.join(out_dir, f'{c.id:08X}.app')) as out:
            if c.hashed:
                c.size, c.h3 = encrypt_hashed(title_key, c.id, parts, out)
                c.digest = sha1(c.h3)
                with pack_file(os.path.join(out_dir, f'{c.id:08X}.h3')) as f:
                    f.write(c.h3)
            else:
                enc, digest = Cipher(algorithms.AES(title_key), modes.CBC(content_iv(c.id))).encryptor(), hashlib.sha1()
                for b in blocks(parts(), PAD_UNIT):
                    digest.update(b)
                    out.write(enc.update(b))
                c.digest = digest.digest()


# ---- the file table
def nested(paths):
    """'a/b' paths as folders, {name: its folder, or None for a file}, in the paths' order"""
    top = {}
    for p in paths:
        *folders, leaf = p.split('/')
        node = top
        for f in folders:
            node = node.setdefault(f, {})
        node[leaf] = None
    return top


def entries_in(folder):
    """the file table entries a folder's contents take, its subfolders' with theirs"""
    return sum(1 + (entries_in(sub) if sub is not None else 0) for sub in folder.values())


def build_fst(contents, tree, offsets, base_links=None):
    base_links = base_links or {}
    strings = bytearray()

    def name(s):
        at = len(strings)
        strings.extend(s.encode() + b'\0')
        return at

    entries = []
    root_name = name('')
    assert root_name == 0
    index = 1

    def folder_entry(n, parent, folder, owner):
        """a folder's entry: its parent folder's entry, and the entry after everything in it"""
        nonlocal index
        entries.append(struct.pack('>I', 0x01000000 | name(n)) + struct.pack('>IIHH', parent, index + 1 + entries_in(folder), owner.flags, owner.id))
        index += 1

    def put(d, prefix, folder, parent, owner):
        nonlocal index
        for n, sub in folder.items():
            if sub is None:
                c, off, size = offsets[(d, prefix + n)]
                assert off % FST_ALIGN_FILE == 0
                link_flag = 0x80000000 if d == 'content' and prefix+n in base_links else 0
                entries.append(struct.pack('>I', link_flag | name(n)) + struct.pack('>IIHH', off >> 5, size, c.flags, c.id))
                index += 1
            else:
                at = index
                folder_entry(n, parent, sub, owner)
                put(d, prefix + n + '/', sub, at, owner)

    for d in ('code', 'content', 'meta'):
        # A folder's content is the last rule that matched in it, as NUSPacker leaves it; a subfolder takes its top folder's.
        owner = max((c for c in contents if any(f[0] == d for f in c.files)), key=lambda c: c.id)
        top = nested(tree[d])
        at = index
        folder_entry(d, 0, top, owner)
        put(d, '', top, at, owner)
        assert at < index
    root = b'\x01' + bytes(7) + struct.pack('>I', index) + bytes(4)

    headers = bytearray()
    offset = 0
    for c in contents:
        if c.id == 0:
            # The FST describes itself as empty at offset 0, and real data starts two units in.
            headers += struct.pack('>IIQIB', 0, 0, 0, 0, 0).ljust(0x20, b'\0')
            offset = 2
            continue
        units = c.size // PAD_UNIT
        written = max(units - ((units // 64) + 1) * 2, 0) if c.hashed else units
        headers += struct.pack('>IIQIB', offset, written, c.parent, c.group, 2 if c.hashed else 1).ljust(0x20, b'\0')
        offset += units
    head = b'FST\0' + struct.pack('>II', 0x20, len(contents)) + bytes(0x14)
    data = head + bytes(headers) + root + b''.join(entries) + bytes(strings)
    return data.ljust(align(len(data), PAD_UNIT), b'\0')


# ---- metadata files
def build_tmd(contents, title_id, group, app_type, os_version, title_version=0):
    records = b''.join(struct.pack('>IHHQ', c.content_id, c.id, c.type, c.size) + c.digest.ljust(0x20, b'\0') for c in contents)
    infos = struct.pack('>HH', 0, len(contents)) + hashlib.sha256(records).digest()
    infos = infos.ljust(0x24 * 0x40, b'\0')
    issuer = b'Root-CA00000003-CP0000000b'.ljust(0x40, b'\0')
    head = struct.pack('>I', 0x00010004) + bytes(0x100 + 0x3C) + issuer + bytes([1, 0, 0, 0])
    head += struct.pack('>QQIHIII', os_version, title_id, 0x100, group, app_type, 0, 0) + bytes(50)
    head += struct.pack('>IHHH', 0, title_version, len(contents), 0) + bytes(2) + hashlib.sha256(infos).digest()
    assert len(head) == 0x204, hex(len(head))
    return head + infos + records


def build_ticket(title_id, title_key, common_key):
    check_title_id(title_id)
    iv = struct.pack('>Q', title_id) + bytes(8)
    t = bytes.fromhex('00010004') + os.urandom(0x100) + bytes(0x3C)
    t += b'Root-CA00000003-XS0000000c'.ljust(0x20, b'\0') + bytes(0x5C) + bytes.fromhex('010000')
    t += cbc(common_key, iv, title_key) + bytes.fromhex('000005') + os.urandom(6) + bytes(4)
    t += struct.pack('>Q', title_id) + bytes.fromhex('00000011000000000000000000000005') + bytes(0xB0)
    t += bytes.fromhex('00010014000000AC000000140001001400000000000000280000000100000084000000840003000000000000FFFFFF01')
    t += bytes(0x7C)
    assert len(t) == 0x350, hex(len(t))
    return t


def build_cert():
    c = bytearray(0xA00)
    struct.pack_into('>I', c, 0x000, 0x010003)
    struct.pack_into('>I', c, 0x400, 0x010004)
    struct.pack_into('>I', c, 0x700, 0x010004)
    c[0x240:0x250] = b'Root'.ljust(16, b'\0')
    c[0x280:0x290] = b'\0\0\0\1CA00000003\0\0'
    c[0x540:0x550] = b'Root-CA00000003\0'
    c[0x580:0x590] = b'\0\0\0\1CP0000000b\0\0'
    c[0x840:0x850] = b'Root-CA00000003\0'
    c[0x880:0x890] = b'\0\0\0\1XS0000000c\0\0'
    return bytes(c)


# ---- proof: read the output back the way the console would
def decrypted(out_dir, cid, ctype, size, digest, title_key, content_id=None):
    """a content's plain bytes block by block, each checked against its hash as it comes"""
    file_id = cid if content_id is None else content_id
    path = os.path.join(out_dir, f'{file_id:08X}.app')
    assert os.path.getsize(path) == size, f'content {cid} size'
    with open(path, 'rb') as f:
        if ctype == TYPE_HASHED:
            with open(os.path.join(out_dir, f'{file_id:08X}.h3'), 'rb') as h:
                assert sha1(h.read()) == digest, f'content {cid} h3'
            for n in range(size // 0x10000):
                block = f.read(0x10000)
                hashes = bytearray(cbc(title_key, content_iv(cid), block[:BLOCK_HASHES], decrypt=True))
                hashes[1] ^= cid & 0xFF
                data = cbc(title_key, bytes(hashes[(n % 16) * 20:(n % 16) * 20 + 16]), block[BLOCK_HASHES:], decrypt=True)
                assert sha1(data) == bytes(hashes[(n % 16) * 20:(n % 16) * 20 + 20]), f'content {cid} block {n}'
                yield data
        else:
            assert ctype == TYPE_PLAIN and size % PAD_UNIT == 0
            dec, whole = Cipher(algorithms.AES(title_key), modes.CBC(content_iv(cid))).decryptor(), hashlib.sha1()
            while block := f.read(PAD_UNIT):
                data = dec.update(block)
                whole.update(data)
                yield data
            assert whole.digest() == digest, f'content {cid} hash'


def same_files(parts, files, title):
    """the files a content holds, each at its place in the content's bytes, against the files they were made from"""
    held, start = b'', 0  # what's read of the content and not yet compared, and where in the content it starts
    for off, size, d, n in sorted(files):
        with open(os.path.join(title, d, n), 'rb') as f:
            assert os.fstat(f.fileno()).st_size == size, f'{d}/{n} size'
            while size:
                if off >= start + len(held):
                    start, held = start + len(held), next(parts, None)
                    assert held is not None, f'{d}/{n} ends past its content'
                    continue
                got = held[off - start:off - start + size]
                assert got == f.read(len(got)), f'{d}/{n} differs after a round trip'
                off, size = off + len(got), size - len(got)
    for _ in parts:  # the rest still has its hashes checked
        pass


def verify(out_dir, title, tree, common_key, title_id, base_links=None):
    base_links = base_links or {}
    linked = set()
    read = lambda n: open(os.path.join(out_dir, n), 'rb').read()
    tik, tmd = read('title.tik'), read('title.tmd')
    assert len(read('title.cert')) == 0xA00 and len(tik) == 0x350
    assert struct.unpack('>Q', tik[0x1DC:0x1E4])[0] == title_id, 'ticket title id'
    title_key = cbc(common_key, struct.pack('>Q', title_id) + bytes(8), tik[0x1BF:0x1CF], decrypt=True)

    assert struct.unpack('>Q', tmd[0x18C:0x194])[0] == title_id, 'tmd title id'
    count = struct.unpack('>H', tmd[0x1DE:0x1E0])[0]
    infos, records = tmd[0x204:0xB04], tmd[0xB04:]
    assert len(records) == count * 0x30, 'tmd record count'
    assert hashlib.sha256(infos).digest() == tmd[0x1E4:0x204], 'content info hash'
    assert hashlib.sha256(records).digest() == infos[4:0x24], 'record hash'

    recs, content_ids = {}, {}
    for i in range(count):
        cid, idx, ctype, size = struct.unpack('>IHHQ', records[i * 0x30:i * 0x30 + 16])
        assert idx == i and cid not in content_ids.values()
        content_ids[idx] = cid
        recs[idx] = (ctype, size, records[i * 0x30 + 16:i * 0x30 + 36])

    fst = b''.join(decrypted(out_dir, 0, *recs[0], title_key, content_id=content_ids[0]))
    assert fst[:4] == b'FST\0' and struct.unpack('>I', fst[8:12])[0] == count
    base = 0x20 + 0x20 * count
    total = struct.unpack('>I', fst[base + 8:base + 12])[0]
    strings = fst[base + total * 0x10:]
    name_at = lambda off: strings[off:strings.index(b'\0', off)].decode()
    held, inside = {}, []  # inside: (entry, path, end) of each folder the entry at hand is in, outermost first
    for i in range(1, total):
        w, a, b, flags, cid = struct.unpack('>IIIHH', fst[base + i * 0x10:base + i * 0x10 + 0x10])
        nm = name_at(w & 0xFFFFFF)
        while inside and inside[-1][2] <= i:
            inside.pop()
        if w >> 24 == 1:
            assert a == (inside[-1][0] if inside else 0) and i < b <= (inside[-1][2] if inside else total), f'folder {nm} links'
            inside.append((i, f'{inside[-1][1]}/{nm}' if inside else nm, b))
        else:
            assert inside, f'{nm} is outside any folder'
            top, _, sub = inside[-1][1].partition('/')
            relative = f'{sub}/{nm}' if sub else nm
            if w & 0x80000000:
                assert top=='content' and relative in base_links and b==base_links[relative] and a==0
                assert cid in recs and flags==FLAGS_CONTENT
                owner=struct.unpack_from('>Q',fst,0x20+cid*0x20+8)[0]
                assert owner==title_id & ~(0xe<<32), 'base link owner mismatch'
                linked.add((top,relative))
            else:
                held.setdefault(cid, []).append((a << 5, b, top, relative))
    found = {(d, n) for files in held.values() for _, _, d, n in files} | linked
    want = {(d, n) for d, names in tree.items() for n in names}
    assert found == want and sum(map(len, held.values())) + len(linked) == len(want), found ^ want
    assert set(held) == set(recs) - {0}, 'a content holds no file'
    for cid, files in held.items():
        same_files(decrypted(out_dir, cid, *recs[cid], title_key, content_id=content_ids[cid]), files, title)
    return len(found), count


def field(xml, tag):
    nodes = ET.fromstring(xml).findall(tag)
    if len(nodes) != 1 or not re.fullmatch(r'[0-9A-Fa-f]+', (nodes[0].text or '').strip()):
        raise ValueError(f'The title metadata must contain exactly one valid {tag}.')
    return int(nodes[0].text.strip(), 16)


def main():
    title, out_dir = sys.argv[1:3]
    check_output(out_dir, title, replace=True)
    with publication_lock(out_dir):
        pack(title, out_dir)


def pack(title, out_dir):
    key_hex = sys.stdin.read().strip()
    assert re.fullmatch(r'[0-9a-fA-F]{32}', key_hex), 'expected a 32-digit hex key on stdin'
    common_key = bytes.fromhex(key_hex)
    with open(os.path.join(title, 'code', 'app.xml'), encoding='utf8') as f:
        app = f.read()
    title_id, group = field(app, 'title_id'), field(app, 'group_id')
    app_type, os_version = field(app, 'app_type'), field(app, 'os_version')
    title_version = field(app, 'title_version')  # an update title (0005000E) carries a version above the base's 0; the system runs the highest installed
    check_title_id(title_id)
    if app_type != (0x80000000 if title_id >> 32 == 0x00050000 else 0x0800001B):
        raise ValueError('The title type must match a 3Dii U game or game update.')
    with open(os.path.join(title, 'meta', 'meta.xml'), encoding='utf8') as f:
        expected_meta_id = title_id if title_id >> 32 == 0x00050000 else title_id & ~(0xe << 32)
        if field(f.read(), 'title_id') != expected_meta_id:
            raise ValueError('meta.xml must identify the matching base game title.')
    check_title_replacement(out_dir, title_id)
    # Native update FSTs retain the BASE title as content owner, including
    # changed files. Unchanged files require explicit 0x80 FST link entries.
    # Verified against the user's original Nintendo update (658 link entries).
    parent_id = expected_meta_id
    base_links = {}
    link_manifest = os.path.join(title,'.3dii-base-links.json')
    if os.path.isfile(link_manifest):
        manifest=json.load(open(link_manifest,encoding='utf-8'))
        if title_id>>32 != 0x0005000e or int(manifest['base_title_id'],16)!=expected_meta_id:
            raise ValueError("Base-content links must identify this update base title.")
        base_links=manifest['files']
        if not isinstance(base_links,dict) or len(base_links)>1000000: raise ValueError('Invalid base links')
        for name,size in base_links.items():
            if (not isinstance(name,str) or not name or name.startswith('/') or '\\' in name or
                ':' in name or any(v in ('','.','..') for v in name.split('/')) or
                any(ord(c)<32 or ord(c)==127 for c in name) or
                not isinstance(size,int) or isinstance(size,bool) or not 0<=size<=0xffffffff or
                os.path.lexists(os.path.join(title,'content',name))):
                raise ValueError('Invalid or overlapping base-content link')
    title_key = hashlib.sha256(b'3ds-wiiu-recomp title key' + struct.pack('>Q', title_id)).digest()[:16]

    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir)
    contents, tree = assign_contents(title, group, parent_id)
    offsets, hash_sizes = plan_contents(title, contents)
    if base_links:
        owner=contents[-1]
        assert owner.flags==FLAGS_CONTENT
        tree['content']=sorted(tree['content']+list(base_links))
        for name,size in base_links.items(): offsets[('content',name)]=(owner,0,size)


    fst = build_fst(contents, tree, offsets, base_links)
    contents[0].size, contents[0].digest = len(fst), sha1(fst)
    ticket = build_ticket(title_id, title_key, common_key)
    cert = build_cert()
    tmd_size = len(build_tmd(contents, title_id, group, app_type, os_version, title_version))
    required = sum(align(size, 4096) for size in
                   [*(c.size for c in contents), *hash_sizes, tmd_size, len(ticket), len(cert)])
    free = shutil.disk_usage(out_dir).free
    print(f'WUP staging: {out_dir} ({required:,} bytes estimated on disk, {free:,} bytes available)', flush=True)
    if free < required:
        raise OSError(f'Insufficient space for WUP at {out_dir}: need {required:,} bytes, have {free:,} bytes.')
    build_contents(title, contents, title_key, out_dir)

    used_ids = set()
    def update_content_id(content):
        # Use the digest already computed by packing, without another file pass.
        # Changed bytes (including the FST's base-link records) must not reuse an
        # installed content ID, even when a local test keeps the same version.
        candidate=int.from_bytes(content.digest[:4],'big') | 0x80000000
        while candidate in used_ids: candidate=((candidate+1)&0x7fffffff)|0x80000000
        used_ids.add(candidate)
        content.content_id=candidate
    # Native base reinstalls need fresh content identities too: a new base
    # manifest must not be hidden by the installer's same-version content cache.
    changing_ids = (title_id >> 32 == 0x0005000e or (title_id & 0xff000000) in (0x1d000000, 0x1e000000)
                    or title_id == 0x000500003d008f02)
    if changing_ids:
        for content in contents[1:]:
            update_content_id(content)
            for suffix in ('.app','.h3'):
                old=os.path.join(out_dir,f'{content.id:08X}'+suffix)
                if os.path.exists(old): os.replace(old,os.path.join(out_dir,f'{content.content_id:08X}'+suffix))

    if changing_ids: update_content_id(contents[0])
    with pack_file(os.path.join(out_dir, f'{contents[0].content_id:08X}.app')) as f:
        f.write(cbc(title_key, content_iv(0), fst))

    with pack_file(os.path.join(out_dir, 'title.tmd')) as f:
        f.write(build_tmd(contents, title_id, group, app_type, os_version, title_version))
    with pack_file(os.path.join(out_dir, 'title.tik')) as f:
        f.write(ticket)
    with pack_file(os.path.join(out_dir, 'title.cert')) as f:
        f.write(cert)

    files, count = verify(out_dir, title, tree, common_key, title_id, base_links)
    print(f'title {title_id:016X}: {count} contents, {files} files, round trip verified')
    for n in sorted(os.listdir(out_dir)):
        print(f'{os.path.getsize(os.path.join(out_dir, n)):>9} {n}')


main()
