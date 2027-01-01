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
A = av.Avb()


def parse(file):
    return A._parse_image(av.ImageHandler(str(file), read_only=True))[:3]


def pubkey(file):
    footer, h, _ds = parse(file)
    with file.open("rb") as f:
        offset = footer.vbmeta_offset if footer else 0
        f.seek(offset + 256 + h.authentication_data_block_size + h.public_key_offset)
        return f.read(h.public_key_size)


def companion_chains():
    """Read only supported, signed stock links. The device trust anchor is unknown."""
    file = STOCK / "vbmeta.img"
    check(file.is_file() and file.stat().st_size <= 4 << 20, "Invalid target vbmeta")
    footer, h, descs = parse(file)
    links = {}
    for item in descs:
        name = getattr(item, "partition_name", "")
        if name in ("vbmeta_oem", "vbmeta_vgc"):
            kind = name.removeprefix("vbmeta_")
            check(kind not in links and isinstance(item, av.AvbChainPartitionDescriptor)
                  and item.public_key, "Invalid stock AVB chain: " + name)
            links[kind] = item.public_key
    if links:
        check(not footer and h.flags == 0 and h.algorithm_type != 0
              and av.verify_vbmeta_signature(h, file.read_bytes()),
              "目标 A 主签名校验失败 / Invalid target vbmeta signature")
    return links


def verify_companion(kind, folder):
    keys = companion_chains()
    check(kind in keys, "Unexpected companion: " + kind)
    file = folder / ("vbmeta_" + kind + ".img")
    check(file.stat().st_size <= 4 << 20, "Oversized companion vbmeta")
    footer, h, items = parse(file)
    trees = [d for d in items if not isinstance(d, av.AvbPropertyDescriptor)]
    check(not footer and h.flags == 0 and h.algorithm_type != 0
          and pubkey(file) == keys[kind] and len(trees) == 1
          and isinstance(trees[0], av.AvbHashtreeDescriptor)
          and trees[0].partition_name == kind and trees[0].root_digest,
          "附包 AVB 链不匹配 / Unsupported companion AVB chain: " + kind)
    result = sp.run(
        [sys.executable, "-B", str(ROOT / "bin/avbtool.py"), "verify_image", "--image", file.name],
        cwd=folder, stdout=sp.PIPE, stderr=sp.STDOUT, encoding="utf8", errors="replace",
    )
    check(result.returncode == 0, "附包验签失败 / Companion AVB: " + result.stdout[-500:])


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


def validate_inputs(names):
    from inspect_rom import BASE, FRAMEWORK

    descriptors = {}
    companions = companion_chains()
    for level in ("vbmeta", "vbmeta_system"):
        _, header, items = parse(STOCK / (level + ".img"))
        check(
            header.flags == 0 and header.algorithm_type != 0,
            level + " unsigned or unsupported flags",
        )
        descriptors[level] = items
        for desc in items:
            part = getattr(desc, "partition_name", "")
            if not part:
                continue
            if part in ("vbmeta_oem", "vbmeta_vgc"):
                kind = part.removeprefix("vbmeta_")
                check(level == "vbmeta" and kind in names and kind in companions
                      and (STOCK / (part + ".img")).is_file(),
                      "需要对应的原厂附包 / Missing stock companion: " + part)
                check(companions[kind] == pubkey(STOCK / (part + ".img")),
                      "Stock companion key mismatch: " + part)
                continue
            check(part in names or part in BASE, "Unknown AVB dependency: " + part)
            if part not in names:
                check((STOCK / (part + ".img")).is_file(), "Missing target " + part + ".img")
            if isinstance(desc, av.AvbChainPartitionDescriptor):
                check(
                    part not in FRAMEWORK and part != "mi_ext", "unsupported nested chain " + part
                )
                check(
                    desc.public_key == pubkey(STOCK / (part + ".img")),
                    part + " public key mismatch",
                )
    check(
        any(
            isinstance(d, av.AvbChainPartitionDescriptor) and d.partition_name == "vbmeta_system"
            for d in descriptors["vbmeta"]
        ),
        "Expected separate chained vbmeta_system",
    )
    for n in names:
        if n in FRAMEWORK or n == "mi_ext":
            check(
                sum(
                    isinstance(d, av.AvbHashtreeDescriptor) and d.partition_name == n
                    for group in descriptors.values()
                    for d in group
                )
                == 1,
                "Expected a unique target hashtree descriptor for " + n,
            )
    return descriptors


def new_tree(name):
    f = S / (name + ".img")
    try:
        entries = parse(f)[2]
    except (av.AvbError, ValueError, LookupError):
        entries = []
    trees = [
        v for v in entries if isinstance(v, av.AvbHashtreeDescriptor) and v.partition_name == name
    ]
    if not trees and name in ("system", "system_ext"):
        alt = ROOT / "donor/images/vbmeta_system.img"
        if alt.is_file():
            trees = [
                v
                for v in parse(alt)[2]
                if isinstance(v, av.AvbHashtreeDescriptor) and v.partition_name == name
            ]
    check(len(trees) == 1 and trees[0].root_digest, "Missing AVB tree: " + name)
    return trees[0]


def main(plan):
    from inspect_rom import BASE, FRAMEWORK

    validate_inputs(list(plan))
    S.mkdir(parents=True, exist_ok=False)
    os.environ["TEMP"] = os.environ["TMP"] = str(B)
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
    for kind in companion_chains():
        check(plan[kind]["source"] == "target", "Use only the stock companion")
        f = STOCK / ("vbmeta_" + kind + ".img")
        install(f, S / f.name)
    for n in BASE:
        f = STOCK / (n + ".img")
        if n not in ("vbmeta", "vbmeta_system") and f.is_file():
            install(f, S / f.name)
    for name, item in plan.items():
        f = S / (name + ".img")
        if name in ("mi_ext", "product"):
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
                sha256(("porter-0.2-" + name).encode()).hexdigest(),
            )
        else:
            install(ROOT / item["source"] / "images" / f.name, f)
    donor = ROOT / "donor/images/vbmeta_system.img"
    incoming = parse(donor)[2] if donor.is_file() else []

    def framework_property(d):
        return isinstance(d, av.AvbPropertyDescriptor) and any(
            d.key.startswith("com.android.build." + n + ".") for n in FRAMEWORK if n in plan
        )

    for level in ("vbmeta_system", "vbmeta"):
        f = level + ".img"
        _, h, items = parse(STOCK / f)
        rewritten = []
        for desc in items:
            name = getattr(desc, "partition_name", "")
            if framework_property(desc):
                continue
            if name in (*FRAMEWORK, "mi_ext"):
                desc = new_tree(name)
            if name == "vbmeta_system":
                desc.public_key = pub
            rewritten.append(desc)
        if level == "vbmeta_system":
            rewritten.extend(d for d in incoming if framework_property(d))
        vbmeta(S / f, h, rewritten)
        out = parse(S / f)[1]
        for k in ("flags", "rollback_index", "rollback_index_location"):
            check(getattr(h, k) == getattr(out, k), "changed AVB rollback or flags")
        extra = []
        for desc in rewritten:
            if isinstance(desc, av.AvbChainPartitionDescriptor):
                k = desc.partition_name
                (REPORT / (k + ".avbpubkey")).write_bytes(desc.public_key)
                extra += [
                    "--expected_chain_partition",
                    f"{k}:{desc.rollback_index_location}:../../06_reports/{k}.avbpubkey",
                ]
        cmd("verify_image", "--image", f, "--key", KEY, *extra)
    cmd("verify_image", "--image", "vbmeta.img", "--follow_chain_partitions")
