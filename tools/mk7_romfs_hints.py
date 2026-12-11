#!/usr/bin/env python3
"""Generate Wii U streaming hints from a Mario Kart 7 level-3 RomFS."""
import argparse
from pathlib import Path
import struct


# Course archive names and stream basenames sometimes use different internal names.
aliases = {
    'BAGBBATTLECOURSE1':'BRAGBBATTLE','BDSPALMSHORE':'BRDSBATTLE',
    'BN64BIGDONUT':'BRN64BATTLE',
    'GAGBBOWSERCASTLE1':'CRAGBKOOPACASTLE','GCTRBOWSERCASTLE':'CNKOOPACASTLE',
    'GCTRMARIOCIRCUITDIVIDE':'CNMARIOCIRCUIT','GCTRRALLYCOURSE':'CNRALLYCOURCE',
    'GDSAIRSHIPFORTRESS':'CRDSKILLERSHIP','GDSDKPASS':'CRDSDKSNOWMOUNTAIN','GDSLUIGISMANSION':'CRDSLUIGIMANSION',
    'GN64KALIMARIDESERT':'CRN64KARAKARADESERT',
    'GN64KOOPATROOPABEACH':'CRN64NOKONOKOBEACH',
    'GWIIKOOPACAPE':'CRWIINOKONOKOCAPE','GWIICOCONUTMALL':'CRWIICOCONUTSMALL','GWIIMAPLETREEWAY':'CRWIIMAPLETREEHOUSE',
    'GWIIMUSHROOMGORGE':'CRWIIKINOKOCANYON',
}


def index_romfs(path):
    with path.open("rb") as romfs:
        header = struct.unpack("<10I", romfs.read(40))
        if header[0] != 40:
            raise ValueError("expected a stripped level-3 RomFS")
        romfs.seek(header[3])
        directories = romfs.read(header[4])
        romfs.seek(header[7])
        entries = romfs.read(header[8])
        total_size = romfs.seek(0, 2)

    files = {}
    seen_dirs, seen_files = set(), set()
    missing = 0xFFFFFFFF

    def walk(directory, parent):
        if directory in seen_dirs:
            raise ValueError("duplicate RomFS directory reference")
        seen_dirs.add(directory)
        _, sibling, child, entry, _, length = struct.unpack_from("<6I", directories, directory)
        name = directories[directory + 24:directory + 24 + length].decode("utf-16le")
        prefix = f"{parent}/{name}" if directory else ""
        while entry != missing:
            if entry in seen_files:
                raise ValueError("duplicate RomFS file reference")
            seen_files.add(entry)
            _, next_entry, offset, size, _, length = struct.unpack_from("<IIQQII", entries, entry)
            name = entries[entry + 32:entry + 32 + length].decode("utf-16le")
            start = header[9] + offset
            if start + size > total_size:
                raise ValueError(f"RomFS file outside image: {prefix}/{name}")
            files[f"{prefix}/{name}"] = (start, size)
            entry = next_entry
        while child != missing:
            child = walk(child, prefix)
        return sibling

    walk(0, "")
    return files


def normalize(name):
    return name.upper().replace("_", "").replace("WUHU", "WUFU")


def music_rows(files):
    streams = {}
    for file, span in files.items():
        if file.startswith("/Sound/stream/STRM_"):
            name = Path(file).stem.removeprefix("STRM_")
            if name.endswith(("_N", "_F")):
                streams.setdefault(normalize(name[:-2]), {})[name[-1]] = span

    rows = []
    for file, (offset, size) in files.items():
        if not file.startswith("/Course/") or not file.endswith(".szs"):
            continue
        course = normalize(Path(file).stem)
        if course == "GCTRWINNINGRUN":
            continue
        prefix = next((p for p in ("CTR", "AGB", "DS", "GC", "N64", "SFC", "WII")
                       if course[1:].startswith(p)), None)
        if prefix is None:
            raise ValueError(f"unknown course name: {file}")
        default = course[0].replace("G", "C") + ("N" if prefix == "CTR" else "R" + prefix)
        pair = streams.get(aliases.get(course, default + course[1 + len(prefix):]), {})
        if set(pair) != {"N", "F"} or sum(length for _, length in pair.values()) > 20 << 20:
            raise ValueError(f"missing or oversized music pair: {file}")
        rows.append((offset, size, *pair["N"], *pair["F"]))

    if len(rows) != 39 or len({row[2:] for row in rows}) != 38:
        raise ValueError("expected 39 race/battle course archives with 38 distinct stream pairs")
    return sorted(rows)


HINT_FILES = ("course-music-ranges.txt", "per-file-read-ahead")


def write_hints(content, *, read_ahead=False, romfs=None, course_music=False):
    rows = []
    if course_music:
        try:
            rows = music_rows(index_romfs(romfs if romfs is not None else content / "romfs.bin"))
        except (struct.error, RecursionError) as error:
            raise ValueError("invalid Mario Kart 7 RomFS metadata") from error
    (content / HINT_FILES[0]).write_text(
        "".join(" ".join(f"{value:x}" for value in row) + "\n" for row in rows) or "\n",
        encoding="ascii", newline="\n",
    )
    if read_ahead:
        (content / HINT_FILES[1]).touch()
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("content", type=Path, help="staged content directory containing romfs.bin")
    parser.add_argument("--read-ahead", action="store_true", help="enable bounded per-file read-ahead")
    parser.add_argument("--course-music", action="store_true", help="enable the experimental course-music precache")
    args = parser.parse_args()
    try:
        count = write_hints(args.content, read_ahead=args.read_ahead, course_music=args.course_music)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Indexed {count} Mario Kart 7 course archives")


if __name__ == "__main__":
    main()
