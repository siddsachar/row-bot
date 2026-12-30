import type { VideoScene } from '../../api/types';
import type { VideoDraft } from './video-words';

/** The person's unsaved changes to a video, and the version they were made on. */
export type KeptVideoDraft = {
  base: number;
  draft: VideoDraft;
  /** That version, to say what they changed. */
  was: VideoDraft;
  /** What each of its scenes shows, for one a newer version no longer has. */
  about: Record<string, Pick<VideoScene, 'footage' | 'shows' | 'cue'>>;
};
type Kept = {
  conversation: string;
  draft: KeptVideoDraft | null;
  /** Unsent comments by scene. */
  comments: Record<string, string>;
};

/**
 * What the person hasn't saved in a Video panel, kept with this window: it
 * outlives the panel, another chat and a reload, and goes with the window. The
 * connect page removes it with a chat's unsent text when this device is signed
 * out (`access/setup_page.py`).
 */
const PREFIX = 'row-bot:unsent:video:v1:';
/** For a window that keeps nothing: as safe as the page. */
const unkept = new Map<string, string>();

function read(projectId: string): Kept | null {
  const key = PREFIX + projectId;
  let raw = unkept.get(key) ?? null;
  try {
    raw ??= sessionStorage.getItem(key);
    const kept = JSON.parse(raw ?? 'null') as Kept | null;
    if (!kept?.comments) return null;
    const draft = kept.draft?.draft;
    return draft && !(Array.isArray(draft.scenes) && draft.look && draft.cast)
      ? { ...kept, draft: null }
      : kept;
  } catch {
    return null;
  }
}

function keep(projectId: string, kept: Kept): void {
  const key = PREFIX + projectId;
  unkept.delete(key);
  const empty = !kept.draft && !Object.keys(kept.comments).length;
  const value = JSON.stringify(kept);
  try {
    if (empty) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
  } catch {
    if (!empty) unkept.set(key, value);
  }
}

export const readVideoDraft = (projectId: string) =>
  read(projectId)?.draft ?? null;

export function keepVideoDraft(
  conversation: string,
  projectId: string,
  draft: KeptVideoDraft | null,
): void {
  const comments = read(projectId)?.comments ?? {};
  keep(projectId, { conversation, draft, comments });
}

export const readVideoComment = (projectId: string, scene: string) =>
  read(projectId)?.comments[scene];

/** An unsent comment on a scene; undefined once it is sent or closed. */
export function keepVideoComment(
  conversation: string,
  projectId: string,
  scene: string,
  text: string | undefined,
): void {
  const { draft = null, comments = {} } = read(projectId) ?? {};
  const next = { ...comments };
  if (text === undefined) delete next[scene];
  else next[scene] = text;
  keep(projectId, { conversation, draft, comments: next });
}

/** A deleted chat's videos went with it: nothing written about them stays. */
export function forgetVideosOf(conversation: string): void {
  let kept: string[] = [];
  try {
    kept = Object.keys(sessionStorage);
  } catch {
    /* This window keeps nothing. */
  }
  for (const key of [...kept, ...unkept.keys()]) {
    if (!key.startsWith(PREFIX)) continue;
    const projectId = key.slice(PREFIX.length);
    if (read(projectId)?.conversation === conversation)
      keep(projectId, { conversation, draft: null, comments: {} });
  }
}
