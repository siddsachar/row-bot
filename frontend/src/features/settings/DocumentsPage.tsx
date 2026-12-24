import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { clientError } from '../../api/errors';
import type { SettingsSnapshot } from '../../api/types';
import { useClientState, useRuntime } from '../../runtime';
import { useNotify, useOptionalOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { plural } from '../home/home-format';
import {
  DocumentProcessingPanel,
  SETTINGS_PROCESSING_SCOPE,
} from '../knowledge/DocumentProcessingPanel';
import { DocumentQueuePanel } from '../knowledge/DocumentQueuePanel';
import UnfinishedRemovals, {
  type DocumentRemoved,
} from '../knowledge/DocumentRemovals';
import { DocumentUploadPanel } from '../knowledge/DocumentUploadPanel';
import { batchTitle } from '../knowledge/document-words';
import DocumentsCatalog from './DocumentsCatalog';
import { DangerAction, SettingsDangerZone, SettingsGroup } from './anatomy';
import { SearchModelMoved } from './SearchModelSetting';
import {
  DocumentModelSetting,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

const showYourDocuments = () =>
  document
    .querySelector('[data-setting-anchor="your-documents"]')
    ?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });

/** What a finished removal did, in a line. */
function removedWords({ label, outcome }: DocumentRemoved) {
  if (!outcome.removed)
    return `${label} had nothing to remove: it never reached search.`;
  const memories = outcome.derived_entities_removed;
  return memories
    ? `Removed ${label} and ${plural(memories, 'memory', 'memories')} from ${outcome.document_id === null ? 'them' : 'it'}.`
    : `Removed ${label}.`;
}

