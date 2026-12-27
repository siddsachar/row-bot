import { useEffect, useMemo, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import type { VideoScene, VideoSceneWrite } from '../../api/types';
import { useRuntime } from '../../runtime';
import { IconButton } from '../../ui/primitives';
import { acquire, release, resumed } from './media-urls';
import { span } from './VideoTimeline';
import { isPlanned, SHAPES } from './video-words';

/** How long a card shows over a scene, in seconds of the video. */
const CARD_SECONDS = 3;
/** A scene with no video to play here (a workspace file) shows as a still card this long, at most. */
const STILL_SECONDS = 3;

type Piece = {
  key: string;
  ref: string | null;
  start: number;
  end: number;
  speed: number;
  zoom: number[] | null;
  card: string;
  /** A title card: its words on the brand's colour, over no picture. */
  titled: boolean;
  line: string;
  voice: string | null;
};

/** The edited scenes as the preview plays them: each with its video and, while its line is unchanged, its voice. */
export function pieces(
  scenes: VideoSceneWrite[],
  shown: VideoScene[],
): Piece[] {
  const sourceRefs = new Map(
    shown.map((scene) => [scene.source, scene.source_ref ?? null]),
  );
  return scenes.map((scene, index) => {
    const made = shown.find((item) => item.scene_id === scene.scene_id);
    const [start, end] = span(scene, made);
    return {
      key: scene.scene_id || `new-${index}`,
      ref: sourceRefs.get(scene.source ?? '') ?? null,
      start,
      end,
      speed: scene.speed ?? 1,
      zoom: scene.zoom ?? null,
      card: scene.card ?? '',
      titled:
        Boolean(scene.card) && !scene.source && !(made && isPlanned(made)),
      line: scene.line ?? '',
      voice:
        made && made.voice_ref && made.line === (scene.line ?? '')
          ? made.voice_ref
          : null,
    };
  });
}

/**
 * A clip in the frame as the made video has it (`crop_box`): it fills the
 * frame around its middle, or around its zoom's region, never past its edge.
 * `clip` and `frame` are widths over heights.
 */
export function placed(zoom: number[] | null, clip: number, frame: number) {
  const [x, y, width, height] = zoom ?? [0, 0, 1, 1];
  const scale = Math.min(1 / Math.max(width, 0.05), 1 / Math.max(height, 0.05));
  const wide = Math.max(1, clip / frame);
  const tall = Math.max(1, frame / clip);
  // The view's middle stays this far in from the clip's edges.
  const within = (middle: number, edge: number) =>
    Math.min(Math.max(middle, edge), 1 - edge);
  const across = within(x + width / 2, 1 / (2 * wide * scale));
  const down = within(y + height / 2, 1 / (2 * tall * scale));
  return {
    width: `${wide * 100}%`,
    height: `${tall * 100}%`,
    transform: `scale(${scale}) translate(${-across * 100}%, ${-down * 100}%)`,
  };
}

/** The shape's name, for where its words may sit; none for any other. */
function shapeName(frame: number) {
  return SHAPES.find(({ shape }) => {
    const [width, height] = shape.split(':').map(Number);
    return height && Math.abs((frame * height) / width - 1) < 0.03;
  })?.shape;
}

/**
 * The live preview (5.3.1 B3): the edited scenes played in the client as
 * they will be made: each scene's own video from its start to its end at its
 * speed, punched in on its zoom, with its card over the first seconds and its
 * line as a caption, and its voice while its line is unchanged. A changed
 * line is said once the video is made. Nothing is rendered until Save.
 */
export function LivePreview({
  scenes,
  shown,
  captions,
  shape,
  storyboard = false,
}: {
  scenes: VideoSceneWrite[];
  shown: VideoScene[];
  captions: boolean;
  /** The video's width over its height: the preview's frame has it too. */
  shape: number;
  /** Nothing is made yet, so no line is said. */
  storyboard?: boolean;
}) {
  const { controller } = useRuntime();
  const list = useMemo(() => pieces(scenes, shown), [scenes, shown]);
  const [urls, setUrls] = useState<Record<string, string>>({});
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const video = useRef<HTMLVideoElement>(null);
  const voice = useRef<HTMLAudioElement>(null);
  const still = useRef(0);
  const [clip, setClip] = useState<number | null>(null);

  // The addresses to play from, asked for once each while the set stays the same (typing a line doesn't fetch again).
  const wanted = [...new Set(list.flatMap((piece) => [piece.ref, piece.voice]))]
    .filter((ref): ref is string => Boolean(ref))
    .sort()
    .join('|');
  useEffect(() => {
    if (!wanted) return;
    const refs = wanted.split('|');
    let live = true;
    for (const ref of refs)
      void acquire(ref, (signal) => controller.mediaAddress(ref, signal)).then(
        (url) => {
          if (live && url) setUrls((current) => ({ ...current, [ref]: url }));
        },
      );
    return () => {
      live = false;
      refs.forEach(release);
    };
  }, [controller, wanted]);
  // A clip whose H.264 this browser can't play comes again as its WebM copy (G1).
  const [webms, setWebms] = useState<string[]>([]);
  const webmWanted = webms.join('|');
  useEffect(() => {
    if (!webmWanted) return;
    const refs = webmWanted.split('|');
    let live = true;
    for (const ref of refs)
      void acquire(`${ref} webm`, (signal) =>
        controller.mediaAddress(ref, signal, true),
      ).then((url) => {
        if (live && url) setUrls((current) => ({ ...current, [ref]: url }));
      });
    return () => {
      live = false;
      refs.forEach((ref) => release(`${ref} webm`));
    };
  }, [controller, webmWanted]);

  const piece = list[Math.min(index, list.length - 1)];
  const source = piece?.ref ? urls[piece.ref] : '';
  const voiceUrl = piece?.voice ? urls[piece.voice] : '';

  function next() {
    setElapsed(0);
    if (index + 1 < list.length) setIndex(index + 1);
    else {
      setPlaying(false);
      setIndex(0);
    }
  }

  // Each scene starts from its own start, at its own speed, with its voice.
  useEffect(() => {
    const element = video.current;
    if (element && source) {
      element.currentTime = piece.start;
      element.playbackRate = piece.speed;
      if (playing) void element.play().catch(() => undefined);
    }
    const line = voice.current;
    if (line) {
      line.currentTime = 0;
      if (playing && voiceUrl) void line.play().catch(() => undefined);
      else line.pause();
    }
    window.clearTimeout(still.current);
    if (playing && piece && !source)
      still.current = window.setTimeout(
        next,
        Math.min(STILL_SECONDS, (piece.end - piece.start) / piece.speed) * 1000,
      );
    return () => window.clearTimeout(still.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, source, voiceUrl, playing]);

  if (!piece) return null;
  const cardShown = piece.card && elapsed < CARD_SECONDS;
  return (
    <div
      className="video-preview"
      aria-label={
        storyboard ? 'Preview of the storyboard' : 'Preview of your edits'
      }
    >
      <div className="video-preview-place">
        <div
          className="video-preview-stage"
          data-shape={shapeName(shape)}
          style={{ aspectRatio: shape }}
        >
          {source ? (
            <video
              ref={video}
              src={source}
              muted={Boolean(piece.voice)}
              playsInline
              style={placed(piece.zoom, clip ?? shape, shape)}
              onLoadedMetadata={(event) => {
                const { videoWidth, videoHeight } = event.currentTarget;
                setClip(videoHeight ? videoWidth / videoHeight : null);
              }}
              onTimeUpdate={(event) => {
                const element = event.currentTarget;
                setElapsed((element.currentTime - piece.start) / piece.speed);
                if (element.currentTime >= piece.end - 0.02) next();
              }}
              onEnded={next}
              onError={(event) => {
                const ref = piece.ref;
                if (!ref) return;
                const webm = webms.includes(ref);
                if (
                  resumed(event.currentTarget, () =>
                    controller.mediaAddress(ref, undefined, webm),
                  )
                )
                  return;
                if (!webm) setWebms([...webms, ref]);
              }}
              aria-label={`Scene ${index + 1}`}
            />
          ) : (
            <div
              className="video-preview-still"
              data-footage={piece.titled ? 'card' : undefined}
              aria-label={`Scene ${index + 1}`}
            >
              {piece.ref
                ? 'Loading…'
                : !piece.card &&
                  'This scene’s video shows once the video is made.'}
            </div>
          )}
          {voiceUrl && <audio ref={voice} src={voiceUrl} />}
          <div className="video-preview-words">
            {cardShown && (
              <span
                className="video-preview-card"
                data-over={piece.titled ? 'card' : 'picture'}
              >
                {piece.card}
              </span>
            )}
            {captions && piece.line && (
              <span className="video-preview-caption">{piece.line}</span>
            )}
          </div>
        </div>
      </div>
      <div className="video-preview-bar">
        <IconButton
          size="sm"
          label={playing ? 'Pause the preview' : 'Play the preview'}
          onClick={() => {
            const element = video.current;
            if (playing) {
              element?.pause();
              voice.current?.pause();
            }
            setPlaying(!playing);
          }}
        >
          {playing ? (
            <Pause size={16} aria-hidden />
          ) : (
            <Play size={16} aria-hidden />
          )}
        </IconButton>
        <span>
          Scene {index + 1} of {list.length} ·{' '}
          {storyboard ? 'lines' : 'changed lines'} aren’t said yet
        </span>
      </div>
    </div>
  );
}
