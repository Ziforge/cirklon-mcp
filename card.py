"""SD card helpers: find the Cirklon card, copy files to it, back it up."""

import hashlib
import shutil
import subprocess
import time
from pathlib import Path

CIRKLON_EXTS = {".CKS", ".CKI", ".CKC", ".SYX"}
SKIP = {".Spotlight-V100", ".fseventsd", ".Trashes", ".TemporaryItems"}


def find_card(name=None):
    """The mounted volume to use: `name` if given, else one named CIRKLON, else one holding Cirklon files."""
    volumes = [v for v in Path("/Volumes").iterdir() if v.is_dir()]
    if name:
        v = Path("/Volumes") / name
        if not v.is_dir():
            raise ValueError(f"/Volumes/{name} is not mounted")
        return v
    for v in volumes:
        if v.name == "CIRKLON":
            return v
    for v in volumes:
        try:
            if any(f.suffix.upper() in CIRKLON_EXTS for f in v.iterdir()):
                return v
        except OSError:
            continue
    raise ValueError("No Cirklon card mounted. Put the card in the reader, or pass its volume name.")


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_files(paths, card, folder=""):
    """Copy files to the card (optionally into a folder), verify each copy, remove macOS ._ files."""
    dest_dir = card / folder if folder else card
    dest_dir.mkdir(parents=True, exist_ok=True)
    done = []
    for p in map(Path, paths):
        if not p.is_file():
            raise ValueError(f"{p} is not a file")
        dest = dest_dir / p.name
        shutil.copyfile(p, dest)
        if _md5(p) != _md5(dest):
            raise RuntimeError(f"copy of {p.name} does not match the original")
        done.append(dest)
    subprocess.run(["dot_clean", "-m", str(card)], capture_output=True)
    return done


def backup(card, dest_root):
    """Copy the whole card into dest_root/<card>_<timestamp>/ and verify every file."""
    dest = Path(dest_root) / f"{card.name}_{time.strftime('%Y-%m-%d_%H%M')}"
    count = 0
    lines = []
    for src in sorted(card.rglob("*")):
        rel = src.relative_to(card)
        if rel.parts and (rel.parts[0] in SKIP or src.name.startswith("._")):
            continue
        if src.is_file():
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            digest = _md5(src)
            if digest != _md5(out):
                raise RuntimeError(f"backup of {rel} does not match the card")
            lines.append(f"{digest} {rel}")
            count += 1
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "checksums.md5").write_text("\n".join(lines) + "\n")
    return dest, count


def eject(card):
    r = subprocess.run(["diskutil", "eject", str(card)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or r.stdout.strip())
    return r.stdout.strip()
