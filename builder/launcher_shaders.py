"""Validate launcher shader packages and prepare a deduplicated library on the PC."""
import hashlib
import json
import re
import shutil

from shared_archives import digest_file, publish_file
from wup_update import write_manifest

NAMESPACE = 'edc83de4-6e36-4d27-961a-7a42dcaab123'
DEVICES = ('nand', 'usb', 'sd')
LEGACY_DEVICES = ('save',)
DEFAULT_DEVICE = 'nand'
FILES = ('shaders.gsh', 'shaders.idx', 'fallback-shaders.bin')


def _hex(value, size):
    return isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{size}}}', value) is not None


def _encode(record):
    return (json.dumps(record, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')


def _validate_manifest(manifest, installed, shader_contract):
    if (not isinstance(manifest, dict) or manifest.get('format') != 1 or manifest.get('kind') != 'shaders'
            or manifest.get('library_namespace') != NAMESPACE or installed.get('library_namespace') != NAMESPACE
            or manifest.get('storage', 'usb') not in DEVICES + LEGACY_DEVICES
            or not _hex(shader_contract, 64) or manifest.get('shader_contract') != shader_contract):
        raise ValueError('Incompatible launcher shader package')
    inputs = manifest.get('inputs')
    title = inputs.get('program_id', '').lower() if isinstance(inputs, dict) and isinstance(inputs.get('program_id'), str) else ''
    expected = {record['path']: record['sha256'] for record in installed['effective']
                if record['path'] in ('code.bin', 'exheader.bin')}
    if (not _hex(title, 16) or inputs != installed.get('inputs') or len(expected) != 2
            or manifest.get('program_sha256') != expected):
        raise ValueError('Shader package does not match installed game inputs')

    files = manifest.get('files')
    if not isinstance(files, dict) or set(files) != set(FILES):
        raise ValueError('Shader package is missing required files')
    for name, record in files.items():
        if (not isinstance(record, dict) or not _hex(record.get('sha256'), 64)
                or type(record.get('size')) is not int or record['size'] <= 0):
            raise ValueError(f'Invalid shader record: {name}')
    return title, files


def _verify_file(source, name, record):
    if source.is_symlink() or not source.is_file() or source.stat().st_size != record['size']:
        raise ValueError(f'Shader file size or type mismatch: {name}')
    if digest_file(source) != record['sha256']:
        raise ValueError(f'Shader checksum mismatch: {name}')


def install(package, store, installed, shader_contract):
    """Import one shader generation for a verified installed-program manifest."""
    manifest = json.loads((package / 'manifest.json').read_text(encoding='utf-8'))
    title, files = _validate_manifest(manifest, installed, shader_contract)
    for name, record in files.items():
        _verify_file(package / name, name, record)

    blobs = store / 'blobs'
    generations = store / 'games' / title / 'generations'
    blobs.mkdir(parents=True, exist_ok=True)
    generations.mkdir(parents=True, exist_ok=True)
    for name, record in files.items():
        def copy(destination):
            with (package / name).open('rb') as source:
                shutil.copyfileobj(source, destination)
        publish_file(blobs / record['sha256'], copy, record['sha256'])

    payload = _encode(manifest)
    generation = hashlib.sha256(payload).hexdigest()
    publish_file(generations / f'{generation}.json', lambda stream: stream.write(payload), generation)
    selected = generations.parent / 'active.json'
    active = json.loads(selected.read_bytes()).get('current') if selected.is_file() else None
    if active != generation:
        write_manifest(selected, {'current': generation, 'previous': active})
    return generation

def rollback(store, installed, shader_contract):
    """Verify the previous generation against the current game before selecting it."""
    program_id = installed.get('inputs', {}).get('program_id')
    if not isinstance(program_id, str) or not _hex(program_id.lower(), 16):
        raise ValueError('Invalid installed game ID')
    game = store / 'games' / program_id.lower()
    selection = game / 'active.json'
    state = json.loads(selection.read_bytes())
    current, previous = state.get('current'), state.get('previous')
    if not _hex(current, 64) or not _hex(previous, 64) or current == previous:
        raise ValueError('No previous shader generation to restore')
    payload = (game / 'generations' / f'{previous}.json').read_bytes()
    if hashlib.sha256(payload).hexdigest() != previous:
        raise ValueError('Previous shader manifest checksum mismatch')
    _, files = _validate_manifest(json.loads(payload), installed, shader_contract)
    for name, record in files.items():
        _verify_file(store / 'blobs' / record['sha256'], name, record)
    write_manifest(selection, {'current': previous, 'previous': current})
    return previous
