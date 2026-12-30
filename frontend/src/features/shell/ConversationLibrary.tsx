import {
  Fragment,
  type MouseEvent as ReactMouseEvent,
  useDeferredValue,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import {
  Link,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router-dom';
import {
  ChevronLeft,
  ChevronRight,
  Circle,
  CircleCheck,
  Code2,
  Download,
  FileDown,
  FileText,
  FolderInput,
  FolderMinus,
  Layers,
  ListFilter,
  MessageSquare,
  MoreHorizontal,
  Palette,
  PencilLine,
  Pin,
  RefreshCw,
  Search,
  Trash2,
  Workflow,
  X,
  type LucideIcon,
} from 'lucide-react';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type {
  Command,
  CommandReceipt,
  ConversationView,
  ProjectView,
} from '../../api/types';
import type { CapabilityResult, SavedFile } from '../../platform';
import { useClientSelector, useRuntime } from '../../runtime';
import { absoluteTime } from '../../ui/format';
import { usePhone } from '../../ui/on-your-computer';
import { useLargeText } from '../../ui/text-size';
import { useOverlay } from '../../ui/overlays';
import {
  Button,
  IconButton,
  Input,
  ListSkeleton,
  Menu,
  Segmented,
  Toolbar,
  ToolbarSeparator,
  type MenuAction,
} from '../../ui/primitives';
import ConversationActions, {
  conversationActionsDialog,
  runConversationAction,
  type ConversationActionsApi,
} from '../settings/ConversationActions';
import { ConversationGlyph } from './ConversationGlyph';
import {
  DELETE_WORDS,
  deleteWithUndo,
  useDeletingConversations,
} from './delete-with-undo';
import { listPlace, useListPlace } from './list-place';
import { useLongPress } from './long-press';
import { unusedAndEmpty } from './new-chat';
import {
  CONVERSATION_TYPES,
  groupConversations,
  matchesType,
  shortTime,
  type ConversationType,
} from './conversation-groups';
import { SearchResults } from './SearchConversations';
import { useProjectActions } from '../projects/project-actions';
import { ProjectDot, ProjectMark } from '../projects/ProjectMark';
import { useProjects } from '../projects/projects-store';
import { readFirst } from '../../api/read-place';

type FailedDelete = {
  row: ConversationView;
  command: Command;
  key: string;
  message: string;
  uncertain: boolean;
};
type PendingRecovery = {
  target: string;
  key: string;
  revision: string;
  session: string;
};

const PAGE_SIZE = 100;
/** The rows a screen shows at once, and some more: drawn first, the others of the page right after. */
const FIRST_ROWS = { phone: 20, computer: 40 };
/**
 * A helper's own thread is reached from the chat that started it, as in the
 * sidebar (U12); one whose chat is gone stays listed so it can be found.
 */
function withoutHelpers(rows: readonly ConversationView[]) {
  const present = new Set(rows.map((row) => row.id));
  return rows.filter(
    (row) =>
      !(row.parent_conversation_id && present.has(row.parent_conversation_id)),
  );
}
const RECOVERY_KEY = 'row-bot.conversation-library.pending-delete.v1';
function readPendingRecovery(): PendingRecovery | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(RECOVERY_KEY) || 'null');
    return value &&
      typeof value.target === 'string' &&
      /^[A-Za-z0-9:_-]{1,128}$/.test(value.target) &&
      typeof value.key === 'string' &&
      /^[0-9a-f]{8}-[0-9a-f-]{27,}$/.test(value.key) &&
      typeof value.revision === 'string' &&
      /^[0-9]{1,20}$/.test(value.revision) &&
      typeof value.session === 'string'
      ? value
      : null;
  } catch {
    return null;
  }
}
function writePendingRecovery(value: PendingRecovery) {
  try {
    sessionStorage.setItem(RECOVERY_KEY, JSON.stringify(value));
  } catch {
    // The server's admission receipt still protects the command if tab storage is unavailable.
  }
}
function clearPendingRecovery(key: string) {
  try {
    if (readPendingRecovery()?.key === key)
      sessionStorage.removeItem(RECOVERY_KEY);
  } catch {
    // The library refresh remains the fallback reconciliation path.
  }
}
const TYPE_ICONS: Record<ConversationType, LucideIcon> = {
  all: Layers,
  chat: MessageSquare,
  designer: Palette,
  code: Code2,
  workflow: Workflow,
};
const count = (value: number) =>
  `${value.toLocaleString()} conversation${value === 1 ? '' : 's'}`;
const titleOf = (row: ConversationView) => row.title || 'Untitled conversation';
/** The sidebar's order: pinned first, then Today, Yesterday, … */
const inGroupOrder = (rows: ConversationView[], now: Date) =>
  groupConversations(rows, now).flatMap((group) => group.rows);

export type SingleDeleteOutcome =
  | { status: 'deleted'; notice: string }
  | { status: 'not_stopped' | 'failed' | 'uncertain'; message: string };

/** When the answer to a delete is lost, Row-Bot is asked what became of it. */
const DELETE_CHECKS_MS = [0, 2_000, 6_000];
async function becameOfDelete(
  controller: Pick<ClientController, 'receipt'>,
  key: string,
  cause: unknown,
): Promise<CommandReceipt> {
  const { code } = clientError(cause);
  if (code !== 'network_unavailable' && code !== 'operation_uncertain')
    throw cause;
  for (const pause of DELETE_CHECKS_MS) {
    await new Promise((resolve) => setTimeout(resolve, pause));
    try {
      return await controller.receipt(key);
    } catch (missing) {
      if (clientError(missing).code === 'not_found')
        throw { code: 'network_unavailable' };
    }
  }
  throw { code: 'operation_uncertain' };
}

/**
 * Delete one conversation with the Library's receipt and recovery rules: an
 * unconfirmed outcome is kept for the Library page to check, never retried.
 * The server keeps it restorable for a short while (B343), so the notice that
 * follows can offer Undo (restoreConversation).
 */
