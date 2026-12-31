import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type {
  EntitySummaryPage,
  KnowledgeMaintenanceReceipt,
  KnowledgeMaintenanceReview,
  KnowledgeSettingsSnapshot,
  SettingsSnapshot,
  WikiSettingsSnapshot,
} from '../../api/types';
import { clientError, cutShort } from '../../api/errors';
import { Brain, ChevronRight } from 'lucide-react';
import { Button, Toggle } from '../../ui/primitives';
import { AppLink } from '../../ui/app-link';
import { humanizeToken } from '../../ui/format';
import { useNotify } from '../../ui/overlays';
import {
  DangerAction,
  SettingsDangerZone,
  SettingsGroup,
  SettingsItem,
  SettingsStatus,
} from './anatomy';
import { KNOWLEDGE_DOCUMENTS_HREF } from '../knowledge/document-words';
import { plural } from '../home/home-format';
import { VaultLeaves } from '../knowledge/vault-leaves';
import WikiSettings, {
  type WikiSettingsSession,
} from '../knowledge/WikiSettings';
import { SearchModelMoved } from './SearchModelSetting';
import {
  DocumentModelSetting,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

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
 * Settings › Memory & documents (D1): only switches, the same page on a phone.
 * The memories and documents themselves, with adding, importing, reviewing and
 * how they link, are in Home › Knowledge, one row away.
 */
export default function MemorySettings({
  snapshot,
  settingsMutation,
  overnight,
  pending,
  documents,
  documentsMutation,
  models = [],
  wikiSession,
  wikiSnapshot,
  loadCatalog,
  maintenance,
  onMutation,
  refreshToken = 0,
}: {
  snapshot?: KnowledgeSettingsSnapshot;
  settingsMutation?: SettingsMutationIO | null;
  /** The Dream Cycle's switch and hours (Preferences' fields): memory's overnight job. */
  overnight?: ReactNode;
  /** While the saved settings load, or if they can't: their loading or error state, with Retry. */
  pending?: ReactNode;
  documents?: SettingsSnapshot['documents'];
  documentsMutation?: SettingsMutationIO | null;
  /** The chat models there are, for what reads documents. */
  models?: Parameters<typeof DocumentModelSetting>[0]['models'];
  wikiSession?: WikiSettingsSession;
  wikiSnapshot?: WikiSettingsSnapshot;
  /** The saved catalog, whose revision "Delete all" is reviewed against. */
  loadCatalog?: (signal?: AbortSignal) => Promise<EntitySummaryPage>;
  maintenance?: KnowledgeMaintenanceIO;
  onMutation?: () => void;
  refreshToken?: number;
}) {
  const notify = useNotify();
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
        notify(enabled ? 'Memory is on' : 'Memory is paused');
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
          more={[
            snapshot.availability === 'available'
              ? plural(snapshot.entities, 'memory', 'memories')
              : '',
            documents?.availability === 'available' &&
            documents.indexed_documents != null
              ? `${plural(documents.indexed_documents, 'document')} in search`
              : '',
          ].filter(Boolean)}
        >
          {!snapshot.memory_available
            ? 'Memory unavailable'
            : memoryOn
              ? 'Memory on'
              : 'Memory paused'}
        </SettingsStatus>
      )}
      {snapshot && (
        <SettingsGroup label="In Knowledge">
          <OpenRow
            icon={<Brain size={16} />}
            label="Your memories and documents"
            help="Browse, search, add, import, review and export them in Knowledge."
            to="/?tab=knowledge"
          />
        </SettingsGroup>
      )}
      {snapshot && (
        <SettingsGroup title="Memory">
          <SettingsItem
            label="Remember and recall"
            anchor="memory_enabled"
            help="Row-Bot remembers what it learns and recalls it when it helps. Off pauses it: nothing new is saved or recalled, and your memories are kept. What you say while it’s off is never read for memories later. Row-Bot always asks you before turning it back on, even on Hands-off."
            layout="inline"
            control={
              <Toggle
                label="Remember and recall"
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
        </SettingsGroup>
      )}
      {documents && documentsMutation && (
        <SettingsGroup
          title="Documents"
          anchor="documents"
          note="A model that isn't on this computer is sent the text of the documents it reads. Row-Bot says so and waits for you before it starts."
        >
          <DocumentModelSetting
            snapshot={documents}
            mutation={documentsMutation}
            models={models}
          />
          {/* It finds memories and documents, so it's set in Models (A1). */}
          <SearchModelMoved snapshot={documents} />
        </SettingsGroup>
      )}
      {snapshot && overnight}
      {wikiSession && (
        <WikiSettings compact session={wikiSession} snapshot={wikiSnapshot} />
      )}
      {error && <p role="alert">{error}</p>}
      {snapshot && (
        <SettingsDangerZone
          meta="Delete all memories, remove all documents"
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
          <DangerAction
            title="Remove all documents"
            description="Takes every document out of search, with the memories Row-Bot took from them. You review and confirm it in Knowledge › Documents."
          >
            <Link className="button danger" to={KNOWLEDGE_DOCUMENTS_HREF}>
              Open Documents
            </Link>
          </DangerAction>
        </SettingsDangerZone>
      )}
    </div>
  );
}

/** A row that opens another place, with a chevron at its end (audit #9): the whole row is the link. */
function OpenRow({
  icon,
  label,
  help,
  to,
}: {
  icon: ReactNode;
  label: string;
  help: string;
  to: string;
}) {
  const id = useId();
  return (
    <AppLink
      className="settings-divided settings-row-open"
      to={to}
      aria-labelledby={`${id}-label`}
      aria-describedby={`${id}-help`}
    >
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
    </AppLink>
  );
}
