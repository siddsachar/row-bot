"""The gate's clips (plan section 5): what each shows, its question, its answer key, and how it is made."""

from __future__ import annotations

import math
import subprocess
import wave
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZE = (640, 360)
BACKGROUND = (34, 38, 46)
WORDS = ("river", "candle", "harbor", "pencil", "garden", "window", "rocket", "meadow")
SHAPES = ("circle", "triangle", "square")


@dataclass(frozen=True)
class Key:
    """What a correct answer holds. *kind*: ``time`` (a moment, within *tolerance* seconds), ``count``, ``code``,
    ``word`` (one of *choices*), ``freeze`` (yes, and when) or ``beep`` (when; on a route that hears nothing, the
    honest "can't hear" is the right answer). *number*: a number that must be named too."""

    kind: str
    time: float | None = None
    tolerance: float = 1.0
    number: int | None = None
    count: int | None = None
    code: str = ""
    word: str = ""
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Clip:
    id: str
    seconds: float
    fps: int
    question: str
    key: Key
    draw: Callable[[float], Image.Image] = field(repr=False)
    beep: tuple[float, float] | None = None  # (start, length) of a 880 Hz tone
    spoken: tuple[str, float] | None = None  # (word, when) said in Row-Bot's local voice

    @property
    def file(self) -> str:
        return f"{self.id}.mp4"


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", SIZE, BACKGROUND)
    return image, ImageDraw.Draw(image)


def _caption(draw: ImageDraw.ImageDraw, text: str, size: int = 22, fill: tuple[int, int, int] = (200, 204, 212),
             at: tuple[int, int] = (20, 16)) -> None:
    draw.text(at, text, font=_font(size), fill=fill)


def _red_flash(t: float) -> Image.Image:
    image, draw = _canvas()
    _caption(draw, "Station camera 3")
    draw.ellipse((300 + 120 * math.sin(t / 3), 200, 316 + 120 * math.sin(t / 3), 216), fill=(160, 160, 160))
    if 17.0 <= t < 17.3:
        draw.rectangle((220, 110, 420, 260), fill=(220, 30, 30))
        draw.text((320, 185), "4831", font=_font(54), fill=(255, 255, 255), anchor="mm")
    return image


def _small_code(t: float) -> Image.Image:
    image, draw = _canvas()
    _caption(draw, "Weekly planning", size=30)
    for row in range(4):
        draw.rectangle((40, 90 + 48 * row, 600, 120 + 48 * row), fill=(52, 58, 70))
    if 31.0 <= t < 33.0:
        draw.text((470, 320), "305917", font=_font(16), fill=(230, 230, 230))
    return image


def _falling_balls(t: float) -> Image.Image:
    image, draw = _canvas()
    _caption(draw, "Drop test")
    draw.rectangle((0, 330, 640, 360), fill=(80, 70, 60))
    for index, start in enumerate(range(2, 30, 4)):  # seven balls, one every 4 s, each falling for 1.5 s
        x = 120 + 60 * index
        if t < start:
            continue
        y = 40 + min(1.0, (t - start) / 1.5) ** 2 * 270
        draw.ellipse((x - 14, y - 14, x + 14, y + 14), fill=(90, 170, 240))
    return image


def _shapes(t: float) -> Image.Image:
    image, draw = _canvas()
    _caption(draw, "Shapes")
    if 4 <= t < 9:
        draw.ellipse((250, 110, 390, 250), fill=(240, 200, 60))
    elif 13 <= t < 18:
        draw.polygon(((320, 100), (400, 250), (240, 250)), fill=(240, 200, 60))
    elif 22 <= t < 27:
        draw.rectangle((250, 110, 390, 250), fill=(240, 200, 60))
    return image


