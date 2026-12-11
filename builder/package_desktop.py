"""Build 3DS2U desktop packages with toolchains from verified release bundles."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import types

import make_app

ROOT = Path(make_app.ROOT)
HERE = Path(make_app.HERE)


def current_shadergen(directory):
    sys.path.insert(0, str(ROOT / 'tools/win'))
    import build3ds

    build3ds.WORK = directory.as_posix()
    if compiler := os.environ.get('THREEDII_PACKAGER_CXX'):
        build3ds.HOST_CXX = [compiler]
    if os.environ.get('THREEDII_SHADERGEN'):
        raise ValueError('Unset THREEDII_SHADERGEN so the release builds the current generator')
    return build3ds.build_shadergen(types.SimpleNamespace(jobs=4))


def copy_engine(base, destination):
    shutil.copytree(base / 'engine', destination)
    roots = ('builder/multiplayer-defaults.json', *make_app.ENGINE_DIRS, *make_app.ENGINE_FILES)
    tracked = subprocess.check_output(['git', 'ls-files', '-z', '--', *roots], cwd=ROOT)
    for name in tracked.decode().split('\0'):
        if not name:
            continue
        relative = Path(name)
        source = ROOT / relative
        if source.is_symlink() or not source.is_file():
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    generator = current_shadergen(destination.parent.parent / '_shadergen')
    shutil.copy2(generator, destination / 'bin' / Path(generator).name)
    (destination / 'stamp.txt').write_text(str(time.time_ns()), encoding='ascii')
    return sum(item.stat().st_size for item in destination.rglob('*') if item.is_file())


def package_windows(base, output, release):
    import aroma_support

    make_app.OUT = str(output)
    make_app.WORK = str(output / '_freeze')
    make_app.bundle_engine = lambda engine: copy_engine(base, Path(engine))
    aroma_support.bundle = lambda app, *_: shutil.copytree(base / 'Aroma support', Path(app) / 'Aroma support')
    os.environ['THREEDII_AROMA_MODULE'] = 'bundled'
    os.environ['THREEDII_AROMA_SOURCE'] = 'bundled'
    shutil.copy2(base / '_internal/bin/makerom.exe', HERE / 'bin/makerom.exe')
    sys.argv = [sys.argv[0], '--release', release]
    make_app.main()


def package_linux(base, output, release):
    import importlib.metadata
    import PyInstaller.__main__
    import user_files

    resources = [HERE / item for item in ('ui', 'lang', 'compat.json', 'HOMEBREW_GUIDE.txt', 'icon.png')]
    resources += sorted(HERE.glob('faq*.json'))
    args = [str(HERE / 'app.py'), '--name', '3DS2U', '--onedir', '--noconfirm',
            '--distpath', str(output), '--workpath', str(output / '_freeze'),
            '--specpath', str(output / '_freeze'), '--paths', str(HERE),
            '--collect-submodules', 'pyctr']
    for resource in resources:
        args += ['--add-data', f'{resource}:{resource.name if resource.is_dir() else "."}']
    args += ['--add-data', f'{base / "_internal/bin/makerom"}:bin',
             '--add-data', f'{make_app.made_sounds()}:sounds']
    for module in ('gui', 'covers', 'cia_to_decrypted_3ds', 'wup_update', *make_app.SCRIPT_MODULES):
        args += ['--hidden-import', module]
    for module in make_app.EXCLUDE:
        args += ['--exclude-module', module]
    PyInstaller.__main__.run(args)
    app = output / '3DS2U'
    copy_engine(base, app / 'engine')
    shutil.copytree(base / 'Aroma support', app / 'Aroma support')
    for source, name in ((ROOT / 'LICENSE', 'LICENSE.txt'),
                         (ROOT / 'THIRD_PARTY_LICENSES.md', 'THIRD_PARTY_LICENSES.md'),
                         (HERE / 'app_notices.txt', 'Third-party notices.txt'),
                         (HERE / 'HOMEBREW_GUIDE.txt', 'Homebrew import guide.txt')):
        shutil.copy2(source, app / name)
    pillow = next(item for item in importlib.metadata.distribution('pillow').files
                  if item.name.upper().startswith('LICENSE'))
    shutil.copy2(pillow.locate(), app / 'Pillow LICENSE.txt')
    internal = app / '_internal'
    (internal / 'release.txt').write_text(release, encoding='ascii')
    shutil.copy2(app / 'engine/stamp.txt', internal)
    leaked = user_files.bundled(app)
    if leaked:
        raise ValueError(f'Private inputs in desktop package: {leaked}')
    (internal / 'files.txt').write_text(str(sum(item.is_file() for item in app.rglob('*')) + 1), encoding='ascii')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--release', required=True)
    args = parser.parse_args()
    pack = package_windows if os.name == 'nt' else package_linux
    pack(args.base.resolve(), args.out.resolve(), args.release)


if __name__ == '__main__':
    main()
