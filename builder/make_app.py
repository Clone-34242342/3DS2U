"""Builds the standalone 3Dii U Builder with PyInstaller: builder/dist/3Dii U Builder/3Dii U Builder.exe, which runs anywhere, with no Python
and no toolchain installed.

The app is one program (app.py): the window, the build (--pipeline), and python.exe's part for the repository's tool scripts the build runs.
Its engine/ folder holds what a build needs, in the repository's own layout: the recompiler, runtime and port sources, the build scripts,
devkitPro, the shader compilers, and what the games' runs learned: where their code starts and the render states they met, with the vertex
programs they ran named by fingerprints (shaderlogs.py), as those are the games' own code. None of the games' code or data goes in.
The 3DS system archives aren't in it: they are each user's own files, imported from their emulator into the work folder.
Run: python builder/make_app.py [--release <tag>] (needs the toolchain installed here, as the shader generator is built for the app).
--release: this build's tag, like builder-1.0-beta-2026-11-13. The app carries it and its zip is named after it, which is how an app out
there knows a newer build from its own, whichever release the zip is put under, and hands over to one it downloaded (updater.py); a build
without it never updates itself."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -P leaves the script's folder off the path
import shaderlogs  # noqa: E402

ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, 'dist')
DEVKITPRO = 'C:/devkitPro/opt/devkitpro'
ENGINE_DIRS = ('third_party/3ds-link', 'tools', 'phase0/tools', 'phase0/title_code', 'port','third_party/3dsrecomp/runtime', 'third_party/3dsrecomp/tools', 'third_party/3dsrecomp/games',
               'third_party/cafeglsl_fallback/windows-x86_64', 'third_party/nlohmann', 'third_party/system_archives', 'toolchain/network_ppc', 'third_party/stb', 'third_party/cafeglsl_ppc/cafeglsl-1.0.0-rc1-wiiu-ppc', 'toolchain/aac_ppc',
               'third_party/lua')  # the DS Virtual Console menu's scripts: port/wiiu/lua_all.cpp builds Lua into every game
ENGINE_FILES = ('builder/multiplayer-defaults.json', 'third_party/cafeglsl/glslcompiler.exe', 'third_party/cafeglsl/libwinpthread-1.dll', 'third_party/cafeglsl/zlib1.dll',
                'third_party/3dsrecomp/LICENSE')
# Qt 6.12: Qt 6.11.3 left some Windows PCs' windows white and "Not Responding" (a tester's RX 580, 2026-11-30); 6.12 opens there, and
# its colour-profile calls that abort under Steam Proton are answered by gui.quiet_wine_color_profiles. requirements-windows.txt says the same.
WINDOWS_QT = '6.12.0'
WORK = os.path.join(HERE, 'build_app')  # PyInstaller's own work folder, gone afterwards
NAME = '3Dii U Builder'
# what the build's scripts import that the window's code doesn't (they're run from the repository by path, so PyInstaller can't see them)
SCRIPT_MODULES = ('urllib.request', 'ssl',  # covers.py, when the window is the frozen app
                  'wave',  # tools/make_boot_sound.py, for the window's start-up sound
                  'argparse', 'bisect', 'builtins', 'csv', 'concurrent.futures', 'filecmp', 'glob', 'hashlib', 'mmap', 'runpy', 'shlex', 'zlib',
                  'cryptography.hazmat.primitives.ciphers')  # the last for phase0/tools/pack_wup.py, which packs the WUP
EXCLUDE = ('numpy', 'tkinter', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick', 'PySide6.QtPdf',
           'PySide6.QtMultimedia', 'PySide6.Qt3DCore', 'PySide6.QtCharts', 'PySide6.QtDataVisualization', 'PySide6.QtGraphs', 'PySide6.QtQuick3D')
# PyInstaller takes every Qt Quick module along; the window imports only QtQuick's own (Controls, Layouts, Shapes, Effects, Particles)
KEEP_QML = ('QtQuick', 'QtQml')
DROP_QT = ('Qt6WebEngine', 'Qt6Pdf', 'Qt6Quick3D', 'Qt63D', 'Qt6Charts', 'Qt6DataVisualization', 'Qt6Graphs', 'Qt6Location', 'Qt6Multimedia',
           'Qt6Positioning', 'Qt6RemoteObjects', 'Qt6Scxml', 'Qt6StateMachine', 'Qt6Sensors', 'Qt6Test', 'Qt6TextToSpeech', 'Qt6WebChannel',
           'Qt6WebSockets', 'Qt6WebView', 'Qt6SpatialAudio', 'Qt6VirtualKeyboard', 'Qt6Bluetooth', 'Qt6Nfc', 'Qt6SerialPort', 'QtWebEngineProcess',
           'opengl32sw')


def prune(qt):
    """what the window never loads, out of the app's PySide6 folder"""
    freed = 0
    for d in os.listdir(os.path.join(qt, 'qml')):
        if d not in KEEP_QML:
            p = os.path.join(qt, 'qml', d)
            freed += sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs)
            shutil.rmtree(p)
    for name in os.listdir(qt):
        p = os.path.join(qt, name)
        if os.path.isfile(p) and name.startswith(DROP_QT):
            freed += os.path.getsize(p)
            os.remove(p)
    # ui/Main.qml uses the Basic style alone, and FluentWinUI3's images have the app's deepest paths, past what Extract All unzips in deep folders
    for d in ('translations', 'resources', *(os.path.join('qml', 'QtQuick', 'Controls', s) for s in
                                             ('FluentWinUI3', 'Fusion', 'Imagine', 'Material', 'Native', 'Universal', 'Windows', 'designer'))):
        p = os.path.join(qt, d)
        if os.path.isdir(p):
            freed += sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs)
            shutil.rmtree(p)
    return freed


