"""Build a locally signed AVB chain for this specific mixed Android build."""

import os
import shutil
import subprocess as sp
import sys

from super_lp import REPORT, ROOT, STOCK, check, sha256

sys.path.insert(0, str(ROOT / "bin"))
import avbtool as av

B = ROOT / "07_build"
S = B / "signed"
KEY = ROOT / "07_build/key.pem"
os.environ["TEMP"] = os.environ["TMP"] = str(B)
A = av.Avb()


def parse(file):
    return A._parse_image(av.ImageHandler(str(file), read_only=True))[:3]


def pubkey(file):
    footer, h, _ds = parse(file)
    with file.open("rb") as f:
        offset = footer.vbmeta_offset if footer else 0
        f.seek(offset + 256 + h.authentication_data_block_size + h.public_key_offset)
        return f.read(h.public_key_size)


def cmd(*args):
    sp.run([sys.executable, str(ROOT / "bin/avbtool.py"), *map(str, args)], check=True, cwd=S)


def install(src, dst):
    if dst.exists() and dst.samefile(src):
        return
    if dst.exists():
        raise RuntimeError("refusing to overwrite " + str(dst))
    # Keep the original ROM outside the project free of writable aliases.
    if not src.is_relative_to(ROOT):
        shutil.copyfile(src, dst)
    else:
        dst.hardlink_to(src)


def vbmeta(file, header, ds):
    raw = A._generate_vbmeta_blob(
        algorithm_name="SHA256_RSA4096",
        key_path=str(KEY),
        public_key_metadata_path=None,
        descriptors=ds,
        chain_partitions_use_ab=[],
        chain_partitions_do_not_use_ab=[],
        rollback_index=header.rollback_index,
        flags=header.flags,
        rollback_index_location=header.rollback_index_location,
        props=[],
        props_from_file=[],
        kernel_cmdlines=[],
        setup_rootfs_from_kernel=None,
        ht_desc_to_setup=None,
        include_descriptors_from_image=[],
        signing_helper=None,
        signing_helper_with_files=None,
        release_string=None,
        append_to_release_string=None,
        required_libavb_version_minor=header.required_libavb_version_minor,
    )
    size = (STOCK / file.name).stat().st_size
    check(len(raw) <= size and header.flags == 0, "unexpected AVB layout")
    file.write_bytes(raw.ljust(size, b"\0"))
    check(pubkey(file) == av.RSAPublicKey(str(KEY)).encode(), "wrong project key")


def main():
    KEY.parent.mkdir(parents=True, exist_ok=True)
    S.mkdir(exist_ok=True, parents=True)
    check(not KEY.exists(), "workspace must be fresh")
    sp.run(
        [
            "openssl",
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:4096",
            "-out",
            str(KEY),
        ],
        check=True,
        stderr=sp.DEVNULL,
    )
    pub = av.RSAPublicKey(str(KEY)).encode()
    (REPORT / "port.avbpubkey").write_bytes(pub)
    for name in ["boot", "recovery", "vendor_boot", "dtbo", "countrycode", "pvmfw", "init_boot"]:
        src = STOCK / (name + ".img")
        dst = S / src.name
        if dst.exists():
            check(
                sha256(src.read_bytes()).digest() == sha256(dst.read_bytes()).digest(),
                "wrong stock file",
            )
        else:
            install(src, dst)
    for name in ["vendor", "odm", "system_dlkm", "vendor_dlkm"]:
        install(ROOT / "03_images/pudding" / (name + "_a.img"), S / (name + ".img"))
    for name in ["system", "system_ext"]:
        install(ROOT / "03_images/flyme" / (name + ".img"), S / (name + ".img"))
    for name in ["product", "mi_ext"]:
        f = S / (name + ".img")
        shutil.copyfile(B / "images" / f.name, f)
        if f.stat().st_size < 65536:
            with f.open("ab") as fd:
                fd.truncate(65536)
        cmd(
            "add_hashtree_footer",
            "--image",
            f,
            "--partition_name",
            name,
            "--hash_algorithm",
            "sha256",
            "--do_not_generate_fec",
            "--block_size",
            "4096",
            "--salt",
            sha256(("pudding-12.7-" + name).encode()).hexdigest(),
        )
    _, h, ds = parse(STOCK / "vbmeta_system.img")
    _, _, flyme = parse(ROOT / "03_images/flyme/vbmeta_system.img")
    target = ["system", "product", "system_ext"]
    merged = [
        d
        for d in flyme
        if isinstance(d, av.AvbPropertyDescriptor) and d.key.split(".")[3] in target
    ]
    check(len(merged) == 9, "unexpected Android metadata properties")
    for name in target:
        (tree,) = [
            d for d in parse(S / (name + ".img"))[2] if isinstance(d, av.AvbHashtreeDescriptor)
        ]
        check(tree.partition_name == name and tree.root_digest, "root digest missing")
        merged.append(tree)
    vbmeta(S / "vbmeta_system.img", h, merged)
    _, h, ds = parse(STOCK / "vbmeta.img")
    # Keep the original OEM init_boot descriptor. Never import a personal root image.
    for idx, d in enumerate(ds):
        name = getattr(d, "partition_name", None)
        if name == "mi_ext":
            (ds[idx],) = [
                t for t in parse(S / "mi_ext.img")[2] if isinstance(t, av.AvbHashtreeDescriptor)
            ]
        elif name == "vbmeta_system":
            d.public_key = pub
        elif name in ("boot", "recovery"):
            check(d.public_key == pubkey(S / (name + ".img")), name + " key")
    vbmeta(S / "vbmeta.img", h, ds)
    print("Signed, verifying all images", flush=True)
    cmd("verify_image", "--image", "vbmeta.img", "--follow_chain_partitions")
