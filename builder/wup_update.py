"""Build a small native Wii U game update, leaving base content and saves installed."""
from datetime import datetime, timezone
from contextlib import contextmanager
import tempfile
from pathlib import Path
import json
import hashlib
import os
import re
import shutil
import xml.etree.ElementTree as ET

MK7_US_BASE = 0x000500001D030800

# Manual WUP reinstalls with changed content IDs were verified on hardware
# while keeping native version 5. Timestamps label builds, never order updates.
BASE_VERSION = 0
UPDATE_VERSION = 1
MAX_UPDATE_VERSION = 65535
PARTS = ('binary', 'binary-sd', 'both')
APP_TYPE = '0800001B'



def native_base_id(title_id, program_id=None):
    """Use a reserved 1D ID with a zero variation byte for native grouping.

    nn_vctl needs the top nibble 1 for patch lookup. System Settings groups
    saves with the last byte cleared, but groups software by its complete ID.
    Encode the 3DS game's unique number in bits 8..23; never truncate it or
    derive it by masking a legacy WUP ID (which can have custom test bits).
    New 3DS-only games have 20-bit unique numbers 0xF0000..0xFFFFF (Xenoblade
    Chronicles 3D is 0xF7000); they get their own reserved 1E prefix with the
    low 16 bits, so they can never share an ID with a 1D game or each other.
    """
    from wup_safety import check_title_id
    check_title_id(title_id)
    if title_id >> 32 != 0x00050000:
        raise ValueError('Expected a base game title ID')
    if program_id is not None:
        if program_id >> 32 != 0x00040000 or program_id & 0xff:
            raise ValueError('Expected a 3DS base game ID with a zero variation byte')
        unique = (program_id & 0xffffffff) >> 8
        if unique <= 0xffff:
            return 0x000500001d000000 | (unique << 8)
        if unique >> 16 == 0xf:
            return 0x000500001e000000 | ((unique & 0xffff) << 8)
        raise ValueError('3DS unique number exceeds the reserved WUP ID range; refusing to truncate it')
    if title_id & 0xff or (title_id & 0xff000000) not in (0x1d000000, 0x1e000000):
        raise ValueError('This legacy WUP ID cannot group software and saves correctly. Rebuild the base from the original 3DS game; existing saves need migration to its corrected ID.')
    return title_id


SHADER_FILES = ('shaders.gsh', 'shaders.idx', 'fallback-shaders.bin')
HOME_PREVIEW_FILES = ('exefs_banner.bin', 'exefs_logo.bin')
OPTIONS = ('language.txt', 'menu_enabled.txt', 'menu_shortcut.txt', 'no_menu')
BASE_MARKER = '3dii-base-id.txt'
EMBEDDED_BASE_MANIFEST = '3ds2u-base.json'
BASE_BUILD_TIME = '3dii-base-built-at.txt'
UPDATE_MARKER = '3dii-update-base-id.txt'
MANIFEST_VERSION = 2


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(4 << 20), b''): digest.update(block)
    return dict(size=Path(path).stat().st_size, sha256=digest.hexdigest())


def _content(title):
    content = Path(title)/'content'
    result = {}
    for file in sorted(content.rglob('*')):
        if file.is_symlink(): raise ValueError('Title content must not contain symbolic links')
        if file.is_file():
            name = file.relative_to(content).as_posix()
            if name not in (*OPTIONS, BASE_MARKER, BASE_BUILD_TIME, EMBEDDED_BASE_MANIFEST, UPDATE_MARKER, '3dii-update.json'):
                result[name] = _digest(file)
    return result


def shader_contract(root=None):
    root = Path(root or os.environ.get('THREEDII_ROOT') or Path(__file__).resolve().parents[1])
    names = ['port/wiiu/fs_key.inc', 'port/wiiu/shadergen.h', 'port/wiiu/shadergen.cpp',
             'port/wiiu/latte_program.h', 'port/wiiu/uber_family.h',
             'third_party/3dsrecomp/runtime/gpu/gpu.h', 'third_party/3dsrecomp/runtime/gpu/pica.h',
             'third_party/3dsrecomp/runtime/fallback.h', 'tools/shadergen_main.cpp',
             'tools/shadergen_lists.cpp', 'tools/fallbackgen.cpp']
    # Renderer profiling, UI, and presentation edits don't change the shader
    # format. Bump this revision when GX2 shader bindings or uniforms change.
    digest = hashlib.sha256(b'3dii-shader-contract-v2:gx2-bindings-1')
    for name in names:
        digest.update(name.encode()+b'\0')
        digest.update((root/name).read_bytes())
    return digest.hexdigest()


