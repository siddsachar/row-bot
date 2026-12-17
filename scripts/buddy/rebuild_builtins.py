"""Rebuild the built-in living Buddies (a one-off, run by hand; not shipped).

    python scripts/buddy/rebuild_builtins.py art [pack ...]
        Cut each source painting (scripts/buddy/sources/<pack>.png) out into
        static/buddy/builtins/<pack>/art.png. Local only.

    python scripts/buddy/rebuild_builtins.py expressions [pack ...]
        Paint the six expression edits with OpenAI gpt-image-2 and turn them into
        patches.webp plus the rig's patch entries. Needs OPENAI_API_KEY in the
        environment of the terminal it runs in (the owner sets it; nothing here
        prints or stores it). Each edit is kept in .local/buddy-rebuild/<pack>/,
        so a rerun only pays for what is missing; delete a file to repaint it.
        A review sheet of every patch lands beside them.

    python scripts/buddy/rebuild_builtins.py mouths --estimate [pack ...]
        What painting the schema-3 mouths ("oo" and "ee") would take: per look,
        the edits still to paint. Spends nothing and reaches nothing.

    python scripts/buddy/rebuild_builtins.py mouths --placeholder [pack ...]
        The whole pipeline with mouths drawn here instead of painted: patches,
        atlas, schema-3 rig and a review sheet in .tmp/buddy-mouths/<pack>/.
        Never touches the shipped looks. Spends nothing.

    python scripts/buddy/rebuild_builtins.py mouths --chatgpt [--pace S] [--write] [pack ...]
        Paint the mouths with gpt-image-2 through Row-Bot's own ChatGPT-plan
        image route (the one Hatch and the image tool use), on the scratch
        profile in ROW_BOT_DATA_DIR, which must sit in this checkout's .tmp and
        be signed in to ChatGPT by its owner. Nothing here reads, prints or moves
        the sign-in. Edits are kept in .local/buddy-rebuild/<pack>/ (a rerun
        paints only what is missing); one edit at a time, S seconds apart. The
        first refusal or plan limit stops the run. Without --write it only
        stages patches, rig and review sheet beside the edits; --write puts them
        into static/buddy/builtins/<pack>/ (after the review: a look whose
        painted mouths look wrong keeps its loudness mouth, so leave it out).
        --hint TEXT adds a line to this run's prompts only (say, for a
        pixel-art look: draw it in the same pixels); delete the edit to repaint
        it. --drop mouth_o|mouth_e leaves a painted mouth out of what is written.

The hand-tuned bones in each rig.json are kept; only patches (and, when the
blink finds the same number of eyes, their exact ellipses) are replaced.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCES = ROOT / "scripts" / "buddy" / "sources"
BUILTINS = ROOT / "static" / "buddy" / "builtins"
WORK = ROOT / ".local" / "buddy-rebuild"
PACKS = ("ember", "glyph", "lumen", "orbit", "pixel", "sprout")
MODEL = "gpt-image-2"

MOUTHS = ("mouth_o", "mouth_e")
PREVIEW = ROOT / ".tmp" / "buddy-mouths"

# Importing row_bot runs data-folder repairs: point it at a throwaway folder, never a real profile.
os.environ.setdefault("ROW_BOT_DATA_DIR", tempfile.mkdtemp(prefix="buddy-rebuild-"))
os.environ.setdefault("ROW_BOT_INSTALL_COUNT", "0")
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image  # noqa: E402

from row_bot.buddy import living_art, living_hatch  # noqa: E402


def art(pack: str) -> None:
    cut = living_art.cut_out((SOURCES / f"{pack}.png").read_bytes(), size=living_hatch.ART_SIZE)
    (BUILTINS / pack / "art.png").write_bytes(cut.png)
    print(f"{pack}: art.png {len(cut.png) // 1024} KB, base {cut.base:.3f}, noise {cut.background_noise:.1f}")


def _paint(client, base_png: bytes, prompt: str) -> bytes:
    response = client.images.edit(model=MODEL, image=[("base.png", base_png, "image/png")], prompt=prompt,
                                  size="1024x1024", quality="high", n=1)
    return base64.b64decode(response.data[0].b64_json)


def _face(rig: dict) -> tuple[float, float, float, float]:
    head = next(bone for bone in rig["bones"] if bone["id"] == "head")
    cx, cy = head.get("center", head["pivot"])
    rx, ry = head["radius"]
    return (cx - rx * 1.25, cy - ry * 1.3, cx + rx * 1.25, cy + ry * 1.35)


def expressions(pack: str, client) -> None:
    folder = BUILTINS / pack
    work = WORK / pack
    work.mkdir(parents=True, exist_ok=True)
    art_png = (folder / "art.png").read_bytes()
    rig = json.loads((folder / "rig.json").read_text(encoding="utf-8"))
    cut = living_art.cut_out(art_png, size=living_hatch.ART_SIZE)
    base = living_hatch.edit_source(art_png)
    (work / "base.png").write_bytes(base)
    patches: dict[str, living_hatch.Patch] = {}
    for kind in living_hatch.EXPRESSIONS:
        edited = work / f"{kind}.png"
        if not edited.exists():
            print(f"{pack}: painting {kind} …", flush=True)
            edited.write_bytes(_paint(client, base, living_hatch.EXPRESSION_PROMPTS[kind]))
        patch = living_hatch.extract_patch(kind, cut, edited.read_bytes(), _face(rig))
        if patch is None:
            print(f"{pack}: {kind} dropped (nothing changed, or the character drifted)")
        else:
            patches[kind] = patch
    if not patches:
        print(f"{pack}: no patches")
        return
    atlas, meta = living_hatch.pack_atlas(list(patches.values()))
    (folder / living_hatch.PATCHES_FILE).write_bytes(atlas)
    rig["patches"] = meta
    blink = patches.get("blink")
    if blink and len(blink.mask_boxes[:3]) == len(rig["eyes"]):
        rig["eyes"] = [living_hatch._ellipse(box) for box in sorted(blink.mask_boxes[:3], key=lambda box: box[0])]
    (folder / "rig.json").write_text(json.dumps(rig, indent=2) + "\n", encoding="utf-8", newline="\n")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["patches"] = living_hatch.PATCHES_FILE
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    _review(work, art_png, patches)
    print(f"{pack}: patches {sorted(patches)} -> {living_hatch.PATCHES_FILE} {len(atlas) // 1024} KB; review in {work / 'review.png'}")


def _review(work: pathlib.Path, art_png: bytes, patches: dict[str, living_hatch.Patch]) -> None:
    """The art, then the art with each patch on, on white and on near-black."""
    with Image.open(io.BytesIO(art_png)) as source:
        base = source.convert("RGBA")
    size = 256
    tiles = [("art", base)]
    for kind, patch in patches.items():
        tile = base.copy()
        x, y = round(patch.at[0] * base.width), round(patch.at[1] * base.height)
        tile.alpha_composite(patch.image, (x, y))
        tiles.append((kind, tile))
    sheet = Image.new("RGBA", (size * len(tiles), size * 2), (255, 255, 255, 255))
    for column, (_, tile) in enumerate(tiles):
        for row, colour in enumerate(((255, 255, 255, 255), (22, 22, 26, 255))):
            cell = Image.new("RGBA", tile.size, colour)
            cell.alpha_composite(tile)
            sheet.paste(cell.resize((size, size), Image.Resampling.LANCZOS), (column * size, row * size))
    sheet.convert("RGB").save(work / "review.png")


# ── Painted mouths (pack schema 3) ─────────────────────────────────────────


def living_looks() -> list[str]:
    """Every built-in look with a rig (Minimal is an orb, with nothing to paint)."""
    return sorted(folder.name for folder in BUILTINS.iterdir() if (folder / "rig.json").is_file())


def _shipped_patches(folder: pathlib.Path, rig: dict) -> dict[str, living_hatch.Patch]:
    """The look's patches as shipped, cut back out of its atlas, so the mouths join them."""
    with Image.open(folder / living_hatch.PATCHES_FILE) as source:
        atlas = source.convert("RGBA")
    patches = {}
    for kind, entry in rig.get("patches", {}).items():
        x, y, width, height = entry["atlas"]
        patches[kind] = living_hatch.Patch(kind, atlas.crop((x, y, x + width, y + height)), tuple(entry["at"]))
    return patches


