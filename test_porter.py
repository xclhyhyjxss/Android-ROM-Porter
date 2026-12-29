"""Synthetic safety and interface tests. No phone or firmware needed."""

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import porter as p
import release_source


class Safety(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.args = [self.root] * 4 + ["ab"]
        self.payload = self.root / "payload.bin"
        self.payload.write_bytes(struct.pack(">4sQQI", b"CrAU", 2, 4, 0) + b"demo")
        self.image = self.root / "super.img"
        self.image.write_bytes(struct.pack("<I4H4I", 0xED26FF3A, 1, 0, 28, 12, 4096, 1, 1, 0))

    def test_reject_unknown(self):
        report = p.analyze(*self.args)
        self.assertFalse(report["can_build"])
        self.assertFalse(report["device_ready"])
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertEqual(
            {"Target", "Donor", "Boot set", "Tools"}
            - {c[1] for c in report["checks"] if c[0] == "block"},
            set(),
        )

    def test_no_acknowledgements_or_incomplete(self):
        with patch.object(p, "analyze") as a:
            for flags in (
                {},
                {k: k != "radio_backup" for k in p.CONSENT},
                {k: "yes" for k in p.CONSENT},
            ):
                with self.assertRaisesRegex(ValueError, "five"):
                    p.build(*self.args, False, flags)
            a.assert_not_called()

    def test_unsupported_cannot_reach_builder(self):
        with patch.object(p, "_compile") as c:
            with self.assertRaisesRegex(ValueError, "blocked"):
                p.build(*self.args, False, dict.fromkeys(p.CONSENT, True))
            c.assert_not_called()

    def test_preflight_change_between_scan_and_compile(self):
        dest = self.root / "stage"
        dest.mkdir()
        digest = p.sha(self.payload)
        self.payload.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Changed"):
            p.stage({"payload.bin": self.payload}, {"payload.bin": digest}, dest)

    def test_truncated_payload(self):
        self.payload.write_bytes(self.payload.read_bytes()[:24])
        with self.assertRaises(ValueError):
            p.analyze(*self.args)

    def test_bad_sparse_header(self):
        self.image.write_bytes(b"0" * 28)
        with self.assertRaises(ValueError):
            p.analyze(*self.args)

    def test_multiple_inputs(self):
        (self.root / "images").mkdir()
        shutil.copyfile(self.image, self.root / "images/super.img")
        with self.assertRaisesRegex(ValueError, "one folder"):
            p.locate(self.root, "super.img")

    def test_slots(self):
        with self.assertRaises(ValueError):
            p.analyze(*self.args[:-1], "auto")

    def test_capacity(self):
        profile = p.PROFILE
        end, used = p.estimate(profile["result"], profile["source_lp"])
        self.assertEqual(end, 12135170048 + 77824)
        self.assertLess(used, 13411287040)

    def test_source_bundle(self):
        out = self.root / "release.zip"
        digest = release_source.package(p.APP, out)
        self.assertEqual(digest, p.sha(out))
        with zipfile.ZipFile(out) as z:
            self.assertEqual(len(z.infolist()), len(release_source.SOURCES))
            self.assertFalse(
                any(x.endswith((".img", ".bin", ".dll", ".exe", ".pem")) for x in z.namelist())
            )
        with self.assertRaises(FileExistsError):
            release_source.package(p.APP, out)

    def test_experimental_archive(self):
        reports = self.root / "06_reports"
        reports.mkdir()
        (reports / "pudding_lp.json").write_text("{}")
        signed = self.root / "07_build/signed"
        signed.mkdir(parents=True)
        for n in ("vbmeta.img", "vbmeta_system.img", "init_boot.img", "key.pem"):
            (signed / n).write_bytes(n.encode())
        for slot in ("a", "b"):
            d = self.root / ("port_" + slot)
            d.mkdir()
            (d / "super.img").write_bytes(slot.encode() * 1024)
            archive = self.root / (slot + ".zip")
            source = (
                "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                "from build import archive; archive(sys.argv[2],Path(sys.argv[3]),Path.cwd(),sys.argv[2]=='b')"
            )
            subprocess.run(
                [sys.executable, "-B", "-c", source, str(p.APP / "worker"), slot, str(archive)],
                cwd=self.root,
                check=True,
            )
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(
                    set(z.namelist()),
                    {"port/vbmeta.img", "port/vbmeta_system.img", f"port_{slot}/super.img"},
                )
                self.assertEqual(z.read(f"port_{slot}/super.img"), slot.encode() * 1024)

    def test_backup_dialog(self):
        import ui

        root = ui.tk.Tk()
        self.addCleanup(root.destroy)
        window = ui.Window(root)
        root.update()
        self.assertEqual(window.start["state"], "disabled")
        for zh in (True, False):
            window.toggle()
            self.assertEqual(window.zh, zh)
            dialog = ui.Consent(root, window.tr, "ab")
            root.update()
            self.assertEqual(dialog.go["state"], "disabled")
            for name in p.CONSENT[:-1]:
                dialog.flags[name].set(True)
            dialog.changed()
            dialog.accept()
            self.assertFalse(dialog.result)
            self.assertEqual(dialog.go["state"], "disabled")
            dialog.flags[p.CONSENT[-1]].set(True)
            dialog.changed()
            self.assertEqual(dialog.go["state"], "normal")
            dialog.destroy()
            self.assertFalse(dialog.result)
        window.report = {"can_build": True, "checks": []}
        window.render()
        window.slots.set("a")
        self.assertIsNone(window.report)
        self.assertEqual(window.start["state"], "disabled")


if __name__ == "__main__":
    unittest.main()
