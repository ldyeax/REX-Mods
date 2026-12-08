"""Regression checks for switching an existing Wii card from another REX build."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import Deploy


class CardSync(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.card = self.work / "card"
        self.backups = self.work / "backups"

    def write(self, root, name, content):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_newer_card_and_extra_plugin(self):
        name = Path("rex_/RSBE01.GCT")
        source = self.write(self.work / "sd", name, b"new")
        old = self.write(self.card, name, b"old")
        os.utime(old, (2000000000, 2000000000))
        extra = self.write(self.card, "rex_/pf/plugins/Other.rel", b"old plugin")
        save = self.write(self.card, "private/wii/save.bin", b"saved game")
        files = {name: source}
        Deploy.sync(files, self.card, self.backups)
        self.assertEqual(old.read_bytes(), b"new")
        self.assertFalse(extra.exists())
        backup, = self.backups.iterdir()
        self.assertEqual((backup / extra.relative_to(self.card)).read_bytes(), b"old plugin")
        self.assertEqual((backup / name).read_bytes(), b"old")
        self.assertEqual(save.read_bytes(), b"saved game")
        Deploy.sync(files, self.card, self.backups)
        self.assertEqual(list(self.backups.iterdir()), [backup])

    def test_copy_failure_restores_previous_files(self):
        names = [Path("config.dat"), Path("rex_/BOOST.GCT"), Path("rex_/RSBE01.GCT")]
        files = {p: self.write(self.work / "sd", p, b"new") for p in names}
        old = self.write(self.card, names[0], b"old")
        copy = Deploy.copy_atomic

        def fail_last(source, target):
            if target == self.card / names[-1]:
                raise OSError("SD write failed")
            copy(source, target)

        with patch.object(Deploy, "copy_atomic", side_effect=fail_last), self.assertRaises(OSError):
            Deploy.sync(files, self.card, self.backups)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertFalse((self.card / names[1]).exists())


if __name__ == "__main__":
    unittest.main()
