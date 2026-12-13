"""The builder's window. ui/Main.qml draws it; App holds what it shows and does what its buttons ask, running pipeline.py for the build.

Questions come up inside the window one at a time: a choice that asks several things is a generator that yields each question and is sent the
answer (App.run_flow), and messages wait their turn in the same queue."""
import base64
import hashlib
import functools
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import shiboken6
from PySide6.QtCore import QBuffer, QIODevice, QObject, Property, QSettings, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication, QIcon, QImage, QPixmap
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QSystemTrayIcon

import covers
import credits
import decrypt
import dumps
import jingle
import mods
import multiplayer
import pipeline
import saveedit
import saves
import sounds
import updater
import user_files
import wiiu_ftp

APP, VERSION = credits.APP, credits.VERSION
HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, 'frozen', False)
WIN = sys.platform == 'win32'
NO_WINDOW = 0x08000000 if WIN else 0  # the build's compilers would each open a console window otherwise
DUMPS = '3DS games (*.3ds *.cci *.cia *.cxi *.app *.3dsx);;All files (*.*)'
DUMP_EXTS = ('.3ds', '.cci', '.cia', '.cxi', '.app', '.3dsx')
STAGE_OF = {n: i for i, (n, _) in enumerate(pipeline.STAGES)}
# What the art lines show of each choice: a word or two, so the Art menu's right column fits them whole
NO_ART = "Game's icon"
NO_ICON_ART = 'VC game icon'  # the game's own SMDH with the shared Virtual Console frame
NO_BEZEL = 'Black'  # the GamePad beside the screens without a picture
NO_PAD_ART = 'Same as TV'  # the GamePad's start-up screen without a picture of its own
NO_SAVE = 'None'  # no 3DS save packed in
NO_GAME_SOUND = 'Default'  # a game without a start-up sound of its own: the one for every game, if there is one
CUSTOM = 'Custom'  # a picture or sound the player chose
BOOT_SOUND = os.path.join(os.path.dirname(pipeline.ARCHIVES), 'boot_sound.btsnd')  # where every build picks it up (tools/make_game_title.py)
GAME_SOUNDS = os.path.join(os.path.dirname(BOOT_SOUND), 'boot_sounds')  # a game's own, <title id>.btsnd
LIBRARY_MAX = 40  # games the Games page remembers
# What each of "Your Files" is and how to get it from your own consoles: the Info buttons, and the message when one is missing.
# Testers asked what the system files were and how to get seeddb.bin (Nov 9 and 10).
HELP = {
    'keys': ('3DS keys',
             'Press "Folder" and choose the folder with boot9.bin from your own 3DS (and seeddb.bin, if you have it). Only encrypted game '
             'dumps need them.\n\n'
             'Get them with GodMode9 on a 3DS with custom firmware:\n'
             '•  boot9.bin: open [M:] MEMORY VIRTUAL, highlight boot9.bin and press Y. Open [0:] SDCARD, press Y again and choose Copy.\n'
             '•  seeddb.bin: press HOME, choose More..., then Build support files. It lands in gm9/out on the SD card. Some eShop games '
             'need it.\n\n'
             'One folder can hold everything from your 3DS: boot9.bin, seeddb.bin, and the 0004009b and 000400db folders. Choose it here or '
             'under 3DS system files, and the builder takes all of it.'),
    'otp': ('Wii U otp.bin',
            'A small file (exactly 1024 bytes) from your own Wii U. The game is packed with a key from it so your console installs it. The '
            'builder never shows or stores that key.\n\n'
            'It comes from a Wii U with Aroma: run Wii U NAND Dumper, choose Dump OTP, and otp.bin is written to the SD card. If you already '
            'made a NAND backup when setting up Aroma, otp.bin is in that backup.\n\n'
            'On the PC, press "File" and choose it. Keep it private: it is unique to your console.'),
    'system': ('3DS system files',
               'Press "Folder" and choose the folder with the 0004009b and 000400db folders from your own 3DS, or Azahar\'s user folder. '
               'They hold the 3DS font, the parts Miis are drawn from, and the word list games check names against. Games need them, and a '
               'game dump doesn\'t have them.\n\n'
               'Get them one of two ways:\n'
               '•  GodMode9 on your 3DS: open [1:] SYSNAND CTRNAND, then title. Highlight 0004009b, press Y, open [0:] SDCARD, press Y '
               'again and choose Copy (not Move). Copy 000400db the same way, next to it.\n'
               '•  Azahar: File > Set Up System Files, with the Artic Setup Tool running on your 3DS. The builder then finds them by itself.\n\n'
               'Copied with GodMode9 they are encrypted: put your boot9.bin in the same folder, and the builder opens them with it. It keeps '
               'them for every game after.'),
}


# ---- settings, the PC's drives, and words for what was chosen
def settings_file():
    base = os.environ.get('APPDATA') if WIN else os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base or HERE, APP, 'settings.json')


def covers_folder():
    return os.path.join(os.path.dirname(settings_file()), 'covers')


FROM_SGDB, FROM_TDB = 'SteamGridDB', 'GameTDB'


def picked(path):
    """whether a picture is one the player chose, not one fetched into the covers folder (covers.py)"""
    return bool(path) and os.path.dirname(os.path.abspath(path)) != os.path.abspath(covers_folder())


def fetched_icon(path, game):
    """Only the downloader's exact names for this game inside its own cache are legacy automatic icons."""
    if not path or os.path.normcase(os.path.dirname(os.path.abspath(path))) != os.path.normcase(os.path.abspath(covers_folder())):
        return False
    stem, suffix = os.path.splitext(os.path.basename(path))
    return suffix.lower() in ('.png', '.jpg') and stem in (f'sgdb_{game.title_id:016x}_icon', covers.game_code(game.product))


def source(path):
    """a picture's line in the window: where it was fetched from, or that the player chose it"""
    if picked(path):
        return CUSTOM
    return FROM_SGDB if os.path.basename(path).startswith('sgdb_') else FROM_TDB


