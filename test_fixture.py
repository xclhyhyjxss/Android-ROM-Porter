"""Opt-in offline integration test. Creates tiny artificial Android images, never a phone."""

import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import porter


def integration():
    tools = porter.APP.parent / "tools"
    porter.verify_tools(tools)
    with tempfile.TemporaryDirectory(dir=porter.APP.parent) as tmp:
        root = Path(tmp)
        for n in (
            "stock",
            "other",
            "out",
            "system/system",
            "vendor/etc/selinux",
            "vendor/etc/vintf",
        ):
            (root / n).mkdir(parents=True, exist_ok=True)
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/usr/bin"
        env = dict(os.environ, PATH=str(git) + os.pathsep + os.environ["PATH"], TEMP=tmp, TMP=tmp)

        def cmd(*args):
            subprocess.run(
                list(map(str, args)), cwd=root, env=env, check=True, stdout=subprocess.DEVNULL
            )

        def av(*args):
            cmd(sys.executable, "-B", tools / "avbtool.py", *args)

        cmd(
            git / "openssl.exe",
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:2048",
            "-out",
            "test.pem",
            "-quiet",
        )
        av("extract_public_key", "--key", "test.pem", "--output", "test.pub")

        def image(name):
            cmd(tools / "mkfs.erofs.exe", "--quiet", name + ".img", name)
            with (root / (name + ".img")).open("r+b") as f:
                f.truncate(65536)
            av(
                "add_hashtree_footer",
                "--image",
                name + ".img",
                "--partition_name",
                name,
                "--hash_algorithm",
                "sha256",
                "--salt",
                "01020304",
                "--do_not_generate_fec",
                "--block_size",
                "4096",
            )

        def system(device, sdk):
            text = f"ro.product.system.device={device}\nro.system.build.version.sdk={sdk}\nro.system.build.version.release={sdk - 20}\nro.system.product.cpu.abilist=x86_64\n"
            (root / "system/system/build.prop").write_text(text)
            image("system")

        system("coral_test", 35)
        (root / "vendor/build.prop").write_text(
            "ro.product.vendor.device=coral_test\nro.vendor.product.cpu.abilist=x86_64\nro.vendor.build.version.sdk=35\nro.vendor.build.version.incremental=local-test\n"
        )
        (root / "vendor/etc/vintf/manifest.xml").write_text(
            '<manifest type="device" target-level="7"/>'
        )
        image("vendor")
        (root / "stock/boot.img").write_bytes(b"not a real kernel\n" * 4096)
        av(
            "add_hash_footer",
            "--image",
            "stock/boot.img",
            "--partition_name",
            "boot",
            "--partition_size",
            1048576,
            "--salt",
            "01020304",
        )
        opts = ["--key", "test.pem", "--algorithm", "SHA256_RSA2048", "--padding_size", "16384"]
        av(
            "make_vbmeta_image",
            *opts,
            "--output",
            "stock/vbmeta_system.img",
            "--include_descriptors_from_image",
            "system.img",
        )
        av(
            "make_vbmeta_image",
            *opts,
            "--output",
            "stock/vbmeta.img",
            "--chain_partition",
            "vbmeta_system:1:test.pub",
            "--include_descriptors_from_image",
            "stock/boot.img",
            "--include_descriptors_from_image",
            "vendor.img",
        )
        args = [
            "--metadata-size",
            65536,
            "--metadata-slots",
            3,
            "--device",
            "super:33554432:1048576:0",
            "--virtual-ab",
            "--sparse",
            "--block-size",
            4096,
            "--group",
            "test_a:30000000",
            "--group",
            "test_b:30000000",
        ]
        for n in ("system", "vendor"):
            size = (root / (n + ".img")).stat().st_size
            args += [
                "--partition",
                f"{n}_a:readonly:{size}:test_a",
                "--image",
                f"{n}_a={n}.img",
                "--partition",
                f"{n}_b:readonly:0:test_b",
            ]
        cmd(tools / "lpmake.exe", *args, "--output", "stock/super.img")
        cmd(tools / "lpmake.exe", *[v for v in args if v != "--sparse"], "--output", "raw.img")
        (root / "system.img").unlink()
        system("other_test", 35)
        (root / "system.img").rename(root / "other/system.img")
        cfg = porter.settings(
            root / "stock",
            root / "other",
            tools,
            root / "out",
            "ab",
            list(porter.MODES),
            ["system", "vendor"],
            True,
        )
        session = porter.Session(cfg)
        try:
            r = session.analyze()
            assert r["can_build"], r["checks"]
            assert (
                r["inputs"]["target"]["device"] == "coral_test"
                and r["inputs"]["donor"]["sdk"] == "35"
            )
            result = session._compile()
            assert len(list(result.glob("*.zip"))) == 6
            for slot in ("A", "B"):
                layout = json.loads((result / f"port_{slot.lower()}_lp.json").read_text())
                assert layout["partitions"]["system_" + slot.lower()]["size"] > 0
                assert layout["partitions"]["system_" + ("b" if slot == "A" else "a")]["size"] == 0
                for mode in porter.MODES:
                    with zipfile.ZipFile(next(result.glob(f"*-{slot}-{mode}.zip"))) as z:
                        assert z.testzip() is None
                        if mode == "full":
                            assert json.loads(z.read("manifest.json"))["slot"] == slot.lower()
                            out = root / ("validate" + slot)
                            z.extractall(out)
                            subprocess.run(
                                [sys.executable, "-B", "flash_package.py"], cwd=out, check=True
                            )
                        if mode == "custom":
                            assert sorted(z.namelist()) == [
                                "images/system.img",
                                "images/vendor.img",
                            ]
                            assert (
                                z.read("images/system.img")
                                == (root / "other/system.img").read_bytes()
                            )
                            assert z.read("images/vendor.img") == (root / "vendor.img").read_bytes()
                        if mode == "lite":
                            assert (
                                len(z.namelist()) == 3
                                and f"port_{slot.lower()}/super.img" in z.namelist()
                            )
            (root / "raw.img").replace(root / "stock/super.img")
            r = session.analyze()
            assert r["can_build"] and r["inputs"]["target"]["sdk"] == "35"
            session.close()
            system("other_test", 34)
            (root / "system.img").replace(root / "other/system.img")
            r = session.analyze()
            assert not r["can_build"] and any(
                k == "Android" and level == "block" for level, k, *_ in r["checks"]
            )
            assert not list((root / "out").glob(".porter-*"))
            print(
                "PASS: synthetic API 35 x86_64 A/B all three modes, raw super scan and API 34 rejection"
            )
        finally:
            session.close()


if __name__ == "__main__":
    integration()
