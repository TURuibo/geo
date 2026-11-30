"""Download the two weekly bulk files into ``data/raw``.

Bolagsverket publishes only the latest week. If its download host does not answer, the
newest snapshot in the community archive on Hugging Face (``krafs/bolagsverket-arkiv``,
unmodified copies of the weekly files) is used instead, and the manifest records which
source and which publication date each file came from.

Usage: python -m companies.fetch [--raw-dir data/raw] [--source auto|official|archive]
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import requests

USER_AGENT = "company-base-table/0.1 (weekly open-data download)"
TIMEOUT = (20, 120)
MAX_STALLS = 3  # consecutive attempts without progress before giving up

OFFICIAL_URLS = {
    "bolagsverket": os.environ.get(
        "BOLAGSVERKET_BULK_URL",
        "https://vardefulla-datamangder.bolagsverket.se/bolagsverket/bolagsverket_bulkfil.zip",
    ),
    "scb": os.environ.get(
        "SCB_BULK_URL",
        "https://vardefulla-datamangder.bolagsverket.se/scb/scb_bulkfil.zip",
    ),
}
ARCHIVE_REPO = "krafs/bolagsverket-arkiv"
ARCHIVE_API = f"https://huggingface.co/api/datasets/{ARCHIVE_REPO}"
ARCHIVE_FILE = f"https://huggingface.co/datasets/{ARCHIVE_REPO}/resolve/main/{{path}}"
ARCHIVE_PATH = re.compile(r"^ra/(bolagsverket|scb)_bulkfil/(\d{4}-\d{2}-\d{2})/\1_bulkfil\.zip$")

MANIFEST = "manifest.json"


class FetchError(RuntimeError):
    pass


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _download(session: requests.Session, url: str, dest: Path) -> dict:
    """Download ``url`` to ``dest``, resuming a broken transfer where it stopped.

    Gives up after ``MAX_STALLS`` attempts in a row that add no bytes. Returns the size,
    sha256 and the Last-Modified date.
    """
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.unlink(missing_ok=True)
    validator = last_modified = None
    stalls, error = 0, None
    while stalls < MAX_STALLS:
        offset = tmp.stat().st_size if tmp.exists() else 0
        headers = {"Range": f"bytes={offset}-", "If-Range": validator} if offset and validator else {}
        try:
            with session.get(url, stream=True, timeout=TIMEOUT, headers=headers) as r:
                if r.status_code not in (200, 206):
                    raise FetchError(f"HTTP {r.status_code} from {url}: {r.text[:80].strip()!r}")
                if "text/html" in r.headers.get("Content-Type", ""):
                    raise FetchError(f"{url} returned a web page, not the file")
                validator = r.headers.get("ETag") or r.headers.get("Last-Modified")
                last_modified = r.headers.get("Last-Modified") or last_modified
                # 206 continues the partial file; 200 is the whole file from the start
                with open(tmp, "ab" if r.status_code == 206 else "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            break
        except (FetchError, requests.RequestException) as e:
            error = e
            size = tmp.stat().st_size if tmp.exists() else 0
            stalls = 0 if size > offset else stalls + 1
            time.sleep(5)
    else:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"gave up on {url}: {error}")

    try:
        with zipfile.ZipFile(tmp) as zf:
            has_txt = any(m.filename.lower().endswith(".txt") for m in zf.infolist())
    except zipfile.BadZipFile:
        has_txt = False
    if not has_txt:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"{url}: not a zip file with a .txt member")
    tmp.replace(dest)
    published = None
    if last_modified:
        published = email.utils.parsedate_to_datetime(last_modified).date().isoformat()
    return {"bytes": dest.stat().st_size, "sha256": _sha256(dest), "last_modified": published}


def fetch_official(session: requests.Session, dataset: str, raw_dir: Path) -> dict:
    url = OFFICIAL_URLS[dataset]
    tmp = raw_dir / f"{dataset}_bulkfil_download.zip"
    try:
        info = _download(session, url, tmp)
    except FetchError as e:
        raise FetchError(f"official source failed: {e}") from e
    snapshot = info.pop("last_modified") or dt.date.today().isoformat()
    dest = raw_dir / f"{dataset}_bulkfil_{snapshot}.zip"
    tmp.replace(dest)
    return {"file": dest.name, "source": "official", "url": url, "snapshot_date": snapshot, **info}


def latest_in_archive(session: requests.Session) -> dict[str, tuple[str, str]]:
    """``{dataset: (snapshot date, path in the archive)}`` for the newest snapshots."""
    r = session.get(ARCHIVE_API, timeout=TIMEOUT)
    r.raise_for_status()
    latest: dict[str, tuple[str, str]] = {}
    for sibling in r.json().get("siblings", []):
        m = ARCHIVE_PATH.match(sibling.get("rfilename", ""))
        if m and (m[1] not in latest or m[2] > latest[m[1]][0]):
            latest[m[1]] = (m[2], m[0])
    return latest


def fetch_archive(session: requests.Session, dataset: str, raw_dir: Path) -> dict:
    latest = latest_in_archive(session)
    if dataset not in latest:
        raise FetchError(f"no {dataset} snapshot found in {ARCHIVE_REPO}")
    snapshot, path = latest[dataset]
    url = ARCHIVE_FILE.format(path=path)
    dest = raw_dir / f"{dataset}_bulkfil_{snapshot}.zip"
    info = _download(session, url, dest)
    info.pop("last_modified")
    return {"file": dest.name, "source": "archive", "url": url, "snapshot_date": snapshot, **info}


def fetch(raw_dir: Path, source: str = "auto") -> dict:
    raw_dir.mkdir(parents=True, exist_ok=True)
    session = _session()
    manifest: dict = {"fetched_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "datasets": {}}
    for dataset in OFFICIAL_URLS:
        entry = None
        if source in ("auto", "official"):
            try:
                entry = fetch_official(session, dataset, raw_dir)
            except FetchError as e:
                if source == "official":
                    raise
                print(f"[{dataset}] {e}", file=sys.stderr)
                print(f"[{dataset}] falling back to the archive {ARCHIVE_REPO}", file=sys.stderr)
        if entry is None:
            entry = fetch_archive(session, dataset, raw_dir)
        manifest["datasets"][dataset] = entry
        print(
            f"[{dataset}] {entry['file']}  {entry['bytes'] / 1e6:.1f} MB  "
            f"source={entry['source']}  published={entry['snapshot_date']}"
        )
    (raw_dir / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    p.add_argument("--source", choices=("auto", "official", "archive"), default="auto")
    args = p.parse_args()
    fetch(args.raw_dir, args.source)


if __name__ == "__main__":
    main()