/** Settings › Documents: add files, see each one's state, and search settings. */
export default function DocumentsPage({
  snapshot,
  mutation,
  snapshotState,
  onChanged,
}: {
  snapshot: SettingsSnapshot['documents'] | undefined;
  mutation: SettingsMutationIO | null;
  /** Shown while the saved settings load, or why they couldn't. */
  snapshotState: ReactNode;
  /** The documents changed: read the saved settings (the searchable count) again. */
  onChanged: () => void;
}) {
  const {
    controller,
    documentRemovalsOwner,
    documentQueueOwner,
    documentUploadOwner,
    documentProcessingOwner,
  } = useRuntime();
  const state = useClientState('handshake', 'conversations');
  const notify = useNotify();
  const overlay = useOptionalOverlay();
  const session = state.handshake?.client_session_id ?? '';
  const removals = documentRemovalsOwner?.get();
  const queue = documentQueueOwner?.get();
  const uploads = documentUploadOwner?.get();
  const processing = documentProcessingOwner?.get();
  const models = state.handshake?.models ?? [];
  const [processingSelectionError, setProcessingSelectionError] = useState('');
  // Counts up when the documents changed, so the list reads itself again.
  const [changes, setChanges] = useState(0);
  const readAgain = () => {
    setChanges((value) => value + 1);
    onChanged();
  };
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  // With the wiki vault on, a removed document's copy in the vault stays there.
  const [vault, setVault] = useState(false);
  useEffect(() => {
    if (!session) return;
    const abort = new AbortController();
    void controller.wikiStatus(undefined, abort.signal).then(
      (status) => {
        if (!abort.signal.aborted) setVault(status.enabled);
      },
      // Not known: the dialog says what is always true.
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, session]);
  const vaultKeeps = vault ? ' Your wiki vault keeps its own copy.' : '';
  const queueMoved = useEffectEvent(readAgain);
  useEffect(() => {
    if (!queue) return;
    const read = () => queue.session.getSnapshot().batches;
    const states = () =>
      read()
        ?.items.map((item) => `${item.id}:${item.status}`)
        .join();
    let last = states();
    return queue.session.subscribe(() => {
      const batches = read();
      const next = states();
      if (!batches || next === last) return;
      processing?.settle(batches);
      if (last !== undefined) queueMoved();
      last = next;
    });
  }, [queue, processing]);
  const loadQueue = () => {
    if (queue && !queue.hasRetained())
      void queue.session.load().catch(() => undefined);
  };
  const remove = (id: string, label: string, listOnly: boolean) =>
    overlay?.open({
      kind: 'alert',
      title: `Remove ${label}?`,
      description: listOnly
        ? 'It never reached search, so it only leaves this list. Row-Bot keeps any copy it made.'
        : 'It leaves search, and the memories Row-Bot took from it are deleted. Row-Bot keeps a recovery copy.' +
          vaultKeeps,
      confirmLabel: 'Remove',
      onConfirm: () => void removals?.remove(id, label),
    });
  const [counting, setCounting] = useState(false);
  const [countProblem, setCountProblem] = useState('');
  // Say how many first, and remove only that many: if the documents changed
  // since, nothing is removed and the new number is asked about.
  const removeAll = async (changed = false) => {
    if (!removals || counting) return;
    // One that stopped waits above the documents, with its next step.
    if (removals.removingAll()) return showYourDocuments();
    setCounting(true);
    setCountProblem('');
    let count: number;
    try {
      count = await removals.count();
    } catch (error) {
      setCountProblem(clientError(error).message);
      return;
    } finally {
      setCounting(false);
    }
    if (!mounted.current) return;
    removals.dismiss('*');
    if (!count) {
      notify('There are no documents to remove.');
      return;
    }
    const label = count === 1 ? 'your only document' : `all ${count} documents`;
    overlay?.open({
      kind: 'alert',
      title: `Remove ${label}?`,
      description: `${changed ? 'Your documents changed, so nothing was removed yet. ' : ''}${count === 1 ? 'It leaves search, and the memories Row-Bot took from it are deleted. Row-Bot keeps a recovery copy.' : 'They leave search, and the memories Row-Bot took from them are deleted. Row-Bot keeps recovery copies.'}${vaultKeeps}`,
      confirmLabel: 'Remove all',
      onConfirm: () =>
        void removals.remove(null, label, count).then((again) => {
          if (again && mounted.current) void removeAll(true);
        }),
    });
  };
  // Settings processes on its own, never through whichever chat was open last.
  const processBatch = (
    batch: Parameters<typeof batchTitle>[0] & { revision: string },
  ) => {
    try {
      processing?.select(
        SETTINGS_PROCESSING_SCOPE,
        batch.id,
        batch.revision,
        batchTitle(batch),
      );
      setProcessingSelectionError('');
    } catch {
      setProcessingSelectionError(
        'Check processing before choosing another batch.',
      );
    }
  };
  // "Add and process" (F26): once the queue lists the new batch, open its
  // processing review. The queue is already being read again for the upload,
  // so wait for that read rather than starting a second one.
  const processWhenListed = (batchId: string) => {
    if (!queue) return;
    const listed = () =>
      queue.session
        .getSnapshot()
        .batches?.items.find((item) => item.id === batchId);
    let done = false;
    let again: number | undefined;
    let stop = () => {};
    const finish = () => {
      done = true;
      window.clearTimeout(again);
      stop();
    };
    const open = () => {
      if (done) return true;
      const batch = listed();
      if (!batch) return false;
      // A batch still staging gets a new revision when it settles, so its
      // review would be refused as "the documents list changed" (B421). The
      // queue doesn't poll a staging batch, so read it again until it settles.
      if (batch.status === 'staging') {
        again ??= window.setTimeout(() => {
          again = undefined;
          if (!done) void queue.session.load().catch(() => undefined);
        }, 1_000);
        return false;
      }
      finish();
      processBatch(batch);
      showYourDocuments();
      return true;
    };
    if (open()) return;
    stop = queue.session.subscribe(() => void open());
    void queue.session.load().catch(() => undefined);
    window.setTimeout(finish, 30_000);
  };
  const modelControl = snapshot && mutation && (
    <DocumentModelSetting
      snapshot={snapshot}
      mutation={mutation}
      models={models}
    />
  );
  return (
    <div className="stack settings-snapshot-page settings-documents-flow">
      <SettingsGroup title="Add documents" surface={false}>
        {uploads && (
          <DocumentUploadPanel
            owner={uploads}
            onStaged={loadQueue}
            // One list, one action (F26): the model that reads them sits beside "Add and process".
            modelControl={modelControl}
            onAddAndProcess={
              processing && queue ? processWhenListed : undefined
            }
            onView={showYourDocuments}
          />
        )}
      </SettingsGroup>
      <SettingsGroup title="Your documents" anchor="your-documents">
        {queue && (
          <DocumentQueuePanel
            owner={queue}
            onProcess={processing ? processBatch : undefined}
          />
        )}
        {processingSelectionError && (
          <p role="alert" className="settings-divided document-queue-note">
            {processingSelectionError}
          </p>
        )}
        {processing && (
          <DocumentProcessingPanel
            owner={processing}
            conversationTitle={(id) =>
              state.conversations
                .find((conversation) => conversation.id === id)
                ?.title.trim() || undefined
            }
            onAdmitted={loadQueue}
            model={snapshot?.processing_model ?? ''}
            modelControl={
              models.some((model) => model.available) && modelControl
            }
          />
        )}
        {removals && (
          <UnfinishedRemovals
            owner={removals}
            onRemoveAll={() => void removeAll()}
            onRemoved={(removed) => {
              notify(removedWords(removed));
              loadQueue();
              readAgain();
            }}
          />
        )}
        <DocumentsCatalog
          key={session}
          load={controller.savedDocuments}
          changes={changes}
          onRemove={(id, label, { listOnly }) => remove(id, label, listOnly)}
        />
      </SettingsGroup>
      {snapshot && mutation ? (
        // The search model serves memories too: it's set in Models (A1).
        <SearchModelMoved snapshot={snapshot} />
      ) : (
        snapshotState
      )}
      {removals && (
        <SettingsDangerZone meta="Remove all documents">
          <DangerAction
            title="Remove all documents"
            description="Takes every document out of search, with the memories Row-Bot took from them. Row-Bot keeps recovery copies."
          >
            <Button
              variant="danger"
              disabled={counting}
              onClick={() => void removeAll()}
            >
              Remove all documents
            </Button>
          </DangerAction>
          {countProblem && (
            <p role="alert" className="settings-divided document-queue-note">
              {countProblem}
            </p>
          )}
        </SettingsDangerZone>
      )}
    </div>
  );
}