def load_settings():
    try:
        return json.load(open(settings_file(), encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    path = Path(settings_file())
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.settings-', suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(s, stream, indent=1)
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# ---- the window's languages: lang/<code>.json maps each English text of the window to its translation. A text missing there stays English,
# so a translation can grow a piece at a time. "system" follows Windows' display language.
LANG_DIR = os.path.join(HERE, 'lang')
LANGUAGE_NAMES = {'en': 'English', 'nl': 'Nederlands', 'fr': 'Français', 'es': 'Español', 'de': 'Deutsch',
                  'ja': '日本語', 'zh': '简体中文', 'ko': '한국어', 'pt': 'Português (Brasil)', 'it': 'Italiano', 'ru': 'Русский', 'pl': 'Polski'}


def ui_languages():
    """the languages the window can show: English, and every lang/<code>.json that reads"""
    codes = ['en'] + sorted(n[:-5] for n in os.listdir(LANG_DIR) if n.endswith('.json') and n[:-5] != 'en') if os.path.isdir(LANG_DIR) else ['en']
    return codes


def system_language():
    from PySide6.QtCore import QLocale
    for name in QLocale.system().uiLanguages():  # Windows' display languages, most wanted first
        code = name.replace('_', '-').split('-')[0].lower()
        if code in ui_languages():
            return code
    return 'en'


def ui_strings(code):
    """the translations for a language: {} for English, or one that can't be read"""
    if code == 'en':
        return {}
    try:
        with open(os.path.join(LANG_DIR, code + '.json'), encoding='utf-8') as f:
            strings = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in strings.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(strings, dict) else {}


def faq_for(code):
    """the questions and answers in a language: faq.<code>.json where there is one, else faq.json"""
    for name in ([f'faq.{code}.json'] if code != 'en' else []) + ['faq.json']:
        try:
            with open(os.path.join(HERE, name), encoding='utf-8') as f:
                faq = json.load(f)
        except (OSError, ValueError):
            continue
        faq = [e for e in faq if isinstance(e, dict) and isinstance(e.get('q'), str) and isinstance(e.get('a'), str) and e['q'] and e['a']] \
            if isinstance(faq, list) else []
        if faq:
            return faq
    return []


# ---- the compatibility list, fresh from GitHub: new playtests reach the window without a new app. Kept beside the settings with the app version
# that fetched it, so a newer app starts again from the list it ships.
PLAY_RESULTS = {'great': 'Plays great', 'issues': 'Plays, with issues', 'broken': "Doesn't work"}  # App.reportPlay's answers
PLAY_ON = {'wiiu': 'Wii U', 'cemu': 'Cemu'}  # where it was played


def playtest_body(h, result, notes, on):
    """a playtest report's text on GitHub: fields tools/compat_from_issue.py reads back once the team approves the report (the label
    compat-approved), the notes last. h is a history entry; result a PLAY_RESULTS key; on a PLAY_ON key."""
    return (f'**Game:** {h.get("name", "")} (`{h.get("title", "").upper()}`)\n**Builder:** {h.get("version", VERSION)}\n'
            f'**Built:** {h.get("when", "")}\n**How it played:** {PLAY_RESULTS[result]}\n**On:** {PLAY_ON[on]}\n\n'
            f'**Notes:**\n{private(notes.strip()) or "(none)"}\n')
PROJECT_URL = 'https://github.com/Clone-34242342/3DS-to-Wii-U-Converter'
COMPAT_URL = 'https://raw.githubusercontent.com/J-Glitch2502/3dii-u/main/builder/compat.json'
HISTORY_MAX = 40  # builds the Builds page remembers


def compat_cache():
    return os.path.join(os.path.dirname(settings_file()), 'compat_latest.json')


def cached_compat():
    """(the fetched list, when it was fetched), or (None, '') when there's none for this app version"""
    try:
        with open(compat_cache(), encoding='utf-8') as f:
            kept = json.load(f)
        if kept.get('app') == VERSION and isinstance(kept.get('compat'), dict):
            build_compat_list(kept['compat'])  # it still reads
            return kept['compat'], kept.get('fetched', '')
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None, ''


def fetch_compat(opener=None):
    """the list on GitHub's main branch, checked to read as one, and kept; raises OSError or ValueError"""
    import urllib.request
    req = urllib.request.Request(COMPAT_URL, headers={'User-Agent': '3DS2U'})
    with (opener or urllib.request.urlopen)(req, timeout=20) as r:
        data = r.read(4 << 20)
    compat = json.loads(data.decode('utf-8'))
    if not isinstance(compat, dict) or not build_compat_list(compat):
        raise ValueError('not a compatibility list')
    fetched = time.strftime('%Y-%m-%d %H:%M')
    os.makedirs(os.path.dirname(compat_cache()), exist_ok=True)
    with open(compat_cache(), 'w', encoding='utf-8') as f:
        json.dump({'app': VERSION, 'fetched': fetched, 'compat': compat}, f)
    return compat, fetched


def private(text):
    """a text to share (an issue on GitHub): the user's own folder named by its variable, not by its path"""
    home = os.path.expanduser('~')
    return text.replace(home, '%USERPROFILE%') if home and home != '~' else text


def emulator_host_path(value):
    """Map absolute Linux paths through Wine's Unix filesystem drive."""
    if WIN and value.startswith('/') and not value.startswith('//') and under_wine():
        return Path('Z:' + value)
    return Path(value)


def emulator_xdg_paths():
    if WIN:
        if not under_wine():
            return None
        host_home = (os.environ.get('THREEDII_HOST_HOME') or os.environ.get('HOME')
                     or os.environ.get('WINEHOMEDIR', ''))
        host_home = host_home.removeprefix('\\??\\')
        if host_home[:3].lower() in ('z:\\', 'z:/'):
            host_home = host_home[2:].replace('\\', '/')
        if not host_home.startswith('/'):
            return None
    else:
        host_home = str(Path.home())

    def xdg(name, default):
        override = os.environ.get('THREEDII_HOST_' + name) if WIN else None
        value = override or os.environ.get('XDG_' + name) or host_home + default
        return emulator_host_path(value)

    return (emulator_host_path(host_home),
            xdg('DATA_HOME', '/.local/share'),
            xdg('CONFIG_HOME', '/.config'))


def cemu_otp():
    """Find a usable OTP dump at Cemu's per-user, sandbox, or portable path."""
    home = Path.home()
    if WIN:
        roots = [Path(os.environ.get('APPDATA') or home / 'AppData' / 'Roaming') / 'Cemu']
    else:
        data = Path(os.environ.get('XDG_DATA_HOME') or home / '.local' / 'share')
        roots = [data / 'Cemu']
        if sys.platform == 'darwin':
            roots.insert(0, home / 'Library' / 'Application Support' / 'Cemu')
        else:
            roots.append(home / '.var' / 'app' / 'info.cemu.Cemu' / 'data' / 'Cemu')
    if host := emulator_xdg_paths():
        host_home, data, config = host
        roots.extend((data / 'Cemu', config / 'Cemu',
                      host_home / '.var/app/info.cemu.Cemu/data/Cemu'))
    for name in ('Cemu.exe', 'Cemu', 'cemu'):
        if executable := shutil.which(name):
            directory = Path(executable).resolve().parent
            roots.extend((directory / 'portable', directory))
    from xml.etree import ElementTree
    for root in tuple(dict.fromkeys(roots)):
        try:
            mlc = ElementTree.parse(root / 'settings.xml').findtext('mlc_path', '').strip()
        except (OSError, ElementTree.ParseError):
            continue
        if mlc:
            directory = root / emulator_host_path(mlc)
            roots.extend((directory, directory.parent))
    return next((str(root / 'otp.bin') for root in roots if otp_ok(root / 'otp.bin')), '')


def emulator_profiles():
    """Known emulator data roots paired with their Qt settings files."""
    home = Path.home()
    if WIN:
        base = Path(os.environ.get('APPDATA') or home / 'AppData' / 'Roaming')
        names = ('Azahar', 'Citra', 'Lime3DS', 'AzaharPlus')
        candidates = [(base / name, base / name / 'config') for name in names]
    else:
        candidates = []
    if host := emulator_xdg_paths():
        home, data, config = host
        names = ('azahar-emu', 'citra-emu', 'lime3ds-emu', 'azaharplus-emu')
        candidates.extend((data / name, config / name) for name in names)
        if sys.platform == 'darwin':
            support = home / 'Library' / 'Application Support'
            candidates += [(support / name, support / name / 'config')
                           for name in ('Azahar', 'Citra', 'Lime3DS', 'AzaharPlus', *names)]
        else:
            for app, name in zip(('org.azahar_emu.Azahar', 'org.citra_emu.citra', 'io.github.lime3ds.Lime3DS'), names):
                sandbox = home / '.var' / 'app' / app
                candidates.append((sandbox / 'data' / name, sandbox / 'config' / name))
    for data, config in candidates:
        ini = next((folder / 'qt-config.ini' for folder in (config, data / 'config', data)
                    if (folder / 'qt-config.ini').is_file()), None)
        if ini or data.is_dir():
            yield data, ini


def emulator_storage(data, ini, name):
    if ini:
        options = QSettings(str(ini), QSettings.Format.IniFormat)
        if options.value('Data Storage/use_custom_storage', False, type=bool):
            override = emulator_host_path(options.value(f'Data Storage/{name}_directory', '', type=str))
            if override.is_absolute():
                return override
    return data / name


def emulator_installed_programs(*, unreadable_home=None):
    roots = dict.fromkeys(emulator_storage(data, ini, name)
                         for data, ini in emulator_profiles() for name in ('nand', 'sdmc'))
    return list(dict.fromkeys(path for root in roots for path in dumps.installed_programs(root, unreadable_home=unreadable_home)))


def emulator_paths():
    """Read configured ROM directories and NAND overrides without changing emulator settings."""
    roms, system, keys = [], [], []
    for data, ini in emulator_profiles():
        nand = emulator_storage(data, ini, 'nand')
        if ini:
            options = QSettings(str(ini), QSettings.Format.IniFormat)
            roms.extend(path for path, _ in emulator_game_directories(ini))
            roms.extend(str(emulator_host_path(value))
                        for key in ('gamedir', 'gameListRootDir', 'romsPath', 'roms_path')
                        if (value := options.value('UI/Paths/' + key, '', type=str)))
        system.extend(str(p) for p in (nand, data) if dumps.nand_titles(p))
        keys.extend(str(p) for p in (data / 'sysdata', data, nand, nand.parent)
                    if user_files.check_boot9(p / 'boot9.bin') is None)
    return (list(dict.fromkeys(p for p in roms if p and Path(p).is_absolute() and os.path.isdir(p))),
            list(dict.fromkeys(system)), list(dict.fromkeys(keys)))


def emulator_game_directories(ini):
    """Return Azahar game directories with each directory's deep-scan setting."""
    options = QSettings(str(ini), QSettings.Format.IniFormat)
    directories = []
    for key in options.allKeys():
        if re.fullmatch(r'UI/Paths/gamedirs/\d+/path', key):
            path = emulator_host_path(options.value(key, '', type=str))
            if path.is_absolute() and path.is_dir():
                directories.append((str(path), options.value(key[:-4] + 'deep_scan', False, type=bool)))
    return directories


def emulator_scan_directories():
    """Combine emulator profiles; deep scan wins if the same path appears twice."""
    directories = {}
    for _, ini in emulator_profiles():
        if ini:
            for path, recursive in emulator_game_directories(ini):
                directories[path] = directories.get(path, False) or recursive
    for path in emulator_paths()[0]:
        directories.setdefault(path, True)  # legacy single-directory config has no deep-scan switch
    return list(directories.items())


def game_files_in_directory(folder, recursive=True):
    for top, dirs, files in os.walk(folder):
        if not recursive:
            dirs[:] = []
        yield from (os.path.join(top, name) for name in sorted(files) if name.lower().endswith(DUMP_EXTS))


def emulator_folders(everywhere=True):
    """Find emulator NANDs first, then look for portable copies in user folders."""
    home = os.path.expanduser('~')
    _, found, _ = emulator_paths()
    if not everywhere:
        return found
    places = (QStandardPaths.StandardLocation.DownloadLocation, QStandardPaths.StandardLocation.DesktopLocation,
              QStandardPaths.StandardLocation.DocumentsLocation)
    tops = [QStandardPaths.writableLocation(p) for p in places]  # where Windows really keeps them (OneDrive, moved), then where they usually are
    tops += [os.path.join(home, d) for d in ('Downloads', 'Desktop', 'Documents')]
    seen = set()
    for top in tops:
        if top and os.path.normcase(os.path.abspath(top)) not in seen:
            seen.add(os.path.normcase(os.path.abspath(top)))
            found += nands_below(top, 3)  # deeper costs seconds on a big Downloads folder, and these sit near the top
    return found


def nands_below(top, depth):
    """the folders holding a 3DS NAND up to depth levels below top; one that holds a NAND isn't searched further"""
    found, level = [], [top]
    for _ in range(depth):
        below = []
        for folder in level:
            try:
                subs = [e.path for e in os.scandir(folder) if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for sub in subs:
                if dumps.nand_titles(sub):
                    found.append(sub)
                else:
                    below.append(sub)
        level = below
    return found


DRIVE_REMOVABLE, DRIVE_FIXED = 2, 3
IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
CARD_BUSES = (7, 12, 13)  # STORAGE_BUS_TYPE: BusTypeUsb, BusTypeSd, BusTypeMmc


@functools.cache
def kernel32():
    """kernel32 with the types card_reader_disk needs, in its own copy: ctypes.windll's stays as other code expects it"""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL('kernel32')
    k32.CreateFileW.restype = wintypes.HANDLE  # so a failure comes back as INVALID_HANDLE_VALUE, not a truncated int
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def card_reader_disk(k32, root):
    """A FAT or FAT32 disk on a USB, SD or MMC bus: many card readers call the card in them a fixed disk. A Wii U card is FAT32, as an
    internal disk never is."""
    import ctypes
    from ctypes import wintypes
    name = ctypes.create_unicode_buffer(16)
    if not k32.GetVolumeInformationW(root, None, 0, None, None, None, name, 16) or name.value not in ('FAT32', 'FAT'):
        return False
    disk = k32.CreateFileW(f'\\\\.\\{root[:2]}', 0, 3, None, 3, 0, None)  # no access asked for: what a disk is needs no rights
    if disk in (None, ctypes.c_void_p(-1).value):  # INVALID_HANDLE_VALUE
        return False
    try:
        query = (ctypes.c_uint32 * 3)()  # STORAGE_PROPERTY_QUERY: StorageDeviceProperty, PropertyStandardQuery
        descriptor, got = ctypes.create_string_buffer(64), wintypes.DWORD()
        if not k32.DeviceIoControl(disk, IOCTL_STORAGE_QUERY_PROPERTY, query, 12, descriptor, 64, ctypes.byref(got), None) or got.value < 32:
            return False
        return int.from_bytes(descriptor.raw[28:32], 'little') in CARD_BUSES  # STORAGE_DEVICE_DESCRIPTOR.BusType
    finally:
        k32.CloseHandle(disk)


def wiiu_card(path):
    return os.path.isdir(os.path.join(path, 'wiiu'))


def sd_cards():
    """(path, removable) for removable drives and card readers' disks: the ones already set up for a Wii U first, then removable ones"""
    found = []
    if WIN:
        k32 = kernel32()
        mask = k32.GetLogicalDrives()
        for i in range(26):
            root = f'{chr(65 + i)}:\\'
            if not mask >> i & 1:
                continue
            kind = k32.GetDriveTypeW(root)
            if kind == DRIVE_REMOVABLE or (kind == DRIVE_FIXED and card_reader_disk(k32, root)):
                found.append((root, kind == DRIVE_REMOVABLE))
    else:
        user = os.environ.get('USER', '')
        for base in (f'/media/{user}', f'/run/media/{user}'):
            if os.path.isdir(base):
                found += [(os.path.join(base, d), True) for d in sorted(os.listdir(base))]
    if WIN and (host := emulator_xdg_paths()):
        user = host[0].name
        for mount in (f'/media/{user}', f'/run/media/{user}'):
            try:
                volumes = sorted(emulator_host_path(mount).iterdir())
            except OSError:
                continue
            found.extend((str(volume), True) for volume in volumes if wiiu_card(volume))
    return sorted(found, key=lambda card: (not wiiu_card(card[0]), not card[1]))


def describe(d):
    if d is None:
        return ''
    v = f'v{d.version >> 10}.{d.version >> 4 & 63}.{d.version & 15}'
    return f'{v}, {d.size >> 20} MB' if d.kind == 'update' else f'{len([c for c in d.cia.contents if c[4] is not None])} contents, {d.size >> 20} MB' \
        if d.cia else f'{d.size >> 20} MB'


def otp_ok(path):
    return user_files.check_otp(path) is None


def short(path, n=46, end=False):
    """a path cut to n characters from the middle (or the end), for labels"""
    if len(path) <= n:
        return path
    return path[:n - 3] + '...' if end else path[:n // 2 - 1] + '...' + path[-(n // 2 - 2):]


# ---- pictures
def png_url(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(bytes(buf.data())).decode()


def icon_url(rows):
    """An icon's RGB rows as a picture the window can show, including the generated 128x128 menu icon."""
    img = QImage(len(rows[0]), len(rows), QImage.Format_RGB32)
    for y, row in enumerate(rows):
        for x, (r, g, b) in enumerate(row):
            img.setPixel(x, y, QColor(r, g, b).rgb())
    return png_url(img)


def draw_icon(size):
    """the app's icon, the 3Dii U logo (icon.png, the user's, 2026-11-09), at size x size: the window's, the rail's and the exe's (make_app.py)"""
    img = QImage(os.path.join(HERE, 'icon.png'))
    return img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_ARGB32)


def theme():
    families = set(QFontDatabase.families())
    body = next((f for f in ('Segoe UI Variable Text', 'Segoe UI', 'Cantarell', 'Noto Sans', 'Arial', 'Tahoma') if f in families), QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family())
    display = next((f for f in ('Segoe UI Variable Display', 'Segoe UI', 'Cantarell') if f in families), body)
    # the Wii U Menu's glass: grey cards with a curved gloss, grey text, cyan for chosen and red for missing; dark is the same glass inverted
    light = {'pageTop': '#ffffff', 'pageBottom': '#eef1f0', 'card': '#cbd2d0', 'gloss': '#dde1e0', 'shadow': '#40000000',
             'title': '#7e8b88', 'sub': '#a8b3b0', 'label': '#6c7976', 'subLabel': '#a3aeab',
             'cyanBase': '#9fdde8', 'cyanText': '#35b5cb', 'redBase': '#eba3aa', 'redText': '#c93a4c', 'greyBase': '#bfc7c5', 'greyText': '#6c7976',
             'lightRed': '#c9283c', 'lightCyan': '#2fb4cc', 'lightGreen': '#3aa856', 'lightGrey': '#aab4b1', 'socket': '#98a3a0',
             'tileGloss': '#ffffff', 'tileBase': '#cdd3d1', 'plus': '#8b9996', 'buildText': '#3c4846',
             'rail': '#e6e9e8', 'railTop': '#dde1e0', 'railActive': '#f3f5f4', 'railLine': '#fbfcfc', 'railEdge': '#cfd5d3', 'railText': '#7b8885',
             'help': '#5c6a67', 'helpActive': '#6e7d7a', 'helpText': '#ffffff', 'helpRing': '#3c4846', 'helpFace': '#ffffff',
             'keycap': '#ffffff', 'keycapBase': '#c3cac8', 'keycapSide': '#a3aeab', 'keycapGlyph': '#a9b4b1', 'tileRim': '#e4e8e7', 'tileEdge': '#b9c3c0',
             'red': '#d6394b', 'cyan': '#3dbdd6', 'builder': '#7b8885', 'ds': '#e5959f', 'screen': '#ffffff', 'dotFrom': '#e8a4ad', 'dotMid': '#c9c3d8',
             'dotTo': '#a9dde7', 'pad': '#8fdbe7', 'dim': '#73000000', 'logBg': '#e9eceb', 'logText': '#4a5654'}
    dark = dict(light, pageTop='#20272a', pageBottom='#1a2023', card='#313b3e', gloss='#3b4649', shadow='#80000000',
                title='#d7dedc', sub='#8f9c99', label='#c5cecb', subLabel='#8b9895',
                cyanBase='#1f6f80', cyanText='#9fe6f2', redBase='#7a2a34', redText='#ffb3bb', greyBase='#4a5558', greyText='#d0d7d5',
                lightGrey='#5f6c6f', socket='#1d2427', tileGloss='#5f6c6f', tileBase='#2e383b', plus='#5a6769', buildText='#d7dedc',
                rail='#2a3336', railTop='#252d30', railActive='#344043', railLine='#1d2427', railEdge='#1d2427', railText='#c5cecb',
                help='#11181a', helpActive='#1f2a2d', helpRing='#000000', helpFace='#d7dedc',
                keycap='#5a6669', keycapBase='#3a4548', keycapSide='#263033', keycapGlyph='#8f9c99', tileRim='#45524f', tileEdge='#252e31', builder='#c9d1cf', screen='#2a3336',
                dim='#a6000000', logBg='#1d2427', logText='#c5cecb')
    # the 2.0 window (ui/Main.qml): flat panels on a cool grey, the 3DS's red and the Wii U's cyan as accents. Every text colour is at least 4.5:1
    # on the panels it sits on.
    modern_light = {'bg': '#eef2f5', 'side': '#ffffff', 'panel': '#d9ffffff', 'panel2': '#8cffffff', 'line': '#dde4ea', 'text': '#17212b',
                    'muted': '#56636f', 'accent': '#0a7fa8', 'accentHover': '#086a8c', 'onAccent': '#ffffff', 'accentText': '#0a6f93',
                    'red': '#c8283c', 'track': '#b9c4cd', 'navActive': '#e1f1f7', 'dangerBg': '#fde3e6', 'dangerFg': '#9b1c2c',
                    'okBg': '#d9f2e6', 'okFg': '#13603b', 'warnBg': '#fdecc8', 'warnFg': '#7a4b00', 'idleBg': '#e5e9ed', 'idleFg': '#46525d',
                    'okDot': '#2e9e6a', 'logBg': '#121a21', 'logText': '#b9e6f5', 'dim': '#73000000', 'shadow': '#26000000', 'hover': '#eef3f6',
                    # the launcher's glass and colour: frosted white, a ring from cyan to pink, soft bubbles behind
                    'bgTop': '#e8f1f8', 'bgBottom': '#f5f0fa', 'glass': '#b8ffffff', 'glassStrong': '#e6ffffff', 'glassLine': '#f0ffffff',
                    'ring1': '#29b6e8', 'ring2': '#8f6cf0', 'ring3': '#ef6fae', 'bubble1': '#8fdcf7', 'bubble2': '#f7b2d2', 'bubble3': '#ffe3a1'}
    modern_dark = dict(modern_light, bg='#0f151b', side='#131b22', panel='#cc17212a', panel2='#99243240', line='#2a3843', text='#e8eef3',
                       muted='#9fb0bd', accent='#36c2ec', accentHover='#5fd0f2', onAccent='#06212c', accentText='#62d2f3', red='#ff7a88',
                       track='#3a4955', navActive='#1f3a48', dangerBg='#4a1c24', dangerFg='#ffb3bd', okBg='#173b2b', okFg='#7fe0ae',
                       warnBg='#3d2f12', warnFg='#f4c46a', idleBg='#26313a', idleFg='#b3c0cb', okDot='#3fbf85', logBg='#0a0f14',
                       dim='#a6000000', shadow='#66000000', hover='#22303b',
                       bgTop='#141b26', bgBottom='#1c1626', glass='#9e1d2833', glassStrong='#d91d2833', glassLine='#33ffffff',
                       ring1='#36c2ec', ring2='#a58bff', ring3='#ff86c0', bubble1='#1d6a8a', bubble2='#7a3560', bubble3='#7a6430')
    return {'font': body, 'display': display, 'mono': 'Cascadia Mono' if 'Cascadia Mono' in families else 'Consolas', 'light': light, 'dark': dark,
            'modern': {'light': modern_light, 'dark': modern_dark}}


ART_BEZEL = 'Game art'  # the bezel line's word for one made from the game's art


def art_bezel(source, out, icon=None, case_scan=False):
    """A GamePad bezel made from a game's art, written to out as a PNG of 854x480: the picture filling it, softly blurred and dimmed, so the
    screens in its middle stand out and the black beside them becomes the game's colours. source: a picture's path; icon: the game's own
    icon's rows, for a game with no picture. Whether it could be made."""
    from PySide6.QtGui import QLinearGradient, QPainter
    w, h = 854, 480
    src = QImage(source) if source else QImage()
    if src.isNull() and icon:
        src = QImage(len(icon[0]), len(icon), QImage.Format_RGB32)
        for y, row in enumerate(icon):
            for x, (r, g, b) in enumerate(row):
                src.setPixel(x, y, QColor(r, g, b).rgb())
    if src.isNull():
        return False
    if case_scan:  # a GameTDB scan of the case's front: its white NINTENDO 3DS band on the right and the rating along the bottom left out
        src = src.copy(0, 0, int(src.width() * 0.885), int(src.height() * 0.9))
    cover = src.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    cover = cover.copy((cover.width() - w) // 2, (cover.height() - h) // 2, w, h)
    # a light blur: down to a third and up smooth, twice. The GamePad shows only the strips beside its screens, so the art stays known there
    soft = cover
    for size in (w // 3, w // 4):
        soft = soft.scaled(size, max(1, size * h // w), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        soft = soft.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    canvas = QImage(w, h, QImage.Format_RGB32)
    canvas.fill(QColor(0, 0, 0))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(0, 0, soft)
    painter.fillRect(0, 0, w, h, QColor(0, 0, 0, 70))  # dimmed: the game's screens stay what the eye goes to
    for x0, x1 in ((0, 140), (w, w - 140)):  # and darker towards the edges, as a frame
        g = QLinearGradient(x0, 0, x1, 0)
        g.setColorAt(0, QColor(0, 0, 0, 120))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        painter.fillRect(min(x0, x1), 0, 140, h, g)
    painter.end()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    return canvas.save(out, 'PNG')


# ---- the window's log and how it's drawn. Some PCs showed only a white window (an RX 580, 2026-11-30): Qt draws through Direct3D 11 on a
# render thread of its own, which some AMD drivers and overlays don't take. So the window draws on its own thread ("basic"), and a window that
# draws nothing starts again in the next mode, kept in the settings: Direct3D, then OpenGL, then Qt's software painter (light, no effects).
GRAPHICS = ('auto', 'opengl', 'software')
GRAPHICS_ENV = ('QSG_RENDER_LOOP', 'QSG_RHI_BACKEND', 'QT_QUICK_BACKEND', 'QSG_INFO')
set_by_us = set()  # the variables graphics() set, left out when the app starts itself again


def log_path():
    return os.path.join(os.path.dirname(settings_file()), 'window.log')


def log(line):
    """a line in window.log: the PC, how the window is drawn, Qt's warnings and errors, and a crash's traceback. Opened for each line and
    closed again, so the file is never held: another program can read it, and its folder be removed. Never fails."""
    try:
        path = log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path) and os.path.getsize(path) > 1 << 20:  # the last start's and this one's, not every start's
            os.replace(path, path[:-4] + '.old.log')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + private(str(line)).rstrip() + '\n')
    except Exception:
        pass


def main_graphics_card():
    """(name, PCI vendor number) of the card that drives the main screen, read from Windows before Qt starts; ('', '') where it can't be
    told. Qt draws through that card unless told otherwise."""
    if not WIN:
        return '', ''
    import ctypes
    from ctypes import wintypes

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32), ('DeviceString', wintypes.WCHAR * 128),
                    ('StateFlags', wintypes.DWORD), ('DeviceID', wintypes.WCHAR * 128), ('DeviceKey', wintypes.WCHAR * 128)]
    try:
        user32 = ctypes.WinDLL('user32')
        for i in range(64):
            d = DISPLAY_DEVICEW()
            d.cb = ctypes.sizeof(d)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(d), 0):
                break
            if d.StateFlags & 0x4:  # DISPLAY_DEVICE_PRIMARY_DEVICE
                vendor = d.DeviceID.upper().split('VEN_', 1)[1][:4] if 'VEN_' in d.DeviceID.upper() else ''
                return d.DeviceString, vendor
    except (OSError, AttributeError, ValueError):
        pass
    return '', ''


def graphics(st):
    """sets how Qt draws the window, before it starts, from the settings' mode; a variable the player set by hand is left as it is. The mode."""
    mode = st.get('graphics', 'auto')
    mode = mode if mode in GRAPHICS else 'auto'
    wanted = {'QSG_RENDER_LOOP': 'basic', 'QSG_INFO': '1'}  # one thread, and Qt says which card and which API it took (into the log)
    if mode == 'opengl':
        wanted['QSG_RHI_BACKEND'] = 'opengl'
    elif mode == 'software':
        wanted['QT_QUICK_BACKEND'] = 'software'
    for k, v in wanted.items():
        if k not in os.environ:
            os.environ[k] = v
            set_by_us.add(k)
    return mode


# Qt's Windows plugin (qwindows.dll, Qt 6.12) asks mscms.dll for each screen's colour profile. Wine and Proton have those four functions as
# stubs that end the process when called, so the Builder never opened under Steam Proton with Qt 6.12. Under Wine only, they are made to
# answer "no profile" before Qt starts: Qt then takes sRGB, as a real Windows without a profile gives it. On Windows nothing is touched.
WINE_COLOR_FUNCTIONS = ('GetColorProfileFromHandle', 'CloseColorProfile', 'WcsCreateIccProfile', 'OpenColorProfileW')


def under_wine():
    if not WIN:
        return False
    import ctypes
    try:
        return hasattr(ctypes.WinDLL('ntdll'), 'wine_get_version')
    except (OSError, AttributeError):
        return False


def quiet_wine_color_profiles():
    """Under Wine: each of mscms.dll's WINE_COLOR_FUNCTIONS answers 0 (no profile, failure) instead of aborting. The names patched."""
    if not under_wine():
        return []
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetProcAddress.restype = ctypes.c_void_p
    kernel.GetProcAddress.argtypes = [wintypes.HMODULE, ctypes.c_char_p]
    kernel.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel.FlushInstructionCache.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    try:
        mscms = ctypes.WinDLL('mscms')  # the same module Qt's plugin links when it loads
    except OSError:
        return []
    answer = b'\x31\xc0\xc3' if ctypes.sizeof(ctypes.c_void_p) == 8 else b'\x31\xc0\xc2\x08\x00'  # xor eax,eax; ret
    patched = []
    for name in WINE_COLOR_FUNCTIONS:
        address = kernel.GetProcAddress(mscms._handle, name.encode())
        if not address:
            continue
        old = wintypes.DWORD()
        if kernel.VirtualProtect(address, len(answer), 0x40, ctypes.byref(old)):  # PAGE_EXECUTE_READWRITE
            ctypes.memmove(address, answer, len(answer))
            kernel.VirtualProtect(address, len(answer), old.value, ctypes.byref(old))
            kernel.FlushInstructionCache(kernel.GetCurrentProcess(), address, len(answer))
            patched.append(name)
    return patched


def drawn_mode(st):
    """how this window is drawn: the settings' mode, or software where Qt was told so from outside (the safe-mode exe, app.py, or a
    variable set by hand), which can't draw the effects"""
    if os.environ.get('QT_QUICK_BACKEND') == 'software':
        return 'software'
    return st.get('graphics') if st.get('graphics') in GRAPHICS else 'auto'


def starting_mode(st):
    """The settings for this start: a mode whose last start never drew its window (closed by hand, or it crashed) gives way to the next one,
    and this start is marked as not drawn yet (App.windowShown clears it). Saved; returned. Every card starts in automatic; a PC whose window
    stays white has "3DS2U (safe mode).exe" (app.py)."""
    mode = st.get('graphics') if st.get('graphics') in GRAPHICS else 'auto'
    st['graphics'] = mode
    if st.get('graphics_pending') == mode and mode != GRAPHICS[-1]:
        later = GRAPHICS[GRAPHICS.index(mode) + 1]
        log(f'the last start in {mode} drew nothing: now {later}')
        mode = st['graphics'] = later
    st['graphics_pending'] = mode
    save_settings(st)
    return st


watchdog = None  # the open log file faulthandler writes into while the first frame is awaited
first_frame = threading.Event()


def watch_start(seconds=15):
    """If the window hasn't drawn its first frame after seconds, every thread's Python stack goes into window.log, from a thread of
    faulthandler's own: it shows where a start hangs, even one stuck in a graphics driver. The main thread's native stack follows, sampled a
    few times (nativestack.py): a start stuck inside Qt, in win.show() say, shows there in which function, and whether it waits or loops.
    App.windowShown calls it off."""
    global watchdog
    import faulthandler
    import nativestack
    first_frame.clear()
    try:
        watchdog = open(log_path(), 'a', encoding='utf-8')
        watchdog.write(time.strftime('%Y-%m-%d %H:%M:%S ') + f'watching the start: a stack follows if no frame comes in {seconds} s\n')
        watchdog.flush()
        faulthandler.dump_traceback_later(seconds, repeat=False, file=watchdog)
    except (OSError, ValueError, RuntimeError):
        watchdog = None
    main = nativestack.open_current_thread()
    if main:
        threading.Thread(target=watch_native, args=(main, seconds + 1), daemon=True).start()


def watch_native(main, seconds, samples=4):
    """the main thread's native stack, after seconds without a first frame: the first sample whole, the later ones where they differ"""
    import nativestack
    if first_frame.wait(seconds):
        return
    last = None
    for i in range(samples):
        if first_frame.is_set():
            return
        try:
            stack = nativestack.describe(main)
        except Exception as e:  # a diagnosis never takes the app down
            log(f'native stack could not be read: {e!r}')
            return
        if stack == last:
            log(f'native stack of the main thread, sample {i + 1}: the same')
        else:
            log(f'native stack of the main thread, sample {i + 1}:\n' + '\n'.join('    ' + f for f in stack))
        last = stack
        time.sleep(1.5)
    if not first_frame.is_set():
        recover_from_hang()


# A window that never draws its first frame, even with Qt's software painter, was cured on players' PCs by deleting settings.json (one from
# 1.0.x, issue #124): something in the old settings stops Qt Quick inside win.show(). The watchdog then does that for them, once: the old
# file is kept beside as a backup, the settings a player can't easily set again stay, and the app starts anew. RESET_ENV keeps it to once.
RESET_ENV = '3DIIU_SETTINGS_RESET'
SAFE_SETTINGS = ('keys', 'otp', 'system', 'folder', 'card', 'target', 'sgdb_key', 'language', 'theme', 'wiiu_address', 'build_folder')


def reset_settings():
    """the settings set aside: settings.json copied to settings.before-reset-<time>.json, and only SAFE_SETTINGS kept. (backup, the names of
    the settings left out); (None, []) when there's nothing to set aside"""
    path = settings_file()
    if not os.path.isfile(path):
        return None, []
    old = load_settings()
    backup = os.path.join(os.path.dirname(path), time.strftime('settings.before-reset-%Y%m%d-%H%M%S.json'))
    shutil.copyfile(path, backup)
    keep = {k: old[k] for k in SAFE_SETTINGS if k in old}
    save_settings(keep)
    return backup, sorted(set(old) - set(keep))


def recover_from_hang():
    """the window still drew nothing: once, the settings set aside and the app started again (with RESET_ENV, so it tells what happened
    and never does it twice); this process, stuck in Qt, then ends"""
    if os.environ.get(RESET_ENV) or not FROZEN:
        log('the window drew nothing: the settings were already set aside once, or this is a run from the source; left as it is')
        return
    try:
        backup, dropped = reset_settings()
        if not backup:
            log('the window drew nothing, with no settings to set aside')
            return
        log(f'the window drew nothing: settings set aside in {os.path.basename(backup)}; left out: {", ".join(dropped) or "nothing"}; starting again')
        env = restart_env()
        env[RESET_ENV] = backup
        subprocess.Popen([sys.executable] + sys.argv[1:], env=env, creationflags=0x00000008 if WIN else 0)
    except Exception as e:  # whatever goes wrong here, the stuck window is no worse off
        log(f'setting the settings aside failed: {e!r}')
        return
    os._exit(0)


def watch_end():
    global watchdog
    import faulthandler
    first_frame.set()
    try:
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass
    if watchdog:
        try:
            watchdog.close()
        except OSError:
            pass
        watchdog = None


def start_logging(qt, mode):
    """window.log from here on: what PC and which Qt, the mode, then every message of Qt's and an uncaught exception's traceback"""
    import platform
    from PySide6 import __version__ as pyside
    from PySide6.QtCore import qInstallMessageHandler, QtMsgType
    log(f'---- {APP} {VERSION} ({updater.own_tag() or "test build"}) on {platform.platform()}, Python {platform.python_version()}, '
        f'PySide6 {pyside}')
    log(f'graphics: {drawn_mode({"graphics": mode})}; ' + ', '.join(f'{k}={os.environ[k]}' for k in GRAPHICS_ENV if k in os.environ))
    for screen in qt.screens():
        log(f'screen {screen.name()}: {screen.size().width()}x{screen.size().height()} at {screen.devicePixelRatio():g}x')
    kinds = {QtMsgType.QtDebugMsg: 'debug', QtMsgType.QtInfoMsg: 'info', QtMsgType.QtWarningMsg: 'warning', QtMsgType.QtCriticalMsg: 'error',
             QtMsgType.QtFatalMsg: 'fatal'}
    previous = None

    def handler(kind, context, message):
        if kind != QtMsgType.QtDebugMsg or 'scenegraph' in (context.category or '') or message.startswith(('Using ', 'Graphics API', 'Adapter')):
            log(f'qt {kinds.get(kind, kind)}: {message}')
        if previous:
            previous(kind, context, message)
    previous = qInstallMessageHandler(handler)
    hook = sys.excepthook

    def crashed(kind, value, tb):
        import traceback
        log('crash:\n' + ''.join(traceback.format_exception(kind, value, tb)))
        hook(kind, value, tb)
    sys.excepthook = crashed


def restart_env():
    """the environment for starting this app again: without the bootloader's state, nor the drawing variables it set itself"""
    env = updater.fresh_env()
    for k in set_by_us:
        env.pop(k, None)
    return env


def start_again():
    """this app, started anew with the same arguments (it reads the settings again); whether it started"""
    argv = [sys.executable] + (sys.argv[1:] if FROZEN else sys.argv)
    try:
        subprocess.Popen(argv, env=restart_env(), creationflags=0x00000008 if WIN else 0)  # DETACHED_PROCESS: it outlives this one
        return True
    except OSError as e:
        log(f'starting again failed: {e}')
        return False


def build_compat_list(compat):
    """Unified cross-platform compatibility records for Wii U and Cemu."""
    wiiu = {program_id: g for program_id, g in compat.items() if not program_id.startswith('_')}
    wiiu.update(compat.get('_wiiu', {}))
    cemu = compat.get('_cemu', {})
    rows = []
    for program_id in wiiu.keys() | cemu.keys():
        console = wiiu.get(program_id, {})
        emulator = cemu.get(program_id, {})
        name = (console or emulator)['name']
        if console.get('edition'):
            name += f' ({console["edition"]})'
        rows.append(dict(name=name, program_id=program_id,
                         wiiu_status=console.get('status', 'Untested'), wiiu_note=console.get('note', ''),
                         cemu_status=emulator.get('status', 'Plays') if emulator else 'Untested', cemu_note=emulator.get('note', '')))
    rows.sort(key=lambda r: (r['name'].casefold(), r['program_id']))
    return rows


# ---- what the window shows, and what its buttons do
@dataclass(eq=False)
class BuildJob:
    name: str
    argv: tuple[str, ...]
    destination: str
    card: bool
    env: dict[str, str]
    system_folder: str
    output_format: str = 'wup'
    homebrew_parts: str = 'full'
    wup_update_parts: str = 'both'
    output: str = ''
    status: str = 'Queued'
    detail: str = ''
    ftp: str = ''  # the Wii U's address, when the game is sent to it over the network once built (wiiu_ftp.py)
    sent: bool = False
    first_launch_shaders: str = ''
    update_packages: list[str] = field(default_factory=list)
    staged_folder: str = ''
    staged_log: list[str] = field(default_factory=list)
    game_path: str = ''  # for the history: which game, to build it again
    title: str = ''  # its title ID, 16 hex digits
    started: float = 0.0
    retry_pack: str = ''


class App(QObject):
    changed = Signal()
    coverReady = Signal(str, str, str)  # title id, the picture's path, the icon's: from fetch_cover's thread
    layoutWanted = Signal(str)  # setLayout: run() swaps the window
    keyRefused = Signal()  # SteamGridDB turned the key down: from fetch_cover's thread
    updateEvent = Signal(str, object)  # what, value: from the updater's worker threads, the value passed as it is
    logChanged = Signal()
    destWanted = Signal()  # build() has nowhere to put the game: the window brings its choice into view

    # Each property has a signal of its own (<name>Changed), sent only when its value changes: the window then redoes what shows that one,
    # not everything at every set() (one signal for all made opening a game take seconds, the compatibility list rebuilt twenty times).
    _signals = {}

    def _p(kind, name, notify=None, _signals=_signals):
        if notify is None:
            notify = _signals[name] = Signal()
        return Property(kind, lambda self: self._s[name], notify=notify)

    homeMenu = _p(bool, 'homeMenu')
    hasGame, gameName, maker, badge, known = _p(bool, 'hasGame'), _p(str, 'gameName'), _p(str, 'maker'), _p(str, 'badge'), _p(bool, 'known')
    note, meta, icon = _p(str, 'note'), _p(str, 'meta'), _p(str, 'icon')
    updateText, hasUpdate, dlcText, hasDlc = _p(str, 'updateText'), _p(bool, 'hasUpdate'), _p(str, 'dlcText'), _p(bool, 'hasDlc')
    modText, hasMod, mods = _p(str, 'modText'), _p(bool, 'hasMod'), _p('QVariantList', 'mods')
    artText, hasArt, artUrl, artOwn = _p(str, 'artText'), _p(bool, 'hasArt'), _p(str, 'artUrl'), _p(bool, 'artOwn')
    iconText, hasIconArt, iconArtUrl, tileUrl = _p(str, 'iconText'), _p(bool, 'hasIconArt'), _p(str, 'iconArtUrl'), _p(str, 'tileUrl')
    bezelText, hasBezel = _p(str, 'bezelText'), _p(bool, 'hasBezel')
    padArtText, hasPadArt, gameSoundText, hasGameSound = _p(str, 'padArtText'), _p(bool, 'hasPadArt'), _p(str, 'gameSoundText'), _p(bool, 'hasGameSound')
    saveText, hasSave = _p(str, 'saveText'), _p(bool, 'hasSave')
    artKeySet, soundSet, artStyle = _p(bool, 'artKeySet'), _p(bool, 'soundSet'), _p(str, 'artStyle')
    gameMenu = _p(bool, 'gameMenu')
    menuStyle = _p(str, 'menuStyle')
    vcMenuText, vcMenuReady, vcMenuPreview = _p(str, 'vcMenuText'), _p(bool, 'vcMenuReady'), _p(str, 'vcMenuPreview')  # the DS Virtual Console menu's folder, as the window says it
    menuShortcut = _p(str, 'menuShortcut')
    menuButtons = Property('QVariantList', lambda self: list(pipeline.MENU_BUTTONS), constant=True)
    gameLanguage = _p(str, 'gameLanguage')
    gameLanguages = Property('QVariantList', lambda self: ['Console default', *pipeline.LANGUAGES], constant=True)
    language, languages = _p(str, 'language'), _p('QVariantList', 'languages')
    library = _p('QVariantList', 'library')
    keysOk, keysNeeded, keysText, otpOk, otpText = _p(bool, 'keysOk'), _p(bool, 'keysNeeded'), _p(str, 'keysText'), _p(bool, 'otpOk'), _p(str, 'otpText')
    sysOk, sysText = _p(bool, 'sysOk'), _p(str, 'sysText')
    parallelBuilds = _p(bool, 'parallelBuilds')
    buildText, buildCustom = _p(str, 'buildText'), _p(bool, 'buildCustom')
    outputFormat, homebrewParts = _p(str, 'outputFormat'), _p(str, 'homebrewParts')
    launcherShaderStorage = _p(str, 'launcherShaderStorage')
    saveStates = _p(bool, 'saveStates')
    compileShaderMisses = _p(bool, 'compileShaderMisses')
    shaderReport = _p(str, 'shaderReport')
    wupUpdateParts = _p(str, 'wupUpdateParts')
    wupBaseVersion = _p(int, 'wupBaseVersion')
    wupUpdateVersion = _p(int, 'wupUpdateVersion')
    maxWupUpdateVersion = Property(int, lambda self: pipeline.wup_update.MAX_UPDATE_VERSION, constant=True)
    wupBaseText = _p(str, 'wupBaseText')
    hasWupBase = _p(bool, 'hasWupBase')
    target, destText, cards = _p(str, 'target'), _p(str, 'destText'), _p('QVariantList', 'cards')
    building, view = _p(bool, 'building'), _p(str, 'view')
    buildName = _p(str, 'buildName')
    queueItems, queuePending, queueRunning, bulkScanning = _p('QVariantList', 'queueItems'), _p(int, 'queuePending'), _p(bool, 'queueRunning'), _p(bool, 'bulkScanning')
    stages, stage, failed, progress, detail = _p('QVariantList', 'stages'), _p(int, 'stage'), _p(bool, 'failed'), _p(float, 'progress'), _p(str, 'detail')
    log = _p(str, 'log', logChanged)
    resultText, where, dialog = _p(str, 'resultText'), _p(str, 'where'), _p('QVariant', 'dialog')
    compatList, version, rootOk = _p('QVariantList', 'compatList'), _p(str, 'version'), _p(bool, 'rootOk')
    faq, themeMode, dark = _p('QVariantList', 'faq'), _p(str, 'themeMode'), _p(bool, 'dark')
    updateState, updateTitle, updateNotes, updateProgress = _p(str, 'updateState'), _p(str, 'updateTitle'), _p(str, 'updateNotes'), _p(int, 'updateProgress')
    updateMessage, releaseTag, updateSetAside = _p(str, 'updateMessage'), _p(str, 'releaseTag'), _p(bool, 'updateSetAside')
    uiLanguage, systemLanguage, strings = _p(str, 'uiLanguage'), _p(str, 'systemLanguage'), _p('QVariantMap', 'strings')
    uiLanguages = Property('QVariantList', lambda self: [dict(code=c, name=LANGUAGE_NAMES.get(c, c)) for c in ui_languages()], constant=True)
    history, notify = _p('QVariantList', 'history'), _p(bool, 'notify')
    compatState, compatFetched = _p(str, 'compatState'), _p(str, 'compatFetched')
    saveEditing, saveFiles, saveFile, saveHex = _p(bool, 'saveEditing'), _p('QVariantList', 'saveFiles'), _p(str, 'saveFile'), _p(str, 'saveHex')
    savePage, savePages, saveBackups, saveValue = _p(int, 'savePage'), _p(int, 'savePages'), _p('QVariantList', 'saveBackups'), _p(str, 'saveValue')
    saveFound, saveSize = _p(str, 'saveFound'), _p(int, 'saveSize')
    coverChoices, coverState = _p('QVariantList', 'coverChoices'), _p(str, 'coverState')
    wiiuAddress, wiiuState = _p(str, 'wiiuAddress'), _p(str, 'wiiuState')
    soundFx, soundMusic, fxVolume, musicVolume = _p(bool, 'soundFx'), _p(bool, 'soundMusic'), _p(int, 'fxVolume'), _p(int, 'musicVolume')
    libraryList = _p(bool, 'libraryList')
    autoBezel, bezelUrl = _p(bool, 'autoBezel'), _p(str, 'bezelUrl')
    graphicsMode, liteGraphics, graphicsPending = _p(str, 'graphicsMode'), _p(bool, 'liteGraphics'), _p(str, 'graphicsPending')
    for _name, _signal in _signals.items():
        locals()[_name + 'Changed'] = _signal  # a class body's namespace: each signal a member, as Qt needs
    del _p, _name, _signal

    def __init__(self):
        super().__init__()
        self.st = load_settings()
        if self.st.get('output_format') == 'launcher-shaders':
            self.st['output_format'] = 'launcher-both'
            self.st['library_formats'] = {path: ('launcher-both' if value == 'launcher-shaders' else value)
                                          for path, value in self.st.get('library_formats', {}).items()}
            save_settings(self.st)
        if not self.st.get('keys'):
            self.st['keys'] = decrypt.KEYS_DEFAULT
        decrypt.use_keys(self.st['keys'])
        self._shader_reports = {}
        self.game = self.update = self.dlc = self.art = self.icon_art = None  # the banner art and the icon art are paths
        self.mod_list = []  # the game's mods, in the order they go on: dict(path, on, what)
        self.bezel = None  # the GamePad's picture beside the screens, a path
        self.pad_art = self.game_sound = None  # the GamePad's start-up picture and the game's start-up sound (a .btsnd), paths
        self.save_in = None  # the folder of a 3DS save to pack into the build (saves.py)
        self.refused_key = None  # the SteamGridDB key it turned down, if it did (fetch_cover)
        self._library_formats = dict(self.st.get('library_formats', {}))
        self._bulk_discovery_pending = False
        self.proc, self.result, self.cancelled = None, None, False
        self.jobs, self.active_build = [], None
        self.parallel_job = self.parallel_proc = None
        self.lines, self.log_lines, self.dialogs, self.flow = queue.Queue(), [], [], None
        compat, fetched = cached_compat()
        if compat is None:
            compat = json.load(open(os.path.join(HERE, 'compat.json'), encoding='utf-8'))
        compat_list = build_compat_list(compat)
        self.compat_by_id = {row['program_id']: row for row in compat_list}
        self.tray, self.compat_job, self.restoring = None, None, False
        self.vc_cache, self.vc_drawing = {}, set()  # vc_icon's
        language = self.st.get('language', 'system')
        language = language if language == 'system' or language in ui_languages() else 'system'
        shown_language = system_language() if language == 'system' else language
        self.shown_language = shown_language  # (the DS Virtual Console menu's picture is in it, where the menu has that language)
        faq = faq_for(shown_language)  # the Help page's questions and answers: without them the app still runs
        theme_mode = self.st.get('theme')
        shortcut = self.st.get('menu_shortcut')
        saved_version = self.st.get('wup_update_version')
        if type(saved_version) is not int or not 1 <= saved_version <= pipeline.wup_update.MAX_UPDATE_VERSION:
            saved_version = pipeline.wup_update.UPDATE_VERSION
        self._s = dict(wupBaseVersion=pipeline.wup_update.BASE_VERSION, wupUpdateVersion=saved_version, hasGame=False, homeMenu=False, gameName='', gameLanguage='', language='', languages=self.gameLanguages, maker='', badge='', known=False, icon='', meta='',
                       menuStyle=self.st.get('menu_style') if self.st.get('menu_style') in ('classic', 'vc') else 'new',
                       vcMenuText='', vcMenuReady=False, vcMenuPreview='',
                       menuShortcut=shortcut if pipeline.valid_menu_shortcut(shortcut) else '',
                       note='Pick one of your 3DS games to start. The builder reads its name and icon, and asks about its update and DLC.',
                       updateText='None', hasUpdate=False, dlcText='None', hasDlc=False, modText='None', hasMod=False, mods=[], artText=NO_ART, hasArt=False, artUrl='', artOwn=False, iconText=NO_ART, hasIconArt=False, iconArtUrl='', tileUrl='', bezelText=NO_BEZEL, hasBezel=False, padArtText=NO_PAD_ART, hasPadArt=False, gameSoundText=NO_GAME_SOUND, hasGameSound=False, saveText=NO_SAVE, hasSave=False, artKeySet=bool(self.st.get('sgdb_key')), soundSet=os.path.isfile(BOOT_SOUND), artStyle=self.st.get('art_style', 'console'), gameMenu=self.st.get('game_menu', True) is not False, library=[], keysOk=False, keysNeeded=False, keysText='', otpOk=False,
                       launcherShaderStorage=self.st.get('launcher_shader_storage') if self.st.get('launcher_shader_storage') in pipeline.launcher_shaders.DEVICES else pipeline.launcher_shaders.DEFAULT_DEVICE,
                       saveStates=self.st.get('save_states', False),
                       compileShaderMisses=self.st.get('compile_shader_misses', True), shaderReport='',
                       otpText='', sysOk=False, sysText='', outputFormat='wup', homebrewParts=self.st.get('homebrew_parts', 'full') if self.st.get('homebrew_parts') in ('full','binary','shaders','both') else 'full', wupBaseText=self.st.get('wup_base_manifest') or 'Choose the .base.json from the installed full WUP', hasWupBase=bool(self.st.get('wup_base_manifest')), wupUpdateParts=self.st.get('wup_update_parts','both') if self.st.get('wup_update_parts') in pipeline.wup_update.PARTS else 'both', target=self.st.get('target', 'card'), destText='', cards=[], building=False, view='form', stages=[],
                       stage=-1, failed=False, progress=0.0, detail='', log='', resultText='', where='', dialog=None, version=VERSION,
                       buildName='', queueItems=[], queuePending=0, queueRunning=False, bulkScanning=False,
                       rootOk=bool(pipeline.ROOT) and os.path.isfile(os.path.join(pipeline.ROOT, 'tools', 'win', 'build3ds.py')),
                       compatList=compat_list,
                       faq=faq, themeMode=theme_mode if theme_mode in ('system', 'light', 'dark') else 'system', dark=False,
                       updateState='', updateTitle='', updateNotes='', updateProgress=0, updateMessage='', releaseTag=updater.own_tag(),
                       updateSetAside=False, buildText='', buildCustom=False,
                       parallelBuilds=self.st.get('parallel_builds', True) is not False,
                       uiLanguage=language, systemLanguage=system_language(), strings=ui_strings(shown_language),
                       history=[], notify=self.st.get('notify', True) is not False, compatState='', compatFetched=fetched,
                       saveEditing=False, saveFiles=[], saveFile='', saveHex='', savePage=0, savePages=0, saveBackups=[], saveValue='',
                       saveFound='', saveFoundAt=-1, saveSize=0, coverChoices=[], coverState='', wiiuAddress=self.st.get('wiiu_address', ''), wiiuState='',
                       soundFx=self.st.get('sound_fx', True) is not False, soundMusic=self.st.get('sound_music', True) is not False,
                       fxVolume=int(self.st.get('fx_volume', 70)), musicVolume=int(self.st.get('music_volume', 35)), libraryList=self.st.get('library_list', True) is not False,
                       autoBezel=self.st.get('auto_bezel', False) is True, bezelUrl='',
                       graphicsMode=drawn_mode(self.st),
                       liteGraphics=self.st.get('lite', False) is True or drawn_mode(self.st) == 'software', graphicsPending='')
        self.player = sounds.Player(os.path.join(os.path.dirname(settings_file()), 'sounds'))
        self.apply_sound()
        self.release, self.update_job, self.check_job, self.update_stop, self.shown, self.ask_again = None, None, None, threading.Event(), False, False
        self.set(updateSetAside=self.set_aside(updater.failed_tags()))
        ready = updater.activated()  # a version downloaded before (Later, or a start with Shift held) is ready without a check
        if updater.tag_key(self._s['releaseTag']) and updater.tag_key(ready) and updater.tag_key(ready) > updater.tag_key(self._s['releaseTag']):
            self.set(updateState='ready', updateTitle=ready)
        self.updateEvent.connect(self.update_event)
        self.auto_check = QTimer(self, singleShot=True, interval=4000)  # a few seconds after the window shows: the start isn't slowed
        self.auto_check.timeout.connect(lambda: self.check_update(False))
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.apply_theme)  # "system" follows Windows switching while the window is open
        self.apply_theme()
        self.coverReady.connect(self.cover_ready)
        self.keyRefused.connect(self.key_refused)
        self.refresh_history()
        self.refresh_library()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.parallel_timer = QTimer(self)
        self.parallel_timer.timeout.connect(self.poll_parallel)
        self.refresh_cards()
        self.refresh_files()
        self.refresh_build()
        reset = os.environ.pop(RESET_ENV, '')
        if reset:  # recover_from_hang: the last start drew no window, and the settings were set aside
            log('started again with the settings set aside')
            self.tell('Your old settings were set aside', "The window didn't open with them, so the Builder started again without "
                      'them. Your keys, otp.bin, system files and folders are kept; your games list and the other options start fresh.\n\n'
                      f'The old settings are kept in {reset}. Sending that file (without its SteamGridDB key) with a problem report helps '
                      'find what stopped the window.', 'warn')
        if self._s['menuStyle'] == 'vc':
            self.vc_menu_status()

    def set(self, **kw):
        """new values for what the window shows: each one that changed tells the window, then `changed` says something did"""
        moved = [k for k, v in kw.items() if k not in self._s or self._s[k] != v or type(self._s[k]) is not type(v)]
        self._s.update(kw)
        for k in moved:
            signal = getattr(self, k + 'Changed', None)
            if signal is not None and k in self._signals:
                signal.emit()
        self.changed.emit()

    # ---- questions and messages, in the window
    def run_flow(self, gen):
        self.flow = gen
        self.step(None)

    def step(self, value):
        try:
            q = self.flow.send(value)
        except StopIteration:
            self.flow = None
            return
        self.dialogs.append(dict(q, flow=True))
        self.show_dialog()

    def tell(self, title, message, tone='info'):
        self.dialogs.append(dict(title=title, message=message, yes='OK', no='', tone=tone, flow=False))
        self.show_dialog()

    def show_dialog(self):
        head = self.dialogs[0] if self.dialogs else None
        if head and head.get('tone') in ('warn', 'error'):
            self.player.play('error')
        self.set(dialog={k: self.translate(v) if k in ('title', 'message', 'yes', 'no') else v for k, v in head.items() if k != 'flow'}
                 if head else None)

    def translate(self, text):
        """a text of gui.py's in the window's language (lang/<code>.json): as it is there, or through a key with {name} holes, the parts they
        stand for translated where the file has them too. Untranslated, it stays English."""
        strings = self._s.get('strings') or {}
        if not isinstance(text, str) or not text or not strings:
            return text
        if text in strings:
            return strings[text]
        if getattr(self, 'template_for', None) is not strings:
            self.template_for, self.templates = strings, []
            for key, value in strings.items():
                if '{' in key:
                    parts = re.split(r'\{(\w+)\}', key)
                    pattern = ''.join(re.escape(part) if i % 2 == 0 else f'(?P<{part}>.+?)' for i, part in enumerate(parts))
                    try:
                        self.templates.append((re.compile(pattern, re.S), value))
                    except re.error:
                        continue
        for pattern, value in self.templates:
            m = pattern.fullmatch(text)
            if m:
                try:
                    return value.format(**{k: strings.get(v, v) for k, v in m.groupdict().items()})
                except (KeyError, IndexError, ValueError):
                    return text
        return text

    @Slot(bool)
    def answer(self, yes):
        if not self.dialogs:
            return
        head = self.dialogs.pop(0)
        self.show_dialog()
        if head['flow'] and self.flow:
            self.step(yes)

    @Slot()
    def about(self):
        self.tell(f'About {APP}', credits.about(self._s['releaseTag']))

    @Slot(str)
    def setLayout(self, name):
        """the modern window (ui/Main.qml) or the simple one (ui/Simple.qml): kept in the settings, and the window swapped at once (run)"""
        if name not in ('modern', 'simple') or self.busy():
            return
        self.st['layout'] = name
        save_settings(self.st)
        self.layoutWanted.emit(name)

    @Slot(bool)
    def setGameMenu(self, on):
        """Whether to include the overlay in future builds."""
        self.st['game_menu'] = bool(on)
        save_settings(self.st)
        self.set(gameMenu=bool(on))

    @Slot(str)
    def setMenuStyle(self, style):
        if style not in ('new', 'classic', 'vc'):
            return
        self.st['menu_style'] = style
        save_settings(self.st)
        self.set(menuStyle=style)
        if style == 'vc':
            self.vc_menu_status()

    # The DS Virtual Console menu (menu style "vc"): from a DS Virtual Console game's content folder of the player's own Wii U, chosen here,
    # or found among their folders; made once into the work folder (vcmenu.py) and packed into each game built after.
    def vc_menu_status(self):
        import vcmenu
        chosen = self.st.get('vc_menu_folder') or ''
        source = None
        if chosen and vcmenu.menu_root(chosen):
            text, ready, source = 'From ' + short(chosen, 60), True, chosen
        else:
            found = vcmenu.find()
            if found:
                text, ready, source = 'Found: ' + short(found, 60), True, found
            elif os.path.isfile(os.path.join(pipeline.VC_MENU, 'data.lua')):
                text, ready = 'Ready: made from your DS Virtual Console game before', True
            else:
                text, ready = "Not found. Choose the content folder of a DS Virtual Console game from your Wii U (copied with dumpling or FTP).", False
        # A picture of it, so the player sees what this style gives: drawn from their own copy (vcmenu.preview), in the window's language
        # where the menu has it, and kept beside the work folder's pack. Never in a build.
        picture = ''
        if source:
            language = (getattr(self, 'shown_language', '') or 'en')[:2].lower()
            if not os.path.isdir(os.path.join(vcmenu.menu_root(source), 'data', 'strings', language)):
                language = 'en'
            picture = os.path.join(pipeline.WORK, f'vc_menu_preview_{language}.png')
            try:
                if not os.path.isfile(picture) or os.path.getmtime(picture) < os.path.getmtime(os.path.join(vcmenu.menu_root(source), vcmenu.MARK)):
                    vcmenu.preview(source, picture, language)
            except Exception:  # (a copy this can't draw still builds: the window goes without the picture)
                picture = ''
        self.set(vcMenuText=self.translate(text), vcMenuReady=ready, vcMenuPreview=QUrl.fromLocalFile(picture).toString() if picture else '')

    @Slot()
    def chooseVcMenu(self):
        import vcmenu
        p = QFileDialog.getExistingDirectory(None, "Choose a DS Virtual Console game's content folder", self.st.get('vc_menu_folder', ''))
        if not p:
            return
        if not vcmenu.menu_root(p):
            self.tell("That isn't a DS Virtual Console game's folder",
                      "Choose the content folder of a DS Virtual Console game from your Wii U: it holds 0010, with data and assets in it.", 'warn')
            return
        self.st['vc_menu_folder'] = p
        save_settings(self.st)
        for old in os.listdir(pipeline.WORK):
            if old.startswith('vc_menu_preview_') and old.endswith('.png'):
                try:
                    os.remove(os.path.join(pipeline.WORK, old))
                except OSError:
                    pass
        self.vc_menu_status()

    @Slot(str)
    def setMenuShortcut(self, shortcut):
        if shortcut and not pipeline.valid_menu_shortcut(shortcut):
            return
        self.st['menu_shortcut'] = shortcut
        save_settings(self.st)
        self.set(menuShortcut=shortcut)

    @Slot(str)
    def setArtStyle(self, style):
        """the start-up screens: the art as it is, or laid out as the Wii U's Virtual Console shows a game (tools/make_game_title.py, console_screens)"""
        if style not in ('picture', 'console'):
            return
        self.st['art_style'] = style
        save_settings(self.st)
        self.set(artStyle=style)

    @Slot(str)
    def setGameLanguage(self, language):
        if not self.game:
            return
        language = language if language in pipeline.LANGUAGES else ''
        self.st.setdefault('game_languages', {})[f'{self.game.title_id:016x}'] = language
        save_settings(self.st)
        self.set(gameLanguage=language, language=language)

    @Slot(str)
    def setLanguage(self, language):
        self.setGameLanguage(language)

    @Slot(str)
    def setThemeMode(self, mode):
        if mode not in ('system', 'light', 'dark'):
            return
        self.st['theme'] = mode
        save_settings(self.st)
        self.set(themeMode=mode)
        self.apply_theme()

    @Slot(str)
    def setLanguage(self, code):
        """the window's language: "system" (Windows' own, if there's a translation) or one of uiLanguages; kept in the settings"""
        if code != 'system' and code not in ui_languages():
            return
        self.st['language'] = code
        save_settings(self.st)
        shown = system_language() if code == 'system' else code
        self.set(uiLanguage=code, strings=ui_strings(shown), faq=faq_for(shown) or self._s['faq'])

    # ---- the window's sounds (sounds.py): clicks, chimes and an ambient loop, each switched and set loud or soft in Settings
    def apply_sound(self):
        p = self.player
        with p.lock:
            p.fx_on, p.fx_volume = self._s['soundFx'], self._s['fxVolume'] / 100
            p.music_on, p.music_volume = self._s['soundMusic'], (self._s['musicVolume'] / 100) ** 1.5

    @Slot(str)
    def setGraphics(self, mode):
        """how the window is drawn from the next start on: auto (Direct3D), opengl, or software (no effects)"""
        if mode not in GRAPHICS:
            return
        self.st['graphics'] = mode
        self.st.pop('graphics_pending', None)
        save_settings(self.st)
        log(f'graphics set to {mode} for the next start')
        self.set(graphicsPending=mode if mode != self._s['graphicsMode'] else '')

    @Slot(bool)
    def setLite(self, on):
        """light effects: no blur, no shadows, no drifting colour; for a slow or troublesome card"""
        self.st['lite'] = bool(on)
        save_settings(self.st)
        self.set(liteGraphics=bool(on) or drawn_mode(self.st) == 'software')

    @Slot()
    def restartApp(self):
        if self.busy():
            self.tell('A build is running', 'Restart once the build has finished, or cancel it first.', 'warn')
            return
        if start_again():
            self.stop_for_close()
            QApplication.quit()

    @Slot()
    def openLog(self):
        """the folder with window.log, the log selected, to send along with a report"""
        path = log_path()
        log('the log was opened from the window')
        if WIN:
            subprocess.Popen(['explorer', '/select,', path])
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))

    @Slot(bool)
    def setLibraryList(self, on):
        """Your games as a list of big rows, or as tiles"""
        self.st['library_list'] = bool(on)
        save_settings(self.st)
        self.set(libraryList=bool(on))

    @Slot(str)
    def playSound(self, name):
        self.player.play(name)

    @Slot(bool)
    def setSoundFx(self, on):
        self.st['sound_fx'] = bool(on)
        save_settings(self.st)
        self.set(soundFx=bool(on))
        self.apply_sound()
        self.player.play('select')

    @Slot(bool)
    def setSoundMusic(self, on):
        self.st['sound_music'] = bool(on)
        save_settings(self.st)
        self.set(soundMusic=bool(on))
        self.apply_sound()

    @Slot(int)
    def setFxVolume(self, volume):
        self.st['fx_volume'] = max(0, min(100, int(volume)))
        save_settings(self.st)
        self.set(fxVolume=self.st['fx_volume'])
        self.apply_sound()
        self.player.play('move')

    @Slot(int)
    def setMusicVolume(self, volume):
        self.st['music_volume'] = max(0, min(100, int(volume)))
        save_settings(self.st)
        self.set(musicVolume=self.st['music_volume'])
        self.apply_sound()

    @Slot(bool)
    def setNotify(self, on):
        """a Windows notification when a build ends while the window isn't in front"""
        self.st['notify'] = bool(on)
        save_settings(self.st)
        self.set(notify=bool(on))

    def notify_done(self, title, text):
        if not self._s['notify'] or QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(QIcon(QPixmap.fromImage(draw_icon(64))), self)
            self.tray.setToolTip(APP)
            self.tray.messageClicked.connect(self.raise_window)
        self.tray.show()  # Windows shows a notification only for an icon in the tray
        self.tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 10000)

    def raise_window(self):
        for w in QGuiApplication.topLevelWindows():
            if w.isVisible():
                w.showNormal()
                w.requestActivate()

    @Slot()
    def refreshCompat(self):
        """the compatibility list from GitHub's main branch, fetched off the window's thread"""
        if self.compat_job and self.compat_job.is_alive():
            return
        self.set(compatState='checking')

        def work():
            try:
                self.updateEvent.emit('compat', fetch_compat())
            except (OSError, ValueError) as e:
                self.updateEvent.emit('compat', e)
        self.compat_job = threading.Thread(target=work, daemon=True)
        self.compat_job.start()

    def compat_fetched(self, value):
        if isinstance(value, Exception):
            self.set(compatState='failed')
            return
        compat, fetched = value
        rows = build_compat_list(compat)
        self.compat_by_id = {row['program_id']: row for row in rows}
        self.set(compatList=rows, compatFetched=fetched, compatState='done')
        if self.game:
            self.refresh_note()
        self.refresh_library()

    def apply_theme(self, *_):
        """asks Qt for the chosen scheme, so the native title bar follows it too; Unknown hands "system" back to Windows"""
        hints, mode = QGuiApplication.styleHints(), self._s['themeMode']
        asked = {'dark': Qt.ColorScheme.Dark, 'light': Qt.ColorScheme.Light}.get(mode, Qt.ColorScheme.Unknown)
        if getattr(self, 'asked', None) != asked:  # setColorScheme signals colorSchemeChanged, which calls this again
            self.asked = asked
            hints.setColorScheme(asked)
        # the mode, not colorScheme() alone: a platform without schemes (offscreen) ignores the request
        self.set(dark=mode == 'dark' or mode == 'system' and hints.colorScheme() == Qt.ColorScheme.Dark)

    # ---- choosing
    def open_dump(self, path):
        try:
            return dumps.Dump(path)
        except Exception as e:  # a truncated or foreign file can fail anywhere in its headers
            self.tell('Can\'t read that file', f'{os.path.basename(path)}: {e if isinstance(e, (dumps.DumpError, OSError)) else "not a 3DS dump this can read"}',
                      'error')
            return None

    @Slot()
    def chooseGame(self):
        if self._s['building']:
            return
        start = self.st.get('last_dir') or next(iter(emulator_paths()[0]), '')
        path = QFileDialog.getOpenFileName(None, 'Choose a 3DS game', start, DUMPS)[0]
        if path:
            self.open_game(path)

    @Slot()
    def chooseHomeMenu(self):
        """Open a known HOME Menu export, or ask for one when the NAND copy is unreadable."""
        if self.busy():
            return
        home_id = f'{dumps.HOME_MENU_ID:016x}'
        recent = [entry['path'] for entry in reversed(self.st.get('library', []))
                  if entry.get('id') == home_id and os.path.isfile(entry['path'])]
        for path in dict.fromkeys(recent + emulator_installed_programs()):
            try:
                dump = dumps.Dump(path)
                is_home = dump.title_id == dumps.HOME_MENU_ID
                dump.f.close()
            except (OSError, ValueError, dumps.DumpError):
                continue
            if is_home:
                self.open_game(path, ask=False)
                return
        self.chooseHomeMenuFile()

    @Slot()
    def chooseHomeMenuFile(self):
        if self.busy():
            return
        path = QFileDialog.getOpenFileName(None, 'Choose a readable North American 3DS HOME Menu export',
                                           self.st.get('last_dir', ''), DUMPS)[0]
        if not path:
            return
        dump = self.open_dump(path)
        if dump is None:
            return
        is_home = dump.title_id == dumps.HOME_MENU_ID
        dump.f.close()
        if not is_home:
            self.tell('Choose a 3DS HOME Menu export', 'This Builder supports the North American HOME Menu (0004003000008F02).', 'warn')
            return
        self.open_game(path, ask=False)

    def open_game(self, path, ask=True, remember=True):
        if remember:
            self.st['last_dir'] = os.path.dirname(path)
        d = self.open_dump(path)
        if d is None:
            return
        if d.kind in ('update', 'dlc'):
            self.tell(f'That\'s {"an update" if d.kind == "update" else "DLC"}', 'Choose the game itself first: you\'re asked about its update and DLC right after.')
            return
        if d.kind not in dumps.BUILDABLE_KINDS:
            self.tell('That isn\'t a game', 'It looks like a system title.', 'error')
            return
        if d.encrypted() and not decrypt.have_keys(self.st['keys']):
            self.tell('This dump is encrypted', 'Choose the folder with boot9.bin from your own 3DS '
                       'under 3DS keys, then pick the game again.', 'warn')
            return
        try:
            decrypt.use_keys(self.st['keys'])
            d.read_names()
        except dumps.DumpError as e:
            self.tell('Couldn\'t read this game', str(e), 'error')
            return
        self.game, self.update, self.dlc, self.mod_list = d, None, None, []
        remembered = dict(self.st.get('extras', {}).get(f'{d.title_id:016x}', {}))
        language = self.st.get('game_languages', {}).get(f'{d.title_id:016x}')
        info = pipeline.profile_for(d) or pipeline.derived(d)
        known = info['status'] in ('Plays', 'Complete')  # compat.json: tested on a real Wii U, or finished there
        home = d.kind == 'home'
        output_format = self._library_formats.get(d.path, 'wup')
        update_parts = self.st.get('wup_update_parts', 'both')
        if output_format == 'wup-update-sd':
            output_format, update_parts = 'wup-update', 'binary-sd'
        if home:
            output_format = 'wup'
        self.set(hasGame=True, homeMenu=home, wupUpdateParts=update_parts, shaderReport=self._shader_reports.get(d.title_id, ''), outputFormat=output_format, known=known, badge=f'{info["status"]} on Wii U' if known else 'Untested', language=language if language in pipeline.LANGUAGES else '', gameName=info['name'], gameLanguage=language if language in pipeline.LANGUAGES else '', maker=d.publisher or '',
                 icon=icon_url(d.icon) if d.icon else '', meta=f'{d.product}  ·  {d.title_id:016X}  ·  {describe(d)}', view='form', coverChoices=[], coverState='')
        self.restoring = True  # cleared and filled again from what's remembered, which stays as it is
        try:
            self.set_extra('update', None)
            self.set_extra('dlc', None)
            self.set_extra('mod', None)
            restored = self.restore_extras(d, remembered)
        finally:
            self.restoring = False
        saved = self.st.get('art', {}).get(f'{d.title_id:016x}')  # a game keeps the banner art chosen for it; '' is "none, on purpose"
        icon = self.stored_icon(d)
        self.set_art(saved if saved and os.path.isfile(saved) else None, icon if icon and os.path.isfile(icon) else None, remember=False)
        bezel = self.st.get('pad_bezel', {}).get(f'{d.title_id:016x}')
        self.set_bezel(bezel if bezel and os.path.isfile(bezel) else None, remember=False)
        pad_art = self.st.get('pad_art', {}).get(f'{d.title_id:016x}')
        self.set_pad_art(pad_art if pad_art and os.path.isfile(pad_art) else None, remember=False)
        sound = self.st.get('boot_sound', {}).get(f'{d.title_id:016x}')
        self.set_game_sound(sound if sound and os.path.isfile(sound) else None, remember=False)
        save = self.st.get('save_in', {}).get(f'{d.title_id:016x}')
        self.set_save(save if save and os.path.isdir(save) else None, remember=False)
        if saved is None and not home:  # nothing chosen yet: its cover art, fetched off the window's thread
            threading.Thread(target=self.fetch_cover, args=(d, info['name']), daemon=True).start()
        self.refresh_files()
        if remember:
            self.remember_game(d, info['name'])
        if ask and not restored and not home:  # a game picked again from the library, or with its extras remembered, keeps quiet
            self.run_flow(self.extras())

    def restore_extras(self, d, remembered):
        """the update, DLC and mod remembered for a game, where their files still are; whether any came back"""
        back = False
        for kind in ('update', 'dlc'):
            path = remembered.get(kind)
            if path and os.path.isfile(path):
                try:
                    extra = dumps.Dump(path)
                except Exception:  # moved or replaced by something else
                    continue
                if extra.kind == kind and extra.unique == d.unique:
                    self.set_extra(kind, extra)
                    back = True
        kept = remembered.get('mods')
        if kept is None and remembered.get('mod'):  # one mod, as Builders before the list kept it
            kept = [dict(path=remembered['mod'], on=True)]
        for m in kept if isinstance(kept, list) else []:
            if isinstance(m, dict) and isinstance(m.get('path'), str) and os.path.exists(m['path']):
                back = self.add_mod(m['path'], quiet=True, on=m.get('on') is not False) or back
        return back

    # ---- the library: the games picked before, as the tiles on the Games page
    def remember_game(self, d, name):
        games = [g for g in self.st.get('library', []) if g['path'] != d.path]
        games.append(dict(path=d.path, name=name, id=f'{d.title_id:016x}', product=d.product or '', icon=icon_url(d.icon) if d.icon else ''))
        self.st['library'] = games[-LIBRARY_MAX:]
        save_settings(self.st)
        self.refresh_library()

    def refresh_library(self):
        """what the window shows of each remembered game: its name, its picture (the cover if this PC has it, else its own icon), and
        which one is open"""
        covers_dir = covers_folder()
        shown = []
        for g in self.st.get('library', []):
            art = (self.st.get('icon_art', {}).get(g['id']) or self.st.get('art', {}).get(g['id'])  # a square icon fills a tile best
                   or os.path.join(covers_dir, (covers.game_code(g['product']) or '-') + '.jpg'))
            cover = QUrl.fromLocalFile(art).toString() if os.path.isfile(art) else ''
            result = self.compat_by_id.get(g['id'].upper(), {})
            status = result.get('wiiu_status', 'Untested')
            last = next((h for h in self.st.get('history', []) if h.get('path') == g['path']), None)
            built = next((h for h in self.st.get('history', []) if h.get('path') == g['path'] and h.get('ok')), None)
            output_formats = ['wup', 'wup-update-sd', 'wup-update', 'homebrew', 'launcher-module', 'launcher-both']
            selected_format = self._library_formats.get(g['path'], 'wup')
            if selected_format == 'launcher-shaders':
                selected_format = 'launcher-both'
            if selected_format not in output_formats:
                selected_format = 'wup'
            shown.append(dict(path=g['path'], name=g['name'], icon=g['icon'], cover=cover, current=bool(self.game and getattr(self.game, 'path', None) == g['path']),
                              status=status, cemu=result.get('cemu_status', 'Untested'), built=built is not None,
                              lastOk=bool(last and last.get('ok')), lastWhen=last.get('when', '') if last else '',
                              lastWhere=last.get('dest', '') if last else '',
                              stale=bool(built and built.get('version') != VERSION), outputFormat=selected_format,
                              outputFormats=output_formats))  # built by an older Builder: a new build has its fixes
        self.set(library=shown)

    # ---- the builds that ended: kept in the settings for the Builds page and the library's tiles
    def refresh_history(self):
        rows = []
        for h in self.st.get('history', []):
            secs = int(h.get('seconds', 0))
            rows.append(dict(name=h.get('name', ''), path=h.get('path', ''), ok=bool(h.get('ok')), when=h.get('when', ''),
                             where=h.get('where', ''), dest=h.get('dest', ''), detail=h.get('detail', ''), version=h.get('version', ''),
                             canRetryPack=bool(h.get('retry_pack') and Path(h['retry_pack']).is_dir()),
                             seconds=secs,  # the C# window's statistics
                             duration=f'{secs // 60} min {secs % 60:02d} s' if secs >= 60 else f'{secs} s' if secs else ''))
        self.set(history=rows)

    def record(self, job, ok, detail, lines=None):
        if not job.game_path:
            return
        entry = dict(retry_pack=job.retry_pack if not ok else '', name=job.name, path=job.game_path, title=job.title, ok=ok, when=time.strftime('%Y-%m-%d %H:%M'),
                     where=detail if ok else '', dest=f'Wii U {job.ftp}' if job.ftp else ('SD card ' if job.card else '') + job.destination, detail='' if ok else detail[:400],
                     build_log='\n'.join((self.log_lines if lines is None else lines)[-300:])[-24000:], version=VERSION,
                     seconds=int(time.time() - job.started) if job.started else 0)
        self.st['history'] = ([entry] + self.st.get('history', []))[:HISTORY_MAX]
        save_settings(self.st)
        self.refresh_history()
        self.refresh_library()

    @Slot()
    def clearHistory(self):
        self.st['history'] = []
        save_settings(self.st)
        self.refresh_history()
        self.refresh_library()

    @Slot(int)
    def openHistoryFolder(self, index):
        rows = self._s['history']
        where = rows[index]['where'] if 0 <= index < len(rows) else ''
        if os.path.isdir(where):
            os.startfile(where) if WIN else subprocess.Popen(['xdg-open', where])

    @Slot(int, str, str, str)
    def reportPlay(self, index, result, notes, on):
        """how a game built here played, as a new issue on GitHub with what's known filled in: the compatibility list grows from these, once
        the team approves one (playtest_body). result is 'great', 'issues' or 'broken', on 'wiiu' or 'cemu'; the user reads the issue and
        sends it, or not."""
        rows = self.st.get('history', [])
        if not 0 <= index < len(rows) or result not in PLAY_RESULTS or on not in PLAY_ON:
            return
        h = rows[index]
        from urllib.parse import urlencode
        said = PLAY_RESULTS[result]
        body = playtest_body(h, result, notes, on)
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(PROJECT_URL + '/issues/new?' +
                                      urlencode(dict(title=f'Playtest: {h.get("name", "")} - {said} on {PLAY_ON[on]}', body=body))))

    @Slot(result=int)
    def queueOutdated(self):
        """every game of the library built by an older Builder, into the queue with what's remembered for it, and the queue started: the
        new Builder's fixes for all of them in one go. Returns how many went in."""
        if self.busy():
            return 0
        added = 0
        for g in [g for g in self._s['library'] if g.get('stale')]:
            before = len(self.jobs)
            self.openRecent(g['path'])
            if self.game and self.game.path == g['path']:
                self.enqueue_with_manifest()
            if len(self.jobs) != before:
                added += 1
                queued_ids.add(expected_base_id)
        if added:
            self.startQueue()
        return added

    @Slot()
    def massUpdateGames(self):
        """Queue games with one unambiguous matching base manifest on the selected SD or Wii U FTP."""
        if self.busy() or self._s['bulkScanning']:
            return
        self.refresh_cards()
        card, address = self.st.get('card', ''), self.st.get('wiiu_address', '')
        target = self._s['target']
        if target == 'card' and not card:
            self.tell('No SD card found', 'Insert the SD card or select Wii U FTP.', 'warn')
            return
        if target == 'wiiu' and not address:
            self._bulk_discovery_pending = True
            self.findWiiu()
            return
        if target not in ('card', 'wiiu'):
            self.tell('Choose an update destination', 'Select SD card or Wii U FTP.', 'warn')
            return
        self.set(bulkScanning=True)
        cache = Path(self.build_folder()) / 'ftp-base-manifests'

        def work():
            try:
                manifests = self.destination_manifests(target, address if target == 'wiiu' else card, cache)
                self.updateEvent.emit('bulk-manifests', (target, address, manifests, ''))
            except (OSError, wiiu_ftp.SendError) as error:
                self.updateEvent.emit('bulk-manifests', (target, address, [], str(error)))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def destination_manifests(target, destination, cache):
        if target == 'wiiu':
            return wiiu_ftp.fetch_base_manifests(destination, cache)
        roots = (Path(destination) / 'install', Path(destination) / '3DS2U' / 'base-manifests')
        return [str(path) for root in roots if root.is_dir() for path in root.rglob('*.base.json')]

    def queue_manifest_updates(self, target, address, manifests, error):
        self.set(bulkScanning=False)
        if error:
            self.tell('Could not read base manifests', error, 'error')
            return
        if self.busy():
            return
        if not manifests:
            self.tell('No base manifests found', 'No matching .base.json files were found in the SD install folder or 3DS2U recovery folder.', 'warn')
            return
        by_id = self.manifests_by_title(manifests)
        self.queue_matched_updates(target, address, by_id)

    @staticmethod
    def manifests_by_title(manifests):
        by_id = {}
        seen_bases = set()
        for path in manifests:
            try:
                base_id = int(json.loads(Path(path).read_text(encoding='utf-8'))['base_title_id'], 16)
                record = pipeline.wup_update.read_manifest(path, base_id)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            generation = (base_id, record['identity'], record.get('built_at'))
            if generation not in seen_bases:
                seen_bases.add(generation)
                by_id.setdefault(base_id, []).append((path, record))
        return by_id

    def queue_matched_updates(self, target, address, by_id):
        self.setTarget(target)
        if target == 'wiiu':
            self.setWiiuAddress(address)
        wanted = {(record['inputs']['program_id'].lower(), record['inputs'].get('game_version', 0))
                  for matches in by_id.values() for _, record in matches
                  if isinstance(record['inputs'].get('program_id'), str)}
        added, ambiguous = 0, 0
        queued_ids, input_mismatches = set(), set()
        for path in self.bulk_game_candidates(wanted):
            self.open_game(path, ask=False, remember=False)
            if not (self.game and self.game.path == path) or self.homeMenu:
                continue
            info = pipeline.profile_for(self.game) or pipeline.derived(self.game)
            try:
                expected_base_id = pipeline.native_output_id(int(info['title_id'], 16), self.game.title_id)
            except ValueError:
                continue
            matches = by_id.get(expected_base_id, [])
            if len(matches) > 1:
                ambiguous += 1
                continue
            if len(matches) != 1 or expected_base_id in queued_ids:
                continue
            manifest, record = matches[0]
            self.match_bulk_extras(record['inputs'])
            if pipeline.installed_input_summary(self.game, self.update, self.dlc) != record['inputs']:
                input_mismatches.add(expected_base_id)
                continue
            self.setLibraryOutputFormat('wup-update-sd')
            self.st['wup_base_manifest'] = manifest
            self.set(wupBaseText=manifest, hasWupBase=True)
            before = len(self.jobs)
            self.enqueue_with_manifest()
            added += len(self.jobs) - before
            self.setLibraryOutputFormat(self._library_formats.get(path, 'wup'))
        if added:
            save_settings(self.st)
            self.refresh_library()
            self.startQueue()
        if ambiguous:
            self.tell('Some games were skipped', f'{ambiguous} game(s) had multiple base manifests. Keep only the one from the installed full WUP.'
                      + (f' Queued {added} unambiguous game(s).' if added else ''), 'warn')
        elif input_mismatches - queued_ids:
            self.tell('Some installed inputs are missing',
                      'These games need the original dump, update and DLC used for their installed WUP: '
                      + ', '.join(f'{base:016X}' for base in sorted(input_mismatches - queued_ids)), 'warn')
        elif not added:
            self.tell('No matching games to update', 'No game in Your games has a single matching .base.json on this SD card.'
                      if target == 'card' else 'No game in Your games has a single matching .base.json on the Wii U SD card.', 'warn')

    def bulk_game_candidates(self, wanted):
        """Find installed game revisions even if they fell out of the recent list."""
        library = self.st.get('library', [])
        ids = {title for title, _ in wanted}
        paths = {g['path'] for g in library if g['id'].lower() in ids}
        candidates = []
        found = set()

        def consider(path):
            try:
                dump = dumps.Dump(path)
                revision = (f'{dump.title_id:016x}', dump.version)
                dump.f.close()
            except (OSError, ValueError, dumps.DumpError):
                return
            if revision in wanted:
                candidates.append(path)
                found.add(revision)

        for path in sorted(paths):
            consider(path)
        if wanted <= found:
            return candidates

        folders = dict(emulator_scan_directories())
        for g in library:
            directory = Path(g['path']).parent
            if directory.is_dir():
                folders.setdefault(str(directory), False)
                folders.setdefault(str(directory.parent), False)
        for folder, recursive in folders.items():
            for path in game_files_in_directory(folder, recursive):
                if path not in paths:
                    paths.add(path)
                    consider(path)
                if wanted <= found:
                    return candidates
        return candidates

    def match_bulk_extras(self, inputs):
        # For a bulk update, the installed manifest selects the update and DLC.
        # Leave the game's remembered extras available for ordinary new builds.
        candidates = None
        self.restoring = True
        try:
            for kind in ('update', 'dlc'):
                current = getattr(self, kind)
                expected = inputs.get(kind)
                if expected is None:
                    if current:
                        self.set_extra(kind, None)
                    continue
                if current and f'{current.title_id:016X}' == expected['title_id'] and current.version == expected['version']:
                    continue
                if candidates is None:
                    candidates = self.nearby(inputs)
                if kind in candidates:
                    self.set_extra(kind, candidates[kind])
        finally:
            self.restoring = False

    @Slot(int)
    def showHistoryDetails(self, index):
        rows = self.st.get('history', [])
        if not 0 <= index < len(rows):
            return
        entry = rows[index]
        details = '\n\n'.join(filter(None, (entry.get('detail'), entry.get('build_log'))))
        if not details:
            self.tell(entry['name'], 'No build output was saved for this entry.')
            return

        def show():
            save = yield dict(title=entry['name'], message=details, yes='Save log', no='Close', tone='info')
            if save:
                path = QFileDialog.getSaveFileName(None, 'Save build log', '3DS2U-build.log', 'Log files (*.log);;All files (*)')[0]
                if path:
                    try:
                        Path(path).write_text(private(details) + '\n', encoding='utf-8')
                    except OSError as error:
                        self.tell('Could not save the build log', str(error), 'error')

        self.run_flow(show())

    @Slot(int)
    def retryPacking(self, index):
        rows = self.st.get('history', [])
        if self.busy() or not 0 <= index < len(rows):
            return
        entry = rows[index]
        snapshot = entry.get('retry_pack', '')
        if not snapshot or not Path(snapshot).is_dir():
            self.tell('Prepared title unavailable', 'Build the game again to prepare a new title.')
            return
        otp = self.st.get('otp', '')
        if not os.path.isfile(otp):
            self.tell('Wii U OTP missing', 'Choose your Wii U OTP in Settings before retrying.')
            return
        destination = QFileDialog.getExistingDirectory(None, 'Choose a folder for the WUP')
        if not destination:
            return
        argv = [sys.executable, '--pipeline'] if FROZEN else [
            sys.executable.replace('pythonw.exe', 'python.exe'), '-u', os.path.join(HERE, 'pipeline.py')]
        argv += ['--retry-wup', snapshot, '--out', destination, '--otp', otp]
        env = dict(os.environ, PYTHONIOENCODING='utf-8', THREEDII_BUILD=self.build_folder())
        self.launch_build(BuildJob(entry['name'], tuple(argv), destination, False, env, '',
                                   game_path=entry['path'], title=entry.get('title', '')))

    @Slot(int)
    def reportProblem(self, index):
        """a new issue on GitHub, its title and what's known filled in; the user reads it and sends it, or not. Paths in the user's own folder
        are named by %USERPROFILE%, never by the user's name."""
        rows = self.st.get('history', [])
        if not 0 <= index < len(rows):
            return
        h = rows[index]
        from urllib.parse import urlencode
        failure = private(h.get('detail', ''))
        build_log = h.get('build_log') or h.get('detail', '')
        if len(build_log) > 6000:
            build_log = '[earlier build output omitted]\n' + build_log[-6000:]
        issue_body = (f'**Game:** {h.get("name", "")} (`{h.get("title", "").upper()}`)\n**Builder:** {h.get("version", VERSION)} on '
                      f'{"Windows" if WIN else sys.platform}\n**When:** {h.get("when", "")}\n\n**Failure summary:**\n```text\n{failure or "(not recorded)"}\n```\n\n'
                      f'**Captured build output:**\n```text\n{private(build_log)}\n```\n\n'
                      '**What happened:**\n\nPlease describe what you were doing when this failed. Attach `window.log` from Settings > Graphics > Open the log if relevant.\n')
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(PROJECT_URL + '/issues/new?' + urlencode(dict(title=f'Build failed: {h.get("name", "")}', body=issue_body))))

    @Slot(str)
    def rebuildGame(self, path):
        """a game from the library built again with what's remembered for it"""
        if self.busy():
            return
        previous_format = self._s['outputFormat']
        selected_format = self._library_formats.get(path, 'wup')
        if selected_format == 'launcher-shaders':
            selected_format = 'launcher-both'
        if not (self.game and self.game.path == path):
            self.openRecent(path)
        if self.game and self.game.path == path:
            self.setLibraryOutputFormat(selected_format)
            self.refresh_cards()
            self.build()
        else:
            self.setLibraryOutputFormat(previous_format)

    @Slot(str, str)
    def setGameBuildFormat(self, path, value):
        allowed = ('wup', 'wup-update-sd', 'wup-update', 'homebrew', 'launcher-module', 'launcher-both')
        if value not in allowed:
            return
        self._library_formats[path] = value
        self.st['library_formats'] = dict(self._library_formats)
        save_settings(self.st)
        if self.game and self.game.path == path:
            self.setLibraryOutputFormat(value)
        self.refresh_library()

    @Slot()
    def scanFolder(self):
        """every 3DS game in a folder (and the folders in it) added to the library, without opening them"""
        if self._s['building']:
            return
        folder = QFileDialog.getExistingDirectory(None, 'Choose a folder with your 3DS games', self.st.get('last_dir', ''))
        if not folder:
            return
        self.scan_game_folders([folder])

    @Slot()
    def scanEmulatorGames(self):
        if not self._s['building']:
            self.find_system(False)
            unreadable_home = []
            self.scan_game_folders(emulator_scan_directories(),
                                   installed=emulator_installed_programs(unreadable_home=unreadable_home),
                                   unreadable_home=unreadable_home)

    @Slot()
    def importHomeTheme(self):
        if self.busy():
            return
        source = QFileDialog.getOpenFileName(None, 'Choose a 3DS HOME Menu theme', self.st.get('last_dir', ''),
                                             '3DS HOME themes (*.zip *.cia)')[0]
        if not source:
            return
        sd_root = QFileDialog.getExistingDirectory(None, 'Choose the root of the Wii U SD card', self.st.get('card', ''))
        if not sd_root:
            return
        import home_themes
        decrypt.use_keys(self.st['keys'])
        try:
            target = home_themes.import_theme(source, sd_root)
        except (OSError, ValueError) as error:
            self.tell('Theme import failed', str(error), 'error')
            return
        self.tell('Theme copied', str(target))

    @Slot()
    def scanNand(self):
        if self._s['building']:
            return
        folder = QFileDialog.getExistingDirectory(None, 'Choose an extracted 3DS NAND or emulator folder',
                                                   self.st.get('system', ''))
        if folder:
            if dumps.nand_titles(folder):
                self.import_system(folder, report_busy=True)
                self.refresh_files()
            unreadable_home = []
            installed = list(dumps.installed_programs(folder, unreadable_home=unreadable_home))
            self.scan_game_folders([], installed=installed, unreadable_home=unreadable_home)

    def discover_emulator_library(self):
        if self._s['building']:
            return
        self.find_system(False)
        folders = emulator_scan_directories()
        self.scan_game_folders(folders, installed=emulator_installed_programs(), quiet=True)

    def scan_game_folders(self, folders, *, installed=(), quiet=False, unreadable_home=()):
        found, locked = 0, 0
        repaired = False
        entries = {entry['path']: entry for entry in self.st.get('library', [])}
        decrypt.use_keys(self.st['keys'])
        candidates = list(installed)
        for item in folders:
            folder, recursive = item if isinstance(item, tuple) else (item, True)
            candidates.extend(game_files_in_directory(folder, recursive))
        for path in dict.fromkeys(candidates):
            if found >= LIBRARY_MAX:
                break
            previous = entries.get(path)
            if previous and previous.get('icon'):
                continue
            try:
                d = dumps.Dump(path)
                if d.kind not in dumps.BUILDABLE_KINDS:
                    continue
                if d.encrypted() and not decrypt.have_keys(self.st['keys']):
                    locked += 1
                    continue
                d.read_names()
                info = pipeline.profile_for(d) or pipeline.derived(d)
            except (OSError, ValueError, dumps.DumpError, decrypt.DecryptError):
                continue
            if previous:
                if d.icon:
                    entries[path] = {**previous, 'icon': icon_url(d.icon)}
                    repaired = True
                continue
            entries[path] = dict(path=path, name=info['name'], id=f'{d.title_id:016x}',
                                 product=d.product or '', icon=icon_url(d.icon) if d.icon else '')
            found += 1
        if found or repaired:
            self.st['library'] = list(entries.values())[-LIBRARY_MAX:]
            save_settings(self.st)
            self.refresh_library()
        if quiet:
            return
        self.tell('Folder scanned', f'{found} game{"s" if found != 1 else ""} added to Your games.' +
                  (f' {locked} encrypted one{"s" if locked != 1 else ""} need your 3DS keys first (Settings).' if locked else '') +
                  (' A 3DS HOME Menu was found, but its installed content could not be read as NCCH. '
                   'Choose a readable .app, .cxi, or .cia export of your HOME Menu.' if unreadable_home else ''))

    @Slot('QVariantList')
    def dropFiles(self, urls):
        """files dropped on the window: a game opens; an update, DLC or mod (a .zip or a folder) goes with the open game"""
        if self._s['building']:
            return
        for url in urls:
            path = QUrl(url).toLocalFile() if isinstance(url, str) and '://' in url else url if isinstance(url, str) else ''
            if not path:
                continue
            if os.path.isdir(path) or path.lower().endswith('.zip'):
                if self.game:
                    self.add_mod(path)
                continue
            if not path.lower().endswith(DUMP_EXTS):
                continue
            d = self.open_dump(path)
            if d is None:
                continue
            if d.kind in ('update', 'dlc'):
                if self.game and d.unique == self.game.unique:
                    self.set_extra(d.kind, d)
                else:
                    self.tell(f'That\'s {"an update" if d.kind == "update" else "DLC"}', 'Open its game first, then drop it on the window again.')
            else:
                self.open_game(path)

    @Slot()
    def resetGameOptions(self):
        """what's remembered for the open game forgotten: its update, DLC, mod and language"""
        if not self.game:
            return
        tid = f'{self.game.title_id:016x}'
        self.st.get('extras', {}).pop(tid, None)
        self.st.get('game_languages', {}).pop(tid, None)
        for kind in ('update', 'dlc', 'mod'):
            self.set_extra(kind, None)
        save_settings(self.st)
        self.set(gameLanguage='')

    @Slot(str)
    def openRecent(self, path):
        if self._s['building'] or (self.game and self.game.path == path):
            return
        if not os.path.isfile(path):
            self.tell('That game has moved', 'Its file is no longer where it was. Choose it again on the Build page (Ctrl+O).', 'warn')
            self.forgetGame(path)
            return
        self.open_game(path, ask=False)

    @Slot(str)
    def forgetGame(self, path):
        self.st['library'] = [g for g in self.st.get('library', []) if g['path'] != path]
        save_settings(self.st)
        self.refresh_library()

    def refresh_note(self):
        result = self.compat_by_id.get(f'{self.game.title_id:016X}', {})
        if result.get('wiiu_status') in ('Plays', 'Complete'):
            badge, note = f'{result["wiiu_status"]} on Wii U', result['wiiu_note']
        elif result.get('cemu_status') == 'Plays':
            badge, note = 'Plays in Cemu', 'Wii U play is unverified. ' + result['cemu_note']
        else:
            badge = 'Untested'
            note = result.get('wiiu_note') or result.get('cemu_note') or 'Wii U play is unverified. The game may fail to start or stop during play.'
        if any(m['on'] for m in self.mod_list):
            badge = 'Untested with mod'
            note += ' The playtest status applies to the game without this mod.'
        self.set(badge=badge, note=note, known=badge.startswith(('Plays', 'Complete')))

    def nearby(self, exact=None):
        """Find nearby update and DLC dumps, optionally matching an installed base."""
        found = {}
        folder = Path(self.game.path).parent
        folders = (folder, folder.parent) if exact is not None else (folder,)
        for directory in folders:
            try:
                entries = sorted(directory.iterdir())[:400]
            except OSError:
                continue
            for path in entries:
                if str(path) == self.game.path or path.suffix.lower() not in DUMP_EXTS:
                    continue
                try:
                    d = dumps.Dump(str(path))
                except Exception:  # anything else in the folder, or a damaged dump
                    continue
                if d.unique != self.game.unique or d.kind not in ('update', 'dlc'):
                    continue
                if exact is not None and exact.get(d.kind) != dict(title_id=f'{d.title_id:016X}', version=d.version):
                    continue
                if d.kind not in found or d.version > found[d.kind].version:
                    found[d.kind] = d
        return found

    def extras(self):
        """the questions after a game is chosen: its update, then its DLC"""
        found, name = self.nearby(), self._s['gameName']
        for kind, what, why in (('update', 'an update', 'the latest version of the game, with its fixes'),
                                ('dlc', 'DLC', 'its downloadable content: extra levels, items and so on')):
            d = found.get(kind)
            if d:
                if (yield dict(title=f'Found {what} for {name}', message=f'{describe(d)}  ·  {os.path.basename(d.path)}\n\nUse it? It adds {why}.',
                               yes='Use it', no='No thanks', tone='ask')):
                    self.set_extra(kind, d)
            elif (yield dict(title=f'Do you have {what} for {name}?', message=f'Using it adds {why}. Choose "I have it" to pick the file.',
                             yes='I have it', no='No', tone='ask')):
                self.chooseExtra(kind)
        if (yield dict(title=f'Do you have a mod for {name}?', message='A mod made for Luma on a 3DS: a .zip or a folder with luma/titles/<title id>/ '
                       'in it (new files, code.ips, code.bps or code.bin). The builder puts it in before recompiling. Plugins (.3gx, like CTGP-7) '
                       'can\'t be built in.', yes='I have one', no='No', tone='ask')):
            self.chooseMod('zip' if (yield dict(title='A .zip or a folder?', message='How did the mod come?', yes='A .zip', no='A folder', tone='ask'))
                           else 'folder')

    @Slot(str)
    def chooseExtra(self, kind):
        what = 'update' if kind == 'update' else 'DLC'
        path = QFileDialog.getOpenFileName(None, f'Choose the {what} for {self._s["gameName"]}', os.path.dirname(self.game.path), DUMPS)[0]
        if not path:
            return
        d = self.open_dump(path)
        if d is None:
            return
        if d.kind != kind or d.unique != self.game.unique:
            self.tell(f'That isn\'t the {what}', f'It isn\'t the {what} for {self._s["gameName"]}.', 'error')
            return
        self.set_extra(kind, d)

    @Slot(str)
    def chooseMod(self, how):
        start = os.path.dirname(self.game.path)
        if how == 'zip':
            path = QFileDialog.getOpenFileName(None, f'Choose the mod for {self._s["gameName"]}', start, 'Mods (*.zip);;All files (*.*)')[0]
        else:
            path = QFileDialog.getExistingDirectory(None, f'Choose the mod folder for {self._s["gameName"]}', start)
        if path:
            self.add_mod(path)

    def add_mod(self, path, quiet=False, on=True):
        """a mod at the end of the game's list (one there already is switched on instead); whether it could be used"""
        try:
            m = mods.Mod(path, self.game.title_id)
        except (mods.ModError, OSError) as e:
            if not quiet:
                self.tell('That mod can\'t be used', str(e), 'error')
            return False
        parts = ([f'{len(m.romfs)} files'] if m.romfs else []) + ([m.code.rsplit('/', 1)[-1]] if m.code else []) + (['exheader'] if m.exheader else [])
        m.close()
        same = [x for x in self.mod_list if os.path.normcase(os.path.abspath(x['path'])) == os.path.normcase(os.path.abspath(path))]
        if same:
            same[0]['on'] = True
        else:
            self.mod_list.append(dict(path=path, on=on, what=', '.join(parts)))
        self.mods_changed()
        return True

    def mods_changed(self):
        """the window's list and summary, and what's remembered for the game, after the list changed"""
        on = [m for m in self.mod_list if m['on']]
        if not self.mod_list:
            text = 'None'
        elif len(self.mod_list) == 1:
            m = self.mod_list[0]
            text = f'{m["what"]}  ·  {os.path.basename(m["path"])}' + ('' if m['on'] else '  ·  off')
        else:
            text = f'{len(on)} of {len(self.mod_list)} on: ' + ', '.join(os.path.basename(m['path']) for m in on) if on else f'{len(self.mod_list)} mods, all off'
        self.set(modText=text, hasMod=bool(on),
                 mods=[dict(name=os.path.basename(m['path'].rstrip('/\\')) or m['path'], what=m['what'], on=m['on']) for m in self.mod_list])
        if self.game and not self.restoring:  # remembered for the game: it opens with them next time
            tid = f'{self.game.title_id:016x}'
            kept = self.st.setdefault('extras', {}).setdefault(tid, {})
            kept.pop('mod', None)
            if self.mod_list:
                kept['mods'] = [dict(path=m['path'], on=m['on']) for m in self.mod_list]
            else:
                kept.pop('mods', None)
                if not kept:
                    del self.st['extras'][tid]
            save_settings(self.st)
        if self.game:
            self.refresh_note()

    @Slot(int)
    def toggleMod(self, index):
        if 0 <= index < len(self.mod_list) and not self._s['building']:
            self.mod_list[index]['on'] = not self.mod_list[index]['on']
            self.mods_changed()

    @Slot(int, int)
    def moveMod(self, index, step):
        """a mod one place up (-1) or down (1): the lower one goes on over the higher"""
        to = index + step
        if 0 <= index < len(self.mod_list) and 0 <= to < len(self.mod_list) and not self._s['building']:
            self.mod_list[index], self.mod_list[to] = self.mod_list[to], self.mod_list[index]
            self.mods_changed()

    @Slot(int)
    def removeMod(self, index):
        if 0 <= index < len(self.mod_list) and not self._s['building']:
            del self.mod_list[index]
            self.mods_changed()

    def ask_picture(self, title):
        """a picture the player picks, or None"""
        path = QFileDialog.getOpenFileName(None, title, self.st.get('art_folder', ''), 'Pictures (*.png *.jpg *.jpeg *.bmp *.webp);;All files (*.*)')[0]
        if not path:
            return None
        if QImage(path).isNull():
            self.tell("That picture can't be read", 'Choose a PNG or JPEG picture.', 'error')
            return None
        self.st['art_folder'] = os.path.dirname(path)
        return path

    @Slot()
    def chooseArt(self):
        path = self.ask_picture(f'Choose start-up art for {self._s["gameName"]}')
        if path:
            self.set_art(path, self.icon_art)  # automatic downloads no longer populate the menu icon

    @Slot()
    def chooseIcon(self):
        path = self.ask_picture(f'Choose a Wii U Menu icon for {self._s["gameName"]}')
        if path:
            if self.game:
                self.st.setdefault('icon_picked', {})[f'{self.game.title_id:016x}'] = path
            self.set_art(self.art, path)

    @Slot()
    def removeArt(self):
        self.set_art(None, removed=True)

    @Slot()
    def removeIcon(self):
        self.set_art(self.art, None)

    @Slot()
    def findArt(self):
        """the game's fetched art and icon again (fetch_cover), in place of pictures the player chose or removed"""
        self.set_art(None, None)  # the game's choice forgotten, so its art is looked for again
        threading.Thread(target=self.fetch_cover, args=(self.game, self._s['gameName']), daemon=True).start()

    @Slot()
    def chooseBezel(self):
        path = self.ask_picture(f'Choose a GamePad bezel for {self._s["gameName"]}')
        if path:
            self.set_bezel(path)

    @Slot()
    def removeBezel(self):
        self.set_bezel(None)

    def set_bezel(self, path, remember=True):
        """the picture the GamePad shows where it shows no screen (tools/make_game_title.py, bezel_pixels), remembered for the game"""
        self.bezel = path
        if self.game and remember:
            self.keep_for_game('pad_bezel', path)
        made = bool(path) and os.path.basename(path).startswith('bezel_')
        self.set(bezelText=ART_BEZEL if made else CUSTOM if path else ART_BEZEL if self._s.get('autoBezel') else NO_BEZEL, hasBezel=bool(path),
                 bezelUrl=QUrl.fromLocalFile(path).toString() if path else '')

    def bezel_source(self):
        """the picture a bezel of the game's art is made from: its start-up art, else its GameTDB cover, else none (its icon then)"""
        if self.art and os.path.isfile(self.art):
            return self.art
        code = covers.game_code(getattr(self.game, 'product', '') or '')
        cover = os.path.join(covers_folder(), code + '.jpg') if code else ''
        return cover if cover and os.path.isfile(cover) else None

    def make_art_bezel(self):
        """the open game's bezel of its art, in the covers folder; its path, or None"""
        out = os.path.join(covers_folder(), f'bezel_{self.game.title_id:016x}.png')
        source = self.bezel_source()
        scan = bool(source) and covers.is_case_scan(source, covers_folder())
        return out if art_bezel(source, out, getattr(self.game, 'icon', None), scan) else None

    @Slot()
    def artBezel(self):
        """a GamePad bezel made from the game's art, kept for it"""
        if not self.game:
            return
        path = self.make_art_bezel()
        if not path:
            self.tell("The game's art can't be used", 'There is no picture of it yet. Choose start-up art first, or a picture for the bezel.', 'warn')
            return
        self.set_bezel(path)

    @Slot(bool)
    def setAutoBezel(self, on):
        """every game without a bezel of its own gets one made from its art when it's built"""
        self.st['auto_bezel'] = bool(on)
        save_settings(self.st)
        self.set(autoBezel=bool(on))
        if not self.bezel:
            self.set(bezelText=ART_BEZEL if on else NO_BEZEL)

    def keep_for_game(self, key, path):
        """a path chosen for the open game (settings[key][title id]), or forgotten with None"""
        chosen = self.st.setdefault(key, {})
        if path:
            chosen[f'{self.game.title_id:016x}'] = path
        else:
            chosen.pop(f'{self.game.title_id:016x}', None)
        save_settings(self.st)

    @Slot()
    def choosePadArt(self):
        path = self.ask_picture(f'Choose a GamePad start-up picture for {self._s["gameName"]}')
        if path:
            self.set_pad_art(path)

    @Slot()
    def removePadArt(self):
        self.set_pad_art(None)

    def set_pad_art(self, path, remember=True):
        """the GamePad's start-up screen of its own (tools/make_game_title.py, pad_art), remembered for the game"""
        self.pad_art = path
        if self.game and remember:
            self.keep_for_game('pad_art', path)
        self.set(padArtText=CUSTOM if path else NO_PAD_ART, hasPadArt=bool(path))

    @Slot()
    def chooseGameSound(self):
        sound = os.path.join(GAME_SOUNDS, f'{self.game.title_id:016x}.btsnd')
        if self.ask_sound(f'Choose a start-up sound for {self._s["gameName"]}', sound):
            self.set_game_sound(sound)

    @Slot()
    def removeGameSound(self):
        if self.game_sound:
            try:
                os.remove(self.game_sound)
            except OSError:
                pass  # forgotten either way: the build goes back to the sound for every game
        self.set_game_sound(None)

    def set_game_sound(self, path, remember=True):
        """the game's own start-up sound, a .btsnd made from the player's WAV (tools/make_boot_sound.py), remembered for the game"""
        self.game_sound = path
        if self.game and remember:
            self.keep_for_game('boot_sound', path)
        self.set(gameSoundText=CUSTOM if path else NO_GAME_SOUND, hasGameSound=bool(path))

    @Slot()
    def bringSave(self):
        """a 3DS save to pack into the game's build, which the game takes in on the console (saves.py)"""
        chosen = QFileDialog.getExistingDirectory(None, f"Choose the folder with your 3DS save of {self._s['gameName']}",
                                                  self.st.get('save_folder', ''))
        if not chosen:
            return
        self.st['save_folder'] = os.path.dirname(chosen)
        save_settings(self.st)
        try:
            saves.checked(chosen)
        except (saves.SaveError, OSError) as e:
            self.tell("That folder can't be used", str(e), 'error')
            return
        self.set_save(chosen)

    @Slot()
    def removeSave(self):
        self.set_save(None)

    def set_save(self, path, remember=True):
        """the folder of the save to pack into the build, remembered for the game"""
        self.save_in = path
        if self.game and remember:
            self.keep_for_game('save_in', path)
        editing = bool(path and self.game and os.path.normcase(os.path.abspath(path)) == os.path.normcase(self.save_copy()))
        self.set(saveText=(os.path.basename(os.path.normpath(self.st.get('save_original', {}).get(f'{self.game.title_id:016x}', path)))
                           if editing else os.path.basename(os.path.normpath(path))) if path else NO_SAVE,
                 hasSave=bool(path), saveEditing=editing)
        self.refresh_save_editor()

    # ---- the save editor (saveedit.py): changes go to the builder's own copy of the save, backed up before each one
    def save_copy(self):
        return os.path.join(os.path.dirname(settings_file()), 'saves', f'{self.game.title_id:016x}', 'current') if self.game else ''

    def refresh_save_editor(self, name=None, page=0):
        if not self._s.get('saveEditing'):
            self.set(saveFiles=[], saveFile='', saveHex='', savePage=0, savePages=0, saveBackups=[], saveValue='', saveSize=0)
            return
        folder = self.save_copy()
        try:
            files = [dict(name=n.replace(os.sep, '/'), size=s) for n, s in sorted(saves.files_in(folder))]
        except (OSError, saves.SaveError):
            files = []
        names = [f['name'] for f in files]
        name = name if name in names else self._s.get('saveFile') if self._s.get('saveFile') in names else names[0] if names else ''
        data = saveedit.read(folder, name) if name else b''
        page = max(0, min(page, saveedit.pages(data) - 1))
        self.set(saveFiles=files, saveFile=name, saveHex=saveedit.hex_page(data, page), savePage=page, savePages=saveedit.pages(data),
                 saveBackups=saveedit.backups(folder), saveSize=len(data))

    @Slot()
    def editSave(self):
        """the save brought for this game, copied into the builder's folder to be changed; the player's own folder is never written"""
        if not self.game or not self.save_in:
            self.tell('Choose a save first', 'Choose the 3DS save to bring along (a Checkpoint or JKSM folder), then edit it here.')
            return
        try:
            copy = saveedit.working_copy(self.save_in, os.path.dirname(self.save_copy()))
        except (saveedit.EditError, saves.SaveError, OSError) as e:
            self.tell("That save can't be edited", str(e), 'error')
            return
        tid = f'{self.game.title_id:016x}'
        if os.path.normcase(os.path.abspath(self.save_in)) != os.path.normcase(os.path.abspath(copy)):
            self.st.setdefault('save_original', {})[tid] = self.save_in
        self.set_save(copy)

    @Slot()
    def useOriginalSave(self):
        """the save as the player brought it again, in place of the edited copy (which stays, with its backups)"""
        original = self.st.get('save_original', {}).get(f'{self.game.title_id:016x}') if self.game else None
        self.set_save(original if original and os.path.isdir(original) else None)

    @Slot(str)
    def selectSaveFile(self, name):
        self.refresh_save_editor(name)

    @Slot(int)
    def saveGoPage(self, page):
        self.refresh_save_editor(self._s['saveFile'], page)

    def save_data(self):
        return saveedit.read(self.save_copy(), self._s['saveFile']) if self._s['saveFile'] else b''

    @Slot(str, int)
    def readSaveValue(self, offset, bits):
        try:
            data = self.save_data()
            off = saveedit.parse_offset(offset, len(data))
            value = saveedit.value_at(data, off, bits)
        except (saveedit.EditError, OSError) as e:
            self.set(saveValue='')
            self.tell("That value can't be read", str(e), 'warn')
            return
        self.set(saveValue=str(value))
        self.refresh_save_editor(self._s['saveFile'], off // saveedit.PAGE)

    @Slot(str, int, str)
    def writeSaveValue(self, offset, bits, value):
        try:
            data = self.save_data()
            off = saveedit.parse_offset(offset, len(data))
            saveedit.write(self.save_copy(), self._s['saveFile'], saveedit.with_value(data, off, bits, value))
        except (saveedit.EditError, OSError) as e:
            self.tell("That value can't be written", str(e), 'warn')
            return
        self.readSaveValue(offset, bits)

    @Slot(str)
    def findInSave(self, text):
        try:
            data = self.save_data()
        except OSError:
            return
        start = self._s.get('saveFoundAt', -1) + 1
        hit = saveedit.find(data, text, start)
        if hit < 0:
            self.set(saveFound='Not found', saveFoundAt=-1)
            return
        self.set(saveFound=f'0x{hit:X}', saveFoundAt=hit)
        self.refresh_save_editor(self._s['saveFile'], hit // saveedit.PAGE)

    @Slot(str)
    def replaceSaveFile(self, name):
        path = QFileDialog.getOpenFileName(None, f'Choose the file to put in place of {name}', self.st.get('save_folder', ''), 'All files (*.*)')[0]
        if not path:
            return
        try:
            with open(path, 'rb') as f:
                data = f.read(saves.ROOM + 1)
            if len(data) > saves.ROOM:
                raise saveedit.EditError('That file is bigger than any 3DS save.')
            saveedit.write(self.save_copy(), name, data)
        except (saveedit.EditError, OSError) as e:
            self.tell("That file can't be used", str(e), 'error')
            return
        self.refresh_save_editor(name)

    @Slot(str)
    def exportSaveFile(self, name):
        path = QFileDialog.getSaveFileName(None, f'Save {name} as', os.path.join(self.st.get('save_folder', ''), os.path.basename(name)))[0]
        if path:
            try:
                shutil.copyfile(saveedit.inside(self.save_copy(), name), path)
            except (saveedit.EditError, OSError) as e:
                self.tell("The file couldn't be saved", str(e), 'error')

    @Slot()
    def exportSave(self):
        """the edited save, as a dated folder Checkpoint takes back on the 3DS (in its saves/<game> folder)"""
        to = QFileDialog.getExistingDirectory(None, 'Choose where to put the save for your 3DS', self.st.get('save_folder', ''))
        if not to:
            return
        out = os.path.join(to, time.strftime('%Y%m%d-%H%M%S') + ' 3Dii U')
        try:
            shutil.copytree(self.save_copy(), out)
        except OSError as e:
            self.tell("The save couldn't be exported", str(e), 'error')
            return
        self.tell('Save exported', f'It is in {out}. Put that folder in Checkpoint\'s folder for the game on your 3DS\'s SD card '
                                   '(3ds/Checkpoint/saves/<the game>), then restore it there.')

    @Slot(str)
    def restoreSaveBackup(self, name):
        try:
            saveedit.restore(self.save_copy(), name)
        except (saveedit.EditError, OSError) as e:
            self.tell("That backup can't be restored", str(e), 'error')
            return
        self.refresh_save_editor(self._s['saveFile'])

    def fetch_cover(self, game, name):
        """on a thread of its own: the game's banner from SteamGridDB where the player gave a key, its cover from GameTDB otherwise
        and for what SteamGridDB lacks (covers.py), handed to the window's thread when they're here"""
        folder, title_id, key = covers_folder(), f'{game.title_id:016x}', self.st.get('sgdb_key')
        found = {}
        try:
            # a game SteamGridDB doesn't know by this region's name is looked for by the others' (GameTDB's list): Luigi's Mansion 2 is Dark Moon
            also = lambda: covers.other_names(game.product, folder)  # noqa: E731
            found = (covers.steamgriddb(name, key, folder, title_id, also=also) if key and key != self.refused_key else None) or {}
        except covers.BadKey:
            self.refused_key = key  # not asked with again until it's changed, and said once
            self.keyRefused.emit()
        banner = found.get('banner') or covers.cover(game.product, folder)
        if banner:
            self.coverReady.emit(title_id, banner, '')

    def cover_ready(self, title_id, path, icon):
        # fetched art where the game has none; an icon the player picked stays
        if self.game and f'{self.game.title_id:016x}' == title_id and not self.art and not self._s['building']:
            self.set_art(path or None, self.icon_art)
        self.refresh_library()

    def stored_icon(self, game):
        key = f'{game.title_id:016x}'
        icon = self.st.get('icon_art', {}).get(key)
        # Keep explicit choices, including ones inside the cache. Old cache files remain on disk and in settings.
        if icon and self.st.get('icon_picked', {}).get(key) != icon and fetched_icon(icon, game):
            return None
        return icon

    def key_refused(self):
        self.tell("SteamGridDB didn't take the key", 'Check it on the Help page, under Art and sound: it is the long code on steamgriddb.com under '
                  'Preferences, API. Until then the art comes from GameTDB.', 'warn')

    def set_art(self, path, icon=None, remember=True, removed=False):
        """Remember start-up art and an optional complete menu icon. Without an override, preview the shared SMDH composition.
        removed: the player took the art away, remembered as '' so none is fetched again"""
        self.art, self.icon_art = path, icon
        if self.game and remember:
            title, arts, icons = f'{self.game.title_id:016x}', self.st.setdefault('art', {}), self.st.setdefault('icon_art', {})
            if path or removed:
                arts[title] = path or ''
            else:
                arts.pop(title, None)  # none chosen yet: the next time the game opens, its art is looked for again
            if icon:
                icons[title] = icon
            else:
                icons.pop(title, None)
            if self.st.get('icon_picked', {}).get(title) != icon:
                self.st.get('icon_picked', {}).pop(title, None)
            save_settings(self.st)
        url = lambda p: QUrl.fromLocalFile(p).toString() if p else ''  # noqa: E731
        default_icon = self.vc_icon(self.game) if self.game and self.game.icon and not icon else ''
        own = bool(self.game) and (picked(path) or bool(icon) or self.st.get('art', {}).get(f'{self.game.title_id:016x}') == '')  # findArt undoes it
        self.set(artText=source(path) if path else NO_ART, hasArt=bool(path or icon), artUrl=url(path), artOwn=own,
                 iconText=CUSTOM if icon else NO_ICON_ART, hasIconArt=bool(icon), iconArtUrl=url(icon) or default_icon,
                 tileUrl=url(icon) or default_icon or url(path))
        if remember:
            self.refresh_library()

    def vc_icon(self, game):
        """The Wii U Menu icon a build gives the game by default (its own icon in the Virtual Console frame), as a picture for the window.
        Drawing it takes most of a second in Python, so it's kept: in memory, and as a PNG in the covers folder. One not drawn yet is drawn on
        a worker, and the game's plain icon shows meanwhile; a check run unseen draws it at once, to look at it."""
        key = f'{game.title_id:016x}'
        digest = hashlib.sha1(repr(game.icon).encode()).hexdigest()[:12]
        if (key, digest) in self.vc_cache:
            return self.vc_cache[key, digest]
        path = os.path.join(covers_folder(), f'vc_{key}_{digest}.png')
        if os.path.isfile(path):
            with open(path, 'rb') as f:
                url = 'data:image/png;base64,' + base64.b64encode(f.read()).decode()
            self.vc_cache[key, digest] = url
            return url

        def draw():
            rows = pipeline.tool('make_game_title').vc_icon_pixels(game.icon)
            url = icon_url(rows)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + '.part', 'wb') as f:
                    f.write(base64.b64decode(url.split(',', 1)[1]))
                os.replace(path + '.part', path)
            except OSError:
                pass  # drawn again next time
            self.vc_cache[key, digest] = url
            return url
        if QGuiApplication.platformName() == 'offscreen':
            return draw()
        if (key, digest) not in self.vc_drawing:
            self.vc_drawing.add((key, digest))
            threading.Thread(target=lambda: self.updateEvent.emit('vcicon', (key, draw())), daemon=True).start()
        return icon_url(game.icon)  # its own icon until the framed one is drawn

    def vc_icon_ready(self, value):
        key, url = value
        if self.game and f'{self.game.title_id:016x}' == key and not self.icon_art:
            self.set(iconArtUrl=url, tileUrl=url)

    @Slot()
    def setArtKey(self):
        key, ok = QInputDialog.getText(None, 'SteamGridDB', 'Paste your SteamGridDB API key (on steamgriddb.com, under Preferences > API).\n'
                                       'It is only saved on this PC. Leave it empty to stop using SteamGridDB.')
        if not ok:
            return
        self.st['sgdb_key'] = key.strip()
        save_settings(self.st)
        self.set(artKeySet=bool(self.st['sgdb_key']))
        removed = self.game and self.st.get('art', {}).get(f'{self.game.title_id:016x}') == ''  # on purpose: it stays removed
        if self.game and self.st['sgdb_key'] and not self._s['building'] and not removed and (not self.art or source(self.art) == FROM_TDB):
            # the open game's fetched art, again from the new place; a picture the player chose stays
            self.set_art(None, self.icon_art, remember=False)
            threading.Thread(target=self.fetch_cover, args=(self.game, self._s['gameName']), daemon=True).start()

    def ask_sound(self, title, to):
        """a sound the player picks, made into a start-up sound at to (tools/make_boot_sound.py); False if none, or after saying why not"""
        path = QFileDialog.getOpenFileName(None, title, self.st.get('sound_folder', ''), 'Sounds (*.wav *.btsnd);;All files (*.*)')[0]
        if not path:
            return False
        self.st['sound_folder'] = os.path.dirname(path)
        save_settings(self.st)
        try:
            data = pipeline.tool('make_boot_sound').boot_sound(path)
            os.makedirs(os.path.dirname(to), exist_ok=True)
            with open(to, 'wb') as f:
                f.write(data)
        except (OSError, ValueError, EOFError, ImportError) as e:
            self.tell("That sound can't be used", f'{e}. Choose a WAV file: most sound programs can save one.', 'error')
            return False
        return True

    @Slot()
    def chooseSound(self):
        if self.ask_sound('Choose a start-up sound for all games', BOOT_SOUND):
            self.set(soundSet=True)

    @Slot()
    def removeSound(self):
        try:
            if os.path.isfile(BOOT_SOUND):
                os.remove(BOOT_SOUND)
        except OSError as e:
            self.tell("The sound couldn't be removed", str(e), 'error')
        self.set(soundSet=os.path.isfile(BOOT_SOUND))

    @Slot(str)
    def setWiiuAddress(self, address):
        """the console's address on the network, for sending games to it (wiiu_ftp.py)"""
        address = address.strip()
        if address and not all(c.isalnum() or c in '.-:' for c in address):
            self.set(wiiuState=self.translate("That isn't an address: it looks like 192.168.1.23."))
            return
        self.st['wiiu_address'] = address
        save_settings(self.st)
        self.set(wiiuAddress=address, wiiuState='')
        self.refresh_files()

    @Slot()
    def testWiiu(self):
        address = self.st.get('wiiu_address', '')
        if not address:
            self.set(wiiuState=self.translate("Fill in the Wii U's address first."))
            return
        self.set(wiiuState=self.translate('Asking the Wii U...'))

        def work():
            try:
                said = wiiu_ftp.check(address)
            except wiiu_ftp.SendError as e:
                said = str(e)
            self.updateEvent.emit('wiiu', said)
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def findWiiu(self):
        """Discover FTPiiU without blocking the Builder window."""
        self.set(wiiuState=self.translate('Looking for a Wii U on this network...'))

        def work():
            try:
                address = wiiu_ftp.discover(self.st.get('wiiu_address', ''))
            except (OSError, ValueError) as error:
                self.updateEvent.emit('wiiu-found', ('', str(error)))
            else:
                self.updateEvent.emit('wiiu-found', (address, ''))
        threading.Thread(target=work, daemon=True).start()

    @Slot()
    def findCoverChoices(self):
        """start-up art to choose from (covers.banner_choices), looked for off the window's thread"""
        if not self.game:
            return
        game, name, key, folder = self.game, self._s['gameName'], self.st.get('sgdb_key'), covers_folder()
        title = f'{game.title_id:016x}'
        self.set(coverState='looking', coverChoices=[])

        def work():
            try:
                found = covers.banner_choices(name, key, folder, title, game.product or '', also=lambda: covers.other_names(game.product, folder))
            except Exception as e:  # BadKey, or no connection: said in the window
                found = e
            self.updateEvent.emit('covers', (title, found))
        threading.Thread(target=work, daemon=True).start()

    @Slot(str)
    def pickCover(self, path):
        """one of the choices as the game's start-up art, kept for it; its icon stays as it is"""
        if self.game and os.path.isfile(path):
            self.set_art(path, self.icon_art)

    @Slot()
    def useGameJingle(self):
        """the game's own HOME Menu jingle, out of its banner (jingle.py), as this game's start-up sound"""
        if not self.game:
            return
        sound = os.path.join(GAME_SOUNDS, f'{self.game.title_id:016x}.btsnd')
        try:
            data = jingle.boot_sound(self.game.path, self.st['keys'], pipeline.tool('make_boot_sound').btsnd)
            os.makedirs(os.path.dirname(sound), exist_ok=True)
            with open(sound, 'wb') as f:
                f.write(data)
        except (jingle.JingleError, dumps.DumpError, OSError, ValueError, struct.error) as e:
            self.tell("The game's jingle can't be used", str(e), 'error')
            return
        self.set_game_sound(sound)
        self.previewSound('game')

    @Slot(str)
    def previewSound(self, which):
        """plays this game's start-up sound, or the one for every game, through the PC's speakers"""
        path = self.game_sound if which == 'game' else BOOT_SOUND
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, 'rb') as f:
                wav = jingle.btsnd_to_wav(f.read())
            out = os.path.join(tempfile.gettempdir(), '3diiu_preview.wav')
            with open(out, 'wb') as f:
                f.write(wav)
        except (OSError, jingle.JingleError, struct.error) as e:
            self.tell("That sound can't be played", str(e), 'error')
            return
        if WIN:
            import winsound
            winsound.PlaySound(out, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        else:
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    @Slot(str)
    def removeExtra(self, kind):
        self.set_extra(kind, None)

    def set_extra(self, kind, d, what=''):
        if kind == 'mod':  # every mod off the list, or (a path) just this one on it
            self.mod_list = [dict(path=d, on=True, what=what)] if d else []
            self.mods_changed()
            return
        setattr(self, kind, d)
        if self.game and not self.restoring:  # remembered for the game: it opens with them next time
            kept = self.st.setdefault('extras', {}).setdefault(f'{self.game.title_id:016x}', {})
            path = d.path if d else None
            if path:
                kept[kind] = path
            else:
                kept.pop(kind, None)
                if not kept:
                    del self.st['extras'][f'{self.game.title_id:016x}']
            save_settings(self.st)
        text = f'{describe(d)}  ·  {os.path.basename(d.path)}' if d else 'None'  # the window cuts it to fit
        if kind == 'update':
            self.set(updateText=text, hasUpdate=d is not None)
            if self.game:
                self.refresh_note()
        else:
            self.set(dlcText=text, hasDlc=d is not None)
        self.refresh_files()

    @Slot()
    def chooseKeys(self):
        p = QFileDialog.getExistingDirectory(None, 'Choose the folder with your boot9.bin', self.st['keys'])
        if p:
            if not decrypt.have_keys(p):
                self.tell('No keys there', 'There\'s no boot9.bin in that folder.', 'warn')
            self.st['keys'] = p
            decrypt.use_keys(p)
            # the system files, chosen before the keys that open them, or beside boot9.bin in one folder of the 3DS's files
            for folder in (self.st.get('system'), p):
                if folder and not dumps.have_system_archives(pipeline.ARCHIVES) and dumps.nand_titles(folder):
                    self.import_system(folder)
            self.refresh_files()

    @Slot()
    def chooseSystem(self):
        p = QFileDialog.getExistingDirectory(None, 'Choose the folder with 0004009b and 000400db, or Azahar\'s user folder', self.st.get('system', ''))
        if p:
            got = self.import_system(p, report_busy=True)
            if got is not None and not got:
                if not self.system_locked:
                    self.tell('No 3DS system files there', HELP['system'][1], 'warn')
                elif decrypt.have_keys(self.st['keys']):
                    self.tell('Those files didn\'t open', f'That is the right folder, but its files couldn\'t be decrypted with the boot9.bin in '
                              f'{self.st["keys"]}. They open with the keys of the same 3DS they were copied from.', 'warn')
                else:
                    self.tell('Those files need your boot9.bin', 'That is the right folder, but a 3DS keeps these files encrypted, and they '
                              'open with boot9.bin from your own 3DS.\n\nPut boot9.bin in this folder and choose it again, or press "Folder" '
                              'next to 3DS keys and choose the folder boot9.bin is in.', 'warn')
            self.refresh_files()

    @Slot(str)
    def explain(self, what):
        self.tell(*HELP[what])

    def import_system(self, folder, report_busy=False):
        """the system archives from a folder into the ones every build takes (pipeline.ARCHIVES), once: they stay for the next games. A
        boot9.bin there, or beside the 0004009b folder chosen, is taken for the keys when the builder has none: a tester kept all of the
        3DS's files in one folder and chose it for the system files only"""
        self.system_locked = False
        try:
            with pipeline.workspace_lock(pipeline.WORK):
                return self.import_system_locked(folder)
        except (OSError, ValueError) as e:
            if report_busy:
                self.tell('3DS system files could not be imported', str(e), 'warn')
            return None

    def import_system_locked(self, folder):
        if not decrypt.have_keys(self.st['keys']):
            for keys in (folder, os.path.dirname(os.path.normpath(folder))):
                if decrypt.have_keys(keys):
                    self.st['keys'] = keys
                    decrypt.use_keys(keys)
                    save_settings(self.st)
                    break
        tmp = tempfile.mkdtemp(prefix='3diiu_sys_')  # for contents that need decrypting first
        try:
            got = dumps.import_system_archives(folder, pipeline.ARCHIVES, tmp)
        except decrypt.DecryptError:
            got, self.system_locked = [], True
        except (OSError, dumps.DumpError):
            got = []
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if got or self.system_locked:  # a locked folder is kept: it's read again once the keys are chosen
            self.st['system'] = folder
            save_settings(self.st)
        return got

    def find_system(self, everywhere):
        """the system files from an emulator's folder on this PC, if the builder has none yet"""
        _, detected, keys = emulator_paths()
        changed = False
        if not otp_ok(self.st.get('otp', '')) and (otp := cemu_otp()):
            self.st['otp'] = otp
            changed = True
        if not decrypt.have_keys(self.st['keys']) and keys:
            self.st['keys'] = keys[0]
            decrypt.use_keys(keys[0])
            changed = True
        if changed:
            save_settings(self.st)
        configured = self.st.get('system')
        if configured:
            candidates = [configured]
        else:
            keys_root = Path(self.st['keys'])
            archive_folders = (keys_root, keys_root / '3DS System Files', keys_root / 'system_archives')
            candidates = [str(p) for p in archive_folders if dumps.have_system_archives(p)]
            candidates.extend(emulator_folders(True) if everywhere else detected)
        for folder in [] if dumps.have_system_archives(pipeline.ARCHIVES) else candidates:
            if self.import_system(folder) and dumps.have_system_archives(pipeline.ARCHIVES):
                break
        self.refresh_files()

    def came_back(self, state):
        """Back in this window, from Azahar's File > Set Up System Files say: what that left is taken without being pointed at, as the help
        says it is. Only the emulators' own folders are looked in, which costs nothing."""
        if state == Qt.ApplicationState.ApplicationActive and not self._s['building']:
            self.find_system(False)

    @Slot()
    def chooseOtp(self):
        p = QFileDialog.getOpenFileName(None, 'Choose your Wii U\'s otp.bin', os.path.dirname(self.st.get('otp', '')), 'otp.bin (otp.bin);;All files (*.*)')[0]
        if p:
            self.st['otp'] = p
            self.refresh_files()

    @Slot()
    def chooseShaderReport(self):
        if not self.game or self._s['building']:
            return
        title = f'{self.game.title_id:016x}'
        card = self.st.get('card', '')
        start = os.path.join(card, '3DS2U', 'shader-reports') if card else ''
        selected = QFileDialog.getExistingDirectory(None, f'Choose shader report folder {title}', self.shaderReport or start)
        if not selected:
            return
        folder = os.path.normpath(selected)
        if os.path.basename(folder).lower() != title:
            self.tell('Choose the matching shader report', f'Select the shader-report folder named {title}.', 'warn')
            return
        self._shader_reports[self.game.title_id] = folder
        self.set(shaderReport=folder)

    @Slot()
    def clearShaderReport(self):
        if self.game and not self._s['building']:
            self._shader_reports.pop(self.game.title_id, None)
            self.set(shaderReport='')

    @Slot(str)
    def setLauncherShaderStorage(self, value):
        if value in pipeline.launcher_shaders.DEVICES:
            self.st['launcher_shader_storage'] = value
            save_settings(self.st)
            self.set(launcherShaderStorage=value)

    @Slot(str)
    def setOutputFormat(self, value):
        if self._s['building'] or value not in ('wup','wup-update','homebrew','launcher-module','launcher-both'): return
        if self.homeMenu:
            if value != 'wup-update':
                self.set(outputFormat=value)
            return
        if self.game:
            self._library_formats[self.game.path] = value
            self.st['library_formats'] = dict(self._library_formats)
            self.refresh_library()
            save_settings(self.st)
            self.set(outputFormat=value)
            return
        self.st['output_format'] = value
        self.set(outputFormat=value)
        save_settings(self.st)

    @Slot(str)
    def setLibraryOutputFormat(self, value):
        """Apply a game's saved format to the build form without changing the global default."""
        if self._s['building']:
            return
        if value == 'wup-update-sd':
            self.set(outputFormat='wup-update', wupUpdateParts='binary-sd')
        elif value in ('wup', 'wup-update', 'homebrew', 'launcher-module', 'launcher-both'):
            self.set(outputFormat=value, wupUpdateParts=self.st.get('wup_update_parts', 'both'))

    @Slot(bool)
    def setSaveStates(self, value):
        if self._s['building']: return
        self.st['save_states'] = value
        self.set(saveStates=value)
        save_settings(self.st)

    @Slot(bool)
    def setCompileShaderMisses(self, value):
        if self._s['building']: return
        self.st['compile_shader_misses'] = value
        self.set(compileShaderMisses=value)
        save_settings(self.st)

    @Slot(str)
    def setWupUpdateParts(self, value):
        if self._s['building'] or value not in pipeline.wup_update.PARTS: return
        self.st['wup_update_parts'] = value
        self.set(wupUpdateParts=value)
        save_settings(self.st)

    @Slot(int)
    def setWupBaseVersion(self, value):
        if self._s['building'] or not 0 <= value <= pipeline.wup_update.MAX_UPDATE_VERSION: return
        self.set(wupBaseVersion=value)

    @Slot(int)
    def setWupUpdateVersion(self, value):
        if self._s['building'] or not 1 <= value <= pipeline.wup_update.MAX_UPDATE_VERSION: return
        self.st['wup_update_version'] = value
        self.set(wupUpdateVersion=value)
        save_settings(self.st)

    @Slot()
    def chooseWupBase(self):
        if self._s['building']: return
        path = QFileDialog.getOpenFileName(None, 'Choose the .base.json from the installed full WUP',
                       os.path.dirname(self.st.get('wup_base_manifest','')), 'WUP base manifests (*.base.json);;JSON files (*.json)')[0]
        if path:
            self.st['wup_base_manifest'] = path
            self.set(wupBaseText=path, hasWupBase=True)
            save_settings(self.st)
        return path

    @Slot()
    def clearWupBase(self):
        if self._s['building']: return
        self.st.pop('wup_base_manifest',None)
        self.set(wupBaseText='Choose the .base.json from the installed full WUP',hasWupBase=False)
        save_settings(self.st)

    @Slot(str)
    def setHomebrewParts(self, value):
        if self._s['building'] or value not in ('full','binary','shaders','both'): return
        self.st['homebrew_parts'] = value
        self.set(homebrewParts=value)
        save_settings(self.st)

    @Slot()
    def homebrewGuide(self):
        path = os.path.join(HERE, 'HOMEBREW_GUIDE.txt')
        if WIN: os.startfile(path)
        else: subprocess.Popen(['xdg-open', path])

    @Slot(str)
    def setTarget(self, t):
        if t not in ('card', 'folder', 'wiiu'):
            return
        self.st['target'] = t
        save_settings(self.st)
        self.set(target=t)
        self.refresh_files()

    @Slot(result=bool)
    def chooseFolder(self):
        p = QFileDialog.getExistingDirectory(None, 'Choose where to save the game', self.st.get('folder', ''))
        if p:
            self.st['folder'] = p
            self.setTarget('folder')
        return bool(p)

    # ---- where games are built (pipeline.BUILD): gigabytes of build files, on a drive the player chooses
    def build_folder(self):
        return os.environ.get('THREEDII_BUILD') or pipeline.BUILD

    def refresh_build(self):
        folder = self.build_folder()
        try:
            free = f'{shutil.disk_usage(folder).free / 2 ** 30:.0f} GB free'
        except OSError:
            free = 'not there yet'
        self.set(buildText=f'{short(folder, 60)}  ·  {free}', buildCustom=bool(self.st.get('build_folder')))

    @Slot(bool)
    def setParallelBuilds(self, enabled):
        if self.busy():
            return
        self.st['parallel_builds'] = enabled
        save_settings(self.st)
        self.set(parallelBuilds=enabled)

    @Slot()
    def chooseBuild(self):
        p = QFileDialog.getExistingDirectory(None, 'Choose a folder for building games', self.build_folder())
        if p:
            self.set_build(os.path.normpath(p))

    @Slot()
    def defaultBuild(self):
        self.set_build('')

    def set_build(self, chosen):
        """Builds go to the chosen folder from the next one on ('' for the usual one). The old folder's build files are only a cache, so
        deleting them is offered: the point was room on that drive."""
        if self.busy():
            return
        old, new = self.build_folder(), chosen or os.environ.get('THREEDII_WORK') or pipeline.WORK
        try:
            os.makedirs(new, exist_ok=True)
            probe = os.path.join(new, '.3diiu_check')
            open(probe, 'wb').close()
            os.remove(probe)
        except OSError as e:
            self.tell('That folder can\'t be used', f'The builder can\'t write there: {e.strerror or e}', 'warn')
            return
        self.st['build_folder'] = chosen
        save_settings(self.st)
        os.environ['THREEDII_BUILD'] = new
        self.refresh_build()
        if os.path.normcase(os.path.abspath(old)) != os.path.normcase(os.path.abspath(new)):
            stale = [os.path.join(old, n) for n in pipeline.BUILD_FILES if os.path.isdir(os.path.join(old, n))]
            size = sum(os.path.getsize(os.path.join(d, f)) for s in stale for d, _, fs in os.walk(s) for f in fs)
            if size >> 20:
                self.run_flow(self.drop_build_files(stale, size))

    def drop_build_files(self, folders, size):
        if (yield dict(title='Delete the old build files?', message=f'{size / 2 ** 30:.1f} GB in {os.path.dirname(folders[0])}. The builder makes '
                       'them again as it needs them.', yes='Delete', no='Keep', tone='ask')):
            try:
                with pipeline.workspace_lock(os.path.dirname(folders[0])):
                    for f in folders:
                        folder, _ = pipeline._checked(f, directory=True)
                        shutil.rmtree(folder, ignore_errors=True)
            except (OSError, ValueError) as e:
                self.tell('Build files could not be deleted', str(e), 'warn')

    @Slot(str)
    def pickCard(self, path):
        self.st['card'] = path
        self.setTarget('card')
        self.refresh_cards()

    @Slot()
    def refreshCards(self):
        self.refresh_cards()
        self.refresh_files()

    def refresh_cards(self):
        cards = sd_cards()
        if self.st.get('card') not in [path for path, _ in cards]:
            # chosen without asking only where it can't be some other disk: removable, or set up for a Wii U, never a USB hard drive
            self.st['card'] = next((path for path, removable in cards if removable or wiiu_card(path)), '')
        self.set(cards=[dict(path=path, label=f'{path}    {"set up for a Wii U" if wiiu_card(path) else "removable drive" if removable else "card reader"}',
                             wiiu=wiiu_card(path), chosen=path == self.st.get('card'))
                        for path, removable in cards])

    @Slot()
    def configureOnline(self):
        if self._s['target'] == 'folder':
            destination = self.st.get('folder')
        else:
            self.refresh_cards()
            destination = self.st.get('card')
        if not destination:
            self.tell('Online Play', 'Choose a Wii U SD card or an output folder on the Build page.')
            return
        try:
            address, ok = QInputDialog.getText(None, 'Online Play',
                f'Room address for {destination}. Use the public room address or your LAN room address. '
                'Leave it blank to turn room networking off.', text=multiplayer.current_room(destination))
            if not ok:
                return
            enabled = multiplayer.configure_room(destination)
        except (OSError, ValueError) as e:
            self.tell('Online settings could not be saved', str(e), 'error')
            return
        self.tell('Online settings saved', 'Restart your game and use its Local Play room search. Everyone must join the same relay.'
                  if enabled else 'Room networking will be off the next time a game starts.')

    def refresh_files(self):
        keys, otp = self.st['keys'], self.st.get('otp', '')
        needed = any(d and d.encrypted() for d in (self.game, self.update, self.dlc))
        card, folder = self.st.get('card', ''), self.st.get('folder', '')
        if self._s['target'] == 'card':
            dest = f'{card}   {"Wii U card" if os.path.isdir(os.path.join(card, "wiiu")) else "SD card"}' if card else 'No SD card found'
        elif self._s['target'] == 'wiiu':
            dest = f'Wii U at {self.st["wiiu_address"]}' if self.st.get('wiiu_address') else "Set the Wii U's address in Settings"
        else:
            dest = short(folder, 40) if folder else 'Choose a folder...'
        have = decrypt.have_keys(keys)
        system = dumps.have_system_archives(pipeline.ARCHIVES)
        source = short(self.st['system'], 26) if self.st.get('system') else ''
        # short, and what to choose while there's nothing: the row has its pills beside it
        self.set(sysOk=system, sysText=(source or 'Found') if system else 'Folder with 0004009b')
        self.set(keysOk=have, keysNeeded=needed and not have,
                 keysText=short(keys, 26) if have else 'Folder with boot9.bin' if needed else 'Only for encrypted dumps',
                 otpOk=otp_ok(otp), otpText=short(otp, 26) if otp_ok(otp) else 'Not found yet', destText=self.translate(dest))

    # ---- updates (updater.py): every call that reaches the network or the disk runs on a worker, which reports through updateEvent
    @Slot()
    def windowShown(self):
        """The window's first frame, or run()'s timer when no frame comes: tells updater a downloaded version came up (or every update would
        be set aside after its first use), then, in a released app only, looks for a newer release a few seconds later"""
        if self.shown:
            return
        self.shown = True
        if self.st.pop('graphics_pending', None) is not None:  # the mode it was started in draws: kept
            save_settings(self.st)
        log('the window drew its first frame')
        watch_end()
        QTimer.singleShot(500, self.discover_emulator_library)
        try:  # create()'s connection to every frame: the first was the one wanted
            QObject.disconnect(self.frames)
        except Exception:  # started() must run whatever happens to the connection
            pass
        threading.Thread(target=updater.started, daemon=True).start()  # it waits on the launch record's lock
        if QGuiApplication.platformName() != 'offscreen':
            self.player.start()
        if FROZEN and updater.tag_key(self._s['releaseTag']):  # a development build checks only when asked
            self.auto_check.start()
            QTimer.singleShot(6000, self.refreshCompat)  # new playtests, without a new app

    def set_aside(self, failed):
        """whether a release newer than this app failed to start here: older failures it has moved past aren't worth a note"""
        mine = updater.tag_key(self._s['releaseTag'])
        return any(mine is None or updater.tag_key(t) > mine for t in failed)

    @Slot()
    def checkUpdate(self):
        self.check_update(True)

    def check_update(self, asked):
        """asked: the person pressed Check for updates, so a release that failed to start here before is offered again"""
        if self._s['updateState'] in ('downloading', 'unpacking', 'ready', 'restarting'):
            return  # the About line says what is under way
        if self.check_job and self.check_job.is_alive():
            if asked:  # the automatic check is under way: an asked one follows it, so its answer is shown
                self.ask_again = True
                self.set(updateState='checking', updateMessage='')
            return
        if asked:
            self.set(updateState='checking', updateMessage='')
        own = self._s['releaseTag']

        def job():
            release = updater.check(own, skip_failed=False) if asked else updater.check(own)
            self.updateEvent.emit('checked', (release, asked, updater.failed_tags(), updater.activated()))
        self.check_job = threading.Thread(target=job, daemon=True)
        self.check_job.start()

    @Slot()
    def startUpdate(self):
        """Update, or Try again: the whole update, which also clears a failed mark left on that release"""
        if self._s['updateState'] not in ('available', 'failed') or (self.update_job and self.update_job.is_alive()):
            return
        if not self.release:  # a version made ready before this start, whose restart failed: find its release again
            self.check_update(True)
            return
        release = self.release
        self.update_stop.clear()
        self.set(updateState='downloading', updateProgress=0, updateMessage='')

        def job():
            shown = [-1]

            def progress(done, size):
                percent = min(100, done * 100 // max(1, size))
                if percent != shown[0]:  # a signal per percent, not per piece
                    shown[0] = percent
                    self.updateEvent.emit('progress', percent)
            try:
                zip_path = updater.download(release, updater.home(), progress, self.update_stop.is_set)
                if zip_path is None:
                    self.updateEvent.emit('cancelled', None)
                    return
                self.updateEvent.emit('unpacking', None)
                updater.activate(updater.unpack(zip_path, updater.home()))
                self.updateEvent.emit('ready', updater.failed_tags())
            except updater.UpdateError as e:
                self.updateEvent.emit('failed', str(e))
            except Exception as e:  # anything else is said the same way, and the app carries on
                self.updateEvent.emit('failed', f'The update stopped: {e}')
        self.update_job = threading.Thread(target=job, daemon=True)
        self.update_job.start()

    @Slot()
    def cancelUpdate(self):
        self.update_stop.set()

    @Slot()
    def laterUpdate(self):
        self.set(updateState='')

    @Slot()
    def restartForUpdate(self):
        if self._s['updateState'] != 'ready':
            return
        if self.busy():
            self.tell('A build is running', 'Restart once the build has finished, or cancel it first.', 'warn')
            return
        self.set(updateState='restarting', updateMessage='Starting the new version...')  # no build starts meanwhile

        def job():
            exe = updater.current(updater.own_tag())
            self.updateEvent.emit('quit' if exe and updater.hand_over(exe, []) else 'restart failed', None)
        self.update_job = threading.Thread(target=job, daemon=True)
        self.update_job.start()

    @Slot(str, object)
    def update_event(self, what, value):
        """a worker's result, on the window's thread"""
        if what == 'compat':
            self.compat_fetched(value)
            return
        if what == 'vcicon':
            self.vc_icon_ready(value)
            return
        if what == 'wiiu':
            self.set(wiiuState=self.translate(value))
            return
        if what == 'wiiu-found':
            address, error = value
            if address:
                self.setWiiuAddress(address)
                if self._s['outputFormat'] in ('wup', 'wup-update'):
                    self.setTarget('wiiu')
                self.set(wiiuState=self.translate(f'Found Wii U at {address}.'))
            else:
                self.set(wiiuState=self.translate(error or 'No Wii U FTP server found. Check FTPiiU or enter its IP address.'))
            if self._bulk_discovery_pending:
                self._bulk_discovery_pending = False
                if address:
                    self.setTarget('wiiu')
                    QTimer.singleShot(0, self.massUpdateGames)
                else:
                    self.tell('No update source found', error or 'Insert the SD card or start FTPiiU, then try again.', 'warn')
            return
        if what == 'bulk-manifests':
            self.queue_manifest_updates(*value)
            return
        if what == 'single-manifest':
            self.finish_manifest_lookup(*value)
            return
        if what == 'covers':
            title, found = value
            if self.game and f'{self.game.title_id:016x}' == title:
                if isinstance(found, Exception):
                    self.set(coverState='badkey' if isinstance(found, covers.BadKey) else 'failed', coverChoices=[])
                else:
                    self.set(coverState='done', coverChoices=[dict(path=p, url=QUrl.fromLocalFile(p).toString(), source=source(p)) for p in found])
            return
        if what == 'checked':
            self.check_job = None  # its last act was to send this: a check asked for meanwhile can start, though the thread may not have ended
            release, asked, failed, ready = value
            self.set(updateSetAside=self.set_aside(failed))
            if self.ask_again and not asked:
                self.ask_again = False
                self.check_update(True)
                return
            if self._s['updateState'] in ('downloading', 'unpacking', 'ready', 'restarting'):
                return
            if release:
                self.release = release
                self.set(updateState='ready' if release.tag == ready else 'available', updateTitle=release.title,
                         updateNotes=release.notes[:400], updateMessage='')  # ready: downloaded already, and Later was pressed
            elif asked:
                self.set(updateState='none')
        elif what == 'progress':
            self.set(updateProgress=value)
        elif what == 'cancelled':
            self.set(updateState='available', updateProgress=0)
        elif what == 'unpacking':
            self.set(updateState='unpacking', updateProgress=100)
        elif what == 'ready':
            self.set(updateState='ready', updateSetAside=self.set_aside(value), updateMessage='')
        elif what == 'failed':
            self.set(updateState='failed', updateMessage=value)
        elif what == 'restart failed':
            self.set(updateState='failed', updateMessage='The new version didn\'t start, so this one keeps running.')
        elif what == 'quit':
            self.stop_for_close()  # a build left running would go on behind the new window
            QApplication.quit()

    # ---- building
    @Slot()
    def build(self):
        self.prepare_individual_build()

    def prepare_individual_build(self, enqueue=False):
        if self._s['bulkScanning']:
            return
        if self.game and not self.busy() and self._s['outputFormat'] in (
                'wup-update', 'launcher-shaders', 'launcher-module', 'launcher-both'):
            target = self._s['target']
            if target in ('card', 'wiiu'):
                self.lookup_manifest(target, enqueue)
                return
        self.submit_individual_build(enqueue)

    def submit_individual_build(self, enqueue):
        if enqueue:
            self.enqueue_with_manifest()
        else:
            self.build_with_manifest()

    def build_with_manifest(self):
        if job := self.build_job():
            self.launch_build(job)

    def lookup_manifest(self, target, enqueue):
        self.refresh_cards()
        destination = self.st.get('wiiu_address' if target == 'wiiu' else 'card', '')
        if not destination:
            self.tell('Choose an update destination',
                      'Enter the Wii U FTP address.' if target == 'wiiu' else 'Insert the SD card.', 'warn')
            return
        info = pipeline.profile_for(self.game) or pipeline.derived(self.game)
        try:
            expected = pipeline.native_output_id(int(info['title_id'], 16), self.game.title_id)
        except ValueError as error:
            self.tell('This WUP identity is unsupported', str(error), 'error')
            return
        selected = (self.game.path, self._s['outputFormat'], target, destination)
        cache = Path(self.build_folder()) / 'ftp-base-manifests'
        self.set(bulkScanning=True)

        def work():
            try:
                paths = self.destination_manifests(target, destination, cache)
                matches = self.manifests_by_title(paths).get(expected, [])
                self.updateEvent.emit('single-manifest', (selected, expected, matches, '', enqueue))
            except (OSError, wiiu_ftp.SendError) as error:
                self.updateEvent.emit('single-manifest', (selected, expected, [], str(error), enqueue))
        threading.Thread(target=work, daemon=True).start()

    def finish_manifest_lookup(self, selected, expected, matches, error, enqueue):
        self.set(bulkScanning=False)
        _, _, target, _ = selected
        destination = self.st.get('wiiu_address' if target == 'wiiu' else 'card', '')
        if self.busy() or not self.game or selected != (
                self.game.path, self._s['outputFormat'], self._s['target'], destination):
            return
        if error:
            self.tell('Could not read base manifests', error, 'error')
            return
        if len(matches) != 1:
            # A manual choice is only needed when the destination has no
            # matching manifest or has more than one installed build identity.
            if self.chooseWupBase():
                self.submit_individual_build(enqueue)
            return
        path, record = matches[0]
        self.match_bulk_extras(record['inputs'])
        if pipeline.installed_input_summary(self.game, self.update, self.dlc) != record['inputs']:
            self.tell('Some installed inputs are missing',
                      f'The original dump, update and DLC are required for {expected:016X}.', 'warn')
            return
        self.st['wup_base_manifest'] = path
        self.set(wupBaseText=path, hasWupBase=True)
        save_settings(self.st)
        self.submit_individual_build(enqueue)

    def build_job(self):
        if not self.game or self.busy() or self._s['updateState'] == 'restarting':
            return
        if self._s['outputFormat'] in ('wup-update', 'launcher-shaders', 'launcher-module', 'launcher-both'):
            manifest = self.st.get('wup_base_manifest', '')
            if not manifest or not os.path.isfile(manifest):
                self.tell('The installed base manifest is required',
                          'Choose the .base.json saved beside the exact full WUP installed on the Wii U.', 'warn')
                return
            info = pipeline.profile_for(self.game) or pipeline.derived(self.game)
            try:
                expected = pipeline.native_output_id(int(info['title_id'], 16), self.game.title_id)
                pipeline.wup_update.read_manifest(manifest, expected)
            except (OSError, ValueError) as error:
                self.tell('This is not the matching installed base',
                          f'Choose the .base.json from this exact full WUP. {error}', 'warn')
                return
        if self._s['outputFormat'] == 'wup':
            info = pipeline.profile_for(self.game) or pipeline.derived(self.game)
            try:
                pipeline.native_output_id(int(info['title_id'], 16), self.game.title_id)
            except ValueError as error:
                self.tell('This WUP identity is unsupported',
                          f'{error}. Choose Homebrew under Output format to build this game.', 'error')
                return
        if not self._s['rootOk']:
            self.tell('The build engine is missing', 'The engine folder next to 3DS2U.exe holds the recompiler and its toolchain. Copy the '
                                                     'whole 3DS2U folder again, engine folder included.', 'error')
            return
        if self._s['outputFormat'] in ('wup', 'wup-update') and not otp_ok(self.st.get('otp', '')):
            self.tell('otp.bin is missing', 'Choose your Wii U\'s otp.bin: it should be exactly 1024 bytes.', 'warn')
            return
        ftp = self.st.get('wiiu_address', '') if self._s['target'] == 'wiiu' else ''
        if self._s['target'] == 'wiiu' and self._s['outputFormat'] == 'homebrew':
            self.destWanted.emit()
            self.tell('Output destination', 'Choose a folder or SD card for this output.')
            return None
        if self._s['target'] == 'wiiu':
            if not ftp:
                self.destWanted.emit()
                self.tell('Where is the Wii U?', "Fill in your Wii U's address under Settings, or choose an SD card or a folder.", 'warn')
                return
            dest = os.path.join(self.build_folder(), 'to_wiiu')  # built here, then sent over the network
            os.makedirs(dest, exist_ok=True)
        else:
            dest = self.st.get('card', '') if self._s['target'] == 'card' else self.st.get('folder', '')
        if not dest or not os.path.isdir(dest):
            self.destWanted.emit()
            self.tell('Where should it go?', 'Choose an SD card or a folder for the game.', 'warn')
            return
        partial = self._s['outputFormat'].startswith('launcher-') or (self._s['outputFormat'] == 'homebrew' and self._s['homebrewParts'] != 'full')
        if not partial: self.find_system(True)
        if not partial and not dumps.have_system_archives(pipeline.ARCHIVES):
            self.tell('The 3DS system files are missing', HELP['system'][1], 'warn')
            return
        save_settings(self.st)
        argv = [sys.executable, '--pipeline'] if FROZEN else [sys.executable.replace('pythonw.exe', 'python.exe'), '-u', os.path.join(HERE, 'pipeline.py')]
        card = self._s['target'] == 'card'
        argv += ['--game', self.game.path, '--output-format', self._s['outputFormat'],
                 '--card' if self._s['target'] == 'card' else '--out', dest, '--keys', self.st['keys']]
        if self._s['saveStates'] and not self.homeMenu and self._s['outputFormat'] in ('wup', 'homebrew') and not partial:
            argv += ['--save-states']
        if ftp:
            argv += ['--shader-inventory-ftp', ftp]
        if self.shaderReport:
            argv += ['--runtime-shader-report', self.shaderReport]
        if self._s['outputFormat'] in ('wup', 'wup-update'): argv += ['--otp', self.st['otp']]
        if self._s['outputFormat'] == 'wup' or (self._s['outputFormat'] == 'homebrew' and not partial):
            argv += ['--sd-first-shaders', '--launcher-shader-storage', self._s['launcherShaderStorage']]
        if self._s['outputFormat'].startswith('launcher-'):
            argv += ['--wup-base-manifest', manifest]
            argv += ['--launcher-shader-storage', self._s['launcherShaderStorage']]
        if self._s['outputFormat'] == 'wup':
            argv += ['--wup-base-version', str(self._s['wupBaseVersion'])]
        elif self._s['outputFormat'] == 'wup-update':
            argv += ['--wup-update-parts', self._s['wupUpdateParts'],
                     '--wup-update-version', str(self._s['wupUpdateVersion'])]
            argv += ['--wup-base-manifest', manifest]
            if self._s['wupUpdateParts'] == 'binary-sd':
                argv += ['--launcher-shader-storage', self._s['launcherShaderStorage']]
        elif self._s['outputFormat'] == 'homebrew': argv += ['--homebrew-parts', self._s['homebrewParts']]
        if not self._s['compileShaderMisses'] and not (self._s['outputFormat'] == 'homebrew' and self._s['homebrewParts'] == 'shaders'):
            argv += ['--precompiled-shaders-only']
        system = self.st.get('system', '')
        if system:
            argv += ['--emulator', system]
        for kind in ('update', 'dlc'):
            if getattr(self, kind):
                argv += [f'--{kind}', getattr(self, kind).path]
        for m in self.mod_list:  # in the list's order: each goes on over the ones before it
            if m['on']:
                argv += ['--mod', m['path']]
        argv += ['--art-style', self._s['artStyle']]
        if self.art:
            argv += ['--art', self.art, '--tdb', covers_folder()]
        if self.icon_art:
            argv += ['--icon-art', self.icon_art]
        bezel = self.bezel or (self.make_art_bezel() if self._s['autoBezel'] and getattr(self.game, 'title_id', None) is not None else None)
        if bezel:
            argv += ['--pad-bezel', bezel]
        if self.pad_art:
            argv += ['--pad-art', self.pad_art]
        if self.game_sound:
            argv += ['--boot-sound', self.game_sound]
        if self.save_in and not self._s['outputFormat'].startswith('launcher-'):
            argv += ['--save', self.save_in]
        if self._s['gameMenu'] and self._s['menuStyle'] == 'classic':
            argv += ['--menu-style', 'classic']
        if self._s['gameMenu'] and self._s['menuStyle'] == 'vc':  # the folder chosen, or the one made before, or one found
            if self.st.get('vc_menu_folder'):
                argv += ['--vc-menu', self.st['vc_menu_folder']]
        else:
            argv += ['--no-vc-menu']
        if not self._s['gameMenu']:
            argv += ['--no-menu']
        elif self._s['menuShortcut']:
            argv += ['--menu-shortcut', self._s['menuShortcut']]
        if self._s['gameLanguage']:
            argv += ['--language', self._s['gameLanguage']]
        env = dict(os.environ, PYTHONIOENCODING='utf-8', THREEDII_BUILD=self.build_folder())
        title_id = getattr(self.game, 'title_id', None)
        return BuildJob(self._s['gameName'], tuple(argv), dest, card, env, system, game_path=self.game.path,
                        title=f'{title_id:016x}' if isinstance(title_id, int) else '', ftp=ftp, output_format=self._s['outputFormat'],
                        homebrew_parts=self._s['homebrewParts'], wup_update_parts=self._s['wupUpdateParts'])

    def refresh_queue(self):
        rows = [dict(name=job.name, status=job.status, detail=job.detail) for job in self.jobs]
        self.set(queueItems=rows, queuePending=sum(job.status in ('Queued', 'Ready to send') for job in self.jobs))

    @Slot()
    def enqueueBuild(self):
        self.prepare_individual_build(enqueue=True)

    def enqueue_with_manifest(self):
        job = self.build_job()
        if not job:
            return
        info = dict(pipeline.profile_for(self.game) or pipeline.derived(self.game))
        if job.output_format in ('wup', 'wup-update'):
            original = int(info['title_id'], 16)
            try: native_id = pipeline.native_output_id(original, self.game.title_id)
            except ValueError as error:
                self.tell('This WUP identity is unsupported', str(error), 'error')
                return
            if native_id != original:
                info['folder'] += '_NativeWUP'
        dest = os.path.join(job.destination, 'install') if job.card else job.destination
        if job.output_format == 'homebrew':
            dest = os.path.join(job.destination, 'wiiu', 'apps') if job.card else job.destination
        job.output = os.path.normcase(os.path.realpath(os.path.join(dest, info['folder'] + ('_Update' if job.output_format == 'wup-update' else ''))))
        if any(queued.status == 'Queued' and queued.output == job.output for queued in self.jobs):
            self.tell('That output is already queued', 'Remove the earlier entry or choose a different destination for this build.', 'warn')
            return
        job.detail = job.destination
        self.jobs.append(job)
        self.refresh_queue()

    @Slot()
    def startQueue(self):
        if self.busy() or not self._s['queuePending'] or self._s['updateState'] == 'restarting':
            return
        self.set(queueRunning=True)
        self.start_next_build()

    def start_next_build(self):
        if not self._s['queueRunning']:
            return
        job = next((job for job in self.jobs if job.status in ('Queued', 'Ready to send')), None)
        if job is None:
            if self.parallel_job is None:
                self.set(queueRunning=False)
            return
        job.status = 'Building'
        self.refresh_queue()
        following = next((item for item in self.jobs if item.status == 'Queued'), None)
        same_delivery = following and ((job.card and following.card) or (job.ftp and following.ftp))
        overlap = self.parallelBuilds and (self.parallel_job is not None or same_delivery)
        self.launch_build(job, self.parallel_build_args(job) if overlap else job.argv)
        self.start_parallel()

    def parallel_build_args(self, job):
        return job.argv + ('--jobs', str(max(1, (os.cpu_count() or 2) // 4)))

    def start_parallel(self):
        active = self.active_build
        if not self.parallelBuilds or not self.queueRunning or self.parallel_job or not active:
            return
        pending = next((item for item in self.jobs if item.status in ('Queued', 'Ready to send')), None)
        if pending is None or pending.status != 'Queued':
            return
        job = pending
        if not ((active.card and job.card) or (active.ftp and job.ftp)):
            return
        self.parallel_job = job
        job.started = time.time()
        job.status, job.detail = 'Building', 'Starting...'
        self.parallel_lines = queue.Queue()
        self.parallel_log, self.parallel_result = [], None
        try:
            self.parallel_proc = self.spawn_build(job, self.parallel_build_args(job))
        except OSError as error:
            self.parallel_lines.put('@error ' + ' '.join(str(error).splitlines()))
            self.parallel_lines.put(None)
        else:
            threading.Thread(target=self.read, args=(self.parallel_proc, self.parallel_lines), daemon=True).start()
        self.refresh_queue()
        self.parallel_timer.start(100)

    def poll_parallel(self):
        job = self.parallel_job
        if job is None:
            return
        previous = job.detail
        while True:
            try:
                line = self.parallel_lines.get_nowait()
            except queue.Empty:
                break
            if line is None:
                self.parallel_timer.stop()
                self.parallel_job = self.parallel_proc = None
                result = self.parallel_result
                if job.status != 'Cancelled':
                    success = bool(result and result.startswith('@done '))
                    job.detail = result.partition(' ')[2] if result else (self.parallel_log[-1] if self.parallel_log else 'The build stopped.')
                    if success and job.ftp:
                        job.status = 'Ready to send'
                        job.staged_folder = job.detail
                        job.staged_log = self.parallel_log
                    else:
                        job.status = 'Done' if success else 'Failed'
                        self.record(job, success, job.detail, self.parallel_log)
                self.refresh_queue()
                if not self.active_build:
                    self.set(building=False)
                    self.start_next_build()
                else:
                    self.start_parallel()
                return
            if line.startswith('@wup-retry '):
                job.retry_pack = line.removeprefix('@wup-retry ')
            elif line.startswith('@sd-shaders '):
                job.first_launch_shaders = line.removeprefix('@sd-shaders ')
            elif line.startswith('SD update exported to '):
                job.update_packages.append(line.removeprefix('SD update exported to '))
            elif line.startswith(('@done ', '@error ')):
                self.parallel_result = line
            elif line.startswith('@stage '):
                job.detail = line[7:]
            elif not line.startswith('@'):
                self.parallel_log.append(line)
                del self.parallel_log[:-500]
                if line.strip():
                    job.detail = short(line.strip(), 96, end=True)
        if previous != job.detail:
            self.refresh_queue()

    @Slot(int)
    def removeQueued(self, index):
        if not self.busy() and 0 <= index < len(self.jobs) and self.jobs[index].status in ('Queued', 'Ready to send'):
            del self.jobs[index]
            self.refresh_queue()

    @Slot()
    def clearQueue(self):
        if not self.busy():
            self.jobs.clear()
            self.refresh_queue()

    def launch_build(self, job, argv=None):
        self.active_build = job
        if not job.staged_folder:
            job.started = time.time()
        self.log_lines, self.result, self.cancelled = [], None, False
        parts = {'wup-update': job.wup_update_parts, 'homebrew': job.homebrew_parts,
                 'launcher-module': 'binary', 'launcher-shaders': 'shaders'}.get(job.output_format, 'full')
        stages = [name for name, _ in pipeline.stages_for(job.output_format, parts) if name != 'Copying' or job.card]
        if job.ftp:
            stages.append('Sending to the Wii U')
        self.upload_stop = threading.Event()
        self.set(building=True, buildName=job.name, view='building', stages=stages, stage=0,
                 failed=False, progress=0.0, detail='Starting...', log='', resultText='', where='')
        if job.staged_folder:
            self.log_lines = job.staged_log
            self.lines.put('@done ' + job.staged_folder)
            self.lines.put(None)
            self.timer.start(100)
            return
        if job.system_folder and not os.path.isdir(job.system_folder):
            self.lines.put('The selected 3DS system folder is unavailable. Using cached files; reconnect it or choose its new location under 3DS system files.')
        try:
            if not os.path.isdir(job.destination):
                raise OSError(f'The destination is unavailable: {job.destination}')
            self.proc = self.spawn_build(job, argv if argv is not None else job.argv)
        except OSError as e:
            self.lines.put('@error ' + ' '.join(str(e).splitlines()))
            self.lines.put(None)
        else:
            threading.Thread(target=self.read, args=(self.proc,), daemon=True).start()
        self.timer.start(100)

    def send_to_wiiu(self, folder, address, shaders='', output_format='wup', packages=None, requires_shaders=False):
        """on a thread: the built game to the console's install folder; the copy on this PC goes once it's there"""
        try:
            launcher = output_format.startswith('launcher-')
            if requires_shaders or shaders:
                if not shaders or not all(
                    (Path(shaders) / name).is_file() for name in ('manifest.json', *pipeline.launcher_shaders.FILES)
                ):
                    raise wiiu_ftp.SendError(
                        'The matching shader package is incomplete. Rebuild the game and send both outputs.'
                    )
            if launcher and not packages:
                raise wiiu_ftp.SendError('The SD update packages were not listed by the build.')
            transfers = [(shaders, True, 'Uploading SD shaders…')] if shaders else []
            if launcher:
                transfers.extend((package, True, 'Uploading SD update…') for package in packages)
            else:
                transfers.append((folder, False, 'Uploading WUP update…' if output_format == 'wup-update' else 'Uploading WUP…'))
            for index, (path, shader_inbox, label) in enumerate(transfers):
                self.lines.put(label)
                def progress(pc):
                    self.lines.put(f'@progress {(index * 100 + pc) / len(transfers)}')
                where = wiiu_ftp.send(path, address, progress=progress,
                                      cancelled=self.upload_stop.is_set, shader_inbox=shader_inbox)
                progress(100)
            self.lines.put(f"The {'update' if output_format.startswith('launcher-') else 'game'} is on the Wii U's SD card in {where}.")
            if output_format.startswith('launcher-'):
                for package in packages:
                    shutil.rmtree(package, ignore_errors=True)
            else:
                shutil.rmtree(folder, ignore_errors=True)
            self.lines.put('@done ' + where)
        except wiiu_ftp.SendError as e:
            self.lines.put('@error ' + str(e) + f' The build is still on this PC in {folder}.')
        finally:
            self.lines.put(None)

    def spawn_build(self, job, argv):
        # The C# bridge owns stdin. Compilers must not inherit it.
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                                creationflags=NO_WINDOW, start_new_session=not WIN, env=job.env)

    def read(self, proc, lines=None):
        lines = self.lines if lines is None else lines
        try:
            with proc.stdout:
                for line in proc.stdout:
                    lines.put(line.rstrip('\n'))
        finally:
            proc.wait()
            lines.put(None)

    def poll(self):
        done, logged = False, False
        try:
            while True:
                line = self.lines.get_nowait()
                if line is None:
                    done = True
                    break
                if line.startswith('@stage '):
                    name = line[7:]
                    if name in self._s['stages']:
                        self.set(stage=self._s['stages'].index(name))
                elif line.startswith('@progress '):
                    self.set(progress=float(line.split()[1]) / 100)  # the pipeline's 0-100; the window's bars go 0 to 1
                elif line.startswith('@wup-retry '):
                    if self.active_build is not None:
                        self.active_build.retry_pack = line.removeprefix('@wup-retry ')
                elif line.startswith('@sd-shaders '):
                    if self.active_build is not None:
                        self.active_build.first_launch_shaders = line.removeprefix('@sd-shaders ')
                elif line.startswith('SD update exported to '):
                    if self.active_build is not None:
                        if self.active_build.update_packages is None:
                            self.active_build.update_packages = []
                        self.active_build.update_packages.append(line.removeprefix('SD update exported to '))
                elif line.startswith(('@done ', '@error ')):
                    self.result = line
                else:
                    self.log_lines.append(line)
                    logged = True
                    if line.strip():
                        self.set(detail=short(line.strip(), 96, end=True))
        except queue.Empty:
            pass
        if logged:
            self._s['log'] = '\n'.join(self.log_lines[-500:])
            self.logChanged.emit()
        if not done:
            return
        job = self.active_build
        if job and job.ftp and not job.sent and not self.cancelled and self.result and self.result.startswith('@done '):
            job.sent = True  # built: now over the network, its lines coming through the same queue
            job.status, job.detail = 'Uploading', 'Wii U FTP'
            self.refresh_queue()
            self.proc, folder, self.result = None, self.result[6:], None
            self.set(stage=self._s['stages'].index('Sending to the Wii U'), progress=0.0, detail='Sending to the Wii U...')
            requires_shaders = job.output_format == 'wup-update' and job.wup_update_parts == 'binary-sd'
            threading.Thread(target=self.send_to_wiiu,
                             args=(folder, job.ftp, job.first_launch_shaders, job.output_format, job.update_packages),
                             kwargs={'requires_shaders': requires_shaders}, daemon=True).start()
            return
        self.timer.stop()
        job, self.active_build = self.active_build, None
        self.proc = None
        if self.result and self.result.startswith('@done '):
            where = self.result[6:]
            job.status, job.detail = 'Done', where
            msg = (f'{job.name} is on your SD card, in install\\{os.path.basename(where)}. Put the card in your Wii U and install it with WUP '
                   f'Installer GX2.' if job.card else
                   f"{job.name} is on your Wii U's SD card, in {where}. Install it with WUP Installer GX2." if job.ftp else
                   f'The WUP is in {where}. Copy it to your SD card\'s install folder and install it with WUP Installer GX2.')
            if job.output_format == 'homebrew':
                msg = (f'Homebrew is ready at {where}. Launch its icon with Aroma.' if job.homebrew_parts == 'full' else
                       f'Homebrew update files are ready in {where}. Follow the included Homebrew import guide to apply them to your existing WUHB.')
            elif job.output_format.startswith('launcher-'):
                msg = f'SD update ready at {where}. Launch the matching installed game to import it.'
            elif job.output_format == 'wup-update':
                msg += ' Install the update to the same device as the matching base game. Keep the base game and its saves installed.'
            if not job.ftp and not job.card and (job.output_format == 'wup' or
                    (job.output_format == 'homebrew' and job.homebrew_parts == 'full')):
                msg += ' You can also copy the output folder’s 3DS2U/inbox folder to the SD card to import the shared shader pack.'
            self.set(building=False, view='done', stage=len(self._s['stages']), where=where, resultText=self.translate(msg))
            self.record(job, True, where)
            self.player.play('done')
            self.notify_done(f'{job.name} is built', 'Ready to install on your Wii U.')
        elif self.cancelled:
            job.status = 'Cancelled'
            self.set(building=False, view='form')
        else:
            job.status = 'Failed'
            job.detail = self.result[7:] if self.result else self.log_lines[-1] if self.log_lines else 'The build stopped.'
            self.set(building=False, view='failed', failed=True, resultText=job.detail)
            self.record(job, False, job.detail)
            self.player.play('error')
            self.notify_done(f'{job.name} didn\'t build', job.detail[:200])
        if job in self.jobs:
            self.refresh_queue()
            if self.parallel_job:
                self.set(building=True)
            self.start_next_build()

    @Slot()
    def cancel(self):
        self.set(queueRunning=False)
        if getattr(self, 'upload_stop', None) and self.active_build and self.active_build.sent:
            self.cancelled = True
            self.upload_stop.set()
        if self.parallel_job:
            self.parallel_job.status = 'Cancelled'
            self.stop_build_process(self.parallel_proc)
        if self.proc and self.proc.poll() is None:
            self.cancelled = True
            self.set(detail='Stopping...')
            self.stop_build_process(self.proc)

    def stop_build_process(self, proc):
        if not proc or proc.poll() is not None:
            return
        if WIN:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], creationflags=NO_WINDOW, capture_output=True)
        else:
            import signal
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass

    @Slot()
    def back(self):
        self.set(view='form')

    @Slot()
    def openFolder(self):
        where = self._s['where']
        if os.path.isfile(where): where = os.path.dirname(where)
        if os.path.isdir(where):
            os.startfile(where) if WIN else subprocess.Popen(['xdg-open', where])

    @Slot(result=bool)
    def busy(self):
        return self._s['building'] or self._s['queueRunning']

    def stop_for_close(self):
        """the app is quitting: a build, an update download and the sounds stop with it"""
        self.player.stop()
        self.cancel()
        self.cancelUpdate()


def window_qml(layout):
    """the window the settings' layout asks for: the simple one, or the modern one"""
    return QUrl.fromLocalFile(os.path.join(HERE, 'ui', 'Simple.qml' if layout == 'simple' else 'Main.qml'))


def place(win):
    """a window sized to its screen's free area and centred on it: the modern one 16:9 up to 1280 wide, the simple one at its own size"""
    area = win.screen().availableGeometry()  # its own screen's free area, not the whole desktop: "Build It!" stays above the taskbar
    if win.objectName() == 'simple':
        w, h = min(win.width(), area.width()), min(win.height(), area.height())
        win.setMinimumSize(QSize(min(640, area.width()), min(480, area.height())))
    else:
        w = int(min(1280, area.width() * 0.9, area.height() * 0.9 * 16 / 9))
        h = w * 9 // 16
        win.setMinimumSize(QSize(min(960, area.width()), min(540, area.height())))
    win.setGeometry(area.x() + (area.width() - w) // 2, area.y() + (area.height() - h) // 2, w, h)


def create(argv=None):
    """the application, its window and the App behind it, not yet running"""
    log(f'---- starting {APP} {VERSION} ({updater.own_tag() or "test build"})')  # before Qt: a start that hangs in it still shows here
    card = main_graphics_card()
    log(f'main graphics card: {card[0] or "unknown"} (vendor {card[1] or "?"})')
    watch_start()
    mode = graphics(starting_mode(load_settings()))
    quieted = quiet_wine_color_profiles()  # before QApplication: its screens are read as it starts
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qt = QApplication(argv or sys.argv)
    start_logging(qt, mode)
    if quieted:
        log('under Wine: colour profiles answered as none (' + ', '.join(quieted) + ')')
    qt.setApplicationName(APP)
    qt.setWindowIcon(QIcon(QPixmap.fromImage(draw_icon(256))))
    if WIN:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('3DiiU.Builder')  # the taskbar shows this app's icon, not Python's
    state = App()
    qt.applicationStateChanged.connect(state.came_back)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty('app', state)
    engine.rootContext().setContextProperty('T', theme())
    engine.rootContext().setContextProperty('appIcon', png_url(draw_icon(512)))  # the rail shows it at 162: 512 stays sharp up to a 4K window
    engine.load(window_qml(state.st.get('layout')))
    if not engine.rootObjects():  # the saved layout's window didn't load: the modern one, so the app always shows one
        state.st['layout'] = 'modern'
        save_settings(state.st)
        engine.load(window_qml('modern'))
    if not engine.rootObjects():
        log('the window could not be loaded')
    for win in engine.rootObjects():  # its first frame on screen is when it has really been shown (App.windowShown)
        quick = shiboken6.wrapInstance(shiboken6.getCppPointer(win)[0], QQuickWindow)
        quick.sceneGraphInitialized.connect(lambda q=quick: log(f'drawn with {q.rendererInterface().graphicsApi().name}'),
                                            Qt.ConnectionType.DirectConnection)
        quick.sceneGraphError.connect(lambda error, message: log(f'scene graph error {error}: {message}'))
        # it comes at every frame, from the render thread: windowShown ends the connection at the first
        state.frames = quick.frameSwapped.connect(state.windowShown, Qt.ConnectionType.QueuedConnection)
    return qt, engine, state


def run():
    qt, engine, state = create()
    if not engine.rootObjects():
        return 1
    win = engine.rootObjects()[0]  # loaded hidden, so a check can load it without showing it
    place(win)
    win.show()

    def swap(layout):  # the other window, shown before this one goes, so the app never has no window
        old = engine.rootObjects()[-1]
        engine.load(window_qml(layout))
        new = engine.rootObjects()[-1]
        if new is old:  # it didn't load: the window stays as it was
            return
        place(new)
        new.show()
        old.close()
        old.deleteLater()
    state.layoutWanted.connect(swap)
    # The first frame is the sign the window came up. A window started minimised draws none, so a timer says it for one that isn't showing.
    # One that is showing and has still drawn nothing is broken, and is left unconfirmed: updater sets that version aside.
    qt.aboutToQuit.connect(state.stop_for_close)  # not a swap: the new window is shown before the old one closes
    def check():
        if state.shown or not engine.rootObjects():
            return
        if not engine.rootObjects()[-1].isExposed():  # minimised: no frame was owed
            state.windowShown()
            return
        mode = state.st.get('graphics', 'auto')
        if mode in GRAPHICS and mode != GRAPHICS[-1]:
            later = GRAPHICS[GRAPHICS.index(mode) + 1]
            log(f'the window drew nothing in 10 s with {mode}: starting again with {later}')
            state.st['graphics'] = later
            state.st.pop('graphics_pending', None)
            save_settings(state.st)
            if start_again():
                state.stop_for_close()
                qt.quit()
        else:
            log('the window drew nothing in 10 s, in every mode')
    QTimer.singleShot(10000, check)
    code = qt.exec()
    del engine  # before the App it shows, or its bindings read a gone app on the way out
    return code
