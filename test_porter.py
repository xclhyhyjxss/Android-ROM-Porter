"""Offline tests. No ROM binaries, download, fastboot process or device required."""

import gc
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import flash_package as flash
import fetch_tools as tools
import porter
import release_source
from integrity import IntegrityError, verify_startup

sys.path.insert(0, str(porter.APP / "worker"))
import exports
import inspect_rom as rom
import super_lp


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=porter.APP.parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.folders = [
            self.root / name for name in ("target-firmware", "donor-firmware", "tools", "out")
        ]
        for d in self.folders:
            d.mkdir()

    def write(self, path, data):
        p = self.root / path
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(data, encoding="utf8")
        return p

    def config(self, slots="a", mode="lite", custom=""):
        return porter.settings(*self.folders, slots, [mode], custom, False)


class ToolTests(Workspace):
    def setUp(self):
        super().setUp()
        self.folder = self.folders[2]
        self.files = {"avbtool.py": b"script", "cygwin1.dll": b"dll", "lpmake.exe": b"exe"}
        pins = {name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()}
        pin_patch = patch.dict(tools.PIN, pins, clear=True)
        pin_patch.start()
        self.addCleanup(pin_patch.stop)

    def states(self):
        return {name: item.state for name, item in tools.check_tools(self.folder).items()}

    def test_local_scan_and_selective_install(self):
        self.folder.rmdir()
        with patch.object(tools.urllib.request, "urlopen") as network:
            self.assertEqual(set(self.states().values()), {"missing"})
            self.assertFalse(self.folder.exists())
            self.folder.mkdir()
            valid = self.write("tools/avbtool.py", "script")
            broken = self.write("tools/cygwin1.dll", "old")
            self.assertEqual(
                self.states(),
                {"avbtool.py": "ok", "cygwin1.dll": "mismatch", "lpmake.exe": "missing"},
            )
            network.assert_not_called()
        original = valid.stat().st_ino
        with patch.object(tools, "fetch", side_effect=lambda name, notify: self.files[name]) as get:
            result, errors = tools.install(self.folder, "download")
            self.assertFalse(errors)
            self.assertEqual(result["lpmake.exe"].state, "ok")
            self.assertEqual(broken.read_bytes(), b"old")
            self.assertEqual(get.call_args.args[0], "lpmake.exe")
            result, errors = tools.install(self.folder, "repair")
            self.assertFalse(errors)
            self.assertEqual(get.call_args.args[0], "cygwin1.dll")
            self.assertEqual(get.call_count, 2)
        self.assertEqual(set(self.states().values()), {"ok"})
        self.assertEqual(valid.stat().st_ino, original)
        self.assertEqual(set(p.name for p in self.folder.iterdir()), self.files.keys())

    def test_bad_download_preserves_file_and_continues(self):
        first = self.write("tools/avbtool.py", "old")
        self.write("tools/cygwin1.dll", "bad")
        with patch.object(tools, "fetch", side_effect=[b"corrupt", b"dll"]):
            result, errors = tools.install(self.folder, "repair")
        self.assertIn("SHA-256", errors["avbtool.py"])
        self.assertEqual(first.read_bytes(), b"old")
        self.assertEqual(result["cygwin1.dll"].state, "ok")
        self.assertEqual(result["lpmake.exe"].state, "missing")
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_non_file_and_concurrent_edits_are_preserved(self):
        (self.folder / "avbtool.py").mkdir()
        p = self.write("tools/cygwin1.dll", "bad")

        def edited(name, notify):
            p.write_bytes(b"changed during download")
            return self.files[name]

        with patch.object(tools, "fetch", side_effect=edited) as fetch:
            result, errors = tools.install(self.folder, "repair")
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result["avbtool.py"].state, "error")
        self.assertIn("cygwin1.dll", errors)
        self.assertEqual(p.read_bytes(), b"changed during download")

    def test_progress_and_truncated_response(self):
        data = b"x" * 200000
        for size in (len(data), None, len(data) + 1):
            stream = io.BytesIO(data)
            stream.geturl = lambda: tools.AVB
            stream.headers = {} if size is None else {"Content-Length": str(size)}
            events = []
            with patch.object(tools.urllib.request, "urlopen", return_value=stream):
                if size and size > len(data):
                    with self.assertRaisesRegex(ValueError, "200001"):
                        tools.read(tools.AVB)
                else:
                    received = tools.read(tools.AVB, lambda *args: events.append(args))
                    self.assertEqual(received, data)
                    self.assertGreater(len(events), 1)
                    self.assertEqual(events[-1], (len(data), size))

    def test_locked_file_and_http_failure(self):
        path = self.write("tools/avbtool.py", "old")
        with (
            patch.object(tools, "fetch", return_value=b"script"),
            patch.object(tools.os, "replace", side_effect=PermissionError("in use")),
        ):
            result, errors = tools.install(self.folder, "repair")
        self.assertEqual(path.read_bytes(), b"old")
        self.assertIn("in use", errors[path.name])
        self.assertEqual(result[path.name].state, "mismatch")
        http_error = tools.urllib.error.HTTPError(tools.GO, 503, "Unavailable", {}, None)
        with patch.object(tools, "fetch", side_effect=[http_error, b"exe"]):
            result, errors = tools.install(self.folder, "download")
        self.assertIn("HTTP 503", errors["cygwin1.dll"])
        self.assertEqual(result["cygwin1.dll"].state, "missing")
        self.assertEqual(result["lpmake.exe"].state, "ok")
        self.assertEqual({f.name for f in self.folder.iterdir()}, {"avbtool.py", "lpmake.exe"})

    def test_download_limits_and_archive_digest(self):
        for url, length, error in (
            ("http://example.invalid/", 2, "HTTPS"),
            (tools.GO, tools.LIMIT + 1, "32 MiB"),
            (tools.GO, 2, "payload archive"),
        ):
            stream = io.BytesIO(b"xx")
            stream.geturl = lambda: url
            stream.headers = {"Content-Length": str(length)}
            with (
                self.subTest(url=url, length=length),
                patch.object(tools.urllib.request, "urlopen", return_value=stream),
                self.assertRaisesRegex(ValueError, error),
            ):
                tools.fetch("payload-dumper-go.exe")

    def test_cli_check_missing_dir_does_not_write(self):
        self.folder.rmdir()
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(porter.APP / "fetch_tools.py"),
             "--check", "--folder", str(self.folder)],
            cwd=self.root,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        for name in porter.PIN:
            self.assertIn(name + " missing", result.stdout.decode("utf8"))
        self.assertFalse(self.folder.exists())

    def test_desktop_setup(self):
        import ui

        root = ui.tk.Tk()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *args: errors.append(args)

        def wait(condition):
            end = time.monotonic() + 5
            while not condition() and time.monotonic() < end and not errors:
                root.update()
                time.sleep(0.01)
            self.assertEqual(errors, [])
            self.assertTrue(condition())

        self.write("tools/cygwin1.dll", "broken")
        with patch.object(tools.urllib.request, "urlopen") as network:
            app = ui.Window(root, True, list(map(str, self.folders)))
            root.geometry("990x670")
            wait(lambda: app.tool_states is not None)
            network.assert_not_called()
        self.assertEqual(app.scan["state"], "disabled")
        for control in (app.download, app.repair):
            self.assertTrue(control.winfo_ismapped())
            self.assertEqual(control["state"], "normal")
            self.assertGreaterEqual(control.winfo_width(), control.winfo_reqwidth())

        resume = threading.Event()
        self.addCleanup(resume.set)

        def fail(name, progress):
            progress(512, 1024)
            resume.wait(5)
            raise TimeoutError("timed out")

        with patch.object(tools, "fetch", side_effect=fail):
            app.download.invoke()
            self.assertTrue(app.busy)
            self.assertEqual(app.repair["state"], "disabled")
            wait(lambda: "50%" in app.status["text"])
            self.assertIn("[1/2]", app.status["text"])
            self.assertEqual(app.bar["value"], 25)
            resume.set()
            wait(lambda: not app.busy)
        self.assertIn("timed out", app.tool_errors["avbtool.py"])
        self.assertTrue(any("timed out" in row.detail["text"] for row in app.listing.winfo_children()))
        app.toggle()
        with patch.object(tools, "fetch", side_effect=lambda name, notify: self.files[name]):
            app.download.invoke()
            wait(lambda: not app.busy)
            self.assertEqual(app.download["state"], "disabled")
            self.assertEqual(app.repair["state"], "normal")
            app.repair.invoke()
            wait(lambda: not app.busy)
        self.assertEqual(app.scan["state"], "normal")
        self.assertFalse(app.tool_errors)
        self.assertIn("3/3", app.tool_summary["text"])
        app.values[2].set(str(self.root / "different"))
        self.assertEqual(app.scan["state"], "disabled")
        wait(lambda: app.tool_states is not None)
        self.assertEqual(app.download["state"], "normal")
        self.assertEqual(app.repair["state"], "disabled")
        self.assertFalse((self.root / "different").exists())
        app.values[2].set("")
        wait(lambda: app.tool_states is not None)
        self.assertIn("folder", app.tool_errors)
        self.assertEqual(app.download["state"], "disabled")
        self.assertEqual(app.recheck["state"], "normal")


