import {
  type MouseEvent as ReactMouseEvent,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  Blend,
  Clapperboard,
  CircleAlert,
  Copy,
  Film,
  Music,
  RectangleHorizontal,
  CircleCheck,
  Download,
  Repeat,
  RotateCcw,
  Square,
  StepBack,
  StepForward,
  VolumeX,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  VideoPanelRequest,
  VideoProjectMake,
  VideoProjectView,
  VideoSceneWrite,
} from '../../api/types';
import {
  type CapabilityResult,
  type SavedFile,
  unavailable,
} from '../../platform/types';
import { writeClipboardText } from '../../platform/clipboard';
import { useClientSelector, useRuntime } from '../../runtime';
import {
  Button,
  Disclosure,
  ErrorState,
  IconButton,
  Segmented,
  Select,
  Skeleton,
  StatusDot,
  Toggle,
} from '../../ui/primitives';
import { useNoticeClearance } from '../../ui/notice-clearance';
import { useNotify, useOverlay } from '../../ui/overlays';
import { shortTime } from '../shell/conversation-groups';
import { announceSaved } from '../shell/save-file';
import { editLive } from '../shell/video-edits';
import { LivePreview } from './LivePreview';
import { acquire, readAhead, release, resumed } from './media-urls';
import { keepPlace, type PanelPlace } from './panel-place';
import { PublishKit } from './PublishKit';
import { StoryboardCard } from './StoryboardCard';
import { useVoiceChoices, VideoBrandEditor } from './VideoBrandEditor';
import { VideoConflict } from './VideoConflict';
import { keepVideoDraft, readVideoDraft } from './video-drafts';
import { VideoMusic } from './VideoMusic';
import { VideoTimeline } from './VideoTimeline';
import { VoiceAsk, voiceAskWords } from './VoiceAsk';
import {
  CAPTION_STYLES,
  type CaptionStyle,
  chapterLines,
  GRADES,
  type Grade,
  SHAPES,
  type VideoDraft,
  type VideoLook,
  clockWords,
  draftOf,
  shapeOf,
  lookChanges,
  isPlanned,
  musicSections,
  musicWords,
  shapeHint,
  isDirty,
  sceneSeconds,
  speakersOf,
  statusWords,
  versionWords,
} from './video-words';
import { tellVideoView } from './video-views';

/** One frame at 30 frames a second: what the frame-step buttons move. */
const FRAME = 1 / 30;
const POLL_MS = 1500;

/** Its video, or another shape of it, is being made. */
function beingMade(view: VideoProjectView): boolean {
  return (
    view.status === 'voicing' ||
    view.status === 'rendering' ||
    Boolean(view.exports_starting?.length) ||
    view.exports.some((item) => editLive(item.edit))
  );
}

type Draft = VideoDraft;
/**
 * Each project's open panel, so one made anew at once in its place (from
 * beside the chat to full screen) goes on where it was. Closed, it goes.
 */
type Open = {
  view: VideoProjectView;
  shown: number | undefined;
  mode: 'scenes' | 'timeline';
  brandOpen: boolean;
  history: Draft[];
  place: PanelPlace | null;
};
const open = new Map<string, Open>();
const WIDE = '(min-width: 768px)';

