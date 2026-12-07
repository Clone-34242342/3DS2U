"""Write and read the Converter's SD storage preferences."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone
import re

from wup_update import write_manifest
from launcher_shaders import DEVICES as SHADER_DEVICES

SHADER_CONFIG = Path("3DS2U") / "config.json"
CONFIG = Path('3DS2U/storage.json')
DEVICES = ('nand', 'usb')


def read_preferences(sd_root):
    record = json.loads((sd_root / CONFIG).read_text(encoding='utf-8'))
    if (not isinstance(record, dict) or record.get('format') != 1
            or set(record) != {'format', 'launcher', 'system', 'games', 'overrides'}
            or any(record[key] not in DEVICES for key in ('launcher', 'system', 'games'))
            or not isinstance(record['overrides'], dict)
            or any(not re.fullmatch('[0-9a-f]{16}', title) or device not in DEVICES
                   for title, device in record['overrides'].items())):
        raise ValueError('Invalid Converter storage preferences')
    return record


def set_all(sd_root, device):
    if device not in DEVICES:
        raise ValueError('Choose nand or usb')
    write_manifest(sd_root / CONFIG, {
        'format': 1, 'launcher': device, 'system': device, 'games': device, 'overrides': {},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sd_root', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--all', choices=DEVICES)
    mode.add_argument('--shaders', choices=SHADER_DEVICES,
                      help='write the SD override imported into Wii U internal storage')
    args = parser.parse_args()
    if args.shaders:
        write_manifest(args.sd_root / SHADER_CONFIG, {
            'format': 1, 'shader_storage': args.shaders,
            'written_at': datetime.now(timezone.utc).isoformat(timespec='microseconds'),
        })
    else:
        set_all(args.sd_root, args.all)


if __name__ == '__main__':
    main()
