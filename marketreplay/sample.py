"""Pinned CC BY 4.0 capture. Download only when the sample command is requested."""

from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen

CREDIT = "Polymarket L2 Order Book Capture (ithiria894)"
SOURCE = "https://huggingface.co/datasets/ithiria894/polymarket-l2-orderbook"
REVISION = "16f1ba8d8073d4eba275d75d71d81392d3e9e7c7"
ASSET = "39540953758353365571210002457628064462142011276683976789661774341727021661957"
DIGESTS = {
    "books": "3ee22b0e2f6f72d8f81e19182daeb5df380b60b513efe5de2711cdbb1195b458",
    "price_changes": "3dd9dc8cc6608f7867154607054f74ae50dddcc1284a9a53e8039a2c63fe62fa",
}


def sample_file(cache: Path, table: str) -> Path:
    """Check both fresh and cached files against the publisher's SHA-256."""
    digest = DIGESTS[table]
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"crypto_2026-07-14T12_{table}.parquet"
    if path.exists():
        with path.open("rb") as f:
            if file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError(f"Checksum mismatch for {path}. Use a fresh --cache.")
        return path

    print(f"Downloading {path.name}", flush=True)
    url = f"{SOURCE}/resolve/{REVISION}/sample/{path.name}"
    with TemporaryDirectory(dir=cache) as tmp:
        pending = Path(tmp) / path.name
        with urlopen(url, timeout=120) as response, pending.open("w+b") as f:
            copyfileobj(response, f)
            f.seek(0)
            if file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError(f"Checksum mismatch for {path.name}")
        pending.rename(path)
    return path
