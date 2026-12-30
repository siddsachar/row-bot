import { useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  FolderOpen,
  FolderSearch,
  ListChecks,
  RotateCcw,
  Undo2,
} from 'lucide-react';
import type {
  MigrationApplyCommand,
  MigrationApplyReceipt,
  MigrationApplyReview,
  MigrationApplyReviewRequest,
  MigrationPreview,
  MigrationScanRequest,
  MigrationSources,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { Button, Input, Select, Toggle } from '../../ui/primitives';
import { humanizeToken } from '../../ui/format';
import MemoryImportDialog from '../knowledge/MemoryImportDialog';
import { SettingsItem } from './anatomy';
import KeptKeys, { type KeptKey } from './KeptKeys';
import {
  memoryImportIO,
  plural,
  type MemoryImportIO,
} from '../knowledge/memory-import-io';

type MigrationReplacedKey = NonNullable<
  MigrationApplyReceipt['replaced_keys']
>[number];

type Owner = {
  scan: (body: MigrationScanRequest) => Promise<MigrationPreview>;
  review: (body: MigrationApplyReviewRequest) => Promise<MigrationApplyReview>;
  apply: (body: MigrationApplyCommand) => Promise<MigrationApplyReceipt>;
  receipt: (commandId: string) => Promise<MigrationApplyReceipt>;
  /** Put back a key of the person's that the import replaced, from its backup. */
  restoreKey?: (
    commandId: string,
    itemId: string,
  ) => Promise<MigrationApplyReceipt>;
  /** Which old apps are in their usual folders on the computer Row-Bot runs on. */
  sources?: () => Promise<MigrationSources>;
  /** Browse for the old app's folder in the desktop app (a one-use grant). */
  pick?: () => Promise<string | null>;
  /** Import memories, where the memories brought over are reviewed. */
  importIO?: MemoryImportIO;
};

const pendingKey = 'row-bot:migration:pending:v1';
// The last import that replaced keys of the person's, so its Restore buttons
// are still here when they come back to Settings › Data (until the next scan).
const replacedKey = 'row-bot:migration:replaced:v1';

// Where a key or an archive copy is kept is a path (api_keys.json#NAME,
// migration-reports/...): the row's tooltip, not part of its words.
function placeIsTooltip(category: string): boolean {
  return category === 'api_keys' || category === 'archive';
}

function savedCommand(): MigrationApplyCommand | null {
  try {
    const raw = sessionStorage.getItem(pendingKey);
    if (!raw || raw.length > 200_000) return null;
    const value = JSON.parse(raw) as MigrationApplyCommand;
    return typeof value.command_id === 'string' &&
      typeof value.review_digest === 'string'
      ? value
      : null;
  } catch {
    return null;
  }
}

/** Kept while a key of the person's can still be put back, so its button is here after a reload too. */
function rememberReplaced(result: MigrationApplyReceipt) {
  if (result.replaced_keys?.some(canRestore))
    localStorage.setItem(replacedKey, result.command_id);
}

function canRestore(key: MigrationReplacedKey): boolean {
  return !key.restored && key.available !== false;
}

/** What waits in Import memories: the memories found, and past chats to look in if the person chooses. */
function readyToReview({
  found,
  conversations = 0,
}: {
  found: number;
  conversations?: number;
}) {
  const memories = plural(found, 'memory', 'memories');
  const chats = plural(conversations, 'past chat');
  const waiting = !conversations
    ? `${memories} ${found === 1 ? 'is' : 'are'} ready to review.`
    : !found
      ? `${chats} ${conversations === 1 ? 'is' : 'are'} ready to look in for memories.`
      : `${memories} and ${chats} are ready to review.`;
  return `${waiting} Nothing is saved to memory until you check them.`;
}

export function MigrationControls({
  owner,
  canBrowse = false,
  onKeptKeys,
}: {
  owner: Owner;
  canBrowse?: boolean;
  /** How many old keys are kept, for the row this form opens from. */
  onKeptKeys?: (count: number) => void;
}) {
  const [provider, setProvider] = useState<'hermes' | 'openclaw'>('hermes');
  const [source, setSource] = useState('');
  const [target, setTarget] = useState('');
  const [includeSecrets, setIncludeSecrets] = useState(false);
  const [overwrite, setOverwrite] = useState(false);
  const [preview, setPreview] = useState<MigrationPreview | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [review, setReview] = useState<MigrationApplyReview | null>(null);
  const [pending, setPending] = useState<MigrationApplyCommand | null>(
    savedCommand,
  );
  const [receipt, setReceipt] = useState<MigrationApplyReceipt | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [missingReceipt, setMissingReceipt] = useState(false);
  const [detected, setDetected] = useState<MigrationSources['sources']>([]);
  const [keptKeys, setKeptKeys] = useState<KeptKey[]>([]);
  useEffect(() => {
    onKeptKeys?.(keptKeys.length);
  }, [keptKeys, onKeptKeys]);
  // The memories brought over: reviewing them, and once they are imported.
  const [reviewing, setReviewing] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const active = useRef(false);
  const usual = detected.find((item) => item.provider === provider);
  // A folder picked with Browse: its one-use grant, then the preview that
  // spent it (a rescan with other choices reuses that preview's folder).
  const [chosen, setChosen] = useState<string | null>(null);
  const [chosenPlan, setChosenPlan] = useState<string | null>(null);
  const usingChosen = !source.trim() && Boolean(chosen || chosenPlan);
  const useUsual = !source.trim() && !usingChosen && Boolean(usual?.found);

  useEffect(() => {
    if (!owner.sources) return;
    let cancelled = false;
    void owner.sources().then(
      (result) => {
        if (cancelled) return;
        setDetected(result.sources);
        setKeptKeys(result.kept_keys ?? []);
        // Start with the app that is actually on this computer.
        const found = result.sources.filter((item) => item.found);
        if (found.length === 1) setProvider(found[0].provider);
      },
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [owner]);

  useEffect(() => {
    const replaced = localStorage.getItem(replacedKey);
    if (savedCommand() || !replaced || replaced.length > 64) return;
    let cancelled = false;
    void owner.receipt(replaced).then(
      (result) => {
        if (cancelled) return;
        if (result.replaced_keys?.some((key) => !key.restored))
          setReceipt(result);
        // Said once: a key whose backup is gone has nothing left to do here.
        if (!result.replaced_keys?.some(canRestore))
          localStorage.removeItem(replacedKey);
      },
      (cause) => {
        // Only an import that is gone; not a server that didn't answer just now.
        if (clientError(cause).code === 'migration_receipt_missing')
          localStorage.removeItem(replacedKey);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [owner]);

  useEffect(() => {
    const original = savedCommand();
    if (!original) return;
    let cancelled = false;
    void owner.receipt(original.command_id).then(
      (result) => {
        if (cancelled) return;
        setReceipt(result);
        rememberReplaced(result);
        sessionStorage.removeItem(pendingKey);
        setPending(null);
        setError('');
      },
      (cause) => {
        if (!cancelled) {
          setMissingReceipt(
            clientError(cause).code === 'migration_receipt_missing',
          );
          setError(
            `${clientError(cause).message} Check the first import before starting another.`,
          );
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [owner]);

  function forgetChosen() {
    setChosen(null);
    setChosenPlan(null);
  }

  async function browse() {
    const picked = await owner.pick?.();
    if (!picked) return;
    setSource('');
    setChosen(picked);
    setChosenPlan(null);
    clearPreview();
  }

  function clearPreview() {
    localStorage.removeItem(replacedKey);
    setPreview(null);
    setSelected([]);
    setReview(null);
    setReceipt(null);
    setReviewed(false);
    setError('');
  }

  async function scan() {
    if (busy || pending || active.current) return;
    active.current = true;
    setBusy(true);
    clearPreview();
    try {
      const result = await owner.scan({
        provider,
        source,
        target,
        include_secrets: includeSecrets,
        ...(usingChosen
          ? chosen
            ? { source_grant: chosen }
            : { same_source_as: chosenPlan }
          : {}),
      });
      if (usingChosen) {
        setChosen(null);
        setChosenPlan(result.plan_id);
      }
      setPreview(result);
      setSelected(
        result.items
          .filter((item) => item.selected && item.status !== 'archive_only')
          .map((item) => item.id),
      );
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  // Select all ticks what can be imported; archive rows (copied into the
  // report to look at) are ticked one by one.
  const selectable = (preview?.items ?? [])
    .filter(
      (item) =>
        item.status !== 'archive_only' && canSelect(item.status, item.action),
    )
    .map((item) => item.id);
  const archived = (preview?.items ?? []).filter(
    (item) => item.status === 'archive_only' && selected.includes(item.id),
  ).length;

  // Keys the person already has that this import replaces (each kept as a backup key).
  const keysReplaced = (preview?.items ?? []).filter(
    (item) =>
      item.category === 'api_keys' &&
      item.status === 'conflict' &&
      selected.includes(item.id),
  ).length;

  function choose(ids: string[]) {
    setSelected(ids);
    setReview(null);
  }

  function canSelect(status: string, action: string) {
    return (
      action !== 'manual_review' &&
      (status === 'planned' ||
        status === 'sensitive' ||
        status === 'archive_only' ||
        (overwrite && status === 'conflict'))
    );
  }

  async function prepare() {
    if (!preview || !selected.length || busy || pending || active.current)
      return;
    active.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await owner.review({
        plan_id: preview.plan_id,
        revision: preview.revision,
        selected_ids: selected,
        overwrite,
      });
      setReview(result);
    } catch (cause) {
      setError(clientError(cause).message);
      setReview(null);
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  async function apply() {
    if (!review || !preview || busy || pending || active.current) return;
    const command: MigrationApplyCommand = {
      plan_id: review.plan_id,
      revision: review.revision,
      selected_ids: selected,
      overwrite: review.overwrite,
      review_digest: review.review_digest,
      command_id: crypto.randomUUID(),
      confirmed: true,
    };
    active.current = true;
    setBusy(true);
    setError('');
    setReview(null);
    sessionStorage.setItem(pendingKey, JSON.stringify(command));
    setPending(command);
    try {
      const result = await owner.apply(command);
      if (result.command_id !== command.command_id)
        throw new Error("The import's receipt didn't match this import");
      sessionStorage.removeItem(pendingKey);
      setPending(null);
      // What was imported isn't "planned" any more: the receipt says how it went.
      setPreview(null);
      setSelected([]);
      setReceipt(result);
      rememberReplaced(result);
    } catch (cause) {
      const issue = clientError(cause);
      if (
        [
          'migration_changed',
          'migration_plan_missing',
          'invalid_migration_selection',
          'migration_confirmation_required',
          'migration_command_conflict',
        ].includes(issue.code)
      ) {
        sessionStorage.removeItem(pendingKey);
        setPending(null);
      }
      setError(
        `${issue.message} Check the first import before starting another.`,
      );
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  async function restoreKey(itemId: string) {
    if (!receipt || !owner.restoreKey || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await owner.restoreKey(receipt.command_id, itemId);
      setReceipt(result);
      if (!result.replaced_keys?.some(canRestore))
        localStorage.removeItem(replacedKey);
    } catch (cause) {
      const issue = clientError(cause);
      if (issue.code === 'migration_key_backup_missing')
        // The key's own line says so, in place of its button.
        setReceipt({
          ...receipt,
          replaced_keys: receipt.replaced_keys?.map((key) =>
            key.id === itemId ? { ...key, available: false } : key,
          ),
        });
      else setError(issue.message);
    } finally {
      setBusy(false);
    }
  }

  async function checkPending() {
    if (!pending || busy) return;
    setBusy(true);
    try {
      const result = await owner.receipt(pending.command_id);
      setReceipt(result);
      rememberReplaced(result);
      sessionStorage.removeItem(pendingKey);
      setPending(null);
      setMissingReceipt(false);
      setError('');
    } catch (cause) {
      const issue = clientError(cause);
      setMissingReceipt(issue.code === 'migration_receipt_missing');
      setError(issue.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="migration-controls"
      aria-label="Import controls"
      data-setting-anchor="import-everything"
    >
      {/* Card rows; a folder path gets the row's whole width, as three side
          by side cut their placeholders off. */}
      <SettingsItem
        label="Source app"
        control={
          <Select
            value={provider}
            onChange={(event) => {
              setProvider(event.target.value as 'hermes' | 'openclaw');
              forgetChosen();
              clearPreview();
            }}
          >
            <option value="hermes">Hermes Agent</option>
            <option value="openclaw">OpenClaw</option>
          </Select>
        }
      />
      <SettingsItem
        label="Source folder"
        layout="stacked"
        help={
          usingChosen ? (
            <span role="status">Using the folder you chose.</span>
          ) : (
            usual && (
              <span role="status">
                {usual.found
                  ? `Found ${usual.label} in ${usual.place}. Leave Source folder empty to use it.`
                  : canBrowse && owner.pick
                    ? `${usual.label} isn't in its usual folder. Browse for it, or enter the folder it uses.`
                    : `${usual.label} isn't in its usual folder. Enter the folder it uses.`}
              </span>
            )
          )
        }
        control={
          <Input
            value={source}
            onChange={(event) => {
              setSource(event.target.value);
              forgetChosen();
              clearPreview();
            }}
            placeholder={
              usingChosen
                ? 'The folder you chose'
                : usual?.found
                  ? `${usual.place} (found)`
                  : 'Absolute path to the old app folder'
            }
          />
        }
        trailing={
          canBrowse &&
          owner.pick &&
          !usual?.found && (
            <Button
              className="migration-browse"
              disabled={busy || !!pending}
              onClick={() => void browse()}
            >
              <FolderOpen size={16} aria-hidden /> Browse…
            </Button>
          )
        }
      />
      <SettingsItem
        label="Target folder"
        layout="stacked"
        control={
          <Input
            value={target}
            onChange={(event) => {
              setTarget(event.target.value);
              clearPreview();
            }}
            placeholder="Current Row-Bot data folder"
          />
        }
      />
      <SettingsItem
        label="Include API keys and tokens"
        layout="inline"
        bind={false}
        control={
          <Toggle
            label="Include API keys and tokens"
            checked={includeSecrets}
            onChange={(event) => {
              setIncludeSecrets(event.target.checked);
              clearPreview();
            }}
          />
        }
      />
      <SettingsItem
        label="Scan the folders"
        help="Nothing changes yet: you then pick what to import. Source files stay in place."
        bind={false}
        control={
          <Button
            disabled={
              (!source.trim() && !useUsual && !usingChosen) || busy || !!pending
            }
            onClick={() => void scan()}
          >
            <FolderSearch size={16} aria-hidden /> Scan folders
          </Button>
        }
      />
      {error && (
        <p role="alert" className="settings-divided migration-block">
          {error}
        </p>
      )}
      {pending && (
        <div role="status" className="stack settings-divided migration-block">
          <p>
            An import may still be running. Check it before starting another.
          </p>
          <div className="actions">
            <Button disabled={busy} onClick={() => void checkPending()}>
              Check the import
            </Button>
            {missingReceipt && (
              <Button
                variant="ghost"
                onClick={() => {
                  sessionStorage.removeItem(pendingKey);
                  setPending(null);
                  setMissingReceipt(false);
                  setError('');
                }}
              >
                I inspected the target; scan again
              </Button>
            )}
          </div>
        </div>
      )}
      {preview && (
        <div
          className="stack settings-divided migration-block"
          aria-label="Import preview"
        >
          <p role="status">
            {preview.summary.total} items found; {selected.length} selected.
            Scanning made no changes.
          </p>
          {preview.warnings.map((warning, index) => (
            <p key={index} className="muted">
              {warning}
            </p>
          ))}
          <div className="check-field">
            <span>Replace what you already have (a backup is kept first)</span>
            <Toggle
              label="Replace what you already have"
              checked={overwrite}
              onChange={(event) => {
                setOverwrite(event.target.checked);
                setReview(null);
              }}
            />
          </div>
          <div className="actions">
            <Button
              variant="ghost"
              disabled={
                busy ||
                !selectable.length ||
                selectable.every((id) => selected.includes(id))
              }
              onClick={() => choose(selectable)}
            >
              Select all
            </Button>
            <Button
              variant="ghost"
              disabled={busy || !selected.length}
              onClick={() => choose([])}
            >
              Clear all
            </Button>
          </div>
          <div className="stack migration-item-list">
            {preview.items.map((item) => (
              <label key={item.id} className="migration-item">
                <input
                  type="checkbox"
                  checked={selected.includes(item.id)}
                  disabled={!canSelect(item.status, item.action) || busy}
                  onChange={(event) => {
                    setSelected((current) =>
                      event.target.checked
                        ? [...current, item.id]
                        : current.filter((id) => id !== item.id),
                    );
                    setReview(null);
                  }}
                />
                <span>
                  <strong>{item.label}</strong>
                  <small
                    title={
                      placeIsTooltip(item.category)
                        ? item.target || undefined
                        : undefined
                    }
                  >
                    {item.category === 'api_keys'
                      ? 'API key'
                      : humanizeToken(item.category)}
                    {/* "Archive · archive only" said one thing twice. */}
                    {item.status === 'archive_only'
                      ? ''
                      : ` · ${humanizeToken(item.status).toLowerCase()}`}
                    {item.target && !placeIsTooltip(item.category)
                      ? ` · ${item.target}`
                      : ''}
                    {overwrite &&
                    item.category === 'api_keys' &&
                    item.status === 'conflict'
                      ? selected.includes(item.id)
                        ? ' · Replaces your key, which is kept as a backup.'
                        : ' · You already have this key. Tick this to use the imported one instead: yours is then kept as a backup.'
                      : item.reason
                        ? ` · ${item.reason}`
                        : ''}
                  </small>
                </span>
              </label>
            ))}
          </div>
          <div className="actions">
            <Button
              disabled={!selected.length || busy || !!pending}
              onClick={() => void prepare()}
            >
              <ArrowRight size={16} aria-hidden /> Apply selected items
            </Button>
          </div>
        </div>
      )}
      {review && (
        <div
          role="alertdialog"
          aria-label="Confirm import"
          className="stack settings-divided migration-block"
        >
          <h4>Confirm import</h4>
          <p>
            {review.selected - archived} selected items will be imported.{' '}
            {review.conflicts - keysReplaced} conflicting files will be
            replaced. {review.sensitive} sensitive items are included. Backups
            and a report will be written.
          </p>
          {keysReplaced > 0 && (
            <p>
              {plural(keysReplaced, 'API key')} you already have will be
              replaced by the imported {keysReplaced === 1 ? 'one' : 'ones'}.
              Yours {keysReplaced === 1 ? 'is' : 'are'} kept as a backup in
              Row-Bot's key store.
            </p>
          )}
          {archived > 0 && (
            <p>
              {plural(archived, 'archive item')} will be copied into the
              import&apos;s report for you to look at, not imported. Keys and
              tokens in {archived === 1 ? 'it' : 'them'} are hidden.
            </p>
          )}
          <div className="actions">
            <Button disabled={busy} onClick={() => void apply()}>
              Confirm import
            </Button>
            <Button variant="ghost" onClick={() => setReview(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {receipt && (
        <div role="status" className="stack settings-divided migration-block">
          <h4>
            {receipt.status === 'completed'
              ? 'Import complete'
              : 'Import needs attention'}
          </h4>
          {receipt.status === 'interrupted' ? (
            <p>
              The import was interrupted. Inspect the target folder and backups
              before scanning again.
            </p>
          ) : (
            <p>
              {receipt.summary.migrated} brought over; {receipt.summary.errors}{' '}
              errors. Report: {receipt.report || 'unavailable'}.
            </p>
          )}
          {receipt.failed_items.map((item) => (
            <p key={item.id}>
              {humanizeToken(item.id)}: {item.reason}
            </p>
          ))}
          {receipt.replaced_keys?.map((key) => (
            <div key={key.id} className="migration-replaced-key">
              <p>
                <strong>{key.name}</strong>:{' '}
                {key.restored
                  ? 'your old key is back. Its backup is kept too.'
                  : canRestore(key)
                    ? 'replaced by the imported key. Yours is kept as a backup.'
                    : "replaced by the imported key. The backup of yours isn't in Row-Bot's key store any more, so it can't be put back. If you still have it, enter it again in Settings."}
              </p>
              {canRestore(key) && owner.restoreKey && (
                <Button disabled={busy} onClick={() => void restoreKey(key.id)}>
                  <Undo2 size={16} aria-hidden /> Restore my old key
                </Button>
              )}
            </div>
          ))}
          {receipt.memory_review && (
            <p>
              {reviewed
                ? 'You checked these memories in Import memories.'
                : readyToReview(receipt.memory_review)}
            </p>
          )}
          <div className="actions">
            {receipt.memory_review && owner.importIO && !reviewed && (
              <Button variant="primary" onClick={() => setReviewing(true)}>
                <ListChecks size={16} aria-hidden /> Review memories
              </Button>
            )}
            <Button variant="ghost" onClick={() => void scan()}>
              <RotateCcw size={16} aria-hidden /> Scan again
            </Button>
          </div>
        </div>
      )}
      {/* Older imports' backups; this import's own have their rows above. */}
      {!preview && !receipt && keptKeys.length > 0 && (
        <div className="settings-divided migration-block">
          <KeptKeys named keys={keptKeys} onChanged={setKeptKeys} />
        </div>
      )}
      {owner.importIO && receipt?.memory_review && (
        <MemoryImportDialog
          open={reviewing}
          onOpenChange={setReviewing}
          io={owner.importIO}
          batchId={receipt.memory_review.batch_id}
          onImported={() => setReviewed(true)}
        />
      )}
    </div>
  );
}

export default function ConnectedMigrationControls({
  onKeptKeys,
}: {
  onKeptKeys?: (count: number) => void;
}) {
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
  const owner = useRef<Owner>({
    importIO: memoryImportIO(controller),
    scan: (body) => controller.scanMigration(body),
    review: (body) => controller.reviewMigration(body),
    apply: (body) => controller.applyMigration(body),
    receipt: (commandId) => controller.migrationReceipt(commandId),
    restoreKey: (commandId, itemId) =>
      controller.restoreMigrationKey(commandId, itemId),
    sources: () => controller.migrationSources() as Promise<MigrationSources>,
    pick: async () => {
      const picked = await platform.selectFolder(undefined, {
        intentId: crypto.randomUUID(),
        intent: 'migration_source',
        conversationId: null,
        destination: 'migration',
      });
      if (picked.status !== 'ok') return null;
      const value = picked.value as { kind?: string; reference?: string };
      return value.kind === 'folder' && value.reference
        ? value.reference
        : null;
    },
  });
  return (
    <MigrationControls
      owner={owner.current}
      canBrowse={desktop}
      onKeptKeys={onKeptKeys}
    />
  );
}