def shadergen():
    """the shader generator, built with this PC's host compiler (LLVM and MinGW) through build3ds, as the app has none"""
    import importlib.util
    spec = importlib.util.spec_from_file_location('build3ds', os.path.join(ROOT, 'tools', 'win', 'build3ds.py'))
    b3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b3)
    b3.WORK = os.path.join(ROOT, 'build_win_builder').replace('\\', '/')
    return b3.build_shadergen(types.SimpleNamespace(jobs=4, force=False, extra_flags=None, only=None, opt=None))


def bundle_logs(src, dst):
    """A game's shader logs as the app ships them (shaderlogs.py): fragment records as they are, each vertex record as a fingerprint or a recipe,
    as its program words are the game's code. dvlb.bin is that code too, and the other_ files are other games' copies: the build makes both again
    from the dump. Returns (records as recipes, records left out)."""
    logs, out = os.path.join(src, 'shader_logs'), os.path.join(dst, 'shader_logs')
    os.makedirs(out, exist_ok=True)
    catalog = os.path.join(logs, 'observed_fragments.json')
    if os.path.isfile(catalog): shutil.copy2(catalog, out)
    dvlb = os.path.join(logs, 'dvlb.bin')
    progs = shaderlogs.programs(dvlb) if os.path.isfile(dvlb) else set()
    stale = progs and not os.path.isfile(os.path.join(logs, 'dvlb.gsl'))  # a dvlb.bin from before dvlb_to_log.py kept geometry programs whole
    recipes, shipped = 0, set()
    for f in [f for f in os.listdir(logs) if f.endswith('.vsf')]:
        shutil.copy2(os.path.join(logs, f), os.path.join(out, f))
    for f in [f for f in os.listdir(logs) if f.endswith('.vsr')]:  # made from a dump this repository doesn't keep (shaderlogs.py --recipes)
        shutil.copy2(os.path.join(logs, f), os.path.join(out, f))
        with open(os.path.join(logs, f), 'rb') as h:
            made = list(shaderlogs.recipes(h.read()))
        shipped.update((entry, fp, tail) for entry, fp, tail, _, _ in made)
        recipes += len(made)
    srcs, cache, left = shaderlogs.sources(src), {}, 0  # a tested game's own code.bin and romfs.bin
    for f in os.listdir(logs):
        if not f.endswith('.bin') or f in ('dvlb.bin', 'neighborhood_fs.bin') or f.startswith('other_'):
            continue
        with open(os.path.join(logs, f), 'rb') as h:
            d = h.read()
        if stale and any(r[0] == 'gsx' for r in shaderlogs.records(d)):
            print(f'{os.path.basename(src)}: its geometry shader records ship cut short (no dvlb.gsl beside its dvlb.bin): build the game again')
            stale = False
        frag, vsf, vsr, missing = shaderlogs.split(d, progs, srcs, cache, covered=shipped)
        made = list(shaderlogs.recipes(vsr))
        recipes += len(made)
        shipped.update((entry, fp, tail) for entry, fp, tail, _, _ in made)
        left += len(missing)
        for name, data in ((f, frag), (f[:-4] + '.vsf', vsf), (f[:-4] + '.vsr', vsr)):
            if data:
                with open(os.path.join(out, name), 'wb') as h:
                    h.write(data)
    for f in os.listdir(logs):
        if not f.endswith('.vsf') or f.startswith('other_'):
            continue
        with open(os.path.join(logs, f), 'rb') as h:
            captured = list(shaderlogs.fingerprint_records(h.read()))
        if not captured:
            continue
        path = os.path.join(out, f)
        if os.path.isfile(path):
            with open(path, 'rb') as h:
                captured = [*shaderlogs.fingerprint_records(h.read()), *captured]
        with open(path, 'wb') as h:
            h.write(b''.join(dict.fromkeys(captured)))
    shaderlogs.close(srcs)
    return recipes, left


