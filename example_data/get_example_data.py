"""Download the example force map from the release ``example-data`` and verify its checksum."""

from __future__ import annotations

import hashlib
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAP = "02_CTLR-data-2021.05.27-16.42.59.150.jpk-force-map"
SHA256 = "84f0f04fe58cb14021d1d66a8b17ad27f7be88fd76d982b7ec5c3e69ad3e69be"
URL = f"https://github.com/jarogumulec/AFMigo/releases/download/example-data/{MAP}"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    target = HERE / MAP
    if target.exists() and sha256(target) == SHA256:
        print(f"{MAP} already present")
        return
    print(f"Downloading {MAP} (55 MB) …")
    urllib.request.urlretrieve(URL, target)
    if sha256(target) != SHA256:
        target.unlink()
        raise SystemExit("Checksum mismatch; download removed")
    print(f"Saved {target}")


if __name__ == "__main__":
    main()
