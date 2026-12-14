"""A built game sent straight to the Wii U's SD card over the network, to the console's FTP server: ftpiiu, the Aroma plugin (enable it in
the plugin menu, L + D-Pad Down + Minus). It serves the SD card at /fs/vol/external01; older homebrew servers at /sd. The game goes into the
card's install folder, where WUP Installer GX2 finds it, and a copy there already is replaced only once the new one is all there."""
import ftplib
import hashlib
import ipaddress
import json
import os
import posixpath
import re
import tempfile
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from uuid import uuid4

ROOTS = ('/fs/vol/external01', '/sd')  # where an FTP server on the Wii U puts its SD card
TIMEOUT = 20
FTP_ERRORS = (OSError, ftplib.Error, EOFError)


class SendError(Exception):
    """what to tell the player"""


def connect(host, port=21):
    """a logged-in connection to the console, and the folder its SD card is at"""
    ftp = ftplib.FTP(timeout=TIMEOUT)
    try:
        ftp.connect(host, port)
        ftp.login()  # ftpiiu takes anyone
        for root in ROOTS:
            try:
                ftp.cwd(root)
                return ftp, root
            except ftplib.error_perm:
                continue
    except FTP_ERRORS as error:
        ftp.close()
        raise SendError(f"The Wii U at {host} didn't answer ({error}). Is it on, on the same network, with ftpiiu running?") from None
    ftp.close()
    raise SendError('The Wii U answered, but its SD card isn\'t there. Is a card in it?')


def check(host):
    """whether the console answers, as a sentence for the window"""
    ftp, root = connect(host)
    ftp.close()
    return f'The Wii U answers. Games go to {root}/install.'