def bundle_engine(engine):
    """the build engine, in the repository's layout, so the app builds wherever it is"""
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    import observation_catalog
    import setup_fallback_compiler
    setup_fallback_compiler.ensure('windows-x86_64')
    observation_catalog.validate(ROOT)
    def skip(folder, names):  # caches, links WSL left that Windows can't open (third_party/3dsrecomp/games/*/profile.txt), and the tools
        # for testing on this PC's own console (its address, this PC's paths), which no build runs
        console = os.path.normcase(folder) == os.path.normcase(os.path.join(ROOT, 'tools'))
        return [n for n in names if n == '__pycache__' or n.endswith('.pyc') or (console and n.startswith('console_'))
                or os.lstat(os.path.join(folder, n)).st_file_attributes & 0x400]
    for d in ENGINE_DIRS:
        shutil.copytree(os.path.join(ROOT, d), os.path.join(engine, d), ignore=skip)
    for f in ENGINE_FILES:
        os.makedirs(os.path.dirname(os.path.join(engine, f)), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, f), os.path.join(engine, f))
    observation_catalog.validate(engine)
    import package_audit
    package_audit.verify(ROOT, engine, (*ENGINE_DIRS, *ENGINE_FILES))
    recipes = left = 0
    for g in sorted(os.listdir(os.path.join(ROOT, 'games')) if os.path.isdir(os.path.join(ROOT, 'games')) else []):  # optional local learned data
        src, dst = os.path.join(ROOT, 'games', g), os.path.join(engine, 'games', g)
        if os.path.isfile(os.path.join(src, 'functions.txt')):
            os.makedirs(dst, exist_ok=True)
            shutil.copy2(os.path.join(src, 'functions.txt'), dst)
        if os.path.isdir(os.path.join(src, 'shader_logs')):
            made, missing = bundle_logs(src, dst)
            recipes, left = recipes + made, left + missing
            if missing:
                print(f'{g}: {missing} unresolved vertex records')
    print(f'shader logs: {recipes} vertex records as recipes, {left} unresolved; source data absent or unmatched')
    # libstdc++'s policy-based data structures: nothing here uses them, and theirs are the deepest paths, past what Windows can copy in a deep folder.
    # binutils' bfd-plugins: nm and ld load each file there as a DLL, and its libdep.a (a static library) made Windows stop a build with a
    # "bad image" box on a tester's PC (issue 1); the builds use no plugin
    shutil.copytree(DEVKITPRO, os.path.join(engine, 'devkitpro'), ignore=shutil.ignore_patterns('pb_ds', 'bfd-plugins'))
    os.makedirs(os.path.join(engine, 'bin'))
    shutil.copy2(shadergen(), os.path.join(engine, 'bin', 'shadergen.exe'))
    with open(os.path.join(engine, 'stamp.txt'), 'w') as f:  # which engine this is: app.py starts the compiled cache over for another one
        f.write(str(time.time_ns()))
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(engine) for f in fs)


def make_icon(path):
    """the window's icon as a Windows .ico, at the sizes Explorer and the taskbar use"""
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtGui import QGuiApplication
    from PIL import Image
    QGuiApplication(['make_app'])
    import gui
    png = path + '.png'
    gui.draw_icon(256).save(png)
    Image.open(png).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    os.remove(png)


