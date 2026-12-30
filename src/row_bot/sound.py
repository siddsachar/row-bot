"""Voice files and transcripts for video work (5.3.1 B): a script read whole, and local Whisper transcribing a
recording or a clip with each word's time.

The voice is Row-Bot's own on this computer (Kokoro) unless the person chose ElevenLabs in Settings › Voice (5.6):
then the words said go to ElevenLabs with the person's key, only after they agreed to it or chose Hands-off.
Transcribing never leaves this computer.
"""
from __future__ import annotations

from collections.abc import Iterable
import io
import json
import re
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path

from row_bot.integrations.safe import write_atomic

MAX_SPEAK_CHARS = 20_000
# A voice file's own speed stays near normal: Kokoro sounds harsh dragged out or rushed.
SPEAK_SPEEDS = (0.9, 1.5)
MAX_TRANSCRIBE_SECONDS = 2 * 60 * 60
# A file's sound is decoded within a minute, and a second more for each ten decoded: two hours in at most 13 minutes.
DECODE_MIN_SECONDS = 60


class SoundError(ValueError):
    """Why a voice file or a transcript can't be made, in plain words."""


@dataclass(frozen=True)
class Speech:
    wav: bytes
    seconds: float
    voice: str


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    words: tuple[tuple[float, float, str], ...] = field(default_factory=tuple)


# About how fast the voices speak: what a line's length is guessed from before it is voiced.
WORDS_PER_SECOND = 2.6


def speaking_seconds(text: str) -> float:
    """About how long *text* takes to say."""
    return len(str(text or "").split()) / WORDS_PER_SECOND


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as audio:
        return audio.getnframes() / float(audio.getframerate() or 1)


# Said the way people say them (R10): the voice read "Row-Bot" as "robot" and "5.3.3" as "five point three
# three". The app's own name is the only name here: every other one is the person's (``pronunciations``). Any
# hyphen or none: "Rowbot" is said exactly as "robot". ("AI" needs nothing: the voice says it right, and a
# respelling such as "ay eye" is what came out as "eye eye".)
_SAID = ((re.compile(r"\bRow[-‐‑]?Bot\b", re.IGNORECASE), "Row Bot"),
         (re.compile(r"\bv?(\d+)\.(\d+)\.(\d+)\b"), lambda found: " point ".join(found.groups())))
# The person's own pronunciations, taught once and used for every voice file after (M9). Read only here, when a
# voice file is made: never shown to the model.
PRONUNCIATIONS_FILE = "pronunciations.json"
MAX_PRONUNCIATIONS = 500
MAX_WORD_CHARS = 80


def spoken(text: str) -> str:
    """*text* as the voice should read it: Row-Bot's name and version numbers."""
    for pattern, said in _SAID:
        text = pattern.sub(said, text)
    return text


def _pronunciations_path() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / PRONUNCIATIONS_FILE


def _clean_pronunciations(given: dict[str, str] | None) -> dict[str, str]:
    """Written word -> how to say it, trimmed; an empty way to say it means "forget the word"."""
    found: dict[str, str] = {}
    for word, said in (given or {}).items():
        word, said = " ".join(str(word).split())[:MAX_WORD_CHARS], " ".join(str(said or "").split())[:MAX_WORD_CHARS]
        if word:
            found[word] = said
    return found