def _identity(record):
    fields = {key:record[key] for key in ('format','base_title_id','content','shader_contract','inputs')}
    if 'execution_mode' in record:
        fields['execution_mode'] = record['execution_mode']
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(',',':')).encode()).hexdigest()


def write_manifest(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        json.dump(record, out, indent=2, sort_keys=True)
        out.write('\n')
    try: os.replace(temporary, path)
    finally: temporary.unlink(missing_ok=True)


def set_base_version(title, version):
    if not 0 <= version <= MAX_UPDATE_VERSION:
        raise ValueError('WUP base version must be between 0 and 65535')
    for relative, value in [('code/app.xml', f'{version:04X}'), ('meta/meta.xml', str(version))]:
        path = Path(title)/relative
        document = ET.parse(path)
        node = document.find('title_version')
        if node is None:
            raise ValueError(f'Missing title_version in {relative}')
        node.text = value
        document.write(path, encoding='utf-8', xml_declaration=True)


def remember_base(path, title, base_id, *, inputs=None, contract=None, root=None, now=None, execution_mode=None):
    """Register the actual assets and base shaders; call before packing the base."""
    from dumps import HOME_MENU_ID, HOME_MENU_WIIU_ID
    if base_id != HOME_MENU_WIIU_ID or (inputs or {}).get('program_id') != f'{HOME_MENU_ID:016X}':
        native_base_id(base_id)
    content = _content(title)
    required = ('code.bin', 'exheader.bin', 'romfs.bin')
    if 'converter-factory.rpl' not in content:
        required += SHADER_FILES[:2]
    if not all(name in content for name in required):
        raise ValueError('The full base game assets and shaders are required for an update manifest')
    record = dict(format=MANIFEST_VERSION, base_title_id=f'{base_id:016X}', content=content,
                  inputs=inputs or {}, shader_contract=contract or shader_contract(root))
    record['base_version'] = int(ET.parse(Path(title)/'code/app.xml').findtext('title_version'), 16)
    if execution_mode is not None:
        if execution_mode not in ('classic', 'resumable'):
            raise ValueError('Invalid base execution mode')
        record['execution_mode'] = execution_mode
    record['identity'] = _identity(record)
    record['built_at'] = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='microseconds')
    (Path(title)/'content'/BASE_MARKER).write_bytes((record['identity']+'\n').encode('ascii'))
    (Path(title)/'content'/BASE_BUILD_TIME).write_bytes((record['built_at']+'\n').encode('ascii'))
    write_manifest(Path(title) / "content" / EMBEDDED_BASE_MANIFEST, record)
    write_manifest(path, record)
    return record


def sd_manifest_name(record):
    stamp = record.get('built_at')
    if stamp:
        digits = ''.join(c for c in stamp if c.isascii() and c.isdigit())
        return f"{record['base_title_id']}-{digits}.base.json"
    return f"{record['base_title_id']}-{record['identity']}.base.json"