def version_resource(path, version):
    """the exe's Details tab (product, publisher, version): an unsigned exe with none is what antivirus guesses flag (a tester's
    Defender quarantined 1.0.2's)"""
    from PyInstaller.utils.win32 import versioninfo as v
    import credits
    nums = tuple(([int(n) for n in version.split('.') if n.isdigit()] + [0] * 4)[:4])
    strings = {'CompanyName': '3Dii U', 'FileDescription': NAME, 'FileVersion': version, 'InternalName': NAME, 'LegalCopyright': credits.LICENCE,
               'OriginalFilename': NAME + '.exe', 'ProductName': NAME, 'ProductVersion': version}
    info = v.VSVersionInfo(ffi=v.FixedFileInfo(filevers=nums, prodvers=nums),
                           kids=[v.StringFileInfo([v.StringTable('040904B0', [v.StringStruct(k, s) for k, s in strings.items()])]),
                                 v.VarFileInfo([v.VarStruct('Translation', [1033, 1200])])])
    with open(path, 'w', encoding='utf-8') as f:
        f.write(str(info))


def unconfirmed(compat, games, catalog_games=None):
    """the games compat.json calls Complete that have no confirmed shader list under games (shaderlogs.py --confirm): built without it, such a
    game could lose shaders the build it was confirmed with had"""
    def listed(slug):
        return any(os.path.isfile(path) and os.path.getsize(path) > 0 for path in
                   (os.path.join(base, slug, 'shader_logs', shaderlogs.CONFIRMED)
                    for base in (games, catalog_games) if base))
    return sorted(g['slug'] for k, g in compat.items() if not k.startswith('_') and g['status'] == 'Complete' and not listed(g['slug']))


WINDOW_SOURCES = ('Bridge.cs', 'Ui.cs', 'Styles.cs', 'MainWindow.cs', 'Pages.cs', 'Extras.cs')
WINDOW_REFERENCES = ('WPF/PresentationFramework.dll', 'WPF/PresentationCore.dll', 'WPF/WindowsBase.dll', 'System.Xaml.dll', 'System.Web.Extensions.dll',
                     'System.Windows.Forms.dll', 'System.Core.dll', 'WPF/UIAutomationProvider.dll', 'WPF/UIAutomationTypes.dll')


def compile_window(exe, icon):
    """The C# window (cswindow/) as exe, compiled by the C# compiler of the .NET Framework 4.8 every Windows 10 and 11 carries: the window
    then needs nothing installed. Its icon is the app's."""
    framework = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Microsoft.NET', 'Framework64', 'v4.0.30319')
    csc = os.path.join(framework, 'csc.exe')
    if not os.path.isfile(csc):
        sys.exit(f'The C# window needs the .NET Framework 4 compiler: {csc} is missing')
    folder = os.path.join(HERE, 'cswindow')
    cmd = [csc, '/nologo', '/target:winexe', '/optimize+', '/warn:3', f'/out:{exe}'] + ([f'/win32icon:{icon}'] if icon else [])
    cmd += [f'/r:{os.path.join(framework, r)}' for r in WINDOW_REFERENCES]
    cmd += [os.path.join(folder, s) for s in WINDOW_SOURCES]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode or not os.path.isfile(exe):
        sys.exit('The C# window did not compile:\n' + done.stdout + done.stderr)
    return exe


def made_sounds():
    """the window's sounds, made here once (seconds of Python a user's first start must not spend), in the work folder"""
    import sounds
    folder = tempfile.mkdtemp(prefix='3diiu-sounds-')  # beside nothing PyInstaller cleans; the system's temp folder clears it
    real = sounds.BUNDLED
    sounds.BUNDLED = folder  # what's made here, not what a source run kept
    try:
        made = sounds.load(folder, make_ambient=True)
    finally:
        sounds.BUNDLED = real
    assert all(made[n] is not None for n in sounds.NAMES), 'a sound could not be made'
    return folder


def release_tag(argv, version):
    """the tag after --release, or '' without one; an exit if it isn't one of this version's"""
    if '--release' not in argv:
        return ''
    import updater
    tag = (argv[argv.index('--release') + 1:] + [''])[0]
    if not updater.tag_key(tag) or not tag.startswith(f'builder-{version}-'):
        sys.exit(f'--release takes this build\'s tag, like builder-{version}-beta-2026-11-13')
    return tag