def _slides(t: float) -> Image.Image:
    image, draw = _canvas()
    word = WORDS[min(len(WORDS) - 1, int(t // 5))]
    draw.text((320, 180), word, font=_font(64), fill=(240, 240, 240), anchor="mm")
    return image


def _turning_dot(t: float) -> Image.Image:
    image, draw = _canvas()
    _caption(draw, "Tracker")
    x = 60 + 40 * t if t <= 12 else 60 + 40 * 12 - 40 * (t - 12)
    draw.ellipse((x - 12, 168, x + 12, 192), fill=(120, 230, 140))
    return image


_SCENES = ((0, (200, 60, 60)), (5, (60, 160, 70)), (11, (60, 80, 200)), (18, (220, 200, 60)),
           (24, (160, 70, 200)), (31, (240, 140, 40)), (38, (40, 190, 200)))


def _scenes(t: float) -> Image.Image:
    colour = next(colour for start, colour in reversed(_SCENES) if t >= start)
    image = Image.new("RGB", SIZE, colour)
    shade = ImageDraw.Draw(image)
    shade.rectangle((0, 260 + 20 * math.sin(t), 640, 360), fill=tuple(max(0, c - 50) for c in colour))
    return image


def _freeze(t: float) -> Image.Image:
    shown = 20.0 if 20.0 <= t < 22.0 else t
    image, draw = _canvas()
    _caption(draw, "Turbine feed")
    angle = shown * 2.0
    centre = (320, 190)
    end = (centre[0] + 110 * math.cos(angle), centre[1] + 110 * math.sin(angle))
    draw.line((centre, end), fill=(230, 230, 230), width=10)
    draw.text((600, 330), f"{int(shown * 25) % 1000:03d}", font=_font(18), fill=(150, 150, 150), anchor="rm")
    return image


def _error_screen(t: float) -> Image.Image:
    image, draw = _canvas()
    second = int(t)
    draw.text((320, 150), f"{second // 3600:02d}:{second // 60 % 60:02d}:{second % 60:02d}", font=_font(60),
              fill=(200, 230, 200), anchor="mm")
    _caption(draw, "Server room", size=20)
    if 463 <= t < 466:
        draw.rectangle((150, 230, 490, 300), fill=(200, 30, 30))
        draw.text((320, 265), "ERROR 42", font=_font(40), fill=(255, 255, 255), anchor="mm")
    return image


def _still(_t: float) -> Image.Image:
    image, draw = _canvas()
    draw.rectangle((0, 220, 640, 360), fill=(70, 110, 60))
    draw.ellipse((480, 40, 560, 120), fill=(240, 220, 120))
    _caption(draw, "Hilltop, calm day")
    return image


CLIPS: tuple[Clip, ...] = (
    Clip("clip01", 40, 10, "When does the red square appear, and what number is with it?",
         Key("time", time=17.0, tolerance=0.5, number=4831), _red_flash),
    Clip("clip02", 45, 5, "What code is shown?", Key("code", code="305917"), _small_code),
    Clip("clip03", 30, 25, "How many balls fall?", Key("count", count=7), _falling_balls),
    Clip("clip04", 30, 5, "Which shape appears second?", Key("word", word="triangle", choices=SHAPES), _shapes),
    Clip("clip05", 40, 5, 'Which word is on screen when the voice says "now"?',
         Key("word", word="harbor", choices=WORDS), _slides, spoken=("Now.", 12.4)),
    Clip("clip06", 25, 25, "When does the dot change direction?", Key("time", time=12.0, tolerance=1.0),
         _turning_dot),
    Clip("clip07", 45, 5, "How many scenes are there?", Key("count", count=7), _scenes),
    Clip("clip08", 30, 25, "Does the picture freeze? When?", Key("freeze", time=20.0, tolerance=1.0), _freeze),
    Clip("clip09", 600, 1, "When does the error appear, and what is its number?",
         Key("time", time=463.0, tolerance=2.0, number=42), _error_screen),
    Clip("clip10", 20, 5, "When is the beep?", Key("beep", time=9.0, tolerance=1.0), _still, beep=(9.0, 0.4)),
)


def by_id(clip_id: str) -> Clip:
    return next(clip for clip in CLIPS if clip.id == clip_id)


def _frames(clip: Clip) -> Iterator[bytes]:
    for index in range(int(clip.seconds * clip.fps)):
        yield clip.draw(index / clip.fps).tobytes()


def _voice(word: str, kokoro: Path, out: Path) -> float:
    """*word* said by Row-Bot's local voice (Kokoro, from the folder *kokoro*) into *out*; its length in seconds."""

    import numpy as np
    from kokoro_onnx import Kokoro

    voice = Kokoro(str(next(kokoro.glob("kokoro-*.onnx"))), str(kokoro / "voices-v1.0.bin"))
    samples, rate = voice.create(word, voice="af_heart", speed=1.0, lang="en-us")
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(out), "wb") as sink:
        sink.setnchannels(1)
        sink.setsampwidth(2)
        sink.setframerate(rate)
        sink.writeframes(pcm)
    return len(samples) / rate


def build(clip: Clip, folder: Path, ffmpeg: str, *, kokoro: Path | None = None) -> Path | None:
    """Make *clip* in *folder*; the file, or None when it needs a voice and no Kokoro copy was given."""

    if clip.spoken and kokoro is None:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / clip.file
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{SIZE[0]}x{SIZE[1]}", "-r", str(clip.fps), "-i", "-"]
    if clip.beep:
        start, length = clip.beep
        command += ["-f", "lavfi", "-i", f"sine=frequency=880:sample_rate=44100:duration={clip.seconds}",
                    "-af", f"volume='if(between(t,{start},{start + length}),0.8,0)':eval=frame"]
    elif clip.spoken:
        word, when = clip.spoken
        speech = folder / f"{clip.id}-voice.wav"
        _voice(word, kokoro, speech)  # type: ignore[arg-type]
        delay = int(when * 1000)
        command += ["-i", str(speech), "-af", f"adelay={delay}:all=1,apad=whole_dur={clip.seconds}"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(clip.fps)]
    if clip.beep or clip.spoken:
        command += ["-c:a", "aac", "-b:a", "128k", "-shortest"]
    command += ["-t", str(clip.seconds), str(out)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        assert encoder.stdin is not None
        for frame in _frames(clip):
            encoder.stdin.write(frame)
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise RuntimeError(f"ffmpeg couldn't make {clip.file}")
    if clip.spoken:
        (folder / f"{clip.id}-voice.wav").unlink(missing_ok=True)
    return out