/** Undo a delete the server still holds; throws when it is too late. */
export async function restoreConversation(
  controller: Pick<ClientController, 'getSnapshot' | 'command'>,
  row: Pick<ConversationView, 'id' | 'revision'>,
): Promise<void> {
  const session = controller.getSnapshot().handshake?.client_session_id;
  if (!session) throw { code: 'session_expired' };
  const key = crypto.randomUUID();
  await controller.command(
    row.id,
    {
      command_id: key,
      client_session_id: session,
      type: 'conversation.restore',
      expected_revision: row.revision,
      payload: {},
    },
    key,
  );
}

export async function deleteOneConversation(
  controller: Pick<ClientController, 'getSnapshot' | 'command' | 'receipt'>,
  row: Pick<ConversationView, 'id' | 'revision'>,
): Promise<SingleDeleteOutcome> {
  const session = controller.getSnapshot().handshake?.client_session_id;
  if (!session)
    return {
      status: 'failed',
      message: "Row-Bot can't be reached.",
    };
  const key = crypto.randomUUID();
  const command: Command = {
    command_id: key,
    client_session_id: session,
    type: 'conversation.delete',
    expected_revision: row.revision,
    payload: { undo: true },
  };
  writePendingRecovery({
    target: row.id,
    key,
    revision: row.revision,
    session,
  });
  try {
    const receipt = await controller
      .command(row.id, command, key)
      .catch((cause) => becameOfDelete(controller, key, cause));
    clearPendingRecovery(key);
    if (receipt.status !== 'DeleteCompleted')
      return {
        status: 'not_stopped',
        message: 'Running work has not stopped. Stop it, then delete again.',
      };
    const notice =
      receipt.retained_developer_work || receipt.deletion_warnings?.length
        ? receipt.deletion_warnings?.join(' ') ||
          'Developer work with changes was retained.'
        : '';
    return { status: 'deleted', notice };
  } catch (cause) {
    const safe = clientError(cause);
    if (safe.code === 'operation_uncertain')
      return {
        status: 'uncertain',
        message:
          'The deletion outcome is unconfirmed. Open the Library to check it before trying again.',
      };
    clearPendingRecovery(key);
    return {
      status: 'failed',
      message:
        safe.code === 'network_unavailable'
          ? "Row-Bot couldn't be reached."
          : safe.message,
    };
  }
}

/**
 * A chat on the phone (D10): no checkbox. A tap opens it; a long-press, a
 * right-click or the context-menu key opens Pin, Rename and Delete. In
 * select mode a tap ticks it instead.
 */
function PhoneRow({
  row,
  now,
  selecting,
  checked,
  busy,
  onToggle,
  onOpen,
  actions,
  project,
}: {
  row: ConversationView;
  now: Date;
  selecting: boolean;
  checked: boolean;
  busy: boolean;
  onToggle: () => void;
  onOpen: (event: ReactMouseEvent<HTMLAnchorElement>) => void;
  actions: MenuAction[];
  /** The project it is in, when the list shows more than that project. */
  project?: ProjectView;
}) {
  const item = useRef<HTMLLIElement>(null);
  const [pressed, setPressed] = useState(false);
  useLongPress(item, () => setPressed(true), !selecting);
  const title = titleOf(row);
  const date = shortTime(row.updated_at, now);
  const body = (
    <>
      <span className="phone-row-title">{title}</span>
      {row.incognito && <span className="sr-only"> (incognito)</span>}
      {project && (
        <span className="phone-row-project">
          <ProjectDot colour={project.colour} />
          <span className="sr-only">{`, in ${project.name}`}</span>
        </span>
      )}
      {date && (
        <time
          className="phone-row-date"
          dateTime={row.updated_at}
          title={absoluteTime(row.updated_at)}
        >
          {date}
        </time>
      )}
    </>
  );
  return (
    <li
      ref={item}
      className="phone-row"
      data-selected={checked || pressed || undefined}
      onContextMenu={(event) => {
        if (selecting) return;
        event.preventDefault();
        setPressed(true);
      }}
    >
      {selecting ? (
        <button
          type="button"
          className="phone-row-main"
          aria-pressed={checked}
          disabled={busy}
          onClick={onToggle}
        >
          <span className="phone-row-icon" data-checked={checked || undefined}>
            {checked ? (
              <CircleCheck size={20} aria-hidden />
            ) : (
              <Circle size={20} aria-hidden />
            )}
          </span>
          {body}
        </button>
      ) : (
        <Link
          className="phone-row-main"
          to={`/conversations/${encodeURIComponent(row.id)}`}
          onClick={onOpen}
        >
          <span className="phone-row-icon" aria-hidden>
            <ConversationGlyph row={row} size={18} />
          </span>
          {body}
        </Link>
      )}
      {!selecting && (
        // Opened by a long-press or a right-click; out of the tab order,
        // since ⋯ › Select reaches the same actions.
        <Menu
          label={`Actions for ${title}`}
          iconOnly
          variant="ghost"
          className="phone-row-menu"
          tabIndex={-1}
          open={pressed}
          onOpenChange={setPressed}
          actions={actions}
        >
          <MoreHorizontal size={16} aria-hidden />
        </Menu>
      )}
    </li>
  );
}

/**
 * Every conversation: one search for titles and messages, a type filter, and
 * selection by ticking rows, with a bar that stays in view (B270). Bulk Pin
 * and Export run the reviewed conversation actions one by one; deletion is
 * revision-fenced per conversation with receipts. On a phone, ⋯ › Select
 * turns on select mode (`selecting`) in place of checkboxes (D10).
 */
