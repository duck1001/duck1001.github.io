#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
make_demo_debs.py — 生成两个占位测试包到 debs/：
    com.example.hellorepo_1.0.0_iphoneos-arm64.deb  (rootless，装到 /var/jb/...)
    com.example.hellorepo_1.0.0_iphoneos-arm.deb    (rootful，装到 /Library/...)

纯 Python 生成 .deb（ar + tar.gz），不需要 dpkg-deb。
"""
from __future__ import annotations

import gzip
import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEB_DIR = ROOT / "debs"


def tar_gz(items) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for name, data, mode in items:
            ti = tarfile.TarInfo(name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = 0
            ti.mode = mode
            if data is None:
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            else:
                ti.type = tarfile.REGTYPE
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def ar_member(name: str, data: bytes) -> bytes:
    hdr = (
        name.ljust(16)
        + "0".ljust(12)
        + "0".ljust(6)
        + "0".ljust(6)
        + "100644".ljust(8)
        + str(len(data)).ljust(10)
        + "`\n"
    ).encode("ascii")
    return hdr + data + (b"\n" if len(data) % 2 else b"")


def build_deb(out: Path, control: str, files: dict[str, bytes]):
    ctl_tar = tar_gz([("./control", control.encode("utf-8"), 0o644)])
    items = []
    seen = set()
    for rel in files:
        parts = rel.strip("/").split("/")
        for i in range(1, len(parts)):
            d = "./" + "/".join(parts[:i])
            if d not in seen:
                seen.add(d)
                items.append((d, None, 0o755))
        items.append(("./" + rel.strip("/"), files[rel], 0o644))
    data_tar = tar_gz(items)
    out.write_bytes(
        b"!<arch>\n"
        + ar_member("debian-binary", b"2.0\n")
        + ar_member("control.tar.gz", ctl_tar)
        + ar_member("data.tar.gz", data_tar)
    )


CONTROL_TMPL = """Package: com.example.hellorepo
Name: HelloRepo Demo ({flavor})
Version: 1.0.0
Architecture: {arch}
Description: 用来测试 Sileo 源索引的占位包（{flavor}）。
 安装后只在 {path} 里放一个 hello.txt，可随时卸载。
Author: Your Name <you@example.com>
Maintainer: Your Name <you@example.com>
Section: Tweaks
"""


def main():
    DEB_DIR.mkdir(exist_ok=True)
    hello = "这个文件由 com.example.hellorepo 安装，用来确认源和安装链路正常。\n".encode("utf-8")

    rootless = {
        "var/jb/Library/Application Support/HelloRepo/hello.txt": hello,
    }
    build_deb(
        DEB_DIR / "com.example.hellorepo_1.0.0_iphoneos-arm64.deb",
        CONTROL_TMPL.format(flavor="rootless", arch="iphoneos-arm64",
                            path="/var/jb/Library/Application Support/HelloRepo/"),
        rootless,
    )

    rootful = {
        "Library/Application Support/HelloRepo/hello.txt": hello,
    }
    build_deb(
        DEB_DIR / "com.example.hellorepo_1.0.0_iphoneos-arm.deb",
        CONTROL_TMPL.format(flavor="rootful", arch="iphoneos-arm",
                            path="/Library/Application Support/HelloRepo/"),
        rootful,
    )
    print("已生成:", *(p.name for p in sorted(DEB_DIR.glob("com.example.hellorepo_*.deb"))), sep="\n  ")


if __name__ == "__main__":
    main()
