"""Install Pycord from the GitHub archive of pull request 3159.

The archive at this commit has two problems:
- It has no git data, so setuptools-scm cannot find the version. Give the version.
- pyproject.toml does not list the packages discord.voice.packets, discord.voice.receive
  and discord.voice.utils. Without them, "import discord" fails. Add them.

Run this script with the Python of the venv. It uses only the standard library.
Usage: python install_pycord.py [--url URL] [--work DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

COMMIT = "10a5e8cf13bd8db21f95baf62cf866056d1e1091"
URL = f"https://github.com/Pycord-Development/pycord/archive/{COMMIT}.zip"
VERSION = "2.8.1.dev3159"
MISSING = ("discord.voice.packets", "discord.voice.receive", "discord.voice.utils")
PROJECT = Path(__file__).resolve().parents[2]


def marker() -> Path:
    """A file in the venv that tells that this commit is installed."""
    return Path(sys.prefix) / f"pycord-{COMMIT[:12]}.installed"


def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    part.replace(target)


def patch(pyproject: Path) -> bool:
    """Add the missing voice packages to the package list. Return True if the file changed."""
    text = pyproject.read_text(encoding="utf-8")
    match = re.search(r"packages\s*=\s*\[(.*?)\]", text, re.S)
    if match is None:
        raise SystemExit("pyproject.toml of Pycord has no package list")
    body = match.group(1)
    add = [name for name in MISSING if f'"{name}"' not in body]
    if not add:
        return False
    new_body = body.rstrip() + "".join(f'\n    "{name}",' for name in add) + "\n"
    pyproject.write_text(text[:match.start(1)] + new_body + text[match.end(1):], encoding="utf-8")
    return True


def install(url: str = URL, work: Path | None = None, python: Path = Path(sys.executable)) -> int:
    done = marker()
    if done.is_file():
        return 0
    work = work or PROJECT / ".local_assets" / "pycord"
    archive = work / f"pycord-{COMMIT}.zip"
    if not archive.is_file():
        print(f"Download {url}")
        download(url, archive)
    print(f"Archive SHA-256 {hashlib.sha256(archive.read_bytes()).hexdigest()}")
    source = work / "source"
    shutil.rmtree(source, ignore_errors=True)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(source)
    roots = [p for p in source.iterdir() if p.is_dir()]
    if len(roots) != 1 or not (roots[0] / "pyproject.toml").is_file():
        raise SystemExit("the Pycord archive has an unexpected layout")
    root = roots[0]
    if patch(root / "pyproject.toml"):
        print("Added the voice packages to the package list of Pycord")
    env = {**os.environ, "SETUPTOOLS_SCM_PRETEND_VERSION_FOR_PY_CORD": VERSION}
    result = subprocess.run([str(python), "-m", "pip", "install", "--quiet", str(root)], env=env)
    if result.returncode != 0:
        return result.returncode
    for stale in done.parent.glob("pycord-*.installed"):
        stale.unlink()
    done.write_text(url + "\n", encoding="utf-8")
    shutil.rmtree(source, ignore_errors=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the pinned Pycord archive.")
    parser.add_argument("--url", default=URL)
    parser.add_argument("--work", type=Path, default=None)
    args = parser.parse_args(argv)
    return install(args.url, args.work)


if __name__ == "__main__":
    sys.exit(main())
