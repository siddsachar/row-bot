"""The Watch videos gate (5.6 W3): about ten made clips with known answers, the arms that watch them, a scorer.

Clips are drawn with Pillow and encoded by ffmpeg on this computer (no ``drawtext``, so any build works); the one
spoken word comes from Row-Bot's own local voice (Kokoro) when a copy is given, and that clip is skipped when not.
Nothing here is the owner's: clips are generated into a scratch folder, never committed. The runner drives a real
Row-Bot build headless on a scratch profile, as the computer-use suite does; results keep answers' verdicts and
timings, and the answer text only for the made clips.
"""
