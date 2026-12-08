"""Assemble the Wii SD layout and sync the game files owned by this build."""
from datetime import datetime
import ctypes
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile, mkdtemp


def raise_error(error):
    raise error


def files(folder):
    for parent, _, names in os.walk(folder, onerror=raise_error):
        for name in names:
            yield Path(parent) / name


def same_contents(source, target):
    if not target.is_file() or target.stat().st_size != source.stat().st_size:
        return False
    with source.open("rb") as a, target.open("rb") as b:
        while True:
            block = a.read(1024 * 1024)
            if block != b.read(len(block)):
                return False
            if not block:
                return True


def copy_atomic(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def extra_assets(root, expected):
    assets = root / "rex_/pf"
    if not assets.is_dir():
        return []
    return [p.relative_to(root) for p in files(assets) if p.relative_to(root) not in expected]


def stage(release, overlay, sd, enhanced_files, wbfs=None):
    paths = [release / p for p in ("config.dat", "gameconfig.txt", "rex_/gc.txt")]
    paths.extend((release / "rex_").glob("*.GCT"))
    for folder in ("apps", "codes", "rex_/pf"):
        paths.extend(files(release / folder))
    sources = {p.relative_to(release): p for p in paths}
    sources.update({p.relative_to(overlay): p for p in files(overlay)})
    if wbfs:
        for p in files(wbfs):
            if p.suffix.lower() in (".wbfs", ".wbf1", ".wbf2"):
                sources[Path("wbfs") / wbfs.name / p.relative_to(wbfs)] = p
    result = {p.relative_to(sd): p for p in enhanced_files}
    for relative, source in sources.items():
        target = sd / relative
        if not same_contents(source, target):
            copy_atomic(source, target)
        result[relative] = target
    extras = extra_assets(sd, result)
    if extras:
        backup = Path(mkdtemp(prefix="previous-staged-assets-", dir=sd.parent))
        for relative in extras:
            target = backup / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(sd / relative, target)
    return result


def removable_root(card):
    card = card.resolve()
    if card != Path(card.anchor) or ctypes.windll.kernel32.GetDriveTypeW(str(card)) != 2:
        raise ValueError(f"Expected a mounted removable SD card at {card}. Use --card E:/ for another drive.")
    return card


def sync(sources, card, backups):
    # Loose overrides and Syringe plugins from another build still load even if
    # all the vanilla files are present. Retire only extras in the REX asset tree.
    stale = extra_assets(card, sources)
    changes = [(rel, src) for rel, src in sources.items() if not same_contents(src, card / rel)]
    if not changes and not stale:
        print("SD card is current.")
        return
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=backups))
    print(f"Syncing {len(changes):,} files and retiring {len(stale):,} loose overrides. Backup: {backup}", flush=True)
    applied = []
    try:
        for relative, source in [*changes, *((p, None) for p in stale)]:
            target = card / relative
            if not target.resolve().is_relative_to(card):
                raise ValueError(f"SD path resolves outside the card: {relative}")
            previous = backup / relative if target.exists() else None
            if previous is not None:
                previous.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, previous)
            if source is None:
                target.unlink()
            else:
                copy_atomic(source, target)
            applied.append((target, previous))
    except BaseException:
        for target, previous in reversed(applied):
            if previous is None:
                target.unlink(missing_ok=True)
            else:
                copy_atomic(previous, target)
        raise
    print(f"SD sync complete. Copied {len(changes):,} files.")
