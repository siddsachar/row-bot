"""A chat's pictures, sound and videos, read only as far as they are shown: a player gets the parts it plays, a small
picture is made once, and a long list of files opens no file's record again after a start. What was checked on every
read still is: the sign-in, the file's content, and whose address it is."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import io
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation, _jpeg, _upload
from tests.subsystem.client_protocol.test_protocol_application import _client, _remote_client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

MB = 1024 * 1024
VIDEO = b"\x00\x00\x00\x18ftypmp42" + os.urandom(3 * MB)


class _Counted(io.BufferedReader):
    def __init__(self, source, path: Path, seen) -> None:
        super().__init__(source.detach())
        self._path, self._seen = path, seen

    def _count(self, size: int) -> None:
        if self._path.suffix == ".bin":
            self._seen.file_bytes += size
            self._seen.largest = max(self._seen.largest, size)
            self._seen.on_read()

    def read(self, size=-1):
        data = super().read(size)
        self._count(len(data))
        return data

    def readinto(self, buffer):
        size = super().readinto(buffer)
        self._count(size)
        return size


@pytest.fixture
def reads(monkeypatch):
    """What is read from the chat's folder: the files' own bytes, the largest read of them, records opened."""
    from row_bot.application import attachments

    seen = SimpleNamespace(file_bytes=0, largest=0, records=0, on_read=lambda: None)
    real = attachments._open

    def counted(root, path):
        seen.records += path.suffix == ".json" and path.name.startswith("attachment_")
        return _Counted(real(root, path), path, seen)

    monkeypatch.setattr(attachments, "_open", counted)

    def reset() -> None:
        seen.file_bytes = seen.largest = seen.records = 0

    seen.reset = reset
    return seen


def _address(client, headers, reference: str, **params) -> str:
    made = client.post(f"/api/v1/attachments/{reference}/frame", params=params, headers=headers)
    assert made.status_code == 200, made.text
    return made.json()["frame_url"]


def _film(conversation: str, name: str = "clip.mp4") -> str:
    from row_bot.application.attachments import register_attachment

    return register_attachment(conversation, name, VIDEO)["attachment_ref"]


def _stored(reference: str) -> Path:
    from row_bot import threads

    conversation, name = reference.split(":")
    return Path(threads._MEDIA_DIR) / conversation / f"attachment_{name}.bin"


def _changed(path: Path) -> None:
    """Another file's bytes, as many of them, a while later."""
    info = path.stat()
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))


def _settled(path: Path) -> None:
    """Written a while ago, as a file shown again usually is."""
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns - 3600 * 1_000_000_000))


def test_a_part_of_a_file_is_sent_alone_and_reads_no_more_than_that(service, reads):
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _film(_conversation(client, headers))
        _settled(_stored(reference))
        url, size = f"/api/v1/attachments/{reference}", len(VIDEO)

        whole = client.get(url, headers=headers)
        assert whole.status_code == 200 and whole.content == VIDEO
        assert whole.headers["content-length"] == str(size) and whole.headers["accept-ranges"] == "bytes"

        reads.reset()
        for asked, start, end in (("bytes=0-1", 0, 2), (f"bytes=2000000-{2000000 + 4095}", 2000000, 2004096),
                                  ("bytes=-100", size - 100, size), (f"bytes={size - 5}-{size + 500}", size - 5, size)):
            part = client.get(url, headers={**headers, "Range": asked})
            assert part.status_code == 206, asked
            assert part.content == VIDEO[start:end], asked
            assert part.headers["content-range"] == f"bytes {start}-{end - 1}/{size}"
            assert part.headers["content-length"] == str(end - start)
        # Checked whole once; a seek reads its own part alone.
        assert reads.file_bytes == 2 + 4096 + 100 + 5

        beyond = client.get(url, headers={**headers, "Range": f"bytes={size}-"})
        assert beyond.status_code == 416 and beyond.headers["content-range"] == f"bytes */{size}"
        # A part of another version of the file is never joined to this one; what isn't one range is the whole.
        for asked in ({"Range": "bytes=0-1", "If-Range": '"another"'}, {"Range": "bytes=0-1,5-6"},
                      {"Range": "bytes=9-2"}, {"Range": "lines=1-2"}):
            assert client.get(url, headers={**headers, **asked}).status_code == 200


def test_a_large_file_is_never_in_memory_whole_however_it_is_read(service, reads, tmp_path, monkeypatch):
    from row_bot.application import export_folder

    monkeypatch.setattr(export_folder, "exports_folder", lambda: tmp_path)
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _film(_conversation(client, headers))
        reads.reset()
        assert client.get(f"/api/v1/attachments/{reference}", headers=headers).content == VIDEO
        saved = client.post(f"/api/v1/attachments/{reference}/save", headers=headers)
        assert saved.status_code == 200, saved.text
        assert (tmp_path / saved.json()["file_name"]).read_bytes() == VIDEO
        assert client.get(_address(client, headers, reference), params={"save": ""}).content == VIDEO
        assert reads.largest <= MB // 2


