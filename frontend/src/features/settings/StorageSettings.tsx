import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  AppWindow,
  Archive,
  ArrowUpRight,
  BrushCleaning,
  CheckCircle2,
  FileCode2,
  FileStack,
  Files,
  FlaskConical,
  Folder,
  FolderOpen,
  GraduationCap,
  MessagesSquare,
  ScrollText,
  Trash2,
  Undo2,
  Video,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type {
  DownloadsLocationView,
  DownloadsMovePlan,
  StorageAreaView,
  StorageFreeUp,
  StorageRestoredDamage,
  StorageView,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { Button, Hint, IconButton, Skeleton } from '../../ui/primitives';
import { SettingsGroup, SettingsItem, StatusLine } from './anatomy';
import type { SettingsFolderPicker } from './SettingsSnapshotPanels';

const POLL_MS = 1000;

/** A size as a file manager says it, up to a big drive's free space ("1.4 TB"). */
function diskWords(bytes: number): string {
  if (bytes >= 1_000_000_000_000)
    return `${(bytes / 1_000_000_000_000).toFixed(1)} TB`;
  if (bytes >= 100_000_000_000)
    return `${Math.round(bytes / 1_000_000_000)} GB`;
  if (bytes >= 1_000_000_000) return `${(bytes / 1_000_000_000).toFixed(1)} GB`;
  if (bytes >= 1_000_000) return `${Math.round(bytes / 1_000_000)} MB`;
  return `${Math.max(1, Math.round(bytes / 1_000))} KB`;
}

/** A disk in a sentence: "drive D", or where it is mounted ("/Volumes/Big"). */
function driveWords(drive: string): string {
  return /^[A-Za-z]:$/.test(drive) ? `drive ${drive[0]}` : drive;
}

/** Why a move can't start, in words the person can act on. */
function problemWords(plan: DownloadsMovePlan): string {
  switch (plan.problem) {
    case 'same_place':
      return 'They’re already there.';
    case 'inside':
      return 'Choose a folder outside Row-Bot’s data folder and outside where they are now.';
    case 'not_writable':
      return 'Row-Bot can’t write to that folder. Choose another one.';
    case 'not_enough_space':
      return `Not enough space there: ${diskWords(plan.size_bytes)} needed, ${diskWords(plan.free_bytes)} free on ${driveWords(plan.drive)}.`;
    case 'busy':
      return 'A move is already running.';
    case 'downloading':
      return 'A download is running. Move them once it finishes.';
    case 'sandbox':
      return 'A sandbox uses your Row-Bot’s models and runtimes.';
    default:
      return '';
  }
}

const PATH_WORDS = 40;

/**
 * A long folder path, shortened in the middle so its drive and its last
 * folders show ("D:\…\Row-Bot\models"); the whole path is its tooltip.
 */
function shortPath(path: string): string {
  if (path.length <= PATH_WORDS) return path;
  const slash = path.includes('\\') ? '\\' : '/';
  const parts = path.split(slash);
  const tail = parts.slice(-2).join(slash);
  const short = `${parts[0] || slash}${parts[0] ? slash : ''}…${slash}${tail}`;
  if (short.length < path.length && tail.length <= PATH_WORDS) return short;
  return `${path.slice(0, 12)}…${path.slice(-(PATH_WORDS - 13))}`;
}

function PathWords({ path }: { path: string }) {
  return (
    <strong className="downloads-location-path" title={path}>
      {shortPath(path)}
    </strong>
  );
}

/** The last move's outcome, once it ended (a finished move shows as done). */
function outcomeWords(view: DownloadsLocationView): string {
  const move = view.move;
  if (move.state === 'cancelled') return 'Move cancelled. Nothing changed.';
  if (move.state === 'failed')
    return move.problem === 'not_enough_space'
      ? 'The move stopped: the disk filled up. Nothing changed.'
      : 'The move stopped: a file couldn’t be copied. Nothing changed.';
  return '';
}

/**
 * Settings › Storage › Models and runtimes (SB1, S8): where Row-Bot keeps the
 * models and runtimes it downloads, and moving them to another folder or
 * drive. The move shows its size and the free space there first, and can be
 * cancelled until it switches.
 */
export function DownloadsLocation({
  pickFolder,
}: {
  pickFolder?: SettingsFolderPicker;
}) {
  const { controller } = useRuntime();
  const [view, setView] = useState<DownloadsLocationView | null>(null);
  const [plan, setPlan] = useState<{
    grant: string | null;
    plan: DownloadsMovePlan;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [removing, setRemoving] = useState(false);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const next = await controller.downloadsLocation();
      if (next && alive.current) setView(next);
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    }
  }, [controller]);

  useEffect(() => {
    alive.current = true;
    void refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  const moving =
    view?.move.state === 'copying' || view?.move.state === 'cleaning';
  useEffect(() => {
    if (!moving) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [moving, refresh]);

  async function work(task: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await task();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  const check = (grant: string | null) =>
    work(async () => {
      const next = await controller.planDownloadsMove(grant);
      if (next) setPlan({ grant, plan: next });
    });

  const choose = () =>
    work(async () => {
      if (!pickFolder) return;
      const picked = await pickFolder();
      if (picked.status === 'unavailable') {
        setError('The folder picker is unavailable.');
        return;
      }
      if (picked.status !== 'selected' || !picked.grant_id) return;
      const next = await controller.planDownloadsMove(picked.grant_id);
      if (next) setPlan({ grant: picked.grant_id, plan: next });
    });

  const start = () =>
    work(async () => {
      if (!plan) return;
      const next = await controller.startDownloadsMove(plan.grant);
      if (next && !next.started) setPlan({ grant: plan.grant, plan: next });
      else setPlan(null);
      await refresh();
    });

  const cancel = () =>
    work(async () => {
      const next = await controller.cancelDownloadsMove();
      if (next) setView(next);
    });

  const removePython = () =>
    work(async () => {
      setRemoving(false);
      const next = await controller.removeProjectsPython();
      if (next) setView(next);
    });

  if (!view)
    return error ? (
      <p role="alert" className="settings-error">
        {error}
      </p>
    ) : (
      <Skeleton label="Checking the models and runtimes" />
    );

  const move = view.move;
  const done = Math.min(move.done_bytes, move.total_bytes);
  const percent = move.total_bytes
    ? Math.round((done / move.total_bytes) * 100)
    : 0;
  const outcome = outcomeWords(view);
  return (
    <SettingsGroup
      title="Models and runtimes"
      note="Local models, voices, ffmpeg, browsers and the other tools Row-Bot downloads. Your sandboxes use them too, so nothing is downloaded twice."
      anchor="downloads-location"
      surface={false}
      className="downloads-location"
    >
      {/* The rows on one card; a move or removal in progress shows under it. */}
      <div className="settings-group-surface">
        <SettingsItem
          icon={<Folder size={16} aria-hidden />}
          tone="neutral"
          label={
            <span className="downloads-location-path" title={view.path}>
              {shortPath(view.path)}
            </span>
          }
          help={`${diskWords(view.size_bytes)} · ${diskWords(view.free_bytes)} free${view.drive ? ` on ${driveWords(view.drive)}` : ''}`}
          status={
            view.shared_from_host ? (
              <StatusLine>
                This sandbox uses your Row-Bot’s models and runtimes.
              </StatusLine>
            ) : undefined
          }
          layout="inline"
          bind={false}
          control={
            !view.shared_from_host && !moving ? (
              <span className="downloads-location-actions">
                {view.chosen && (
                  <IconButton
                    label="Move back to the data folder"
                    disabled={busy}
                    onClick={() => void check(null)}
                  >
                    <Undo2 size={16} aria-hidden />
                  </IconButton>
                )}
                {view.move_available && pickFolder && (
                  <Button disabled={busy} onClick={() => void choose()}>
                    Move…
                  </Button>
                )}
              </span>
            ) : undefined
          }
        />
        {view.projects_python && (
          <SettingsItem
            label="Python for your projects"
            icon={<FileCode2 size={16} aria-hidden />}
            tone="neutral"
            bind={false}
            help={`Python ${view.projects_python.version} · ${diskWords(view.projects_python.size_bytes)}. Installed when a command needed it; your own Python comes first when you have one.`}
            control={
              view.shared_from_host || removing ? undefined : (
                <IconButton
                  label="Remove Python for your projects"
                  disabled={busy || moving}
                  onClick={() => setRemoving(true)}
                >
                  <Trash2 size={16} aria-hidden />
                </IconButton>
              )
            }
          />
        )}
      </div>
      {removing && view.projects_python && (
        <div
          className="downloads-location-plan"
          role="group"
          aria-label="Remove Python for your projects"
        >
          <p>
            Remove Python {view.projects_python.version} and the packages
            installed in it? Your projects stay. Row-Bot asks again the next
            time a command needs Python.
          </p>
          <div className="downloads-location-plan-actions">
            <Button variant="ghost" onClick={() => setRemoving(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => void removePython()}
            >
              Remove
            </Button>
          </div>
        </div>
      )}
      {!view.shared_from_host && !view.move_available && !moving && (
        <p className="settings-row-status-line">
          Choose a new place in the Row-Bot app on the computer it runs on.
        </p>
      )}
      {plan && !moving && (
        <div
          className="downloads-location-plan"
          role="group"
          aria-label="Move the models and runtimes"
        >
          {plan.plan.problem ? (
            <p role="alert">{problemWords(plan.plan)}</p>
          ) : (
            <p>
              Move {diskWords(plan.plan.size_bytes)} to{' '}
              <PathWords path={plan.plan.target} />?{' '}
              {diskWords(plan.plan.free_bytes)} free on{' '}
              {driveWords(plan.plan.drive)}. Row-Bot copies them first and
              deletes the old copies once they’re in place. You can cancel until
              then.
            </p>
          )}
          <div className="downloads-location-plan-actions">
            <Button variant="ghost" onClick={() => setPlan(null)}>
              {plan.plan.problem ? 'Close' : 'Cancel'}
            </Button>
            {!plan.plan.problem && (
              <Button
                variant="primary"
                disabled={busy}
                onClick={() => void start()}
              >
                Move
              </Button>
            )}
          </div>
        </div>
      )}
      {moving && (
        <div className="downloads-location-progress" role="status">
          <span>
            {move.state === 'cleaning'
              ? 'Removing the old copies…'
              : `Copying ${diskWords(done)} of ${diskWords(move.total_bytes)}…`}
          </span>
          <progress
            aria-label="Moving the models and runtimes"
            max={100}
            value={move.state === 'cleaning' ? 100 : percent}
          />
          {move.state === 'copying' && (
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => void cancel()}
            >
              Cancel
            </Button>
          )}
        </div>
      )}
      {!moving && !plan && move.state === 'done' && (
        <div role="status" className="downloads-location-moved">
          <SettingsItem
            label="Moved"
            icon={<CheckCircle2 size={16} aria-hidden />}
            tone="accent"
            bind={false}
            help={
              <>
                Row-Bot now keeps models and runtimes in{' '}
                <PathWords path={view.path} />.
                {move.leftovers.length
                  ? ' A few old files were in use; Row-Bot removes them later.'
                  : ''}
              </>
            }
          />
        </div>
      )}
      {!moving && !plan && outcome && (
        <p
          className="settings-row-status-line"
          role={move.state === 'failed' ? 'alert' : 'status'}
        >
          {outcome}
        </p>
      )}
      {error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
    </SettingsGroup>
  );
}

const AREA_ICONS: Record<string, ReactNode> = {
  chats: <MessagesSquare size={16} aria-hidden />,
  apps: <AppWindow size={16} aria-hidden />,
  learning: <GraduationCap size={16} aria-hidden />,
  sandboxes: <FlaskConical size={16} aria-hidden />,
  videos: <Video size={16} aria-hidden />,
  backups: <Archive size={16} aria-hidden />,
  logs: <ScrollText size={16} aria-hidden />,
  documents: <FileStack size={16} aria-hidden />,
  duplicates: <Files size={16} aria-hidden />,
};

/** What Free up leaves, by area: the clean-up rule, or the received files' own copies. */
function staysWords(area: StorageAreaView): string {
  if (area.area_id === 'duplicates')
    return 'Their copies in your workspace’s Received Files stay.';
  const rule =
    'The newest 3 of each kind stay, and anything from the last 30 days.';
  // Those go by their own date, however few there are (U105).
  return area.area_id === 'backups'
    ? `${rule} Copies of your memory go by themselves after 30 days.`
    : rule;
}

/** Models have their own section above; duplicate received files and document copies show only while
 * there are some. */
function listed(area: StorageAreaView): boolean {
  if (area.area_id === 'models') return false;
  return (
    !['duplicates', 'documents'].includes(area.area_id) ||
    (area.size_bytes ?? 0) > 0
  );
}

/** An area's size: empty, under a megabyte, or as a file manager says it. */
function areaSize(bytes: number): string {
  if (bytes === 0) return 'Empty';
  return bytes < 1_000_000 ? 'Under 1 MB' : diskWords(bytes);
}

/** What Free up deletes, or deleted: "2 backups (20 MB), 1 crash report (1 MB)". */
function goesWords(plan: StorageFreeUp): string {
  return plan.goes
    .map((item) => `${item.words} (${diskWords(item.size_bytes)})`)
    .join(', ');
}

/** A link to another settings page, shown as an icon button. */
function PageLink({ to, label }: { to: string; label: string }) {
  return (
    <Hint label={label}>
      <AppLink
        to={to}
        aria-label={label}
        className="button ghost icon-button icon-action icon-action-md"
      >
        <ArrowUpRight size={16} aria-hidden />
      </AppLink>
    </Hint>
  );
}

/**
 * Free up for one area: what goes and what stays first, then what went.
 * Only Row-Bot's own leftovers go, by the daily clean-up's rule.
 */
function FreeUp({
  area,
  onClose,
  onFreed,
}: {
  area: StorageAreaView;
  onClose: () => void;
  onFreed: () => void;
}) {
  const { controller } = useRuntime();
  const [plan, setPlan] = useState<StorageFreeUp | null>(null);
  const [done, setDone] = useState<StorageFreeUp | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    controller
      .planStorageFreeUp(area.area_id)
      .then((next) => {
        if (alive && next) setPlan(next);
      })
      .catch((cause) => {
        if (alive) setError(clientError(cause).message);
      });
    return () => {
      alive = false;
    };
  }, [controller, area.area_id]);

  async function free() {
    setBusy(true);
    setError('');
    try {
      const next = await controller.freeUpStorage(area.area_id);
      if (next) setDone(next);
      onFreed();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  const stays = staysWords(area);
  return (
    <div
      className="storage-free-up"
      role="group"
      aria-label={`Free up ${area.label.toLowerCase()}`}
    >
      {done ? (
        <SettingsItem
          label={done.goes.length ? 'Freed' : 'Nothing was deleted'}
          icon={<CheckCircle2 size={16} aria-hidden />}
          tone="accent"
          bind={false}
          help={
            done.goes.length
              ? `Deleted ${goesWords(done)}. ${stays}`
              : 'They were already gone, or still in use.'
          }
        />
      ) : !plan ? (
        error ? null : (
          <Skeleton label="Checking what can go" />
        )
      ) : plan.goes.length ? (
        <p>
          Free up {diskWords(plan.size_bytes)}? Row-Bot deletes{' '}
          {goesWords(plan)}. {stays}
        </p>
      ) : (
        <p>Nothing to free up here. {stays}</p>
      )}
      {error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
      <div className="downloads-location-plan-actions">
        <Button variant="ghost" onClick={onClose}>
          {done || !plan?.goes.length ? 'Close' : 'Cancel'}
        </Button>
        {!done && plan && plan.goes.length > 0 && (
          <Button variant="primary" disabled={busy} onClick={() => void free()}>
            Free up
          </Button>
        )}
      </div>
    </div>
  );
}

/** "2027-01-23" as "23 Jan 2027". */
function dateWords(iso: string): string {
  const [year, month, day] = iso.split('-').map(Number);
  if (!year || !month || !day) return iso;
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
}

/** How a Put back or a delete went, when it needs saying. */
function outcomeNote(plan: StorageFreeUp): string {
  if (plan.outcome === 'in_use')
    return 'Not everything could be deleted: something is using it. Row-Bot tries again by itself.';
  if (plan.outcome === 'vault_away')
    return 'The copy in your wiki vault goes as soon as Row-Bot finds the vault’s folder again.';
  if (plan.outcome === 'taken')
    return 'It couldn’t be put back: something else has its place now. It stays set aside.';
  if (plan.outcome === 'last_text')
    return 'It stays: Row-Bot found text in it that may be nowhere else.';
  if (plan.outcome === 'gone') return 'It was already gone.';
  return '';
}

/**
 * Free up for the document processing copies (R11): they're set aside for 30
 * days, not deleted at once, and each can be put back until then. What is
 * set aside is listed with the day it's deleted, and can be deleted now. So
 * is what Row-Bot keeps of removed documents, which goes by itself.
 */
function DocumentCopies({
  area,
  onClose,
  onChanged,
}: {
  area: StorageAreaView;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { controller } = useRuntime();
  const [plan, setPlan] = useState<StorageFreeUp | null>(null);
  const [done, setDone] = useState<StorageFreeUp | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    controller
      .planStorageFreeUp(area.area_id)
      .then((next) => {
        if (alive && next) setPlan(next);
      })
      .catch((cause) => {
        if (alive) setError(clientError(cause).message);
      });
    return () => {
      alive = false;
    };
  }, [controller, area.area_id]);

  async function run(
    action: () => Promise<StorageFreeUp | null | undefined>,
    after?: (next: StorageFreeUp) => void,
  ) {
    setBusy(true);
    setError('');
    try {
      const next = await action();
      if (next) {
        setPlan(next);
        after?.(next);
      }
      onChanged();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  const goes = plan?.goes ?? [];
  const held = plan?.held ?? [];
  const removed = plan?.removed ?? [];
  const until = plan?.deleted_on ? dateWords(plan.deleted_on) : '';
  const note = plan ? outcomeNote(plan) : '';
  const single =
    done?.goes.length === 1 && /^1 /.test(done.goes[0]?.words ?? '');
  return (
    <div
      className="storage-free-up"
      role="group"
      aria-label={`Free up ${area.label.toLowerCase()}`}
    >
      {done ? (
        <SettingsItem
          label={
            done.goes.length
              ? `Set aside until ${until}`
              : 'Nothing was set aside'
          }
          icon={<CheckCircle2 size={16} aria-hidden />}
          tone="accent"
          bind={false}
          help={
            done.goes.length
              ? `${goesWords(done)}. Then ${single ? 'it’s' : 'they’re'} deleted; until then you can put ${single ? 'it' : 'each one'} back below.`
              : 'They were already gone, or still in use.'
          }
        />
      ) : !plan ? (
        error ? null : (
          <Skeleton label="Checking what can go" />
        )
      ) : goes.length ? (
        <>
          <p>
            Row-Bot sets these aside for 30 days, then deletes them. Until then
            you can put each one back.
          </p>
          <ul className="storage-copy-list">
            {goes.map((item) => (
              <li key={item.kind ?? item.words}>
                {item.words} ({diskWords(item.size_bytes)})
              </li>
            ))}
          </ul>
        </>
      ) : removed.length ? null : (
        <p>Nothing else to set aside. Your documents keep what they need.</p>
      )}
      {error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
      <div className="downloads-location-plan-actions">
        <Button variant="ghost" onClick={onClose}>
          {done || !goes.length ? 'Close' : 'Cancel'}
        </Button>
        {!done && goes.length > 0 && (
          <Button
            variant="primary"
            disabled={busy}
            onClick={() =>
              void run(() => controller.freeUpStorage(area.area_id), setDone)
            }
          >
            Set aside {diskWords(plan?.size_bytes ?? 0)}
          </Button>
        )}
      </div>
      {held.length > 0 && (
        <div className="storage-held" role="group" aria-label="Set aside">
          <h4>Set aside · {diskWords(plan?.held_bytes ?? 0)}</h4>
          <ul className="storage-copy-list">
            {held.map((item) => (
              <li key={item.hold_id} className="storage-held-item">
                <span>
                  {item.words} · {diskWords(item.size_bytes)}
                  <small>Will be deleted on {dateWords(item.deleted_on)}</small>
                </span>
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() =>
                    void run(
                      () =>
                        controller.putBackStorageHeld(
                          area.area_id,
                          item.hold_id,
                        ),
                      () => setDone(null),
                    )
                  }
                >
                  Put back
                </Button>
              </li>
            ))}
          </ul>
          {confirmDelete ? (
            <div className="downloads-location-plan-actions storage-held-confirm">
              <span>
                Delete {diskWords(plan?.held_bytes ?? 0)} now?{' '}
                {held.length === 1 ? 'It' : 'They'} can’t be put back after
                this.
              </span>
              <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
                {held.length === 1 ? 'Keep it' : 'Keep them'}
              </Button>
              <Button
                variant="danger"
                disabled={busy}
                onClick={() =>
                  void run(
                    () => controller.deleteStorageHeld(area.area_id),
                    () => {
                      setConfirmDelete(false);
                      setDone(null);
                    },
                  )
                }
              >
                Delete now
              </Button>
            </div>
          ) : (
            <div className="downloads-location-plan-actions">
              <Button variant="ghost" onClick={() => setConfirmDelete(true)}>
                <Trash2 size={16} aria-hidden /> Delete now
              </Button>
            </div>
          )}
        </div>
      )}
      {removed.length > 0 && (
        <RemovedCopies
          copies={removed}
          count={plan?.removed_count ?? removed.length}
          bytes={plan?.removed_bytes ?? 0}
          beforeUpdate={!!plan?.removed_before_update}
          busy={busy}
          onDelete={(copyId, lastText, after) =>
            void run(
              () =>
                controller.deleteStorageRemoved(area.area_id, copyId, lastText),
              after,
            )
          }
        />
      )}
      {note && <p role="status">{note}</p>}
      {plan?.edited_in_vault?.length ? (
        <p role="status" className="downloads-location-path">
          You edited {plan.edited_in_vault.length === 1 ? 'a copy' : 'copies'}{' '}
          in your wiki vault, so{' '}
          {plan.edited_in_vault.length === 1 ? 'it stays' : 'they stay'} there:{' '}
          {plan.edited_in_vault.join(', ')}
        </p>
      ) : null}
    </div>
  );
}

/**
 * What Row-Bot keeps of documents the person removed: each with the day it's
 * deleted, and a way to delete it, or all of them, now. An earlier search index
 * that may be the last to have a document's text has no day: it goes only by
 * itself, once the person has read that.
 */
function RemovedCopies({
  copies,
  count,
  bytes,
  beforeUpdate,
  busy,
  onDelete,
}: {
  copies: NonNullable<StorageFreeUp['removed']>;
  /** All of them: only the first to go are listed when there are many. */
  count: number;
  bytes: number;
  beforeUpdate: boolean;
  busy: boolean;
  onDelete: (
    copyId: string | null,
    lastText: boolean,
    after: () => void,
  ) => void;
}) {
  // Which one is being asked about: a copy's id, 'all', or none.
  const [asked, setAsked] = useState('');
  const staying = copies.filter((item) => item.last_text);
  const going = count - staying.length;
  const goingBytes = staying.reduce(
    (sum, item) => sum - item.size_bytes,
    bytes,
  );
  const confirm = (
    copyId: string | null,
    size: number,
    one: boolean,
    lastText = false,
  ) => (
    <div className="downloads-location-plan-actions storage-held-confirm">
      <span>
        Delete{' '}
        {lastText
          ? 'this earlier search index'
          : one
            ? 'this copy'
            : `all ${going} copies`}{' '}
        ({diskWords(size)}) now?{' '}
        {lastText &&
          'It may be the only place that has this text. It can also have text of documents you removed. '}
        You can’t get {one ? 'it' : 'them'} back after this.
      </span>
      <Button variant="ghost" onClick={() => setAsked('')}>
        {one ? 'Keep it' : 'Keep them'}
      </Button>
      <Button
        variant="danger"
        disabled={busy}
        onClick={() => onDelete(copyId, lastText, () => setAsked(''))}
      >
        {one ? 'Delete the copy' : 'Delete the copies'}
      </Button>
    </div>
  );
  return (
    <div className="storage-held" role="group" aria-label="Removed documents">
      <h4>Removed documents · {diskWords(bytes)}</h4>
      <p>
        Row-Bot keeps a copy for 30 days, then deletes it.
        {beforeUpdate &&
          ' For documents you removed before this update, the 30 days started with the update.'}
      </p>
      <ul className="storage-copy-list storage-removed-list">
        {copies.map((item) => (
          <li key={item.copy_id}>
            <div className="storage-held-item storage-removed-item">
              <span>
                {item.words} · {diskWords(item.size_bytes)}
                {item.last_text ? (
                  <small>
                    Stays until you delete it. To bring back the documents it
                    can, use Rebuild in Settings › Models › Search index.
                  </small>
                ) : (
                  item.deleted_on && (
                    <small>
                      Will be deleted on {dateWords(item.deleted_on)}
                    </small>
                  )
                )}
              </span>
              {asked !== item.copy_id && (
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => setAsked(item.copy_id)}
                >
                  Delete the copy now
                </Button>
              )}
            </div>
            {asked === item.copy_id &&
              confirm(item.copy_id, item.size_bytes, true, item.last_text)}
          </li>
        ))}
      </ul>
      {count > copies.length && (
        <p>And {(count - copies.length).toLocaleString()} more.</p>
      )}
      {going > 1 &&
        (asked === 'all' ? (
          confirm(null, goingBytes, false)
        ) : (
          <div className="downloads-location-plan-actions">
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => setAsked('all')}
            >
              <Trash2 size={16} aria-hidden /> Delete all copies now
            </Button>
          </div>
        ))}
    </div>
  );
}

/** The day something happened, as the person's locale writes it; "" when unknown. */
function dayWords(value: string): string {
  const day = new Date(value);
  return Number.isNaN(day.getTime())
    ? ''
    : day.toLocaleDateString(undefined, {
        day: 'numeric',
        month: 'short',
        year: 'numeric',
      });
}

/** What to restore to repair the data, by what is known of the damage. */
function repairWords(damage: StorageRestoredDamage): string {
  if (damage.in_the_backup)
    return 'To repair it, restore an older backup in Settings › Data.';
  return damage.source_name
    ? 'To repair it, restore that same backup again in Settings › Data.'
    : 'To repair it, restore a backup made before that restore in Settings › Data.';
}

/** When and how it was damaged, and what else to know about it. */
function damageWords(damage: StorageRestoredDamage): string {
  const what = new Intl.ListFormat('en-GB').format(damage.holds);
  const day = dayWords(damage.restored_at);
  const from = damage.source_name || 'a backup';
  const restored = `restored ${from}${day ? ` on ${day}` : ''}`;
  if (damage.in_the_backup)
    return `Damaged: your ${what}. The backup had the same damage when you ${restored}.`;
  return `Damaged: your ${what}, when an earlier Row-Bot ${restored}. Chats and workflows made after the backup may be in it as well. Backups made after that restore can have the same damage.`;
}

/**
 * Settings › Storage: data an earlier Row-Bot's restore damaged (U108), what
 * to do first. Row-Bot never repairs it by itself.
 */
function RestoredDamage({
  damage,
  onDismiss,
}: {
  damage: StorageRestoredDamage;
  onDismiss: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <SettingsGroup
      label="Restored data"
      anchor="restored-data"
      className="restored-damage"
    >
      <div className="restored-damage-words">
        <strong>Some restored data is damaged.</strong>
        <p>
          {repairWords(damage)} What you did since that restore isn’t in it, so
          first copy anything you need. Your profile as it is now is kept aside.
        </p>
        <p className="muted">{damageWords(damage)}</p>
        <div className="action-cluster">
          <AppLink to="/settings/data" className="button primary">
            Open Settings › Data
          </AppLink>
          <Button
            variant="ghost"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              void onDismiss().finally(() => setBusy(false));
            }}
          >
            Dismiss
          </Button>
        </div>
      </div>
    </SettingsGroup>
  );
}

/**
 * Settings › Storage (S1): each area Row-Bot keeps, with its size, a line on
 * what it is and one action. Sizes are worked out in the background; the
 * page shows a placeholder until they are in.
 */
export function StorageAreas() {
  const { controller } = useRuntime();
  const [view, setView] = useState<StorageView | null>(null);
  const [freeing, setFreeing] = useState('');
  const [error, setError] = useState('');
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const next = await controller.storage();
      if (next && alive.current) setView(next);
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    }
  }, [controller]);

  useEffect(() => {
    alive.current = true;
    void refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  useEffect(() => {
    if (!view?.summing) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [view?.summing, refresh]);

  async function open(area: StorageAreaView) {
    setError('');
    try {
      const result = await controller.openStorageFolder(area.area_id);
      if (result && result.status !== 'opened')
        setError(
          result.status === 'not_found'
            ? `There’s no ${area.label.toLowerCase()} folder yet.`
            : 'The folder couldn’t be opened.',
        );
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }

  async function dismissDamage() {
    setError('');
    try {
      const next = await controller.dismissRestoredDamage();
      if (next && alive.current) setView(next);
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    }
  }

  function action(area: StorageAreaView): ReactNode {
    switch (area.action) {
      case 'free_up':
        return (
          <IconButton
            label={`Free up ${area.label.toLowerCase()}…`}
            pressed={freeing === area.area_id}
            onClick={() =>
              setFreeing(freeing === area.area_id ? '' : area.area_id)
            }
          >
            <BrushCleaning size={16} aria-hidden />
          </IconButton>
        );
      case 'open':
        return view?.open_available ? (
          <IconButton
            label={`Open the ${area.label.toLowerCase()} folder`}
            onClick={() => void open(area)}
          >
            <FolderOpen size={16} aria-hidden />
          </IconButton>
        ) : null;
      case 'apps':
        return <PageLink to="/settings/apps" label="Open Apps" />;
      case 'learning':
        return (
          <PageLink to="/settings/learning" label="Open Learning settings" />
        );
      case 'sandboxes':
        return (
          <PageLink to="/settings/data#sandboxes" label="Manage sandboxes" />
        );
      default:
        return null;
    }
  }

  return (
    <>
      {view?.restored_damage && (
        <RestoredDamage
          damage={view.restored_damage}
          onDismiss={dismissDamage}
        />
      )}
      <SettingsGroup
        title="What Row-Bot keeps"
        note={
          view
            ? `${diskWords(view.free_bytes)} free on ${driveWords(view.drive)}. Row-Bot deletes its own old leftovers every day; your chats, files and models are never deleted on their own.`
            : 'Row-Bot deletes its own old leftovers every day; your chats, files and models are never deleted on their own.'
        }
        anchor="storage-areas"
        surface={false}
        className="storage-areas"
      >
        {!view && !error && <Skeleton label="Checking what Row-Bot keeps" />}
        {view && (
          <ul
            className="storage-area-list settings-group-surface"
            aria-label="What Row-Bot keeps"
          >
            {view.areas
              .filter((area) => listed(area) || freeing === area.area_id)
              .map((area) => (
                <li key={area.area_id}>
                  <SettingsItem
                    label={area.label}
                    help={area.explanation}
                    icon={AREA_ICONS[area.area_id]}
                    layout="inline"
                    bind={false}
                    control={
                      <span className="storage-area-control">
                        {area.size_bytes == null ? (
                          <span
                            className="skeleton storage-area-size-pending"
                            aria-label="Working out the size"
                            role="status"
                          />
                        ) : (
                          <span className="storage-area-size">
                            {areaSize(area.size_bytes)}
                          </span>
                        )}
                        {action(area)}
                      </span>
                    }
                  >
                    {freeing === area.area_id &&
                      area.area_id === 'documents' && (
                        <DocumentCopies
                          area={area}
                          onClose={() => setFreeing('')}
                          onChanged={() => void refresh()}
                        />
                      )}
                    {freeing === area.area_id &&
                      area.area_id !== 'documents' && (
                        <FreeUp
                          area={area}
                          onClose={() => setFreeing('')}
                          onFreed={() => void refresh()}
                        />
                      )}
                  </SettingsItem>
                </li>
              ))}
          </ul>
        )}
        {error && (
          <p role="alert" className="settings-error">
            {error}
          </p>
        )}
      </SettingsGroup>
      {view && !view.restored_damage && (
        // Search and Monitor's check open this row, so it is here without damage too.
        <SettingsGroup label="Restored data" anchor="restored-data">
          <SettingsItem
            label="Restored data"
            help="After you restore a backup, Row-Bot checks your data. If some of it is damaged, this page says so, with what to do first."
          />
        </SettingsGroup>
      )}
    </>
  );
}

/** Settings › Storage: where Row-Bot keeps its models and runtimes, then each area with its size. */
export function StorageSettings({
  pickFolder,
}: {
  pickFolder?: SettingsFolderPicker;
}) {
  return (
    <>
      <DownloadsLocation pickFolder={pickFolder} />
      <StorageAreas />
    </>
  );
}
