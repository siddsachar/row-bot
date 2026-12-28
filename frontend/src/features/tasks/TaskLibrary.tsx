import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type Ref,
} from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import * as Popover from '@radix-ui/react-popover';
import {
  ArrowLeft,
  ChevronLeft,
  CornerDownLeft,
  Lock,
  MoreHorizontal,
  Pencil,
  Play,
  RefreshCw,
  Search,
  Send,
  Square,
  Trash2,
} from 'lucide-react';
import type {
  TaskDeliverySnapshot,
  TaskRunReview,
  TaskRunSummary,
  TaskSummary,
  TaskSummaryPage,
} from '../../api/types';
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { useClientState, useRuntime } from '../../runtime';
import TaskEditor from './TaskEditor';
import TaskRun from './TaskRun';
import { taskRuns } from './task-runs';
import { taskEdits, taskMutation, type TaskCommandOwner } from './task-edits';
import AppTemplates from './AppTemplates';
import TaskSettingsEditor from './TaskSettingsEditor';
import { approvalLevel, approvalTag } from '../shell/approval-levels';
import { favouritesFirst } from '../shell/model-choices';
import { webhookReach } from './webhook-reach';
import { writeClipboardText } from '../../platform/clipboard';
import { PhonePlace } from '../shell/PhonePlace';
import { useSaveFile } from '../shell/save-file';
import { RunSparkline } from './RunSparkline';
import {
  Button,
  EmptyState,
  ErrorState,
  Hint,
  IconButton,
  Input,
  Menu,
  Segmented,
  Skeleton,
  StatusDot,
  Toggle,
  type MenuAction,
} from '../../ui/primitives';
import { Drawer, useOverlay } from '../../ui/overlays';
import { OnYourComputer, usePhone } from '../../ui/on-your-computer';
import {
  FAILED_RUN_STATUSES,
  When,
  runStatus,
  scheduleWords,
} from '../home/home-format';
import { humanizeToken, parseTimestamp } from '../../ui/format';
import PhoneWorkflows from './PhoneWorkflows';
import {
  OFF_AFTER_FAILURES,
  WorkflowGlyph,
  isRunning,
  ranOnce,
} from './workflow-status';
import { TryInSandbox, sandboxesOpenHere } from '../settings/TryInSandbox';

type Filter = 'all' | 'enabled' | 'scheduled' | 'failed';
const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'enabled', label: 'Enabled' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'failed', label: 'Failed' },
];
/** Scheduled and Failed filter every saved workflow, read page by page. */
const CLIENT_FILTER_PAGES = 20;

function matchesFilter(task: TaskSummary, filter: Filter) {
  if (filter === 'scheduled')
    return task.enabled && Boolean(task.schedule || task.at) && !ranOnce(task);
  if (filter === 'failed')
    return FAILED_RUN_STATUSES.has(
      String(task.last_status ?? '').toLowerCase(),
    );
  return true;
}

// Run states that are still going (the saved summary's active run), and how
// often a running row re-reads its run.
const LIVE_RUN_STATUSES = new Set([
  'starting',
  'running',
  'resuming',
  'paused',
  'waiting_approval',
  'stopping',
]);
const FOLLOW_MS = 2000;

// What a run starts with, as the row's tags (B254), named as the run shows
// it ("builtin:row_bot_research" is "Research").
function profileTag(id: string) {
  return (
    humanizeToken(id.replace(/^builtin:/, '').replace(/^row_bot_/, '')) ||
    'Default'
  );
}

