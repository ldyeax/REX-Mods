"""Build a separate REX fighter costume with tangent-space normals and self-shadowing."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from Bake import bake


def compile_model(work, release):
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    library = release / "rex_/lKHM_v1.2.0_Beta/BrawlLib.dll"
    shutil.copyfile(library, work / library.name)
    shutil.copyfile(HERE / "lib/OpenTK.dll", work / "OpenTK.dll")
    helper = work / "Model.exe"
    subprocess.run([framework / "csc.exe", "/nologo", "/unsafe", "/optimize+", "/r:System.Drawing.dll",
                    f"/r:{library}", f"/r:{framework / 'netstandard.dll'}", f"/out:{helper}",
                    HERE / "Model.cs", HERE / "Global.cs"], check=True)
    return helper


def make_skin(source, output, release, materials, strength, normals, compact, flame=None):
    source = source.resolve(strict=True)
    output = output.resolve()
    if source == output or (output.exists() and source.samefile(output)):
        raise ValueError("Choose a separate output costume file.")
    if normals is not None and not normals.is_dir():
        raise ValueError(f"Normal map directory does not exist: {normals}")
    with TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        helper = compile_model(work, release)
        repaired = work / "repaired" / source.name
        subprocess.run([helper, "global-repair-preview", source, repaired], check=True)
        if repaired.is_file():
            source = repaired
        extract = [helper, "extract", source, work, materials]
        if flame:
            extract.append(flame[0])
        subprocess.run(extract, check=True)
        if normals is not None:
            available = {p.name.casefold() for p in work.glob("*.png")}
            supplied = {p.name.casefold() for p in normals.glob("*.png")}
            if not supplied or supplied - available:
                raise ValueError("Normal maps must match the selected diffuse PNG names: " +
                                 ", ".join(sorted(available)))
        bake(work, strength, normals, float(flame[1]) if flame else None)
        result = work / output.name
        args = [helper, "build", source, work, materials, result]
        if compact is not None:
            args.append(compact)
        subprocess.run(args, check=True)
        os.replace(result, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--release", type=Path, required=True, help="extracted vanilla REX Wii release")
    parser.add_argument("--materials", required=True, help="regular expression matching the body material names")
    parser.add_argument("--strength", type=float, default=3.4, help="slope strength for maps derived from diffuse art")
    parser.add_argument("--normals", type=Path, help="directory of +Y tangent-space PNGs named for diffuse textures")
    parser.add_argument("--compact-opaque", metavar="TEXTURE", help="encode a fully opaque diffuse texture as RGB565")
    parser.add_argument("--flame", nargs=2, metavar=("BONE", "RADIUS"),
                        help="attach warm local lighting to an animated bone, with a radius in model units")
    args = parser.parse_args()
    make_skin(args.source, args.output, args.release, args.materials, args.strength, args.normals,
              args.compact_opaque, args.flame)