def _with_patch(art_png: bytes, patch: living_hatch.Patch) -> bytes:
    """The art with one patch on (the look saying 'ah', say), as a PNG."""
    with Image.open(io.BytesIO(art_png)) as source:
        art = source.convert("RGBA")
    x, y, width, height = patch.at
    image = patch.image.resize((round(width * art.width), round(height * art.height)), Image.Resampling.LANCZOS)
    art.alpha_composite(image, (round(x * art.width), round(y * art.height)))
    out = io.BytesIO()
    art.save(out, "PNG")
    return out.getvalue()


def _mouth_at(rig: dict) -> tuple[float, float, float]:
    """Where the look's mouth is (normalised on the art) and how wide; a mouthless look's talk patch stands in."""
    if rig.get("mouth"):
        (x, y), (rx, _) = rig["mouth"]["center"], rig["mouth"]["radius"]
        return x, y, max(rx, 0.018)
    x, y, width, height = rig["patches"]["talk"]["at"]
    return x + width / 2, y + height * 0.62, width * 0.12


def placeholder_paint(base_png: bytes, kind: str, rig: dict) -> bytes:
    """A stand-in for a painted edit: the base with a plain dark mouth drawn on, for proving the pipeline."""
    from PIL import ImageDraw

    with Image.open(io.BytesIO(base_png)) as source:
        image = source.convert("RGB")
    x, y, half = _mouth_at(rig)
    cx, cy, side = x * image.width, y * image.height, half * image.width
    rx, ry = (side * 0.75, side * 0.85) if kind == "mouth_o" else (side * 1.6, side * 0.45)
    ImageDraw.Draw(image).ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=(48, 22, 34),
                                  outline=(20, 10, 14), width=3)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def chatgpt_painter(hint: str = ""):
    """gpt-image-2 edits through Row-Bot's own ChatGPT-plan route, on the scratch profile's own sign-in."""
    profile = pathlib.Path(os.environ["ROW_BOT_DATA_DIR"]).resolve()
    if not profile.is_relative_to((ROOT / ".tmp").resolve()):
        sys.exit("Set ROW_BOT_DATA_DIR to the signed-in scratch profile inside this checkout's .tmp.")
    from row_bot.providers.codex_media import CODEX_IMAGE_MODEL, codex_image, codex_images_plan_note

    if note := codex_images_plan_note():
        sys.exit(note)

    def paint(base_png: bytes, kind: str, _rig: dict) -> bytes:
        source = "data:image/png;base64," + base64.b64encode(base_png).decode("ascii")
        prompt = f"{living_hatch.EXPRESSION_PROMPTS[kind]} {hint}".strip()
        painted = codex_image(CODEX_IMAGE_MODEL, prompt, size="1024x1024",
                              quality="high", source=source)
        if not painted:
            raise RuntimeError("ChatGPT sent no image back.")
        return base64.b64decode(painted)

    return paint