def test_a_player_gets_a_video_from_its_own_address_a_part_at_a_time(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _film(_conversation(client, headers), "my clip.mp4")
        address = _address(client, headers, reference)

        # A player sends no session headers. "From here on" is answered with the next part, so that one playing
        # video never keeps a connection the rest of the window needs.
        got = b""
        while len(got) < len(VIDEO):
            part = client.get(address, headers={"Range": f"bytes={len(got)}-"})
            assert part.status_code == 206 and 0 < len(part.content) <= MB
            assert part.headers["content-range"].endswith(f"/{len(VIDEO)}")
            got += part.content
        assert got == VIDEO
        # An end it names itself is kept (Safari asks so).
        assert client.get(address, headers={"Range": f"bytes=0-{len(VIDEO) - 1}"}).content == VIDEO
        assert part.headers["content-type"] == "video/mp4"
        assert part.headers["cache-control"] == "no-store"
        assert part.headers["x-content-type-options"] == "nosniff"
        assert part.headers["cross-origin-resource-policy"] == "same-origin"
        assert part.headers["content-security-policy"] == "default-src 'none'; sandbox; frame-ancestors 'none'"
        assert part.headers["content-disposition"] == "inline"
        # Its Download link saves it under its name, and goes on where it stopped.
        saved = client.get(address, params={"save": ""}, headers={"Range": "bytes=5-"})
        assert saved.content == VIDEO[5:]
        assert saved.headers["content-disposition"] == "attachment; filename*=UTF-8''my%20clip.mp4"


def test_a_players_address_lasts_while_it_is_played_and_no_longer(service, monkeypatch):
    from row_bot.application import attachment_frames

    with _client(service) as client:
        _, headers = bootstrap(client)
        address = _address(client, headers, _film(_conversation(client, headers)))
        now = [attachment_frames.time.monotonic()]
        monkeypatch.setattr(attachment_frames, "time", SimpleNamespace(monotonic=lambda: now[0]))
        for _ in range(4):  # Paused for hours between two parts, over two days in all.
            now[0] += attachment_frames.MEDIA_SECONDS - 60
            assert client.get(address, headers={"Range": "bytes=0-1"}).status_code == 206
        now[0] += attachment_frames.MEDIA_SECONDS + 60
        assert client.get(address, headers={"Range": "bytes=0-1"}).status_code == 404


def test_another_device_gets_nothing_from_a_players_address(service):
    from fastapi.testclient import TestClient

    from row_bot.access.config import AccessConfig, DeploymentMode
    from row_bot.access.request_context import SessionIdentity
    from row_bot.api.v1.routes import create_client_platform_app

    who = {"identity": SessionIdentity("phone", "phone-session")}
    app = create_client_platform_app(
        service, access_config=AccessConfig(deployment_mode=DeploymentMode.SERVER),
        session_authenticator=lambda scope, provenance: who["identity"],
        choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, headers = bootstrap(client)
        address = _address(client, headers, _film(_conversation(client, headers)))
        assert client.get(address, headers={"Range": "bytes=0-1"}).status_code == 206
        who["identity"] = SessionIdentity("laptop", "laptop-session")
        assert client.get(address, headers={"Range": "bytes=0-1"}).status_code == 404
        who["identity"] = None
        assert client.get(address, headers={"Range": "bytes=0-1"}).status_code == 401


@pytest.mark.parametrize("through", ["download", "player"])
def test_a_download_stops_within_two_seconds_of_its_sign_in_ending(service, reads, monkeypatch, through):
    from row_bot.access import middleware

    client, active = _remote_client(service)
    with client:
        _, headers = bootstrap(client)
        reference = _film(_conversation(client, headers))
        _settled(_stored(reference))
        url = f"/api/v1/attachments/{reference}"
        if through == "player":
            url, headers = _address(client, headers, reference) + "?save", {}
        assert client.get(url, headers=headers).content == VIDEO

        # Half a second goes by with each piece read; the sign-in ends during the third.
        clock, pieces = [1000.0], []

        def on_read() -> None:
            clock[0] += 0.5
            pieces.append(clock[0])
            active["value"] = len(pieces) < 3

        monkeypatch.setattr(middleware, "time", SimpleNamespace(
            **{**vars(middleware.time), "monotonic": lambda: clock[0]}))
        reads.on_read = on_read
        cut = client.get(url, headers=headers)
        assert cut.headers["content-length"] == str(len(VIDEO))  # So the reader sees a failed download.
        assert VIDEO.startswith(cut.content) and len(cut.content) < len(VIDEO)
        assert pieces[-1] - pieces[2] <= 2
        assert client.get(url, headers=headers).status_code == 401


def test_a_file_changed_on_disk_is_refused_however_it_is_asked_for(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        video = _film(conversation)
        picture = _upload(client, headers, conversation, "photo.jpg", _jpeg((600, 400)))
        address = _address(client, headers, video)
        asked = ((f"/api/v1/attachments/{video}", {**headers, "Range": "bytes=0-9"}), (address, {"Range": "bytes=0-9"}),
                 (f"/api/v1/attachments/{video}", headers), (f"/api/v1/attachments/{picture}/thumbnail", headers))
        for reference in (video, picture):
            _settled(_stored(reference))
        for url, sent in asked:
            assert client.get(url, headers=sent).status_code in {200, 206}  # Found good, and remembered.
        for reference in (video, picture):
            _changed(_stored(reference))
        for url, sent in asked:
            refused = client.get(url, headers=sent)
            assert refused.status_code in {404, 409}, (url, refused.status_code)
            assert VIDEO[:10] not in refused.content


def test_a_file_changed_while_it_is_sent_goes_no_further(service, reads):
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _film(_conversation(client, headers))
        _settled(_stored(reference))
        url = f"/api/v1/attachments/{reference}"
        assert client.get(url, headers=headers).content == VIDEO
        pieces = []

        def on_read() -> None:
            pieces.append(1)
            if len(pieces) == 2:
                info = _stored(reference).stat()
                os.utime(_stored(reference), ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))

        reads.on_read = on_read
        cut = client.get(url, headers=headers)
        assert len(cut.content) < len(VIDEO) and len(pieces) == 2


def test_a_small_picture_is_made_once_and_kept_only_for_this_person(service, reads):
    with _client(service) as client:
        _, headers = bootstrap(client)
        reference = _upload(client, headers, _conversation(client, headers), "photo.jpg", _jpeg((1200, 800)))
        url, folder = f"/api/v1/attachments/{reference}/thumbnail", _stored(reference).parent
        first = client.get(url, headers=headers)
        assert first.status_code == 200 and reads.file_bytes > 0

        reads.reset()
        again = client.get(url, headers=headers)
        assert again.content == first.content
        assert reads.file_bytes == 0  # The photo itself isn't read again.

        # The browser keeps it, no shared cache does, and a changed sign-in asks again.
        assert first.headers["cache-control"].startswith("private, max-age=")
        assert "cookie" in first.headers["vary"].lower()
        same = client.get(url, headers={**headers, "If-None-Match": first.headers["etag"]})
        assert same.status_code == 304 and same.content == b""

        from row_bot.application.attachments import remove_attachment

        assert any(first.content == path.read_bytes() for path in folder.rglob("*.png"))
        assert remove_attachment(reference)
        assert not [path for path in folder.rglob("*") if path.is_file()]
        assert client.get(url, headers=headers).status_code == 404


def test_pictures_and_videos_shown_again_wait_for_no_other_files_work(service):
    from row_bot.application import attachments

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        picture = _upload(client, headers, conversation, "photo.jpg", _jpeg((600, 400)))
        video = _film(conversation)
        _settled(_stored(video))
        asked = [(f"/api/v1/attachments/{picture}/thumbnail", 200), (f"/api/v1/attachments/{video}", 206)]
        for url, _ in asked:
            client.get(url, headers=headers)
        answers: list[int] = []
        # Another file is being saved all the while (it holds the files' lock).
        with attachments._LOCK:
            reader = threading.Thread(daemon=True, target=lambda: answers.extend(
                client.get(url, headers={**headers, "Range": "bytes=0-9"}).status_code for url, _ in asked))
            reader.start()
            reader.join(30)
        reader.join(30)
        assert not reader.is_alive()
        assert answers == [status for _, status in asked]


def test_a_long_list_of_files_opens_few_records_after_a_start(service, reads):
    from row_bot.application import attachments

    def started_again() -> None:
        """Nothing this process remembered is left, as after a start."""
        for name, value in vars(attachments).items():
            if name == "_LISTINGS" or hasattr(value, "cache_clear"):
                getattr(value, "cache_clear", getattr(value, "clear", None))()
        reads.reset()

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        kept = [attachments.register_attachment(conversation, f"note-{index}.txt", b"%d" % index)["attachment_ref"]
                for index in range(120)]
        listed = attachments.list_conversation_files(conversation)
        assert {item["attachment_ref"] for item in listed} == set(kept)

        started_again()
        assert attachments.list_conversation_files(conversation) == listed
        assert reads.records <= 50  # Only what came since the list was last written down: the same for 4,000.

        # What changed since is seen, and only that is opened.
        started_again()
        attachments.set_role(kept[3], "final")
        added = attachments.register_attachment(conversation, "new.txt", b"new")["attachment_ref"]
        reads.reset()
        now = {item["attachment_ref"]: item for item in attachments.list_conversation_files(conversation)}
        assert now[kept[3]]["role"] == "final" and added in now and len(now) == 121
        assert reads.records <= 50

        # A deleted file leaves nothing of itself behind, its name in the index included.
        assert attachments.remove_attachment(kept[7])
        started_again()
        assert kept[7] not in {item["attachment_ref"] for item in attachments.list_conversation_files(conversation)}
        left = b"".join(path.read_bytes() for path in _stored(kept[0]).parent.rglob("*") if path.is_file())
        assert b"note-7.txt" not in left and b"note-8.txt" in left
