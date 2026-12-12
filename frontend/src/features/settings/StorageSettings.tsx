import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  Archive,
  ArrowUpRight,
  BrushCleaning,
  CheckCircle2,
  FileCode2,
  Files,
  FlaskConical,
  Folder,
  FolderOpen,
  GraduationCap,
  HardDrive,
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
  StorageView,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { Button, Hint, IconButton, Skeleton } from '../../ui/primitives';
import { sizeWords } from '../local-runtime/words';
import { SettingsItem } from './anatomy';
import type { SettingsFolderPicker } from './SettingsSnapshotPanels';

const POLL_MS = 1000;

/** A size as a file manager says it, up to a big drive's free space ("1.4 TB"). */
function diskWords(bytes: number): string {
  return bytes >= 1_000_000_000_000
    ? `${(bytes / 1_000_000_000_000).toFixed(1)} TB`
    : sizeWords(bytes);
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
      return `Not enough space there: ${diskWords(plan.size_bytes)} needed, ${diskWords(plan.free_bytes)} free on ${plan.drive}.`;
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
/** A long folder path, shortened to its drive and last two folders. */
export function shortPath(path: string): string {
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
    <section
      className="settings-snapshot-section stack downloads-location"
      aria-labelledby="settings-storage-downloads"
      data-setting-anchor="downloads-location"
    >
      <header className="settings-snapshot-heading">
        <HardDrive size={18} aria-hidden />
        <div>
          <h3 id="settings-storage-downloads">Models and runtimes</h3>
          <p>
            Local models, voices, ffmpeg, browsers and the other tools Row-Bot
            downloads. Your sandboxes use them too, so nothing is downloaded
            twice.
          </p>
        </div>
      </header>
      <div className="downloads-location-row">
        <span className="settings-folder-chip" title={view.path}>
          <Folder size={14} aria-hidden />
          <span>{shortPath(view.path)}</span>
        </span>
        {!view.shared_from_host && !moving && (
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
        )}
      </div>
      <p className="downloads-location-facts">
        {diskWords(view.size_bytes)} · {diskWords(view.free_bytes)} free
        {view.drive ? ` on ${view.drive}` : ''}
      </p>
      {view.shared_from_host && (
        <p className="settings-row-status-line">
          This sandbox uses your Row-Bot’s models and runtimes.
        </p>
      )}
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
              {diskWords(plan.plan.free_bytes)} free on {plan.plan.drive}.
              Row-Bot copies them first and deletes the old copies once they’re
              in place. You can cancel until then.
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
    </section>
  );
}

const AREA_ICONS: Record<string, ReactNode> = {
  chats: <MessagesSquare size={16} aria-hidden />,
  learning: <GraduationCap size={16} aria-hidden />,
  sandboxes: <FlaskConical size={16} aria-hidden />,
  videos: <Video size={16} aria-hidden />,
  backups: <Archive size={16} aria-hidden />,
  logs: <ScrollText size={16} aria-hidden />,
  duplicates: <Files size={16} aria-hidden />,
};

/** What Free up leaves, by area: the clean-up rule, or the received files' own copies. */
function staysWords(area: StorageAreaView): string {
  return area.area_id === 'duplicates'
    ? 'Their copies in your workspace’s Received Files stay.'
    : 'The newest 3 of each kind stay, and anything from the last 30 days.';
}

/** Models have their own section above; duplicate received files show only while there are some. */
function listed(area: StorageAreaView): boolean {
  if (area.area_id === 'models') return false;
  return area.area_id !== 'duplicates' || (area.size_bytes ?? 0) > 0;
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
    <section
      className="settings-snapshot-section stack storage-areas"
      aria-labelledby="settings-storage-areas"
      data-setting-anchor="storage-areas"
    >
      <header className="settings-snapshot-heading">
        <HardDrive size={18} aria-hidden />
        <div>
          <h3 id="settings-storage-areas">What Row-Bot keeps</h3>
          <p>
            {view
              ? `${diskWords(view.free_bytes)} free on ${view.drive}. Row-Bot deletes its own old leftovers every day; your chats, files and models are never deleted on their own.`
              : 'Row-Bot deletes its own old leftovers every day; your chats, files and models are never deleted on their own.'}
          </p>
        </div>
      </header>
      {!view && !error && <Skeleton label="Checking what Row-Bot keeps" />}
      {view && (
        <ul className="storage-area-list" aria-label="What Row-Bot keeps">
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
                  {freeing === area.area_id && (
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
    </section>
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
