import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import type {
  EntitySummaryPage,
  KnowledgeMaintenanceReceipt,
  KnowledgeMaintenanceReview,
  KnowledgeSettingsSnapshot,
  WikiSettingsSnapshot,
} from '../../api/types';
import { clientError, cutShort } from '../../api/errors';
import {
  Brain,
  BrushCleaning,
  ChevronRight,
  Import,
  Laptop,
} from 'lucide-react';
import { Button, Toggle } from '../../ui/primitives';
import { AppLink } from '../../ui/app-link';
import { OnYourComputer, usePhone } from '../../ui/on-your-computer';
import '../../ui/styles/phone-memory.css';
import { humanizeToken } from '../../ui/format';
import { useNotify } from '../../ui/overlays';
import {
  DangerAction,
  SettingsDangerZone,
  SettingsGroup,
  SettingsItem,
  SettingsStatus,
  useTabForAnchor,
} from './anatomy';
import { VaultLeaves } from '../knowledge/vault-leaves';
import WikiSettings, {
  type WikiSettingsSession,
} from '../knowledge/WikiSettings';
import type { SettingsMutationIO } from './SettingsSnapshotPanels';
import MemoryImportDialog from '../knowledge/MemoryImportDialog';
import type { MemoryImportIO } from '../knowledge/memory-import-io';
import MemoryReviewDialog from '../knowledge/MemoryReviewDialog';
import type { MemoryReviewIO } from '../knowledge/memory-review-io';

export type KnowledgeMaintenanceIO = {
  review(
    action: 'knowledge.delete_all',
    catalogRevision: string,
    targets: { entity_id: string; revision: string }[],
    signal?: AbortSignal,
  ): Promise<KnowledgeMaintenanceReview>;
  execute(
    review: KnowledgeMaintenanceReview,
    commandId: string,
  ): Promise<KnowledgeMaintenanceReceipt>;
  receipt(
    commandId: string,
    signal?: AbortSignal,
  ): Promise<KnowledgeMaintenanceReceipt>;
};

/**
 * Settings › Memory: only settings (B264). Browsing, search, review, bulk
 * actions and the recall and change logs live in Home › Knowledge. A phone
 * (D12 A) opens its memory list from "Your memories"; import, clean-up and
 * the graph's numbers stay on the computer, and a link to those numbers says
 * so.
 */