def discover(known=''):
    """Find an FTPiiU server on the PC's local IPv4 networks, without writing to it."""
    addresses = set()
    try:
        addresses.update(info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.connect(('8.8.8.8', 80))  # selects the outbound interface; sends no packet
            addresses.add(udp.getsockname()[0])
    except OSError:
        pass
    candidates = []
    if known:
        try:
            if check(known):
                return known
        except SendError:
            pass
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if ip.is_private and not ip.is_loopback:
            candidates.extend(str(host) for host in ipaddress.ip_network(f'{ip}/24', strict=False).hosts()
                              if str(host) != address)

    def probe(host):
        try:
            with socket.create_connection((host, 21), timeout=0.25):
                pass
            check(host)  # require an FTP login and the Wii U SD-card root
            return host
        except (OSError, SendError):
            return None

    hosts = list(dict.fromkeys(candidates))
    with ThreadPoolExecutor(max_workers=32) as pool:
        futures = [pool.submit(probe, host) for host in hosts]
        for future in as_completed(futures):
            if found := future.result():
                for pending in futures:
                    pending.cancel()
                return found
    return ''


def installed_base_markers(ftp, title_id):
    """Read the identity from the installed base, outside the update overlay."""
    identities = set()
    for volume in ('storage_mlc01', 'storage_usb01', 'storage_usb02'):
        path = (f'/fs/vol/{volume}/usr/title/{title_id >> 32:08x}/'
                f'{title_id & 0xffffffff:08x}/content/3dii-base-id.txt')
        data = bytearray()

        def collect(chunk):
            data.extend(chunk)
            if len(data) > 66:
                raise SendError('The installed base identity marker is too large.')

        try:
            ftp.retrbinary('RETR ' + path, collect)
        except ftplib.error_perm as error:
            if str(error).startswith('550'):
                continue
            raise
        if not re.fullmatch(rb'[0-9a-f]{64}(?:\r?\n)?', data):
            raise SendError('The installed base identity marker is invalid.')
        identities.add(data.strip().decode('ascii'))
    return identities


def fetch_base_manifests(host, cache_dir, *, verify_installed=False):
    """Read manifests beside WUPs and recovered under 3DS2U on the SD card."""
    ftp, root = connect(host)
    results = []
    try:
        folders = (posixpath.join(root, 'install'), posixpath.join(root, '3DS2U', 'base-manifests'))
        seen = set()
        installed = {}
        for folder in folders:
            try:
                entries = ftp.nlst(folder)
            except ftplib.error_perm as error:
                if str(error).startswith('550'):
                    continue  # the recovery folder is made on first game launch
                raise
            for entry in entries:
                remote = entry if entry.startswith('/') else posixpath.join(folder, entry)
                if not remote.lower().endswith('.base.json') or remote in seen:
                    continue
                seen.add(remote)
                data = bytearray()

                def collect(chunk):
                    data.extend(chunk)
                    if len(data) > 8 << 20:
                        raise SendError('A base manifest on the Wii U is larger than 8 MiB.')

                ftp.retrbinary('RETR ' + remote, collect)
                if verify_installed:
                    from wup_update import read_manifest
                    try:
                        title_id = int(json.loads(data)['base_title_id'], 16)
                    except (ValueError, TypeError, KeyError):
                        continue
                    if not 0x0005000000000000 <= title_id < 0x0005000100000000:
                        continue
                name = hashlib.sha256(remote.encode('utf-8')).hexdigest()[:16] + '.base.json'
                target = Path(cache_dir) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if verify_installed:
                    try:
                        record = read_manifest(target, title_id)
                    except ValueError:
                        continue
                    if title_id not in installed:
                        installed[title_id] = installed_base_markers(ftp, title_id)
                    if installed[title_id] != {record['identity']}:
                        continue
                results.append(str(target))
    except FTP_ERRORS as error:
        raise SendError(f'Could not read base manifests from the Wii U SD card: {error}') from None
    finally:
        ftp.close()
    return results


def read_shader_receipt(host, path):
    """Read a small receipt without fetching the shader payload."""
    try:
        ftp, root = connect(host)
        try:
            data = bytearray()

            def collect(chunk):
                data.extend(chunk)
                if len(data) > 256 << 10:
                    raise ValueError('Shader receipt exceeds 256 KiB.')

            ftp.retrbinary('RETR ' + posixpath.join(root, path.as_posix()), collect)
            return json.loads(data)
        finally:
            ftp.close()
    except (SendError, *FTP_ERRORS) as error:
        raise ValueError(str(error)) from error


def fetch_shader_inventory(host, program_id, matches):
    """Read only matching compiled shader packs from the console SD inbox."""
    ftp, root = connect(host)
    folder = posixpath.join(root, '3DS2U', 'inbox')
    pattern = re.compile(fr'(?:\.imported-)?shaders-{program_id}-[a-z0-9_]+', re.IGNORECASE)

    def receive(remote, write, limit):
        count = 0
        def collect(chunk):
            nonlocal count
            count += len(chunk)
            if count > limit:
                raise ValueError('shader inventory file exceeds its size limit')
            write(chunk)
        ftp.retrbinary('RETR ' + remote, collect)

    try:
        for entry in sorted(ftp.nlst(folder), reverse=True):
            name = posixpath.basename(entry.rstrip('/'))
            if not pattern.fullmatch(name):
                continue
            remote = posixpath.join(folder, name)
            try:
                data = bytearray()
                receive(remote + '/shader-inventory.json', data.extend, 2 << 20)
                try:
                    record = json.loads(data)
                except ValueError:
                    continue
                if not matches(record):
                    continue
                with tempfile.TemporaryDirectory(prefix='3ds2u-shader-inventory-') as temporary:
                    pack = Path(temporary) / 'shaders.gsh'
                    with pack.open('wb') as stream:
                        receive(remote + '/shaders.gsh', stream.write, 128 << 20)
                    yield pack, record
            except ftplib.error_perm:
                continue
            except ftplib.error_temp as error:
                if not str(error).startswith('450 No such file'):
                    raise
    except (ValueError, *FTP_ERRORS) as error:
        raise SendError(f'Could not read the Wii U shader inventory: {error}') from None
    finally:
        ftp.close()


def directory_exists(ftp, path):
    try:
        ftp.cwd(path)
    except ftplib.error_perm as e:
        if str(e).startswith('550'):
            return False
        raise
    return True


def clear_staging(ftp, path):
    """Clear a retry slot or move it aside if the server refuses to remove it."""
    try:
        remove_tree(ftp, path)
    except ftplib.error_perm:
        if not directory_exists(ftp, path):
            raise
        parent, name = posixpath.split(path)
        ftp.cwd(parent)
        ftp.rename(path, posixpath.join(parent, f'.{name.lstrip(".")}.stale-{uuid4().hex[:12]}'))


def publish_base_manifest(ftp, root, folder):
    """Keep the exact full-WUP manifest available for future updates over FTP."""
    source = Path(folder).with_name(Path(folder).name + '.base.json')
    if not source.is_file():
        return
    try:
        record = json.loads(source.read_text(encoding='utf-8'))
        base_id = int(record['base_title_id'], 16)
        from wup_update import read_manifest, sd_manifest_name
        record = read_manifest(source, base_id)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SendError(f'The WUP base manifest is invalid and was not uploaded: {error}') from None

    parent = root
    for segment in ('3DS2U', 'base-manifests'):
        parent = posixpath.join(parent, segment)
        if not directory_exists(ftp, parent):
            ftp.mkd(parent)

    filename = sd_manifest_name(record)
    target = posixpath.join(parent, filename)
    scratch = posixpath.join(parent, '.' + filename + '-' + uuid4().hex[:12] + '.part')
    previous = posixpath.join(parent, '.' + filename + '-' + uuid4().hex[:12] + '.previous')
    published = False
    try:
        with source.open('rb') as stream:
            ftp.storbinary('STOR ' + scratch, stream)
        try:
            existing = {posixpath.basename(name) for name in ftp.nlst(parent)}
        except ftplib.error_perm as error:
            if not str(error).startswith('550'):
                raise
            existing = set()
        replacing = filename in existing
        if replacing:
            ftp.rename(target, previous)
        try:
            ftp.rename(scratch, target)
            published = True
        except FTP_ERRORS:
            if replacing:
                try:
                    ftp.rename(previous, target)
                except FTP_ERRORS:
                    pass
            raise
        if replacing:
            try:
                ftp.delete(previous)
            except FTP_ERRORS:
                pass
    finally:
        if not published:
            try:
                ftp.delete(scratch)
            except FTP_ERRORS:
                pass

def publish_home_catalog(ftp, root, folder):
    """Send the packaged title's HOME assets before exposing its installer."""
    catalog = Path(folder).parent / '3DS2U' / 'wup-icons'
    if not catalog.is_dir():
        return
    from wup_safety import wup_title_id
    try:
        title = wup_title_id(folder)
    except ValueError as error:
        raise SendError(str(error)) from None
    if title >> 32 not in (0x00050000, 0x0005000e) or (title >> 24) & 0xff not in (0x1d, 0x1e):
        return
    stem = f'{title & 0xffffffff:08x}'
    icon = catalog / (stem + '.smdh')
    if not icon.is_file():
        return
    with icon.open('rb') as stream:
        if icon.stat().st_size != 0x36c0 or stream.read(4) != b'SMDH':
            raise SendError('The 3DS HOME icon is invalid.')

    parent = root
    for segment in ('3DS2U', 'wup-icons'):
        parent = posixpath.join(parent, segment)
        if not directory_exists(ftp, parent):
            ftp.mkd(parent)
    existing = {posixpath.basename(name) for name in ftp.nlst(parent)}
    for extension in ('.banner.bin', '.logo.bin', '.smdh'):
        source = catalog / (stem + extension)
        if not source.is_file():
            continue
        target = posixpath.join(parent, source.name)
        scratch = posixpath.join(parent, '.' + source.name + '-' + uuid4().hex[:12])
        previous = scratch + '.previous'
        with source.open('rb') as stream:
            ftp.storbinary('STOR ' + scratch, stream)
        replacing = source.name in existing
        if replacing:
            ftp.rename(target, previous)
        try:
            ftp.rename(scratch, target)
            published = True
        except FTP_ERRORS:
            if replacing:
                ftp.rename(previous, target)
            raise
        if replacing:
            ftp.delete(previous)


def send(folder, host, progress=None, cancelled=None, *, shader_inbox=False):
    """Publish a WUP or its separately staged shader package on the console SD card."""
    files = []
    for top, _, names in os.walk(folder):
        for n in sorted(names):
            path = os.path.join(top, n)
            files.append((path, os.path.relpath(path, folder).replace(os.sep, '/'), os.path.getsize(path)))
    if not files:
        raise SendError('There is nothing to send.')
    total, done = sum(size for _, _, size in files) or 1, 0
    ftp, root = connect(host)
    name = os.path.basename(os.path.normpath(folder))
    parents = ('3DS2U', 'inbox') if shader_inbox else ('install',)
    install = posixpath.join(root, *parents)
    staging_name = '.' + name + '.part' if shader_inbox else name + '.part'
    final, part = posixpath.join(install, name), posixpath.join(install, staging_name)
    previous = posixpath.join(install, '.' + name + '.previous')
    try:
        parent = root
        for segment in parents:
            parent = posixpath.join(parent, segment)
            if not directory_exists(ftp, parent):
                ftp.mkd(parent)
        if directory_exists(ftp, previous):
            if directory_exists(ftp, final):
                clear_staging(ftp, previous)
            else:
                ftp.cwd(install)
                ftp.rename(previous, final)
        if directory_exists(ftp, part):
            clear_staging(ftp, part)
        ftp.mkd(part)
        made = {part}
        for path, rel, _ in files:
            target = posixpath.join(part, rel)
            parent = posixpath.dirname(target)
            if parent not in made:
                for depth in range(len(part.split('/')), len(parent.split('/')) + 1):
                    d = '/'.join(parent.split('/')[:depth])
                    if d not in made:
                        ftp.mkd(d)
                        made.add(d)

            def sent(block):
                nonlocal done
                done += len(block)
                if cancelled and cancelled():
                    raise SendError('Stopped.')
                if progress:
                    progress(done * 100 // total)
            with open(path, 'rb') as f:
                ftp.storbinary('STOR ' + target, f, blocksize=256 * 1024, callback=sent)
        if cancelled and cancelled():
            raise SendError('Stopped.')
        if not shader_inbox:
            publish_home_catalog(ftp, root, folder)
        replacing = directory_exists(ftp, final)
        ftp.cwd(install)
        if replacing:
            ftp.rename(final, previous)
        try:
            ftp.rename(part, final)
        except FTP_ERRORS:
            if replacing:
                try:
                    if not directory_exists(ftp, final):
                        ftp.rename(previous, final)
                except FTP_ERRORS:
                    pass  # A later send can restore the old copy from previous.
            raise
        if replacing:
            try:
                remove_tree(ftp, previous)
            except FTP_ERRORS:
                pass  # The next send can clean up after a successful publish.
        if not shader_inbox:
            try:
                publish_base_manifest(ftp, root, folder)
            except FTP_ERRORS + (SendError,) as error:
                raise SendError(
                    f'The WUP is already on the Wii U at {final}, but its matching base manifest could not be published: {error}. '
                    f'The local build is still available at {folder}.') from None
        return final
    except FTP_ERRORS as e:
        raise SendError(f'Sending stopped: {e}. Try again to recover any previous copy and resend.') from None
    finally:
        try:
            ftp.quit()
        except FTP_ERRORS:
            ftp.close()


def remove_tree(ftp, path):
    """a folder on the console and all in it, if it's there"""
    try:
        entries = list(ftp.mlsd(path))
    except ftplib.Error:
        names = ftp.nlst(path)
        entries = []
        for n in names:
            base = posixpath.basename(n)
            if base in ('.', '..'):
                continue
            try:
                ftp.cwd(posixpath.join(path, base))
                entries.append((base, {'type': 'dir'}))
            except ftplib.Error:
                entries.append((base, {'type': 'file'}))
    for name, facts in entries:
        if name in ('.', '..') or facts.get('type') in ('cdir', 'pdir'):
            continue
        if name != posixpath.basename(name) or not name:
            raise ftplib.error_perm('The Wii U returned an invalid staging folder listing.')
        child = posixpath.join(path, name)
        if facts.get('type') == 'dir':
            remove_tree(ftp, child)
        else:
            ftp.delete(child)
    ftp.cwd(posixpath.dirname(path))
    ftp.rmd(path)
