"""G1: a generated video plays in a browser that can't play H.264, from a WebM copy made once."""
from __future__ import annotations

from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from tests.subsystem.client_protocol.test_attachment_thumbnails import _conversation, _upload
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def _mp4_with_sound(size: tuple[int, int] = (322, 180), seconds: float = 1.0, fps: int = 10) -> bytes:
    """H.264-free but MP4 all the same: red frames and a second of tone, as a made video has."""
    av = pytest.importorskip("av")
    import numpy

    output = BytesIO()
    with av.open(output, mode="w", format="mp4") as container:
        picture = container.add_stream("mpeg4", rate=fps)
        picture.width, picture.height, picture.pix_fmt = size[0], size[1], "yuv420p"
        sound = container.add_stream("aac", rate=44100)
        sound.layout = "mono"
        for index in range(int(seconds * fps)):
            frame = av.VideoFrame.from_image(Image.new("RGB", size, "red"))
            container.mux(picture.encode(frame))
        samples = 1024
        for index in range(int(seconds * 44100 / samples)):
            tone = numpy.sin(numpy.arange(index * samples, (index + 1) * samples) * 0.06).astype("float32")
            frame = av.AudioFrame.from_ndarray(tone.reshape(1, -1), format="fltp", layout="mono")
            frame.sample_rate = 44100
            frame.pts = index * samples
            container.mux(sound.encode(frame))
        container.mux(picture.encode())
        container.mux(sound.encode())
    return output.getvalue()


def _webm(client, headers, reference: str):
    """The WebM copy as a player gets it: its own address, then the file there."""
    made = client.post(f"/api/v1/attachments/{reference}/frame", params={"as": "webm"}, headers=headers)
    return client.get(made.json()["frame_url"]) if made.status_code == 200 else made


@pytest.mark.slow  # Encodes a second of VP9 and Opus.
def test_a_video_comes_as_vp9_and_opus_webm_made_once(service, monkeypatch):
    av = pytest.importorskip("av")
    from row_bot.application import attachments

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        reference = _upload(client, headers, conversation, "made.mp4", _mp4_with_sound())

        response = _webm(client, headers, reference)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "video/webm"
        with av.open(BytesIO(response.content)) as copy:
            assert copy.format.name.startswith("matroska")
            video, sound = copy.streams.video[0], copy.streams.audio[0]
            assert video.codec_context.name == "vp9" and sound.codec_context.name == "opus"
            assert (video.codec_context.width, video.codec_context.height) == (322, 180)
            assert sum(1 for _ in copy.decode(video)) == 10, "every frame of the video"

        def encode_again(*_files: object) -> None:
            raise AssertionError("the kept copy is served, not made again")

        monkeypatch.setattr(attachments, "_webm", encode_again)
        again = _webm(client, headers, reference)
        assert again.status_code == 200 and again.content == response.content


def test_files_that_are_not_videos_have_no_webm(service):
    pytest.importorskip("av")
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        text = _upload(client, headers, conversation, "notes.txt", b"plain words")
        broken = _upload(client, headers, conversation, "broken.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 200)
        for reference in (text, broken, f"{conversation}:{uuid4()}"):
            missing = _webm(client, headers, reference)
            assert missing.status_code == 404, missing.text
            assert missing.json()["code"] == "resource_unavailable"


def test_deleting_a_video_deletes_its_webm_copy(service):
    pytest.importorskip("av")
    from row_bot import threads
    from row_bot.application.attachments import remove_attachment

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        reference = _upload(client, headers, conversation, "made.mp4", _mp4_with_sound(seconds=0.5))
        assert _webm(client, headers, reference).status_code == 200
        folder = threads._MEDIA_DIR / conversation
        assert list(folder.glob("*.webm")), "the copy is kept next to the video"

        assert remove_attachment(reference)

        assert not list(folder.glob("*.webm"))


def test_webm_has_the_attachment_download_access_check(service):
    """The same check as the file and its thumbnail: signed in, and only the folder's own name for the file."""
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        other = _conversation(client, headers)
        reference = _upload(client, headers, conversation, "made.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 200)
        path = f"/api/v1/attachments/{reference}/frame?as=webm"
        assert client.post(path, headers={"Origin": "http://localhost"}).status_code in {401, 403}
        assert client.post(path, headers={**headers, "X-CSRF-Token": "forged"}).status_code in {401, 403}
        attachment_id = reference.rsplit(":", 1)[1]
        for elsewhere in (f"{other}:{attachment_id}", f"{conversation}:{uuid4()}", f"..:{attachment_id}"):
            refused = _webm(client, headers, elsewhere)
            assert refused.status_code == 404, refused.text


def test_no_webm_is_made_without_room_for_it(service, monkeypatch):
    pytest.importorskip("av")
    from row_bot import disk_space, threads
    from row_bot.application import attachments

    def never(*_files: object) -> None:
        raise AssertionError("nothing is encoded without room for the copy")

    monkeypatch.setattr(attachments, "_webm", never)
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 1024)
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        reference = _upload(client, headers, conversation, "made.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 200)
        full = _webm(client, headers, reference)
        assert full.status_code == 507, full.text
        assert full.json()["code"] == "attachment_storage_full"
        assert not list((threads._MEDIA_DIR / conversation).glob("*.webm"))
