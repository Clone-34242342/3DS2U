"""Copy a user-owned HOME Menu theme to the 3DS2U SD theme library."""
from io import BytesIO
import os
import shutil
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from pyctr.type.romfs import RomFSError, RomFSReader

import decrypt
import dumps
import home_theme_catalog

BODY_LIMIT = 0x150000
MUSIC_LIMIT = 0x337000
ZIP_LIMIT = 32 << 20
THEME_DIRECTORY = Path('3DS2U') / 'SD3DSCARD' / 'Themes'


def zip_assets(archive):
    """Read only known theme files, without unpacking the archive."""
    entries = {}
    for member in archive.infolist():
        if member.is_dir():
            continue
        path = Path(member.filename.replace('\\', '/'))
        name = path.name.lower()
        if name not in ('body_lz.bin', 'bgm.bcstm', 'name.txt', 'info.smdh'):
            continue
        if path.is_absolute() or '..' in path.parts or name in entries:
            raise ValueError('The ZIP must contain one theme with unambiguous file names.')
        entries[name] = member
    if 'body_lz.bin' not in entries:
        raise ValueError('The ZIP has no body_LZ.bin.')
    body_folder = Path(entries['body_lz.bin'].filename.replace('\\', '/')).parent
    if any(Path(entry.filename.replace('\\', '/')).parent != body_folder for entry in entries.values()):
        raise ValueError('Theme files must be in the same ZIP folder.')

    def read(name, limit):
        if name not in entries:
            return b''
        with archive.open(entries[name]) as source:
            return bounded_read(source, limit)

    return (read('body_lz.bin', BODY_LIMIT), read('bgm.bcstm', MUSIC_LIMIT),
            read('name.txt', 512), read('info.smdh', 0x36C0))


def bounded_read(source, limit):
    data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError('A theme file exceeds the HOME Menu cache limit.')
    return data


def cia_assets(path):
    """Read the theme ZIP in a dumped single-theme CIA, such as CTR-N-THEME."""
    with TemporaryDirectory(prefix='3ds2u-theme-') as scratch:
        dump = dumps.Dump(path)
        try:
            if dump.encrypted():
                plain = decrypt.to_plain(path, os.path.join(scratch, 'plain'), 'home')
                dump.f.close()
                dump = dumps.Dump(plain)
            dump.read_names()
            if dump.product != 'CTR-N-THEME':
                raise ValueError('This CIA is not a single-theme CTR-N-THEME package.')
            ncch = dump.program()
            romfs = os.path.join(scratch, 'theme.romfs')
            if not dumps.copy_romfs(ncch, ncch.pread(0, dumps.MU), romfs):
                raise ValueError('This CIA has no theme RomFS.')
            with RomFSReader(romfs) as reader, reader.open('/theme.zip') as stream:
                with ZipFile(BytesIO(bounded_read(stream, ZIP_LIMIT))) as archive:
                    return zip_assets(archive)
        finally:
            dump.f.close()


def import_theme(path, sd_root):
    """Add one selectable theme without changing the active HOME Menu save."""
    source = Path(path)
    sd = Path(sd_root).resolve(strict=True)
    if not sd.is_dir():
        raise ValueError('Choose the root folder of the Wii U SD card.')
    try:
        if source.suffix.lower() == '.cia':
            body, music, name, icon = cia_assets(source)
        else:
            with ZipFile(source) as archive:
                body, music, name, icon = zip_assets(archive)
    except (BadZipFile, dumps.DumpError, decrypt.DecryptError, RomFSError) as error:
        raise ValueError(f'Could not read the 3DS theme: {error}') from error
    if len(body) < 5 or body[0] != 0x11:
        raise ValueError('The theme body is not an LZ11 body_LZ.bin.')
    if music and (len(music) < 0x40 or music[:4] != b'CSTM'):
        raise ValueError('The theme music is not a BCSTM file.')

    title = name.decode('utf-8', 'replace').strip() or source.stem
    label = re.sub(r'[^ A-Za-z0-9_.()-]', '_', title)[:80].strip(' .') or 'Theme'
    if label.split('.')[0].lower() in dumps.DEVICE_NAMES:
        label = 'Theme ' + label
    library = sd / THEME_DIRECTORY
    if not library.resolve().is_relative_to(sd):
        raise ValueError('The theme folder points outside the selected SD card.')
    library.mkdir(parents=True, exist_ok=True)
    if label.casefold() == 'catalog':
        label = 'Theme ' + label
    target = library / label
    number = 2
    while target.exists() or target.is_symlink():
        target = library / f'{label} ({number})'
        number += 1
    themes = {}
    for item in sorted(library.iterdir()):
        index_path = item / 'catalog-index.txt'
        if not index_path.is_file():
            continue
        index = int(index_path.read_text(encoding='ascii'))
        if not 1 <= index <= home_theme_catalog.MAX_THEMES or index in themes:
            raise ValueError('The SD theme library contains invalid or duplicate theme indices.')
        themes[index] = item
    index = max(themes, default=0) + 1
    if index > home_theme_catalog.MAX_THEMES:
        raise ValueError('This SD theme library has reached its limit.')

    catalog = library / 'catalog'
    with TemporaryDirectory(prefix='.import-', dir=library) as scratch:
        staging = Path(scratch)
        staged = staging / 'theme'
        staged.mkdir()
        (staged / 'body_LZ.bin').write_bytes(body)
        (staged / 'name.txt').write_text(title, encoding='utf-8')
        (staged / 'catalog-index.txt').write_text(str(index), encoding='ascii')
        if len(icon) == 0x36C0 and icon[:4] == b'SMDH':
            (staged / 'info.smdh').write_bytes(icon)
        if music:
            (staged / 'bgm.bcstm').write_bytes(music)
        home_theme_catalog.write_catalog(staging / 'catalog', {**themes, index: staged})
        staged.rename(target)
        backup = staging / 'previous'
        try:
            if catalog.exists():
                catalog.rename(backup)
            (staging / 'catalog').rename(catalog)
        except OSError:
            if backup.exists():
                backup.rename(catalog)
            shutil.rmtree(target)
            raise
    return target