class Metadata(Workspace):
    def test_companion_reader_rejects_delta_and_wrong_partition(self):
        from test_fixture import payload_bundle

        image = self.write("raw.img", "x" * 4096)
        images = {"oem": image, "vbmeta_oem": image}
        bundle = payload_bundle(images, ["oem"], partial=True)
        for n, data in bundle.items():
            (self.root / n).write_bytes(data)
        path = self.root / "payload.bin"
        digest = porter.sha(path)
        self.assertIn("oem", rom.ota.manifest(path, digest, companion="oem")["partitions"])
        for kind in ("vgc", None):
            with self.assertRaises(ValueError):
                rom.ota.manifest(path, digest, companion=kind)
        with self.assertRaisesRegex(ValueError, "operation"):
            rom.ota._replacement([b"\x08\x04"], {1: 4096}, 0)
        with self.assertRaisesRegex(ValueError, "FILE_HASH"):
            rom.ota.manifest(path, "00" * 32, companion="oem")

    def test_companion_selection_stays_in_ota(self):
        import supplements

        self.write("oem_zip/oem_A.zip", "placeholder")
        self.write("oem_zip/vgc_B.zip", "placeholder")
        self.write("oem_zip/dyn_C.zip", "placeholder")
        self.write("oem_zip/oem_BAD.zip/other", "placeholder")
        self.assertEqual(supplements.candidates(self.root), ["oem_A.zip", "vgc_B.zip"])
        for selection in ({"oem": "../oem_A.zip"}, {"vgc": "oem_A.zip"}, {"dyn": "dyn_C.zip"}):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                supplements.validate_selection(selection)

    def test_companion_integrity_and_version(self):
        import base64
        import supplements

        payload = b"payload"
        mf = b"Name: oem_zip/oem_A.zip\r\nSHA1-Digest: " + base64.b64encode(
            hashlib.sha1(payload).digest()
        )
        supplements.verify_member(mf, "oem_zip/oem_A.zip", payload)
        for data, body in ((mf, b"edited"), (mf + b"\r\n\r\n" + mf, payload), (b"", payload)):
            with self.assertRaises(ValueError):
                supplements.verify_member(data, "oem_zip/oem_A.zip", body)
        main = {"post-version": "TEST_W10.V000L1"}
        prop = {"ro.vgc.system.product.version": "TEST_W10", "ro.vgc.product.version": "V000L1"}
        supplements.check_variant("vgc", main, prop)
        prop["ro.vgc.product.version"] = "V1901L1"
        with self.assertRaisesRegex(ValueError, "V1901L1"):
            supplements.check_variant("vgc", main, prop)

    def test_companion_rejects_ambiguous_or_oversize_entry(self):
        import supplements

        path = self.root / "test.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("payload.bin", b"data")
            z.writestr("PAYLOAD.BIN", b"other")
            z.writestr("oem.prop", b"1234")
        with zipfile.ZipFile(path) as z:
            self.assertEqual(supplements.member(z, "oem.prop", 4), b"1234")
            for n, limit in (("missing", 10), ("oem.prop", 3), ("payload.bin", 10)):
                with self.assertRaises(ValueError):
                    supplements.member(z, n, limit)

    def test_companion_group_must_match(self):
        import supplements

        main = dict(snapshot=True, partitions={"system": {}},
                    groups={"q": dict(max_bytes=8192, members=["system"])})
        extra = dict(snapshot=True, partitions={"oem": {}, "vbmeta_oem": {}},
                     groups={"q": dict(max_bytes=4096, members=["oem"])})
        with self.assertRaises(ValueError):
            supplements.merge(main, extra, "oem")
        extra["groups"]["q"]["max_bytes"] = 8192
        supplements.merge(main, extra, "oem")
        self.assertEqual(main["groups"]["q"]["members"], ["system", "oem"])
        with self.assertRaises(ValueError):
            supplements.merge(main, extra, "oem")

    def test_partial_and_truncated_payloads(self):
        import struct

        for metadata in (b"\x60\x09", b"\x80\x01\x01", b"\x6a\x7f", b"\x80"):
            payload = self.root / "payload.bin"
            payload.write_bytes(struct.pack(">4sQQI", b"CrAU", 2, len(metadata), 0) + metadata)
            with self.subTest(data=metadata), self.assertRaises(ValueError):
                rom.ota.manifest(payload, "00" * 32)

    def test_ota_rejects_group_limit_mismatch(self):
        layout = dict(flags=1, groups=[dict(name="default"), dict(name="group_a", max_bytes=1024)])
        manifest = dict(snapshot=True, groups={"group": dict(max_bytes=4096, members=["system"])})
        with self.assertRaisesRegex(ValueError, "group limits"):
            rom.ota.apply_layout(layout, manifest)

    def test_ota_layout_must_be_static_and_unambiguous(self):
        from copy import deepcopy

        groups = [dict(name="default", flags=0, max_bytes=0)]
        groups.extend(dict(name="q_" + slot, flags=0, max_bytes=32768) for slot in "ab")
        layout = dict(flags=1, groups=groups, block_size=4096, alignment_offset=0,
                      partitions={"system_a": dict(attr=1, group="q_a", size=8192),
                                  "system_b": dict(attr=1, group="q_b", size=0)})
        manifest = dict(snapshot=True, groups={"q": dict(max_bytes=32768, members=["system"])},
                        partitions={"system": dict(bytes=16384, sha256="cd" * 32)})
        actual = rom.ota.apply_layout(deepcopy(layout), manifest)
        self.assertEqual(actual["partitions"]["system_a"]["size"], 16384)
        for change in (
            lambda lp: lp["groups"][1].update(flags=1),
            lambda lp: lp["partitions"]["system_b"].update(size=4096),
            lambda lp: lp["partitions"]["system_a"].update(group="q_b"),
            lambda lp: lp["partitions"]["system_b"].update(attr=4),
            lambda lp: lp.update(flags=0),
            lambda lp: lp.update(alignment_offset=4096),
        ):
            altered = deepcopy(layout)
            change(altered)
            with self.assertRaises(ValueError):
                rom.ota.apply_layout(altered, manifest)

    def test_truncated_or_unknown_sparse_chunks(self):
        import struct

        magic = 0xED26FF3A
        head = struct.pack("<I4H4I", magic, 1, 0, 28, 12, 4096, 1, 1, 0)
        for content in (head[:10], head, head + struct.pack("<2H2I", 0xCAFF, 0, 1, 12)):
            file = self.root / "super.img"
            file.write_bytes(content)
            with self.assertRaises(ValueError):
                super_lp.parts(file)

    def test_vendor_image_directory(self):
        self.write("ofp_version.txt", "1")
        self.write("build.prop", "ro.build.version.sdk=37")
        image = self.write("image/system.img", "image")
        self.assertEqual(rom.location(self.root), (image.parent, image.name))
        self.write("IMAGES/super.img", "other")
        with self.assertRaisesRegex(ValueError, "多个"):
            rom.location(self.root)

    def test_ofp_split_directory_diagnostic(self):
        self.write("ofp_version.txt", "1")
        self.write("IMAGES/super.0.img", "fragment")
        self.write("IMAGES/super.1.img", "fragment")
        with self.assertRaisesRegex(ValueError, "OFP.*super.0.img"):
            rom.location(self.root)
        self.write("build.prop", "ro.build.version.sdk=37")
        self.assertEqual(rom.location(self.root), (self.root, "build.prop"))
        self.assertEqual(rom.firmware.describe(self.root, self.root)["fragments"],
                         ["super.0.img", "super.1.img"])

    def test_loose_checksums_reject_nonzero_wrong_image(self):
        donor = self.folders[1]
        path = self.write("donor-firmware/IMAGES/system.img", "changed content")
        self.write("donor-firmware/ofp_version.txt", "1")
        self.write("donor-firmware/SHA256SUMS.txt", "ab" * 32 + "  IMAGES/system.img\n")
        with patch.object(rom, "ROOT", self.root), self.assertRaisesRegex(
            ValueError, "供体.*system.img.*SHA-256"
        ):
            rom.read_rom(donor, "donor")
        self.assertFalse((self.root / "donor/images/system.img").exists())
        self.assertEqual(path.read_text(), "changed content")

    def test_loose_manifest_and_partial_coverage(self):
        donor = self.folders[1]
        system = self.write("donor-firmware/IMAGES/system.img", "verified")
        self.write("donor-firmware/IMAGES/vendor.img", "unlisted")
        self.write("donor-firmware/ofp_version.txt", "1")
        self.write("donor-firmware/SHA256SUMS.txt", porter.sha(system).upper() + " *IMAGES\\system.img\n")
        self.write("donor-firmware/all_files_checksum.txt", "proprietary format\n")
        source = {}
        with patch.object(rom, "ROOT", self.root):
            kind, _, _ = rom.read_rom(donor, "donor", source=source)
        self.assertEqual(kind, "loose")
        self.assertTrue(source["ofp"])
        self.assertEqual(source["verified"], ["system.img"])
        self.assertEqual(source["unchecked"], ["vendor.img"])
        self.assertEqual(source["unknown_manifests"], ["all_files_checksum.txt"])

    def test_bad_manifest_entries_and_unpacked_input(self):
        folder = self.folders[1]
        self.write("donor-firmware/unexpanded.ofp", "placeholder")
        with self.assertRaisesRegex(ValueError, "OFP"):
            rom.location(folder)
        line = "cc" * 32 + "  system.img\n"
        for value in ("invalid", line + line, "aa" * 32 + "  ../system.img\n"):
            self.write("donor-firmware/SHA256SUMS", value)
            with self.assertRaises(ValueError):
                rom.firmware.checksums(folder, folder, {})

    def test_zero_image_identifies_role(self):
        self.write("donor-firmware/system.img", "\0" * 8192)
        with patch.object(rom, "ROOT", self.root), self.assertRaisesRegex(
            ValueError, "供体.*system.img.*全零"
        ):
            rom.read_rom(self.folders[1], "donor")

    def trees(self):
        self.write(
            "system/build.prop",
            "ro.build.version.release=13\nro.build.version.sdk=33\nro.product.cpu.abilist=arm64-v8a,armeabi-v7a\nro.product.device=arbitrary_board\n",
        )
        self.write("product/etc/build.prop", "ro.product.product.model=Device XYZ\n")
        self.write(
            "vendor/build.prop", "ro.vendor.build.version.sdk=32\nro.board.platform=board_xyz\n"
        )
        self.write(
            "vendor/etc/vintf/manifest_board_xyz.xml",
            '<manifest target-level="7"><hal><name>example.hw</name></hal></manifest>',
        )
        return rom.metadata(self.root, {"system": "ext4"}, self.root / "no-boot")

    def test_probe(self):
        a = self.trees()
        self.assertEqual(
            [a[k] for k in ("device", "model", "release", "sdk", "vendor_sdk")],
            ["arbitrary_board", "Device XYZ", "13", "33", "32"],
        )
        self.assertEqual(a["levels"], ["7"])
        self.assertEqual(a["hals"], ["example.hw"])

    def test_compatibility(self):
        a = self.trees()
        for updates, expected in [
            ({}, set()),
            ({"sdk": "34"}, {"Android"}),
            ({"sdk": ""}, {"Donor", "Android"}),
            ({"abi": "x86_64"}, {"CPU ABI"}),
            ({"release": "14"}, {"Release"}),
            ({"release": "13.1"}, set()),
            ({"sdk": "0"}, {"Donor", "Android"}),
        ]:
            with self.subTest(**updates):
                checks = []
                rom.compatibility(a, {**a, **updates}, lambda *args: checks.append(args))
                self.assertEqual({c[1] for c in checks if c[0] == "block"}, expected)
                self.assertIn(("warn", "Target HW"), [c[:2] for c in checks])

    def test_abi_uses_board(self):
        a = self.trees()
        checks = []
        rom.compatibility(
            dict(a, hardware_abi="armeabi-v7a"), a, lambda *row: checks.append(row[:2])
        )
        self.assertIn(("block", "CPU ABI"), checks)

    def test_matrix(self):
        self.write(
            "system/etc/vintf/compatibility_matrix.7.xml",
            '<compatibility-matrix type="framework" level="7"><hal><name>x</name></hal><hal optional="true"><name>y</name></hal><kernel version="5.10.1"/></compatibility-matrix>',
        )
        self.assertEqual(rom.aidl_summary(self.root, ["7"]), (["7"], ["x"], ["5.10.1"]))
        self.assertEqual(rom.aidl_summary(self.root, ["8"]), (["7"], [], []))

    def test_service_contexts(self):
        self.write(
            "etc/selinux/plat_service_contexts",
            "# heading\n\nserviceA u:object_r:some_service:s0\n",
        )
        self.assertEqual(rom.services(self.root), {"serviceA"})

    def test_properties_both_sides(self):
        for path in ("target-firmware/build.prop", "donor-firmware/system/system/build.prop"):
            self.write(
                path,
                "ro.build.version.sdk=32\nro.build.version.release=12\nro.product.cpu.abi=x86\n",
            )
        with patch.multiple(
            rom, ROOT=self.root, REPORT=self.root / "report", STOCK=self.root / "stock"
        ):
            rom.prepare(self.config())
            r = rom.evaluate(self.config())
            self.assertEqual(r["inputs"]["donor"]["release"], "12")
            self.assertEqual(r["inputs"]["target"]["sdk"], "32")
            self.assertFalse(r["can_build"])
            self.assertIn("Images", [k for level, k, *_ in r["checks"] if level == "block"])

    def test_target_only_does_not_require_or_invent_a_donor(self):
        self.write("target-firmware/build.prop", "ro.build.version.sdk=37\nro.product.cpu.abi=arm64-v8a\n")
        self.write("target-firmware/ofp_version.txt", "1")
        self.write("target-firmware/IMAGES/super.0.img", "fragment")
        a, _, tools, out = self.folders
        cfg = porter.settings(a, "", tools, out, "a", ["lite"], "", False, target_only=True)
        with patch.multiple(rom, ROOT=self.root, REPORT=self.root / "report", STOCK=self.root / "stock"):
            rom.prepare(cfg)
            r = rom.evaluate(cfg)
        self.assertEqual(list(r["inputs"]), ["target"])
        self.assertEqual(r["inputs"]["target"]["sdk"], "37")
        self.assertTrue(r["target_only"])
        self.assertFalse(r["can_build"] or r["device_ready"] or r["plan"] or r["options"])
        self.assertFalse((self.root / "donor").exists())
        self.assertTrue(any("super.0.img" in zh for *_, zh in r["checks"]))
        with self.assertRaises(ValueError):
            porter.settings(a, "", tools, out, "a", ["lite"], "", False)

    def test_ambiguous_directory(self):
        for d in ("a", "b"):
            self.write(d + "/images/super.img", "placeholder")
        with self.assertRaises(ValueError):
            rom.location(self.root)