export default function ConversationLibrary({
  initialSelectedId,
  selecting = false,
  onSelectingChange,
  waiting = false,
  onListed,
}: {
  initialSelectedId?: string;
  selecting?: boolean;
  onSelectingChange?: (selecting: boolean) => void;
  /** Holds the chats back a moment, while what stands above them isn't known. */
  waiting?: boolean;
  /** The chats have shown. */
  onListed?: () => void;
}) {
  const { controller, platform, conversationActionsOwner } = useRuntime();
  const phone = usePhone();
  const largeText = useLargeText();
  const deleting = useDeletingConversations();
  // Only the search: token updates elsewhere must not re-render the list.
  const hasSearch = useClientSelector((state) => Boolean(state.search));
  const overlay = useOverlay();
  const projectActions = useProjectActions();
  const navigate = useNavigate();
  // What this window already knows shows at once, then the read's answer replaces it.
  const [known] = useState(() => controller.listedLibrary());
  const [rows, setRows] = useState<ConversationView[] | null>(
    known.rows.length ? known.rows : null,
  );
  // Whether `rows` holds every chat: only then does a count or "nothing here" mean anything.
  const [whole, setWhole] = useState(known.whole);
  const [error, setError] = useState('');
  const [fresh, setFresh] = useState(false);
  // From the first picture on, as the list is read when it opens: a line to refresh it would move the rows.
  const [refreshing, setRefreshing] = useState(true);
  // Back returns to where this visit was left.
  const visit = useLocation().key;
  const [left] = useState(() => listPlace<ConversationType>(visit));
  const [filter, setFilter] = useState<ConversationType>(left?.filter ?? 'all');
  const [page, setPage] = useState(left?.page ?? 0);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<'' | 'delete' | 'bulk'>('');
  const [completed, setCompleted] = useState(0);
  const [notStarted, setNotStarted] = useState(0);
  const [failures, setFailures] = useState<FailedDelete[]>([]);
  const [retainedNotices, setRetainedNotices] = useState<string[]>([]);
  const [pendingRecovery, setPendingRecovery] = useState(readPendingRecovery);
  const [recoveryStatus, setRecoveryStatus] = useState('');
  const [params, setParams] = useSearchParams();
  // One project's chats ('none': chats in no project), from the address so a
  // project's page can open its search here (5.6 P6).
  const project = params.get('project') ?? '';
  const projects = useProjects();
  const scope = project === 'none' ? undefined : projects.byId(project);
  const scopeName = scope
    ? scope.name
    : project === 'none'
      ? 'No project'
      : project
        ? 'A project'
        : 'All projects';
  const [query, setQuery] = useState(() => params.get('q') ?? '');
  // Opened by a project's Search without words: the box is ready to type in.
  const [typeAtOnce] = useState(() => params.get('q') === '');
  // Words a project's page searched for start the search once, then leave the address.
  useEffect(() => {
    if (!params.has('q')) return;
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete('q');
        return next;
      },
      { replace: true },
    );
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const [searchedFor, setSearchedFor] = useState('');
  const [searchError, setSearchError] = useState('');
  const cancel = useRef(false);
  const mounted = useRef(true);
  const running = useRef(false);
  const bulkAbort = useRef<AbortController | null>(null);
  const anchor = useRef<string | null>(null);
  const initialSelection = useRef(Boolean(initialSelectedId));
  const headingId = useId();

  async function refresh(signal?: AbortSignal, opening = false) {
    setError('');
    setFresh(false);
    setRefreshing(true);
    try {
      const result = await controller.readConversationLibrary(
        signal,
        whole
          ? undefined
          : (sofar) => {
              if (mounted.current && !signal?.aborted) setRows(sofar);
            },
      );
      if (!mounted.current) return;
      setRows(result);
      setWhole(true);
      setFresh(true);
      if (initialSelection.current && initialSelectedId) {
        initialSelection.current = false;
        const index = inGroupOrder(
          withoutHelpers(result),
          new Date(),
        ).findIndex((row) => row.id === initialSelectedId);
        setPage(index >= 0 ? Math.floor(index / PAGE_SIZE) : 0);
        setSelected(index >= 0 ? new Set([initialSelectedId]) : new Set());
      } else if (!opening) {
        setPage(0);
      }
      setSelected((previous) => {
        const available = new Set(result.map((row) => row.id));
        return new Set([...previous].filter((id) => available.has(id)));
      });
    } catch (cause) {
      if (!mounted.current || signal?.aborted) return;
      setError(clientError(cause).message);
    } finally {
      if (mounted.current) setRefreshing(false);
    }
  }

  useEffect(() => {
    mounted.current = true;
    const abort = new AbortController();
    void refresh(readFirst(abort.signal), true);
    return () => {
      mounted.current = false;
      cancel.current = true;
      bulkAbort.current?.abort();
      abort.abort();
    };
    // The controller is the stable owner of this mounted library task.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller]);

  // A chat deleted with Undo leaves the list at once; once its Undo ends the
  // list is read again, so one brought back returns.
  const wasDeleting = useRef(deleting);
  useEffect(() => {
    const settled = [...wasDeleting.current].some((id) => !deleting.has(id));
    wasDeleting.current = deleting;
    if (!settled) return;
    controller.readConversationLibrary().then(
      (result) => {
        if (mounted.current) setRows(result);
      },
      () => undefined,
    );
  }, [controller, deleting]);

  const now = new Date();
  const matching = inGroupOrder(
    withoutHelpers(rows ?? []).filter(
      (row) =>
        matchesType(row, filter) &&
        !deleting.has(row.id) &&
        // Never used: nothing to go back to, as in the sidebar.
        !unusedAndEmpty(row, (id) => controller.getDraft(id)) &&
        (!project ||
          (project === 'none' ? !row.project_id : row.project_id === project)),
    ),
    now,
  );
  const visible = matching.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
  // A full page of rows takes a phone longer to draw than anything else here, and one screen of it
  // shows. Search, selection and counts go by every chat, drawn or not.
  const [firstRows] = useState(() =>
    Math.max(FIRST_ROWS[phone ? 'phone' : 'computer'], (left?.rows ?? 0) + 5),
  );
  const everyRow = useDeferredValue(true, false);
  const drawn = everyRow ? visible : visible.slice(0, firstRows);
  const list = useRef<HTMLDivElement>(null);
  const rowsShown = waiting ? 0 : drawn.length;
  useListPlace(list, visit, { filter, page, rows: rowsShown }, left);
  const anyShown = rowsShown > 0;
  useEffect(() => {
    if (anyShown) onListed?.();
  }, [anyShown, onListed]);
  const selectedRows = (rows ?? []).filter((row) => selected.has(row.id));
  const allSelected =
    matching.length > 0 && matching.every((row) => selected.has(row.id));
  const someSelected = matching.some((row) => selected.has(row.id));
  // Ticked chats stay ticked when another project or type is chosen, so the bar says how many aren't in view (U67).
  const hidden =
    selectedRows.length - matching.filter((row) => selected.has(row.id)).length;
  const allPinned =
    selectedRows.length > 0 && selectedRows.every((row) => row.pinned);
  const searching = Boolean(searchedFor) && hasSearch;

  // Asks for the chat on the press itself, not once its page has been drawn.
  // A press that opens a tab or a window of its own leaves this one alone.
  function openNow(event: ReactMouseEvent<HTMLAnchorElement>, id: string) {
    if (
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    // Pressed twice before its page came: one step, so one Back returns here.
    if (event.currentTarget.pathname === window.location.pathname)
      event.preventDefault();
    else void controller.askForConversation(id);
  }

  // A tick toggles one row; Shift extends from the last ticked row to this
  // one, setting the whole range the way this row goes.
  function toggle(id: string, range: boolean) {
    const ids = visible.map((row) => row.id);
    const from = anchor.current ? ids.indexOf(anchor.current) : -1;
    const to = ids.indexOf(id);
    const targets =
      range && from >= 0 && to >= 0
        ? ids.slice(Math.min(from, to), Math.max(from, to) + 1)
        : [id];
    anchor.current = id;
    setSelected((previous) => {
      const next = new Set(previous);
      const on = !previous.has(id);
      for (const target of targets) {
        if (on) next.add(target);
        else next.delete(target);
      }
      return next;
    });
  }

  function toggleAll() {
    setSelected((previous) => {
      const next = new Set(previous);
      for (const row of matching) {
        if (allSelected) next.delete(row.id);
        else next.add(row.id);
      }
      return next;
    });
  }

  async function runSearch(cursor?: string) {
    const text = cursor ? searchedFor : query.trim();
    if (!text) return;
    setSearchError('');
    setSearchedFor(text);
    try {
      await controller.searchLibrary(text, undefined, cursor, project);
    } catch (cause) {
      if (mounted.current) setSearchError(clientError(cause).message);
    }
  }

  // Another project searches again for the same words, from its first page.
  const searchedIn = useRef(project);
  useEffect(() => {
    if (searchedIn.current === project) return;
    searchedIn.current = project;
    if (searchedFor) void runSearch();
  }, [project]); // eslint-disable-line react-hooks/exhaustive-deps

  function chooseProject(value: string) {
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        next.delete('q');
        if (value) next.set('project', value);
        else next.delete('project');
        return next;
      },
      { replace: true },
    );
    setPage(0);
  }

  // Results follow typing after a short pause; Enter searches at once.
  useEffect(() => {
    const text = query.trim();
    if (!text || text === searchedFor) return;
    const timer = setTimeout(() => void runSearch(), 350);
    return () => clearTimeout(timer);
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps

  function clearSearch() {
    setSearchedFor('');
    setSearchError('');
    void controller.searchLibrary('');
  }

  async function bulk(kind: 'pin' | 'markdown' | 'pdf') {
    if (running.current || !selectedRows.length) return;
    const api: ConversationActionsApi = {
      load: controller.conversationActions,
      review: controller.reviewConversationAction,
      execute: controller.executeConversationAction,
    };
    const pinned = !allPinned;
    const targets =
      kind === 'pin'
        ? selectedRows.filter((row) => row.pinned !== pinned)
        : [...selectedRows];
    running.current = true;
    cancel.current = false;
    const abort = new AbortController();
    bulkAbort.current = abort;
    setBusy('bulk');
    const failed: string[] = [];
    let done = 0;
    let saved: SavedFile | null = null;
    try {
      for (const row of targets) {
        if (cancel.current) break;
        const outcome = await runConversationAction(
          api,
          row.id,
          kind === 'pin' ? 'conversation.pin' : 'conversation.export',
          kind === 'pin' ? { pinned } : kind === 'pdf' ? { format: 'pdf' } : {},
          abort.signal,
        );
        const exported =
          outcome.status === 'completed' ? outcome.receipt.export : undefined;
        if (outcome.status !== 'completed' || (kind !== 'pin' && !exported)) {
          failed.push(titleOf(row));
          continue;
        }
        if (exported) {
          const result = await platform
            .save(exported.attachment_ref, exported.file_name)
            .catch((): CapabilityResult<SavedFile> => ({
              status: 'unavailable',
              reason: 'operation_failed',
            }));
          // Cancelling one Save dialog stops the rest.
          if (result.status === 'cancelled') break;
          if (result.status !== 'ok') {
            failed.push(titleOf(row));
            continue;
          }
          saved = result.value;
        }
        done += 1;
      }
    } finally {
      running.current = false;
      bulkAbort.current = null;
    }
    if (!mounted.current) return;
    setBusy('');
    if (kind === 'pin' && done)
      await Promise.all([refresh(), controller.loadMoreConversations(true)]);
    if (!done && !failed.length) return;
    const problems = failed.length
      ? ` ${failed.length} couldn’t be ${kind === 'pin' ? 'changed' : 'exported'}: ${failed.slice(0, 3).join(', ')}${failed.length > 3 ? ` and ${failed.length - 3} more` : ''}.`
      : '';
    const tone = failed.length ? 'warning' : undefined;
    const folder = saved?.kind === 'exports' ? saved : null;
    if (kind === 'pin')
      overlay.notify(
        `${pinned ? 'Pinned' : 'Unpinned'} ${count(done)}.${problems}`,
        tone,
      );
    else if (folder)
      overlay.notify(
        `Saved ${count(done)} to ${folder.folder}.${problems}`,
        tone,
        {
          label: 'Show in folder',
          onAction: () =>
            void folder.reveal().then((shown) => {
              if (!shown)
                overlay.notify(
                  'Row-Bot couldn’t open the Exports folder.',
                  'warning',
                );
            }),
        },
      );
    else
      overlay.notify(
        `${saved?.kind === 'download' ? `Started ${done} download${done === 1 ? '' : 's'}` : `Exported ${count(done)}`}.${problems}`,
        tone,
      );
  }

  async function deleteReviewed(reviewed: ConversationView[]) {
    if (running.current || pendingRecovery) return;
    const session = controller.getSnapshot().handshake?.client_session_id;
    if (!session) {
      setError(
        'The session changed. Reconnect, refresh the library and review again.',
      );
      return;
    }
    running.current = true;
    cancel.current = false;
    setBusy('delete');
    setCompleted(0);
    setNotStarted(0);
    setFailures([]);
    setRetainedNotices([]);
    const failed: FailedDelete[] = [];
    let done = 0;
    try {
      for (const row of reviewed) {
        if (cancel.current) break;
        const key = crypto.randomUUID();
        const command: Command = {
          command_id: key,
          client_session_id: session,
          type: 'conversation.delete',
          expected_revision: row.revision,
          payload: {},
        };
        writePendingRecovery({
          target: row.id,
          key,
          revision: row.revision,
          session,
        });
        try {
          const receipt = await controller.command(row.id, command, key);
          clearPendingRecovery(key);
          if (receipt.status !== 'DeleteCompleted') {
            failed.push({
              row,
              command,
              key,
              message:
                'Running work has not stopped. Refresh and review this conversation again.',
              uncertain: false,
            });
          } else {
            done += 1;
            if (controller.getSnapshot().selectedConversationId === row.id)
              navigate('/');
            controller.forgetConversation(row.id);
            if (
              receipt.retained_developer_work ||
              receipt.deletion_warnings?.length
            ) {
              const detail =
                receipt.deletion_warnings?.join(' ') ||
                'Developer work with changes was retained.';
              if (mounted.current)
                setRetainedNotices((previous) => [
                  ...previous,
                  `${row.title}: ${detail}`,
                ]);
            }
          }
        } catch (cause) {
          const safe = clientError(cause);
          if (safe.code === 'operation_uncertain' && mounted.current)
            setPendingRecovery({
              target: row.id,
              key,
              revision: row.revision,
              session,
            });
          else clearPendingRecovery(key);
          failed.push({
            row,
            command,
            key,
            message: safe.message,
            uncertain: safe.code === 'operation_uncertain',
          });
          if (safe.code === 'operation_uncertain') break;
        }
        if (mounted.current) setCompleted(done);
      }
    } finally {
      running.current = false;
      if (mounted.current) {
        const skipped = reviewed.slice(done + failed.length);
        setNotStarted(skipped.length);
        setFailures(failed);
        setBusy('');
        setSelected(
          new Set([
            ...failed.map(({ row }) => row.id),
            ...skipped.map((row) => row.id),
          ]),
        );
        await Promise.all([refresh(), controller.loadMoreConversations(true)]);
      }
    }
  }

  /** Pin and Unpin one chat: the reviewed command without the dialog, as in the sidebar. */
  async function togglePin(row: ConversationView) {
    const pinned = !row.pinned;
    const outcome = await runConversationAction(
      {
        load: controller.conversationActions,
        review: controller.reviewConversationAction,
        execute: controller.executeConversationAction,
      },
      row.id,
      'conversation.pin',
      { pinned },
      new AbortController().signal,
    );
    if (outcome.status === 'completed')
      await Promise.all([refresh(), controller.loadMoreConversations(true)]);
    else
      overlay.notify(
        outcome.status === 'uncertain'
          ? "Row-Bot couldn't confirm that. Check the list before trying again."
          : `Couldn't ${pinned ? 'pin' : 'unpin'} it. Try again.`,
      );
  }

  /** The sidebar's actions dialog, with the name ready to type over. */
  function openRename(row: ConversationView) {
    const session = conversationActionsOwner?.get()?.get(row.id);
    if (!session) {
      overlay.notify(
        'Conversation actions are unavailable while reviewed actions need attention.',
      );
      return;
    }
    overlay.open(
      conversationActionsDialog(
        row,
        session,
        <ConversationActions
          conversationId={row.id}
          session={session}
          load={controller.conversationActions}
          review={controller.reviewConversationAction}
          execute={controller.executeConversationAction}
          save={platform.save}
          onChanged={() => {
            void refresh();
            void controller.loadMoreConversations(true);
          }}
        />,
      ),
    );
  }

  /** One chat is one confirmation, then it goes at once with Undo (B343). */
  function confirmDelete(row: ConversationView, opener: HTMLElement | null) {
    const title = row.title || 'this conversation';
    overlay.open({
      kind: 'alert',
      title: `Delete '${title}'?`,
      description: DELETE_WORDS,
      confirmLabel: 'Delete conversation',
      returnFocusTo: opener,
      onConfirm: () => {
        if (controller.getSnapshot().selectedConversationId === row.id)
          navigate('/');
        deleteWithUndo(controller, overlay.notify, row);
      },
    });
  }

  const moveChats = (list: ConversationView[], opener: HTMLElement | null) =>
    projectActions.moveChats(
      list.map((row) => ({
        id: row.id,
        title: row.title || 'Untitled conversation',
        project_id: row.project_id,
      })),
      opener,
      () => void refresh(),
    );
  const rowActions = (row: ConversationView): MenuAction[] => [
    {
      label: row.pinned ? 'Unpin' : 'Pin',
      icon: <Pin size={16} />,
      onSelect: () => void togglePin(row),
    },
    {
      label: 'Rename',
      icon: <PencilLine size={16} />,
      onSelect: () => openRename(row),
    },
    ...(row.incognito
      ? []
      : [
          {
            label: 'Move to project…',
            icon: <FolderInput size={16} />,
            onSelect: (opener: HTMLButtonElement | null) =>
              moveChats([row], opener),
          },
        ]),
    {
      label: 'Delete…',
      icon: <Trash2 size={16} />,
      danger: true,
      onSelect: (opener) => confirmDelete(row, opener),
    },
  ];

  function reviewDelete(opener: HTMLElement) {
    if (!selectedRows.length || busy || !fresh || pendingRecovery) return;
    const reviewed = [...selectedRows];
    overlay.open({
      kind: 'alert',
      title: `Delete ${reviewed.length} conversation${reviewed.length === 1 ? '' : 's'}?`,
      description:
        "This deletes their messages and attachments, and stops anything still running in them. Designs and code folders they used stay. You can't undo this.",
      content: (
        <p>
          Selected:{' '}
          {reviewed
            .slice(0, 5)
            .map((row) => row.title)
            .join(', ')}
          {reviewed.length > 5 ? ` and ${reviewed.length - 5} more` : ''}.
        </p>
      ),
      confirmLabel: `Delete ${reviewed.length} conversation${reviewed.length === 1 ? '' : 's'}`,
      returnFocusTo: opener,
      onConfirm: () => void deleteReviewed(reviewed),
    });
  }

  async function retryUncertain() {
    if (running.current) return;
    running.current = true;
    cancel.current = false;
    setBusy('delete');
    const remaining: FailedDelete[] = [];
    try {
      for (const item of failures) {
        if (!item.uncertain || cancel.current) {
          remaining.push(item);
          continue;
        }
        try {
          const receipt = await controller.retryCommand(
            item.row.id,
            item.command,
            item.key,
          );
          if (receipt.status !== 'DeleteCompleted') {
            clearPendingRecovery(item.key);
            setPendingRecovery(null);
            remaining.push({
              ...item,
              uncertain: false,
              message: 'Deletion is still blocked. Refresh and review again.',
            });
          } else {
            clearPendingRecovery(item.key);
            setPendingRecovery(null);
            setCompleted((value) => value + 1);
            if (
              receipt.retained_developer_work ||
              receipt.deletion_warnings?.length
            ) {
              const detail =
                receipt.deletion_warnings?.join(' ') ||
                'Developer work with changes was retained.';
              setRetainedNotices((previous) => [
                ...previous,
                `${item.row.title}: ${detail}`,
              ]);
            }
            if (controller.getSnapshot().selectedConversationId === item.row.id)
              navigate('/');
          }
        } catch (cause) {
          const safe = clientError(cause);
          if (safe.code !== 'operation_uncertain') {
            clearPendingRecovery(item.key);
            setPendingRecovery(null);
          }
          remaining.push({
            ...item,
            message: safe.message,
            uncertain: safe.code === 'operation_uncertain',
          });
        }
      }
    } finally {
      running.current = false;
      if (mounted.current) {
        setFailures(remaining);
        setBusy('');
        setSelected(new Set(remaining.map(({ row }) => row.id)));
        await Promise.all([refresh(), controller.loadMoreConversations(true)]);
      }
    }
  }

  async function checkOriginalReceipt() {
    if (!pendingRecovery || busy) return;
    if (
      pendingRecovery.session !==
      controller.getSnapshot().handshake?.client_session_id
    ) {
      setRecoveryStatus(
        'The session changed. Refresh the library and review only conversations still present.',
      );
      return;
    }
    try {
      const receipt = await controller.receipt(pendingRecovery.key);
      if (receipt.status === 'admitting' || receipt.status === 'accepted') {
        setRecoveryStatus(
          'The earlier deletion is still running. Check again.',
        );
        return;
      }
      if (receipt.status === 'DeleteCompleted')
        setRecoveryStatus(
          'The earlier deletion completed. The library has been refreshed.',
        );
      else
        setRecoveryStatus(
          'The earlier deletion did not complete. Refresh and review the remaining conversation.',
        );
      clearPendingRecovery(pendingRecovery.key);
      setPendingRecovery(null);
      await Promise.all([refresh(), controller.loadMoreConversations(true)]);
    } catch (cause) {
      setRecoveryStatus(
        `${clientError(cause).message} Check again or refresh the library before reviewing what remains.`,
      );
    }
  }

  async function reconcileFromLibrary() {
    if (!pendingRecovery || busy) return;
    setFresh(false);
    setRefreshing(true);
    try {
      const current = await controller.readConversationLibrary();
      if (!mounted.current) return;
      setRows(current);
      setPage(0);
      setRecoveryStatus(
        current.some((row) => row.id === pendingRecovery.target)
          ? 'The conversation is still present. Review its current state before retrying.'
          : 'The conversation is absent from the current library.',
      );
      clearPendingRecovery(pendingRecovery.key);
      setPendingRecovery(null);
      setSelected(new Set());
      setFresh(true);
      await controller.loadMoreConversations(true);
    } catch (cause) {
      if (mounted.current) setError(clientError(cause).message);
    } finally {
      if (mounted.current) setRefreshing(false);
    }
  }

  const pages = Math.ceil(matching.length / PAGE_SIZE);
  const showBar = phone ? selecting : selected.size > 0;
  const none = !selectedRows.length;
  const bulkActions = (
    <>
      <IconButton
        label={allPinned ? 'Unpin' : 'Pin'}
        disabled={Boolean(busy) || none}
        onClick={() => void bulk('pin')}
      >
        <Pin size={16} aria-hidden />
      </IconButton>
      {phone && selectedRows.length === 1 && (
        <IconButton
          label="Rename"
          disabled={Boolean(busy)}
          onClick={() => openRename(selectedRows[0])}
        >
          <PencilLine size={16} aria-hidden />
        </IconButton>
      )}
      <IconButton
        label="Move to project…"
        disabled={
          Boolean(busy) || none || selectedRows.every((row) => row.incognito)
        }
        onClick={(event) =>
          moveChats(
            selectedRows.filter((row) => !row.incognito),
            event.currentTarget,
          )
        }
      >
        <FolderInput size={16} aria-hidden />
      </IconButton>
      <Menu
        label="Export"
        hint="Export as Markdown or PDF"
        iconOnly
        variant="ghost"
        className="icon-action icon-action-md"
        disabled={Boolean(busy) || none}
        actions={[
          {
            label: 'Markdown',
            icon: <FileText size={16} />,
            onSelect: () => void bulk('markdown'),
          },
          {
            label: 'PDF',
            icon: <FileDown size={16} />,
            onSelect: () => void bulk('pdf'),
          },
        ]}
      >
        <Download size={16} aria-hidden />
      </Menu>
      <IconButton
        label="Delete…"
        variant="danger"
        disabled={Boolean(busy) || !fresh || !!pendingRecovery || none}
        onClick={(event) => reviewDelete(event.currentTarget)}
      >
        <Trash2 size={16} aria-hidden />
      </IconButton>
    </>
  );
  // The project filter (5.6 P6): every chat, chats in no project, or one
  // project's, archived ones marked. A computer shows it as a menu button with
  // the chosen project's name; a phone as a button beside the search (P11).
  const offerProjects =
    Boolean(project) || projects.projects.length + projects.archived.length > 0;
  const projectFilter: MenuAction[] = [
    {
      label: 'All projects',
      icon: <Layers size={16} />,
      selected: !project,
      onSelect: () => chooseProject(''),
    },
    {
      label: 'No project',
      icon: <FolderMinus size={16} />,
      selected: project === 'none',
      onSelect: () => chooseProject('none'),
    },
    ...[...projects.projects, ...projects.archived].map((item, index) => ({
      label: item.archived ? `${item.name} (archived)` : item.name,
      icon: <ProjectDot colour={item.colour} />,
      selected: project === item.id,
      separatorBefore: index === 0,
      onSelect: () => chooseProject(item.id),
    })),
  ];
  const search = (
    <form
      className="library-search"
      role="search"
      onSubmit={(event) => {
        event.preventDefault();
        void runSearch();
      }}
    >
      <Search size={16} aria-hidden />
      <Input
        type="search"
        aria-label={
          scope ? `Search ${scope.name}` : 'Search titles and messages'
        }
        placeholder={
          largeText
            ? 'Search'
            : scope
              ? `Search ${scope.name}`
              : 'Search titles and messages'
        }
        autoFocus={typeAtOnce}
        value={query}
        maxLength={200}
        onChange={(event) => {
          setQuery(event.target.value);
          if (!event.target.value.trim() && searchedFor) clearSearch();
        }}
      />
    </form>
  );
  return (
    <section
      className="conversation-library"
      aria-label="Conversation library"
      onKeyDown={(event) => {
        // Esc clears the selection, but not from the search field or from a
        // menu opened here (its portal is outside this section).
        const target = event.target as HTMLElement;
        if (
          event.key !== 'Escape' ||
          !selected.size ||
          busy ||
          !event.currentTarget.contains(target) ||
          (target instanceof HTMLInputElement && target.type !== 'checkbox')
        )
          return;
        event.preventDefault();
        setSelected(new Set());
      }}
    >
      <div className="library-toolbar">
        {/* On a phone the search keeps one place, so the projects arriving
            never move a field being typed in. */}
        {phone ? (
          <div className="phone-library-search">
            {search}
            {offerProjects && (
              <Menu
                label={`Project: ${scopeName}`}
                hint="Show one project's chats"
                iconOnly
                variant="secondary"
                className="icon-action icon-action-md"
                actions={projectFilter}
              >
                <ListFilter size={20} aria-hidden />
              </Menu>
            )}
          </div>
        ) : (
          search
        )}
        {/* A phone's chosen filter says its name; Refresh is in its ⋯. */}
        <Segmented
          size="sm"
          className={phone ? 'phone-chips' : 'library-types'}
          label="Conversation type"
          value={filter}
          onChange={(value) => {
            setFilter(value);
            setPage(0);
          }}
          options={CONVERSATION_TYPES.map((option) => {
            const Icon = TYPE_ICONS[option.value];
            return {
              value: option.value,
              label: option.label,
              icon: <Icon size={phone ? 18 : 15} aria-hidden />,
            };
          })}
        />
        {!phone && offerProjects && (
          <Menu
            label={`Project: ${scopeName}`}
            className="library-project"
            actions={projectFilter}
          >
            {scope ? (
              <ProjectDot colour={scope.colour} />
            ) : project === 'none' ? (
              <FolderMinus size={15} aria-hidden />
            ) : (
              <Layers size={15} aria-hidden />
            )}
            <span className="library-project-name">{scopeName}</span>
          </Menu>
        )}
        {!phone && (
          <IconButton
            label="Refresh library"
            disabled={Boolean(busy) || refreshing}
            onClick={() => void refresh()}
          >
            <RefreshCw size={16} aria-hidden />
          </IconButton>
        )}
      </div>
      {phone && project && (
        <p className="library-scope">
          {scope && <ProjectMark project={scope} />}
          <span>{scope ? `In ${scope.name}` : scopeName}</span>
          <IconButton
            size="sm"
            label="Show every chat"
            onClick={() => chooseProject('')}
          >
            <X size={16} aria-hidden />
          </IconButton>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {searchError && <p role="alert">{searchError}</p>}
      {pendingRecovery && (
        <div role="status">
          <p>
            An earlier deletion has an uncertain result. Check its original
            receipt or reconcile the current library before another batch.
          </p>
          <Button
            disabled={Boolean(busy)}
            onClick={() => void checkOriginalReceipt()}
          >
            Check deletion
          </Button>
          <Button
            disabled={Boolean(busy) || refreshing}
            onClick={() => void reconcileFromLibrary()}
          >
            Reconcile current library
          </Button>
        </div>
      )}
      {recoveryStatus && <p role="status">{recoveryStatus}</p>}
      {rows && !fresh && !refreshing && (
        <p role="status">Refresh the library before reviewing deletion.</p>
      )}
      {searching ? (
        <div className="library-search-results">
          <SearchResults
            words={searchedFor}
            onContinue={(cursor) => void runSearch(cursor)}
          />
        </div>
      ) : !rows ? (
        error && !refreshing ? (
          <Button onClick={() => void refresh()}>Retry library</Button>
        ) : (
          <>
            {/* The summary's line, so the rows arrive without moving the page. */}
            <div className="library-bar">
              {!phone && (
                <p className="library-summary">Loading conversations…</p>
              )}
            </div>
            <ListSkeleton
              label="Loading all conversations"
              rows={phone ? 9 : 14}
              className="library-list-loading"
            />
          </>
        )
      ) : (
        <>
          <div className="library-bar" data-selecting={showBar || undefined}>
            {phone ? (
              showBar && (
                <Toolbar
                  label="Selected conversations"
                  className="library-selection"
                >
                  <IconButton
                    label="Done"
                    disabled={Boolean(busy)}
                    onClick={() => {
                      setSelected(new Set());
                      onSelectingChange?.(false);
                    }}
                  >
                    <X size={18} aria-hidden />
                  </IconButton>
                  <span className="library-count" aria-live="polite">
                    {selected.size
                      ? `${selected.size.toLocaleString()} selected`
                      : 'Tap chats to select'}
                    {hidden > 0 && (
                      <>
                        <span className="visually-hidden">, </span>
                        <small>{hidden.toLocaleString()} hidden</small>
                      </>
                    )}
                  </span>
                  <span className="library-bar-spacer" />
                  {bulkActions}
                </Toolbar>
              )
            ) : selected.size > 0 ? (
              <Toolbar
                label="Selected conversations"
                className="library-selection"
              >
                <label className="library-check-all">
                  <input
                    type="checkbox"
                    aria-label={`Select all ${matching.length.toLocaleString()} in this filter`}
                    checked={allSelected}
                    ref={(element) => {
                      if (element)
                        element.indeterminate = someSelected && !allSelected;
                    }}
                    disabled={Boolean(busy) || matching.length === 0}
                    onChange={toggleAll}
                  />
                </label>
                <span className="library-count" aria-live="polite">
                  {`${selected.size.toLocaleString()} selected${hidden ? ` · ${hidden.toLocaleString()} hidden by the filter` : ''}`}
                </span>
                <ToolbarSeparator />
                {bulkActions}
                <span className="library-bar-spacer" />
                <IconButton
                  label="Clear selection"
                  shortcut="Escape"
                  disabled={Boolean(busy)}
                  onClick={() => setSelected(new Set())}
                >
                  <X size={16} aria-hidden />
                </IconButton>
              </Toolbar>
            ) : (
              <p className="library-summary">
                {whole
                  ? `${count(matching.length)} · newest first`
                  : 'Loading conversations…'}
              </p>
            )}
          </div>
          {busy === 'delete' && (
            <Button
              onClick={() => {
                cancel.current = true;
              }}
            >
              Stop after current deletion
            </Button>
          )}
          {(completed > 0 || failures.length > 0 || notStarted > 0) && (
            <div role="status">
              {completed} deleted; {failures.length} need review; {notStarted}{' '}
              not started.
              {failures.length > 0 && (
                <ul>
                  {failures.map((item) => (
                    <li key={item.row.id}>
                      {item.row.title}: {item.message}
                    </li>
                  ))}
                </ul>
              )}
              {failures.some((item) => item.uncertain) && (
                <Button
                  disabled={Boolean(busy)}
                  onClick={() => void retryUncertain()}
                >
                  Retry uncertain deletions
                </Button>
              )}
              {retainedNotices.length > 0 && (
                <div>
                  <p>Retained work and cleanup warnings:</p>
                  <ul>
                    {retainedNotices.map((notice) => (
                      <li key={notice}>{notice}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
          {waiting || (matching.length === 0 && !whole) ? (
            <ListSkeleton
              label="Loading all conversations"
              rows={phone ? 9 : 14}
              className="library-list-loading"
            />
          ) : matching.length === 0 ? (
            <p>
              {filter !== 'all'
                ? 'Nothing in this filter.'
                : project && project !== 'none'
                  ? 'No chats in this project yet.'
                  : 'No chats yet.'}
            </p>
          ) : (
            <div
              ref={list}
              className={phone ? 'phone-chat-list' : 'library-list'}
              data-selecting={showBar || undefined}
            >
              {groupConversations(drawn, now).map((group) => (
                <Fragment key={group.id}>
                  <h2 id={`${headingId}-${group.id}`} className="library-group">
                    {group.label}
                  </h2>
                  <ul aria-labelledby={`${headingId}-${group.id}`}>
                    {group.rows.map((row) => {
                      if (phone)
                        return (
                          <PhoneRow
                            key={row.id}
                            row={row}
                            now={now}
                            selecting={selecting}
                            checked={selected.has(row.id)}
                            busy={Boolean(busy)}
                            onToggle={() => toggle(row.id, false)}
                            onOpen={(event) => openNow(event, row.id)}
                            actions={rowActions(row)}
                            project={
                              row.project_id !== project
                                ? projects.byId(row.project_id)
                                : undefined
                            }
                          />
                        );
                      const title = titleOf(row);
                      const date = shortTime(row.updated_at, now);
                      const checked = selected.has(row.id);
                      const rowProject =
                        row.project_id !== project
                          ? projects.byId(row.project_id)
                          : undefined;
                      return (
                        <li
                          key={row.id}
                          className="library-row"
                          data-selected={checked || undefined}
                        >
                          {/* The label is the 44 px touch target. */}
                          <label className="library-check">
                            <input
                              type="checkbox"
                              aria-label={`Select ${title}`}
                              checked={checked}
                              disabled={Boolean(busy)}
                              onChange={(event) =>
                                toggle(
                                  row.id,
                                  Boolean(
                                    (event.nativeEvent as MouseEvent).shiftKey,
                                  ),
                                )
                              }
                            />
                          </label>
                          <span className="library-type" aria-hidden>
                            <ConversationGlyph row={row} />
                          </span>
                          <Link
                            className="library-row-link"
                            to={`/conversations/${encodeURIComponent(row.id)}`}
                            onClick={(event) => openNow(event, row.id)}
                            onKeyDown={(event) => {
                              // Space ticks the focused row (Enter opens it).
                              if (event.key !== ' ' || busy) return;
                              event.preventDefault();
                              toggle(row.id, event.shiftKey);
                            }}
                          >
                            <span className="library-row-title">{title}</span>
                            {row.incognito && (
                              <span className="sr-only"> (incognito)</span>
                            )}
                            {rowProject && (
                              <span className="library-row-project">
                                <ProjectDot colour={rowProject.colour} />
                                <span aria-hidden>{rowProject.name}</span>
                                <span className="sr-only">{`, in ${rowProject.name}`}</span>
                              </span>
                            )}
                            {date && (
                              <time
                                className="library-row-date"
                                dateTime={row.updated_at}
                                title={absoluteTime(row.updated_at)}
                              >
                                {date}
                              </time>
                            )}
                          </Link>
                        </li>
                      );
                    })}
                  </ul>
                </Fragment>
              ))}
            </div>
          )}
          {pages > 1 && (
            <div
              className="library-pages"
              role="group"
              aria-label="Library pages"
            >
              <IconButton
                label="Previous rows"
                disabled={page === 0 || Boolean(busy)}
                onClick={() => setPage((value) => value - 1)}
              >
                <ChevronLeft size={16} aria-hidden />
              </IconButton>
              <span>
                Page {page + 1} of {pages}
              </span>
              <IconButton
                label="Next rows"
                disabled={page + 1 >= pages || Boolean(busy)}
                onClick={() => setPage((value) => value + 1)}
              >
                <ChevronRight size={16} aria-hidden />
              </IconButton>
            </div>
          )}
        </>
      )}
    </section>
  );
}