def read_manifest(path, base_id):
    try:
        record = json.loads(Path(path).read_text(encoding='utf-8'))
        if record['format'] != MANIFEST_VERSION or int(record['base_title_id'],16) != base_id: raise ValueError()
        base_version = record.get('base_version', BASE_VERSION)
        if type(base_version) is not int or not 0 <= base_version <= MAX_UPDATE_VERSION: raise ValueError()
        if 'built_at' in record:
            built_at = record['built_at']
            parsed = datetime.fromisoformat(built_at)
            if parsed.utcoffset() != timezone.utc.utcoffset(None) or parsed.isoformat(timespec='microseconds') != built_at:
                raise ValueError('Invalid base build timestamp')
        if 'execution_mode' in record and record['execution_mode'] not in ('classic', 'resumable'):
            raise ValueError('Invalid base execution mode')
        content = record['content']
        if not isinstance(content,dict) or not content: raise ValueError()
        for name, info in content.items():
            if (not isinstance(name,str) or not name or name.startswith('/') or '\\' in name or ':' in name
                    or any(part in ('','.','..') for part in name.split('/'))
                    or name in (*OPTIONS,BASE_MARKER,BASE_BUILD_TIME,EMBEDDED_BASE_MANIFEST,UPDATE_MARKER,'3dii-update.json')
                    or type(info['size']) is not int or not 0 <= info['size'] <= 0xffffffff
                    or len(info['sha256'])!=64 or any(c not in '0123456789abcdef' for c in info['sha256'])): raise ValueError()
        required = ('code.bin', 'exheader.bin', 'romfs.bin')
        if 'converter-factory.rpl' not in content:
            required += SHADER_FILES[:2]
        if not all(name in content for name in required):
            raise ValueError()
        if not isinstance(record['inputs'],dict) or record['identity'] != _identity(record): raise ValueError()
        return record
    except (OSError,ValueError,KeyError,TypeError) as error:
        raise ValueError('Choose the matching .base.json saved beside a full WUP build made with this Builder. Older shader-size inventories cannot verify a base; rebuild the full base once.') from error


SHARED_SAVE_METADATA = frozenset(
    f'3ds2u-shared-saves/{title}/{name}'
    for title in ('3df3c703', '3df3c800')
    for name in ('meta.xml', 'iconTex.tga')
)


OLD_CONFIG_METADATA = frozenset(
    '3ds2u-shared-saves/3df3c704/' + name for name in ('meta.xml', 'iconTex.tga')
)


def matches_shader_receipt(receipt, inputs, hashes, contract, namespace):
    active = receipt.get('active') if isinstance(receipt, dict) and receipt.get('format') == 1 else None
    if not isinstance(active, dict):
        return False
    files = active.get('files')
    return (active.get('format') == 1 and active.get('kind') == 'shaders'
            and active.get('inputs') == inputs and active.get('program_sha256') == hashes
            and active.get('shader_contract') == contract and active.get('library_namespace') == namespace
            and isinstance(files, dict) and all(
                isinstance(files.get(name), dict)
                and isinstance(files[name].get('size'), int) and files[name]['size'] > 0
                and re.fullmatch(r'[0-9a-f]{64}', str(files[name].get('sha256', '')))
                for name in ('shaders.gsh', 'shaders.idx', 'fallback-shaders.bin')))


def verify_base(title, record, parts, *, inputs=None, contract=None, shared_shaders_verified=False):
    from mk7_romfs_hints import HINT_FILES
    if inputs is not None and inputs != record['inputs']:
        raise ValueError('The game/update/DLC selection differs from the base build. Choose its matching inputs or make a new full WUP base.')
    current = _content(title)
    generated = HINT_FILES if int(record['base_title_id'], 16) == MK7_US_BASE else ()
    assets = lambda files: {n:v for n,v in files.items() if n not in generated and n not in SHADER_FILES and n not in SHARED_SAVE_METADATA and n not in OLD_CONFIG_METADATA and not n.startswith('save_import/')}
    expected, actual = assets(record['content']), assets(current)
    module_runtime = "converter-factory.rpl" in expected and parts in ("binary", "binary-sd")
    if parts == 'binary-sd' or module_runtime:
        # Runtime updates link the installed firmware archives, optional
        # manual and existing HOME art. Differences in the local copies do not replace those files.
        for name in expected.keys() | actual.keys():
            if name in ('manual.romfs', 'dlp_child.romfs', 'exefs_icon.bin', 'cpu-timing-enable', 'shader-warmup.bin', *HOME_PREVIEW_FILES) or re.fullmatch(r'000400(?:9b|db)[0-9a-f]{8}\.romfs', name):
                expected.pop(name, None)
                actual.pop(name, None)
    if module_runtime:
        # A runtime update links the base's game module and original inputs.
        for name in tuple(expected):
            if name == 'converter-factory.rpl' or name.startswith('conversion-inputs/'):
                if name not in actual:
                    del expected[name]
    # A complete extraction can supply original HOME art omitted by an older
    # base. Any artwork that was already installed remains manifest-checked.
    for name in HOME_PREVIEW_FILES:
        if name not in expected:
            actual.pop(name, None)
    differences = sorted(n for n in expected.keys()|actual.keys() if expected.get(n)!=actual.get(n))
    if differences:
        raise ValueError('These assets differ from the base build: '+', '.join(differences[:6])+'. Use the same game/update/DLC/mods or rebuild the full base.')
    if SHARED_SAVE_METADATA.intersection(current) and not SHARED_SAVE_METADATA.issubset(current):
        raise ValueError('The staged title is missing managed-save metadata. Rebuild the staged title before packaging the WUP update.')
    for name in sorted(SHARED_SAVE_METADATA.intersection(current)):
        path = Path(title) / 'content' / name
        if path.name == 'iconTex.tga':
            if current[name]['size'] != 65580:
                raise ValueError(f'Invalid managed-save icon: {name}')
            continue
        try:
            managed_id = int(ET.parse(path).findtext('title_id', ''), 16)
        except (ET.ParseError, ValueError) as error:
            raise ValueError(f'Invalid managed-save metadata: {name}') from error
        if managed_id != int('00050000' + path.parent.name, 16):
            raise ValueError(f'Managed-save title ID does not match its directory: {name}')
    if parts in ('both', 'binary-sd') and 'fallback-shaders.bin' in record['content'] and 'fallback-shaders.bin' not in current:
        raise ValueError('The updated shader pack is missing its fallback shaders; regenerate the complete shader pack.')
    if parts == 'binary' and not shared_shaders_verified and (contract or shader_contract()) != record['shader_contract']:
        raise ValueError('Shader code changed since the base build. Choose Binary + shaders instead of reusing incompatible base shaders.')
    return record


