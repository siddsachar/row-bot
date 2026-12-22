"""Decode a recording or a sound file: mono 16-bit PCM on stdout.

Row-Bot starts this with -I -S -B as a process of its own, so a broken or hostile file can at worst crash or stall
this process, which is stopped after a time limit, and never Row-Bot. It reads with PyAV (the decoder Whisper uses,
shipped with Row-Bot): no ffmpeg program is needed. Only plain sound and video containers are opened: playlists and
lists of other files are not read, and nothing else on disk or on a network is.

Arguments: the folder PyAV is installed in, the sample rate and the most seconds to decode; then, for a file, the
second to start from and its path. Without a path the recording is read from stdin (a browser's recording).
"""

from __future__ import annotations

import io
import sys

# What browsers record and Row-Bot accepts: WebM, Ogg, MP4, WAV and MP3, by ffmpeg's names for them.
FORMATS = "webm,ogg,mp4,wav,mp3"
# What a chat app's voice note or a sound or video file to transcribe may be: those, and FLAC, AAC, AMR (WhatsApp),
# AVI, ASF (WMA and WMV), AIFF, CAF (iPhone), MPEG and its streams, FLV and Wave64. ("webm" is Matroska too, and
# "mp4" is MOV and M4A.)
FILE_FORMATS = FORMATS + ",flac,aac,amr,avi,asf,aiff,caf,mpeg,mpegts,flv,w64"


def main() -> None:
    packages, rate, seconds = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
    start, path = (float(sys.argv[4]), sys.argv[5]) if len(sys.argv) > 5 else (0.0, "")
    sys.path.insert(0, packages)
    import av

    left = int(rate * seconds) * 2
    options = {"format_whitelist": FILE_FORMATS if path else FORMATS, "protocol_whitelist": "none"}
    # A file is read through Python's own file, so the decoder itself opens nothing by name.
    source = open(path, "rb") if path else io.BytesIO(sys.stdin.buffer.read())  # noqa: SIM115
    with source, av.open(source, options=options, metadata_errors="ignore") as recording:
        if not recording.streams.audio:
            sys.exit(3)  # Nothing to hear.
        sound = recording.streams.audio[0]
        if start > 0:
            recording.seek(int(start * av.time_base), backward=True)
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        written = False

        def write(frame: av.AudioFrame | None) -> None:
            nonlocal left, written
            for piece in resampler.resample(frame):
                samples = bytes(piece.planes[0])[:piece.samples * 2]
                if not written and frame is not None and frame.time is not None and frame.time < start:
                    samples = samples[int(round((start - frame.time) * rate)) * 2:]  # A seek lands before *start*.
                samples = samples[:left]
                sys.stdout.buffer.write(samples)
                left -= len(samples)
                written = written or bool(samples)

        try:
            for packet in recording.demux(sound):
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:
                    continue  # A damaged moment is left out; the rest is still heard.
                for frame in frames:
                    if frame.time is not None and frame.time + frame.samples / (frame.sample_rate or 1) <= start:
                        continue  # Before the part asked for.
                    write(frame)
                if not left:
                    return
        except av.error.FFmpegError:
            pass  # A file cut off midway keeps what was said before.
        write(None)


if __name__ == "__main__":
    main()
