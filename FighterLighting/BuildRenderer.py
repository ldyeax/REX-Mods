"""Build FighterLighting.rel from a freestanding big-endian PowerPC ELF object."""

import argparse
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MOD = 0x2F11
U32 = struct.Struct(">I")


def align(value, n):
    return (value + n - 1) // n * n


def make_rel(obj, module_id=MOD):
    if obj[:6] != b"\x7fELF\x01\x02" or struct.unpack_from(">HH", obj, 16) != (1, 20):
        raise ValueError("Expected a big-endian PowerPC relocatable ELF object")
    start = U32.unpack_from(obj, 32)[0]
    size, count, names = struct.unpack_from(">HHH", obj, 46)
    sect = [struct.unpack_from(">10I", obj, start + i * size) for i in range(count)]

    def data(s):
        return obj[s[4] : s[4] + s[5]]

    def name(table, n):
        return table[n : table.index(b"\0", n)].decode()

    strings = data(sect[names])
    sections = [(i, s) for i, s in enumerate(sect) if s[2] & 2 and s[5]]
    secmap = {i: n for n, (i, s) in enumerate(sections, 1)}
    symtab = next(s for s in sect if s[1] == 2)
    symbols = list(struct.iter_unpack(">IIIBBH", data(symtab)))
    snames = data(sect[symtab[6]])
    syms = {name(snames, s[0]): (secmap.get(s[5]), s[1]) for s in symbols if s[0]}
    n = len(sections) + 1
    result = bytearray(align(0x4C + n * 8, 32))
    bss = 0
    for i, s in sections:
        if s[1] == 8:
            if bss:
                raise ValueError("Multiple zero-fill sections")
            bss = s[5]
            ofs = 0
        else:
            result.extend(b"\0" * (align(len(result), max(4, s[8])) - len(result)))
            ofs = len(result)
            result.extend(data(s))
        struct.pack_into(">II", result, 0x4C + secmap[i] * 8, ofs | bool(s[2] & 4), s[5])
    result.extend(b"\0" * (align(len(result), 8) - len(result)))
    imp = len(result)
    rel = imp + 8
    result.extend(struct.pack(">II", module_id, rel))
    reloc = []
    for s in sect:
        if s[1] != 4 or s[7] not in secmap:
            continue
        for off, kind, add in struct.iter_unpack(">IIi", data(s)):
            sym = symbols[kind >> 8]
            rtype = kind & 255
            if sym[5] not in secmap or rtype not in (1, 4, 5, 6, 10, 11, 26):
                raise ValueError(f"Unsupported relocation {rtype} to {name(snames, sym[0])}")
            reloc.append((secmap[s[7]], off, rtype, secmap[sym[5]], sym[1] + add))
    sec = 0
    for section, off, kind, target, add in sorted(reloc):
        if section != sec:
            result.extend(struct.pack(">HBBI", 0, 202, section, 0))
            sec = section
            last = 0
        while off - last > 65535:
            result.extend(struct.pack(">HBBI", 65535, 201, 0, 0))
            last += 65535
        result.extend(struct.pack(">HBBI", off - last, kind, target, add))
        last = off
    result.extend(struct.pack(">HBBI", 0, 203, 0, 0))
    pro, epi, unr = (syms[k] for k in ("prolog", "epilog", "unresolved"))
    struct.pack_into(
        ">12I4B6I",
        result,
        0,
        module_id,
        0,
        0,
        n,
        0x4C,
        0,
        0,
        3,
        bss,
        rel,
        imp,
        8,
        pro[0],
        epi[0],
        unr[0],
        0,
        pro[1],
        epi[1],
        unr[1],
        32,
        32,
        rel,
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", default="zig", help="path to Zig 0.14.1")
    parser.add_argument("--output", type=Path, default=HERE / "FighterLighting.rel")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        obj = Path(folder) / "Lighting.o"
        subprocess.run([args.zig, "clang", "-cc1", "-triple", "powerpc-unknown-eabi",
                        "-target-cpu", "750", "-emit-obj", "-mrelocation-model", "static",
                        "-O2", "-ffreestanding", "-fno-builtin", "-Wall", "-Werror",
                        HERE / "Lighting.c", "-o", obj], check=True)
        args.output.write_bytes(make_rel(obj.read_bytes()))