def update_build_info(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None: raise ValueError('Build time must include a timezone')
    return UPDATE_VERSION, now.astimezone(timezone.utc)


@contextmanager
def title_output(destination, update_id):
    from win.objcache import file_locks
    from wup_safety import check_output
    check_output(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with file_locks(destination.parent/('.'+destination.name+'.lock')):
        if destination.exists():
            if destination.is_symlink() or any(p.is_symlink() for p in destination.rglob('*')):
                raise ValueError('Update output must not contain symbolic links')
            if set(p.name for p in destination.iterdir()) not in ({'code','content','meta'},{'code','content','meta','.3dii-base-links.json'}):
                raise ValueError('Existing update output has unrelated files')
            if int(ET.parse(destination/'code/app.xml').findtext('title_id'),16)!=update_id:
                raise ValueError('Existing update output belongs to another title')
        with tempfile.TemporaryDirectory(prefix='.wup-update-',dir=destination.parent) as temp:
            new, old = Path(temp)/'new', Path(temp)/'old'
            yield new
            existed=destination.exists()
            if existed: destination.replace(old)
            try: new.replace(destination)
            except BaseException:
                if existed: old.replace(destination)
                raise


def make_update(source, destination, parts='both', version=None, now=None, *, base_manifest, inputs=None, contract=None, shared_shaders_verified=False):
    if parts not in PARTS: raise ValueError('Choose a WUP update format')
    now = now or datetime.now(timezone.utc)
    if version is None: version=UPDATE_VERSION
    if not 0 <= version <= MAX_UPDATE_VERSION: raise ValueError('Wii U versions range from 0 to 65535')
    source, destination = Path(source), Path(destination)
    if destination.resolve()==source.resolve() or source.resolve() in destination.resolve().parents or destination.resolve() in source.resolve().parents:
        raise ValueError('Update and base title folders must be separate')
    app = ET.parse(source/'code/app.xml')
    base = int(app.findtext('title_id'),16)
    from wup_safety import check_title_id
    check_title_id(base)
    if base>>32 != 0x00050000: raise ValueError('An update needs a base game title')
    native_base_id(base)  # Reject legacy identities before creating any output.
    meta = ET.parse(source/'meta/meta.xml')
    if int(meta.findtext('title_id'),16)!=base: raise ValueError('Base metadata title ID mismatch')
    if not list((source/'code').glob('*.rpx')): raise ValueError('The updated executable is missing')
    if parts in ('both', 'binary-sd') and not all((source/'content'/n).is_file() for n in ('shaders.gsh','shaders.idx')):
        raise ValueError('A shader update requires both shaders.gsh and shaders.idx')
    record = read_manifest(base_manifest, base)
    if version < record.get('base_version', BASE_VERSION):
        raise ValueError('The selected update version is lower than the installed base version in the manifest.')
    verify_base(source, record, parts, inputs=inputs, contract=contract, shared_shaders_verified=shared_shaders_verified)
    update = base | (0xe<<32)
    now = now or datetime.now(timezone.utc)
    with title_output(destination,update) as new:
        out=Path(new)
        for d in ('code','content','meta'): (out/d).mkdir(parents=True)
        for file in (source/'code').iterdir():
            if file.suffix in ('.rpx','.rpl') or file.name=='cos.xml': shutil.copy2(file,out/'code'/file.name)
        for tag,value in [('title_id',f'{update:016X}'),('title_version',f'{version:04X}'),('app_type',APP_TYPE)]:
            node=app.find(tag)
            if node is None: raise ValueError('Missing app.xml field: '+tag)
            node.text=value
        app.write(out/'code/app.xml',encoding='utf-8',xml_declaration=True)
        for file in (source/'meta').iterdir():
            if file.name!='meta.xml': shutil.copy2(file,out/'meta'/file.name)
        node=meta.find('title_version')
        if node is None: raise ValueError('Missing meta.xml title_version')
        node.text=str(version)  # meta.xml identifies the base game, not 0005000E.
        meta.write(out/'meta/meta.xml',encoding='utf-8',xml_declaration=True)
        if parts=='both':
            for name in ('shaders.gsh','shaders.idx','fallback-shaders.bin'):
                file=source/'content'/name
                if file.is_file(): shutil.copy2(file,out/'content'/name)
        if base == MK7_US_BASE:
            from mk7_romfs_hints import HINT_FILES, write_hints
            try:
                write_hints(out/'content', read_ahead=True)
            except (OSError, ValueError) as error:
                for name in HINT_FILES:
                    (out/'content'/name).unlink(missing_ok=True)
                print(f'Mario Kart 7 update streaming hints skipped: {error}', flush=True)
            else:
                print('Mario Kart 7: file read-ahead enabled, course-music precache disabled', flush=True)
        for name in HOME_PREVIEW_FILES:
            file = source/'content'/name
            if name not in record['content'] and file.is_file():
                shutil.copy2(file, out/'content'/name)
        for name in sorted(SHARED_SAVE_METADATA):
            file = source / 'content' / name
            if file.is_file():
                target = out / 'content' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, target)
        # Options belong to this update, including explicit defaults that can
        # override an old base's presence-only no_menu flag or custom shortcut.
        for name in ('language.txt','menu_shortcut.txt'):
            file = source/'content'/name
            (out/'content'/name).write_bytes(file.read_bytes() if file.exists() else (b'-1\n' if name=='language.txt' else b'\n'))
        enabled = source/'content/menu_enabled.txt'
        enabled_value = enabled.read_bytes().strip() if enabled.exists() else (b'0' if (source/'content/no_menu').exists() else b'1')
        if enabled_value not in (b'0',b'1'):
            raise ValueError('Invalid menu enabled setting')
        (out/'content/menu_enabled.txt').write_bytes(enabled_value+b'\n')
        (out/'content'/UPDATE_MARKER).write_bytes((record['identity']+'\n').encode('ascii'))
        if 'built_at' in record:
            write_manifest(out / 'content' / EMBEDDED_BASE_MANIFEST, record)
        details=dict(base_title_id=f'{base:016X}',update_title_id=f'{update:016X}',version=version,
                     built_at=now.isoformat(),parts=parts,version_policy='explicit',base_identity=record['identity'])
        (out/'content/3dii-update.json').write_text(json.dumps(details,indent=2)+'\n')
        links={name:info['size'] for name,info in record['content'].items()
               if not (out/'content'/name).exists()}
        links[BASE_MARKER] = 65
        if 'built_at' in record:
            links[BASE_BUILD_TIME] = len(record['built_at']) + 1
        # PC-only input to the packer. These names become native FST link records,
        # not payload copies. Nintendo's update installer links them to the base.
        (out/'.3dii-base-links.json').write_text(json.dumps(dict(base_title_id=f'{base:016X}',files=links),indent=2)+'\n')
    return details
