import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type {
  ClientPanelSuggestion,
  ClientStatus,
  ResourceView,
  WorkspaceProjectNote,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { ContextLive } from './ContextLive';
import ContextOutputs from './ContextOutputs';
import type { DeletedChatFile, OutputView } from '../../api/types';
import ProjectNotes from './ProjectNotes';
import { requestWorkspaceFile } from '../panels/workspace-file-requests';
import {
  Button,
  Disclosure,
  Menu,
  Skeleton,
  StatusDot,
  type MenuAction,
} from '../../ui/primitives';
import {
  Code2,
  FolderPlus,
  Globe,
  MoreHorizontal,
  Palette,
  Settings2,
  Trash2,
  Unlink,
} from 'lucide-react';

type ResourceSummary = {
  primary: string;
  secondary: string;
  state: 'ready' | 'unavailable';
  /** A code folder's project notes (B2): names and states, never text. */
  notes?: WorkspaceProjectNote[];
};

type Props = {
  conversationId: string;
  conversationRevision: string;
  /** Changes when a turn of this conversation starts or ends. */
  turnActivity?: string;
  /** The latest of the conversation's agent events; the workspace summary is read again on it (B302). */
  agentActivity?: string;
  resources: ResourceView[];
  suggestions: ClientPanelSuggestion[];
  ready: boolean;
  connectionStatus: ClientStatus;
  agents: ReactNode;
  /** Hide the Agents section while the conversation has no delegated work. */
  agentsEmpty?: boolean;
  /** Delegated agents queued, running or waiting; they are never hidden (B30). */
  agentsLive?: number;
  /** Of those, the agents working now (the rest wait for the person). */
  agentsWorking?: number;
  /** A delegated agent's own conversation: the section is "This agent" (B242). */
  childConversation?: boolean;
  /** The conversation's outputs list (W3): what it made, newest first, and its working files' count. */
  outputs?: OutputView[];
  workingCount?: number;
  /** The files the person added to the conversation, newest first. */
  attachedFiles?: OutputView[];
  /** Files deleted from it that can still be brought back. */
  deletedFiles?: DeletedChatFile[];
  /** Changes when the conversation may have made something: its outputs are read again. */
  outputsRefresh?: string;
  completedDesignId?: string;
  writerQueued?: boolean;
  onCancelWait?: () => void;
  onUseOutputInCode?: (output: {
    reference: string;
    mime: string;
    laterParts?: readonly string[];
  }) => void;
  onAddResource: () => void;
  onOpenResource: (resource: ResourceView) => void;
  onUnbindResource: (resource: ResourceView) => void;
  onManageConversation: () => void;
  onManageBrowser: () => void;
  onDeleteConversation: () => void;
  /** Learning (preview): "Don't learn from this chat", as in the sidebar item's menu (FL11). */
  learningMenu?: MenuAction | null;
  /** "Forget what Row-Bot learned from this chat" and "Bring back…" (5.6 F2); none in an incognito chat. */
  forgetMenu?: readonly MenuAction[];
  onOpenSuggestion: (suggestion: ClientPanelSuggestion) => void;
  onDismissSuggestion: (suggestion: ClientPanelSuggestion) => void;
  /** A phone's context line, first in the details (B2). */
  contextLine?: ReactNode;
  /** Told whether the details hold nothing but their ⋯ and Add resource (5.6 K1). */
  onEmptyChange?: (empty: boolean) => void;
};

function resourceKind(resource: ResourceView) {
  return resource.binding.kind === 'artifact' ? 'Design' : 'Developer';
}

export default function ConversationContextRail({
  conversationId,
  conversationRevision,
  turnActivity = '',
  agentActivity = '',
  resources,
  suggestions,
  ready,
  connectionStatus,
  agents,
  agentsEmpty = false,
  agentsLive = 0,
  agentsWorking = 0,
  childConversation = false,
  outputs = [],
  workingCount = 0,
  attachedFiles = [],
  deletedFiles = [],
  outputsRefresh = '',
  completedDesignId,
  writerQueued = false,
  onCancelWait,
  onUseOutputInCode,
  onAddResource,
  onOpenResource,
  onUnbindResource,
  onManageConversation,
  onManageBrowser,
  onDeleteConversation,
  learningMenu = null,
  forgetMenu = [],
  onOpenSuggestion,
  onDismissSuggestion,
  contextLine,
  onEmptyChange,
}: Props) {
  const { controller } = useRuntime();
  const [summaries, setSummaries] = useState<Record<string, ResourceSummary>>(
    {},
  );
  const [loading, setLoading] = useState(false);
  const [writerStatus, setWriterStatus] = useState('');
  // Live agents open the Agents section (B30), and a child conversation opens
  // it to show its own agent. Otherwise the reader's choice carries across
  // conversations; it reopens when work starts after settling.
  const [agentsExpanded, setAgentsExpanded] = useState(
    agentsLive > 0 || childConversation,
  );
  const liveBefore = useRef({ conversation: conversationId, live: 0 });
  useEffect(() => {
    const previous = liveBefore.current;
    liveBefore.current = { conversation: conversationId, live: agentsLive };
    if (
      agentsLive > 0 &&
      (previous.conversation !== conversationId || previous.live === 0)
    )
      setAgentsExpanded(true);
  }, [agentsLive, conversationId]);
  useEffect(() => {
    if (childConversation) setAgentsExpanded(true);
  }, [childConversation, conversationId]);
  const hasWorkspace = resources.some(
    (resource) => resource.binding.kind === 'workspace',
  );
  useEffect(() => {
    setWriterStatus('');
    if (!hasWorkspace) return;
    let disposed = false;
    const poll = () => {
      void controller
        .workspaceFor(conversationId)
        .then((workspace) => {
          if (!disposed) setWriterStatus(workspace.writer_status ?? '');
        })
        .catch(() => {});
    };
    poll();
    const timer = window.setInterval(poll, 2000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [controller, conversationId, hasWorkspace]);

  useEffect(() => {
    const request = new AbortController();
    const bounded = resources.slice(0, 20);
    setSummaries({});
    setLoading(false);
    if (!ready || !bounded.length) return () => request.abort();
    setLoading(true);
    void Promise.all(
      bounded.map(async (resource) => {
        const binding = resource.binding.binding_id;
        if (!resource.available)
          return [
            binding,
            {
              primary: 'Resource unavailable',
              secondary: 'Review or remove this saved binding.',
              state: 'unavailable',
            },
          ] as const;
        try {
          if (resource.binding.kind === 'artifact') {
            const value = await controller.artifactEditing(
              conversationId,
              binding,
              undefined,
              undefined,
              undefined,
              undefined,
              undefined,
              10,
              request.signal,
            );
            return [
              binding,
              {
                primary: `${value.mode.replaceAll('_', ' ')} · ${value.page_count} ${value.page_count === 1 ? 'page' : 'pages'}`,
                secondary: `${value.page_title || 'Untitled page'} · ${value.history_count} history ${value.history_count === 1 ? 'entry' : 'entries'}`,
                state: 'ready',
              },
            ] as const;
          }
          const value = await controller.inspector(
            conversationId,
            binding,
            false,
            request.signal,
          );
          const running = value.processes.filter(
            (process) => process.status === 'running',
          ).length;
          return [
            binding,
            {
              primary: value.is_git
                ? `${value.branch || 'detached'} · ${value.changed_total} changed`
                : `${value.status} workspace`,
              secondary: `${running} running · ${value.todos.length} ${value.todos.length === 1 ? 'todo' : 'todos'}`,
              state: value.status === 'unavailable' ? 'unavailable' : 'ready',
              notes: value.project_notes ?? [],
            },
          ] as const;
        } catch {
          return [
            binding,
            {
              primary: 'Summary unavailable',
              secondary: 'Open the detail panel to retry.',
              state: 'unavailable',
            },
          ] as const;
        }
      }),
    )
      .then((rows) => {
        if (!request.signal.aborted) setSummaries(Object.fromEntries(rows));
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
    // A turn or an agent ending can change the folder's branch and changes (B302).
  }, [
    controller,
    conversationId,
    ready,
    resources,
    turnActivity,
    agentActivity,
  ]);

  const writerShown = writerQueued || writerStatus === 'queued';
  const agentsFirst = !agentsEmpty && (agentsLive > 0 || childConversation);
  // No title row (B221): the ⋯ menu and Add resource share the first shown
  // section's heading row.
  const first = !ready
    ? 'status'
    : agentsFirst
      ? 'agents'
      : writerShown
        ? 'writer'
        : resources.length || loading
          ? 'resources'
          : suggestions.length ||
              outputs.length ||
              workingCount ||
              deletedFiles.length
            ? 'outputs'
            : attachedFiles.length
              ? 'attached'
              : 'live';
  const firstMark = (section: typeof first) =>
    first === section ? 'true' : undefined;
  // What waits or runs for this chat shows in the live host's sections, each
  // of which renders nothing when it has nothing to say.
  const liveHost = useRef<HTMLDivElement>(null);
  const [liveEmpty, setLiveEmpty] = useState(true);
  useLayoutEffect(() => {
    const host = liveHost.current;
    if (!host) return;
    const read = () => setLiveEmpty(host.childElementCount === 0);
    read();
    const observer = new MutationObserver(read);
    observer.observe(host, { childList: true });
    return () => observer.disconnect();
  }, []);
  // The person's own files don't open the details by themselves: they are in
  // the messages they were sent with. Opened, the details list them.
  const nothingElse = agentsEmpty && !contextLine && liveEmpty;
  const empty =
    !ready || ((first === 'live' || first === 'attached') && nothingElse);
  useEffect(() => onEmptyChange?.(empty), [empty, onEmptyChange]);
  return (
    <aside
      className="conversation-context-rail"
      aria-label="Conversation details"
    >
      <header className="context-rail-heading">
        <h2 className="visually-hidden">Conversation details</h2>
        <div className="context-rail-actions">
          <Menu
            label="Conversation actions"
            iconOnly
            variant="ghost"
            hint="Manage or delete this conversation"
            actions={[
              {
                label: 'Manage conversation',
                icon: <Settings2 size={16} />,
                onSelect: onManageConversation,
              },
              {
                label: 'Open browser',
                icon: <Globe size={16} />,
                onSelect: onManageBrowser,
              },
              ...(learningMenu ? [learningMenu] : []),
              ...forgetMenu,
              {
                label: 'Delete conversation',
                icon: <Trash2 size={16} />,
                danger: true,
                onSelect: onDeleteConversation,
              },
            ]}
          >
            <MoreHorizontal size={18} aria-hidden />
          </Menu>
          <Button
            iconOnly
            variant="ghost"
            aria-label="Add resource"
            title="Add resource"
            disabled={!ready}
            onClick={onAddResource}
          >
            <FolderPlus size={18} aria-hidden />
          </Button>
        </div>
      </header>

      <div className="context-rail-body">
        {contextLine}
        {!ready && (
          <p
            role="status"
            className="muted context-rail-status"
            data-first={firstMark('status')}
          >
            {connectionStatus === 'loading' ||
            connectionStatus === 'ready' ||
            connectionStatus === 'reconnecting'
              ? 'Loading details'
              : 'Details unavailable'}
          </p>
        )}
        {writerShown && (
          <p
            className="context-writer-status"
            role="status"
            data-first={firstMark('writer')}
          >
            Waiting for the code folder: another chat or helper is working in
            it.
            <Button variant="ghost" onClick={onCancelWait}>
              Stop
            </Button>
          </p>
        )}

        {/* Sections render only when they have something to show (B7). */}
        <section
          className="context-rail-section"
          aria-labelledby="context-resources"
          hidden={!resources.length && !loading}
          data-first={firstMark('resources')}
        >
          <h3 id="context-resources">Working on</h3>
          {loading && !Object.keys(summaries).length && (
            <Skeleton label="Loading resource summaries" />
          )}
          <ul className="context-resource-list">
            {resources.slice(0, 20).map((resource) => {
              const summary = summaries[resource.binding.binding_id];
              return (
                <li
                  key={resource.binding.binding_id}
                  data-kind={resource.binding.kind}
                >
                  <div className="context-resource-title">
                    <Button
                      variant="ghost"
                      title={`Open ${resource.title}`}
                      onClick={() => onOpenResource(resource)}
                    >
                      {resource.binding.kind === 'artifact' ? (
                        <Palette size={16} aria-hidden />
                      ) : (
                        <Code2 size={16} aria-hidden />
                      )}
                      <span>{resource.title}</span>
                      <small>{resourceKind(resource)}</small>
                    </Button>
                    {completedDesignId === resource.binding.binding_id && (
                      <small className="context-completed-badge">
                        Completed
                      </small>
                    )}
                    <Menu
                      label={`Actions for ${resource.title}`}
                      iconOnly
                      variant="ghost"
                      actions={[
                        {
                          label:
                            resource.binding.kind === 'artifact'
                              ? 'Stop using this design in this chat'
                              : 'Stop using this folder in this chat',
                          icon: <Unlink size={16} />,
                          onSelect: () => onUnbindResource(resource),
                        },
                      ]}
                    >
                      <MoreHorizontal size={16} aria-hidden />
                    </Menu>
                  </div>
                  {summary && (
                    <p
                      className="context-resource-summary"
                      data-state={summary.state}
                    >
                      <span>{summary.primary}</span>
                      <small>{summary.secondary}</small>
                    </p>
                  )}
                  {!!summary?.notes?.length && (
                    <ProjectNotes
                      notes={summary.notes}
                      onOpenFile={(path) => {
                        requestWorkspaceFile({
                          resourceId: resource.binding.resource_id,
                          path,
                        });
                        onOpenResource(resource);
                      }}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        </section>

        {(!!suggestions.length ||
          !!outputs.length ||
          !!workingCount ||
          !!deletedFiles.length) && (
          <section
            className="context-rail-section"
            aria-labelledby="context-outputs"
            data-first={firstMark('outputs')}
          >
            <h3 id="context-outputs">
              Outputs
              {outputs.length > 1 && (
                <span className="context-count" aria-hidden>
                  {outputs.length}
                </span>
              )}
            </h3>
            {(!!outputs.length || !!workingCount || !!deletedFiles.length) && (
              <ContextOutputs
                conversationId={conversationId}
                conversationRevision={conversationRevision}
                outputs={outputs}
                workingCount={workingCount}
                deleted={deletedFiles}
                refresh={outputsRefresh}
                resources={resources}
                onUseOutputInCode={onUseOutputInCode}
              />
            )}
            {suggestions.slice(0, 10).map((suggestion) => (
              <div
                className="context-suggestion"
                key={`${suggestion.descriptor.panel_kind}:${suggestion.descriptor.resource_ref ?? ''}`}
              >
                <span>{suggestion.descriptor.title}</span>
                <div className="button-row">
                  <Button
                    aria-label={`Open ${suggestion.descriptor.title}`}
                    onClick={() => onOpenSuggestion(suggestion)}
                  >
                    Open
                  </Button>
                  <Button
                    variant="ghost"
                    aria-label={`Dismiss ${suggestion.descriptor.title}`}
                    onClick={() => onDismissSuggestion(suggestion)}
                  >
                    Dismiss
                  </Button>
                </div>
              </div>
            ))}
          </section>
        )}

        {!!attachedFiles.length && (
          <section
            className="context-rail-section"
            aria-labelledby="context-attached"
            data-first={firstMark('attached')}
          >
            <h3 id="context-attached">
              Files you added
              {attachedFiles.length > 1 && (
                <span className="context-count" aria-hidden>
                  {attachedFiles.length}
                </span>
              )}
            </h3>
            <ContextOutputs
              conversationId={conversationId}
              conversationRevision={conversationRevision}
              label="Files you added"
              outputs={attachedFiles}
              workingCount={0}
              refresh={outputsRefresh}
              resources={resources}
              onUseOutputInCode={onUseOutputInCode}
            />
          </section>
        )}

        {ready && first === 'live' && nothingElse && (
          <p className="muted context-rail-status context-rail-nothing">
            Nothing here yet. Files, designs, code folders and agents of this
            chat show here.
          </p>
        )}

        {/* What it waits for, what runs for it, its workflow and linked
            conversations. With nothing else to show it takes the first
            section's heading row. */}
        <div
          ref={liveHost}
          className="context-live-host"
          data-first={firstMark('live')}
        >
          <ContextLive conversationId={conversationId} />
        </div>

        {/* Kept mounted while empty so delegated work can reveal it; live
            work (or a child's own agent) moves it to the top by order,
            without remounting it. */}
        <div
          className="context-agents-slot"
          hidden={agentsEmpty}
          data-first={firstMark('agents')}
        >
          <Disclosure
            className="context-rail-section context-agents"
            summary={childConversation ? 'This agent' : 'Agents'}
            meta={
              agentsWorking > 0 ? (
                <StatusDot
                  tone="accent"
                  pulse
                  showLabel
                  label={`${agentsWorking} working`}
                />
              ) : agentsLive > 0 ? (
                <StatusDot
                  tone="warning"
                  showLabel
                  label={`${agentsLive} waiting`}
                />
              ) : undefined
            }
            open={agentsExpanded}
            onOpenChange={setAgentsExpanded}
          >
            {agents}
          </Disclosure>
        </div>
      </div>
    </aside>
  );
}