def archive_app(name):
    # Keep the existing release in place until its replacement opens and passes ZIP's CRC checks.
    with tempfile.TemporaryDirectory(prefix='.3diiu-zip-', dir=OUT) as staging:
        made = shutil.make_archive(os.path.join(staging, 'app'), 'zip', OUT, NAME)
        with zipfile.ZipFile(made) as archive:
            if f'{NAME}/{NAME}.exe' not in archive.namelist():
                raise ValueError('The new Builder ZIP is missing its executable.')
            if bad := archive.testzip():
                raise ValueError(f'The new Builder ZIP did not verify: {bad}.')
        target = os.path.join(OUT, name + '.zip')
        os.replace(made, target)
        return target


def main():
    import PySide6
    if sys.platform == 'win32' and PySide6.__version__ != WINDOWS_QT:
        sys.exit(f'Windows packages require the Qt {WINDOWS_QT} runtime they were tested with. '
                 'Run: python -m pip install -r builder/requirements-windows.txt')
    import PyInstaller.__main__
    import gui
    release = release_tag(sys.argv, gui.VERSION)
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    import observation_catalog
    observation_catalog.validate(ROOT)
    with open(os.path.join(HERE, 'compat.json'), encoding='utf-8') as f:
        loose = unconfirmed(json.load(f), os.path.join(ROOT, 'games'), str(observation_catalog.directory(ROOT) / 'games'))
    if loose:
        sys.exit('Complete in compat.json, but with no confirmed shader list (shaderlogs.py --confirm): ' + ', '.join(loose))
    os.makedirs(WORK, exist_ok=True)
    ico = os.path.join(WORK, 'icon.ico')
    make_icon(ico)
    with open(ico, 'rb') as f:
        icon_bytes = f.read()  # for the C# window, after PyInstaller is done with its work folder
    details = os.path.join(WORK, 'version.txt')
    version_resource(details, gui.VERSION)
    args = [os.path.join(HERE, 'app.py'), '--name', NAME, '--windowed', '--onedir', '--noconfirm', '--clean', '--distpath', OUT,
            '--workpath', WORK, '--specpath', WORK, '--icon', ico, '--version-file', details, '--paths', HERE,
            '--add-data', f'{os.path.join(HERE, "ui")}{os.pathsep}ui',
            '--add-data', f'{os.path.join(HERE, "compat.json")}{os.pathsep}.',
            '--add-data', f'{os.path.join(HERE, "faq.json")}{os.pathsep}.',
            '--add-data', f'{os.path.join(HERE, "HOMEBREW_GUIDE.txt")}{os.pathsep}.',
            '--add-data', f'{os.path.join(HERE, "lang")}{os.pathsep}lang',  # the window's translations (gui.ui_strings)
            *[a for name in sorted(os.listdir(HERE)) if name.startswith('faq.') and name.endswith('.json') and name != 'faq.json'
              for a in ('--add-data', f'{os.path.join(HERE, name)}{os.pathsep}.')],  # the help in each language (gui.faq_for)
            '--add-data', f'{made_sounds()}{os.pathsep}sounds',  # its clicks and ambient loop, ready-made (sounds.py)
            '--add-data', f'{os.path.join(HERE, "icon.png")}{os.pathsep}.',
            '--add-data', f'{os.path.join(HERE, "bin", "makerom.exe")}{os.pathsep}bin',
            '--collect-submodules', 'pyctr', '--hidden-import', 'gui', '--hidden-import', 'covers', '--hidden-import', 'cia_to_decrypted_3ds', '--hidden-import', 'wup_update']
    for m in SCRIPT_MODULES:
        args += ['--hidden-import', m]
    for m in EXCLUDE:
        args += ['--exclude-module', m]
    # Match Windows' DLL search order: a tool on PATH (such as Poppler) can carry
    # an incompatible icuuc.dll that PyInstaller otherwise bundles instead of using Windows' own.
    previous_path = os.environ.get('PATH')
    os.environ['PATH'] = os.path.join(os.environ['WINDIR'], 'System32') + os.pathsep + (previous_path or '')
    try:
        PyInstaller.__main__.run(args)
    finally:
        if previous_path is None:
            os.environ.pop('PATH', None)
        else:
            os.environ['PATH'] = previous_path
    shutil.rmtree(WORK, ignore_errors=True)
    freed = prune(os.path.join(OUT, NAME, '_internal', 'PySide6'))
    engine = bundle_engine(os.path.join(OUT, NAME, 'engine'))
    print(f'{NAME}: {os.path.join(OUT, NAME, NAME + ".exe")} ({freed >> 20} MB of unused Qt left out, engine {engine >> 20} MB)')
    app = os.path.join(OUT, NAME)
    with open(os.path.join(HERE, 'app_readme.txt'), encoding='utf-8') as f:
        readme = f.read().replace('{version}', gui.VERSION)
    with open(os.path.join(app, 'Read me first.txt'), 'w', encoding='utf-8') as f:
        f.write(readme)
    shutil.copyfile(os.path.join(HERE, 'app_notices.txt'), os.path.join(app, 'Third-party notices.txt'))
    shutil.copyfile(os.path.join(HERE, 'HOMEBREW_GUIDE.txt'), os.path.join(app, 'Homebrew import guide.txt'))
    # the same app under a name of its own, which starts drawn without the graphics card's driver (app.py, SAFE_MODE): for a PC whose
    # window stays white. The exe carries its code; the copy shares _internal and engine with it.
    shutil.copy2(os.path.join(app, NAME + '.exe'), os.path.join(app, f'{NAME} (safe mode).exe'))
    # the C# window (cswindow/): drawn by Windows' own WPF instead of Qt Quick, on the same engine (app.py --service)
    if not os.path.isfile(ico):  # PyInstaller's work folder may be gone by now: the icon as it was made
        os.makedirs(os.path.dirname(ico), exist_ok=True)
        with open(ico, 'wb') as f:
            f.write(icon_bytes)
    print(f'C# window: {compile_window(os.path.join(app, NAME + " (C#).exe"), ico)}')
    import aroma_support
    module = os.environ.get('THREEDII_AROMA_MODULE')
    source = os.environ.get('THREEDII_AROMA_SOURCE')
    if not module or not source:
        sys.exit('Set THREEDII_AROMA_MODULE and THREEDII_AROMA_SOURCE to include the Homebrew update loader and corresponding source.')
    aroma_support.bundle(app, module, source)

    # the app's licence (EUPL-1.2) and every bundled part's notice and full licence text, as the licences ask of a binary release
    shutil.copyfile(os.path.join(ROOT, 'LICENSE'), os.path.join(app, 'LICENSE.txt'))
    shutil.copyfile(os.path.join(ROOT, 'THIRD_PARTY_LICENSES.md'), os.path.join(app, 'THIRD_PARTY_LICENSES.md'))
    # Pillow (vcmenu.py draws and packs the DS Virtual Console menu's pictures with it): its licence, with the image libraries its wheel carries
    import importlib.metadata
    pillow = next(f for f in importlib.metadata.distribution('pillow').files if f.name.upper().startswith('LICENSE'))
    shutil.copyfile(pillow.locate(), os.path.join(app, 'Pillow LICENSE.txt'))
    import user_files
    leaked = user_files.bundled(app)
    if leaked:  # keys and console dumps are each user's own: an app carrying one must never ship
        sys.exit('The app holds files only a user may supply, so it was not packed:\n  ' + '\n  '.join(leaked))
    shutil.copyfile(os.path.join(app, 'engine', 'stamp.txt'), os.path.join(app, '_internal', 'stamp.txt'))  # app.py: one version, not two mixed
    if release:  # updater.py: the release this app is, which an older app checks before it takes it
        with open(os.path.join(app, '_internal', 'release.txt'), 'w') as f:
            f.write(release)
    files = sum(len(fs) for _, _, fs in os.walk(app)) + 1  # and files.txt, which app.py checks by that a tester unzipped the whole app
    with open(os.path.join(app, '_internal', 'files.txt'), 'w') as f:
        f.write(str(files))
    # a release's zip is named after its tag, which is how the updater knows the build (updater.NAMED), with no spaces for GitHub to change
    z = archive_app(release.replace('builder-', '3Dii-U-Builder-', 1) if release else f'{NAME} {gui.VERSION} beta')
    print(f'for testers: {z} ({os.path.getsize(z) >> 20} MB)')


if __name__ == '__main__':
    main()
