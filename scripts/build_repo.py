#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_repo.py — 扫描 debs/*.deb，生成 APT/Sileo 扁平源（_site/）。

用法:
    python3 scripts/build_repo.py

产物 (_site/):
    Packages / Packages.gz / Packages.bz2 / Packages.xz
    Release
    debs/*.deb
    index.html            (带“添加到 Sileo”按钮的落地页)
    其它 Static: depictions/ assets/ CNAME icon.png

依赖: Python 3.9+ 标准库。系统有 dpkg-deb 时优先用 dpkg-deb 读取 control，
      否则用内置 ar + tar 解析器。zstd 压缩的 control.tar 需要
      zstandard 模块或系统 zstd 命令。
"""
from __future__ import annotations

import bz2
import gzip
import hashlib
import html
import io
import json
import lzma
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEB_DIR = ROOT / "debs"
SITE_DIR = ROOT / "_site"
CONFIG_PATH = ROOT / "repo.config.json"
WEB_TEMPLATE = ROOT / "web" / "index.html"

ORDER = [
    "Package", "Name", "Version", "Architecture", "Description",
    "Author", "Maintainer", "Section",
    "Depends", "Pre-Depends", "Conflicts", "Breaks", "Replaces",
    "Provides", "Recommends", "Suggests", "Essential", "Tag",
    "Icon", "Depiction", "SileoDepiction", "Header", "Homepage",
    "Installed-Size", "Filename", "Size", "SHA256", "SHA512", "MD5sum",
]
CANON = {k.lower(): k for k in ORDER}
DROP_KEYS = {"filename", "size", "sha256", "sha512", "md5sum", "md5"}


# ---------- deb 解析 ----------

def read_ar(path: Path):
    """解析 ar 归档，返回 [(name, bytes), ...]。"""
    data = path.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        raise ValueError("not an ar archive")
    pos, out = 8, []
    while pos + 60 <= len(data):
        hdr = data[pos:pos + 60]
        pos += 60
        name = hdr[:16].decode("latin-1").strip()
        try:
            size = int(hdr[48:58].decode("latin-1").strip())
        except ValueError:
            break
        body = data[pos:pos + size]
        pos += size + (size & 1)
        if name.startswith("#1/"):  # BSD 长文件名
            n = int(name[3:])
            real = body[:n].rstrip(b"\x00").decode("latin-1")
            body, name = body[n:], real
        name = name.rstrip("/")
        if not name or name.startswith("//") or name == "/":
            continue
        out.append((name, body))
    return out


def decompress(name: str, blob: bytes) -> bytes:
    if name.endswith(".gz"):
        return gzip.decompress(blob)
    if name.endswith(".xz") or name.endswith(".lzma"):
        return lzma.decompress(blob)
    if name.endswith(".bz2"):
        return bz2.decompress(blob)
    if name.endswith(".zst"):
        try:
            import zstandard  # type: ignore
            return zstandard.ZstdDecompressor().decompress(blob)
        except ImportError:
            pass
        proc = subprocess.run(["zstd", "-dc"], input=blob,
                              stdout=subprocess.PIPE, check=True)
        return proc.stdout
    return blob


def control_from_ar(path: Path) -> str:
    members = dict(read_ar(path))
    ctl_name = next((n for n in members if n.startswith("control.tar")), None)
    if not ctl_name:
        raise ValueError("control.tar not found")
    raw = decompress(ctl_name, members[ctl_name])
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
        for m in tf.getmembers():
            nm = m.name.lstrip("./")
            if nm == "control" or nm.endswith("/control"):
                f = tf.extractfile(m)
                if f is not None:
                    return f.read().decode("utf-8", "replace")
    raise ValueError("control file not found in control.tar")


def control_from_dpkg_deb(path: Path) -> str:
    proc = subprocess.run(["dpkg-deb", "-f", str(path)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    return proc.stdout.decode("utf-8", "replace")


def read_control(path: Path) -> str:
    if shutil.which("dpkg-deb"):
        try:
            return control_from_dpkg_deb(path)
        except Exception:
            pass
    return control_from_ar(path)


# ---------- control 解析 ----------

def parse_control(text: str):
    """返回 {小写字段名: 值} 和字段出现顺序。续行保留前导空白。"""
    fields: dict[str, str] = {}
    order: list[str] = []
    cur = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if raw[0] in (" ", "\t") and cur:
            fields[cur] += "\n" + raw.rstrip()
            continue
        if ":" not in raw:
            continue
        key, val = raw.split(":", 1)
        lk = key.strip().lower()
        cur = lk
        if not val.strip():
            continue
        fields[lk] = val.strip()
        if lk not in order:
            order.append(lk)
    return fields, order


def hash_file(path: Path):
    h = {"md5": hashlib.md5(), "sha256": hashlib.sha256(), "sha512": hashlib.sha512()}
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            size += len(chunk)
            for v in h.values():
                v.update(chunk)
    return size, {k: v.hexdigest() for k, v in h.items()}


def _ver_tuple(v: str):
    parts = []
    for x in re.split(r"[.\-:]", v):
        m = re.match(r"(\d+)", x)
        parts.append(int(m.group(1)) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def apply_firmware_bounds(deps: str, cfg: dict) -> str:
    """把 Depends 里的纯 firmware 约束与配置区间取交集，并统一补齐上下界。"""
    ios_min, ios_max = cfg.get("ios_min"), cfg.get("ios_max_exclusive")
    if not ios_min and not ios_max:
        return deps
    lo = (_ver_tuple(ios_min), ios_min) if ios_min else None
    hi = (_ver_tuple(ios_max), ios_max) if ios_max else None

    clauses = [c.strip() for c in deps.split(",") if c.strip()]
    keep = []
    for c in clauses:
        # 含 | 的备选依赖原样保留，避免误删 org.swift.libswift 这类备选
        if "|" in c or not c.lower().startswith("firmware"):
            keep.append(c)
            continue
        for op, ver in re.findall(r"(>>|>=|<=|<<|>|<)\s*([0-9][0-9A-Za-z.\-+]*)", c):
            t = _ver_tuple(ver)
            if op in (">=", ">"):
                if lo is None or t > lo[0]:
                    lo = (t, ver)
            elif op in ("<<", "<", "<="):
                if hi is None or t < hi[0]:
                    hi = (t, ver)

    extra = []
    if lo is not None:
        extra.append(f"firmware (>= {lo[1]})")
    if hi is not None:
        extra.append(f"firmware (<< {hi[1]})")
    return ", ".join(keep + extra)


def build_entry(deb: Path, cfg: dict, warn):
    raw, raw_order = parse_control(read_control(deb))

    pkg, ver, arch = raw.get("package"), raw.get("version"), raw.get("architecture")
    if not pkg or not ver or not arch:
        warn(f"跳过 {deb.name}: control 缺少 Package/Version/Architecture")
        return None

    allowed = cfg.get("filter_architectures")
    if allowed and arch not in allowed:
        warn(f"跳过 {deb.name}: Architecture {arch} 不在支持列表 {allowed}")
        return None

    fields: dict[str, str] = {}
    order: list[str] = []
    for lk in raw_order:
        if lk in DROP_KEYS:
            continue
        fields[lk] = raw[lk]
        order.append(lk)

    def setf(key: str, val: str):
        lk = key.lower()
        if lk not in fields:
            order.append(lk)
        fields[lk] = val

    if "name" not in fields:
        setf("Name", pkg)
    if cfg.get("force_section"):
        setf("Section", cfg["force_section"])
    elif "section" not in fields:
        setf("Section", "Tweaks")
    if "description" not in fields:
        setf("Description", "No description provided.")
    if "author" not in fields:
        setf("Author", raw.get("maintainer") or cfg.get("maintainer", "Unknown <unknown@example.com>"))
    if "maintainer" not in fields:
        setf("Maintainer", fields["author"] if "author" in fields else cfg.get("maintainer", "Unknown <unknown@example.com>"))

    # 固件兼容区间：把纯 firmware 约束与 ios_min / ios_max_exclusive 取交集
    if cfg.get("ios_min") or cfg.get("ios_max_exclusive"):
        setf("Depends", apply_firmware_bounds(fields.get("depends", ""), cfg))

    # 相对路径的展示资源转成绝对 URL（需在 repo.config.json 里填 base_url）
    base = (cfg.get("base_url") or "").rstrip("/")
    if base:
        for key in ("depiction", "sileodepiction", "icon", "header"):
            v = fields.get(key)
            if v and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", v) and not v.startswith("//"):
                fields[key] = f"{base}/{v.lstrip('/')}"

    # 单包字段覆盖：repo.config.json 的 overrides[package][字段] = 值
    for key, val in (cfg.get("overrides") or {}).get(pkg, {}).items():
        setf(key, str(val))

    size, digests = hash_file(deb)
    setf("Filename", urllib.parse.quote("debs/" + deb.name, safe="/"))
    setf("Size", str(size))
    setf("SHA256", digests["sha256"])
    setf("SHA512", digests["sha512"])
    setf("MD5sum", digests["md5"])

    out_order = [k.lower() for k in ORDER if k.lower() in fields]
    seen = set(out_order)
    for lk in order:
        if lk not in seen:
            out_order.append(lk)
            seen.add(lk)

    return {
        "fields": fields,
        "order": out_order,
        "package": pkg,
        "version": ver,
        "arch": arch,
        "arxiv": deb.name,
    }


def render_entry(e: dict) -> str:
    lines = []
    for lk in e["order"]:
        name = CANON.get(lk, lk)
        val = e["fields"][lk]
        first, *rest = val.split("\n")
        lines.append(f"{name}: {first}".rstrip())
        lines.extend(rest)  # 续行本身已带前导空格
    return "\n".join(lines)


# ---------- 压缩 / Release ----------

def gzip_bytes(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as gz:
        gz.write(data)
    return buf.getvalue()


def build_variants(packages: bytes) -> dict[str, bytes]:
    return {
        "Packages": packages,
        "Packages.gz": gzip_bytes(packages),
        "Packages.bz2": bz2.compress(packages, 9),
        "Packages.xz": lzma.compress(packages, format=lzma.FORMAT_XZ, preset=9),
    }


def build_release(cfg: dict, variants: dict[str, bytes]) -> str:
    def block(algo: str) -> str:
        return "\n".join(
            f" {hashlib.new(algo, data).hexdigest()} {len(data)} {name}"
            for name, data in variants.items()
        )

    archs = cfg.get("architectures") or ["iphoneos-arm64", "iphoneos-arm"]
    parts = [
        f"Origin: {cfg.get('origin') or cfg.get('name', 'Repo')}",
        f"Label: {cfg.get('label') or cfg.get('name', 'Repo')}",
        f"Suite: {cfg.get('suite', 'stable')}",
        f"Version: {cfg.get('version', '1.0')}",
        f"Codename: {cfg.get('codename', 'ios')}",
        f"Architectures: {' '.join(archs)}",
        "Components: main",
        f"Description: {cfg.get('description', '')}",
        f"Date: {formatdate(usegmt=False)}",
        "MD5Sum:",
        block("md5"),
        "SHA256:",
        block("sha256"),
        "SHA512:",
        block("sha512"),
    ]
    return "\n".join(parts) + "\n"


# ---------- 落地页 ----------

def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1048576:.2f} MB"


SECTION_ZH = {
    "Tweaks": "插件", "Themes": "主题", "Theme": "主题",
    "Utilities": "工具", "Utility": "工具", "System": "系统",
    "Development": "开发", "Widgets": "小组件", "Wallpaper": "壁纸",
    "Networking": "网络", "Security": "安全", "Terminal": "终端",
    "Applications": "应用", "Sound": "音效", "Multimedia": "多媒体",
    "Fonts": "字体", "Keyboards": "键盘", "Addons": "扩展",
    "Packaging": "打包", "Text Editors": "文本编辑", "Toys": "娱乐",
}


def section_zh(sec: str) -> str:
    return SECTION_ZH.get(sec, sec)


def render_categories(entries: list[dict]) -> str:
    counts: dict[str, int] = {}
    for e in entries:
        sec = e["fields"].get("section", "Tweaks")
        counts[sec] = counts.get(sec, 0) + 1
    chips = [f'<button type="button" class="chip active" data-filter="*">全部 <span>{len(entries)}</span></button>']
    for sec, n in counts.items():
        chips.append(
            f'<button type="button" class="chip" data-filter="{esc(sec)}">'
            f'{esc(section_zh(sec))} <span>{n}</span></button>'
        )
    return "\n".join(chips)


def render_cards(entries: list[dict]) -> str:
    cards = []
    for e in entries:
        f = e["fields"]
        pkg = e["package"]
        name = f.get("name", pkg)
        sec = f.get("section", "Tweaks")
        desc = (f.get("description") or "").split("\n")[0]
        fname = f.get("filename", "")
        link = ""
        if f.get("depiction", "").startswith(("http://", "https://")):
            link = f'<a class="dl" href="{esc(f["depiction"])}" target="_blank" rel="noopener">详情页</a>'
        size_txt = human_size(int(f.get("size", 0)))
        initial = (name.strip() or pkg)[0].upper()
        cards.append(
            f'<article class="pkg glass" id="{esc(pkg)}" data-section="{esc(sec)}">'
            f'<div class="pkg-top">'
            f'<div class="pkg-ico" aria-hidden="true">{esc(initial)}</div>'
            f'<div class="pkg-title"><h3>{esc(name)}</h3>'
            f'<code class="pkg-id">{esc(pkg)}</code></div>'
            f'<span class="ver glass-pill">v{esc(e["version"])}</span>'
            f'</div>'
            f'<p class="pkg-desc">{esc(desc)}</p>'
            f'<div class="pkg-meta">'
            f'<span class="tag">{esc(section_zh(sec))}</span>'
            f'<span class="tag mono">{esc(e["arch"])}</span>'
            f'<span class="tag">{esc(size_txt)}</span>'
            f'</div>'
            f'<div class="pkg-foot">'
            f'<a class="btn primary small" href="sileo://package/{esc(pkg)}">在 Sileo 打开</a>'
            f'<div class="pkg-links"><a class="dl" href="{esc(fname)}">下载 .deb</a>{link}</div>'
            f'</div>'
            f'</article>'
        )
    return "\n".join(cards) or '<p class="empty glass">还没有软件包，把 .deb 放进 debs/ 再推送一次吧。</p>'


def render_index(cfg: dict, entries: list[dict], total_size: int, last_updated: str):
    tpl = WEB_TEMPLATE.read_text(encoding="utf-8") if WEB_TEMPLATE.exists() else DEFAULT_TEMPLATE
    repl = {
        "REPO_NAME": esc(cfg.get("name", "My Sileo Repo")),
        "REPO_DESCRIPTION": esc(cfg.get("description", "")),
        "REPO_MAINTAINER": esc(cfg.get("maintainer", "")),
        "REPO_HOMEPAGE": esc(cfg.get("homepage", "")),
        "TINT": esc(cfg.get("tint", "#ffcf5c")),
        "PACKAGE_COUNT": str(len(entries)),
        "LAST_UPDATED": esc(last_updated),
        "JAILBREAK": esc(cfg.get("jailbreak", "RootHide")),
        "IOS_RANGE": esc(cfg.get("ios_range", "iOS 15–16")),
        "TOTAL_SIZE": esc(f"{total_size / 1024:.1f} KB" if total_size < 1024 * 1024 else f"{total_size / 1048576:.2f} MB"),
    }
    out = tpl
    for k, v in repl.items():
        out = out.replace("{{" + k + "}}", v)
    out = out.replace("<!--CATEGORIES-->", render_categories(entries))
    return out.replace("<!--PACKAGES-->", render_cards(entries))


DEFAULT_TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{REPO_NAME}}</title>
<style>body{font-family:-apple-system,sans-serif;background:#0f1115;color:#eee;margin:0;padding:24px}a{color:{{TINT}}}</style>
</head><body><main><h1>{{REPO_NAME}}</h1><p>{{REPO_DESCRIPTION}}</p>
<p>插件数量：{{PACKAGE_COUNT}} · 上次更新：{{LAST_UPDATED}} · {{JAILBREAK}} · {{IOS_RANGE}}</p>
<p><a id="add-sileo" href="#">添加到 Sileo</a></p><p><code id="repo-url"></code></p>
<div id="chips"><!--CATEGORIES--></div>
<!--PACKAGES-->
<p>{{REPO_MAINTAINER}}</p></main>
<script>(function(){var b=location.origin+location.pathname.replace(/\\/?$/,'/');document.getElementById('repo-url').textContent=b;document.getElementById('add-sileo').href='sileo://source/'+b;})();</script>
</body></html>
"""


# ---------- 入口 ----------

def main() -> int:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    # GitHub Actions 里没填 base_url 时，自动用 Pages 地址补上
    if not cfg.get("base_url"):
        slug = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in slug:
            owner, name = slug.split("/", 1)
            cfg["base_url"] = f"https://{owner}.github.io/{name}"

    def warn(msg: str):
        print("WARN:", msg, file=sys.stderr)

    entries = []
    if DEB_DIR.is_dir():
        for deb in sorted(DEB_DIR.glob("*.deb")):
            try:
                e = build_entry(deb, cfg, warn)
            except Exception as exc:  # noqa: BLE001
                warn(f"处理 {deb.name} 失败: {exc}")
                continue
            if e:
                entries.append(e)

    entries.sort(key=lambda e: (e["package"].lower(), e["version"].lower()))
    stanzas = [render_entry(e) for e in entries]
    packages = ("\n\n".join(stanzas) + "\n").encode("utf-8") if stanzas else b""
    variants = build_variants(packages)
    release = build_release(cfg, variants)

    if SITE_DIR.exists():
        shutil.rmtree(SITE_DIR)
    SITE_DIR.mkdir(parents=True)

    if DEB_DIR.is_dir():
        shutil.copytree(DEB_DIR, SITE_DIR / "debs")
    else:
        (SITE_DIR / "debs").mkdir()

    for extra in ("depictions", "assets", "CNAME", "CydiaIcon.png", "icon.png", "banner.png"):
        p = ROOT / extra
        if p.is_dir():
            shutil.copytree(p, SITE_DIR / p.name)
        elif p.is_file():
            shutil.copy2(p, SITE_DIR / p.name)

    for name, data in variants.items():
        (SITE_DIR / name).write_bytes(data)
    (SITE_DIR / "Release").write_text(release, encoding="utf-8")
    (SITE_DIR / ".nojekyll").write_text("")

    total_size = sum(int(e["fields"]["size"]) for e in entries)
    last_updated = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    (SITE_DIR / "index.html").write_text(render_index(cfg, entries, total_size, last_updated), encoding="utf-8")

    print(f"已生成 {len(entries)} 个软件包 -> {SITE_DIR}")
    for e in entries:
        print(f"  - {e['package']} {e['version']} ({e['arch']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