export default function MemorySettings({
  snapshot,
  settingsMutation,
  overnight,
  pending,
  wikiSession,
  wikiSnapshot,
  loadCatalog,
  maintenance,
  onMutation,
  importIO,
  reviewIO,
  refreshToken = 0,
}: {
  snapshot?: KnowledgeSettingsSnapshot;
  settingsMutation?: SettingsMutationIO | null;
  /** The Dream Cycle's switch and hours (Preferences' fields): memory's overnight job. */
  overnight?: ReactNode;
  /** While the saved settings load, or if they can't: their loading or error state, with Retry. */
  pending?: ReactNode;
  wikiSession?: WikiSettingsSession;
  wikiSnapshot?: WikiSettingsSnapshot;
  /** Import memories from another assistant (the same dialog as Knowledge's). */
  importIO?: MemoryImportIO;
  /** Review memory: suggestions to keep, merge, rewrite or remove (the same dialog as Knowledge's). */
  reviewIO?: MemoryReviewIO;
  /** The saved catalog, whose revision "Delete all" is reviewed against. */
  loadCatalog?: (signal?: AbortSignal) => Promise<EntitySummaryPage>;
  maintenance?: KnowledgeMaintenanceIO;
  onMutation?: () => void;
  refreshToken?: number;
}) {
  const notify = useNotify();
  const phone = usePhone();
  // A link to the graph's numbers (settings search's "Graph health").
  const [linked] = useTabForAnchor<'' | 'graph'>('', {
    'memory-graph': 'graph',
  });
  const [catalog, setCatalog] = useState<EntitySummaryPage | null>(null);
  const [error, setError] = useState('');
  const [memoryCommand, setMemoryCommand] = useState<{
    commandId: string;
    request: Parameters<SettingsMutationIO['execute']>[0];
    review: Parameters<SettingsMutationIO['execute']>[1];
  } | null>(null);
  const [memoryPending, setMemoryPending] = useState(false);
  const memoryBusy = useRef(false);
  const [review, setReview] = useState<KnowledgeMaintenanceReview | null>(null);
  const [deletePending, setDeletePending] = useState<string | null>(null);
  const [deleteResult, setDeleteResult] =
    useState<KnowledgeMaintenanceReceipt | null>(null);
  const [dangerOpen, setDangerOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [reviewing, setReviewing] = useState<{ importBatch?: string } | null>(
    null,
  );

  useEffect(() => {
    if (!loadCatalog) return;
    const abort = new AbortController();
    setCatalog(null);
    loadCatalog(abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setCatalog(value);
      },
      (cause: unknown) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [loadCatalog, refreshToken]);

  async function reviewMemory(enabled: boolean) {
    if (
      !settingsMutation ||
      !snapshot ||
      memoryPending ||
      memoryCommand ||
      memoryBusy.current
    )
      return;
    memoryBusy.current = true;
    const request = {
      settings_revision: settingsMutation.revision,
      page: 'knowledge' as const,
      field: 'memory_enabled',
      value: enabled,
    };
    let admitted = false;
    setMemoryPending(true);
    setError('');
    try {
      const reviewed = await settingsMutation.review(request);
      const captured = {
        commandId: crypto.randomUUID(),
        request,
        review: reviewed,
      };
      setMemoryCommand(captured);
      admitted = true;
      const receipt = await settingsMutation.execute(
        captured.request,
        captured.review,
        captured.commandId,
      );
      if (receipt.status === 'completed' && receipt.snapshot) {
        settingsMutation.onSnapshot(receipt.snapshot);
        setMemoryCommand(null);
        notify(`Memory turned ${enabled ? 'on' : 'off'}`);
      } else
        setError(
          "Row-Bot couldn't confirm the memory setting. Check again before retrying.",
        );
    } catch (cause) {
      setError(
        admitted
          ? "Row-Bot couldn't confirm the memory setting. Check again before retrying."
          : clientError(cause).message,
      );
    } finally {
      memoryBusy.current = false;
      setMemoryPending(false);
    }
  }

  async function checkMemoryReceipt() {
    if (!settingsMutation || !memoryCommand || memoryPending) return;
    setMemoryPending(true);
    try {
      const receipt = await settingsMutation.receipt(memoryCommand.commandId);
      if (receipt.status === 'completed' && receipt.snapshot) {
        settingsMutation.onSnapshot(receipt.snapshot);
        setMemoryCommand(null);
        setError('');
      } else
        setError(
          'The memory setting outcome is still uncertain. No action was repeated.',
        );
    } catch (cause) {
      const ended = cutShort(cause);
      if (ended) {
        setMemoryCommand(null);
        void settingsMutation
          .refreshSnapshot?.()
          .then(settingsMutation.onSnapshot, () => undefined);
      }
      setError(
        ended ||
          'The memory setting outcome is still uncertain. No action was repeated.',
      );
    } finally {
      setMemoryPending(false);
    }
  }

  async function beginDeleteAll() {
    if (!maintenance || !catalog || deletePending) return;
    setError('');
    try {
      setReview(
        await maintenance.review('knowledge.delete_all', catalog.revision, []),
      );
      setDeleteResult(null);
      setDangerOpen(true);
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }

  function finish(result: KnowledgeMaintenanceReceipt) {
    setDeleteResult(result);
    setDeletePending(null);
    if (result.status !== 'completed') return;
    setReview(null);
    onMutation?.();
  }

  async function applyDeleteAll() {
    if (!maintenance || !review || deletePending) return;
    const commandId = crypto.randomUUID();
    setDeletePending(commandId);
    try {
      finish(await maintenance.execute(review, commandId));
    } catch {
      setError(
        "Row-Bot couldn't confirm the deletion. Check again before retrying.",
      );
    }
  }

  async function checkDeleteReceipt() {
    if (!maintenance || !deletePending) return;
    try {
      finish(await maintenance.receipt(deletePending));
    } catch (cause) {
      const ended = cutShort(cause);
      if (ended) {
        setDeletePending(null);
        setReview(null);
        onMutation?.();
      }
      setError(
        ended ||
          'The deletion outcome is still unconfirmed. No action was repeated.',
      );
    }
  }

  const memoryOn = snapshot?.memory_enabled === true;
  const canDeleteAll = Boolean(
    maintenance &&
    catalog?.availability === 'available' &&
    catalog.total != null &&
    snapshot?.entities,
  );
  return (
    <div className="stack settings-snapshot-page">
      {!snapshot && pending}
      {snapshot && (
        <SettingsStatus
          tone={memoryOn ? 'success' : 'neutral'}
          more={
            snapshot.availability === 'available'
              ? [`${snapshot.entities.toLocaleString()} memories`]
              : []
          }
        >
          {!snapshot.memory_available
            ? 'Memory unavailable'
            : memoryOn
              ? 'Memory on'
              : 'Memory off'}
        </SettingsStatus>
      )}
      {snapshot && (
        <SettingsGroup title="Remembering">
          <SettingsItem
            label="Memory"
            help="Row-Bot remembers what it learns and recalls it when it helps."
            layout="inline"
            control={
              <Toggle
                label="Enable Memory"
                checked={memoryOn}
                disabled={
                  !settingsMutation ||
                  !snapshot.memory_available ||
                  memoryPending ||
                  Boolean(memoryCommand)
                }
                onChange={(event) => void reviewMemory(event.target.checked)}
              />
            }
            trailing={
              memoryCommand && (
                <Button
                  disabled={memoryPending}
                  onClick={() => void checkMemoryReceipt()}
                >
                  Check again
                </Button>
              )
            }
          />
          {phone ? (
            <AppLink
              className="settings-row phone-memory-link"
              to="/?tab=knowledge"
              aria-label={
                snapshot.availability === 'available'
                  ? `Your memories (${snapshot.entities.toLocaleString()})`
                  : 'Your memories'
              }
            >
              <span className="settings-row-label">Your memories</span>
              {snapshot.availability === 'available' && (
                <span className="phone-memory-link-count">
                  {snapshot.entities.toLocaleString()}
                </span>
              )}
              <ChevronRight size={18} aria-hidden />
            </AppLink>
          ) : (
            <OpenRow
              icon={<Brain size={16} />}
              label="Your memories"
              help="Browse, search and edit them in Home › Knowledge, check the ones Row-Bot was unsure about, and see what recall used."
              to="/?tab=knowledge"
            />
          )}
          {importIO && !phone && (
            <OpenRow
              icon={<Import size={16} />}
              label="Import memories"
              help="What ChatGPT, Claude, Gemini or another assistant knows about you; you check each one before it is saved. Everything from Hermes Agent or OpenClaw is in Data › Import from another assistant."
              onClick={() => setImporting(true)}
            />
          )}
          {reviewIO && !phone && (
            <OpenRow
              icon={<BrushCleaning size={16} />}
              label="Review memory"
              help="Row-Bot suggests what to keep, merge, rewrite or remove, each with a reason. Nothing changes until you approve, and you can undo it."
              onClick={() => setReviewing({})}
            />
          )}
        </SettingsGroup>
      )}
      {snapshot && overnight}
      {snapshot && phone && linked !== 'graph' && (
        <p className="phone-memory-note">
          <Laptop size={16} aria-hidden />
          <span>The graph, import and clean-up are on your computer.</span>
        </p>
      )}
      {/* Counts of nothing say nothing: shown once there are memories, or
          when they can't be read (U40). */}
      {snapshot &&
        !phone &&
        (snapshot.availability === 'unavailable' || snapshot.entities > 0) && (
          <GraphHealth snapshot={snapshot} />
        )}
      {phone && linked === 'graph' && (
        <div className="phone-memory-notice" data-setting-anchor="memory-graph">
          <OnYourComputer what="How your memories link">
            The memory graph needs a bigger screen.
          </OnYourComputer>
        </div>
      )}
      {wikiSession && (
        <WikiSettings compact session={wikiSession} snapshot={wikiSnapshot} />
      )}
      {error && <p role="alert">{error}</p>}
      {snapshot && (
        <SettingsDangerZone
          meta="Permanent actions on all your memories"
          open={dangerOpen}
          onOpenChange={setDangerOpen}
        >
          <DangerAction
            title="Delete all memories"
            description="Permanently deletes every saved memory. You see exactly what will go before you confirm. Wiki files Row-Bot wrote and its search indexes go too; your other files in the vault are kept."
          >
            <Button
              variant="danger"
              disabled={
                !canDeleteAll || Boolean(deletePending) || Boolean(review)
              }
              onClick={() => void beginDeleteAll()}
            >
              Delete all memories ({snapshot.entities.toLocaleString()})
            </Button>
          </DangerAction>
          {review && (
            <section
              className="settings-reviewed-action stack"
              aria-label="Reviewed memory deletion"
            >
              <p>
                {review.entity_count.toLocaleString()}{' '}
                {review.entity_count === 1 ? 'memory' : 'memories'} will be
                removed. Related graph links, local search indexes, and
                Row-Bot-managed Wiki files will be cleaned up; external files
                are preserved.
              </p>
              <VaultLeaves leaves={review.vault} gone="deleted" />
              <div className="actions">
                <Button
                  disabled={Boolean(deletePending)}
                  onClick={() => setReview(null)}
                >
                  Cancel
                </Button>
                <Button
                  variant="danger"
                  disabled={Boolean(deletePending)}
                  onClick={() => void applyDeleteAll()}
                >
                  Confirm permanent deletion
                </Button>
              </div>
            </section>
          )}
          {deleteResult && deleteResult.status !== 'completed' && (
            <p role="alert">
              Deletion was {humanizeToken(deleteResult.status).toLowerCase()}.
              Deleted {deleteResult.deleted_count}; stale{' '}
              {deleteResult.stale_count}; missing {deleteResult.missing_count}.
            </p>
          )}
          {deletePending && (
            <Button onClick={() => void checkDeleteReceipt()}>
              Check deletion
            </Button>
          )}
        </SettingsDangerZone>
      )}
      {importIO && (
        <MemoryImportDialog
          open={importing && !phone}
          onOpenChange={setImporting}
          io={importIO}
          onImported={onMutation}
          onReview={
            reviewIO
              ? (importBatch) => {
                  setImporting(false);
                  setReviewing({ importBatch });
                }
              : undefined
          }
        />
      )}
      {reviewIO && (
        <MemoryReviewDialog
          open={reviewing !== null && !phone}
          onOpenChange={(open) => {
            if (!open) setReviewing(null);
          }}
          io={reviewIO}
          importBatch={reviewing?.importBatch}
          onChanged={onMutation}
        />
      )}
    </div>
  );
}

/** How many memories there are and how well they connect. */
/**
 * A row that opens something (a dialog, or Home › Knowledge), with a chevron
 * at its end (audit #9): the whole row is the button, not an icon on the right.
 */
function OpenRow({
  icon,
  label,
  help,
  to,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  help: string;
  to?: string;
  onClick?: () => void;
}) {
  const id = useId();
  const body = (
    <>
      <span className="settings-row-icon" data-tone="neutral" aria-hidden>
        {icon}
      </span>
      <span className="settings-row-text">
        <span className="settings-row-label" id={`${id}-label`}>
          {label}
        </span>
        <span className="settings-row-help" id={`${id}-help`}>
          {help}
        </span>
      </span>
      <ChevronRight size={16} aria-hidden />
    </>
  );
  const props = {
    className: 'settings-divided settings-row-open',
    'aria-labelledby': `${id}-label`,
    'aria-describedby': `${id}-help`,
  };
  return to ? (
    <AppLink {...props} to={to}>
      {body}
    </AppLink>
  ) : (
    <button type="button" {...props} onClick={onClick}>
      {body}
    </button>
  );
}

function GraphHealth({ snapshot }: { snapshot: KnowledgeSettingsSnapshot }) {
  return (
    <SettingsGroup title="How your memories link" anchor="memory-graph">
      {snapshot.availability === 'available' ? (
        <>
          <SettingsItem
            label="Memories"
            help={
              snapshot.entity_types
                .map(
                  (item) =>
                    `${humanizeToken(item.kind)} ${item.count.toLocaleString()}`,
                )
                .join(' · ') || undefined
            }
            bind={false}
            control={
              <span className="settings-row-value">
                {snapshot.entities.toLocaleString()} memories ·{' '}
                {snapshot.relations.toLocaleString()} links
              </span>
            }
          />
          <SettingsItem
            label="Groups of linked memories"
            help={`The largest holds ${snapshot.largest_component.toLocaleString()} ${snapshot.largest_component === 1 ? 'memory' : 'memories'}.`}
            bind={false}
            control={
              <span className="settings-row-value">
                {snapshot.connected_components.toLocaleString()}
              </span>
            }
          />
          <SettingsItem
            label="Memories on their own"
            help="Not linked to any other memory yet."
            bind={false}
            control={
              <span className="settings-row-value">
                {snapshot.isolated_entities.toLocaleString()}
              </span>
            }
          />
        </>
      ) : (
        <SettingsItem
          label="Memory graph"
          help={
            snapshot.availability === 'missing'
              ? 'No saved memory graph has been created yet.'
              : 'Saved memory graph statistics are unavailable.'
          }
        />
      )}
    </SettingsGroup>
  );
}