function DeliveryDefaults({
  defaults,
  options,
  busy,
  onSave,
}: {
  defaults: ReadonlyArray<{ id: string; label: string }>;
  options: ReadonlyArray<{ id: string; label: string }>;
  busy: boolean;
  onSave: (ids: readonly string[]) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Set<string>>(new Set());
  const saved = defaults.map((item) => item.id);
  const changed =
    draft.size !== saved.length || saved.some((id) => !draft.has(id));
  const summary = ['Web app', ...defaults.map((item) => item.label)].join(', ');
  return (
    <Popover.Root
      open={open}
      onOpenChange={(next) => {
        if (next) setDraft(new Set(saved));
        setOpen(next);
      }}
    >
      <Popover.Trigger asChild>
        <IconButton
          size="sm"
          label="Delivery defaults"
          title={`Delivery defaults: ${summary}`}
          className="workflow-delivery-trigger"
        >
          <Send size={15} aria-hidden />
          {defaults.length > 0 && (
            <span className="workflow-delivery-count" aria-hidden>
              {defaults.length}
            </span>
          )}
        </IconButton>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="popover workflow-delivery-popover"
          aria-label="Default delivery channels"
          align="end"
          sideOffset={6}
          collisionPadding={12}
        >
          <div className="workflow-delivery-head">
            <strong>Delivery defaults</strong>
            <p>
              Workflows that use the defaults deliver here. A workflow can
              choose its own channels.
            </p>
          </div>
          <ul className="workflow-delivery-options">
            <li>
              <span className="workflow-delivery-locked">
                <Lock size={13} aria-hidden /> Web app
              </span>
              <span className="home-caption">Always on</span>
            </li>
            {options.map((channel) => (
              <li key={channel.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={draft.has(channel.id)}
                    onChange={(event) => {
                      const checked = event.currentTarget.checked;
                      setDraft((previous) => {
                        const next = new Set(previous);
                        if (checked) next.add(channel.id);
                        else next.delete(channel.id);
                        return next;
                      });
                    }}
                  />
                  {channel.label}
                </label>
              </li>
            ))}
          </ul>
          {!options.length && (
            <p className="home-caption">No external channels are set up.</p>
          )}
          <div className="workflow-delivery-actions">
            <Popover.Close asChild>
              <Button className="small">Cancel</Button>
            </Popover.Close>
            <Button
              variant="primary"
              className="small"
              disabled={!changed || busy}
              onClick={() =>
                void onSave([...draft]).then((ok) => ok && setOpen(false))
              }
            >
              Save defaults
            </Button>
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function SavedTasks({
  load,
  onEdit,
  onCreate,
  onRuns,
  onSettings,
  tryInSandbox = false,
  onOpenConversation,
  deliveryDefaults = [],
  deliveryOptions = [],
  onToggleEnabled,
  onDuplicate,
  onReview,
  onRun,
  loadRun,
  onDelete,
  onBulkDelete,
  onStop,
  onSetDeliveryDefaults,
  refreshToken = 0,
  createButtonRef,
}: {
  onEdit?: (id: string, name: string) => void;
  onCreate?: () => void;
  /** Open the run drawer: review, Run now, history and approvals. */
  onRuns?: (id: string, name: string) => void;
  onSettings?: (id: string, name: string) => void;
  /** "Try in a sandbox…" on each row (X1): only on Row-Bot's own computer. */
  tryInSandbox?: boolean;
  onOpenConversation?: (id: string) => void;
  deliveryDefaults?: ReadonlyArray<{ id: string; label: string }>;
  deliveryOptions?: ReadonlyArray<{ id: string; label: string }>;
  onToggleEnabled?: (id: string, enabled: boolean) => void | Promise<void>;
  /** Copy a workflow (no schedule or trigger); resolves to the copy's name. */
  onDuplicate?: (id: string) => Promise<string>;
  /** ▶ reviews and at once starts the reviewed request (B254). */
  onReview?: (id: string) => Promise<TaskRunReview>;
  onRun?: (review: TaskRunReview) => Promise<void>;
  /** Re-read a running row's run so the row stays live. */
  loadRun?: (
    taskId: string,
    runId: string,
    signal?: AbortSignal,
  ) => Promise<TaskRunSummary>;
  onDelete?: (id: string) => void | Promise<void>;
  onBulkDelete?: (ids: readonly string[]) => void | Promise<void>;
  onStop?: (id: string) => void | Promise<void>;
  onSetDeliveryDefaults?: (ids: readonly string[]) => void | Promise<void>;
  refreshToken?: number;
  createButtonRef?: Ref<HTMLButtonElement>;
  load: (
    query?: string,
    enabled?: boolean,
    cursor?: string,
    signal?: AbortSignal,
  ) => Promise<TaskSummaryPage>;
}) {
  const navigate = useNavigate();
  const overlay = useOverlay();
  const [draft, setDraft] = useState('');
  const [filter, setFilter] = useState<{ query: string; state: Filter }>({
    query: '',
    state: 'all',
  });
  const [page, setPage] = useState<TaskSummaryPage | null>(null);
  // Scheduled and Failed stop reading after CLIENT_FILTER_PAGES; the count
  // of workflows checked is shown when more remained unread.
  const [checkedOnly, setCheckedOnly] = useState(0);
  const [earlierRows, setEarlierRows] = useState(0);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [reload, setReload] = useState(0);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [action, setAction] = useState('');
  const [actionError, setActionError] = useState('');
  // "Try in a sandbox" (X1): the workflow whose sheet is open.
  const [trying, setTrying] = useState('');
  const actionRef = useRef('');
  const epoch = useRef(0);
  const more = useRef<AbortController | null>(null);
  const clientFilter =
    filter.state === 'scheduled' || filter.state === 'failed';
  const enabled =
    filter.state === 'enabled' || filter.state === 'scheduled'
      ? true
      : undefined;
  // Search as you type, after a short pause; Enter searches at once.
  useEffect(() => {
    const query = draft.trim();
    if (query === filter.query) return;
    const timer = window.setTimeout(
      () => setFilter((value) => ({ ...value, query })),
      350,
    );
    return () => window.clearTimeout(timer);
  }, [draft, filter.query]);
  useEffect(() => {
    const abort = new AbortController();
    const ticket = ++epoch.current;
    more.current?.abort();
    more.current = null;
    setLoading(true);
    setLoadingMore(false);
    setError('');
    setPage(null);
    setCheckedOnly(0);
    setEarlierRows(0);
    setSelected(new Set());
    let checked = 0;
    const read = async () => {
      const first = await load(filter.query, enabled, undefined, abort.signal);
      if (!clientFilter) return first;
      const items = [...first.items];
      let cursor = first.next_cursor;
      for (let count = 1; cursor && count < CLIENT_FILTER_PAGES; count += 1) {
        const next = await load(filter.query, enabled, cursor, abort.signal);
        if (next.revision !== first.revision)
          throw clientError({ code: 'cursor_expired' });
        items.push(...next.items);
        cursor = next.next_cursor;
      }
      if (cursor) checked = items.length;
      const matching = items.filter((task) =>
        matchesFilter(task, filter.state),
      );
      return {
        ...first,
        items: matching,
        total: matching.length,
        next_cursor: null,
      };
    };
    read().then(
      (next) => {
        if (!abort.signal.aborted && ticket === epoch.current) {
          setPage(next);
          setCheckedOnly(checked);
          setLoading(false);
        }
      },
      (cause: unknown) => {
        if (!abort.signal.aborted && ticket === epoch.current) {
          setError(clientError(cause).message);
          setLoading(false);
        }
      },
    );
    return () => {
      abort.abort();
      more.current?.abort();
    };
  }, [
    load,
    filter.query,
    filter.state,
    enabled,
    clientFilter,
    reload,
    refreshToken,
  ]);
  // A running row re-reads its run every couple of seconds so its progress
  // stays live (B254); once the run ends the list is read again.
  const followKey = (page?.items ?? [])
    .flatMap((task) =>
      task.active_run && LIVE_RUN_STATUSES.has(task.active_run.status)
        ? [`${task.id}\n${task.active_run.id}`]
        : [],
    )
    .join('\n\n');
  useEffect(() => {
    if (!followKey || !loadRun) return;
    const abort = new AbortController();
    const runs = followKey.split('\n\n').map((pair) => pair.split('\n'));
    const timer = window.setInterval(() => {
      for (const [taskId, runId] of runs)
        loadRun(taskId, runId, abort.signal).then(
          (run) => {
            if (abort.signal.aborted) return;
            if (!LIVE_RUN_STATUSES.has(run.status)) {
              setReload((value) => value + 1);
              return;
            }
            setPage(
              (current) =>
                current && {
                  ...current,
                  items: current.items.map((item) =>
                    item.active_run?.id === runId
                      ? {
                          ...item,
                          active_run: {
                            ...item.active_run,
                            status: run.status,
                            steps_done: run.steps_done,
                            steps_total: run.steps_total,
                          },
                        }
                      : item,
                  ),
                },
            );
          },
          // A missed read is tried again on the next tick.
          () => {},
        );
    }, FOLLOW_MS);
    return () => {
      abort.abort();
      window.clearInterval(timer);
    };
  }, [followKey, loadRun]);
  async function invoke(
    key: string,
    callback: () => void | Promise<void>,
    success: string | (() => string),
  ) {
    if (actionRef.current) return false;
    actionRef.current = key;
    setAction(key);
    setActionError('');
    try {
      await callback();
      overlay.notify(typeof success === 'function' ? success() : success);
      setReload((value) => value + 1);
      return true;
    } catch (cause) {
      setActionError(clientError(cause).message);
      return false;
    } finally {
      actionRef.current = '';
      setAction('');
    }
  }
  function toggleSelected(id: string, checked: boolean) {
    setSelected((previous) => {
      const next = new Set(previous);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }
  function leaveSelectionMode() {
    setSelecting(false);
    setSelected(new Set());
  }
  async function nextPage() {
    if (!page?.next_cursor || more.current) return;
    const ticket = epoch.current;
    const abort = new AbortController();
    more.current = abort;
    setLoadingMore(true);
    setError('');
    try {
      const next = await load(
        filter.query,
        enabled,
        page.next_cursor,
        abort.signal,
      );
      if (abort.signal.aborted || ticket !== epoch.current) return;
      if (next.revision !== page.revision) {
        setError('Saved workflows changed. Refresh the list to continue.');
        return;
      }
      const items = [...page.items, ...next.items];
      const visibleItems = items.slice(-200);
      setEarlierRows((value) => value + Math.max(0, items.length - 200));
      setPage({ ...next, items: visibleItems });
      setSelected((previous) => {
        const visible = new Set(visibleItems.map((item) => item.id));
        return new Set([...previous].filter((id) => visible.has(id)));
      });
    } catch (cause) {
      if (!abort.signal.aborted && ticket === epoch.current)
        setError(clientError(cause).message);
    } finally {
      if (more.current === abort) more.current = null;
      if (!abort.signal.aborted && ticket === epoch.current)
        setLoadingMore(false);
    }
  }
  const filtered = Boolean(filter.query) || filter.state !== 'all';
  const caption = page
    ? `${page.total.toLocaleString()} ${filtered ? 'matching' : page.total === 1 ? 'workflow' : 'workflows'}${checkedOnly ? ` in the first ${checkedOnly.toLocaleString()}` : ''}`
    : '';
  const headerMenu: MenuAction[] = [
    ...(onBulkDelete && page?.items.length
      ? [
          {
            label: selecting ? 'Done selecting' : 'Select workflows',
            onSelect: () =>
              selecting ? leaveSelectionMode() : setSelecting(true),
          },
        ]
      : []),
  ];
  return (
    <section
      className="route-surface workflow-library home-page"
      aria-label="Workflows"
      aria-busy={loading}
    >
      <header className="home-page-header workflow-header">
        {/* New workflow and its neighbours keep their place whatever the count, filter or font beside them. */}
        <div className="workflow-header-main">
          <h1>Workflows</h1>
          <form
            className="home-search"
            role="search"
            aria-label="Filter workflows"
            onSubmit={(event) => {
              event.preventDefault();
              setFilter((value) => ({ ...value, query: draft.trim() }));
            }}
          >
            <Search className="home-search-icon" size={14} aria-hidden />
            <Input
              type="search"
              aria-label="Search workflows"
              placeholder="Search workflows"
              maxLength={256}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
            />
            <IconButton
              size="sm"
              type="submit"
              label="Search workflows"
              tooltip={false}
              className="home-search-submit"
            >
              <CornerDownLeft size={13} aria-hidden />
            </IconButton>
          </form>
          <Segmented
            label="Show workflows"
            size="sm"
            value={filter.state}
            onChange={(state) => setFilter((value) => ({ ...value, state }))}
            options={FILTERS}
          />
          {page && (
            <p className="home-caption" role="status">
              {caption}
            </p>
          )}
        </div>
        <div className="workflow-header-actions">
          <IconButton
            size="sm"
            label="Refresh workflows"
            disabled={loading}
            onClick={() => {
              // A refreshed list is what the person acts on next.
              setActionError('');
              setReload((value) => value + 1);
            }}
          >
            <RefreshCw size={15} aria-hidden />
          </IconButton>
          {onSetDeliveryDefaults && (
            <DeliveryDefaults
              defaults={deliveryDefaults}
              options={deliveryOptions}
              busy={Boolean(action)}
              onSave={(ids) =>
                invoke(
                  'delivery:save',
                  () => onSetDeliveryDefaults(ids),
                  'Workflow default delivery saved.',
                )
              }
            />
          )}
          {headerMenu.length > 0 && (
            <Menu
              label="More workflow actions"
              iconOnly
              variant="ghost"
              className="icon-action icon-action-sm"
              actions={headerMenu}
            >
              <MoreHorizontal size={16} aria-hidden />
            </Menu>
          )}
          {onCreate && (
            <Button
              ref={createButtonRef}
              variant="primary"
              className="small workflow-new"
              onClick={onCreate}
            >
              New workflow
            </Button>
          )}
        </div>
      </header>
      {loading && <Skeleton label="Loading saved workflows" />}
      {error && (
        <ErrorState title="Workflow list unavailable">{error}</ErrorState>
      )}
      {actionError && (
        <ErrorState title="Workflow action failed">{actionError}</ErrorState>
      )}
      {page && (
        <>
          {selecting && (
            <div
              className="workflow-bulk-actions"
              role="group"
              aria-label="Selected workflow actions"
            >
              <span role="status">
                {selected.size} {selected.size === 1 ? 'workflow' : 'workflows'}{' '}
                selected
              </span>
              <Button
                variant="ghost"
                className="small"
                disabled={
                  selected.size === page.items.length || Boolean(action)
                }
                onClick={() =>
                  setSelected(new Set(page.items.map((item) => item.id)))
                }
              >
                Select all
              </Button>
              <Button
                variant="ghost"
                className="small"
                disabled={selected.size === 0 || Boolean(action)}
                onClick={() => setSelected(new Set())}
              >
                Clear
              </Button>
              {onBulkDelete && (
                <Button
                  variant="danger"
                  className="small"
                  disabled={selected.size === 0 || Boolean(action)}
                  onClick={(event) => {
                    const ids = [...selected].slice(0, 200);
                    const count = ids.length;
                    overlay.open({
                      kind: 'alert',
                      title: `Delete ${count} ${count === 1 ? 'workflow' : 'workflows'}?`,
                      description:
                        'This cannot be undone. Schedules and live state will be removed. Completed run records remain in audit history.',
                      confirmLabel: `Delete ${count} ${count === 1 ? 'workflow' : 'workflows'}`,
                      returnFocusTo: event.currentTarget,
                      onConfirm: () => {
                        void invoke(
                          'bulk-delete',
                          () => onBulkDelete(ids),
                          `${count} ${count === 1 ? 'workflow' : 'workflows'} deleted.`,
                        ).then((deleted) => {
                          if (deleted) leaveSelectionMode();
                        });
                      },
                    });
                  }}
                >
                  <Trash2 size={15} aria-hidden /> Delete selected
                </Button>
              )}
              <Button
                variant="ghost"
                className="small"
                onClick={leaveSelectionMode}
              >
                Done
              </Button>
            </div>
          )}
          {earlierRows > 0 && (
            <p className="home-caption" role="status">
              Showing entries {earlierRows + 1}–
              {earlierRows + page.items.length}. Refresh to return to the
              beginning.
            </p>
          )}
          {!page.items.length && (
            <EmptyState
              title={filtered ? 'No matching workflows' : 'No workflows yet'}
            >
              {filtered
                ? 'Try another search or filter.'
                : 'Create a workflow to run prompts on a schedule or on demand.'}
            </EmptyState>
          )}
          {page.items.length > 0 && (
            <ul className="workflow-grid workflow-rows">
              {page.items.map((task) => {
                const running = isRunning(task);
                const run = task.active_run;
                const next = parseTimestamp(task.next_run);
                const schedule = scheduleWords(task.schedule, task.at);
                // Never run is said once, by the run chart (U36).
                const lastRun = task.last_run ? (
                  <>
                    Ran <When value={task.last_run} />
                  </>
                ) : null;
                const profile = profileTag(task.agent_profile_id);
                const actions: MenuAction[] = [
                  ...(onRuns
                    ? [
                        {
                          label: 'Run history',
                          onSelect: () => onRuns(task.id, task.name),
                        },
                      ]
                    : []),
                  ...(onSettings
                    ? [
                        {
                          label: 'Workflow settings',
                          onSelect: () => onSettings(task.id, task.name),
                        },
                      ]
                    : []),
                  ...(task.conversation_id
                    ? [
                        {
                          label: 'Open conversation',
                          onSelect: () =>
                            onOpenConversation
                              ? onOpenConversation(task.conversation_id!)
                              : navigate(
                                  `/conversations/${encodeURIComponent(task.conversation_id!)}`,
                                ),
                        },
                      ]
                    : []),
                  ...(onDuplicate
                    ? [
                        {
                          label: 'Duplicate workflow',
                          disabled: Boolean(action),
                          onSelect: () => {
                            let copy = '';
                            void invoke(
                              `duplicate:${task.id}`,
                              async () => {
                                copy = await onDuplicate(task.id);
                              },
                              () => `Duplicated as “${copy}”.`,
                            );
                          },
                        } satisfies MenuAction,
                      ]
                    : []),
                  // On Row-Bot's own computer, it can be tried in a sandbox (X1).
                  ...(tryInSandbox
                    ? [
                        {
                          label: 'Try in a sandbox…',
                          onSelect: () => setTrying(task.name),
                        },
                      ]
                    : []),
                  ...(onDelete
                    ? [
                        {
                          label: 'Delete workflow',
                          danger: true,
                          disabled: Boolean(action),
                          onSelect: (opener) =>
                            overlay.open({
                              kind: 'alert',
                              returnFocusTo: opener,
                              title: `Delete '${task.name}'?`,
                              description:
                                'This removes the workflow, its schedule and live state. Completed run records remain in audit history.',
                              confirmLabel: 'Delete workflow',
                              onConfirm: () =>
                                void invoke(
                                  `delete:${task.id}`,
                                  () => onDelete(task.id),
                                  `${task.name} deleted.`,
                                ),
                            }),
                        } satisfies MenuAction,
                      ]
                    : []),
                ];
                const failed = FAILED_RUN_STATUSES.has(
                  String(task.last_status ?? '').toLowerCase(),
                );
                // Row-Bot switched it off after failed runs in a row (D5).
                const switchedOff =
                  !task.enabled && task.disabled_reason === 'failures';
                return (
                  <li
                    className="workflow-row"
                    data-enabled={task.enabled ? 'true' : 'false'}
                    data-running={running ? 'true' : undefined}
                    data-failed={failed ? 'true' : undefined}
                    data-selected={
                      selecting && selected.has(task.id) ? 'true' : undefined
                    }
                    key={task.id}
                  >
                    {selecting && (
                      <label className="workflow-select-control">
                        <span className="sr-only">
                          Select workflow: {task.name}
                        </span>
                        <input
                          type="checkbox"
                          checked={selected.has(task.id)}
                          onChange={(event) =>
                            toggleSelected(task.id, event.target.checked)
                          }
                        />
                      </label>
                    )}
                    <span className="workflow-icon" aria-hidden>
                      <WorkflowGlyph task={task} />
                    </span>
                    <div className="workflow-row-main">
                      <span className="workflow-row-title">
                        <span className="workflow-row-name" title={task.name}>
                          {task.name}
                        </span>
                        {task.description && (
                          <span
                            className="workflow-row-description"
                            title={task.description}
                          >
                            {task.description}
                          </span>
                        )}
                      </span>
                      {switchedOff && (
                        <Hint label="Row-Bot switched it off. Turn it back on when it’s fixed.">
                          <span className="workflow-off" tabIndex={0}>
                            <StatusDot
                              tone="warning"
                              label={OFF_AFTER_FAILURES}
                              showLabel
                            />
                          </span>
                        </Hint>
                      )}
                      <p className="workflow-metadata">
                        <span>
                          {task.notify_only
                            ? 'Reminder'
                            : `${task.step_count} ${task.step_count === 1 ? 'message' : 'messages'}`}
                        </span>
                        {lastRun && (
                          <>
                            <span aria-hidden>·</span>
                            <span>{lastRun}</span>
                          </>
                        )}
                        <span aria-hidden>·</span>
                        <span>
                          {schedule === 'Manual' ? 'Run manually' : schedule}
                        </span>
                        {/* The agent only when it isn't the default one (U36);
                            what a run may do is always said (B254). */}
                        {!task.notify_only && profile !== 'Default' && (
                          <span className="workflow-tag">{profile}</span>
                        )}
                        {!task.notify_only && (
                          <span
                            className="workflow-tag"
                            // Only Hands-off carries the warning tone.
                            data-attention={
                              approvalLevel(task.approval_mode) === 'full'
                                ? 'true'
                                : undefined
                            }
                          >
                            {approvalTag(task.approval_mode)}
                          </span>
                        )}
                      </p>
                    </div>
                    <span className="workflow-next">
                      {next && task.enabled ? (
                        <>
                          <span className="visually-hidden">Next run </span>
                          <When value={task.next_run} />
                        </>
                      ) : (
                        <span className="workflow-next-none">
                          {ranOnce(task)
                            ? 'Done'
                            : switchedOff
                              ? 'Off'
                              : task.schedule || task.at
                                ? task.enabled
                                  ? 'Not scheduled'
                                  : 'Paused'
                                : ''}
                        </span>
                      )}
                    </span>
                    <span className="workflow-status">
                      {running ? (
                        <button
                          type="button"
                          className="workflow-progress"
                          onClick={() => onRuns?.(task.id, task.name)}
                        >
                          <span className="workflow-progress-dot" aria-hidden />
                          <span className="visually-hidden">
                            Open run of {task.name}:{' '}
                          </span>
                          {run && run.steps_total > 1
                            ? `Message ${Math.min(run.steps_done + 1, run.steps_total)} of ${run.steps_total}`
                            : runStatus(run?.status ?? 'running').label}
                        </button>
                      ) : (
                        <RunSparkline
                          runs={task.recent_runs}
                          name={task.name}
                        />
                      )}
                    </span>
                    {ranOnce(task) ? (
                      <span aria-hidden />
                    ) : (
                      <Toggle
                        label={`${task.enabled ? 'Disable' : 'Enable'} workflow: ${task.name}`}
                        checked={task.enabled}
                        disabled={!onToggleEnabled || Boolean(action)}
                        onChange={(event) =>
                          void invoke(
                            `toggle:${task.id}`,
                            () =>
                              onToggleEnabled!(task.id, event.target.checked),
                            `${task.name} ${event.target.checked ? 'enabled' : 'disabled'}.`,
                          )
                        }
                      />
                    )}
                    <div className="workflow-row-actions">
                      {running
                        ? onStop && (
                            <IconButton
                              size="sm"
                              label={`Stop running workflow: ${task.name}`}
                              variant="danger"
                              disabled={Boolean(action)}
                              onClick={() =>
                                void invoke(
                                  `stop:${task.id}`,
                                  () => onStop(task.id),
                                  `Stopping ${task.name}.`,
                                )
                              }
                            >
                              <Square size={14} aria-hidden />
                            </IconButton>
                          )
                        : (onRuns || onReview) && (
                            <IconButton
                              size="sm"
                              label={`Run workflow: ${task.name}`}
                              disabled={Boolean(action)}
                              onClick={() => {
                                if (!onReview || !onRun) {
                                  onRuns?.(task.id, task.name);
                                  return;
                                }
                                // One click (B254): execute carries the
                                // revisions the review returned.
                                void invoke(
                                  `run:${task.id}`,
                                  async () => onRun(await onReview(task.id)),
                                  'Run started.',
                                );
                              }}
                            >
                              <Play size={15} aria-hidden />
                            </IconButton>
                          )}
                      {onEdit && (
                        <IconButton
                          size="sm"
                          label={`Edit workflow: ${task.name}`}
                          onClick={() => onEdit(task.id, task.name)}
                        >
                          <Pencil size={14} aria-hidden />
                        </IconButton>
                      )}
                      {actions.length > 0 && (
                        <Menu
                          label={`More actions for ${task.name}`}
                          hint="More workflow actions"
                          iconOnly
                          variant="ghost"
                          className="icon-action icon-action-sm"
                          actions={actions}
                        >
                          <MoreHorizontal size={16} aria-hidden />
                        </Menu>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
          {page.next_cursor && (
            <Button
              className="workflow-more-rows"
              disabled={loadingMore}
              onClick={() => void nextPage()}
            >
              {loadingMore ? 'Loading more workflows…' : 'Load more workflows'}
            </Button>
          )}
        </>
      )}
      {trying && (
        <TryInSandbox
          itemRef={`workflow:${trying}`}
          itemName={trying}
          open
          onOpenChange={(open) => !open && setTrying('')}
        />
      )}
    </section>
  );
}

/**
 * The workflow editor and settings on a phone (D5, D11 A): open them on the
 * computer, or ask in the workflow's chat. ‹ Workflows goes back to the list,
 * keeping any unsaved changes for the computer.
 */
function PhoneEditorAway({
  what,
  onBack,
}: {
  what: string;
  onBack: () => void;
}) {
  return (
    <div className="phone-workflow-away">
      <PhonePlace
        back={
          <Button
            variant="ghost"
            aria-label="Back to workflows"
            onClick={onBack}
          >
            <ChevronLeft size={20} aria-hidden />
            Workflows
          </Button>
        }
      />
      <OnYourComputer what={what}>
        Change a workflow’s messages, schedule and delivery on your computer, or
        ask for the change in its chat.
      </OnYourComputer>
    </div>
  );
}

const noTaskSubscription = () => () => {};
const emptyTaskSessions = {
  selected: null,
  drafts: [],
  capacity: false,
  refused: null,
};
const noTaskSnapshot = () => emptyTaskSessions;

function EditorFrame({
  title,
  label,
  onBack,
  children,
  headingRef,
}: {
  title: string;
  label: string;
  onBack: () => void;
  children: React.ReactNode;
  headingRef?: Ref<HTMLHeadingElement>;
}) {
  return (
    <section
      className="route-surface workflow-editor-view home-page"
      aria-label={label}
    >
      <header className="home-page-header">
        <IconButton size="sm" label="Back to workflows" onClick={onBack}>
          <ArrowLeft size={16} aria-hidden />
        </IconButton>
        <h1 ref={headingRef} tabIndex={-1}>
          {title}
        </h1>
      </header>
      {children}
    </section>
  );
}

export default function TaskLibrary() {
  const { controller, taskEditSessions, platform } = useRuntime();
  const saveFile = useSaveFile();
  // The webhook's private file, saved the one way every download saves (5.3.3).
  const saveWebhook = async (task: string, revision: string) => {
    if (!saveFile) throw clientError({ code: 'capability_unavailable' });
    const result = await saveFile({
      kind: 'workflow_webhook',
      task_id: task,
      revision,
    });
    if (result.status === 'unavailable')
      throw clientError({ code: result.reason || 'action_denied' });
    return result.status === 'ok';
  };
  const reach = useMemo(() => webhookReach(controller), [controller]);
  const state = useClientState('handshake', 'lastHandshake');
  // An open editor and the list stay while the line is down.
  const known = lastKnown(state);
  const navigate = useNavigate();
  const overlay = useOverlay();
  // A phone lists workflows as rows with a sheet each; the editor and
  // delivery defaults stay on the computer (C2, D11 A).
  const phone = usePhone();
  const [search, setSearch] = useSearchParams();
  const [runsFor, setRunsFor] = useState<{ id: string; name: string } | null>(
    null,
  );
  const [reload, setReload] = useState(0);
  const [delivery, setDelivery] = useState<TaskDeliverySnapshot | null>(null);
  const [profileOptions, setProfileOptions] = useState<
    ReadonlyArray<{ id: string; label: string }>
  >([]);
  const execution = useMemo(() => taskRuns(controller), [controller]);
  // The apps set up here (every page), for "Always ask me" to list (Apps owns them).
  const loadApps = useCallback(
    async (signal?: AbortSignal) => {
      const found: { id: string; name: string; icon: string }[] = [];
      let cursor: string | undefined;
      do {
        const page = await controller.integrationItems(
          { scope: 'installed', kind: 'app', cursor },
          signal,
        );
        found.push(
          ...page.items.map((app) => ({
            id: app.id,
            name: app.app?.name ?? app.name, // As the composer names it.
            icon: app.app?.icon ?? app.icon,
          })),
        );
        cursor = page.next_cursor ?? undefined;
      } while (cursor && found.length < 1000);
      return found;
    },
    [controller],
  );
  // Your code folders, for a workflow's own folder (N9).
  const loadFolders = useCallback(
    async (signal?: AbortSignal) => {
      const found: { id: string; name: string }[] = [];
      let cursor: string | undefined;
      do {
        const page = await controller.library('workspace', cursor, signal);
        found.push(
          ...page.items
            .filter((item) => item.available)
            .map((item) => ({ id: item.resource_id, name: item.name })),
        );
        cursor = page.next_cursor ?? undefined;
      } while (cursor && found.length < 500);
      return found;
    },
    [controller],
  );
  const quickEdits = useMemo(() => taskEdits(controller), [controller]);
  const deleteOwner = useRef<TaskCommandOwner<void>>({ pending: null });
  const duplicateOwner = useRef<TaskCommandOwner<string>>({ pending: null });
  const deliveryOwner = useRef<TaskCommandOwner<void>>({ pending: null });
  const editorHeading = useRef<HTMLHeadingElement>(null);
  const createButton = useRef<HTMLButtonElement>(null);
  const deleteMutation = useMemo(
    () => taskMutation(controller, deleteOwner.current),
    [controller],
  );
  const deliveryMutation = useMemo(
    () => taskMutation(controller, deliveryOwner.current),
    [controller],
  );
  const duplicateMutation = useMemo(
    () => taskMutation(controller, duplicateOwner.current),
    [controller],
  );
  const sessions = useSyncExternalStore(
    taskEditSessions?.subscribe ?? noTaskSubscription,
    taskEditSessions?.getSnapshot ?? noTaskSnapshot,
  );
  // A workflow its removed code folder stopped opens its settings at Code folder (N9).
  const [folderFor, setFolderFor] = useState<string | null>(null);
  const chooseFolder = useCallback(
    (id: string, name: string) => {
      setRunsFor(null);
      setFolderFor(id);
      taskEditSessions?.open('settings', id, name);
    },
    [taskEditSessions],
  );
  // Overview links open one workflow's runs: /?tab=workflows&workflow=<id>;
  // with &fix=folder, its settings at the Code folder instead; with
  // &fix=say_to_run (Settings › Voice), its editor, where Say to run is
  // (a phone's sheet has the field).
  const requestedRuns = search.get('workflow');
  const requestedFix = search.get('fix');
  useEffect(() => {
    if (!requestedRuns) return;
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete('workflow');
        next.delete('fix');
        return next;
      },
      { replace: true },
    );
    if (requestedFix === 'folder') {
      controller.taskEditor(requestedRuns).then(
        (task) => chooseFolder(requestedRuns, task.fields.name),
        () => chooseFolder(requestedRuns, ''),
      );
      return;
    }
    if (requestedFix === 'say_to_run' && !phone) {
      taskEditSessions?.open('task', requestedRuns, '');
      return;
    }
    setRunsFor({ id: requestedRuns, name: '' });
    // The link carries only the id; name the drawer once the task is read.
    controller.taskEditor(requestedRuns).then(
      (task) =>
        setRunsFor((current) =>
          current?.id === requestedRuns && !current.name
            ? { id: requestedRuns, name: task.fields.name }
            : current,
        ),
      () => {},
    );
  }, [
    controller,
    requestedRuns,
    requestedFix,
    setSearch,
    chooseFolder,
    phone,
    taskEditSessions,
  ]);
  // Delivery defaults and the agent list are the computer's (a phone edits neither).
  useEffect(() => {
    if (!state.handshake || phone) return;
    const abort = new AbortController();
    controller.taskDeliveryDefaults(abort.signal).then(setDelivery, () => {
      if (!abort.signal.aborted) setDelivery(null);
    });
    return () => abort.abort();
  }, [controller, reload, state.handshake, phone]);
  const selected = sessions.selected;
  const settingsOpen = selected?.session.kind === 'settings';
  // Workflow settings pick the agent profile from a list (U41).
  useEffect(() => {
    if (!settingsOpen || !state.handshake || phone) return;
    const abort = new AbortController();
    controller.profiles('', undefined, undefined, abort.signal).then(
      (page) =>
        setProfileOptions(
          page.items
            .filter((profile) => profile.enabled)
            .map((profile) => ({
              id: profile.id,
              label: profile.display_name,
            })),
        ),
      () => {},
    );
    return () => abort.abort();
  }, [controller, settingsOpen, state.handshake, phone]);
  const modelOptions = favouritesFirst(
    (known?.models ?? []).filter((model) => model.available),
  ).map((model) => ({
    id: model.model_ref,
    label: model.label,
  }));
  // The draft in the editor is not waiting to be continued. Its row stays
  // mounted (hidden) so closing the editor returns focus to it.
  const waitingDrafts = sessions.drafts.filter((draft) => !draft.open);
  const selectedTaskId =
    selected?.session.kind === 'task' ? selected.session.taskId : null;
  useEffect(() => {
    if (selectedTaskId === null) return;
    editorHeading.current?.scrollIntoView?.({ block: 'start' });
    editorHeading.current?.focus({ preventScroll: true });
  }, [selectedTaskId]);
  // Leaving a new workflow's editor puts focus back on New workflow.
  const leftNew = useRef(false);
  useEffect(() => {
    if (!selected && leftNew.current) createButton.current?.focus();
    leftNew.current = selectedTaskId === '';
  }, [selected, selectedTaskId]);
  const close = () => taskEditSessions?.close();
  const saved = () => {
    taskEditSessions?.discard();
    taskEditSessions?.close();
    setReload((value) => value + 1);
  };
  const toggleEnabled = async (id: string, enabled: boolean) => {
    const task = await controller.taskEditor(id);
    await quickEdits.save(id, task.revision, { ...task.fields, enabled });
  };
  const deleteTask = async (id: string) => {
    const task = await controller.taskEditor(id);
    await deleteMutation(
      'task.delete',
      { task_id: id, task_revision: task.revision },
      id,
      async () => undefined,
    );
    taskEditSessions?.forget(id);
  };
  // A copy without schedule or trigger; the receipt names the new workflow.
  const duplicateTask = async (id: string) => {
    const task = await controller.taskEditor(id);
    return duplicateMutation(
      'task.duplicate',
      { task_id: id, task_revision: task.revision },
      undefined,
      async (copyId) => (await controller.taskEditor(copyId)).fields.name,
    );
  };
  const deleteTasks = async (ids: readonly string[]) => {
    for (const id of ids.slice(0, 200)) await deleteTask(id);
  };
  const saveDeliveryDefaults = async (ids: readonly string[]) => {
    if (!delivery) throw clientError({ code: 'task_metadata_unavailable' });
    await deliveryMutation(
      'task.delivery.update',
      { delivery_revision: delivery.revision, channels: [...ids] },
      'delivery-defaults',
      async () => {
        setDelivery(await controller.taskDeliveryDefaults());
      },
    );
  };
  const stopTask = async (id: string) => {
    const page = await controller.taskRuns(id);
    const active = page.items.find((item) =>
      [
        'running',
        'starting',
        'resuming',
        'paused',
        'waiting_approval',
      ].includes(item.status.toLowerCase()),
    );
    if (!active) throw clientError({ code: 'task_run_not_found' });
    await execution.stop(id, active.id);
  };
  const openConversation = (id: string) => {
    void controller.selectConversation(id);
    navigate(`/conversations/${encodeURIComponent(id)}`);
  };
  if (!known) return <Skeleton label="Connecting to workflows" />;
  if (!taskEditSessions)
    return (
      <EmptyState title="Workflow editing is unavailable">
        Reload Row-Bot to reopen workflow editing.
      </EmptyState>
    );
  if (phone && selected)
    return (
      <PhoneEditorAway
        what={
          selected.session.kind === 'settings'
            ? 'Workflow settings'
            : 'The workflow editor'
        }
        onBack={close}
      />
    );
  if (selected?.session.kind === 'settings')
    return (
      <EditorFrame
        title="Workflow settings"
        label="Workflow configuration"
        onBack={close}
      >
        <TaskSettingsEditor
          key={selected.session.taskId}
          session={selected.session}
          taskId={selected.session.taskId}
          taskName={selected.label}
          load={controller.taskSettings}
          review={controller.reviewTaskSettings}
          save={selected.settings.save}
          rotate={selected.settings.rotate}
          download={saveWebhook}
          onSaved={saved}
          onCancel={close}
          profileOptions={profileOptions}
          modelOptions={modelOptions}
          loadFolders={loadFolders}
          loadApps={loadApps}
          focus={
            folderFor === selected.session.taskId ? 'workspace_id' : undefined
          }
          webhook={{
            localBase: window.location.origin,
            readAddress: reach.readAddress,
            writeClipboard: (text) =>
              writeClipboardText(text, platform.writeClipboard),
            loadTunnel: reach.loadTunnel,
            setPublic: reach.setPublic,
          }}
        />
      </EditorFrame>
    );
  // New and Edit share the full-page editor (B253).
  if (selected?.session.kind === 'task')
    return (
      <EditorFrame
        title={selected.session.taskId ? 'Edit workflow' : 'New workflow'}
        label="Workflow editor"
        onBack={close}
        headingRef={editorHeading}
      >
        <TaskEditor
          key={selected.session.taskId}
          session={selected.session}
          taskId={selected.session.taskId || undefined}
          load={controller.taskEditor}
          create={selected.edits.create}
          save={selected.edits.save}
          onSaved={async () => {
            // A watch made into this workflow stops once it's saved (B4),
            // before the editor closes: a page closed or reloaded straight
            // after Save cancelled the stop, and the watch stayed.
            if (!selected.session.taskId)
              await Promise.resolve(selected.session.afterCreate?.()).catch(
                () => undefined,
              );
            saved();
          }}
          onCancel={close}
          deliveryChannels={delivery?.channels ?? []}
          onTaskSettings={() =>
            taskEditSessions.open(
              'settings',
              selected.session.taskId,
              selected.label,
            )
          }
          onLastRun={() => {
            const { taskId } = selected.session;
            close();
            setRunsFor({ id: taskId, name: selected.label });
          }}
        />
      </EditorFrame>
    );
  // An editor that couldn't open says so, on a phone too (a link to fix a workflow's folder opens one).
  const refusal = sessions.refused && sessions.refused !== 'full' && (
    <p
      role="alert"
      className={`workflow-capacity${phone ? ' phone-workflows-refusal' : ''}`}
    >
      {sessions.refused === 'disconnected'
        ? 'Couldn’t open the workflow editor: Row-Bot isn’t connected. Try again in a moment.'
        : 'Couldn’t open the workflow editor. Try again.'}
    </p>
  );
  if (phone)
    return (
      <>
        {refusal}
        <PhoneWorkflows
          key={known.client_session_id}
          refreshToken={reload}
          load={controller.savedTasks}
          onToggleEnabled={toggleEnabled}
          io={{
            loadReview: controller.taskRunReview,
            loadHistory: controller.taskRuns,
            loadRun: controller.taskRun,
            run: execution.run,
            stop: execution.stop,
            openConversation: (id) => {
              setRunsFor(null);
              openConversation(id);
            },
            phrases: { load: controller.taskEditor, save: quickEdits.save },
          }}
          openId={runsFor?.id ?? null}
          openName={runsFor?.name ?? ''}
          onOpen={(id, name) => setRunsFor({ id, name })}
          onClose={() => setRunsFor(null)}
        />
      </>
    );
  return (
    <div className="workflow-home">
      {refusal}
      {sessions.capacity && (
        <p role="alert" className="workflow-capacity">
          Eight workflows already have unsaved or unresolved changes. Continue
          one of them before opening another.
        </p>
      )}
      {sessions.drafts.length > 0 && (
        <section
          aria-label="Continue editing workflows"
          className="workflow-recovery"
          hidden={waitingDrafts.length === 0}
        >
          <h2>Continue editing</h2>
          <ul className="workflow-recovery-list">
            {sessions.drafts.map((draft) => {
              const area = draft.kind === 'settings' ? 'Settings' : 'Details';
              const stateLabel = draft.uncertain
                ? 'save outcome needs review'
                : draft.busy
                  ? 'saving'
                  : draft.dirty
                    ? 'unsaved changes'
                    : 'waiting for the save to be confirmed';
              return (
                <li
                  className="workflow-recovery-row"
                  key={draft.key}
                  hidden={draft.open}
                >
                  <Pencil size={14} aria-hidden />
                  <div>
                    <strong>{draft.label}</strong>
                    <small>
                      {area} · {stateLabel}
                    </small>
                  </div>
                  <Button
                    className="small"
                    onClick={() =>
                      taskEditSessions.open(
                        draft.kind,
                        draft.taskId,
                        draft.label,
                      )
                    }
                  >
                    Continue editing
                  </Button>
                  <Button
                    variant="ghost"
                    className="small"
                    disabled={!draft.canDiscard}
                    onClick={(event) =>
                      overlay.open({
                        kind: 'alert',
                        title: `Discard changes to ${draft.label}?`,
                        description:
                          'These unsaved workflow changes will be removed from this device. The last saved workflow is not deleted.',
                        confirmLabel: 'Discard changes',
                        returnFocusTo: event.currentTarget,
                        onConfirm: () => taskEditSessions.discard(draft.key),
                      })
                    }
                  >
                    Discard changes
                  </Button>
                </li>
              );
            })}
          </ul>
          <p className="home-caption">
            Unsaved changes stay on this device while Row-Bot is open. A save
            whose outcome is unknown must be checked before it can be discarded.
          </p>
        </section>
      )}
      <SavedTasks
        key={known.client_session_id}
        refreshToken={reload}
        createButtonRef={createButton}
        load={controller.savedTasks}
        onCreate={() => taskEditSessions.open('task')}
        onEdit={(id, name) => taskEditSessions.open('task', id, name)}
        onRuns={(id, name) => setRunsFor({ id, name })}
        onOpenConversation={openConversation}
        onToggleEnabled={toggleEnabled}
        onDuplicate={duplicateTask}
        onReview={controller.taskRunReview}
        onRun={async (review) => {
          await execution.run(review);
        }}
        loadRun={controller.taskRun}
        onDelete={deleteTask}
        onBulkDelete={deleteTasks}
        onStop={stopTask}
        deliveryDefaults={
          delivery?.channels.filter((channel) => channel.selected) ?? []
        }
        deliveryOptions={delivery?.channels ?? []}
        onSetDeliveryDefaults={saveDeliveryDefaults}
        onSettings={(id, name) => taskEditSessions.open('settings', id, name)}
        tryInSandbox={sandboxesOpenHere(known)}
      />
      <AppTemplates
        load={controller.workflowTemplates}
        create={controller.createFromWorkflowTemplate}
        onCreated={() => setReload((value) => value + 1)}
      />
      <Drawer
        open={runsFor !== null}
        onOpenChange={(open) => {
          if (!open) {
            setRunsFor(null);
            setReload((value) => value + 1);
          }
        }}
        title={runsFor?.name || 'Workflow runs'}
        description="Run it, see how each run ended and answer what it asks"
        closeLabel="Close workflow runs"
        className="workflow-run-drawer"
      >
        {runsFor && (
          <TaskRun
            key={runsFor.id}
            taskId={runsFor.id}
            loadReview={controller.taskRunReview}
            loadHistory={controller.taskRuns}
            loadRun={controller.taskRun}
            run={execution.run}
            stop={execution.stop}
            openConversation={(id) => {
              setRunsFor(null);
              openConversation(id);
            }}
            onFinished={() => setReload((value) => value + 1)}
            onChooseFolder={() => chooseFolder(runsFor.id, runsFor.name)}
          />
        )}
      </Drawer>
    </div>
  );
}
