"""Voice files, music and transcripts for video work (5.3.1 B), made on this computer. Only the words of a voice file
may leave it: to ElevenLabs, when the person chose it in Settings › Voice, and after they agreed or on Hands-off (5.6).

Each result is saved in the chat's files under its name, so the video tools and send_file use it by that name.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot.refusals import BLOCKED_PREFIX
from row_bot import disk_space, sound
from row_bot.data_paths import models_folder_words
from row_bot.tools import registry
from row_bot.tools.base import BaseTool

# What transcribe and the sound steps read: a sound file or a video.
_HEARD = frozenset({"audio", "video"})
_TRANSCRIPT_CHARS = 30_000


def _conversation() -> str:
    from row_bot.tool_outputs import current_thread_id

    return str(current_thread_id() or "")


def _save(name: str, data: bytes, conversation: str = "") -> str:
    """Save to the chat's files; the name it's saved as (or why it wasn't)."""
    from row_bot.application.attachments import AttachmentError, register_attachment

    conversation = conversation or _conversation()
    if not conversation:
        raise ValueError("This works in a conversation.")
    try:
        return str(register_attachment(conversation, name, data, role="working")["name"])
    except AttachmentError as error:
        if str(error) == "payload_too_large":
            raise ValueError("The result is too large to keep in the chat (over 200 MB): make it shorter.") from None
        raise ValueError("The result couldn't be saved in the chat.") from None


def _made(name: str) -> str:
    """A saved working file's identity: the result's first line (W4), which history masking keeps."""
    from row_bot.media_sources import identity

    return identity({"name": name, "role": "working", "version": 1})


def _name(value: str, default: str, suffix: str) -> str:
    from row_bot.tools.video_editing_tool import output_name

    return output_name(value, default=default, suffix=suffix)


class _SpeakInput(BaseModel):
    text: str = Field(description="The words to say, all of them (a scene's line or a whole script).")
    name: str = Field(default="", description="The voice file's name, e.g. scene-1.")
    voice: str = Field(default="", description="One of Row-Bot's own voices, on this computer, e.g. af_heart (empty: "
                                                "the one in Settings › Voice).")
    speed: float = Field(default=0.0, description="0.9 to 1.5 (ElevenLabs: 1.2 at most); 0 keeps the saved speed. Never slow a voice to "
                                                "fill time: write more words or cut the video shorter.")
    pronunciations: dict[str, str] = Field(
        default_factory=dict, description='How to say words, e.g. {"Qwen": "Kwen"}: only the voice hears them; '
                                          'the text keeps the real spelling.')
    remember: bool = Field(default=False, description="Keep them for every later voice file and video line (a word "
                                                      "given an empty pronunciation is forgotten).")


def voice_consent(tool: str, purpose: str) -> tuple[str, str]:
    """(refusal, approval line): Row-Bot's voice, downloaded the first time it's needed after the person agrees
    (under Auto too), as ffmpeg is. Nothing to ask when it's there."""
    from row_bot import tts
    from row_bot.tools.approval_gate import OWN_DOWNLOAD_RISK, approval_check

    service = tts.TTSService()
    if service.is_installed():
        return "", ""
    size = f"about {round(tts.VOICE_DOWNLOAD_BYTES / 1_000_000)} MB"
    refusal, line = approval_check(
        {"tool": tool, "label": "Download Row-Bot's voice",
         "question": f"{purpose}, Row-Bot needs a one-time {size.removeprefix('about ')} voice download.",
         "approve_verb": "Download",
         "description": (f"Row-Bot will download the Kokoro voice model and its voices ({size}) from "
                         f"{tts.VOICE_DOWNLOAD_HOST}, check both against the fingerprints saved in Row-Bot, and "
                         f"keep them in {models_folder_words()}. Kokoro is free (Apache-2.0) and runs on this "
                         "computer. This happens once."),
         "risk_class": "medium",
         "args": {"download": f"Kokoro voice ({size})", "from": tts.VOICE_DOWNLOAD_HOST}},
        risks=(OWN_DOWNLOAD_RISK, f"downloads a voice model ({size}) from GitHub and keeps it in Row-Bot's models folder"),
        blocked_message=(f"{BLOCKED_PREFIX}this needs Row-Bot's voice, and downloading it needs approval, but this chat is "
                         "on Block. Install it in Settings › Voice, or change the approval level."),
        cancelled_message="The person didn't allow downloading Row-Bot's voice; nothing was downloaded.",
    )
    if refusal:
        return refusal, ""
    try:
        service.download_model()
    except disk_space.NotEnoughSpace as error:
        return f"Row-Bot's voice couldn't be downloaded: {error} {disk_space.TELL_THE_PERSON}", ""
    except Exception as error:  # A network or fingerprint problem: said in words, nothing kept.
        return f"Row-Bot's voice couldn't be downloaded: {error}", ""
    return "", line


# How the model goes on when a cloud voice didn't speak: the person chooses, and no voice changes by itself.
OWN_VOICE = ("Row-Bot's own voices are free and stay on this computer: offer one (voice: af_heart), and use it only "
             "if the person says so.")


def cloud_voice_consent(tool: str, voice: sound.CloudVoice, lines: list[tuple[str, float]], characters: int, what: str,
                        conversation: str, *, note: str = "") -> tuple[str, str]:
    """(refusal, approval line) for words the person's cloud voice would say (5.6). The first time in each chat the
    person is asked, under Ask and Auto alike, and again when a job goes well beyond their yes
    (``cloud_narration.covers``); Hands-off runs it, Block refuses it. *what* is what the words are for."""
    from row_bot import cloud_narration
    from row_bot.agent import is_background_workflow
    from row_bot.approval_policy import normalize_approval_mode
    from row_bot.tools.approval_gate import approval_check, call_binding, current_approval_mode, person_approval, \
        with_approval

    problem = sound.cloud_problem(voice, [text for text, _speed in lines])
    if problem:
        return f"Not made: {problem} {OWN_VOICE}", ""
    if not characters:  # Every line is paid for already: nothing is sent.
        return "", ""
    company, count = voice.company, f"{characters:,} character{'s' if characters != 1 else ''}"
    shown = " ".join(" ".join(text.split()) for text, _speed in lines)
    payload = {
        "tool": tool, "label": f"Use your {company} voice",
        "question": f"Send {count} to {company} for {what}?",
        "description": (f"{voice.voice_name}, the {company} voice chosen in Settings › Voice, will say these words. "
                        f"They go to {company} and use your {company} credits.{' ' + note if note else ''}\n"
                        f"If you approve, Row-Bot asks again in this chat only after about "
                        f"{cloud_narration.covers(characters):,} characters.\n"
                        "If you don't, nothing is sent, and Row-Bot can use its own voice on this computer instead."),
        "after_no": (f"Nothing was sent to {company}. To have it in Row-Bot's own voice, free and on this computer, say "
                     "“use your own voice”."),
        "risk_class": "medium",
        "args": {"voice": voice.label, "characters": characters, "words": shown}}
    mode = normalize_approval_mode(current_approval_mode())
    if mode in {"block", "full"}:
        refusal, line = approval_check(
            payload, risks=(f"sends words to {company} and uses the person's credits there",),
            blocked_message=(f"{BLOCKED_PREFIX}this would send words to {company} and use credits there, which needs "
                             f"approval, but this chat is on Block. Nothing was sent. {OWN_VOICE}"))
        return refusal or "", line
    if cloud_narration.agreed(conversation, voice, characters):
        return "", ""
    if is_background_workflow():
        return (f"Not made: {company} is chosen in Settings › Voice, and using its credits needs the person's yes, but "
                "nobody is here to ask while this workflow runs. Nothing was sent. The person can put the workflow on "
                "Hands-off, or have it use one of Row-Bot's own voices (voice: af_heart)."), ""
    approved, line = person_approval(
        payload, binding=call_binding(tool, {"voice": voice.said_as(0), "lines": [list(item) for item in lines]}),
        reason=f"Only you can decide what goes to {company} the first time in a chat.")
    if not approved:
        return with_approval(line, f"The person said no. Nothing was sent to {company}. {OWN_VOICE}"), ""
    cloud_narration.agree(conversation, voice, characters)
    return "", line


def _sent_words(voice: sound.CloudVoice, characters: int) -> str:
    """What a result says went to a cloud voice."""
    return (f"{characters:,} characters went to {voice.company}." if characters
            else f"Nothing new went to {voice.company}: these words were already made in this chat.")


def speech_model_consent(tool: str, purpose: str = "To transcribe this") -> tuple[str, str]:
    """(refusal, approval line): the Whisper speech model, downloaded the first time a transcript needs it after
    the person agrees (under Auto too), as Row-Bot's voice is. Nothing to ask when it's there. purpose
    opens the card's question in the words of what the person asked for; the model's name waits in the details."""
    from row_bot.tools.approval_gate import OWN_DOWNLOAD_RISK, approval_check
    from row_bot.voice import get_voice_service

    voice = get_voice_service()
    if voice.whisper_model_available():
        return "", ""
    from row_bot.voice.setup import whisper_size_words

    model = f"Whisper {voice.whisper_size}"
    size = whisper_size_words(voice.whisper_size)
    refusal, line = approval_check(
        {"tool": tool, "label": "Download the speech model",
         "question": f"{purpose}, Row-Bot needs a one-time {size.removeprefix('about ')} speech download.",
         "approve_verb": "Download",
         "description": (f"Row-Bot will download the {model} speech model ({size}) from Hugging Face and keep it "
                         f"in {models_folder_words()}. It runs on this computer, so the sound never leaves it. "
                         "This happens once."),
         "risk_class": "medium",
         "args": {"download": f"{model} ({size})", "from": "huggingface.co"}},
        risks=(OWN_DOWNLOAD_RISK,
               f"downloads a speech model ({size}) from Hugging Face and keeps it in Row-Bot's models folder"),
        blocked_message=(f"{BLOCKED_PREFIX}transcribing needs the speech model, and downloading it needs approval, but this "
                         "chat is on Block. Install it in Settings › Voice, or change the approval level."),
        cancelled_message="The person didn't allow downloading the speech model; nothing was downloaded.",
    )
    if refusal:
        return refusal, ""
    try:
        voice.install_whisper_model()
    except disk_space.NotEnoughSpace as error:
        return f"The speech model couldn't be downloaded: {error} {disk_space.TELL_THE_PERSON}", ""
    except Exception as error:  # A network problem: said in words, nothing half-kept is used.
        return f"The speech model couldn't be downloaded: {error}", ""
    return "", line


def _speak(text: str, name: str = "", voice: str = "", speed: float = 0.0,
           pronunciations: dict[str, str] | None = None, remember: bool = False) -> str:
    from row_bot import cloud_narration
    from row_bot.tools.approval_gate import with_approval

    cloud = None if voice else sound.cloud_voice()
    chat, before, capped = _conversation(), 0, ""
    if cloud is not None:
        if not chat:
            return "Not made: this works in a conversation."
        try:
            text = sound.checked_words(text, speed=speed)
        except ValueError as error:
            return f"Not made: {error}"
        lines = [(text, speed)]
        refusal, line = cloud_voice_consent("speak", cloud, lines,
                                            cloud_narration.to_send(chat, cloud, lines, pronunciations),
                                            "a voice file", chat)
        before = cloud_narration.sent(chat, cloud)
        if speed and cloud.speed(speed) != speed:
            capped = f" {cloud.company} speaks at {cloud.speeds[1]:g}× at most, so it's {cloud.speed(speed):g}×."
    else:
        refusal, line = voice_consent("speak", "To speak")
    if refusal:
        return refusal
    try:
        # Kept before speaking, so a word taught here is said right in this file too.
        kept = sound.remember_pronunciations(pronunciations or {}) if remember and pronunciations else []
        if cloud is not None:
            kept_file, speech = cloud_narration.say(chat, _name(name, "voice", ".wav"), text, voice=cloud, speed=speed,
                                                    pronunciations=pronunciations, agreed_to=True)
            saved = str(kept_file["name"])
        else:
            speech = sound.speak(text, voice=voice, speed=speed, pronunciations=pronunciations)
            saved = _save(_name(name, "voice", ".wav"), speech.wav)
    except sound.CloudVoiceError as error:
        text = f"Not made: {error} {OWN_VOICE}"
        return with_approval(line, text) if line else text
    except ValueError as error:
        return f"Not made: {error}"
    text = (f"{_made(saved)}\nVoice file: {speech.seconds:.1f} seconds, voice {speech.voice}. Use it by that name "
            "in the video tools or send_file.")
    if cloud is not None:
        text += f" {_sent_words(cloud, cloud_narration.sent(chat, cloud) - before)}{capped}"
    taught = [word for word in kept if str((pronunciations or {}).get(word) or "").strip()]
    forgot = [word for word in kept if word not in taught]
    if taught:
        text += f" Saved how to say {', '.join(taught)} for every later voice file and video line."
    if forgot:
        text += f" Forgot how to say {', '.join(forgot)}."
    return with_approval(line, text) if line else text


class _MusicInput(BaseModel):
    seconds: float = Field(description="Its length in seconds (up to 20 minutes): the video's length.")
    mood: Literal["calm", "upbeat", "focused", "warm"] = Field(default="calm")
    beats: list[float] = Field(default_factory=list,
                               description="Seconds into the video where the music should build, e.g. [6, 20].")
    name: str = Field(default="", description="The music file's name.")


def _make_music(seconds: float, mood: str = "calm", beats: list[float] | None = None, name: str = "") -> str:
    from row_bot import music

    try:
        track = music.compose(float(seconds), mood=mood, beats=list(beats or []))  # type: ignore[arg-type]
        saved = _save(_name(name, f"music-{mood}", ".wav"), music.wav_bytes(track))
    except ValueError as error:
        return f"Not made: {error}"
    return (f"{_made(saved)}\nMusic file: {float(seconds):.1f} seconds, {mood}, original and royalty-free. Mix it "
            "under the voice in the video tools by that name.")


class _TranscribeInput(BaseModel):
    source: str = Field(description="A file in this chat (by name), a workspace path, a recording (rec-…) or a "
                                    "video edit (edit-…).")
    name: str = Field(default="", description="The subtitles file's name.")


def _source(value: str, conversation: str = "") -> tuple[str, Path | None, bytes | None, str]:
    """(label, path, bytes, suffix) of a sound file or a video, found as every tool finds files
    (``media_sources.find``)."""
    from row_bot import media_sources
    from row_bot.application.attachments import AttachmentError, read_attachment

    media = media_sources.find(value, conversation or _conversation(), kinds=_HEARD)[0]
    if media.path is not None:
        return media.label, media.path, None, media.path.suffix
    try:
        metadata, data = read_attachment(media.ref)
    except AttachmentError:
        raise media_sources.SourceError(f"{media.label} can't be read any more.") from None
    suffix = Path(str(metadata["name"])).suffix or mimetypes.guess_extension(str(metadata["mime_type"])) or ".mp4"
    return media.label, None, data, suffix


def _transcribe(source: str, name: str = "") -> str:
    from row_bot.media_sources import SourceError
    from row_bot.tools.approval_gate import with_approval

    try:
        label, path, data, suffix = _source(source)
    except (SourceError, ValueError) as error:
        return f"Not transcribed: {error}"
    refusal, line = speech_model_consent("transcribe")
    if refusal:
        return refusal
    text = _transcript(label, path, data, suffix, name)
    return with_approval(line, text) if line else text


def _transcript(label: str, path: Path | None, data: bytes | None, suffix: str, name: str) -> str:
    from row_bot import sound

    try:
        segments, language = sound.transcribe(path) if path is not None else sound.transcribe_bytes(data or b"", suffix)
    except ValueError as error:
        return f"Not transcribed: {error}"
    if not segments:
        return f"No speech was heard in {label}."
    segments = sound.written(segments)
    try:
        saved = _save(_name(name, Path(label).stem + "-subtitles", ".srt"), sound.srt(segments).encode("utf-8"))
    except ValueError as error:
        head, note = "", f" (the subtitles weren't saved: {error})"
    else:
        head, note = f"{_made(saved)}\n", ""
    lines = "\n".join(f"[{sound.clock(segment.start)}] {segment.text}" for segment in segments)
    if len(lines) > _TRANSCRIPT_CHARS:
        lines = lines[:_TRANSCRIPT_CHARS] + "\n[…the rest is in the subtitles file.]"
    words = sum(len(segment.words) for segment in segments)
    return (f"{head}Transcript of {label} ({sound.clock(segments[-1].end)}, {words} words"
            + (f", language {language}" if language else "") + f").{note}\n\n{lines}")


class SoundTool(BaseTool):

    @property
    def name(self) -> str:
        return "sound"

    @property
    def display_name(self) -> str:
        return "🎙️ Voice, music and transcripts"

    @property
    def description(self) -> str:
        return "Make voice files and original music, and transcribe audio and video, on this computer."

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def required_api_keys(self) -> dict[str, str]:
        return {}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_speak, name="speak", args_schema=_SpeakInput,
                description="Make a voice file of text (all of it) in the voice chosen in Settings › Voice: Row-Bot's own, "
                            "or ElevenLabs (asks before using credits). Returns its length."),
            StructuredTool.from_function(
                func=_make_music, name="make_music", args_schema=_MusicInput,
                description="Make original, royalty-free background music for a video's length and beats."),
            StructuredTool.from_function(
                func=_transcribe, name="transcribe", args_schema=_TranscribeInput,
                description="Transcribe audio or video locally with timings, and save subtitles."),
        ]

    def execute(self, query: str) -> str:
        return _transcribe(query)


registry.register(SoundTool())