class Layout(Workspace):
    def test_reject_unsafe_partition(self):
        for names in [
            ("system_a", "system_b"),
            ("system_a-cow",),
            ("efs_b",),
            ("userdata_a",),
            ("nvram_b",),
            ("super_a",),
            ("modemst2_a",),
        ]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                rom.read_layout({"partitions": {n: {"size": 1} for n in names}})

    def test_group_by_slot(self):
        layout = dict(
            first_sector=8,
            alignment=4096,
            bytes=16384,
            groups=[dict(name="A", max_bytes=8192), dict(name="B", max_bytes=4096)],
            partitions={
                "system_a": dict(size=4096, group="A"),
                "system_b": dict(size=0, group="B"),
            },
        )
        self.assertTrue(rom.capacity(layout, {"system": 8192}, "a")[0])
        self.assertFalse(rom.capacity(layout, {"system": 8192}, "b")[0])
        self.assertFalse(rom.capacity(layout, {"system": 16384})[0])

    def test_malformed_raw_super(self):
        p = self.root / "super.img"
        p.write_bytes(bytes(4 * 4096))
        with self.assertRaises(ValueError):
            super_lp.parts(p)

    def test_zip_reader(self):
        r = exports.archive(self.root / "small.zip", {"one": b"one"}, True)
        self.assertEqual(r["members"]["one"], hashlib.sha256(b"one").hexdigest())

    def test_unknown_custom_image(self):
        with self.assertRaises(ValueError):
            exports.bundle("custom", "b", None, dict(options=["system"], custom=["invalid"]))


