import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArchiveRestore,
  Download,
  FolderOpen,
  HardDriveDownload,
} from 'lucide-react';
import type {
  DataBackupCommand,
  DataBackupJob,
  DataBackupReceipt,
  DataBackupSignIn,
  DataBackupState,
  DataRestoreReview,
  SettingsSnapshot,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import { saveBrowserDownload } from '../../platform/download';
import { useRuntime } from '../../runtime';
import { Button } from '../../ui/primitives';
import { SettingsItem } from './anatomy';
import { absoluteTime, humanizeToken, parseTimestamp } from '../../ui/format';
import { When } from '../../ui/When';

type Action = DataBackupCommand['action'];
type Extra = { file_grant?: string; review_id?: string; upload_id?: string };
type Host = SettingsSnapshot['system']['hosted_by'];

export type DataBackupOwner = {
  read: () => Promise<DataBackupState>;
  send: (action: Action, extra?: Extra) => Promise<DataBackupReceipt>;
  /** The desktop pick of one backup archive, or null (cancelled or no desktop). */
  pick: () => Promise<string | null | 'unavailable'>;
  /**
   * Save a backup on this device: the named one, or the one a promise names
   * once it is made (the save starts at the click). Null once saved, else why not.
   */
  download: (name: string | (() => Promise<string>)) => Promise<string | null>;
  /** Send an archive to restore from (no desktop picker); its upload id. */
  upload: (
    file: File,
    progress: (sent: number) => void,
    signal: AbortSignal,
  ) => Promise<string>;
  /** Let a sent archive go when its restore isn't confirmed. */
  discard: (upload: string) => Promise<unknown>;
};

const POLL_MS = 1000;
// A backup for moving that wasn't made: its waiting save just stops.
const NOT_MADE = new Error('backup_not_made');

const JOB_FAILED: Record<string, string> = {
  backup_failed: "The backup didn't finish. Try again.",
  restore_failed:
    "The restore couldn't be prepared. Your profile is unchanged.",
};

const DOWNLOAD_FAILED: Record<string, string> = {
  user_gesture_required: 'Click Download again to save the backup.',
  desktop_download_unavailable:
    'Open Row-Bot in a web browser to download the backup.',
  operation_failed: "The backup couldn't be downloaded. Try again.",
};

const UPLOAD_FAILED: Record<string, string> = {
  upload_expired: 'Sending the backup took too long. Choose it again.',
  upload_incomplete: "The backup didn't finish sending. Choose it again.",
};

function problem(cause: unknown, words: Record<string, string> = {}) {
  const error = clientError(cause);
  return words[error.code] ?? error.message;
}

/**
 * When a backup was made. One from before 5.6 doesn't say in which time zone: a
 * time that would lie ahead here is shown as it was written, never "in 8 hours".
 */
function MadeAt({ value, fallback }: { value: string; fallback: string }) {
  const zoned = /(Z|[+-]\d{2}:\d{2})$/.test(value);
  const made = parseTimestamp(value);
  if (!zoned && made && made.getTime() > Date.now() + 60_000)
    return <>{absoluteTime(new Date(value))}</>;
  return <When value={value} fallback={fallback} />;
}

function signInLine(item: DataBackupSignIn) {
  if (item.kind === 'provider') return `${humanizeToken(item.name)} (provider)`;
  if (item.kind === 'account') return `${item.name} account`;
  if (item.kind === 'channel') return `${item.name} channel`;
  if (item.kind === 'mcp') return `${item.name} (MCP server)`;
  return `${item.name}: new webhook secrets`;
}

function SignInList({ items }: { items: DataBackupSignIn[] }) {
  if (!items.length) return null;
  return (
    <ul className="data-backup-signins" aria-label="Sign in again">
      {items.map((item) => (
        <li key={`${item.kind}:${item.name}`}>{signInLine(item)}</li>
      ))}
    </ul>
  );
}

function size(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  if (bytes < 1024 * 1024 * 1024)
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

/** The desktop app picks the file itself, when its picker can't open. */
const RESTORE_IN_DESKTOP_APP =
  'Restoring picks the backup file in the Row-Bot desktop app on the computer Row-Bot runs on.';

/**
 * What the host does about backups of the server (F3), in its own words: one
 * quiet line under the server's own copy. PikaPods keeps its own; Railway
 * does only on its Pro plan.
 */
function HostBackups({ note }: { note: string }) {
  return <p className="muted data-backup-host">{note}</p>;
}

/**
 * Settings › Data: Back up now, and Restore from backup on the next start,
 * from any signed-in device. A device that can't open the Backups folder
 * downloads the backup, and sends the file it restores from. Away from the
 * computer Row-Bot runs on (a hosted Row-Bot, or a server), Download backup
 * comes first: it makes a fresh backup and saves it on this device, then says
 * what that backup's own manifest leaves out and what to sign in to again
 * (U9). Back up now keeps its copy on the server, and says so (F3).
 */
export function DataBackup({
  owner,
  canPick = true,
  host = null,
}: {
  owner: DataBackupOwner;
  /** The desktop app picks a backup file to restore; other devices send one. */
  canPick?: boolean;
  /** The company that runs this Row-Bot (H13), which may back up the server too. */
  host?: Host;
}) {
  const [state, setState] = useState<DataBackupState | null>(null);
  const [review, setReview] = useState<DataRestoreReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [sending, setSending] = useState<{ sent: number; size: number } | null>(
    null,
  );
  const [error, setError] = useState('');
  // Back up now finished: the backup's name and the files it couldn't read.
  const [notice, setNotice] = useState<{
    name: string;
    skipped: string[];
  } | null>(null);
  // Download backup (away from the computer Row-Bot runs on): the backup made
  // for it, and whether it was saved on this device.
  const [moved, setMoved] = useState<DataBackupJob | null>(null);
  const [saved, setSaved] = useState(false);
  const place = usePlace();
  // A hosted Row-Bot, or a server: Back up now keeps its copy over there (F3).
  const remote = place.kind !== 'this_computer';
  const hosted = place.kind === 'hosted';
  const server = hosted ? 'your Row-Bot server' : place.noun;
  const alive = useRef(true);
  const watched = useRef<string | null>(null);
  const moving = useRef(false);
  const files = useRef<HTMLInputElement>(null);
  const transfer = useRef<AbortController | null>(null);
  // The archive this page sent, until its restore is confirmed or let go.
  const uploaded = useRef<string | null>(null);
  // The backup Download backup is making, which its save waits for.
  const making = useRef<{
    resolve: (name: string) => void;
    reject: (cause: Error) => void;
  } | null>(null);
  const settleMaking = useCallback((name: string | null) => {
    const pending = making.current;
    making.current = null;
    if (pending) {
      if (name) pending.resolve(name);
      else pending.reject(NOT_MADE);
    }
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await owner.read();
      if (!alive.current) return;
      setState(next);
      const job = next.job;
      if (job && job.status !== 'running' && watched.current === job.kind) {
        watched.current = null;
        const forMove = moving.current && job.kind === 'backup';
        moving.current = false;
        if (job.status === 'failed') {
          if (forMove) settleMaking(null);
          setError(
            (job.code &&
              (JOB_FAILED[job.code] ??
                clientError({ code: job.code }).message)) ||
              JOB_FAILED[`${job.kind}_failed`],
          );
        } else if (forMove) {
          // Its save started at the click and has waited for this backup.
          setMoved(job);
          setSaved(false);
          settleMaking(job.name ?? null);
        } else if (job.kind === 'backup')
          setNotice({
            name: job.name ?? next.last_backup_name ?? '',
            skipped: job.skipped ?? [],
          });
      }
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    }
  }, [owner, settleMaking]);

  const forget = useCallback(() => {
    const upload = uploaded.current;
    uploaded.current = null;
    if (upload) void owner.discard(upload).catch(() => undefined);
  }, [owner]);

  useEffect(() => {
    alive.current = true;
    void refresh();
    return () => {
      alive.current = false;
      transfer.current?.abort();
      forget();
      settleMaking(null);
    };
  }, [refresh, forget, settleMaking]);

  const running = state?.job?.status === 'running';
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [running, refresh]);

  async function send(action: Action, extra?: Extra) {
    setBusy(true);
    setError('');
    setNotice(null);
    try {
      const receipt = await owner.send(action, extra);
      if (!alive.current) return null;
      setState(receipt.state);
      if (receipt.status === 'accepted')
        watched.current = action === 'backup' ? 'backup' : 'restore';
      return receipt;
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
      return null;
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function download(
    name:
      | string
      | (() => Promise<string>)
      | null
      | undefined = state?.last_backup_name,
  ) {
    if (!name) return;
    setError('');
    setDownloading(true);
    try {
      // Called straight from the click: the browser saves only for a gesture.
      const reason = await owner.download(name);
      if (!alive.current) return;
      // A browser that wouldn't save even from the click: the backup's own
      // line offers the click that saves it, once it is made.
      if (reason === 'user_gesture_required' && typeof name !== 'string')
        return;
      if (reason)
        setError(DOWNLOAD_FAILED[reason] ?? DOWNLOAD_FAILED.operation_failed);
      else if (typeof name !== 'string' || name === moved?.name) setSaved(true);
    } catch (cause) {
      if (!alive.current || cause === NOT_MADE) return;
      setError(problem(cause));
      // Gone, or a newer backup since: show the one there is now.
      if (clientError(cause).code === 'backup_unavailable') void refresh();
    } finally {
      if (alive.current) setDownloading(false);
    }
  }

  /**
   * Move Row-Bot: make a fresh backup and save it, in one click. The save
   * starts now, while the click counts, and waits for the backup to be made.
   * A backup made for moving that the browser wouldn't save is saved instead.
   */
  function moveOut() {
    if (moved?.name && !saved) {
      void download(moved.name);
      return;
    }
    moving.current = true;
    const made = new Promise<string>((resolve, reject) => {
      making.current = { resolve, reject };
    });
    void download(() => made);
    void send('backup').then((receipt) => {
      if (receipt?.status === 'accepted') return;
      moving.current = false;
      settleMaking(null);
    });
  }

  async function chooseBackup() {
    setError('');
    setNotice(null);
    const picked = await owner.pick();
    if (!alive.current || picked === null) return;
    if (picked === 'unavailable') {
      setError(RESTORE_IN_DESKTOP_APP);
      return;
    }
    const receipt = await send('inspect_restore', { file_grant: picked });
    if (receipt?.review) setReview(receipt.review);
  }

  async function sendBackup(file: File) {
    setError('');
    setNotice(null);
    setReview(null);
    forget();
    const control = new AbortController();
    transfer.current = control;
    setSending({ sent: 0, size: file.size });
    let upload: string;
    try {
      upload = await owner.upload(
        file,
        (sent) => {
          if (alive.current) setSending({ sent, size: file.size });
        },
        control.signal,
      );
    } catch (cause) {
      if (alive.current && !control.signal.aborted)
        setError(problem(cause, UPLOAD_FAILED));
      return;
    } finally {
      if (transfer.current === control) transfer.current = null;
      if (alive.current) setSending(null);
    }
    uploaded.current = upload;
    if (!alive.current) {
      forget();
      return;
    }
    // Checked exactly as a picked file is; refused files are let go.
    const receipt = await send('inspect_restore', { upload_id: upload });
    if (receipt?.review) setReview(receipt.review);
    else forget();
  }

  function cancelReview() {
    setReview(null);
    forget();
  }

  async function confirmRestore() {
    if (!review) return;
    // The pending line below says what happens next.
    const receipt = await send('restore', { review_id: review.review_id });
    setReview(null);
    // Once staged, Row-Bot deletes the sent archive itself.
    if (receipt) uploaded.current = null;
    else forget();
  }

  if (!state)
    return <p className="muted data-backup-loading">Checking backups…</p>;

  const pending = state.pending_restore;
  const result = state.restore_result;
  const locked = busy || running;
  const percent = sending
    ? Math.floor((sending.sent / Math.max(1, sending.size)) * 100)
    : 0;
  return (
    <div className="data-backup">
      {result && (
        <div
          className={`data-backup-result settings-divided ${result.status === 'failed' ? 'is-danger' : ''}`}
          role="status"
        >
          {result.status === 'applied' ? (
            <>
              <strong>
                Restored the backup from{' '}
                <MadeAt value={result.source_created_at} fallback="earlier" />.
              </strong>
              {result.kept_aside && (
                <p>
                  Your previous profile is kept in the “{result.kept_aside}”
                  folder inside Row-Bot’s data folder.
                </p>
              )}
              {result.workspace_missing && (
                <p>
                  The workspace folder “{result.workspace_missing.folder}” isn’t
                  on this computer. Row-Bot uses{' '}
                  {result.workspace_missing.in_use} for now;{' '}
                  <Link to="/settings/system#workspace-folder">
                    choose another
                  </Link>{' '}
                  or bring it back.
                </p>
              )}
              {result.documents_left_out && (
                <p>
                  Backups hold the memories learned from your documents, but not
                  the documents in Knowledge. On the computer this backup was
                  made on, they’re still there. On another one, add your
                  original files again, also to your projects.
                </p>
              )}
              {result.sign_in_again.length > 0 && (
                <p>
                  Backups never hold passwords or sign-ins. Set these up again:
                </p>
              )}
              <SignInList items={result.sign_in_again} />
            </>
          ) : (
            <strong>
              The restore didn’t finish, so Row-Bot kept your profile as it was.
            </strong>
          )}
          <Button disabled={locked} onClick={() => void send('dismiss_result')}>
            Done
          </Button>
        </div>
      )}
      {remote && (
        <SettingsItem
          icon={<Download size={16} aria-hidden />}
          tone="neutral"
          label="Download a backup"
          help={`Makes a fresh backup and saves it on this device.${
            hosted
              ? ' To move Row-Bot to your computer, install Row-Bot there, open Settings › Data and choose Restore from backup.'
              : ''
          }`}
          bind={false}
          status={
            moved && (
              <div className="data-backup-moved" role="status">
                <p>
                  {saved
                    ? `Downloaded “${moved.name}”.`
                    : downloading
                      ? `Saving “${moved.name}”…`
                      : `“${moved.name}” is ready. Choose Download backup to save it.`}
                </p>
                {Boolean(moved.left_out?.length) && (
                  <p>Not in the backup: {moved.left_out!.join(' · ')}</p>
                )}
                {Boolean(moved.sign_in_again?.length) && (
                  <>
                    <p>After restoring it, set these up again:</p>
                    <SignInList items={moved.sign_in_again!} />
                  </>
                )}
              </div>
            )
          }
          control={
            <Button
              variant="primary"
              disabled={locked || downloading}
              onClick={moveOut}
            >
              <Download size={16} aria-hidden />
              {running && state.job?.kind === 'backup'
                ? 'Backing up…'
                : downloading
                  ? 'Downloading…'
                  : 'Download backup'}
            </Button>
          }
        />
      )}
      <SettingsItem
        icon={<HardDriveDownload size={16} aria-hidden />}
        tone="neutral"
        label="Back up now"
        help={`Saves conversations, memories, workflows, designs and settings ${
          remote ? `on ${server}` : `to the ${state.folder} folder`
        }. Passwords, keys, sign-ins, caches, logs and the documents you added to Knowledge are left out, so keep your original files. Links and start commands of apps you added yourself are kept, without the keys Row-Bot recognises. Look at them before you share a backup.`}
        bind={false}
        status={
          <>
            <p className="muted">
              Last backup:{' '}
              {state.last_backup_at ? (
                <When value={state.last_backup_at} />
              ) : (
                'never'
              )}
              {/* Show in folder needs that computer's screen; other devices download it. */}
              {!state.reveal_available && state.last_backup_name && (
                <Button
                  variant="ghost"
                  disabled={downloading}
                  onClick={() => void download()}
                >
                  <Download size={14} aria-hidden />
                  {downloading ? 'Downloading…' : 'Download'}
                </Button>
              )}
            </p>
            {remote && host?.backups_note && (
              <HostBackups note={host.backups_note} />
            )}
          </>
        }
        control={
          <Button
            variant={remote ? 'secondary' : 'primary'}
            disabled={locked}
            onClick={() => void send('backup')}
          >
            <HardDriveDownload size={16} aria-hidden />
            {running && state.job?.kind === 'backup'
              ? 'Backing up…'
              : 'Back up now'}
          </Button>
        }
      />
      {notice && (
        <p className="settings-saved-note settings-divided" role="status">
          {remote
            ? `Saved on ${server}. Download it to keep a copy somewhere else.`
            : `Saved “${notice.name}” in ${state.folder}.`}
          {notice.skipped.length > 0 &&
            // The file's name, never its path inside Row-Bot's folder (U11).
            ` Left out ${notice.skipped.length === 1 ? `${notice.skipped[0].split('/').pop()}, which` : `${notice.skipped.length} files that`} couldn't be read.`}
          {state.last_backup_name &&
            // The file manager opens on the computer Row-Bot runs on.
            state.reveal_available && (
              <Button
                variant="ghost"
                disabled={locked}
                onClick={() => void send('reveal')}
              >
                <FolderOpen size={14} aria-hidden />
                Show in folder
              </Button>
            )}
        </p>
      )}
      <SettingsItem
        icon={<ArchiveRestore size={16} aria-hidden />}
        tone="neutral"
        label="Restore from backup"
        help={`${
          canPick
            ? 'Checks the backup first.'
            : 'Sends the backup file to Row-Bot and checks it first.'
        } ${
          hosted
            ? 'A backup from Row-Bot on your computer works too.'
            : 'A backup from a hosted Row-Bot works too.'
        } Your current profile is kept aside, and nothing changes until Row-Bot restarts.`}
        bind={false}
        status={
          sending && (
            <p className="muted" role="status">
              Sending the backup… {percent}% of {size(sending.size)}
            </p>
          )
        }
        control={
          sending ? (
            <Button onClick={() => transfer.current?.abort()}>Stop</Button>
          ) : (
            <Button
              disabled={locked || Boolean(pending)}
              onClick={() =>
                canPick ? void chooseBackup() : files.current?.click()
              }
            >
              <ArchiveRestore size={16} aria-hidden />
              {running && state.job?.kind === 'restore'
                ? 'Preparing…'
                : 'Restore from backup…'}
            </Button>
          )
        }
      />
      {!canPick && (
        <input
          ref={files}
          type="file"
          accept=".zip,application/zip"
          hidden
          aria-label="Backup file to restore"
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (file) void sendBackup(file);
          }}
        />
      )}
      {review && (
        <div
          className="data-backup-review settings-divided"
          role="group"
          aria-label="Restore this backup?"
        >
          <strong>Restore “{review.source_name}”?</strong>
          <p>
            Made{' '}
            <MadeAt value={review.created_at} fallback="at an unknown time" />{' '}
            by Row-Bot {review.app_version} · {review.files} files ·{' '}
            {size(review.bytes)}
          </p>
          <p>
            When Row-Bot next starts, this replaces your conversations,
            memories, workflows and settings. Your current profile is moved
            aside first, so it can be brought back.
          </p>
          {review.turns_memory_on && (
            <p>Memory will be on again, as it was in this backup.</p>
          )}
          {review.sign_in_again.length > 0 && (
            <p>Afterwards, set these up again:</p>
          )}
          <SignInList items={review.sign_in_again} />
          <div className="button-row">
            <Button
              variant="danger"
              disabled={locked}
              onClick={() => void confirmRestore()}
            >
              Restore on restart
            </Button>
            <Button disabled={locked} onClick={cancelReview}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {pending && (
        <div className="data-backup-pending settings-divided" role="status">
          <p>
            A restore from “{pending.source_name}” will apply the next time
            Row-Bot starts.
          </p>
          <Button disabled={locked} onClick={() => void send('cancel_restore')}>
            Cancel restore
          </Button>
        </div>
      )}
      {error && (
        <p className="settings-error settings-divided" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

export default function ConnectedDataBackup({ host = null }: { host?: Host }) {
  const { controller, platform } = useRuntime();
  const [desktop, setDesktop] = useState(false);
  useEffect(() => {
    let live = true;
    void platform
      .discover()
      .then((value) => {
        if (live)
          setDesktop(value.status === 'ok' && value.value.kind === 'pywebview');
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [platform]);
  const owner = useRef<DataBackupOwner>({
    read: () => controller.dataBackup() as Promise<DataBackupState>,
    send: (action, extra) =>
      controller.executeDataBackup({
        command_id: crypto.randomUUID(),
        action,
        ...(extra ?? {}),
      }),
    pick: async () => {
      const picked = await platform.selectFile(undefined, {
        intentId: crypto.randomUUID(),
        intent: 'restore_backup',
        conversationId: null,
        destination: 'data-restore',
      });
      if (picked.status === 'cancelled') return null;
      if (picked.status !== 'ok') return 'unavailable';
      const value = picked.value as { kind?: string; reference?: string };
      if (value.kind !== 'file' || !value.reference) return 'unavailable';
      return value.reference;
    },
    download: async (name) => {
      // The server's own refusal says more than "the download failed".
      let refused: unknown;
      let chosen = typeof name === 'string' ? name : '';
      const saved = await saveBrowserDownload(
        async () => {
          try {
            if (typeof name !== 'string') chosen = await name();
            return await controller.downloadDataBackup(chosen);
          } catch (cause) {
            refused = cause;
            throw cause;
          }
        },
        typeof name === 'string' ? name : () => chosen,
      );
      if (refused !== undefined) throw refused;
      return saved.status === 'unavailable' ? saved.reason : null;
    },
    upload: (file, progress, signal) =>
      controller.uploadDataBackup(file, progress, signal),
    discard: (upload) => controller.cancelDataBackupUpload(upload),
  });
  return <DataBackup owner={owner.current} canPick={desktop} host={host} />;
}
