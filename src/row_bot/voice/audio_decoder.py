"""Decode a browser's recording: the file on stdin, mono 16-bit PCM on stdout.

``browser_local`` starts this with -I -S -B as a process of its own, so a broken or hostile recording can at worst
crash or stall this process, which is stopped after a time limit, and never Row-Bot. It reads with PyAV (the
decoder Whisper uses, shipped with Row-Bot): no ffmpeg program is needed. Only plain sound files are opened:
playlists and lists of other files are not read, and nothing on disk or on a network is.

Arguments: the folder PyAV is installed in, the sample rate and the longest recording in seconds.
"""

from __future__ import annotations

import io
import sys

# What browsers record and Row-Bot accepts: WebM, Ogg, MP4, WAV and MP3, by ffmpeg's names for them.
FORMATS = "webm,ogg,mp4,wav,mp3"


def main() -> None:
    packages, rate, seconds = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    sys.path.insert(0, packages)
    import av

    left = rate * seconds * 2
    options = {"format_whitelist": FORMATS, "protocol_whitelist": "none"}
    with av.open(io.BytesIO(sys.stdin.buffer.read()), options=options, metadata_errors="ignore") as recording:
        sound = recording.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)

        def write(frame: av.AudioFrame | None) -> None:
            nonlocal left
            for piece in resampler.resample(frame):
                samples = bytes(piece.planes[0])[:min(piece.samples * 2, left)]
                sys.stdout.buffer.write(samples)
                left -= len(samples)

        try:
            for packet in recording.demux(sound):
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError:
                    continue  # A damaged moment is left out; the rest is still heard.
                for frame in frames:
                    write(frame)
                if not left:
                    return
        except av.error.FFmpegError:
            pass  # A recording cut off midway keeps what was said before.
        write(None)


if __name__ == "__main__":
    main()