class SessionTests(Workspace):
    def test_optional_ota_settings(self):
        template = self.write("stock/super.img", "template")
        variants = {"vgc": "vgc_TEST.zip"}
        cfg = porter.settings(*self.folders, "a", ["lite"], "", False,
                              layout=template, variants=variants)
        variants.clear()
        self.assertEqual(cfg["variants"], {"vgc": "vgc_TEST.zip"})
        self.assertEqual(cfg["layout"], str(template.resolve()))
        for value in ("../oem_X.zip", "vgc_A.zip", "oem_X.exe"):
            with self.assertRaises(ValueError):
                porter.settings(*self.folders, "a", ["lite"], "", False, variants={"oem": value})
        with self.assertRaises(ValueError):
            porter.settings(*self.folders, "a", ["lite"], "", False, layout=self.root)

    def test_inputs(self):
        for values in [
            ("a", "invalid", ""),
            ("c", "full", ""),
            ("a", "custom", "../x"),
            ("a", "custom", "boot,boot"),
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.config(*values)
        self.assertEqual(self.config("ab", "custom", "boot， system")["custom"], ["boot", "system"])
        self.folders[3] = self.folders[0]
        with self.assertRaises(ValueError):
            self.config()

    def test_consent(self):
        session = porter.Session(self.config())
        for k in porter.CONSENT:
            ack = dict.fromkeys(porter.CONSENT, True)
            ack[k] = 1
            with self.assertRaisesRegex(ValueError, "Five"):
                session.build(ack)
        with self.assertRaisesRegex(ValueError, "Analyze first"):
            session.build(dict.fromkeys(porter.CONSENT, True))

    def test_tamper_cleanup(self):
        s = porter.Session(self.config())
        s.folder = tempfile.TemporaryDirectory(dir=self.folders[-1])
        s.work = Path(s.folder.name)
        s.report = {"can_build": True}
        s.seal = ("unmatched", "hash")
        for n in ("request.json", "review.json"):
            (s.work / n).write_text("{}")
        with self.assertRaisesRegex(ValueError, "changed"):
            s._compile()
        self.assertFalse(s.work.exists())

    def test_missing_tool(self):
        with self.assertRaises(ValueError):
            porter.verify_tools(self.folders[2])

    def test_windows_cleanup_retry(self):
        session = porter.Session(self.config())
        folder = session.folder = Mock()
        locked = PermissionError("busy")
        locked.winerror = 32
        folder.cleanup.side_effect = [locked, None]
        with patch.object(porter.time, "sleep") as pause:
            session.close()
            pause.assert_called_once()
        self.assertEqual(folder.cleanup.call_count, 2)
        self.assertIsNone(session.folder)

    def test_source_is_reproducible(self):
        self.assertEqual(
            release_source.package(porter.APP, self.root / "a.zip"),
            release_source.package(porter.APP, self.root / "b.zip"),
        )
        with self.assertRaises(FileExistsError):
            release_source.package(porter.APP, self.root / "b.zip")


class StartupIntegrity(Workspace):
    protected = (
        "ui.py", "porter.py", "integrity.py", "startup.sig", "README.md", "README.zh-CN.md",
        "fetch_tools.py", "tools.json",
    )

    def setUp(self):
        super().setUp()
        for name in self.protected:
            shutil.copyfile(porter.APP / name, self.root / name)

    def test_newlines_and_documentation_edits(self):
        for name in self.protected:
            file = self.root / name
            text = file.read_text("utf8")
            if name.endswith(".md"):
                text += "\nMore documentation.\n"
            file.write_bytes(text.replace("\n", "\r\n").encode("utf8"))
        self.assertEqual(verify_startup(self.root), verify_startup(porter.APP))

    def test_tampering_fails_before_launch(self):
        for name in self.protected:
            with self.subTest(name=name):
                file = self.root / name
                original = file.read_bytes()
                text = file.read_text("utf8")
                file.unlink()
                with self.assertRaises(IntegrityError):
                    verify_startup(self.root)
                if name.endswith(".md"):
                    block = text.split("\n\n")[1]
                    changes = [
                        text.replace(block, ""),
                        text.replace(block, "<!--\n" + block + "\n-->"),
                        text.replace(block, block[:-1] + "!"),
                        text.replace("](https://", "](http://", 1),
                    ]
                elif name == "ui.py":
                    changes = [text.replace("self.watermark.pack(", "self.watermark.pack_forget(")]
                elif name == "porter.py":
                    changes = [text.replace("STARTUP_NOTICE = verify_startup(APP)", 'STARTUP_NOTICE = ""')]
                elif name in ("integrity.py", "fetch_tools.py", "tools.json"):
                    changes = [text + "\n# changed\n"]
                else:
                    changes = ["invalid", "AA" + text[2:]]
                for change in changes:
                    file.write_bytes(change.encode("utf8"))
                    with self.assertRaises(IntegrityError):
                        verify_startup(self.root)
                file.write_bytes(original)

    def test_same_edit_in_both_documents_stops_scan_build_and_packaging(self):
        for name in ("README.md", "README.zh-CN.md"):
            file = self.root / name
            text = file.read_text("utf8")
            block = text.split("\n\n")[1]
            file.write_text(text.replace(block, block[:-1] + "!"), encoding="utf8")
        session = porter.Session(self.config())
        with patch.object(porter, "APP", self.root), patch.object(session, "_run") as run:
            with self.assertRaises(IntegrityError):
                session.analyze()
            session.folder = tempfile.TemporaryDirectory(dir=self.folders[-1])
            session.report = {"can_build": True}
            with self.assertRaises(IntegrityError):
                session.build(dict.fromkeys(porter.CONSENT, True))
            self.assertIsNone(session.folder)
            run.assert_not_called()
        with self.assertRaises(IntegrityError):
            release_source.package(self.root, self.root / "changed.zip")
        self.assertFalse((self.root / "changed.zip").exists())

    def test_both_launch_modes_exit_if_notice_removed(self):
        (self.root / "README.zh-CN.md").unlink()
        for args in ([], ["--zh", "a", "b", "c", "d"]):
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(self.root / "ui.py"), *args],
                cwd=self.folders[0],
                capture_output=True,
                timeout=10,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("完整性校验失败", result.stderr.decode("utf8"))
            self.assertNotIn(b"Traceback", result.stderr)


