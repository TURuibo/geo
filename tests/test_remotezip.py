import io
import zipfile

import pytest

from annual import remotezip


class FakeResponse:
    def __init__(self, status_code, content):
        self.status_code, self.content = status_code, content


class FakeSession:
    """Serves byte ranges of one in-memory file and counts the bytes handed out."""

    def __init__(self, blob: bytes):
        self.blob, self.served, self.requests = blob, 0, 0

    def get(self, url, headers, timeout):
        first, last = (int(x) for x in headers["Range"].removeprefix("bytes=").split("-"))
        self.requests += 1
        self.served += last - first + 1
        return FakeResponse(206, self.blob[first : last + 1])


@pytest.fixture
def archive():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(300):
            zf.writestr(f"55600{i:05d}_2024-12-31.zip", (f"report {i} " * 400).encode())
        zf.writestr("stored.txt", b"kept as is", compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def test_directory_and_one_member_without_downloading_the_archive(archive, monkeypatch):
    monkeypatch.setattr(remotezip, "TAIL", 4096)  # smaller than the directory, to exercise the extension
    session = FakeSession(archive)
    infos, fetched = remotezip.list_members(session, "http://x/a.zip", len(archive))
    assert len(infos) == 301 and fetched == session.served
    target = next(i for i in infos if i.filename == "5560000123_2024-12-31.zip")
    data = remotezip.read_member(session, "http://x/a.zip", len(archive), target)
    assert data == ("report 123 " * 400).encode()
    assert session.served < len(archive)


def test_stored_member_and_entry_fields(archive):
    session = FakeSession(archive)
    infos, _ = remotezip.list_members(session, "http://x/a.zip", len(archive))
    info = next(i for i in infos if i.filename == "stored.txt")
    data = remotezip.read_entry(
        session, "http://x/a.zip", len(archive), name=info.filename, header_offset=info.header_offset,
        compress_size=info.compress_size, compress_type=info.compress_type, crc=info.CRC,
    )
    assert data == b"kept as is"


def test_wrong_checksum_is_refused(archive):
    session = FakeSession(archive)
    infos, _ = remotezip.list_members(session, "http://x/a.zip", len(archive))
    info = infos[0]
    with pytest.raises(remotezip.RangeError):
        remotezip.read_entry(
            session, "http://x/a.zip", len(archive), name=info.filename, header_offset=info.header_offset,
            compress_size=info.compress_size, compress_type=info.compress_type, crc=info.CRC ^ 1,
        )


def test_server_that_ignores_ranges_is_refused(monkeypatch):
    class Whole(FakeSession):
        def get(self, url, headers, timeout):
            return FakeResponse(200, self.blob)

    monkeypatch.setattr(remotezip.time, "sleep", lambda _s: None)
    with pytest.raises(remotezip.RangeError):
        remotezip.fetch_range(Whole(b"x" * 100), "http://x/a.zip", 0, 9)
