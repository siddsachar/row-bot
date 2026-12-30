import {
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import type {
  CommandReceipt,
  ConversationWorkspace,
  ArtifactSetupOptions,
  PanelDescriptor,
  ResourceChoice,
  ResourceChoicePage,
} from '../../api/types';
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { usePlace, type PlaceWords } from '../../api/place';
import { useClientState, useRuntime } from '../../runtime';
import { useDialogFooter } from '../../ui/dialog-footer';
import { useOverlay } from '../../ui/overlays';
import {
  Button,
  Disclosure,
  Field,
  Hint,
  Input,
  Segmented,
  Select,
  Skeleton,
  Toggle,
} from '../../ui/primitives';
import { Code2, FileText, Palette, X } from 'lucide-react';
import { ChatDocumentPicker } from '../knowledge/ChatDocuments';
import { useOnceBack } from './unanswered';
import {
  askSetup,
  letGo,
  setupSessions,
  setupsOut,
  type SetupDraft,
} from './setup-state';
import { APPROVAL_LABELS, approvalLevel } from './approval-levels';
import { FolderBrowser, cloneName, gitSignIn } from './FolderBrowser';

/** The repository's host, for the clone's confirmation ("github.com"). */
function cloneHost(url: string) {
  const ssh = /^git@([^:]+):/.exec(url.trim());
  if (ssh) return ssh[1];
  try {
    return new URL(url.trim()).hostname;
  } catch {
    return '';
  }
}

type ResourceType = 'artifact' | 'workspace' | 'document';

export type ResourceSetupEntry = {
  kind: 'artifact' | 'workspace';
  mode: 'create' | 'existing';
  resource?: ResourceChoice;
};
/** What New design, New code folder or a resource's own button set up. */
const entryChoice = (entry: ResourceSetupEntry): Partial<SetupDraft> => ({
  kind: entry.kind,
  mode: entry.mode,
  selected:
    entry.mode === 'existing' && entry.resource?.kind === entry.kind
      ? entry.resource
      : null,
});

const resourceTypes = (place: PlaceWords) =>
  [
    {
      value: 'artifact',
      label: 'Design',
      hint: 'A deck, document, page, mockup or storyboard',
      icon: <Palette size={20} aria-hidden />,
    },
    {
      value: 'workspace',
      label: 'Code folder',
      hint: `A folder or repository on ${place.name}`,
      icon: <Code2 size={20} aria-hidden />,
    },
    {
      value: 'document',
      label: 'Document',
      hint: 'Something in Knowledge to ask about',
      icon: <FileText size={20} aria-hidden />,
    },
  ] as const;

/** Type tiles: a radio group with roving focus, one tile per resource kind. */
function ResourceTypeTiles({
  value,
  documents,
  disabled,
  onChange,
}: {
  value: ResourceType;
  /** Documents belong to a chat, so without one they aren't offered. */
  documents: boolean;
  disabled: boolean;
  onChange: (value: ResourceType) => void;
}) {
  const place = usePlace();
  const types = resourceTypes(place).filter(
    (type) => documents || type.value !== 'document',
  );
  return (
    <div
      className="setup-type-tiles"
      role="radiogroup"
      aria-label="Resource type"
    >
      {types.map((type, index) => (
        <button
          key={type.value}
          type="button"
          role="radio"
          className="setup-type-tile"
          aria-checked={value === type.value}
          aria-label={type.label}
          aria-describedby={`setup-type-${type.value}`}
          tabIndex={value === type.value ? 0 : -1}
          disabled={disabled}
          onClick={() => onChange(type.value)}
          onKeyDown={(event) => {
            if (
              !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(
                event.key,
              )
            )
              return;
            event.preventDefault();
            const step = ['ArrowRight', 'ArrowDown'].includes(event.key)
              ? 1
              : types.length - 1;
            const next = types[(index + step) % types.length].value;
            onChange(next);
            (
              event.currentTarget.parentElement?.querySelector(
                `[aria-label="${types.find((item) => item.value === next)!.label}"]`,
              ) as HTMLElement | null
            )?.focus();
          }}
        >
          <span className="setup-type-icon">{type.icon}</span>
          <span className="setup-type-label">{type.label}</span>
          <small id={`setup-type-${type.value}`}>{type.hint}</small>
        </button>
      ))}
    </div>
  );
}

const artifactLabels = {
  deck: 'Deck',
  document: 'Document',
  landing: 'Landing page',
  app_mockup: 'App mockup',
  storyboard: 'Storyboard',
} as const;

/** The target is captured by the opener. Domain setup never reads panel focus. */
export default function ResourceSetup({
  conversationId,
  onPanel,
  initialEntry,
  startWithDocuments = false,
}: {
  conversationId: string | null;
  onPanel: (panel: PanelDescriptor, options?: { wide?: boolean }) => void;
  initialEntry?: ResourceSetupEntry;
  startWithDocuments?: boolean;
}) {
  const place = usePlace();
  const { controller, platform } = useRuntime();
  const seen = useClientState('handshake', 'lastHandshake', 'status');
  // What is written here stays its Row-Bot's while the line is down.
  const client = { status: seen.status, handshake: lastKnown(seen) };
  const overlay = useOverlay();
  const navigate = useNavigate();
  const location = useLocation();
  const presentationContext = useRef({
    route: location.key,
    instance: client.handshake?.instance_id,
    session: client.handshake?.client_session_id,
  });
  useLayoutEffect(() => {
    presentationContext.current = {
      route: location.key,
      instance: client.handshake?.instance_id,
      session: client.handshake?.client_session_id,
    };
  }, [
    location.key,
    client.handshake?.instance_id,
    client.handshake?.client_session_id,
  ]);
  const scope = setupSessions.scope(
    client.handshake?.instance_id ?? 'unavailable',
    conversationId,
  );
  const record = useSyncExternalStore(
    useCallback((notify) => setupSessions.subscribe(scope, notify), [scope]),
    useCallback(() => setupSessions.read(scope), [scope]),
  );
  const {
    kind,
    mode,
    artifactMode,
    workspaceMode,
    selected,
    template,
    canvas,
    name,
    brief,
    generate,
    receipt,
    generationId,
    generationReceipt,
  } = record;
  const [options, setOptions] = useState<ArtifactSetupOptions | null>(null);
  const artifactLabel = artifactLabels[artifactMode];
  const currentOptions = options?.mode === artifactMode ? options : null;
  const [library, setLibrary] = useState<ResourceChoicePage | null>(null);
  // The folder picked on this computer (a grant), or chosen in Row-Bot's
  // workspace folder from a device with no picker (its path there, F19).
  const [folder, setFolder] = useState<{
    grant?: string;
    root?: string;
    name: string;
    label?: string;
  } | null>(null);
  const [browsing, setBrowsing] = useState(false);
  // A clone under Ask waits for the person to confirm the download.
  const [confirmClone, setConfirmClone] = useState(false);
  const [repoUrl, setRepoUrl] = useState('');
  // Document is picked and done in one step: nothing of it is a setup draft.
  const [documents, setDocuments] = useState(startWithDocuments);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [review, setReview] = useState<ConversationWorkspace | null>(null);
  // The saved code folder just removed from the list, for Undo.
  const [removed, setRemoved] = useState<{
    resource_id: string;
    name: string;
    revision: string;
  } | null>(null);
  const unknown =
    record.commandId &&
    (!receipt || !confirmed || receipt.status === 'admitting')
      ? record.commandId
      : null;
  const alive = useRef(true);
  const operation = useRef(false);
  const queryNumber = useRef(0);
  const continuation = useRef<AbortController | null>(null);
  const appliedEntry = useRef(false);
  const checkedEntry = useRef(false);
  function update(patch: Partial<SetupDraft>): boolean {
    try {
      setupSessions.update(scope, patch);
      return true;
    } catch {
      setError(
        'Setup recovery could not be saved in this tab. Allow session storage before submitting.',
      );
      return false;
    }
  }
  const setKind = (kind: SetupDraft['kind']) => update({ kind });
  const setMode = (mode: SetupDraft['mode']) => update({ mode });
  const setSelected = (selected: ResourceChoice | null) => update({ selected });
  const setCanvas = (canvas: string) => update({ canvas });
  const setName = (name: string) => update({ name });
  const setBrief = (brief: string) => update({ brief });
  const setGenerate = (generate: boolean) => update({ generate });
  useEffect(() => {
    if (!initialEntry || appliedEntry.current) return;
    appliedEntry.current = true;
    // One that is done holds nothing back: its chat has it (U22).
    try {
      if (setupSessions.read(scope).receipt?.status === 'completed')
        setupSessions.reset(scope);
    } catch {
      // Its first draft may still be starting: said below.
    }
    const current = setupSessions.read(scope);
    if (current.commandId || current.generationId) {
      setError(
        "Check the earlier setup before starting another. Your new choice hasn't replaced it.",
      );
      return;
    }
    try {
      setupSessions.update(scope, entryChoice(initialEntry));
    } catch {
      setError(
        'Setup recovery could not be saved in this tab. Allow session storage before submitting.',
      );
    }
  }, [initialEntry, scope]);
  /** The earlier setup never reached Row-Bot: nothing is in the way of what was pressed now. */
  const neverArrived = useEffectEvent(() => {
    setConfirmed(true);
    setError('');
    if (initialEntry) update(entryChoice(initialEntry));
  });
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  // Only the desktop app picks a folder on this computer; a browser says so
  // before any pick (null while unknown keeps every choice open).
  const [desktopFolders, setDesktopFolders] = useState<boolean | null>(null);
  useEffect(() => {
    let current = true;
    Promise.resolve()
      .then(() => platform.discover())
      .then((result) => {
        if (current)
          setDesktopFolders(
            result.status === 'ok' && result.value.kind === 'pywebview',
          );
      })
      .catch(() => {
        if (current) setDesktopFolders(null);
      });
    return () => {
      current = false;
    };
  }, [platform]);
  // No picker for this computer here (a browser, a phone, another computer):
  // folders are chosen inside Row-Bot's workspace folder instead (F19).
  const foldersNeedDesktop = desktopFolders === false;
  useEffect(() => {
    setFolder(null);
    setBrowsing(false);
    setConfirmClone(false);
    setReview(null);
    setConfirmed(false);
  }, [client.handshake?.client_session_id, scope]);
  useEffect(() => {
    const abort = new AbortController();
    const current = setupSessions.read(scope);
    setConfirmed(!current.commandId);
    if (current.commandId) {
      void controller
        .receipt(current.commandId, abort.signal)
        .then((result) => {
          if (abort.signal.aborted) return;
          setupSessions.confirm(scope, current.commandId!, result);
          setConfirmed(true);
        })
        .catch((cause) => {
          if (abort.signal.aborted) return;
          if (letGo(scope, current.commandId!, cause)) neverArrived();
          else
            setError(
              "The earlier setup didn't finish. Check it before trying again.",
            );
        });
    }
    if (current.generationId) {
      void controller
        .receipt(current.generationId, abort.signal)
        .then((result) => {
          if (!abort.signal.aborted)
            setupSessions.confirm(scope, current.generationId!, result, true);
        })
        .catch((cause) => {
          if (
            !abort.signal.aborted &&
            !letGo(scope, current.generationId!, cause, true)
          )
            setError(
              "Row-Bot couldn't confirm the first draft started. Check it.",
            );
        });
    }
    return () => abort.abort();
  }, [controller, scope, client.handshake?.client_session_id]);
  useEffect(() => {
    const abort = new AbortController();
    const ticket = ++queryNumber.current;
    const load = async () => {
      try {
        if (kind === 'artifact' && mode === 'create') {
          const result =
            artifactMode === 'deck'
              ? await controller.deckSetup(abort.signal)
              : await controller.artifactSetup(artifactMode, abort.signal);
          if (!abort.signal.aborted && ticket === queryNumber.current) {
            if (result.mode !== artifactMode)
              throw new Error(
                'The design defaults do not match the selected type.',
              );
            setOptions(result);
            const saved = setupSessions.read(scope);
            if (
              !saved.commandId &&
              !saved.generationId &&
              saved.artifactMode === artifactMode
            ) {
              setupSessions.update(scope, {
                template: result.templates.some(
                  (item) => item.id === saved.template,
                )
                  ? saved.template
                  : result.default_template,
                canvas: result.canvases.some((item) => item.id === saved.canvas)
                  ? saved.canvas
                  : result.default_canvas,
              });
            }
          }
        } else if (mode === 'existing') {
          const result = await controller.library(
            kind,
            undefined,
            abort.signal,
          );
          if (!abort.signal.aborted && ticket === queryNumber.current) {
            setLibrary(result);
            const entry = initialEntry?.resource;
            if (entry && !checkedEntry.current && kind === entry.kind) {
              checkedEntry.current = true;
              const fresh = result.items.find(
                (item) => item.resource_id === entry.resource_id,
              );
              const saved = setupSessions.read(scope);
              if (
                !saved.commandId &&
                !saved.generationId &&
                saved.selected?.resource_id === entry.resource_id
              ) {
                if (
                  !fresh ||
                  !fresh.available ||
                  fresh.revision !== entry.revision
                ) {
                  setupSessions.update(scope, { selected: null });
                  setError(
                    'This saved resource changed or is unavailable. Choose its current entry before opening it.',
                  );
                } else {
                  setupSessions.update(scope, { selected: fresh });
                }
              }
            }
          }
        }
      } catch (cause) {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      }
    };
    void load();
    return () => {
      abort.abort();
      continuation.current?.abort();
      continuation.current = null;
    };
  }, [controller, kind, mode, artifactMode, initialEntry, scope]);
  async function moreResources() {
    if (!library?.next_cursor || mode !== 'existing') return;
    continuation.current?.abort();
    const abort = new AbortController();
    continuation.current = abort;
    const ticket = queryNumber.current;
    const current = () =>
      alive.current &&
      !abort.signal.aborted &&
      ticket === queryNumber.current &&
      continuation.current === abort;
    try {
      const result = await controller.library(
        kind,
        library.next_cursor,
        abort.signal,
      );
      if (current()) setLibrary(result);
    } catch (cause) {
      if (current()) setError(clientError(cause).message);
    } finally {
      if (continuation.current === abort) continuation.current = null;
    }
  }
  // Remove a saved code folder from this list (files stay on disk) or put
  // it back. Only the list entry changes on the server.
  async function listSaved(
    item: { resource_id: string; name: string; revision: string },
    restore: boolean,
  ) {
    if (operation.current || kind !== 'workspace') return;
    operation.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await controller.intent(
        null,
        'resource.forget',
        {
          kind: 'workspace',
          resource_id: item.resource_id,
          expected_resource_revision: item.revision,
          ...(restore ? { restore: true } : {}),
        },
        '0',
        crypto.randomUUID(),
      );
      if (!alive.current) return;
      if (restore) setRemoved(null);
      else {
        if (
          setupSessions.read(scope).selected?.resource_id === item.resource_id
        )
          setSelected(null);
        setRemoved({
          resource_id: item.resource_id,
          name: item.name,
          revision: result.resource_revision ?? item.revision,
        });
      }
      continuation.current?.abort();
      const ticket = ++queryNumber.current;
      const page = await controller.library('workspace');
      if (alive.current && ticket === queryNumber.current) setLibrary(page);
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    } finally {
      operation.current = false;
      if (alive.current) setBusy(false);
    }
  }
  function openConversation(target: string) {
    if (controller.getSnapshot().selectedConversationId !== target)
      void controller.selectConversation(target);
    navigate(`/conversations/${target}`);
  }
  function capturePresentation() {
    return {
      ...presentationContext.current,
      selection: controller.getSnapshot().selectedConversationId,
      version: controller.getSelectionVersion(),
    };
  }
  async function pickFolder() {
    setConfirmClone(false);
    if (foldersNeedDesktop) {
      setFolder(null);
      setBrowsing(true);
      return;
    }
    const initiating = capturePresentation();
    setFolder(null);
    try {
      const result = await platform.selectFolder(undefined, {
        intentId: crypto.randomUUID(),
        intent: 'resource_setup',
        conversationId,
        destination: `${kind}:${workspaceMode}`,
      });
      if (
        !alive.current ||
        initiating.session !== presentationContext.current.session ||
        initiating.instance !== presentationContext.current.instance ||
        initiating.route !== presentationContext.current.route ||
        initiating.version !== controller.getSelectionVersion()
      )
        return;
      if (
        result.status === 'ok' &&
        'reference' in result.value &&
        result.value.kind === 'folder'
      )
        setFolder({
          grant: result.value.reference,
          name: 'Authorized folder',
        });
      else if (result.status === 'unavailable' || result.status === 'ok')
        // The desktop window says it is reconnecting, never "requires the
        // desktop window" inside it (B231).
        setError(
          result.status === 'unavailable' &&
            result.reason === 'native_reconnecting'
            ? 'Desktop features are reconnecting. Try again in a moment.'
            : 'Folder selection requires the local desktop window.',
        );
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    }
  }
  /** Done, and shown: the window closes and the next one starts fresh (U22). */
  function finish() {
    overlay.close();
    try {
      setupSessions.reset(scope);
    } catch {
      // Not settled after all: opened again, it still says how it went.
    }
  }
  /** Opens what was set up; true when the person sees it now. */
  function present(
    result: CommandReceipt,
    initiating: ReturnType<typeof capturePresentation>,
  ): boolean {
    if (
      result.status !== 'completed' ||
      !result.conversation_id ||
      !result.binding_id
    )
      return false;
    const focused = controller.getSnapshot().selectedConversationId;
    if (
      !alive.current ||
      focused !== initiating.selection ||
      controller.getSelectionVersion() !== initiating.version ||
      presentationContext.current.route !== initiating.route ||
      presentationContext.current.instance !== initiating.instance ||
      presentationContext.current.session !== initiating.session ||
      (conversationId !== null && focused !== conversationId)
    ) {
      overlay.notify(
        'Resource setup completed. Open its conversation when ready.',
      );
      return false;
    }
    if (!conversationId) openConversation(result.conversation_id);
    // A design that was just made opens wide (U36).
    const made =
      result.setup_intent === 'create' && result.resource_kind === 'artifact';
    onPanel(
      {
        panel_kind:
          result.resource_kind === 'artifact'
            ? 'artifact.preview'
            : 'workspace.inspector',
        resource_kind: result.resource_kind!,
        resource_ref: `${result.conversation_id}:${result.binding_id}`,
        resource_revision: result.resource_revision ?? '',
        title: (
          name ||
          selected?.name ||
          folder?.name ||
          (kind === 'artifact' ? artifactLabel : 'Coding workspace')
        ).slice(0, 160),
      },
      made ? { wide: true } : undefined,
    );
    return true;
  }
  async function reviewGeneration() {
    if (!receipt?.conversation_id || !confirmed || operation.current) return;
    setBusy(true);
    let ready: ConversationWorkspace | null = null;
    try {
      const value = await controller.workspaceFor(receipt.conversation_id);
      if (alive.current && value.conversation_id === receipt.conversation_id) {
        setReview(value);
        ready = value;
      }
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      if (alive.current) setBusy(false);
    }
    if (ready) await firstDraft(ready);
  }
  /** Starts the first draft; true when the turn was accepted. */
  async function firstDraft(
    selectedReview: ConversationWorkspace | null = review,
    // Right after creation the new receipt is not in this render yet.
    created?: CommandReceipt,
  ): Promise<boolean> {
    const current = setupSessions.read(scope);
    const target = created ?? receipt;
    if (
      operation.current ||
      current.generationId ||
      !selectedReview ||
      !target?.conversation_id ||
      (!created && !confirmed) ||
      !brief.trim()
    )
      return false;
    const resource = selectedReview.resources.find(
      (item) => item.binding.binding_id === target.binding_id,
    );
    if (
      !resource ||
      !resource.available ||
      !selectedReview.controls.model_selection ||
      !selectedReview.actions.some(
        (action) => action.action === 'generate' && action.ready,
      )
    )
      return false;
    operation.current = true;
    setBusy(true);
    setError('');
    // Pressed again after it was lost on its way: the same first draft, never a second one.
    const { commandId: identity, submissionId } = askSetup(
      scope,
      JSON.stringify([target.conversation_id, brief, selectedReview.revision]),
      true,
    );
    try {
      setupSessions.reserve(scope, identity, true);
      setupsOut.add(identity);
      const result = await controller.intent(
        target.conversation_id,
        'conversation.submit',
        {
          submission_id: submissionId,
          text: brief,
          attachment_refs: [],
          model_selection: selectedReview.controls.model_selection,
          write_targets: [
            {
              kind: 'artifact',
              binding_id: resource.binding.binding_id,
              resource_id: resource.binding.resource_id,
              binding_revision: resource.binding.revision,
              resource_revision: resource.resource_revision,
            },
          ],
        },
        selectedReview.revision,
        identity,
      );
      setupSessions.confirm(scope, identity, result, true);
      return result.status !== 'rejected';
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
      return false;
    } finally {
      setupsOut.delete(identity);
      operation.current = false;
      if (alive.current) setBusy(false);
    }
  }
  async function perform(
    action: 'default' | 'repair' | 'new_conversation' = 'default',
    downloadConfirmed = false,
  ) {
    if (operation.current || setupSessions.read(scope).commandId) return;
    const cloning =
      mode === 'create' &&
      kind === 'workspace' &&
      workspaceMode === 'clone_repository';
    if (
      action === 'new_conversation' &&
      (conversationId ||
        kind !== 'workspace' ||
        mode !== 'existing' ||
        !selected?.available)
    )
      return;
    operation.current = true;
    setBusy(true);
    setError('');
    let commandId = '';
    const initiating = capturePresentation();
    let draftNow: CommandReceipt | null = null;
    try {
      const current = conversationId
        ? await controller.workspaceFor(conversationId)
        : null;
      // A clone downloads from the internet: under Ask the person confirms it
      // first, and without a conversation too (the level a new one starts at
      // isn't known here); Block is refused by the server.
      const level = approvalLevel(
        current?.controls?.approval_mode ?? 'approve',
      );
      if (
        cloning &&
        !downloadConfirmed &&
        level !== 'auto' &&
        level !== 'full'
      ) {
        if (alive.current) setConfirmClone(true);
        return;
      }
      const chosen =
        folder?.root !== undefined
          ? { root_folder: folder.root }
          : { folder_grant: folder?.grant };
      const payload =
        mode === 'create'
          ? {
              kind,
              intent: 'create',
              ...(kind === 'artifact'
                ? {
                    [artifactMode === 'deck' ? 'deck' : 'artifact']: {
                      ...(artifactMode === 'deck'
                        ? {}
                        : { mode: artifactMode }),
                      template_id: template,
                      aspect_ratio: canvas,
                      name,
                      brief,
                    },
                  }
                : {
                    ...(workspaceMode === 'draft_folder'
                      ? {
                          draft_workspace: true,
                          // Row-Bot names the folder from this, else
                          // "Code folder".
                          ...(name.trim() ? { draft_name: name.trim() } : {}),
                        }
                      : chosen),
                    ...(workspaceMode === 'empty_folder'
                      ? { empty_workspace: { folder_name: name.trim() } }
                      : workspaceMode === 'clone_repository'
                        ? {
                            clone_workspace: { repo_url: repoUrl.trim() },
                            confirm_network: true,
                          }
                        : {}),
                  }),
            }
          : {
              kind,
              intent:
                action !== 'default' ? action : conversationId ? 'add' : 'open',
              resource_id: selected?.resource_id,
              expected_resource_revision: selected?.revision,
              ...(action === 'repair' && selected?.origin_conversation_id
                ? { expected_origin_id: selected.origin_conversation_id }
                : {}),
            };
      setConfirmClone(false);
      commandId = askSetup(
        scope,
        JSON.stringify([conversationId, payload, current?.revision ?? '0']),
      ).commandId;
      setupSessions.reserve(scope, commandId);
      setupsOut.add(commandId);
      const result = await controller.intent(
        conversationId,
        'resource.setup',
        payload,
        current?.revision ?? '0',
        commandId,
      );
      setupSessions.confirm(scope, commandId, result);
      if (alive.current) {
        setConfirmed(true);
        if (result.status === 'partial')
          setError(
            'The resource was retained, but setup is incomplete. Review the confirmed stages before continuing.',
          );
      }
      const shown = present(result, initiating);
      draftNow =
        mode === 'create' &&
        kind === 'artifact' &&
        generate &&
        !!brief.trim() &&
        result.status === 'completed' &&
        !!result.conversation_id
          ? result
          : null;
      if (shown && !draftNow) finish();
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    } finally {
      setupsOut.delete(commandId);
      operation.current = false;
      if (alive.current) setBusy(false);
    }
    // Create and draft in one step (U35): the brief goes to the chosen model
    // at once and the dialog closes, so the panel shows the draft being
    // written. Without a ready model the dialog stays with the reason.
    if (draftNow?.conversation_id && alive.current) {
      try {
        const ready = await controller.workspaceFor(draftNow.conversation_id);
        if (alive.current) setReview(ready);
        if (await firstDraft(ready, draftNow)) finish();
      } catch (cause) {
        if (alive.current) setError(clientError(cause).message);
      }
    }
  }
  async function continueSetup() {
    if (!receipt?.resource_id || !confirmed || operation.current) return;
    if (receipt.folder_reselection_required && !folder) return;
    operation.current = true;
    setBusy(true);
    setError('');
    const identity = crypto.randomUUID();
    const initiating = capturePresentation();
    try {
      const current = receipt.conversation_id
        ? await controller.workspaceFor(receipt.conversation_id)
        : null;
      const previous = await controller.receipt(record.commandId!);
      if (previous.status !== 'partial' && previous.status !== 'admitting') {
        setupSessions.confirm(scope, record.commandId!, previous);
        return;
      }
      setupSessions.update(scope, { commandId: identity });
      setConfirmed(false);
      const result = await controller.intent(
        previous.conversation_id ?? null,
        'resource.continue',
        {
          setup_command_id: previous.command_id,
          ...(previous.resource_revision
            ? { expected_resource_revision: previous.resource_revision }
            : {}),
          ...(previous.folder_reselection_required
            ? folder?.root !== undefined
              ? { root_folder: folder.root }
              : { folder_grant: folder?.grant }
            : {}),
          ...(previous.setup_intent === 'repair' &&
          selected?.origin_conversation_id
            ? { expected_origin_id: selected.origin_conversation_id }
            : {}),
        },
        current?.revision ?? '0',
        identity,
      );
      setupSessions.confirm(scope, identity, result);
      if (alive.current) {
        setConfirmed(true);
        if (result.status !== 'completed')
          setError(
            'Setup is still incomplete. Review the current resource and confirmed stages.',
          );
      }
      if (present(result, initiating)) finish();
    } catch (cause) {
      if (alive.current) setError(clientError(cause).message);
    } finally {
      operation.current = false;
      if (alive.current) setBusy(false);
    }
  }
  async function recover(generation = false) {
    const value = setupSessions.read(scope),
      identity = generation ? value.generationId : value.commandId;
    if (!identity) return;
    setBusy(true);
    try {
      const result = await controller.receipt(identity);
      setupSessions.confirm(scope, identity, result, generation);
      if (alive.current) {
        // The outcome above says how it went.
        if (!generation) setConfirmed(true);
        setError('');
      }
    } catch (cause) {
      const free = letGo(scope, identity, cause, generation);
      if (alive.current) {
        if (free && !generation) setConfirmed(true);
        setError(
          free
            ? 'The connection was lost before this reached Row-Bot, so nothing was made. What you chose is kept: try again.'
            : clientError(cause).message,
        );
      }
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  // Lost with the connection: once Row-Bot is back, how it went is found out without a press.
  useOnceBack(
    client.status === 'ready',
    unknown ?? (generationId && !generationReceipt ? generationId : ''),
    () => {
      if (!operation.current && !busy) void recover(!unknown);
    },
  );
  function reset() {
    try {
      setupSessions.reset(scope);
      setConfirmed(true);
      setReview(null);
      setFolder(null);
      setBrowsing(false);
      setConfirmClone(false);
      setError('');
    } catch {
      setError(
        'Check the earlier setup and first draft before starting another.',
      );
    }
  }
  // A clone waiting for its confirmation: Cancel and Clone take the dialog
  // footer's place, so Clone is always in view (also on a phone).
  const confirmingClone =
    confirmClone &&
    mode === 'create' &&
    kind === 'workspace' &&
    workspaceMode === 'clone_repository';
  const cloneActions = confirmingClone ? (
    <>
      <Button disabled={busy} onClick={() => setConfirmClone(false)}>
        Cancel
      </Button>
      <Button
        variant="primary"
        disabled={busy}
        onClick={() => void perform('default', true)}
      >
        Clone
      </Button>
    </>
  ) : null;
  const cloneFooter = useDialogFooter(confirmingClone);
  // What went wrong is said at the foot, which can be below what is in view.
  const errorRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [error]);
  const confirmRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (confirmingClone)
      confirmRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [confirmingClone]);
  // Row-Bot's workspace folder, folder by folder, where no picker can choose.
  const folderBrowser = (purpose: 'folder' | 'parent') => (
    <FolderBrowser
      purpose={purpose}
      title={purpose === 'parent' ? 'Choose where' : 'Choose a folder'}
      busy={busy}
      dock
      onCancel={() => setBrowsing(false)}
      onUse={(choice) => {
        setFolder({
          root: choice.path,
          name: choice.name,
          label: choice.label,
        });
        setBrowsing(false);
      }}
    />
  );
  return (
    <div className="stack resource-setup">
      {receipt ? (
        <section className="stack" aria-label="Setup outcome">
          <p>
            {!confirmed
              ? 'Checking saved setup outcome…'
              : receipt.status === 'completed'
                ? receipt.resource_kind === 'artifact'
                  ? 'Design ready'
                  : receipt.resource_kind === 'workspace'
                    ? 'Code folder ready'
                    : 'Ready'
                : 'Setup partially completed'}
          </p>
          {/* The saved stages and id help finish a partial setup; a ready one needs neither. */}
          {receipt.status !== 'completed' && (
            <>
              <ul>
                {receipt.confirmed_stages?.map((stage) => (
                  <li key={stage}>{stage}</li>
                ))}
              </ul>
              <small>Resource {receipt.resource_id}</small>
            </>
          )}
          {receipt.status === 'partial' &&
            receipt.folder_reselection_required && (
              <div className="stack">
                <p>
                  {receipt.code === 'workspace_clone_unconfirmed'
                    ? 'The clone may be incomplete. Select the same parent folder to inspect the saved stage. Row-Bot will not repeat an uncertain clone.'
                    : 'The folder was created. Select the same parent folder to verify it and continue registration.'}
                </p>
                {browsing ? (
                  folderBrowser('parent')
                ) : (
                  <Button
                    disabled={busy || !confirmed}
                    onClick={() => void pickFolder()}
                  >
                    Choose parent folder again
                  </Button>
                )}
                {folder && (
                  <p>Selected parent: {folder.label ?? folder.name}</p>
                )}
              </div>
            )}
          {receipt.status === 'partial' && !receipt.resource_id && (
            <p>
              Folder creation could not be confirmed. Check the chosen parent
              folder before opening an existing folder or choosing another name.
              This request will not create another folder automatically.
            </p>
          )}
          {receipt.status === 'partial' && receipt.resource_id && (
            <Button
              disabled={
                busy ||
                !confirmed ||
                (receipt.folder_reselection_required && !folder)
              }
              onClick={() => void continueSetup()}
            >
              {receipt.code === 'workspace_clone_unconfirmed'
                ? 'Check clone status'
                : 'Continue setup'}
            </Button>
          )}
          {receipt.conversation_id && (
            <Button
              disabled={!confirmed}
              onClick={() => {
                openConversation(receipt.conversation_id!);
                overlay.close();
              }}
            >
              Open conversation
            </Button>
          )}
          {confirmed && receipt.status === 'rejected' && (
            <Button
              onClick={() => {
                update({ commandId: null, receipt: null });
                setConfirmed(true);
              }}
            >
              Edit setup inputs
            </Button>
          )}
          {confirmed &&
            receipt.status === 'completed' &&
            generate &&
            brief.trim() &&
            receipt.resource_kind === 'artifact' && (
              <section className="stack" aria-label="First draft generation">
                <p>
                  The design is saved. Generate the first draft using the
                  current model and profile settings.
                </p>
                {!generationId && (
                  <Button
                    disabled={busy}
                    onClick={() => void reviewGeneration()}
                  >
                    Generate first draft
                  </Button>
                )}
                {review && !generationId && (
                  <>
                    <p>
                      Model:{' '}
                      {review.controls.model_selection?.model_ref ??
                        'Not configured'}
                    </p>
                    <p>
                      Profile:{' '}
                      {review.profiles.find(
                        (profile) => profile.id === review.controls.profile_id,
                      )?.label ??
                        (review.controls.profile_id || 'Default profile')}{' '}
                      · Runtime: {review.controls.runtime_mode} · Approvals:{' '}
                      {
                        APPROVAL_LABELS[
                          approvalLevel(review.controls.approval_mode)
                        ]
                      }
                    </p>
                    <p>
                      Target:{' '}
                      {review.resources.find(
                        (resource) =>
                          resource.binding.binding_id === receipt.binding_id,
                      )?.title ?? 'Unavailable'}{' '}
                      · Binding {receipt.binding_id}
                    </p>
                    <Button
                      onClick={() => {
                        navigate('/settings');
                        overlay.close();
                      }}
                    >
                      Open settings
                    </Button>
                  </>
                )}
                {generationId && (
                  <>
                    <p>
                      {generationReceipt
                        ? `Generation request ${generationReceipt.status}.`
                        : "Row-Bot hasn't confirmed the generation yet."}
                    </p>
                    <Button disabled={busy} onClick={() => void recover(true)}>
                      Check generation
                    </Button>
                    {generationReceipt?.status === 'rejected' && (
                      <Button
                        onClick={() => {
                          update({
                            generationId: null,
                            generationReceipt: null,
                          });
                          setReview(null);
                        }}
                      >
                        Try generation again
                      </Button>
                    )}
                  </>
                )}
              </section>
            )}
          {confirmed &&
            receipt.status === 'completed' &&
            (!generationId ||
              (generationReceipt &&
                ['accepted', 'completed', 'rejected'].includes(
                  generationReceipt.status,
                ))) && (
              <Button disabled={busy} onClick={reset}>
                Create another
              </Button>
            )}
        </section>
      ) : record.commandId ? (
        <p role="status">Row-Bot hasn't confirmed this setup yet.</p>
      ) : (
        <>
          <ResourceTypeTiles
            value={documents ? 'document' : kind}
            documents={Boolean(conversationId)}
            disabled={busy}
            onChange={(next) => {
              setDocuments(next === 'document');
              if (next === 'document' || next === kind) return;
              setKind(next);
              setSelected(null);
              setLibrary(null);
            }}
          />
          {documents && conversationId ? (
            <ChatDocumentPicker conversation={conversationId} />
          ) : (
            <>
              <Segmented
                size="sm"
                className="setup-mode"
                label="Choose resource"
                value={mode}
                onChange={(next) => {
                  if (next === mode) return;
                  setMode(next);
                  setSelected(null);
                }}
                options={[
                  { value: 'create', label: 'Create new', disabled: busy },
                  { value: 'existing', label: 'Open saved', disabled: busy },
                ]}
              />
              {mode === 'existing' ? (
                <div
                  className="stack"
                  role="group"
                  aria-label="Saved resources"
                >
                  {kind === 'workspace' && removed && (
                    <p role="status" className="setup-removed">
                      Removed {removed.name} from the list
                      <span aria-hidden> · </span>
                      <Button
                        variant="ghost"
                        disabled={busy}
                        onClick={() => void listSaved(removed, true)}
                      >
                        Undo
                      </Button>
                    </p>
                  )}
                  {library ? (
                    <>
                      {library.items.map((item) => (
                        <div
                          key={item.resource_id}
                          className="setup-saved-item"
                        >
                          <Button
                            className="setup-saved-choice"
                            disabled={!item.available || busy}
                            aria-pressed={
                              selected?.resource_id === item.resource_id
                            }
                            onClick={() => setSelected(item)}
                          >
                            <span
                              style={{ minWidth: 0, overflowWrap: 'anywhere' }}
                            >
                              {item.name}
                              <small style={{ display: 'block' }}>
                                Resource ID: {item.resource_id}
                              </small>
                            </span>
                            {item.origin_status === 'repair_required'
                              ? ' · Original conversation missing'
                              : ''}
                            {!item.available
                              ? ' · Unavailable in this client'
                              : ''}
                          </Button>
                          {kind === 'workspace' && (
                            <Hint label="Remove from list — files stay on disk">
                              <Button
                                iconOnly
                                variant="ghost"
                                className="icon-action icon-action-sm"
                                aria-label={`Remove ${item.name} from this list`}
                                disabled={busy}
                                onClick={() => void listSaved(item, false)}
                              >
                                <X size={14} aria-hidden />
                              </Button>
                            </Hint>
                          )}
                        </div>
                      ))}
                      {library.next_cursor && (
                        <Button onClick={() => void moreResources()}>
                          More saved resources
                        </Button>
                      )}
                    </>
                  ) : (
                    <Skeleton label="Loading saved resources" />
                  )}
                </div>
              ) : kind === 'artifact' ? (
                <>
                  <Field label="Design type">
                    <Select
                      disabled={busy}
                      value={artifactMode}
                      onChange={(event) => {
                        if (event.target.value === artifactMode) return;
                        update({
                          artifactMode: event.target
                            .value as SetupDraft['artifactMode'],
                          template: '',
                          canvas: '',
                        });
                        setOptions(null);
                        setError('');
                      }}
                    >
                      {Object.entries(artifactLabels).map(([id, label]) => (
                        <option key={id} value={id}>
                          {label}
                        </option>
                      ))}
                    </Select>
                  </Field>
                  {currentOptions && (
                    // Templates are a first choice, not an advanced one.
                    <Field label="Template">
                      <Select
                        disabled={busy}
                        value={template}
                        onChange={(e) => {
                          // A template brings its own canvas (a desktop
                          // dashboard, a square post); Advanced can change it.
                          const own = currentOptions.templates.find(
                            (item) => item.id === e.target.value,
                          )?.canvas;
                          update({
                            template: e.target.value,
                            ...(own ? { canvas: own } : {}),
                          });
                        }}
                      >
                        {currentOptions.templates.map((t) => (
                          <option key={t.id} value={t.id}>
                            {t.label}
                          </option>
                        ))}
                      </Select>
                    </Field>
                  )}
                  <Field label="Name (optional)">
                    <Input
                      disabled={busy}
                      value={name}
                      maxLength={120}
                      onChange={(e) => setName(e.target.value)}
                      placeholder={
                        currentOptions?.default_name ??
                        `Untitled ${artifactLabel}`
                      }
                    />
                  </Field>
                  <Field label="Brief (optional)">
                    <textarea
                      className="input"
                      disabled={busy}
                      value={brief}
                      maxLength={16000}
                      onChange={(e) => setBrief(e.target.value)}
                    />
                  </Field>
                  <label className="checkbox-row">
                    <Toggle
                      label="Draft it now"
                      checked={generate && !!brief.trim()}
                      disabled={busy || !brief.trim()}
                      onChange={(e) => setGenerate(e.target.checked)}
                    />
                    Draft it now: Row-Bot writes the first draft from the brief
                    with your chosen model, and you watch it in the panel
                  </label>
                  {currentOptions ? (
                    <Disclosure className="setup-options" summary="Advanced">
                      <div className="setup-grid">
                        <Field label="Canvas">
                          <Select
                            disabled={busy}
                            value={canvas}
                            onChange={(e) => setCanvas(e.target.value)}
                          >
                            {currentOptions.canvases.map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.label}
                              </option>
                            ))}
                          </Select>
                        </Field>
                      </div>
                      <p className="muted">{currentOptions.default_brand}</p>
                    </Disclosure>
                  ) : (
                    <Skeleton label={`Loading ${artifactLabel} defaults`} />
                  )}
                </>
              ) : (
                <div className="stack">
                  <Field label="Folder setup">
                    <Select
                      value={workspaceMode}
                      disabled={busy}
                      onChange={(event) => {
                        update({
                          workspaceMode: event.target
                            .value as SetupDraft['workspaceMode'],
                        });
                        setFolder(null);
                        setBrowsing(false);
                        setConfirmClone(false);
                      }}
                    >
                      <option value="draft_folder">
                        New draft in the configured workspace
                      </option>
                      <option value="existing_folder">
                        Register an existing folder
                      </option>
                      <option value="empty_folder">
                        Create a new empty folder
                      </option>
                      <option value="clone_repository">
                        Clone a repository
                      </option>
                    </Select>
                  </Field>
                  {workspaceMode === 'draft_folder' && (
                    <Field label="Name (optional)">
                      <Input
                        value={name}
                        maxLength={120}
                        disabled={busy}
                        placeholder="Tiny date app"
                        onChange={(event) => setName(event.target.value)}
                      />
                    </Field>
                  )}
                  {workspaceMode === 'empty_folder' && (
                    <Field label="New folder name">
                      <Input
                        value={name}
                        maxLength={120}
                        disabled={busy}
                        onChange={(event) => setName(event.target.value)}
                      />
                    </Field>
                  )}
                  {workspaceMode === 'clone_repository' && (
                    <Field label="Repository URL">
                      <Input
                        value={repoUrl}
                        maxLength={2048}
                        disabled={busy}
                        placeholder="https://example.com/team/repository.git"
                        onChange={(event) => {
                          setRepoUrl(event.target.value);
                          setConfirmClone(false);
                        }}
                      />
                    </Field>
                  )}
                  <p>
                    {workspaceMode === 'draft_folder'
                      ? 'Create an empty folder under Drafts in your workspace folder, named as above or “Code folder”. It stays on disk if this conversation is deleted.'
                      : workspaceMode === 'empty_folder'
                        ? foldersNeedDesktop
                          ? 'Choose where in Row-Bot’s workspace folder. Create one empty folder with the name above and save it as a coding workspace.'
                          : 'Choose a parent folder on this computer. Create one empty folder with the name above and save it as a coding workspace.'
                        : workspaceMode === 'clone_repository'
                          ? foldersNeedDesktop
                            ? 'Choose where in Row-Bot’s workspace folder. Cloning downloads the repository into a new named folder there. An interrupted clone is retained for inspection and is never run again automatically.'
                            : 'Choose a parent folder on this computer. Cloning downloads the repository into a new named folder there. An interrupted clone is retained for inspection and is never run again automatically.'
                          : foldersNeedDesktop
                            ? 'Choose a folder in Row-Bot’s workspace folder, on the computer Row-Bot runs on. Registration saves its name and location. Source files and Git state remain unchanged.'
                            : 'Choose an existing folder on this computer. Registration saves its name and location. Source files and Git state remain unchanged.'}
                  </p>
                  <p className="muted">
                    Tools follow the conversation’s approval policy. The
                    Inspector is read-only.
                  </p>
                  {workspaceMode !== 'draft_folder' &&
                    (browsing && !receipt ? (
                      folderBrowser(
                        workspaceMode === 'existing_folder'
                          ? 'folder'
                          : 'parent',
                      )
                    ) : (
                      <Button disabled={busy} onClick={() => void pickFolder()}>
                        {folder
                          ? 'Change folder'
                          : workspaceMode === 'empty_folder' ||
                              workspaceMode === 'clone_repository'
                            ? 'Choose parent folder'
                            : 'Choose existing folder'}
                      </Button>
                    ))}
                  {folder && !browsing && (
                    <p>Selected: {folder.label ?? folder.name}</p>
                  )}
                </div>
              )}
              {browsing &&
              kind === 'workspace' &&
              mode === 'create' ? null : selected?.origin_status ===
                  'repair_required' && !conversationId ? (
                <Button disabled={busy} onClick={() => void perform('repair')}>
                  Repair missing origin
                </Button>
              ) : confirmingClone ? (
                <div
                  ref={confirmRef}
                  className="folder-browser-confirm"
                  role="group"
                  aria-label="Confirm the download"
                >
                  <p>
                    <strong>Clone {cloneName(repoUrl)}?</strong> Row-Bot
                    downloads it
                    {cloneHost(repoUrl)
                      ? ` from ${cloneHost(repoUrl)}`
                      : ''}{' '}
                    into {folder?.label ?? 'the folder you chose'}, with{' '}
                    {gitSignIn(place)}.
                  </p>
                  {cloneFooter ? (
                    createPortal(cloneActions, cloneFooter)
                  ) : (
                    <div className="action-cluster">{cloneActions}</div>
                  )}
                </div>
              ) : (
                <Button
                  variant="primary"
                  disabled={
                    busy ||
                    (mode === 'existing'
                      ? !selected
                      : kind === 'artifact'
                        ? !currentOptions
                        : (workspaceMode !== 'draft_folder' && !folder) ||
                          (workspaceMode === 'empty_folder' && !name.trim()) ||
                          (workspaceMode === 'clone_repository' &&
                            !repoUrl.trim()))
                  }
                  className="setup-submit"
                  onClick={() => void perform()}
                >
                  {busy
                    ? 'Setting up…'
                    : mode === 'existing'
                      ? conversationId
                        ? 'Add to this conversation'
                        : 'Open resource'
                      : kind === 'artifact'
                        ? `Create ${artifactLabel}`
                        : workspaceMode === 'draft_folder'
                          ? 'Create draft code folder'
                          : workspaceMode === 'empty_folder'
                            ? 'Create empty workspace'
                            : workspaceMode === 'clone_repository'
                              ? 'Clone repository'
                              : 'Register folder'}
                </Button>
              )}
              {!conversationId &&
                kind === 'workspace' &&
                mode === 'existing' && (
                  <div className="stack">
                    <p className="muted">
                      Start a separate conversation. The workspace’s original
                      conversation stays unchanged.
                    </p>
                    <Button
                      disabled={busy || !selected?.available}
                      onClick={() => void perform('new_conversation')}
                    >
                      New conversation with this workspace
                    </Button>
                  </div>
                )}
            </>
          )}
        </>
      )}
      {!record.commandId && !documents && (
        <Button disabled={busy} onClick={reset}>
          Discard setup inputs
        </Button>
      )}
      {error && (
        <p role="alert" ref={errorRef}>
          {error}
        </p>
      )}
      {unknown && (
        <Button disabled={busy} onClick={() => void recover()}>
          Check setup
        </Button>
      )}
      {busy && (
        <p role="status">
          Setup is in progress. Closing this dialog does not undo confirmed
          stages.
        </p>
      )}
    </div>
  );
}
