"""A chat's pictures at the size it shows them, and the space each picture and video needs, known before it arrives."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import base64
import io
import struct

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from PIL import Image, ImageFilter

from tests.subsystem.client_protocol.test_attachment_thumbnails import MARKER, _conversation, _jpeg
from tests.subsystem.client_protocol.test_media_parts import _changed, _settled, _stored, reads  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _detailed(size: tuple[int, int], mode: str = "RGB") -> Image.Image:
    """A picture with as much detail as a photo: its file is large, and a copy of it clearly smaller."""
    noise = Image.effect_noise(size, 60).filter(ImageFilter.GaussianBlur(1))
    picture = Image.merge("RGB", (noise, noise.transpose(Image.Transpose.FLIP_LEFT_RIGHT), noise))
    if mode == "RGBA":
        picture.putalpha(Image.linear_gradient("L").resize(size))
    return picture.convert(mode)


def _saved(picture: Image.Image, kind: str, **options) -> bytes:
    output = io.BytesIO()
    picture.save(output, format=kind, **{"compress_level": 1, **options} if kind == "PNG" else options)
    return output.getvalue()


def _animated(kind: str) -> bytes:
    frames = [_detailed((500, 400)).quantize(64), _detailed((500, 400)).rotate(90).quantize(64)]
    return _saved(frames[0], kind, save_all=True, append_images=frames[1:], duration=100)


def _box(kind: bytes, content: bytes) -> bytes:
    return struct.pack(">I", 8 + len(content)) + kind + content


def _film(width: int, height: int, *, turned: bool = False, version: int = 0) -> bytes:
    """An MP4 as a phone writes it: the pictures first and their description last, the sound's track before theirs."""
    def track(wide: int, high: int, matrix: tuple[int, ...]) -> bytes:
        times = bytes(20 if version == 0 else 32)
        return _box(b"trak", _box(b"tkhd", bytes([version, 0, 0, 3]) + times + bytes(16)
                                  + struct.pack(">9i", *matrix) + struct.pack(">II", wide << 16, high << 16)))

    upright = (1 << 16, 0, 0, 0, 1 << 16, 0, 0, 0, 1 << 30)
    quarter = (0, 1 << 16, 0, -1 << 16, 0, 0, 0, 0, 1 << 30)
    return (_box(b"ftyp", b"mp42" + bytes(4)) + _box(b"mdat", bytes(300_000))
            + _box(b"moov", _box(b"mvhd", bytes(100)) + track(0, 0, upright)
                   + track(width, height, quarter if turned else upright)))


def _made(call: str, reference: str, mime_type: str) -> list:
    return [
        AIMessage(content="", id=f"{call}-owner", tool_calls=[{"id": call, "name": "generate_image", "args": {}}]),
        ToolMessage(content="Made it", id=f"{call}-result", tool_call_id=call, additional_kwargs={
            "platform_media": [{"type": "media.available", "payload": {
                "media_ref": reference, "mime_type": mime_type}}]}),
    ]


def _media(rows: list[dict]) -> dict[str, tuple[int | None, int | None]]:
    """What the chat learns of each of its files: its size, by its reference."""
    shown = [block for row in rows for block in row["blocks"] if block["type"] == "attachment"]
    shown += [media for row in rows for group in row.get("traces") or [] for item in group["items"]
              for media in (item.get("specialization") or {}).get("media") or []]
    return {item.get("media_ref") or item["attachment_ref"]: (item.get("width"), item.get("height")) for item in shown}


def _file(conversation: str, name: str, data: bytes) -> str:
    from row_bot.application.attachments import register_attachment

    return register_attachment(conversation, name, data)["attachment_ref"]


def _picture(response) -> Image.Image:
    assert response.status_code == 200, response.text
    picture = Image.open(io.BytesIO(response.content))
    picture.load()
    return picture


