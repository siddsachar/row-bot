"""ElevenLabs for voice files and videos (5.6), against a stand-in on loopback: never a real account or key."""
from __future__ import annotations

import pytest

from row_bot import sound
from row_bot.voice import cloud_tts, runtime
from tests.fixtures import elevenlabs

pytestmark = pytest.mark.subsystem


@pytest.fixture
def eleven(monkeypatch, tmp_path):
    """The person chose ElevenLabs' George in Settings › Voice, with their key saved."""
    monkeypatch.setattr(sound, "_pronunciations_path", lambda: tmp_path / "pronunciations.json")
    with elevenlabs.chosen(monkeypatch) as fake:
        yield fake


def test_the_chosen_voice_says_a_file_in_the_persons_pronunciations(eleven):
    speech = sound.speak("Meet Qwen in Row-Bot 5.6.0.", pronunciations={"Qwen": "Kwen"}, cloud_agreed=True)

    assert eleven.asked == [{"voice": "JBFqnCBsd6RMkjVDRZzb", "text": "Meet Kwen in Row Bot 5 point 6 point 0.",
                             "model": "eleven_flash_v2_5", "speed": 1, "key": elevenlabs.KEY}]
    assert speech.voice == "ElevenLabs George"
    assert speech.seconds == pytest.approx(elevenlabs.seconds_of(eleven.words[0]), abs=0.01)


def test_nothing_is_sent_before_the_person_agreed(eleven):
    with pytest.raises(sound.SoundError, match="hasn't agreed"):
        sound.speak("Hello there.")
    assert eleven.asked == []


def test_one_of_row_bots_own_voices_named_in_the_call_stays_on_this_computer(eleven, monkeypatch):
    from row_bot import tts

    monkeypatch.setattr(tts.TTSService, "is_installed", lambda _self: True)
    monkeypatch.setattr(tts.TTSService, "synthesize_wav_bytes",
                        lambda _self, text, voice=None, speed=None: cloud_tts.wav_bytes(b"\0\0" * 2400))
    assert sound.speak("Hello there.", voice="bf_emma", cloud_agreed=True).voice == "bf_emma"
    assert eleven.asked == []


def test_a_speed_stays_within_what_elevenlabs_speaks(eleven):
    for asked in (1.1, 1.5):
        sound.speak("Hello there.", speed=asked, cloud_agreed=True)
    assert [request["speed"] for request in eleven.asked] == [1.1, 1.2]


def test_a_missing_key_is_said_and_no_other_voice_speaks(eleven, monkeypatch):
    from row_bot import tts

    elevenlabs.save_key(monkeypatch, "")
    monkeypatch.setattr(tts.TTSService, "synthesize_wav_bytes", lambda *_a, **_k: pytest.fail("another voice spoke"))
    with pytest.raises(sound.SoundError, match="key isn't saved"):
        sound.speak("Hello there.", cloud_agreed=True)
    assert eleven.asked == []


@pytest.mark.parametrize("chosen", ["local", "cartesia", "gemini_tts"])
def test_any_other_choice_keeps_row_bots_own_voice_for_files(monkeypatch, chosen):
    monkeypatch.setattr(runtime, "load_voice_runtime_settings",
                        lambda: runtime.VoiceRuntimeSettings(speech_output_provider=chosen))
    assert sound.cloud_voice() is None


def test_a_voice_the_person_described_is_named_so(monkeypatch):
    monkeypatch.setattr(runtime, "load_voice_runtime_settings", lambda: runtime.VoiceRuntimeSettings(
        speech_output_provider="elevenlabs", cloud_voices={"elevenlabs": "designed"},
        designed_voices={"elevenlabs": "voiceMadeForThem"}))
    voice = sound.cloud_voice()
    assert (voice.voice_id, voice.label) == ("voiceMadeForThem", "ElevenLabs (your described voice)")
    gone = sound._cloud_failure(voice, cloud_tts.FAILED, "voice")
    assert "no longer has the voice you described" in str(gone)