/** True on a desktop-sized window: the timeline is one click away there; a phone edits by scenes. */
function useWide(): boolean {
  const [wide, setWide] = useState(
    () => window.matchMedia?.(WIDE).matches ?? true,
  );
  useEffect(() => {
    const query = window.matchMedia?.(WIDE);
    if (!query) return;
    const update = () => setWide(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  return wide;
}

/**
 * A video project beside its chat (5.3.1 B3): the player, then the video as
 * storyboard cards (C1). A new video starts as a storyboard: nothing is made
 * until the person presses Make, after approving its scenes or commenting on
 * them (a comment reaches Row-Bot as their message in the chat). Each scene's
 * line is edited as text (re-voiced when the video is made), with its speed,
 * its card and its trim; scenes move and go. Saving makes a new version, and
 * the video again once it was made; every version stays, so going back is one
 * tap. Once made, the review card shows the checks, and Post to X or Save to
 * the workspace go through Row-Bot, with their own approvals.
 */
export default function VideoPanel({
  conversationId,
  projectId,
  visible,
}: {
  conversationId: string;
  projectId: string;
  visible: boolean;
}) {
  const { controller, platform } = useRuntime();
  const notify = useNotify();
  const overlay = useOverlay();
  const [before] = useState(() => open.get(projectId));
  const [view, setView] = useState<VideoProjectView | null>(
    before?.view ?? null,
  );
  const [shown, setShown] = useState<number | undefined>(before?.shown);
  // Unsaved changes are the video's, not one version's: a newer version never takes their place unasked.
  const [held, setHeld] = useState(() => ({
    projectId,
    kept: readVideoDraft(projectId),
  }));
  if (held.projectId !== projectId)
    setHeld({ projectId, kept: readVideoDraft(projectId) });
  const { kept } = held;
  const draft =
    view?.project_id === projectId && view.number === view.latest
      ? (kept?.draft ?? null)
      : null;
  const [failed, setFailed] = useState('');
  // Why a press did nothing: said beside what was pressed, until the next press.
  const [problem, setProblem] = useState<{ at: string; text: string } | null>(
    null,
  );
  const pressedAt = useRef('');
  const fail = (text: string, at = pressedAt.current) =>
    setProblem({ at, text });
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [url, setUrl] = useState('');
  const [loop, setLoop] = useState(false);
  const [mode, setMode] = useState<'scenes' | 'timeline'>(
    before?.mode ?? 'scenes',
  );
  // The brand kit loads the first time its section opens.
  const [brandOpen, setBrandOpen] = useState(before?.brandOpen ?? false);
  const voices = useVoiceChoices();
  const [time, setTime] = useState(0);
  const history = useRef<Draft[]>(before?.history ?? []);
  const wide = useWide();
  const player = useRef<HTMLVideoElement>(null);

  /** *base*: the version these changes are for from now on; else the one they were first made on. */
  function setDraft(next: Draft | null, base?: number) {
    if (!next) history.current = [];
    if (next && !view) return;
    const started = kept && dirty ? kept : null;
    const now = next && {
      draft: next,
      base: base ?? started?.base ?? view!.number,
      was: started?.was ?? draftOf(view!),
      about:
        started?.about ??
        Object.fromEntries(
          view!.scenes.map(({ scene_id, footage, shows, cue }) => [
            scene_id,
            { footage, shows, cue },
          ]),
        ),
    };
    keepVideoDraft(
      conversationId,
      projectId,
      now && isDirty(view!, now.draft) ? now : null,
    );
    setHeld({ projectId, kept: now });
  }
  const status = view?.status;
  const working = status === 'voicing' || status === 'rendering';
  // A step in the chat may have changed this video (a comment on a card): the panel follows it. What the person is
  // in the middle of stays as they have it.
  const revision = useClientSelector((value) =>
    value.projection?.conversation_id === conversationId
      ? value.projection?.checkpoint_revision
      : undefined,
  );
  const seenRevision = useRef(revision);
  useEffect(() => {
    if (revision === seenRevision.current) return;
    seenRevision.current = revision;
    setAttempt((value) => value + 1);
  }, [revision]);
  useEffect(() => {
    if (!visible) return;
    const abort = new AbortController();
    let timer = 0;
    const read = () =>
      controller.videoProject(projectId, shown, abort.signal).then(
        (next) => {
          if (!next) return;
          setView(next);
          setFailed('');
          if (beingMade(next)) timer = window.setTimeout(read, POLL_MS);
        },
        (cause) => {
          if (!abort.signal.aborted) setFailed(clientError(cause).message);
        },
      );
    void read();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [controller, projectId, shown, visible, attempt]);

  // The video's card in the chat follows what is made or changed here.
  useEffect(() => {
    if (view) tellVideoView(view);
  }, [view]);

  const reference = status === 'made' ? (view?.edit?.media_ref ?? '') : '';
  // A browser that can't play the video's H.264 plays its WebM copy (G1).
  const [webmFor, setWebmFor] = useState('');
  const webm = Boolean(reference) && webmFor === reference;
  useEffect(() => {
    if (!reference) {
      setUrl('');
      return;
    }
    let live = true;
    const key = webm ? `${reference} webm` : reference;
    void acquire(key, (signal) =>
      controller.mediaAddress(reference, signal, webm),
    ).then((next) => {
      if (live) setUrl(next);
    });
    return () => {
      live = false;
      release(key);
    };
  }, [controller, reference, webm]);

  const scenes = view?.scenes ?? [];
  const edited = draft ?? (view ? draftOf(view) : null);
  const dirty = view && draft ? isDirty(view, draft) : false;
  const conflict = Boolean(view && kept && dirty && kept.base !== view.latest);
  // Save comes over the panel's foot: only a field typed in right there moves, to just above it.
  const saveBar = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const bar = saveBar.current;
    const panel = bar?.parentElement;
    const field = document.activeElement;
    if (!dirty || !panel || !field || !panel.contains(field)) return;
    const under =
      field.getBoundingClientRect().bottom - bar.getBoundingClientRect().top;
    if (under > 0) panel.scrollTop += under + 8;
  }, [dirty]);
  useNoticeClearance(() => saveBar.current, [dirty]);
  // Save and Discard go with their bar: pressed from the keyboard, its place goes back to where the person was
  // working (else the versions), never to the top of the page (U66). Still unsaved, it stays on the button.
  const lastField = useRef<HTMLElement | null>(null);
  const pressed = useRef<HTMLElement | null>(null);
  const versions = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    const button = pressed.current;
    if (!button || busy) return;
    pressed.current = null;
    const lost = () =>
      !document.activeElement || document.activeElement === document.body;
    if (!lost()) return;
    if (button.isConnected) button.focus();
    if (lost() && lastField.current?.isConnected) lastField.current.focus();
    if (lost()) versions.current?.focus();
  });
  /** A press that came from the keyboard (or a screen reader), which has a place to lose. */
  function pressedByKey(event: ReactMouseEvent<HTMLElement>) {
    pressed.current = event.detail === 0 ? event.currentTarget : null;
  }
  const root = useRef<HTMLElement>(null);
  const place = useRef<PanelPlace | null>(null);
  const loaded = view?.project_id === projectId;
  useLayoutEffect(() => {
    const panel = root.current;
    if (!loaded || !panel) return;
    place.current = before?.view.project_id === projectId ? before.place : null;
    return keepPlace(panel, place.current, (next) => {
      place.current = next;
      const own = open.get(projectId);
      if (own) own.place = next;
    });
  }, [before, loaded, projectId]);
  useLayoutEffect(() => {
    if (!view || !loaded) return;
    const own: Open = {
      view,
      shown,
      mode,
      brandOpen,
      history: history.current,
      place: place.current,
    };
    open.set(projectId, own);
    return () => {
      if (open.get(projectId) === own) open.delete(projectId);
    };
  }, [view, loaded, shown, mode, brandOpen, projectId, draft]);
  // Its video's shape; before it's made, the shape it will have, else the one the version before had.
  const known = view ? shapeOf(view) : null;
  const [seen, setSeen] = useState({ projectId, shape: known });
  if (projectId !== seen.projectId || (known && known !== seen.shape))
    setSeen({ projectId, shape: known });
  const shape = known ?? seen.shape ?? 16 / 9;
  const changed = useMemo(() => new Set(view?.changed ?? []), [view]);
  const latest = view ? view.number === view.latest : true;

  /** An edit, kept so Ctrl+Z on the timeline can take it back. */
  function edit(next: Draft) {
    if (edited) history.current.push(edited);
    setDraft(next);
  }
  function undo() {
    const previous = history.current.pop();
    if (previous) setDraft(previous);
  }
  function change(index: number, patch: Partial<VideoSceneWrite>) {
    if (!view || !edited) return;
    edit({
      ...edited,
      scenes: edited.scenes.map((scene, at) =>
        at === index ? { ...scene, ...patch } : scene,
      ),
    });
  }
  function setLook(patch: Partial<VideoLook>) {
    if (edited) edit({ ...edited, look: { ...edited.look, ...patch } });
  }
  function move(index: number, by: -1 | 1) {
    if (!edited) return;
    const next = [...edited.scenes];
    const [scene] = next.splice(index, 1);
    next.splice(index + by, 0, scene);
    edit({ ...edited, scenes: next });
  }
  function remove(index: number) {
    if (!edited || edited.scenes.length < 2) return;
    edit({
      ...edited,
      scenes: edited.scenes.filter((_, at) => at !== index),
    });
  }

  async function act(run: () => Promise<VideoProjectView | undefined>) {
    const at = pressedAt.current;
    setBusy(true);
    setProblem(null);
    setNotice('');
    try {
      const next = await run();
      if (next) {
        setView(next);
        setShown(undefined);
        setDraft(null);
        // Being made now (the video, or another shape of it): read it again until it's made.
        if (beingMade(next)) setAttempt((value) => value + 1);
      }
      return next;
    } catch (cause) {
      const failure = clientError(cause);
      // A newer version is there: read it, and the person chooses which to keep.
      if (failure.code === 'video_project_stale')
        setAttempt((value) => value + 1);
      if (failure.code !== 'video_project_stale' || !dirty)
        fail(failure.message, at);
      // More would go to the cloud voice than was shown: read what it is now, to ask again.
      if (failure.code === 'video_project_asks_voice')
        setAttempt((value) => value + 1);
    } finally {
      setBusy(false);
    }
    return undefined;
  }
  const makeWith = (...choice: [VideoProjectMake?]) =>
    act(() => controller.makeVideoProject?.(projectId, ...choice));
  /** The person's yes before its lines go to their cloud voice; closing it sends nothing. */
  function askVoice(ask: NonNullable<VideoProjectView['voice_ask']>) {
    overlay.open({
      title: `Send the words to ${ask.company}?`,
      description: voiceAskWords(ask),
      content: (
        <VoiceAsk
          ask={ask}
          onChoose={(voice) =>
            void makeWith(
              voice === 'cloud'
                ? { voice, characters: ask.characters }
                : { voice },
            )
          }
        />
      ),
    });
  }
  /** A change to a made video is made at once, so one that waits for that yes asks now. */
  async function actThenMake(run: () => Promise<VideoProjectView | undefined>) {
    const drafted = view?.status === 'draft';
    const next = await act(run);
    if (next?.voice_ask && !drafted) askVoice(next.voice_ask);
  }
  const save = () => {
    if (!view || !edited) return undefined;
    // Only the voices the person changed: each is kept with its character in Library › Media.
    const before = draftOf(view);
    const cast = Object.entries(edited.cast)
      .filter(([name, voice]) => voice && before.cast[name] !== voice)
      .map(([name, voice]) => ({ name, voice }));
    return actThenMake(() =>
      controller.changeVideoProject(projectId, {
        base: view.number,
        scenes: edited.scenes,
        captions: edited.captions,
        ...((edited.silent ?? before.silent) !== before.silent
          ? { silent: edited.silent }
          : {}),
        brand: edited.brand,
        voice: edited.voice,
        ...(edited.musicFrom
          ? { music_from: edited.musicFrom }
          : edited.music !== view.music
            ? { music: edited.music }
            : {}),
        ...(cast.length ? { cast } : {}),
        ...lookChanges(view, edited.look),
        note: 'Edited in the panel',
      }),
    );
  };
  /** The newer version, or the person's changes, now made on it: saved, they are the version after it. */
  function choose(mine: boolean) {
    if (!view || !kept || !mine) return setDraft(null);
    const there = new Set(view.scenes.map((scene) => scene.scene_id));
    setDraft(
      {
        ...kept.draft,
        // A scene the newer version no longer has is still what it was.
        scenes: kept.draft.scenes.map((scene) =>
          scene.scene_id && !there.has(scene.scene_id)
            ? { ...kept.about[scene.scene_id], ...scene }
            : scene,
        ),
      },
      view.latest,
    );
  }
  const restore = (number: number) =>
    actThenMake(() => controller.restoreVideoProject(projectId, number));

  /**
   * The person's request, sent to Row-Bot as their message in this chat; a
   * storyboard's request says which of the panel's buttons sent it.
   */
  async function ask(
    text: string,
    action?: VideoPanelRequest['action'],
  ): Promise<boolean> {
    const at = pressedAt.current;
    setBusy(true);
    setProblem(null);
    setNotice('');
    try {
      const seen = await controller.controlsSettled?.(conversationId);
      const workspace = await controller.workspaceFor(conversationId);
      const selection = workspace.controls.model_selection;
      if (!selection) throw { code: 'model_selection_required' };
      const snapshot = controller.getSnapshot();
      const receipt = await controller.intent(
        conversationId,
        'conversation.submit',
        {
          submission_id: crypto.randomUUID(),
          text,
          attachment_refs: [],
          model_selection: selection,
          ...(action ? { video_panel: { action } } : {}),
        },
        snapshot.conversation?.id === conversationId
          ? snapshot.conversation.revision
          : workspace.revision,
        undefined,
        { seen },
      );
      if (receipt.status !== 'accepted' && receipt.status !== 'completed')
        throw { code: receipt.code ?? 'operation_uncertain' };
      setNotice('Asked Row-Bot in the chat.');
      controller.showLatest();
      return true;
    } catch (cause) {
      fail(clientError(cause).message, at);
      return false;
    } finally {
      setBusy(false);
    }
  }

  // The desktop app's Save dialog (Exports while it reconnects), or a browser download.
  async function download(edit = view?.edit) {
    if (edit?.media_ref)
      await saveFile(edit.media_ref, edit.output_name || 'video.mp4');
  }
  async function saveFile(ref: string, name: string) {
    const at = pressedAt.current;
    const result = await platform
      .save(ref, name)
      .catch((): CapabilityResult<SavedFile> =>
        unavailable('operation_failed'),
      );
    if (result.status === 'cancelled') return;
    if (result.status !== 'ok') {
      fail(
        result.reason === 'user_gesture_required'
          ? 'Press Download again to save it.'
          : `Couldn't download ${name}. Try again.`,
        at,
      );
      return;
    }
    setProblem(null);
    announceSaved(notify, result.value, name);
  }

  function step(by: number) {
    const video = player.current;
    if (!video) return;
    video.pause();
    video.currentTime = Math.max(0, video.currentTime + by);
  }
  function seek(at: number) {
    const video = player.current;
    if (!video) return;
    video.currentTime = at;
    void video.play().catch(() => undefined);
  }

  if (failed && !view)
    return (
      <ErrorState
        title="Couldn't open this video"
        action={
          <Button onClick={() => setAttempt((value) => value + 1)}>
            Try again
          </Button>
        }
      >
        {failed}
      </ErrorState>
    );
  if (!view || !edited)
    return (
      <div className="video-panel">
        <Skeleton label="Opening the video" />
      </div>
    );

  const words = statusWords(view);
  const storyboard = view.status === 'draft' && latest;
  const preview = dirty || storyboard;
  const planned = scenes.filter(isPlanned).length;
  const approved = scenes.filter((scene) => scene.approved).length;
  const lengths = edited.scenes.map((scene) =>
    sceneSeconds(
      scene,
      scenes.find((item) => item.scene_id === scene.scene_id),
    ),
  );
  const total = lengths.every((value) => value !== null)
    ? lengths.reduce<number>((sum, value) => sum + (value ?? 0), 0)
    : null;
  const makes = scenes.map((scene) => scene.made ?? '');
  const speakers = speakersOf(edited);
  const silent = edited.silent ?? false;
  const speakerList = `video-speakers-${projectId}`;
  const music = musicWords(view);
  const sections = music && view.music === 'fit' ? musicSections(scenes) : [];
  const partial = view.status === 'made' && makes.includes('reused');
  // Footage still to make (an AI shot) is Row-Bot's: Make asks it in the chat.
  const make = (event: ReactMouseEvent<HTMLElement>) => {
    pressedByKey(event);
    return planned
      ? void ask(
          `Make the video "${view.title}" (${view.project_id}) from its storyboard, version ${view.number}.`,
          'make',
        )
      : view.voice_ask
        ? askVoice(view.voice_ask)
        : void makeWith();
  };
  const versionLabel = (number: number) => {
    const item = view.versions.find((entry) => entry.number === number);
    return item ? versionWords(item) : `Version ${number}`;
  };
  const reviewed = view.status === 'made' && view.checks.length > 0;
  const emptyStage = !preview && !url;
  /** The parts of the panel in view that say their own problem, each marked with data-place; the foot has the rest. */
  const places = new Set([
    'version',
    'player',
    'music',
    ...(storyboard ? ['make'] : []),
    ...(dirty && !conflict ? ['save'] : []),
    ...(wide && mode === 'timeline'
      ? []
      : scenes.map((scene) => `scene ${scene.scene_id}`)),
    ...(reviewed
      ? ['review', 'publish', ...SHAPES.map(({ shape }) => `shape ${shape}`)]
      : []),
  ]);
  const said = (at: string) =>
    problem?.at === at && (
      <span role="alert" className="video-panel-error">
        {problem.text}
      </span>
    );
  /** Where the last press was; a menu or a question it opened stands elsewhere and keeps it. */
  const pressing = (event: { target: EventTarget }) => {
    if (!root.current?.contains(event.target as Node)) return;
    pressedAt.current =
      (event.target as Element).closest<HTMLElement>('[data-place]')?.dataset
        .place ?? '';
  };
  return (
    <section
      ref={root}
      className="video-panel"
      aria-label={`${view.title} video`}
      onClickCapture={pressing}
      onKeyDownCapture={pressing}
      onFocus={(event) => {
        if (!saveBar.current?.contains(event.target))
          lastField.current = event.target;
      }}
    >
      <header className="video-panel-header" data-place="version">
        <div className="video-panel-heading">
          <h2>{view.title}</h2>
          <StatusDot
            tone={words.tone}
            pulse={working}
            label={words.label}
            showLabel
          />
        </div>
        <div className="video-panel-versions">
          <Select
            ref={versions}
            aria-label="Version"
            value={String(view.number)}
            disabled={dirty || busy}
            onChange={(event) => {
              const number = Number(event.target.value);
              setShown(number === view.latest ? undefined : number);
              setDraft(null);
            }}
          >
            {view.versions.map((item) => (
              <option key={item.number} value={item.number}>
                {versionLabel(item.number)}
              </option>
            ))}
          </Select>
          {latest ? (
            view.latest > 1 && (
              <IconButton
                size="sm"
                label="Back to the version before"
                disabled={busy || dirty}
                onClick={() => void restore(view.latest - 1)}
              >
                <RotateCcw size={16} aria-hidden />
              </IconButton>
            )
          ) : (
            <Button disabled={busy} onClick={() => void restore(view.number)}>
              Use this version
            </Button>
          )}
        </div>
        {said('version')}
      </header>

      {view.logline && <p className="video-panel-logline">{view.logline}</p>}
      {storyboard && (
        <section
          className="video-storyboard-bar"
          aria-label="Storyboard"
          data-place="make"
        >
          <div className="video-storyboard-sum">
            <strong>Storyboard</strong>
            <span>
              {scenes.length} scenes
              {total !== null && ` · about ${clockWords(total)}`}
              {` · ${approved} of ${scenes.length} approved`}
            </span>
            {view.silent && (
              <span className="video-storyboard-music">
                <VolumeX size={12} aria-hidden />
                No sound
              </span>
            )}
            {music && (
              <span className="video-storyboard-music">
                <Music size={12} aria-hidden />
                <span className="sr-only">Music: </span>
                {music}
                {sections.length > 0 &&
                  ` · changes at scene${sections.length === 1 ? '' : 's'} ${sections.map((index) => index + 1).join(', ')}`}
                {view.on_beat && ' · cut on the beat'}
              </span>
            )}
            {planned > 0 && (
              <small>
                {planned === 1
                  ? '1 scene needs its footage: Row-Bot makes it first.'
                  : `${planned} scenes need their footage: Row-Bot makes it first.`}
              </small>
            )}
          </div>
          {/* What isn't saved yet wouldn't be in it. */}
          <Button variant="primary" disabled={busy || dirty} onClick={make}>
            <Clapperboard size={16} aria-hidden />
            Make video
          </Button>
          {said('make')}
        </section>
      )}
      <div
        className="video-player"
        data-status={view.status}
        data-place="player"
      >
        {/* It stays, with a height of its own: what's below never moves while one takes the other's place. */}
        <div className="video-player-stage" style={{ aspectRatio: shape }}>
          {preview ? null : url ? (
            <video
              ref={player}
              src={url}
              onError={(event) => {
                if (
                  !resumed(event.currentTarget, () =>
                    controller.mediaAddress(reference, undefined, webm),
                  )
                )
                  setWebmFor(reference);
              }}
              onTimeUpdate={(event) => setTime(event.currentTarget.currentTime)}
              onSeeking={readAhead}
              onSeeked={(event) => setTime(event.currentTarget.currentTime)}
              controls
              playsInline
              loop={loop}
              aria-label={`${view.title}, version ${view.number}`}
            />
          ) : (
            <div className="video-player-empty">
              {working ? (
                <>
                  <span>{words.detail}</span>
                  {view.edit?.progress !== null &&
                    view.edit?.progress !== undefined && (
                      <progress
                        aria-label="Making the video"
                        max={1}
                        value={view.edit.progress}
                      />
                    )}
                  <Button
                    disabled={busy}
                    onClick={() =>
                      void act(() =>
                        controller.stopVideoProject(projectId, view.number),
                      )
                    }
                  >
                    <Square size={12} aria-hidden />
                    {busy ? 'Stopping…' : 'Stop'}
                  </Button>
                </>
              ) : (
                <>
                  <span>{words.detail}</span>
                  {status === 'failed' && latest && !planned && (
                    <div className="video-player-retry">
                      {view.own_voice_instead && (
                        <Button
                          disabled={busy}
                          onClick={() => void makeWith({ voice: 'own' })}
                        >
                          Use Row-Bot’s voice
                        </Button>
                      )}
                      <Button disabled={busy} onClick={make}>
                        <RotateCcw size={16} aria-hidden />
                        Try again
                      </Button>
                    </div>
                  )}
                  {status === 'stopped' && latest && !planned && (
                    <Button disabled={busy} onClick={make}>
                      <Clapperboard size={16} aria-hidden />
                      Make video
                    </Button>
                  )}
                </>
              )}
              {said('player')}
            </div>
          )}
        </div>
        {/* Its row is kept in every state: the cards below never move. */}
        <div
          className="video-player-tools"
          role="toolbar"
          aria-label="Player"
          style={
            !preview && (url || working || reference)
              ? undefined
              : { visibility: 'hidden' }
          }
        >
          <IconButton
            size="sm"
            label="Back one frame"
            disabled={!url}
            onClick={() => step(-FRAME)}
          >
            <StepBack size={16} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Forward one frame"
            disabled={!url}
            onClick={() => step(FRAME)}
          >
            <StepForward size={16} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Loop"
            pressed={loop}
            disabled={!url}
            onClick={() => setLoop((value) => !value)}
          >
            <Repeat size={16} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Download"
            disabled={!url}
            onClick={() => void download(view.edit)}
          >
            <Download size={16} aria-hidden />
          </IconButton>
        </div>
        {/* Laid over the player and its tools, in their very places. A storyboard has it from the start: opened
              by the first letter, it pushed the field being typed in off the screen. */}
        {preview && (
          <LivePreview
            scenes={edited.scenes}
            shown={scenes}
            captions={edited.captions}
            silent={silent}
            shape={shape}
            storyboard={storyboard}
            projectId={projectId}
            version={view.number}
          />
        )}
      </div>
      {!emptyStage && said('player')}
      {partial && (
        <p className="video-panel-made">
          {`Made again: ${makes.filter((made) => made === 'new').length} changed scene${makes.filter((made) => made === 'new').length === 1 ? '' : 's'} drawn, ${makes.filter((made) => made === 'reused').length} reused.`}
        </p>
      )}
      {view.problem && (
        <p className="video-panel-problem" role="alert">
          {view.problem}
        </p>
      )}

      <div className="video-scenes-head">
        {wide ? (
          <Segmented
            size="sm"
            label="Edit the video as"
            value={mode}
            onChange={setMode}
            options={[
              { value: 'scenes', label: 'Storyboard' },
              { value: 'timeline', label: 'Timeline' },
            ]}
          />
        ) : (
          <h3>Storyboard</h3>
        )}
        <label className="video-captions">
          <Toggle
            label="Captions"
            checked={edited.captions}
            disabled={!latest}
            onChange={(event) =>
              edit({ ...edited, captions: event.target.checked })
            }
          />
          <span aria-hidden>Captions</span>
        </label>
        {edited.captions && (
          <Select
            aria-label="Caption style"
            className="video-caption-style"
            value={edited.look.caption_style}
            disabled={!latest}
            onChange={(event) =>
              setLook({ caption_style: event.target.value as CaptionStyle })
            }
          >
            {Object.entries(CAPTION_STYLES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        )}
        <label className="video-captions">
          <Toggle
            label="Brand kit"
            checked={edited.brand}
            disabled={!latest}
            onChange={(event) =>
              edit({ ...edited, brand: event.target.checked })
            }
          />
          <span aria-hidden>Brand</span>
        </label>
        <Select
          aria-label="Voice for this video"
          className="video-voice"
          value={edited.voice}
          disabled={!latest || silent}
          onChange={(event) => edit({ ...edited, voice: event.target.value })}
        >
          <option value="">Brand kit's voice</option>
          {voices.map((voice) => (
            <option key={voice.value} value={voice.value}>
              {voice.label}
            </option>
          ))}
        </Select>
      </div>
      <div className="video-look" role="group" aria-label="Look">
        <span className="video-cast-name">Look</span>
        <Select
          aria-label="Grade"
          className="video-grade"
          value={edited.look.grade}
          disabled={!latest}
          onChange={(event) => setLook({ grade: event.target.value as Grade })}
        >
          {Object.entries(GRADES).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        <IconButton
          size="sm"
          label="Film grain"
          pressed={edited.look.grain}
          disabled={!latest}
          onClick={() => setLook({ grain: !edited.look.grain })}
        >
          <Film size={16} aria-hidden />
        </IconButton>
        <IconButton
          size="sm"
          label="Letterbox (2.39, wide videos)"
          pressed={edited.look.letterbox}
          disabled={!latest}
          onClick={() => setLook({ letterbox: !edited.look.letterbox })}
        >
          <RectangleHorizontal size={16} aria-hidden />
        </IconButton>
        <IconButton
          size="sm"
          label="Crossfade between scenes"
          pressed={edited.look.transitions === 'crossfade'}
          disabled={!latest}
          onClick={() =>
            setLook({
              transitions:
                edited.look.transitions === 'crossfade' ? 'cut' : 'crossfade',
            })
          }
        >
          <Blend size={16} aria-hidden />
        </IconButton>
      </div>
      <div data-place="music" className="video-music-place">
        <VideoMusic
          conversationId={conversationId}
          value={edited.music}
          from={edited.musicFrom}
          silent={silent}
          disabled={!latest}
          onChange={(music, from) =>
            edit({ ...edited, music, musicFrom: from })
          }
          onSilent={(next) => edit({ ...edited, silent: next })}
          onError={fail}
        />
        {said('music')}
      </div>
      {speakers.length > 0 && (
        <div className="video-cast" role="group" aria-label="Voices">
          <span className="video-cast-name">Voices</span>
          {speakers.map((name) => (
            <label key={name} className="video-cast-member">
              <span>{name}</span>
              <Select
                aria-label={`${name}'s voice`}
                value={edited.cast[name] ?? ''}
                disabled={!latest || silent}
                onChange={(event) =>
                  edit({
                    ...edited,
                    cast: { ...edited.cast, [name]: event.target.value },
                  })
                }
              >
                <option value="">Picked for them</option>
                {voices.map((voice) => (
                  <option key={voice.value} value={voice.value}>
                    {voice.label}
                  </option>
                ))}
              </Select>
            </label>
          ))}
        </div>
      )}
      <datalist id={speakerList}>
        {speakers.map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      {wide && mode === 'timeline' && (
        <VideoTimeline
          scenes={edited.scenes}
          made={scenes}
          narration={view.silent ? '' : view.narration}
          music={music}
          sections={sections}
          url={url}
          playhead={url && !dirty ? time : null}
          disabled={!latest}
          onChange={(next) => edit({ ...edited, scenes: next })}
          onUndo={undo}
          onSeek={(at) => {
            const video = player.current;
            if (video) video.currentTime = at;
          }}
          onPlay={() => {
            const video = player.current;
            if (video)
              void (video.paused
                ? video.play().catch(() => undefined)
                : video.pause());
          }}
          onPause={() => player.current?.pause()}
        />
      )}
      <ol
        className="video-scenes"
        aria-label="Storyboard"
        hidden={wide && mode === 'timeline'}
      >
        {edited.scenes.map((scene, index) => (
          <StoryboardCard
            key={scene.scene_id || `new-${index}`}
            conversationId={conversationId}
            projectId={projectId}
            title={view.title}
            version={view.number}
            scene={scene}
            shown={scenes.find((item) => item.scene_id === scene.scene_id)}
            number={index + 1}
            total={edited.scenes.length}
            editable={latest}
            approvable={storyboard}
            unsaved={dirty}
            planning={view.status === 'draft'}
            changed={
              !dirty && Boolean(scene.scene_id) && changed.has(scene.scene_id!)
            }
            partial={partial && !dirty}
            playable={Boolean(url) && !dirty}
            busy={busy}
            speakers={speakerList}
            onChange={(patch) => change(index, patch)}
            onMove={(by) => move(index, by)}
            onRemove={() => remove(index)}
            onApprove={(yes) =>
              void act(() =>
                controller.approveVideoScenes(projectId, {
                  base: view.number,
                  scene_ids: [scene.scene_id!],
                  approved: yes,
                }),
              )
            }
            onAsk={ask}
            problem={said(`scene ${scene.scene_id}`)}
            onSeek={seek}
          />
        ))}
      </ol>

      {reviewed && (
        <section
          className="video-review"
          aria-label="Review"
          data-place="review"
        >
          <h3>
            {view.checks_passed ? (
              <CircleCheck size={16} aria-hidden />
            ) : (
              <CircleAlert size={16} aria-hidden />
            )}
            {view.checks_passed
              ? 'Ready to share'
              : 'Needs a look before sharing'}
          </h3>
          <ul>
            {view.checks.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <div className="video-review-actions">
            <Button
              disabled={busy}
              onClick={() =>
                void ask(
                  `Save version ${view.number} of the video "${view.title}" (${view.project_id}) to the workspace.`,
                )
              }
            >
              Save to workspace
            </Button>
            <Button
              disabled={busy}
              onClick={() =>
                void ask(
                  `Post version ${view.number} of the video "${view.title}" (${view.project_id}) to X. Show me the post first.`,
                )
              }
            >
              Post to X
            </Button>
          </div>
          {said('review')}
          {view.chapters && view.chapters.length > 0 && (
            <>
              <div className="video-chapters-head">
                <h3>Chapters</h3>
                <IconButton
                  size="sm"
                  label="Copy the chapters"
                  onClick={() =>
                    void writeClipboardText(
                      chapterLines(view.chapters ?? []),
                      platform.writeClipboard,
                    ).then((done) =>
                      done
                        ? setNotice('Chapters copied, for the description.')
                        : fail("Couldn't copy the chapters."),
                    )
                  }
                >
                  <Copy size={16} aria-hidden />
                </IconButton>
              </div>
              <ol className="video-chapters" aria-label="Chapters">
                {view.chapters.map((item) => (
                  <li key={item.at}>
                    <span>{clockWords(item.at)}</span> {item.title}
                  </li>
                ))}
              </ol>
            </>
          )}
          <h3>Other shapes</h3>
          <ul className="video-exports" aria-label="Other shapes">
            {SHAPES.filter((item) => item.shape !== view.aspect).map((item) => {
              const made = view.exports.find(
                (entry) => entry.shape === item.shape,
              )?.edit;
              const hint = shapeHint(item, view.edit?.duration_seconds ?? 0);
              const making =
                view.exports_starting?.includes(item.shape) ||
                Boolean(made && editLive(made));
              const unmade = view.export_problems?.find(
                (entry) => entry.shape === item.shape,
              );
              return (
                <li
                  key={item.shape}
                  className="video-export"
                  data-place={`shape ${item.shape}`}
                >
                  <span className="video-export-name">
                    <strong>{item.label}</strong>
                    <small>{hint}</small>
                    {unmade && !making && (
                      <span role="alert" className="video-panel-problem">
                        {unmade.reason}
                      </span>
                    )}
                    {said(`shape ${item.shape}`)}
                  </span>
                  {making ? (
                    <StatusDot tone="info" pulse label="Making" showLabel />
                  ) : made?.status === 'saved' ? (
                    <IconButton
                      size="sm"
                      label={`Download ${item.label}`}
                      onClick={() => void download(made)}
                    >
                      <Download size={16} aria-hidden />
                    </IconButton>
                  ) : (
                    <Button
                      disabled={busy}
                      onClick={() =>
                        void act(() =>
                          controller.exportVideoProject(projectId, item.shape),
                        )
                      }
                    >
                      {made ? 'Try again' : 'Make'}
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
          <div data-place="publish" className="video-publish-place">
            <PublishKit
              view={view}
              busy={busy}
              onAsk={(text) => void ask(text)}
              onSave={(ref, name) => void saveFile(ref, name)}
              onCopy={(text, what) =>
                void writeClipboardText(text, platform.writeClipboard).then(
                  (done) =>
                    done
                      ? setNotice(`${what} copied.`)
                      : fail(`Couldn't copy the ${what.toLowerCase()}.`),
                )
              }
            />
            {said('publish')}
          </div>
        </section>
      )}
      <Disclosure
        summary="Brand kit"
        className="video-brand-disclosure"
        onOpenChange={(open) => open && setBrandOpen(true)}
      >
        {brandOpen && (
          <VideoBrandEditor
            onSaved={() =>
              setNotice(
                'Brand kit saved: save a change or make the video again to use it.',
              )
            }
          />
        )}
      </Disclosure>
      <p className="video-panel-foot" aria-live="polite">
        {problem && !places.has(problem.at)
          ? said(problem.at)
          : notice ||
            (view.versions[0] &&
              `Version ${view.latest} ${view.versions[0].by === 'you' ? 'by you' : 'by Row-Bot'}, ${shortTime(view.versions[0].at)}`)}
      </p>
      {/* Last in the panel, so it stays at its foot however far the person scrolls. */}
      {dirty && (
        <div
          ref={saveBar}
          className="video-panel-save"
          data-place="save"
          role="group"
          aria-label="Unsaved changes"
        >
          {conflict ? (
            <>
              <span role="status">
                This video was also changed somewhere else. What you changed
                here is kept.
              </span>
              <Button
                disabled={busy}
                onClick={() =>
                  overlay.open({
                    title: 'Which do you want to keep?',
                    description: `“${view.title}” has a newer version than the one you were changing.`,
                    content: (
                      <VideoConflict
                        view={view}
                        kept={kept!}
                        onChoose={choose}
                      />
                    ),
                  })
                }
              >
                Choose which to keep
              </Button>
            </>
          ) : (
            <>
              {said('save') || <span>Unsaved changes</span>}
              <Button
                variant="ghost"
                disabled={busy}
                onClick={(event) => {
                  pressedByKey(event);
                  setProblem(null);
                  setDraft(null);
                }}
              >
                Discard
              </Button>
              <Button
                variant="primary"
                disabled={busy}
                onClick={(event) => {
                  pressedByKey(event);
                  void save();
                }}
              >
                {view.status === 'draft' ? 'Save' : 'Save and make'}
              </Button>
            </>
          )}
        </div>
      )}
    </section>
  );
}
