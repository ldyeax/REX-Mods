"""Build the global lighting codes and fighter costumes for vanilla Wii REX."""
import argparse
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "FighterLighting"))
from CodeMenu import build_codes, check_base
from Deploy import removable_root, stage, sync
from Roster import bodies, build_roster

RELEASE = "REX Release 0½ Hotfix 1 - Wii"
ARCHIVE_HASH = "4c5feeaef44ec2659a483ffc5c3560e762c0900e59531d14cfb20025a19508c6"


def stock_release(archive, work):
    source = work / ("stock-" + ARCHIVE_HASH[:12])
    if source.is_dir():
        return source
    with archive.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != ARCHIVE_HASH:
            raise ValueError("Unexpected Wii release archive. Use --base for a clean extracted 0½ Hotfix 1.")
    seven = shutil.which("7z") or Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe"
    print("Extracting the vanilla Wii release...", flush=True)
    with TemporaryDirectory(dir=work) as tmp:
        subprocess.run([seven, "x", "-y", "-bso0", "-bsp0", f"-o{tmp}", archive], check=True)
        extracted = Path(tmp) / RELEASE
        check_base(extracted)
        os.replace(extracted, source)
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    base = parser.add_mutually_exclusive_group()
    base.add_argument("--archive", type=Path, help="original Wii release RAR")
    base.add_argument("--base", type=Path, help="clean extracted Wii release directory")
    parser.add_argument("--iso", type=Path, help="NTSC-U Brawl ISO")
    parser.add_argument("--dolphin-tool", type=Path, help="path to DolphinTool.exe")
    parser.add_argument("--work", type=Path, help="local directory for the build, cache and card backups")
    parser.add_argument("--normals", type=Path, default=ROOT / "NormalMaps", help="editable normal map directory")
    parser.add_argument("--seed", nargs="+", metavar="FIGHTER", help="write missing editable PNGs and exit")
    parser.add_argument("--workers", type=int, default=6, help="parallel costume builds")
    parser.add_argument("--card", type=Path, default=Path("D:/"), help="removable Wii SD drive root")
    parser.add_argument("--build-only", action="store_true", help="build the local SD tree without a card")
    parser.add_argument("--wbfs", type=Path, help="optional folder containing the split Brawl WBFS files")
    args = parser.parse_args()
    # The MFF launcher supplies its workspace. A standalone checkout needs only
    # the specified retail inputs, Python/NumPy, DolphinTool and the Wii archive.
    project = Path(os.environ.get("REX_BUILD_ROOT", ROOT)).resolve()
    work = (args.work or project / ".vanilla-rex").resolve()
    sd = work / "sd"
    disc = (args.iso or project.parent / "Brawl.iso").resolve()
    tool = args.dolphin_tool or shutil.which("DolphinTool") or project / "Tools/Dolphin/DolphinTool.exe"
    dolphin = Path(tool).resolve(strict=True)
    with disc.open("rb") as handle:
        if handle.read(6) != b"RSBE01":
            raise ValueError(f"Expected an NTSC-U Brawl ISO (RSBE01) at {disc}")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    work.mkdir(parents=True, exist_ok=True)
    with (work / "build.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError(f"Another vanilla build is using {work}") from error
        release = args.base.resolve() if args.base else stock_release(
            (args.archive or project / (RELEASE + ".rar")).resolve(), work)
        if sd == release or sd.is_relative_to(release) or release.is_relative_to(sd):
            raise ValueError("Choose a work directory outside the source release.")
        check_base(release)
        enhanced = sd / "rex_/pf/rxlight"
        cache = work / "roster"
        build_roster(release, enhanced, cache, args.normals.resolve(), disc, dolphin, args.seed, args.workers)
        if args.seed:
            return
        roster = json.loads((cache / "optional.json").read_bytes())["files"]
        ready = [p for key, p in bodies(enhanced).items() if roster.get(key, [None])[-1] is not None]
        with TemporaryDirectory(prefix="overlay-", dir=work) as tmp:
            overlay = Path(tmp)
            build_codes(release, work, overlay)
            wbfs = args.wbfs
            local_disc = project / "wbfs/Super Smash Bros. Brawl [RSBE01]"
            if wbfs is None and local_disc.is_dir():
                wbfs = local_disc
            sources = stage(release, overlay, sd, ready, wbfs)
        print(f"Built {len(ready):,} enhanced costumes. Local Wii SD tree: {sd}", flush=True)
        if not args.build_only:
            card = removable_root(args.card)
            if work.is_relative_to(card):
                raise ValueError("Choose a local work directory outside the destination SD card.")
            sync(sources, card, work / "card-backups")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Vanilla REX build stopped: {error}")