class Installer(Workspace):
    def setUp(self):
        super().setUp()
        self.plan = {
            "format": "rom-porter/2",
            "product": "model42",
            "slot": "b",
            "super_bytes": 1024,
            "anti": 2,
            "base": "stock",
            "virtual_ab": True,
            "partitions": dict.fromkeys(flash.REQUIRED, 4),
            "files": {},
        }
        self.states = {
            "product": "model42",
            "current-slot": "b",
            "unlocked": "yes",
            "is-userspace": "no",
            "snapshot-update-status": "none",
            "partition-size:super": "0x400",
            "anti": "2",
        }
        for name in flash.REQUIRED:
            self.states["has-slot:" + name] = "yes"
            self.states["partition-size:" + name + "_b"] = "4"
            path = "images/" + name + ".img"
            self.write(path, "demo")
            self.plan["files"][path] = hashlib.sha256(b"demo").hexdigest()
        self.write("manifest.json", json.dumps(self.plan))

    def test_readback(self):
        self.assertEqual(flash.validate(self.root), self.plan)
        self.write("images/super.img", "oops")
        with self.assertRaisesRegex(ValueError, "Hash"):
            flash.validate(self.root)

    def test_device_checks(self):
        self.assertEqual(
            flash.preflight(self.plan, self.states.get),
            [
                ("boot", "boot_b"),
                ("super", "super"),
                ("vbmeta_system", "vbmeta_system_b"),
                ("vbmeta", "vbmeta_b"),
            ],
        )
        for key, value in [
            ("product", "other"),
            ("unlocked", "no"),
            ("current-slot", "a"),
            ("is-userspace", "yes"),
            ("snapshot-update-status", "merging"),
            ("partition-size:super", "2048"),
            ("anti", "1"),
            ("partition-size:boot_b", "3"),
            ("has-slot:boot", "no"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                flash.preflight(self.plan, {**self.states, key: value}.get)

    def test_no_device_by_default(self):
        with (
            patch.object(sys, "argv", ["flash_package.py"]),
            patch.object(flash, "validate", return_value=self.plan),
            patch.object(flash.subprocess, "run") as cmd,
        ):
            flash.main()
            cmd.assert_not_called()

    def test_reject_extra_writes(self):
        self.plan["partitions"]["persist"] = 4
        self.write("manifest.json", json.dumps(self.plan))
        with self.assertRaisesRegex(ValueError, "Unexpected partition"):
            flash.validate(self.root)

    def test_invalid_paths(self):
        self.plan["files"]["../outside"] = hashlib.sha256(b"demo").hexdigest()
        self.write("manifest.json", json.dumps(self.plan))
        with self.assertRaisesRegex(ValueError, "Invalid file name"):
            flash.validate(self.root)

    def test_abort_when_files_change(self):
        with (
            patch.object(sys, "argv", ["flash_package.py", "--apply", "--serial", "simulated"]),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(flash, "validate", side_effect=[self.plan, dict(self.plan, slot="a")]),
            patch.object(flash, "preflight", return_value=[("boot", "boot_b")]),
            patch("builtins.input", return_value="WRITE model42 B BACKUPS VERIFIED"),
            patch.object(flash.subprocess, "run") as cmd,
        ):
            with self.assertRaisesRegex(ValueError, "Package changed"):
                flash.main()
            cmd.assert_not_called()

    def test_abort_when_slot_changes(self):
        with (
            patch.object(sys, "argv", ["flash_package.py", "--apply", "--serial", "simulated"]),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(flash, "validate", return_value=self.plan),
            patch.object(
                flash, "preflight", side_effect=[[("boot", "boot_b")], [("boot", "boot_a")]]
            ),
            patch("builtins.input", return_value="WRITE model42 B BACKUPS VERIFIED"),
            patch.object(flash.subprocess, "run") as cmd,
        ):
            with self.assertRaisesRegex(ValueError, "Device changed"):
                flash.main()
            cmd.assert_not_called()


class Interface(unittest.TestCase):
    def test_ota_dialog_select_reset_and_cancel(self):
        import ui

        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)

        with tempfile.TemporaryDirectory(dir=porter.APP.parent) as temp:
            target = Path(temp)
            (target / "payload.bin").touch()
            (target / "oem_zip").mkdir()
            for n in ("oem_LOCAL.zip", "vgc_LOCAL.zip", "dyn_LOCAL.zip"):
                (target / "oem_zip" / n).touch()
            root = ui.tk.Tk()
            self.addCleanup(gc.collect)
            self.addCleanup(root.destroy)
            app = ui.Window(root, True)
            app.values[0].set(temp)
            root.update()
            app.ota_button.invoke()
            root.update()
            popup = next(w for w in root.winfo_children() if isinstance(w, ui.tk.Toplevel))
            menus = [w for w in children(popup) if isinstance(w, ui.ttk.Combobox)]
            self.assertEqual(len(menus), 2)
            for menu in menus:
                self.assertEqual(menu.current(), 0)
                self.assertEqual(len(menu["values"]), 2)
                menu.current(1)
            buttons = {w["text"]: w for w in children(popup) if isinstance(w, ui.tk.Button)}
            with patch.object(ui.filedialog, "askopenfilename", return_value=str(target / "super.img")):
                buttons["浏览"].invoke()
            app.session = old = Mock()
            buttons["应用"].invoke()
            old.close.assert_called_once()
            self.assertEqual(app.variants, {"oem": "oem_LOCAL.zip", "vgc": "vgc_LOCAL.zip"})
            self.assertEqual(app.layout_file, str(target / "super.img"))
            app.toggle()
            root.update()
            self.assertGreaterEqual(app.ota_button.winfo_width(), app.ota_button.winfo_reqwidth())
            app.ota_button.invoke()
            root.update()
            popup = next(w for w in root.winfo_children() if isinstance(w, ui.tk.Toplevel))
            buttons = {w["text"]: w for w in children(popup) if isinstance(w, ui.tk.Button)}
            buttons["Clear"].invoke()
            buttons["Cancel"].invoke()
            self.assertEqual(app.layout_file, str(target / "super.img"))
            app.values[0].set("")
            self.assertFalse(app.variants or app.layout_file)

    def test_gui(self):
        try:
            import ui

            root = ui.tk.Tk()
        except (ImportError, RuntimeError) as exc:
            self.skipTest(str(exc))
        # Dispose Tk variable cycles here, before later subprocess I/O threads run.
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        app = ui.Window(root, True)
        root.geometry("990x670+30+30")
        root.update()
        scan = next(
            c for c in app.controls if c.winfo_class() == "Button" and c["text"] == "检查兼容性"
        )
        self.assertTrue(scan.winfo_ismapped())
        self.assertGreaterEqual(scan.winfo_height(), scan.winfo_reqheight())
        self.assertEqual(app.start["state"], "disabled")
        notice = app.watermark["text"]
        block = (porter.APP / "README.md").read_text("utf8").split("\n\n")[1]
        first, _, second = block.splitlines()
        url, caption = first[3:].split("](")
        self.assertEqual(notice, url + caption.removeprefix(url + ")") + "\n" + second[2:])
        for language in (True, False):
            if app.zh != language:
                app.toggle()
                root.update()
            self.assertTrue(app.watermark.winfo_ismapped())
            self.assertEqual(app.watermark["text"], notice)
            self.assertGreaterEqual(app.watermark.winfo_height(), app.watermark.winfo_reqheight())
            self.assertGreaterEqual(app.watermark.winfo_width(), app.watermark.winfo_reqwidth())
            self.assertLessEqual(
                app.watermark.winfo_rootx() + app.watermark.winfo_width(), app.save.winfo_rootx()
            )
        app.busy = True
        app.render()
        root.update()
        self.assertFalse(app.watermark.winfo_ismapped())
        app.busy = False
        app.session = Mock()
        old = app.session
        app.report = {"can_build": True, "checks": []}
        app.render()
        root.update()
        self.assertFalse(app.watermark.winfo_ismapped())
        self.assertEqual(app.start["state"], "normal")
        app.mode.set("custom")
        old.close.assert_called_once()
        root.update()
        self.assertTrue(app.watermark.winfo_ismapped())
        self.assertEqual(app.start["state"], "disabled")
        app.choose()
        root.update()
        popup = next(c for c in root.winfo_children() if isinstance(c, ui.tk.Toplevel))
        popup.destroy()
        consent = ui.Consent(root, app.tr, "A")
        self.assertEqual(len(consent.flags), 5)
        self.assertFalse(any(v.get() for v in consent.flags.values()))
        self.assertEqual(consent.go["state"], "disabled")
        consent.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
