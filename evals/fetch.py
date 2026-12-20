#!/usr/bin/env python3
"""Download the pinned eval corpora into ~/.cache/t3-semantic-search/evals (not stored in the repo)."""
import hashlib, io, json, os, sys, tarfile, urllib.request, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("T3_SEMANTIC_SEARCH_EVALS", Path(os.environ.get("T3_SEMANTIC_SEARCH_CACHE", Path.home() / ".cache/t3-semantic-search")) / "evals")).resolve()


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "eval-fetch/1.0"})
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read()


def fetch(name, spec):
    target = ROOT / name
    if target.exists():
        return
    print("fetching", name, flush=True)
    data = get(spec["url"])
    digest = hashlib.sha256(data).hexdigest()
    if "sha256" in spec and digest != spec["sha256"]:
        sys.exit(f"{name}: checksum mismatch, got {digest}")
    part = ROOT / (name + ".part")
    part.mkdir(parents=True, exist_ok=True)
    if spec["kind"] == "tar":
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for member in archive.getmembers():
                path = member.name.split("/", 1)[-1]
                if member.isfile() and any(path.startswith(p) for p in spec.get("only", [""])):
                    out = part / path
                    if not out.resolve().is_relative_to(part.resolve()):
                        sys.exit(f"{name}: unsafe path {path}")
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(archive.extractfile(member).read())
    elif spec["kind"] == "zip":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            member = next(m for m in archive.namelist() if m.endswith("/" + spec["member"]))
            (part / spec["member"]).write_bytes(archive.read(member))
    else:
        (part / spec["member"]).write_bytes(data)
    part.rename(target)
    if "sha256" not in spec:
        print(f'  add "sha256": "{digest}"')


if __name__ == "__main__":
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, spec in json.loads((HERE / "corpora.json").read_text()).items():
        fetch(name, spec)
    print("corpora in", ROOT)
