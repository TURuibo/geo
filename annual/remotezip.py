"""Read members of a remote zip file with HTTP range requests.

Only the central directory and the wanted members are downloaded, so a few reports can be
taken out of a 100 MB archive without fetching the rest.
"""

from __future__ import annotations

import io
import struct
import time
import zipfile
import zlib

import requests

TAIL = 1 << 18  # fetched up front: holds the end record and, usually, the whole directory
SLACK = 256  # room for a local header whose extra field is longer than the directory says


class RangeError(RuntimeError):
    pass


def fetch_range(session: requests.Session, url: str, first: int, last: int) -> bytes:
    """Bytes ``first``..``last`` (inclusive) of ``url``, retried on short or failed reads."""
    error: Exception | None = None
    for attempt in range(6):
        try:
            r = session.get(url, headers={"Range": f"bytes={first}-{last}"}, timeout=(20, 180))
            if r.status_code == 206 and len(r.content) == last - first + 1:
                return r.content
            error = RangeError(f"HTTP {r.status_code}, {len(r.content)} bytes for {first}-{last} of {url}")
        except requests.RequestException as e:
            error = e
        time.sleep(min(30, 2 * (attempt + 1)))
    raise RangeError(str(error))


class _Tail:
    """The minimal file object ``zipfile`` needs to read a central directory remotely."""

    def __init__(self, session: requests.Session, url: str, size: int):
        self.session, self.url, self.size = session, url, size
        self.pos = 0
        self.fetched = 0
        self.start = max(0, size - TAIL)
        self.cache = self._get(self.start, size - 1)

    def _get(self, first: int, last: int) -> bytes:
        data = fetch_range(self.session, self.url, first, last)
        self.fetched += len(data)
        return data

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.pos = offset if whence == io.SEEK_SET else self.pos + offset if whence == io.SEEK_CUR else self.size + offset
        return self.pos

    def read(self, n: int = -1) -> bytes:
        if n < 0:
            n = self.size - self.pos
        n = max(0, min(n, self.size - self.pos))
        if n == 0:
            return b""
        first, last = self.pos, self.pos + n - 1
        if first < self.start:  # the directory is larger than the tail: pull the gap once
            self.cache = self._get(first, self.start - 1) + self.cache
            self.start = first
        self.pos += n
        return self.cache[first - self.start : last - self.start + 1]


def list_members(session: requests.Session, url: str, size: int) -> tuple[list[zipfile.ZipInfo], int]:
    """The archive's directory entries and the number of bytes downloaded to get them."""
    tail = _Tail(session, url, size)
    with zipfile.ZipFile(tail) as zf:  # type: ignore[arg-type]
        return zf.infolist(), tail.fetched


def read_entry(
    session: requests.Session,
    url: str,
    size: int,
    *,
    name: str,
    header_offset: int,
    compress_size: int,
    compress_type: int,
    crc: int,
    extra_len: int = 0,
) -> bytes:
    """Download and decompress one member, located by its directory entry."""
    first = header_offset
    last = min(size - 1, first + 30 + len(name.encode("utf-8")) + extra_len + compress_size + SLACK - 1)
    blob = fetch_range(session, url, first, last)
    if blob[:4] != b"PK\x03\x04":
        raise RangeError(f"no local header at {first} in {url}")
    n, m = struct.unpack("<HH", blob[26:30])
    start = 30 + n + m
    if start + compress_size > len(blob):
        blob += fetch_range(session, url, last + 1, first + start + compress_size - 1)
    data = blob[start : start + compress_size]
    if compress_type == zipfile.ZIP_DEFLATED:
        data = zlib.decompressobj(-15).decompress(data)
    elif compress_type != zipfile.ZIP_STORED:
        raise RangeError(f"unsupported compression {compress_type} for {name}")
    if zlib.crc32(data) != crc:
        raise RangeError(f"checksum mismatch for {name} in {url}")
    return data


def read_member(session: requests.Session, url: str, size: int, info: zipfile.ZipInfo) -> bytes:
    """Download and decompress one member, given its ``ZipInfo``."""
    return read_entry(
        session,
        url,
        size,
        name=info.orig_filename,
        header_offset=info.header_offset,
        compress_size=info.compress_size,
        compress_type=info.compress_type,
        crc=info.CRC,
        extra_len=len(info.extra),
    )
