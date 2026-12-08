"""Check the stock Peach eye normals through the roster and preview builders."""
import argparse
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from Roster import compile_model, geometry_catalog, prepare_costume, prepare_geometry, run


def check(release):
    key = "peach/fitpeach44.pac"
    source = release / "rex_/pf/Fighter" / key
    with TemporaryDirectory() as name:
        tmp = Path(name)
        helper = compile_model(tmp, release)
        raw = tmp / "raw"
        batch = tmp / "inputs.tsv"
        batch.write_text(f"{source}\t{raw / key}\n", encoding="utf8")
        run(helper, "global-unpack", batch)
        preview = tmp / "preview.pac"
        run(helper, "global-repair-preview", source, preview)
        body = (raw / key).read_bytes()
        assert body == preview.read_bytes()
        assert hashlib.sha256(body).hexdigest() == "51d85a0e5da06a86cf2912d26d857c78bcda94362450625e7d0abbdb359fd85b"

        results = []
        for trial in range(3):
            work = tmp / str(trial)
            work.mkdir()
            jobs = geometry_catalog(raw, work)
            failures = prepare_geometry(helper, jobs, 1)
            assert not failures, failures
            output = work / "FitPeach44.pac"
            built = prepare_costume(body, key, helper, work, tmp / "normals", output)
            assert built
            results.append(hashlib.sha256(output.read_bytes()).hexdigest())
        assert len(set(results)) == 1, results
        print("Three stock Peach slot 44 builds matched:", results[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    check(parser.parse_args().release.resolve())
