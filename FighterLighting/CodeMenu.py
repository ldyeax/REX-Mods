"""Build the offline and netplay Code Menus with the tools shipped in REX."""
from hashlib import sha256
from pathlib import Path
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
EDITIONS = (
    ("Offline", "data.cmnu", "CodeMenu/CodeMenu.asm", "RSBE01", "BOOST"),
    ("Netplay", "dnet.cmnu", "Netplay/Net-CodeMenu.asm", "NETPLAY", "NETBOOST"),
)
OPTIONS = {"SHADOWS": "Fighter Self-Shadows", "NORMALS": "Fighter Normal Maps", "TAIL": "Charizard Tail Light"}
STOCK = {
    "RSBE01.GCT": "7b5e52b2ea6c8e752532be6d13ce43a667d12d9704d7549aaad3ec8a8e5d9f2f",
    "NETPLAY.GCT": "a838ef14d8dba29c1976c110520de4d9c295d47f40b673228ca426527500575b",
    "BOOST.GCT": "c5b0b944d91bc5d66af03c35df828a6bc72587353f349d818fda9fb1608e5489",
    "NETBOOST.GCT": "c55798cf2bc350c6162d19879c76b7c79bd4b34df3e1de9a7f51c328911c2a96",
    "pf/menu3/data.cmnu": "9bb915bb2cb37d5e16bb8ce108915072b7e0345d678f29abe834a599879d74fc",
    "pf/menu3/dnet.cmnu": "2c52725a5bb539cb190df0326553b07520d747f2bb89398f9f510379ea87d1b2",
}


def check_base(release):
    rex = release / "rex_"
    for name, digest in STOCK.items():
        if sha256((rex / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Expected vanilla REX 0½ Hotfix 1 for Wii. Stock file differs: {name}")
    if (rex / "pf/rxlight").exists() or {p.name.lower() for p in (rex / "pf/plugins").glob("*.rel")} != {
        "asyncrsp.rel", "lavainjectloader.rel", "physics.rel"
    }:
        raise ValueError("The source contains additional fighter assets or plugins. Use a clean Wii release.")


def run_tool(command, cwd):
    result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    log = (result.stdout + result.stderr).decode("cp1252", errors="replace")
    if result.returncode or re.search(r"(?im)^\s*(?:\[ERROR\]|ERROR\b|Could not find file:)", log):
        errors = [line for line in log.splitlines() if re.search(r"error|could not find", line, re.I)]
        raise RuntimeError(f"{Path(command[0]).name}: " + ("\n".join(errors[:10]) or log[-1000:]))


def verify_menu(image, aliases):
    for symbol, label in OPTIONS.items():
        match = re.search(rf"(?m)^\.alias RXLIGHT_{symbol}_LOC = (0x[0-9A-Fa-f]+)", aliases)
        if not match:
            raise ValueError(f"Missing Code Menu alias for {label}")
        slot = int(match[1], 16) - 0x804E0000
        line = struct.unpack_from(">I", image, slot)[0] - 0x804E0000
        if not (0 <= line <= len(image)-28 and image[line+8:line+12] == bytes(4)
                and image.startswith(label.encode() + b":", line + image[line+6])):
            raise ValueError(f"Invalid OFF-by-default menu line for {label}")


def build_codes(release, work, overlay):
    rex = release / "rex_"
    with TemporaryDirectory(dir=work, prefix="codes-") as tmp:
        root = Path(tmp) / "rex_"
        shutil.copytree(rex / "Source", root / "Source")
        builder = root / "Code Menu Builder"
        shutil.copytree(rex / builder.name, builder)
        shutil.copytree(HERE / "addon", builder / "addons/Fighter Lighting")
        shutil.copy2(HERE / "Costume.asm", root / "Source/Remix/GlobalLighting.asm")
        for name in ("GCTRealMate.exe", "ucrtbased.dll"):
            shutil.copy2(rex / name, root / name)

        # REX preserves this part of MEM1 across soft resets. Clear the callback
        # before the first codehandler run, including when the REL is absent.
        syringe = root / "Source/Community/Syringe.asm"
        source = syringe.read_bytes()
        anchor = b"    # codehandler"
        if source.count(anchor) != 2:
            raise ValueError("Unrecognized vanilla Syringe startup hook")
        clear = b"    lis r12, 0x8054\r\n    li r0, 0\r\n    stw r0, -0x111C(r12)\r\n"
        syringe.write_bytes(source.replace(anchor, clear + anchor, 1))
        config = (rex / "gc.txt").read_bytes()
        primary_start = int(re.search(rb"(?im)^\s*codeliststart\s*=\s*([0-9a-f]+)", config)[1], 16)
        for edition, menu, asm, primary, expansion in EDITIONS:
            generated = builder / "Code_Menu_Output"
            # The last argument bypasses the utility's interactive exit prompt.
            run_tool([builder / f"PowerPC Assembly Functions - {edition}.exe", "0", "0", "0", "1"], builder)
            files = generated / "CM_Addons"
            verify_menu((generated / menu).read_bytes(), (files / "AddonAliases.asm").read_text())
            shutil.copytree(files, root / "Source/CM_Addons", dirs_exist_ok=True)
            shutil.copy2(generated / Path(asm).name, root / "Source" / asm)
            for name, limit in ((primary, 0x80580300-primary_start),
                                (expansion, min(primary_start, 0x80563200)-0x80550010)):
                txt = root / (name + ".txt")
                shutil.copy2(rex / txt.name, txt)
                if name == expansion:
                    with txt.open("ab") as stream:
                        stream.write(b"\r\n.include Source/Remix/GlobalLighting.asm\r\n")
                run_tool([root / "GCTRealMate.exe", "-g", txt], root)
                gct = txt.with_suffix(".GCT")
                data = gct.read_bytes()
                if (not data.startswith(bytes.fromhex("00d0c0de"*2)) or
                        not data.endswith(bytes.fromhex("f000000000000000")) or len(data) > limit):
                    raise ValueError(f"Invalid code list or exceeded Wii memory limit: {gct.name}")
                if name == expansion and any(data.count(struct.pack(">I", hook)) != 1
                                             for hook in (0xC284D0D8, 0xC2946420)):
                    raise ValueError(f"Missing global costume hooks in {gct.name}")
                (overlay / "rex_").mkdir(parents=True, exist_ok=True)
                shutil.copy2(gct, overlay / "rex_" / gct.name)
            menus = overlay / "rex_/pf/menu3"
            menus.mkdir(parents=True, exist_ok=True)
            shutil.copy2(generated / menu, menus / menu)
    plugins = overlay / "rex_/pf/plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / "FighterLighting.rel", plugins / "FighterLighting.rel")