def saved_pronunciations() -> dict[str, str]:
    """The person's saved pronunciations ({} when there are none, or the file can't be read)."""
    try:
        data = json.loads(_pronunciations_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {word: said for word, said in _clean_pronunciations(data if isinstance(data, dict) else {}).items()
            if said}


def remember_pronunciations(given: dict[str, str]) -> list[str]:
    """Keep these for every later voice file (an empty way to say a word forgets it): the words changed."""
    changes = _clean_pronunciations(given)
    kept = {word: said for word, said in saved_pronunciations().items()
            if word.casefold() not in {key.casefold() for key in changes}}
    kept.update({word: said for word, said in changes.items() if said})
    if len(kept) > MAX_PRONUNCIATIONS:
        raise SoundError(f"At most {MAX_PRONUNCIATIONS} pronunciations are kept: forget some first.")
    # Retried while Windows briefly holds the file ("Access is denied" twice in a real chat, 5.4.1 V2).
    write_atomic(_pronunciations_path(), json.dumps(kept, ensure_ascii=False, indent=1))
    return list(changes)


def respelled(text: str, pronunciations: dict[str, str] | None = None) -> str:
    """*text* as the voice should say it: the given pronunciations, then the saved ones, then Row-Bot's name and
    version numbers. Only the voice hears it; captions and subtitles keep the written words."""
    chosen = {word.casefold(): said for word, said in saved_pronunciations().items()}
    chosen.update({word.casefold(): said for word, said in _clean_pronunciations(pronunciations).items() if said})
    if chosen:
        # One pass, longest first, so a word said one way is never said again another way.
        words = sorted(chosen, key=len, reverse=True)
        pattern = re.compile("(?<!\\w)(?:" + "|".join(map(re.escape, words)) + ")(?!\\w)", re.IGNORECASE)
        text = pattern.sub(lambda found: chosen[found.group(0).casefold()], text)
    return spoken(text)


def _spelt_back() -> dict[str, str]:
    """How a word is said (casefolded) -> the word it spells: the saved pronunciations and Row-Bot's name."""
    back = {"row bot": "Row-Bot"}
    back.update({said.casefold(): word for word, said in saved_pronunciations().items()
                 if said.casefold() != word.casefold()})
    return back


def written(segments: list[Segment]) -> list[Segment]:
    """A transcript with the saved pronunciations back as the words they spell: a voice file said "Kwen" for
    Qwen, and its transcript, subtitles and word times say Qwen."""
    from dataclasses import replace

    back = _spelt_back()
    pattern = re.compile("(?<!\\w)(?:" + "|".join(map(re.escape, sorted(back, key=len, reverse=True)))
                         + ")(?!\\w)", re.IGNORECASE)
    return [replace(segment, text=pattern.sub(lambda found: back[found.group(0).casefold()], segment.text),
                    words=tuple(written_words(list(segment.words), back)))
            for segment in segments]


def _bare(word: str) -> str:
    return re.sub(r"^\W+|\W+$", "", word).casefold()


def written_words(words: list[tuple[float, float, str]],
                  back: dict[str, str] | None = None) -> list[tuple[float, float, str]]:
    """Heard words with each respelling (one word or several: "Row Bot") back as the word it spells, over the
    time of the words it took, its punctuation kept: captions show what was written, never how it was said."""
    back = _spelt_back() if back is None else back
    phrases = sorted(((tuple(_bare(part) for part in said.split()), word) for said, word in back.items()),
                     key=lambda phrase: len(phrase[0]), reverse=True)
    found: list[tuple[float, float, str]] = []
    index = 0
    while index < len(words):
        for parts, word in phrases:
            taken = words[index:index + len(parts)]
            if parts and tuple(_bare(heard) for _start, _end, heard in taken) == parts:
                before = re.match(r"^\W*", taken[0][2]).group(0)  # type: ignore[union-attr]
                after = re.search(r"\W*$", taken[-1][2]).group(0)  # type: ignore[union-attr]
                found.append((taken[0][0], taken[-1][1], before + word + after))
                index += len(parts)
                break
        else:
            found.append(words[index])
            index += 1
    return found


@dataclass(frozen=True)
class CloudVoice:
    """The cloud voice the person chose for speaking, as voice files and videos use it."""

    provider_id: str
    company: str
    voice_id: str
    voice_name: str
    model: str
    speeds: tuple[float, float]
    # Made from the person's own description, so it has no name of its own.
    described: bool = False

    @property
    def label(self) -> str:
        return f"{self.company} ({self.voice_name.lower()})" if self.described else f"{self.company} {self.voice_name}"

    @property
    def named(self) -> str:
        return "the voice you described" if self.described else f"the voice {self.voice_name}"

    def speed(self, asked: float) -> float:
        """*asked* kept within what this voice can do (0, the saved speed, is normal: the saved one is Kokoro's)."""
        return round(min(self.speeds[1], max(self.speeds[0], asked)), 2) if asked else 1.0

    def said_as(self, asked: float) -> str:
        """What makes a line this voice's own: said again only when one of these changes."""
        return f"{self.provider_id}:{self.voice_id}:{self.model}@{self.speed(asked):g}"


def cloud_voice() -> CloudVoice | None:
    """The cloud voice chosen in Settings › Voice that also makes voice files, or None for Row-Bot's own voice. Its
    key may be missing: speaking then says so, and never changes to another voice by itself."""
    from row_bot.voice import cloud_speech
    from row_bot.voice.cloud_tts import ELEVENLABS_MODEL
    from row_bot.voice.runtime import load_voice_runtime_settings

    settings = load_voice_runtime_settings()
    found = cloud_speech.option(settings.speech_output_provider, "speak")
    if found is None or found.file_speeds is None:
        return None
    voice = cloud_speech.chosen_voice(found, settings)
    ready_made = dict(found.voices)
    return CloudVoice(found.id, found.company, voice, ready_made.get(voice, "Your described voice"),
                      ELEVENLABS_MODEL, found.file_speeds, described=voice not in ready_made)


def words_sent(text: str, pronunciations: dict[str, str] | None = None) -> str:
    """Exactly what a cloud voice is sent for *text*: respelled, without code or formatting, as Kokoro reads it."""
    from row_bot.voice.speech_policy import clean_for_speech

    return clean_for_speech(respelled(str(text or "").strip(), pronunciations))


class CloudVoiceError(SoundError):
    """A cloud voice didn't speak; *used*: the words were sent, so they may have used credits."""

    def __init__(self, words: str, *, used: bool = False) -> None:
        super().__init__(words)
        self.used = used


def cloud_problem(voice: CloudVoice, lines: Iterable[str] = ()) -> str:
    """Why *voice* can't say *lines*, known before anything is sent or asked ("" nothing)."""
    from row_bot.voice import cloud_speech, cloud_tts
    from row_bot.voice.languages import LANGUAGES

    option = cloud_speech.option(voice.provider_id, "speak")
    if option is None or not cloud_speech.key_saved(option):
        return (f"{voice.company} is chosen in Settings › Voice, but its key isn't saved there. Nothing was sent.")
    output = cloud_tts.CloudSpeechOutput(option, voice=voice.voice_id)
    for line in lines:
        language, speaks = output.language_of(line, None)
        if not speaks:
            return f"{voice.company} doesn't speak {LANGUAGES.get(language or '', 'that language')}. Nothing was sent."
    return ""


def _cloud_failure(voice: CloudVoice, code: str, reason: str) -> CloudVoiceError:
    from row_bot.voice.cloud_tts import KEY_MISSING

    company = voice.company
    if code == KEY_MISSING:
        return CloudVoiceError(cloud_problem(voice) or f"{company}'s key couldn't be read. Nothing was sent.")
    return CloudVoiceError({
        "key": f"{company} refused the key saved in Settings › Voice. Save a working one there.",
        "credits": f"Your {company} account doesn't have enough credits left for this.",
        "voice": f"{company} no longer has {voice.named}. Choose another in Settings › Voice.",
        "plan": f"Your {company} plan doesn't include {voice.named}. Choose another in Settings › Voice.",
        "busy": f"{company} is busy or has had too many requests. Try again in a minute.",
        "offline": f"{company} couldn't be reached, so nothing was sent. Check the internet connection.",
        "cut": f"The sound from {company} stopped before the end, so it wasn't kept. {company} may still have used "
               "credits for it.",
    }.get(reason, f"{company} couldn't make this sound."), used=reason == "cut")


def _speak_in_the_cloud(chosen: CloudVoice, text: str, speed: float) -> Speech:
    from row_bot.voice import cloud_speech, cloud_tts
    from row_bot.voice.provider_base import VoiceProviderError

    problem = cloud_problem(chosen, [text])
    if problem:
        raise CloudVoiceError(problem)
    option = cloud_speech.option(chosen.provider_id, "speak")
    assert option is not None
    output = cloud_tts.CloudSpeechOutput(option, voice=chosen.voice_id)
    language, _speaks = output.language_of(text, None)
    try:
        data = b"".join(output.pcm(text, language=language, speed=chosen.speed(speed), respell=False))
    except VoiceProviderError as error:
        raise _cloud_failure(chosen, error.code, error.reason) from None
    if not data:
        raise _cloud_failure(chosen, cloud_tts.FAILED, "cut")
    wav = cloud_tts.wav_bytes(data)
    return Speech(wav, wav_seconds(wav), chosen.label)


def checked_words(text: str, *, voice: str = "", speed: float = 0.0) -> str:
    """*text* ready to be said, or a SoundError when it, its voice or its speed can't be used."""
    from row_bot.tts import VOICE_CATALOG

    text = str(text or "").strip()
    if not text:
        raise SoundError("Give the words to speak.")
    if len(text) > MAX_SPEAK_CHARS:
        raise SoundError(f"That's too long for one voice file: keep it under {MAX_SPEAK_CHARS:,} characters, or "
                         "make one file per scene.")
    if voice and voice not in VOICE_CATALOG:
        raise SoundError(f"There's no voice called {voice}. Voices: {', '.join(sorted(VOICE_CATALOG))}.")
    if speed and not SPEAK_SPEEDS[0] <= speed <= SPEAK_SPEEDS[1]:
        raise SoundError(f"Speed is between {SPEAK_SPEEDS[0]:g} and {SPEAK_SPEEDS[1]:g} (1 is normal). To fill more "
                         "time, write more words or cut the video shorter: a slowed voice sounds harsh.")
    return text


def speak(text: str, *, voice: str = "", speed: float = 0.0, pronunciations: dict[str, str] | None = None,
          cloud: CloudVoice | None = None, cloud_agreed: bool = False) -> Speech:
    """The whole *text* in a voice: never cut to a spoken reply's few sentences. *voice*: one of Row-Bot's own, on this
    computer; "" is the one chosen in Settings › Voice, which may be a cloud voice (*cloud*, else ``cloud_voice``). Its
    words leave this computer and use the person's credits, so it speaks only once they agreed (*cloud_agreed*), and
    ``cloud_narration.say`` is how a chat speaks with it: it never pays for a line twice."""
    from row_bot.tts import TTSService

    text = checked_words(text, voice=voice, speed=speed)
    cloud = None if voice else cloud or cloud_voice()
    if cloud is not None:
        said = words_sent(text, pronunciations)
        if not said:
            raise SoundError("There was nothing to say once code and formatting were left out.")
        if not cloud_agreed:
            raise SoundError(f"The words weren't sent to {cloud.company}: the person hasn't agreed to it.")
        return _speak_in_the_cloud(cloud, said, speed)
    tts = TTSService()
    if not tts.is_installed():
        raise SoundError("Speaking needs Row-Bot's voice (Kokoro). Install it in Settings › Voice, then try again.")
    tts.reload_settings()
    text = respelled(text, pronunciations)
    chosen = voice or tts.voice
    data = tts.synthesize_wav_bytes(text, voice=chosen, speed=speed or None)
    if not data:
        raise SoundError("There was nothing to say once code and formatting were left out.")
    return Speech(data, wav_seconds(data), chosen)


def decoded_speech(path: Path, start: float = 0.0, end: float | None = None) -> bytes:
    """The first two hours of a file's sound (from *start* to *end* seconds when given) as 16 kHz mono 16-bit PCM,
    read with PyAV (the decoder Whisper itself uses), so transcribing needs no ffmpeg. It is decoded in a process of
    its own: a broken or hostile file (a chat app's voice note, a file to transcribe) can at worst stall or crash
    that process, never Row-Bot."""
    from row_bot.voice.decoding import DecodeError, decoded_apart

    seconds = MAX_TRANSCRIBE_SECONDS if end is None else max(0.0, min(end - start, MAX_TRANSCRIBE_SECONDS))
    try:
        return decoded_apart(Path(path), rate=16000, seconds=seconds, start=start,
                             timeout=DECODE_MIN_SECONDS + seconds / 10)
    except DecodeError as error:
        if error.code == "timeout":
            raise SoundError("Reading that file's sound took too long.") from None
        raise SoundError("That file has no sound Row-Bot can read.") from None


# A peak below this is silence: nothing a viewer would hear.
SILENT_PEAK = 0.001  # -60 dBFS


def has_sound(path: Path) -> bool | None:
    """Whether a video or sound file has something to hear: a sound track that isn't silence. A screen recording
    has none, so a video cut only from recordings plays silent, there and on X. None when it can't be read."""
    import av

    try:
        with av.open(str(path), metadata_errors="ignore") as container:
            if not container.streams.audio:
                return False
            resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
            for frame in container.decode(audio=0):
                for piece in resampler.resample(frame):
                    if abs(piece.to_ndarray().astype("int32")).max(initial=0) > SILENT_PEAK * 32768:
                        return True
    except (av.error.FFmpegError, OSError, ValueError):
        return None
    return False


def can_transcribe() -> bool:
    """Whether the local Whisper speech model is here to transcribe with (nothing is downloaded to find out)."""
    from row_bot.voice import get_voice_service

    return get_voice_service().whisper_model_available()


def transcribe(path: Path, start: float = 0.0, end: float | None = None) -> tuple[list[Segment], str]:
    """Each stretch of speech in an audio or video file (from *start* to *end* seconds when given; its times are
    still the file's), with each word's time, and the language heard."""
    from dataclasses import replace

    from row_bot.voice import get_voice_service

    voice = get_voice_service()
    if not voice.whisper_model_available():
        raise SoundError("Transcribing needs the Whisper speech model. Install it in Settings › Voice, then try "
                         "again.")
    decoded = decoded_speech(path, start, end)
    if len(decoded) < 3200:
        raise SoundError("That file has no sound Row-Bot can read.")
    segments, language = voice.transcribe_words(decoded)
    if start:
        segments = [replace(segment, start=segment.start + start, end=segment.end + start,
                            words=tuple((begin + start, until + start, word) for begin, until, word in segment.words))
                    for segment in segments]
    return segments, language


def transcribe_bytes(data: bytes, suffix: str, start: float = 0.0,
                     end: float | None = None) -> tuple[list[Segment], str]:
    with tempfile.TemporaryDirectory(prefix="row-bot-transcribe-") as folder:
        path = Path(folder) / f"source{suffix or '.bin'}"
        path.write_bytes(data)
        return transcribe(path, start, end)


def heard(shelf: Path, key: str, source: tuple[Path | None, bytes, str], start: float = 0.0,
          end: float | None = None) -> list[tuple[float, float, str]] | None:
    """The words the local speech model hears in a sound (a voice file, a clip or its part, a narration), each with
    its time in the file, kept on *shelf* by *key*, so the same sound is heard once (C7's captions, C4's cuts and
    moments). *source*: its path, or its bytes and suffix. None when nothing could be heard."""
    import hashlib
    import logging

    kept = shelf / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"
    try:
        return written_words([(float(start), float(end), str(word))
                              for start, end, word in json.loads(kept.read_text("utf-8"))])
    except (OSError, ValueError, TypeError):
        pass
    path, data, suffix = source
    try:
        segments, _language = (transcribe(path, start, end) if path is not None
                               else transcribe_bytes(data, suffix, start, end))
    except (SoundError, OSError, ValueError):
        logging.getLogger(__name__).info("No words were heard in a sound")
        return None
    words = [word for segment in segments for word in segment.words]
    write_atomic(kept, json.dumps(words))  # As heard: shown with the pronunciations saved when it's read.
    return written_words(words)


def clock(seconds: float, *, millis: bool = False) -> str:
    whole = int(seconds)
    hours, minutes, secs = whole // 3600, whole % 3600 // 60, whole % 60
    if millis:
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{int(round((seconds - whole) * 1000)):03d}"
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def srt(segments: list[Segment]) -> str:
    """Subtitles, one cue per stretch of speech."""
    return "\n".join(f"{index}\n{clock(segment.start, millis=True)} --> {clock(segment.end, millis=True)}\n"
                     f"{segment.text}\n" for index, segment in enumerate(segments, start=1))