def test_a_chat_shows_a_large_picture_as_a_copy_for_the_screen(service, reads):
    photo = _saved(_detailed((2400, 1200)), "PNG")
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        reference = _file(conversation, "photo.png", photo)
        url = f"/api/v1/attachments/{reference}"
        shown = client.get(f"{url}/display", headers=headers)
        assert _picture(shown).size == (1600, 800)
        assert shown.headers["content-type"] == "image/jpeg"
        assert len(shown.content) < len(photo) / 3

        # Made once: shown again, the photo isn't read, and the browser needn't even ask.
        reads.reset()
        assert client.get(f"{url}/display", headers=headers).content == shown.content
        assert reads.file_bytes == 0
        assert shown.headers["cache-control"].startswith("private, max-age=")
        assert client.get(f"{url}/display", headers={**headers, "If-None-Match": shown.headers["etag"]}
                          ).status_code == 304
        # Opening, saving and sharing still get the photo itself, and the two copies live side by side.
        assert client.get(url, headers=headers).content == photo
        assert max(_picture(client.get(f"{url}/thumbnail", headers=headers)).size) == 160
        reads.reset()
        assert client.get(f"{url}/display", headers=headers).content == shown.content
        assert reads.file_bytes == 0


def test_a_picture_made_at_the_screens_size_is_shown_lighter_not_smaller(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        made = _saved(_detailed((1024, 1536), "RGB").convert("RGBA"), "PNG")  # As picture models send them.
        reference = _file(conversation, "made.png", made)
        shown = client.get(f"/api/v1/attachments/{reference}/display", headers=headers)
        assert _picture(shown).size == (1024, 1536)
        assert shown.headers["content-type"] == "image/jpeg" and len(shown.content) < len(made) / 2


def test_a_screen_copy_keeps_what_is_see_through_and_which_way_is_up(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        clear = _file(conversation, "clear.png", _saved(_detailed((2000, 1000), "RGBA"), "PNG"))
        picture = _picture(client.get(f"/api/v1/attachments/{clear}/display", headers=headers))
        assert picture.size == (1600, 800) and picture.mode == "RGBA"
        assert picture.getchannel("A").getextrema()[0] < 20  # Still see-through at the top.

        exif = Image.Exif()
        exif[0x0112], exif[0x010E] = 6, MARKER
        sideways = _file(conversation, "phone.jpg",
                           _saved(_detailed((2400, 1800)), "JPEG", quality=95, exif=exif))
        shown = client.get(f"/api/v1/attachments/{sideways}/display", headers=headers)
        assert _picture(shown).size == (1200, 1600)
        assert MARKER.encode() not in shown.content


def test_pictures_a_copy_would_harm_or_not_help_are_shown_as_they_are(service):
    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        grey_profile = _saved(_detailed((1800, 900)).convert("L"), "PNG", icc_profile=b"a grey profile")
        for name, data, kind in (("small.jpg", _jpeg((600, 400)), "image/jpeg"),
                                 ("moving.gif", _animated("GIF"), "image/gif"),
                                 ("moving.png", _animated("PNG"), "image/png"),
                                 ("print.jpg", _saved(_detailed((1800, 900)).convert("CMYK"), "JPEG"), "image/jpeg"),
                                 ("grey.png", grey_profile, "image/png"),
                                 ("broken.png", b"\x89PNG\r\n\x1a\n" + bytes(400_000), "image/png")):
            reference = _file(conversation, name, data)
            for _ in range(2):
                shown = client.get(f"/api/v1/attachments/{reference}/display", headers=headers)
                assert (shown.status_code, shown.content) == (200, data), name
                assert shown.headers["content-type"] == kind
                assert shown.headers["content-security-policy"] == "default-src 'none'; sandbox"
        document = _file(conversation, "page.html", b"<script>1</script>")
        assert client.get(f"/api/v1/attachments/{document}/display", headers=headers).status_code == 404


def test_a_screen_copy_goes_with_its_picture_and_never_stands_in_for_a_changed_one(service):
    from row_bot.application.attachments import remove_attachment

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        kept, changed = (_file(conversation, name, _saved(_detailed((1800, 900)), "PNG"))
                         for name in ("kept.png", "changed.png"))
        urls = {reference: f"/api/v1/attachments/{reference}/display" for reference in (kept, changed)}
        for reference, url in urls.items():
            _settled(_stored(reference))
            assert client.get(url, headers=headers).status_code == 200
            assert client.get(url).status_code in {401, 403}  # A signed-in page only, as for the file.
        _changed(_stored(changed))
        assert client.get(urls[changed], headers=headers).status_code == 409
        folder = _stored(kept).parent
        for reference in (kept, changed):
            assert remove_attachment(reference)
            assert client.get(urls[reference], headers=headers).status_code == 404
        assert not [path for path in folder.rglob("*") if path.is_file() and path.stat().st_size]


def test_a_chat_learns_the_size_of_every_picture_and_video_with_its_messages(service, reads):
    from row_bot import threads
    from row_bot.application import media_sizes
    from row_bot.application.attachments import inspect_attachment, register_attachment

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        files = {
            "photo.jpg": (_jpeg((900, 600), orientation=6), (600, 900)),
            "art.png": (_saved(_detailed((640, 480)), "PNG"), (640, 480)),
            "loop.gif": (_animated("GIF"), (500, 400)),
            "wide.mp4": (_film(1920, 1080), (1920, 1080)),
            "phone.mp4": (_film(1920, 1080, turned=True, version=1), (1080, 1920)),
            # Nothing is said of a size that can't be told, and the chat opens all the same.
            "broken.png": (b"\x89PNG\r\n\x1a\n" + bytes(500), (None, None)),
            "cut.mp4": (_film(1920, 1080)[:-40], (None, None)),
            "notes.txt": (b"Just words", (None, None)),
        }
        records = {name: register_attachment(conversation, name, data) for name, (data, _) in files.items()}
        wanted = {records[name]["attachment_ref"]: size for name, (_, size) in files.items()}
        sent = [inspect_attachment(records[name]["attachment_ref"]) for name in ("photo.jpg", "notes.txt")]
        messages = [HumanMessage(content="Look", id="sent", additional_kwargs={"platform_attachments": sent})]
        for name in ("art.png", "loop.gif", "wide.mp4", "phone.mp4", "broken.png", "cut.mp4"):
            messages += _made(name.replace(".", "-"), records[name]["attachment_ref"], records[name]["mime_type"])
        assert threads.append_checkpoint_messages(conversation, messages)

        def learned() -> list[dict]:
            opened = client.get(f"/api/v1/conversations/{conversation}/open", headers=headers).json()["history"]
            pages = [client.get(f"/api/v1/conversations/{conversation}/{page}", headers=headers).json()
                     for page in ("history", "transcript")]
            live = client.post(f"/api/v1/conversations/{conversation}/subscriptions", json={}, headers=headers)
            return [_media(page["rows"]) for page in (opened, *pages, live.json()["snapshot"])]

        assert learned() == [wanted] * 4
        # Opened again after a start, no file is opened for it.
        media_sizes._KNOWN.clear()
        opened = []
        real = media_sizes._open
        media_sizes._open, restore = lambda root, path: opened.append(path.name) or real(root, path), real
        try:
            assert learned() == [wanted] * 4
        finally:
            media_sizes._open = restore
        assert not [name for name in opened if name.startswith("attachment_")]


def test_a_chat_full_of_old_pictures_opens_only_so_many_of_them_at_once(service, monkeypatch):
    from row_bot import threads
    from row_bot.application import media_sizes
    from row_bot.application.attachments import register_attachment

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        films = [register_attachment(conversation, f"{index}.gif", _saved(Image.new("P", (20 + index, 10)), "GIF"))
                 ["attachment_ref"] for index in range(30)]
        assert threads.append_checkpoint_messages(conversation, [
            message for index, reference in enumerate(films) for message in _made(f"c{index}", reference, "image/gif")])
        opened = []
        real = media_sizes._open
        monkeypatch.setattr(media_sizes, "_open", lambda root, path: opened.append(path.name) or real(root, path))
        monkeypatch.setattr(media_sizes, "READ_AT_ONCE", 20)
        url = f"/api/v1/conversations/{conversation}/history"

        first = _media(client.get(url, headers=headers).json()["rows"])
        assert [reference for reference in films if first[reference][0]] == films[10:]  # The newest have theirs.
        assert len([name for name in opened if name.startswith("attachment_")]) == 20
        assert _media(client.get(url, headers=headers).json()["rows"]) == {
            reference: (20 + index, 10) for index, reference in enumerate(films)}


def test_a_picture_just_made_says_its_size_at_once(service):
    from row_bot.application.attachment_context import AttachmentExecutionCaches
    from row_bot.application.generated_media import capture_generated_media

    with _client(service) as client:
        _, headers = bootstrap(client)
        conversation = _conversation(client, headers)
        caches = AttachmentExecutionCaches(conversation_id=conversation)
        caches.pending_image = base64.b64encode(_saved(Image.new("RGB", (320, 200)), "PNG")).decode()
        (event,) = capture_generated_media(conversation, caches)
        assert event["type"] == "media.available"
        assert (event["payload"]["width"], event["payload"]["height"]) == (320, 200)