def estimate(packs: list[str]) -> None:
    """Per look, the mouth edits still to paint; the totals. Reaches nothing."""
    total = 0
    print(f"{'look':8}  {'mouth':6}  to paint")
    for pack in packs:
        rig = json.loads((BUILTINS / pack / "rig.json").read_text(encoding="utf-8"))
        missing = [kind for kind in MOUTHS if not (WORK / pack / f"{kind}.png").exists()]
        total += len(missing)
        shown = "drawn" if rig.get("mouth") else "none"
        print(f"{pack:8}  {shown:6}  {len(missing)} ({', '.join(missing) or 'all kept'})")
    print(f"{len(packs)} looks, {total} image edits (gpt-image-2, 1024x1024, high), one at a time.")
    print("On the ChatGPT plan they cost no money: each counts against the plan's image limit (a Free plan has "
          "none). The first look's run times one edit; the rest follow at that pace.")


def mouths(pack: str, paint, *, work_root: pathlib.Path, pace: float, write: bool,
           drop: tuple[str, ...] = ()) -> bool:
    """Paint (or reuse) the look's two mouth edits, then build its schema-3 patches, rig and review sheet."""
    folder = BUILTINS / pack
    work = work_root / pack
    work.mkdir(parents=True, exist_ok=True)
    art_png = (folder / "art.png").read_bytes()
    rig = json.loads((folder / "rig.json").read_text(encoding="utf-8"))
    cut = living_art.cut_out(art_png, size=living_hatch.ART_SIZE)
    patches = _shipped_patches(folder, rig)
    # Like a Hatch, "oo" and "ee" are edited from the look's own open 'ah', so they keep its style and place.
    base = living_hatch.edit_source(_with_patch(art_png, patches["talk"]))
    (work / "base.png").write_bytes(base)
    for position, kind in enumerate(MOUTHS):
        edited = work / f"{kind}.png"
        if not edited.exists():
            if position and pace:
                time.sleep(pace)
            print(f"{pack}: painting {kind} …", flush=True)
            started = time.monotonic()
            edited.write_bytes(paint(base, kind, rig))
            print(f"{pack}: {kind} in {time.monotonic() - started:.0f} s", flush=True)
        patch = living_hatch.extract_patch(kind, cut, edited.read_bytes(), _face(rig))
        if patch is None:
            print(f"{pack}: {kind} dropped (nothing changed, or the character drifted)")
        elif kind not in drop:
            patches[kind] = patch
    painted = [kind for kind in MOUTHS if kind in patches]
    atlas, meta = living_hatch.pack_atlas(list(patches.values()))
    rig["patches"] = meta
    if painted:
        rig["schema"] = 3
    _review(work, art_png, {kind: patches[kind] for kind in ("talk", *painted) if kind in patches})
    target = folder if write else work
    (target / living_hatch.PATCHES_FILE).write_bytes(atlas)
    (target / "rig.json").write_text(json.dumps(rig, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{pack}: mouths {painted or 'none'}; {len(atlas) // 1024} KB atlas in {target}; "
          f"review {work / 'review.png'}")
    return len(painted) == len(MOUTHS) - len(drop)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("art", "expressions", "mouths"))
    parser.add_argument("packs", nargs="*", metavar="pack", help="default: all six (mouths: every living look)")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--estimate", action="store_true", help="mouths: count what is left to paint")
    how.add_argument("--placeholder", action="store_true", help="mouths: draw stand-in mouths, paint nothing")
    how.add_argument("--chatgpt", action="store_true", help="mouths: paint on the scratch profile's ChatGPT plan")
    parser.add_argument("--pace", type=float, default=20.0, help="mouths: seconds between paintings")
    parser.add_argument("--write", action="store_true", help="mouths: put the result into the shipped look")
    parser.add_argument("--hint", default="", help="mouths: a line added to this run's prompts only")
    parser.add_argument("--drop", action="append", choices=MOUTHS, default=[],
                        help="mouths: leave this painted mouth out of what is written")
    arguments = parser.parse_args()
    if arguments.step == "mouths":
        packs = arguments.packs or living_looks()
        if unknown := sorted(set(packs) - set(living_looks())):
            parser.error(f"unknown look: {', '.join(unknown)}")
        if arguments.estimate:
            estimate(packs)
            return
        if arguments.placeholder:
            if arguments.write:
                parser.error("placeholder mouths never go into a shipped look")
            for pack in packs:
                mouths(pack, placeholder_paint, work_root=PREVIEW, pace=0, write=False)
            return
        if not arguments.chatgpt:
            parser.error("mouths needs --estimate, --placeholder or --chatgpt")
        paint = chatgpt_painter(arguments.hint)
        for pack in packs:
            try:
                mouths(pack, paint, work_root=WORK, pace=arguments.pace, write=arguments.write,
                       drop=tuple(arguments.drop))
            except RuntimeError as refused:  # A plan limit or a refusal: stop, never another provider.
                sys.exit(f"{pack}: stopped: {refused}")
        return
    packs = arguments.packs or list(PACKS)
    if unknown := sorted(set(packs) - set(PACKS)):
        parser.error(f"unknown pack: {', '.join(unknown)}")
    if arguments.step == "art":
        for pack in packs:
            art(pack)
        return
    if not os.environ.get("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set in this terminal.")
    from openai import OpenAI

    client = OpenAI()
    for pack in packs:
        expressions(pack, client)


if __name__ == "__main__":
    main()
