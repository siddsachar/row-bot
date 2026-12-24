import { BrowserSites } from '../browser/BrowserSites';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  Brain,
  AtSign,
  BarChart3,
  BookOpen,
  AppWindow,
  ExternalLink,
  Calculator,
  CalendarClock,
  CheckCircle2,
  ChevronRight,
  Circle,
  Cloud,
  Download,
  CloudSun,
  Files,
  Folder,
  FolderOpen,
  GitBranch,
  Globe2,
  HardDrive,
  Code2,
  Hammer,
  Import,
  Laptop,
  Lightbulb,
  ListChecks,
  Mail,
  Mic,
  MonitorCog,
  MoonStar,
  MousePointerClick,
  Network,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Search,
  ShieldCheck,
  ShieldQuestion,
  Smartphone,
  SquarePen,
  SquareTerminal,
  Square,
  Star,
  Play,
  GraduationCap,
  Sigma,
  Power,
  Plus,
  Trash2,
  Unlink,
  Volume2,
  Wand2,
  Wrench,
} from 'lucide-react';
import {
  Fragment,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
  type ComponentType,
  type ReactNode,
  type RefObject,
} from 'react';
import { clientError, cutShort } from '../../api/errors';
import { useWakeWordAvailable } from '../voice/WakeWord';
import { announceWakeWord } from '../voice/wake-word';
import { usePlace, type PlaceWords } from '../../api/place';
import { useSmallServer } from '../../api/server-memory';
import { webPage } from '../shell/hosted-links';
import { RuntimeContext } from '../../runtime';
import SpeechModels, { useSpeechModels } from '../voice/SpeechModels';
import { DeviceSettings, HotkeySetting } from '../voice/VoiceDevices';
import SayToRunList from '../voice/SayToRunList';
import { appPwaClient } from '../../pwa/client';
import type { ClientPlatform } from '../../platform';
import { writeClipboardText } from '../../platform/clipboard';
import { ModalTask, useNotify } from '../../ui/overlays';
import { usePhone } from '../../ui/on-your-computer';
import ConnectedUpdateControls from './UpdateControls';
import ConnectedMigrationControls from './MigrationControls';
import ConnectedDataBackup from './DataBackup';
import ConnectedGitHubAccess, {
  type GitHubAccess,
} from './GitHubAccessControls';
import ConnectedAccountAuth, {
  type AccountAuth,
  type GoogleProducts,
} from './AccountAuthControls';
import { ConnectSheet, type ConnectStep } from './ConnectSheet';
import ComposioOffer from './ComposioOffer';
import { DownloadProgress, useSettingsDownload } from './SettingsDownload';
import { sizeWords } from '../local-runtime/words';
import { ACCOUNT_LINKS, OUTLOOK_PERMISSIONS } from './connect-guides';
import type {
  AccountAuthSnapshot,
  DocumentRuntimeStatus,
  SettingsDownloadsView,
  SettingsMutationReceipt,
  SettingsMutationRequest,
  SettingsMutationReview,
  SettingsSnapshot,
  TrackerEntryPage,
} from '../../api/types';
import { useWorkspaceActions } from '../shell/workspace-actions';
import { favouritesFirst, modelRefName } from '../shell/model-choices';
import {
  Button,
  Disclosure,
  EntityList,
  EntityRow,
  Field,
  Hint,
  IconButton,
  Input,
  Menu,
  Segmented,
  Select,
  StatusDot,
  Toggle,
  type SegmentedOption,
  type Tone,
} from '../../ui/primitives';
import {
  absoluteTime,
  credentialSourceLabel,
  humanizeToken,
  maskedTail,
  parseTimestamp,
  relativeTime,
} from '../../ui/format';
import {
  DangerAction,
  SettingsAdvanced,
  SettingsDangerZone,
  SettingsGroup,
  SettingsItem,
  SettingsStatus,
  SettingsSummary,
  StatusLine,
  SummaryChip,
} from './anatomy';

type Icon = ComponentType<{ size?: number; 'aria-hidden'?: boolean }>;
export type SettingsPage = SettingsMutationRequest['page'];
export type SettingsValue = SettingsMutationRequest['value'];
export class SettingsDraftOwner {
  private readonly values = new Map<string, SettingsValue>();

  has(page: SettingsPage, field: string) {
    return this.values.has(`${page}:${field}`);
  }

  read(page: SettingsPage, field: string) {
    const value = this.values.get(`${page}:${field}`);
    return Array.isArray(value) ? [...value] : value;
  }

  write(page: SettingsPage, field: string, value: SettingsValue) {
    this.values.set(
      `${page}:${field}`,
      Array.isArray(value) ? [...value] : value,
    );
  }

  discard(page: SettingsPage, field: string) {
    this.values.delete(`${page}:${field}`);
  }

  clear() {
    this.values.clear();
  }
}
export type SettingsMutationIO = {
  revision: string;
  page: SettingsPage;
  sessionId?: string;
  review: (
    request: SettingsMutationRequest,
    signal?: AbortSignal,
  ) => Promise<SettingsMutationReview>;
  execute: (
    request: SettingsMutationRequest,
    review: SettingsMutationReview,
    commandId: string,
    signal?: AbortSignal,
  ) => Promise<SettingsMutationReceipt>;
  receipt: (
    commandId: string,
    signal?: AbortSignal,
  ) => Promise<SettingsMutationReceipt>;
  refreshSnapshot?: () => Promise<SettingsSnapshot>;
  /** How big the downloads behind Install buttons are, and how far. */
  downloads?: (
    signal?: AbortSignal,
  ) => Promise<SettingsDownloadsView | undefined>;
  drafts: SettingsDraftOwner;
  onSnapshot: (snapshot: SettingsSnapshot) => void;
  /** Saved defaults for this page's fields, when the server reports them. */
  defaults?: Partial<Record<string, SettingsValue>>;
};
export type SettingsFolderGrant = {
  status: 'selected' | 'cancelled' | 'unavailable';
  grant_id?: string | null;
  name?: string | null;
};
export type SettingsFolderPicker = (
  signal?: AbortSignal,
) => Promise<SettingsFolderGrant>;

function StateChip({
  active,
  children,
  warning = false,
}: {
  active?: boolean | null;
  children: ReactNode;
  warning?: boolean;
}) {
  return (
    <span
      className={`status-chip ${active ? 'success' : warning ? 'warning' : ''}`}
    >
      {children}
    </span>
  );
}

function Section({
  title,
  description,
  icon: Icon,
  tone = '',
  anchor,
  children,
}: {
  title: string;
  description: string;
  icon: Icon;
  tone?: 'warning' | 'danger' | '';
  /** Row-search target; defaults to the title as a slug. */
  anchor?: string;
  children: ReactNode;
}) {
  const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  const id = `settings-snapshot-${slug}`;
  return (
    <section
      className={`settings-snapshot-section stack ${tone ? `is-${tone}` : ''}`}
      aria-labelledby={id}
      data-setting-anchor={anchor ?? slug}
    >
      <header className="settings-snapshot-heading">
        <Icon size={18} aria-hidden />
        <div>
          <h3 id={id}>{title}</h3>
          <p>{description}</p>
        </div>
      </header>
      {children}
    </section>
  );
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="settings-fact">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
function Facts({ children }: { children: ReactNode }) {
  return <dl className="settings-facts">{children}</dl>;
}
function VoiceModelRow({
  title,
  description,
  status,
  ready,
  action,
  note,
}: {
  title: string;
  description: string;
  status: string;
  ready?: boolean;
  action?: ReactNode;
  note?: ReactNode;
}) {
  return (
    <SettingsItem
      label={title}
      help={description}
      icon={<Mic size={16} aria-hidden />}
      tone="neutral"
      bind={false}
      status={
        <StatusLine
          tone={ready ? 'success' : ready === false ? 'warning' : undefined}
        >
          {status}
        </StatusLine>
      }
      control={action}
    >
      {note}
    </SettingsItem>
  );
}

/** Remove one downloaded voice model (S10): an icon, then a confirm, so its space comes back. */
function RemoveVoiceModel({
  mutation,
  field,
  name,
}: {
  mutation: SettingsMutationIO;
  field: string;
  name: string;
}) {
  return (
    <ReviewedSettingsAction
      mutation={mutation}
      field={field}
      label={`Remove ${name}`}
      description=""
      variant="danger"
      presentation="icon"
      icon={<Trash2 size={16} aria-hidden />}
      confirm={`This deletes Row-Bot's copy of ${name}. You can download it again later.`}
    />
  );
}

function savedStateLabel(value: string | null | undefined) {
  if (!value || value === 'cached_unknown' || value === 'not_checked')
    return 'Not checked';
  return value
    .replaceAll('_', ' ')
    .replace(/(^|\s)\S/g, (letter) => letter.toUpperCase());
}
function formattedDateTime(value: string | null) {
  if (!value) return 'Never';
  const date = parseTimestamp(value);
  if (!date) return value;
  return new Intl.DateTimeFormat('en-US', {
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}
function versionLabel(value: string) {
  return value.toLowerCase().startsWith('v') ? value : `v${value}`;
}
const operationLabels: Record<string, string> = {
  read_file: 'Read files',
  list_directory: 'List folders',
  file_search: 'Search files',
  write_file: 'Write files',
  copy_file: 'Copy files',
  export_to_pdf: 'Export to PDF',
  move_file: 'Move files',
  file_delete: 'Delete files',
  search_gmail: 'Search email',
  get_gmail_message: 'Read message',
  get_gmail_thread: 'Read thread',
  create_gmail_draft: 'Create draft',
  send_gmail_message: 'Send email',
  get_current_datetime: 'Current date and time',
  search_events: 'Search events',
  create_calendar_event: 'Create event',
  create_calendar_events: 'Create multiple events',
  update_calendar_event: 'Update event',
  delete_calendar_event: 'Delete event',
  drive_search_files: 'Search files',
  drive_read_file: 'Read file',
  drive_create_file: 'Create file',
  drive_share_file: 'Share file',
  drive_trash_file: 'Move file to the bin',
  docs_read: 'Read document',
  docs_append_text: 'Add text',
  docs_replace_text: 'Replace text',
  sheets_get_values: 'Read cells',
  sheets_update_values: 'Change cells',
  sheets_append_rows: 'Add rows',
  tasks_list: 'List tasks',
  tasks_list_lists: 'List task lists',
  tasks_create: 'Add task',
  tasks_complete: 'Complete task',
  tasks_delete: 'Delete task',
  x_search: 'Search posts',
  x_read_tweet: 'Read post',
  x_timeline: 'Home timeline',
  x_mentions: 'Mentions',
  x_user_info: 'User information',
  x_post_tweet: 'Create post',
  x_reply: 'Reply',
  x_quote: 'Quote post',
  x_delete_tweet: 'Delete post',
  x_like: 'Like',
  x_unlike: 'Remove like',
  x_repost: 'Repost',
  x_unrepost: 'Undo repost',
  x_bookmark: 'Bookmark',
  x_unbookmark: 'Remove bookmark',
};
const utilityPresentation: Record<
  string,
  { label: string; description: string | ((place: PlaceWords) => string) }
> = {
  task: {
    label: 'Tasks',
    description: 'Create and manage scheduled or one-off tasks.',
  },
  url_reader: {
    label: 'URL Reader',
    description: 'Read explicitly requested web pages.',
  },
  calculator: {
    label: 'Calculator',
    description: 'Evaluate calculations locally.',
  },
  weather: {
    label: 'Weather',
    description: 'Look up weather when explicitly requested.',
  },
  chart: { label: 'Charts', description: 'Create charts from supplied data.' },
  system_info: {
    label: 'System Info',
    description: (place) =>
      place.kind === 'this_computer'
        ? 'Reports this computer’s system, memory, disk, network and battery.'
        : `Reports the system, memory, disk, network and battery of ${place.noun}.`,
  },
  conversation_search: {
    label: 'Conversation Search',
    description: 'Search saved conversations.',
  },
  custom_tool_builder: {
    label: 'Custom Tool Builder',
    description: 'Build local tools.',
  },
};
function operationLabel(value: string) {
  return operationLabels[value] ?? savedStateLabel(value);
}
function sameValue(left: SettingsValue, right: SettingsValue) {
  return JSON.stringify(left) === JSON.stringify(right);
}

type RowLook = Pick<
  Parameters<typeof SettingsItem>[0],
  'icon' | 'tone' | 'off' | 'sub' | 'bind' | 'status' | 'trailing'
> & {
  /** Full-width content under the row (a preview line, a list). */
  extra?: ReactNode;
};

export function SavedSetting({
  mutation,
  field,
  label,
  value,
  hint,
  validate,
  confirm,
  group = false,
  commit = 'change',
  layout = 'row',
  row,
  savedMessage,
  onDraftChange,
  resettable = true,
  children,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: SettingsValue;
  hint?: ReactNode;
  group?: boolean;
  /** False: no "changed" dot or Reset (a row whose own action is the way back). */
  resettable?: boolean;
  /**
   * When a change saves (decision 19): "change" at once (choices, switches),
   * "blur" when the field is left or Enter is pressed (text, numbers),
   * "explicit" with its own Save (write-only secrets).
   */
  commit?: 'change' | 'blur' | 'explicit';
  /**
   * A settings row (B258): "row" puts the control beside its label, "inline"
   * keeps it there on a phone (switches), "stack" below it; "bare" shows only
   * the control (its own accessible name) inside a row that names it.
   */
  layout?: 'row' | 'inline' | 'stack' | 'bare';
  /** The row's icon, status line and extra actions. */
  row?: RowLook;
  /** The floating notice after a save; "<label> saved" by default. */
  savedMessage?: (value: SettingsValue) => string;
  validate?: (value: SettingsValue) => string;
  /** An outward choice asks first (decision 19): the question, or ''. */
  confirm?: (value: SettingsValue) => string;
  onDraftChange?: (value: SettingsValue) => void;
  children: (state: {
    value: SettingsValue;
    setValue: (value: SettingsValue) => void;
    disabled: boolean;
  }) => ReactNode;
}) {
  const notify = useNotify();
  const [draft, setDraft] = useState<SettingsValue>(() =>
    mutation.drafts.has(mutation.page, field)
      ? (mutation.drafts.read(mutation.page, field) as SettingsValue)
      : value,
  );
  const [busy, setBusy] = useState<'review' | 'save' | ''>('');
  const [pendingCommand, setPendingCommand] = useState('');
  const [error, setError] = useState('');
  // Receipt and action messages stay by the control; a plain save is
  // confirmed by the floating notice ("Name saved · Undo", B258).
  const [notice, setNotice] = useState('');
  const [asking, setAsking] = useState<{
    value: SettingsValue;
    question: string;
  } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const running = useRef(false);
  // "Settings changed after you opened them": the next save (Retry) reads them again first and makes the
  // change on what is saved now (L-6). Sent with the old revision it could only fail again.
  const stale = useRef(false);
  const dirty = !sameValue(draft, value);
  // Actions dressed as fields (verify a path, grant a folder) and secrets
  // have nothing to go back to.
  const undoable =
    commit !== 'explicit' &&
    !field.endsWith('_verify') &&
    field !== 'workspace.folder_grant';
  const defaultValue = mutation.defaults?.[field];
  const modified =
    resettable && defaultValue !== undefined && !sameValue(value, defaultValue);

  // The saved value the draft started from. A draft still equal to it was
  // never edited here, so when the saved value changes elsewhere (another
  // device, Start from defaults) the control shows the new one.
  const seed = useRef<SettingsValue>(value);
  useEffect(() => {
    if (busy) return;
    if (!dirty) mutation.drafts.discard(mutation.page, field);
    else if (!sameValue(draft, seed.current)) return; // An edit in progress.
    seed.current = value;
    setDraft(value);
  }, [busy, dirty, draft, field, mutation.drafts, mutation.page, value]);
  useEffect(() => () => abort.current?.abort(), []);
  // A notice's Undo runs after later renders: it calls the current save
  // (current revision) with the value before the latest change.
  const latestSave = useRef<typeof saveChange | null>(null);
  const undoValue = useRef<SettingsValue>(value);
  useEffect(() => {
    latestSave.current = saveChange;
  });
  function change(next: SettingsValue) {
    setDraft(next);
    onDraftChange?.(next);
    if (sameValue(next, value)) mutation.drafts.discard(mutation.page, field);
    else mutation.drafts.write(mutation.page, field, next);
    setError('');
    setNotice('');
    setAsking(null);
    if (commit !== 'change' || sameValue(next, value)) return;
    const question = confirm?.(next) ?? '';
    if (question) setAsking({ value: next, question });
    else void saveChange(next);
  }
  async function saveChange(nextValue: SettingsValue = draft, undoing = false) {
    // An Undo always sends: the page may not show the saved value yet.
    if (
      (!undoing && sameValue(nextValue, value)) ||
      running.current ||
      pendingCommand
    )
      return;
    const validation = validate?.(nextValue) ?? '';
    if (validation) {
      setError(validation);
      return;
    }
    const request: SettingsMutationRequest = {
      settings_revision: mutation.revision,
      page: mutation.page,
      field,
      value: Array.isArray(nextValue) ? [...nextValue] : nextValue,
    };
    abort.current?.abort();
    abort.current = new AbortController();
    running.current = true;
    setBusy('review');
    setError('');
    setNotice('');
    const before = value;
    let submitted = false;
    try {
      if (stale.current && mutation.refreshSnapshot) {
        const current = await mutation.refreshSnapshot();
        if (abort.current.signal.aborted) return;
        mutation.onSnapshot(current);
        request.settings_revision = current.revision;
        stale.current = false;
      }
      const result = await mutation.review(request, abort.current.signal);
      if (
        result.operation !== 'settings.update' ||
        result.settings_revision !== request.settings_revision ||
        result.page !== request.page ||
        result.field !== request.field
      )
        throw { code: 'revision_conflict' };
      if (abort.current.signal.aborted) return;
      setBusy('save');
      const commandId = crypto.randomUUID();
      setPendingCommand(commandId);
      submitted = true;
      const receipt = await mutation.execute(request, result, commandId);
      if (receipt.status === 'completed' && receipt.snapshot) {
        setPendingCommand('');
        mutation.drafts.discard(mutation.page, field);
        if (field === 'computer_use.system_binary_verify') setDraft('');
        mutation.onSnapshot(receipt.snapshot);
        if (receipt.action_result)
          setNotice(
            `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim(),
          );
        else if (undoing) notify(`${label} changed back`);
        else {
          undoValue.current = before;
          notify(
            savedMessage?.(nextValue) ?? `${label} saved`,
            undefined,
            undoable
              ? {
                  label: 'Undo',
                  onAction: () => {
                    const previous = undoValue.current;
                    setDraft(previous);
                    void latestSave.current?.(previous, true);
                  },
                }
              : undefined,
          );
        }
      } else if (receipt.status === 'partial') {
        setNotice("Row-Bot couldn't confirm that. Check again.");
      } else {
        setPendingCommand('');
        setError(
          receipt.action_result
            ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
            : 'The change was rejected. Refresh and try again.',
        );
      }
    } catch (cause) {
      if (!abort.current.signal.aborted) {
        const failure = clientError(cause);
        stale.current = failure.code === 'settings_changed';
        setError(failure.message);
        if (submitted) setNotice("Row-Bot couldn't confirm that. Check again.");
      }
    } finally {
      running.current = false;
      setBusy('');
    }
  }
  async function checkReceipt() {
    if (!pendingCommand || busy) return;
    abort.current?.abort();
    abort.current = new AbortController();
    setBusy('save');
    setError('');
    try {
      const receipt = await mutation.receipt(
        pendingCommand,
        abort.current.signal,
      );
      if (receipt.status === 'partial') {
        setNotice('The original outcome is still unconfirmed.');
        return;
      }
      setPendingCommand('');
      if (receipt.status === 'completed' && receipt.snapshot) {
        mutation.drafts.discard(mutation.page, field);
        if (field === 'computer_use.system_binary_verify') setDraft('');
        mutation.onSnapshot(receipt.snapshot);
        setNotice(
          receipt.action_result
            ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
            : `${label} save confirmed.`,
        );
      } else {
        setError(
          receipt.action_result
            ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
            : 'The original change was rejected.',
        );
      }
    } catch (cause) {
      if (abort.current.signal.aborted) return;
      setError(clientError(cause).message);
      if (cutShort(cause)) {
        setPendingCommand('');
        setNotice('');
        showSavedState(mutation);
      }
    } finally {
      setBusy('');
    }
  }
  const modifiedDot = modified ? (
    <span
      className="settings-modified-dot"
      aria-hidden
      title="Changed from default"
    />
  ) : null;
  const control = children({
    value: draft,
    setValue: change,
    disabled: !!busy || !!pendingCommand,
  });
  const actions = (
    <>
      {modified && !dirty && !pendingCommand && (
        <IconButton
          size="sm"
          label={`Reset ${label} to default`}
          disabled={!!busy}
          onClick={() => {
            setDraft(defaultValue as SettingsValue);
            void saveChange(defaultValue as SettingsValue);
          }}
        >
          <RotateCcw size={14} aria-hidden />
        </IconButton>
      )}
      {dirty && commit !== 'explicit' && error && !pendingCommand && (
        <Button onClick={() => void saveChange()} disabled={!!busy}>
          Retry
        </Button>
      )}
      {dirty && commit === 'explicit' && !pendingCommand && (
        <Button
          variant="primary"
          onClick={() => void saveChange()}
          disabled={!!busy}
        >
          {busy ? 'Saving…' : 'Save'}
        </Button>
      )}
      {pendingCommand && (
        <Button onClick={() => void checkReceipt()} disabled={!!busy}>
          {busy === 'save' ? 'Checking…' : 'Check again'}
        </Button>
      )}
    </>
  );
  const messages = (
    <>
      {asking && (
        <div
          role="group"
          aria-label={`Confirm ${label}`}
          className="settings-confirm-change"
        >
          <p>{asking.question}</p>
          <div className="action-cluster">
            <Button
              variant="primary"
              className="small"
              disabled={!!busy}
              onClick={() => {
                const next = asking.value;
                setAsking(null);
                void saveChange(next);
              }}
            >
              Change it
            </Button>
            <Button className="small" onClick={() => change(value)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && (
        <p role="status" className="settings-saved-note">
          {notice}
        </p>
      )}
    </>
  );
  const rowed = !group && layout !== 'bare';
  return (
    <div
      className="settings-saved-control"
      aria-busy={!!busy}
      data-setting-anchor={field}
      data-modified={modified ? 'true' : undefined}
      onBlur={(event) => {
        if (
          commit !== 'blur' ||
          event.currentTarget.contains(event.relatedTarget as Node | null)
        )
          return;
        void saveChange();
      }}
      onKeyDown={(event) => {
        if (commit !== 'blur') return;
        const target = event.target as HTMLElement;
        if (event.key === 'Enter' && target.tagName === 'INPUT') {
          event.preventDefault();
          void saveChange();
        } else if (event.key === 'Escape' && dirty) {
          // Leave the field as it was saved; nothing is sent.
          event.preventDefault();
          event.stopPropagation();
          change(value);
        }
      }}
    >
      {rowed ? (
        <SettingsItem
          label={label}
          help={hint}
          status={row?.status}
          layout={
            layout === 'stack'
              ? 'stacked'
              : layout === 'inline'
                ? 'inline'
                : 'row'
          }
          icon={row?.icon}
          tone={row?.tone}
          off={row?.off}
          sub={row?.sub}
          bind={row?.bind}
          modified={modified}
          control={control}
          trailing={
            <>
              {row?.trailing}
              {actions}
            </>
          }
        >
          {row?.extra}
          {(asking || error || notice) && messages}
        </SettingsItem>
      ) : (
        <>
          {group ? (
            <fieldset className="field settings-choice-field">
              <legend>
                {label}
                {modifiedDot}
              </legend>
              {control}
              {hint && <small>{hint}</small>}
            </fieldset>
          ) : (
            control
          )}
          <div className="settings-control-actions">{actions}</div>
          {messages}
        </>
      )}
    </div>
  );
}

function ReviewedSettingsAction({
  mutation,
  field,
  label,
  description,
  variant,
  confirm,
  presentation = 'block',
  text,
  busyText,
  showSize = false,
  icon,
  onRunning,
  value = true,
}: {
  mutation: SettingsMutationIO;
  field: string;
  /** What the action sends: true, or what it acts on (computer use's restart: the waiting chat). */
  value?: true | string;
  /** The action's accessible name (and its text unless `text` is given). */
  label: string;
  description: string;
  variant?: 'danger' | 'primary' | 'ghost';
  confirm?: string;
  /**
   * "block": the description, then the button. In a settings row (B258):
   * "button" (the button alone, e.g. "Install"), "icon" (an icon button
   * with `label` as its tooltip) or "link" (a text action in a status line).
   */
  presentation?: 'block' | 'button' | 'icon' | 'link';
  /** A shorter visible text than `label` ("Install"). */
  text?: string;
  /** What it says while it runs ("Downloading…"), when that's more than Working (U33); an icon button says it too. */
  busyText?: string;
  /** An install says how big its download is, where nothing else on the row does. */
  showSize?: boolean;
  icon?: ReactNode;
  /** Told when it starts and ends, also when another page started it: the row's other actions step aside. */
  onRunning?: (running: boolean) => void;
}) {
  const tunnelRecovery =
    field === 'tunnel.start_main' || field === 'tunnel.stop_main';
  const computerRecovery = field.startsWith('computer_use.');
  const recoveryKey =
    (tunnelRecovery || computerRecovery) && mutation.sessionId
      ? `${tunnelRecovery ? 'row-bot.settings-tunnel.pending.v1' : 'row-bot.settings-computer.pending.v1'}:${mutation.sessionId}:${field}`
      : '';
  function readPending() {
    if (!recoveryKey) return '';
    try {
      const value = sessionStorage.getItem(recoveryKey) || '';
      return /^[0-9a-f]{8}-[0-9a-f-]{27,}$/.test(value) ? value : '';
    } catch {
      return '';
    }
  }
  function storePending(value: string) {
    if (!recoveryKey) return;
    try {
      if (value) sessionStorage.setItem(recoveryKey, value);
      else sessionStorage.removeItem(recoveryKey);
    } catch {
      // The original server receipt remains authoritative if tab storage fails.
    }
  }
  const [pendingCommand, setPendingCommand] = useState(readPending);
  const [busy, setBusy] = useState(false);
  // The command is on its way and unanswered: the action keeps its own button and busy words.
  const [sending, setSending] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const running = useRef(false);
  useEffect(() => () => abort.current?.abort(), []);
  // "Check again" is for an outcome Row-Bot doesn't know, never for one it is waiting for.
  const unconfirmed = Boolean(pendingCommand) && !sending;
  const download = useSettingsDownload(field, sending, mutation);
  const inProgress = busy || Boolean(download?.running);
  useEffect(() => {
    onRunning?.(inProgress);
    return () => onRunning?.(false);
  }, [inProgress, onRunning]);

  async function runAction() {
    if (running.current || pendingCommand) return;
    const next: SettingsMutationRequest = {
      settings_revision: mutation.revision,
      page: mutation.page,
      field,
      value,
    };
    abort.current?.abort();
    abort.current = new AbortController();
    running.current = true;
    setBusy(true);
    setError('');
    setMessage('');
    let submitted = false;
    try {
      const result = await mutation.review(next, abort.current.signal);
      if (
        result.settings_revision !== next.settings_revision ||
        result.page !== next.page ||
        result.field !== next.field
      )
        throw { code: 'revision_conflict' };
      if (abort.current.signal.aborted) return;
      const commandId = crypto.randomUUID();
      storePending(commandId);
      setPendingCommand(commandId);
      setSending(true);
      submitted = true;
      const receipt = await mutation.execute(next, result, commandId);
      if (receipt.status === 'completed' && receipt.snapshot) {
        storePending('');
        setPendingCommand('');
        mutation.onSnapshot(receipt.snapshot);
        setMessage(
          receipt.action_result
            ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
            : `${label}: done.`,
        );
      } else if (receipt.status === 'partial') {
        setMessage("Row-Bot couldn't confirm that. Check again.");
      } else {
        storePending('');
        setPendingCommand('');
        setError(
          receipt.action_result
            ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
            : 'The action was rejected. Refresh and try again.',
        );
      }
    } catch (cause) {
      if (!abort.current.signal.aborted) {
        setError(clientError(cause).message);
        if (submitted)
          setMessage("Row-Bot couldn't confirm that. Check again.");
      }
    } finally {
      running.current = false;
      setSending(false);
      setBusy(false);
    }
  }

  async function checkReceipt() {
    if (!pendingCommand || busy) return;
    setBusy(true);
    setError('');
    try {
      const receipt = await mutation.receipt(pendingCommand);
      if (receipt.status === 'partial') {
        setMessage('The original outcome is still unconfirmed.');
      } else {
        storePending('');
        setPendingCommand('');
        if (receipt.status === 'completed' && receipt.snapshot) {
          mutation.onSnapshot(receipt.snapshot);
          setMessage(
            receipt.action_result
              ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
              : `${label} confirmed.`,
          );
        } else
          setError(
            receipt.action_result
              ? `${receipt.action_result.message} ${receipt.action_result.remediation}`.trim()
              : 'The original action was rejected.',
          );
      }
    } catch (cause) {
      setError(clientError(cause).message);
      if (cutShort(cause)) {
        storePending('');
        setPendingCommand('');
        setMessage('');
        showSavedState(mutation);
      }
    } finally {
      setBusy(false);
    }
  }

  const start = () => (confirm ? setConfirmOpen(true) : void runAction());
  const glyph =
    icon ??
    (/\.(install|download)$/.test(field) ? (
      <Download size={presentation === 'block' ? 16 : 14} aria-hidden />
    ) : field.includes('stop') ? (
      <Square size={16} aria-hidden />
    ) : field.includes('check') || field.includes('rebuild') ? (
      <RefreshCw size={16} aria-hidden />
    ) : (
      <Play size={16} aria-hidden />
    ));
  const shown = text ?? label;
  const Wrapper = presentation === 'block' ? 'div' : 'span';
  return (
    <Wrapper
      className={
        presentation === 'block'
          ? 'settings-reviewed-action'
          : `settings-inline-action is-${presentation}`
      }
      aria-busy={busy}
    >
      {presentation === 'block' && (
        <p className="settings-help">{description}</p>
      )}
      {!unconfirmed && download?.running && (
        <DownloadProgress download={download} label={busyText ?? label} />
      )}
      {!unconfirmed &&
        !download?.running &&
        (presentation === 'icon' && !(busy && busyText) ? (
          <IconButton
            label={label}
            variant={variant === 'danger' ? 'danger' : 'ghost'}
            disabled={busy}
            aria-busy={busy || undefined}
            onClick={start}
          >
            {glyph}
          </IconButton>
        ) : presentation === 'link' ? (
          <Button
            variant="ghost"
            className="settings-link"
            aria-label={shown === label ? undefined : label}
            disabled={busy}
            onClick={start}
          >
            {busy ? (busyText ?? 'Working…') : shown}
          </Button>
        ) : (
          <Button
            variant={variant}
            aria-label={shown === label || busy ? undefined : label}
            disabled={busy}
            onClick={start}
          >
            {glyph}
            {busy ? (busyText ?? 'Working…') : shown}
          </Button>
        ))}
      {showSize && download && !busy && !download.running && (
        <small className="settings-help">
          {sizeWords(download.total_bytes)} download
        </small>
      )}
      {sending && !download && field.endsWith('.install') && (
        <small className="settings-help" role="status">
          This can take a minute.
        </small>
      )}
      {unconfirmed && (
        <Button disabled={busy} onClick={() => void checkReceipt()}>
          {busy ? 'Checking…' : 'Check again'}
        </Button>
      )}
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <ModalTask
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        title={label}
        description={confirm || ''}
      >
        <div className="button-row">
          <Button onClick={() => setConfirmOpen(false)}>Cancel</Button>
          <Button
            variant="danger"
            onClick={() => {
              setConfirmOpen(false);
              void runAction();
            }}
          >
            {label}
          </Button>
        </div>
      </ModalTask>
    </Wrapper>
  );
}

/**
 * Shown on every Settings page while tools_config.json can't be read: the
 * registry then keeps every tool off rather than at its defaults, and saving
 * a tool setting is refused. The reset keeps the old file beside it, and the
 * workspace folder when Row-Bot still knows it; when it can't, the confirm and
 * the notice after say where the folder is now.
 */
export function ToolSettingsUnreadable({
  unreadable,
  workspace,
  mutation,
}: {
  unreadable: boolean;
  workspace?: SettingsSnapshot['tool_settings_reset_workspace'];
  mutation: SettingsMutationIO | null;
}) {
  const notify = useNotify();
  const navigate = useNavigate();
  const was = useRef(unreadable);
  // The folder as Settings last saw it while the file was unreadable: the
  // snapshot after the reset no longer carries it.
  const folder = useRef(workspace ?? null);
  useEffect(() => {
    if (unreadable && workspace) folder.current = workspace;
  }, [unreadable, workspace]);
  useEffect(() => {
    if (was.current && !unreadable) {
      const after = folder.current;
      if (after?.kept) {
        notify(
          `Tool settings are back to their defaults; the workspace folder is still ${after.folder}. Add your blocked commands again.`,
        );
      } else {
        notify(
          `Tool settings are back to their defaults, and the workspace folder is now ${after ? after.folder : 'the default one'}. Add your blocked commands again.`,
          'warning',
          {
            label: 'Choose folder',
            title: 'Choose the workspace folder in Settings › System',
            onAction: () => navigate('/settings/system#workspace-folder'),
          },
        );
      }
    }
    was.current = unreadable;
  }, [unreadable, notify, navigate]);
  if (!unreadable || !mutation) return null;
  const folderWords = workspace
    ? workspace.kept
      ? `Your workspace folder stays ${workspace.folder}.`
      : `Row-Bot can’t tell which workspace folder you chose, so it goes back to ${workspace.folder}; you can choose yours again in Settings › System.`
    : 'The workspace folder goes back to the default one; you can choose yours again in Settings › System.';
  return (
    <div className="settings-tool-notice" role="alert">
      <AlertTriangle size={20} aria-hidden />
      <div>
        <strong>Tool settings can’t be read</strong>
        <p>
          Row-Bot couldn’t read its tool settings file, so every tool is off and
          tool settings can’t be saved. Restore the file from a backup, or start
          again from the defaults.
        </p>
        <ReviewedSettingsAction
          mutation={mutation}
          field="tools.reset_unreadable"
          label="Start from defaults"
          description="Keeps the unreadable file beside the new one and starts tool settings from the defaults."
          presentation="button"
          variant="primary"
          icon={<RotateCcw size={14} aria-hidden />}
          confirm={`Tools go back to their defaults, and your blocked commands are cleared. ${folderWords} The unreadable file is kept so nothing is lost.`}
        />
      </div>
    </div>
  );
}

function TextSetting({
  mutation,
  field,
  label,
  value,
  hint,
  maxLength,
  multiline = false,
  row,
  onDraftChange,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: string;
  hint?: ReactNode;
  maxLength?: number;
  multiline?: boolean;
  row?: RowLook;
  onDraftChange?: (value: string) => void;
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      hint={hint}
      layout={multiline ? 'stack' : 'row'}
      commit="blur"
      row={row}
      onDraftChange={(next) => onDraftChange?.(String(next ?? ''))}
    >
      {({ value: draft, setValue, disabled }) =>
        multiline ? (
          <textarea
            className="input settings-textarea"
            value={String(draft)}
            maxLength={maxLength}
            disabled={disabled}
            onChange={(event) => setValue(event.target.value)}
          />
        ) : (
          <Input
            value={String(draft)}
            maxLength={maxLength}
            disabled={disabled}
            onChange={(event) => setValue(event.target.value)}
          />
        )
      }
    </SavedSetting>
  );
}

export function SelectSetting({
  mutation,
  field,
  label,
  value,
  options,
  hint,
  onDraftChange,
  confirm,
  row,
  savedMessage,
  layout,
  intercept,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: string;
  options: { value: string; label: string }[];
  hint?: ReactNode;
  onDraftChange?: (value: string) => void;
  confirm?: (value: string) => string;
  row?: RowLook;
  savedMessage?: (value: SettingsValue) => string;
  layout?: 'row' | 'bare';
  /** A choice that asks in a sheet of its own first: true holds it; `choose` makes a choice later. */
  intercept?: (value: string, choose: (value: string) => void) => boolean;
}) {
  const available = options.some((option) => option.value === value)
    ? options
    : [{ value, label: value || 'Not selected' }, ...options];
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      hint={hint}
      row={row}
      layout={layout}
      savedMessage={savedMessage}
      onDraftChange={(next) => onDraftChange?.(String(next))}
      confirm={confirm && ((next) => confirm(String(next)))}
    >
      {({ value: draft, setValue, disabled }) => (
        <Select
          aria-label={layout === 'bare' ? label : undefined}
          value={String(draft)}
          disabled={disabled}
          onChange={(event) => {
            if (!intercept?.(event.target.value, setValue))
              setValue(event.target.value);
          }}
        >
          {available.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      )}
    </SavedSetting>
  );
}

/**
 * A short choice as a segmented control (B258: "Open in: App window |
 * Browser", "Search runs: This computer | Cloud"). A saved value outside
 * the options still shows, as the first option.
 */
export function SegmentedSetting({
  mutation,
  field,
  label,
  value,
  options,
  hint,
  confirm,
  groupLabel,
  row,
  savedMessage,
  onDraftChange,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  /** The choice's own name when the row label is shorter ("Channel"). */
  groupLabel?: string;
  value: string;
  options: SegmentedOption<string>[];
  hint?: ReactNode;
  confirm?: (value: string) => string;
  row?: RowLook;
  savedMessage?: (value: SettingsValue) => string;
  onDraftChange?: (value: string) => void;
}) {
  const available = options.some((option) => option.value === value)
    ? options
    : [{ value, label: value || 'Not selected' }, ...options];
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      hint={hint}
      row={{ ...row, bind: false }}
      savedMessage={savedMessage}
      onDraftChange={(next) => onDraftChange?.(String(next))}
      confirm={confirm && ((next) => confirm(String(next)))}
    >
      {({ value: draft, setValue, disabled }) => (
        <Segmented
          label={groupLabel ?? label}
          value={String(draft)}
          onChange={(next) => {
            if (!disabled) setValue(next);
          }}
          options={available.map((option) => ({
            ...option,
            disabled: option.disabled || disabled,
          }))}
        />
      )}
    </SavedSetting>
  );
}

function RadioSetting({
  mutation,
  field,
  label,
  value,
  options,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: string;
  options: { value: string; label: string }[];
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      group
    >
      {({ value: draft, setValue, disabled }) => (
        <div className="settings-choice-grid">
          {options.map((option) => (
            <label className="check-field" key={option.value}>
              <input
                type="radio"
                name={`${mutation.page}-${field}`}
                value={option.value}
                checked={draft === option.value}
                disabled={disabled}
                onChange={(event) => setValue(event.target.value)}
              />
              {option.label}
            </label>
          ))}
        </div>
      )}
    </SavedSetting>
  );
}

export function SwitchSetting({
  mutation,
  field,
  label,
  value,
  hint,
  bare = false,
  row,
  savedMessage,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: boolean;
  hint?: ReactNode;
  /** Only the switch, for rows that already show the name beside it. */
  bare?: boolean;
  row?: RowLook;
  savedMessage?: (value: SettingsValue) => string;
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      hint={hint}
      layout={bare ? 'bare' : 'inline'}
      row={row}
      savedMessage={
        savedMessage ??
        ((next) => `${label} ${next ? 'turned on' : 'turned off'}`)
      }
    >
      {({ value: draft, setValue, disabled }) => (
        <Toggle
          label={label}
          checked={Boolean(draft)}
          disabled={disabled}
          onChange={(event) => setValue(event.target.checked)}
        />
      )}
    </SavedSetting>
  );
}

function NumberSetting({
  mutation,
  field,
  label,
  value,
  min,
  max,
  step = 1,
  optional = false,
  hint,
  row,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: number | null;
  min: number;
  max: number;
  step?: number;
  optional?: boolean;
  hint?: ReactNode;
  row?: RowLook;
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      hint={hint}
      row={row}
      validate={(draft) =>
        draft == null ||
        (typeof draft === 'number' && draft >= min && draft <= max)
          ? ''
          : `Enter a value from ${min} to ${max}.`
      }
      commit="blur"
    >
      {({ value: draft, setValue, disabled }) => (
        <Input
          type="number"
          value={draft == null ? '' : String(draft)}
          min={min}
          max={max}
          step={step}
          disabled={disabled}
          placeholder={optional ? 'Automatic' : undefined}
          onChange={(event) =>
            setValue(
              optional && event.target.value === ''
                ? null
                : event.target.valueAsNumber,
            )
          }
        />
      )}
    </SavedSetting>
  );
}

function ChoiceListSetting({
  mutation,
  field,
  label,
  value,
  options,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: string[];
  options: string[];
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      group
    >
      {({ value: draft, setValue, disabled }) => {
        const selected = draft as string[];
        return (
          <div className="settings-choice-grid">
            {options.map((option) => (
              <label className="check-field" key={option}>
                <input
                  type="checkbox"
                  checked={selected.includes(option)}
                  disabled={disabled}
                  onChange={(event) =>
                    setValue(
                      event.target.checked
                        ? [...selected, option]
                        : selected.filter((item) => item !== option),
                    )
                  }
                />
                {operationLabel(option)}
              </label>
            ))}
          </div>
        );
      }}
    </SavedSetting>
  );
}

function GroupedOperationSetting({
  mutation,
  field,
  label,
  value,
  options,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: string[];
  options: string[];
}) {
  const known = new Set([
    'read_file',
    'list_directory',
    'file_search',
    'write_file',
    'copy_file',
    'export_to_pdf',
    'move_file',
    'file_delete',
  ]);
  const groups = [
    {
      label: 'Read-only',
      options: options.filter((option) =>
        ['read_file', 'list_directory', 'file_search'].includes(option),
      ),
    },
    {
      label: 'Write',
      options: options.filter((option) =>
        ['write_file', 'copy_file', 'export_to_pdf'].includes(option),
      ),
    },
    {
      label: 'Destructive',
      options: options.filter((option) =>
        ['move_file', 'file_delete'].includes(option),
      ),
    },
    {
      label: 'Other',
      options: options.filter((option) => !known.has(option)),
    },
  ].filter((group) => group.options.length);
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      group
    >
      {({ value: draft, setValue, disabled }) => {
        const selected = draft as string[];
        return (
          <div className="settings-operation-groups">
            {groups.map((group) => (
              <div key={group.label}>
                <strong>{group.label}</strong>
                {group.options.map((option) => (
                  <label className="check-field" key={option}>
                    <input
                      type="checkbox"
                      checked={selected.includes(option)}
                      disabled={disabled}
                      onChange={(event) =>
                        setValue(
                          event.target.checked
                            ? [...selected, option]
                            : selected.filter((item) => item !== option),
                        )
                      }
                    />
                    {operationLabel(option)}
                  </label>
                ))}
              </div>
            ))}
          </div>
        );
      }}
    </SavedSetting>
  );
}

function SecretSetting({
  mutation,
  field,
  label,
  configured,
  source,
  fingerprint,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  configured: boolean;
  source?: string | null;
  fingerprint?: string | null;
}) {
  const [editing, setEditing] = useState(() =>
    mutation.drafts.has(mutation.page, field),
  );
  const tail = maskedTail(fingerprint);
  const place = usePlace();
  const where = credentialSourceLabel(
    source,
    place.kind === 'this_computer' ? undefined : place.name,
  );
  const saved = /key|token|credential/i.test(label) ? 'Key saved' : 'Saved';
  return (
    <div className="settings-secret-control" data-setting-anchor={field}>
      <div className="settings-secret-summary">
        <div className="settings-secret-text">
          <span className="settings-secret-label">{label}</span>
          <span className="settings-secret-state">
            {configured ? (
              <>
                {saved}
                {tail && (
                  <>
                    {' · '}
                    <span className="settings-secret-tail">{tail}</span>
                  </>
                )}
                {where && ` · ${where}`}
              </>
            ) : (
              'Not set'
            )}
          </span>
        </div>
        {!editing && (
          <Button
            variant={configured ? 'ghost' : 'secondary'}
            aria-label={
              configured ? `Replace or remove ${label}` : `Add ${label}`
            }
            onClick={() => setEditing(true)}
          >
            {configured ? 'Replace' : 'Add'}
          </Button>
        )}
      </div>
      {editing && (
        <SavedSetting
          mutation={mutation}
          field={field}
          label={label}
          value=""
          hint="Write-only. The saved value is never returned to this client."
          group
          commit="explicit"
        >
          {({ value, setValue, disabled }) => (
            <div className="settings-secret-input-row">
              <Input
                aria-label={label}
                type="password"
                value={value == null ? '' : String(value)}
                disabled={disabled}
                autoComplete="new-password"
                placeholder={
                  configured ? 'Enter a replacement' : 'Enter a value'
                }
                onChange={(event) => setValue(event.target.value)}
              />
              {configured && value !== null && (
                <Button
                  variant="danger"
                  disabled={disabled}
                  onClick={() => setValue(null)}
                >
                  Remove saved credential
                </Button>
              )}
              <Button
                variant="ghost"
                disabled={disabled}
                onClick={() => {
                  mutation.drafts.discard(mutation.page, field);
                  setEditing(false);
                }}
              >
                Cancel credential edit
              </Button>
            </div>
          )}
        </SavedSetting>
      )}
    </div>
  );
}

/** "Small (~486 MB)" from the size option "Small (~486 MB, accurate)". */
function whisperSize(
  options: readonly { value: string; label: string }[],
  value: string,
) {
  const label =
    options.find((option) => option.value === value)?.label ?? value;
  return label.replace(/,\s*[^)]*\)/, ')');
}

/** "Small · 486 MB" from the size option "Small (~486 MB, accurate)". */
function whisperOptionLabel(label: string) {
  const match = /^(.*?)\s*\(~?([^,)]+)(?:,[^)]*)?\)\s*$/.exec(label);
  return match ? `${match[1]} · ${match[2]}` : label;
}

/** The engines that listen on this computer, by their saved ids. */
const WHISPER_ENGINE = 'local-whisper';
const SENSEVOICE_ENGINE = 'local-funasr-sensevoice';

type VoiceTestPlayback = {
  abort: AbortController;
  audio?: HTMLAudioElement;
  url?: string;
  settle?: () => void;
};

/** Speaks the test phrase in this browser, where Talk replies play too. */
function TestVoiceButton() {
  const controller = useContext(RuntimeContext)?.controller;
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState('');
  const active = useRef<VoiceTestPlayback | null>(null);

  function release() {
    const current = active.current;
    active.current = null;
    if (!current) return;
    current.abort.abort();
    if (current.audio) {
      current.audio.onended = null;
      current.audio.onerror = null;
      current.audio.pause();
    }
    if (current.url) URL.revokeObjectURL(current.url);
    current.settle?.();
  }
  useEffect(() => release, []);

  async function test() {
    if (!controller || active.current) return;
    const current: VoiceTestPlayback = { abort: new AbortController() };
    active.current = current;
    setPlaying(true);
    setError('');
    let fetched = false;
    try {
      const blob = await controller.speechTest(current.abort.signal);
      fetched = true;
      if (active.current !== current) return;
      current.url = URL.createObjectURL(blob);
      const audio = new Audio(current.url);
      current.audio = audio;
      await new Promise<void>((resolve, reject) => {
        current.settle = resolve;
        audio.onended = () => resolve();
        audio.onerror = () => reject(new Error('audio_playback_failed'));
        void audio.play().catch(reject);
      });
    } catch (cause) {
      if (active.current === current)
        setError(
          fetched
            ? "This browser couldn't play the test phrase."
            : clientError(cause).message,
        );
    } finally {
      if (active.current === current) {
        release();
        setPlaying(false);
      }
    }
  }

  return (
    <span className="settings-inline-action is-icon" aria-busy={playing}>
      <IconButton
        label="Test voice"
        variant="ghost"
        disabled={!controller || playing}
        aria-busy={playing || undefined}
        onClick={() => void test()}
      >
        <Volume2 size={16} aria-hidden />
      </IconButton>
      {error && <p role="alert">{error}</p>}
    </span>
  );
}

/** Where a voice provider runs, in the provider select (B258). */
function voiceProviderLabel(
  kind: 'listen' | 'speak',
  option: { value: string; label: string },
  place: PlaceWords,
  /** The engine that listens where Row-Bot runs, when it isn't Whisper. */
  engine = kind === 'listen' ? 'Whisper' : 'Kokoro',
) {
  if (option.value === 'local') return `${engine} · on ${place.name}`;
  return option.label;
}

/** "English", "Chinese and English", "Chinese, English and Japanese". */
function wordList(items: string[], last = 'and') {
  if (items.length < 2) return items.join('');
  return `${items.slice(0, -1).join(', ')} ${last} ${items[items.length - 1]}`;
}

type VoiceLanguageNotice =
  SettingsSnapshot['voice']['language']['notices'][number];

/** An engine in use that can't understand the person's language, said plainly, with a way to switch (V8). */
function LanguageNotice({
  mutation,
  notice,
  current,
}: {
  mutation: SettingsMutationIO;
  notice: VoiceLanguageNotice;
  current: string;
}) {
  const use = notice.use === 'talk' ? 'Talk' : 'Dictation';
  const only = `${notice.engine} understands ${wordList(notice.understands)} only`;
  const message = notice.heard
    ? `You often speak ${notice.language_label}, but ${use} listens with ${notice.engine}, which understands ${wordList(notice.understands)} only. For ${notice.language_label}, use ${wordList(notice.alternatives, 'or')}.`
    : `${only}; for ${notice.language_label}, use ${wordList(notice.alternatives, 'or')}.`;
  return (
    <SavedSetting
      mutation={mutation}
      field={notice.switch_field}
      label={use}
      value={current}
      resettable={false}
      savedMessage={() => `${use} now listens with Whisper`}
      row={{
        status: <StatusLine tone="warning">{message}</StatusLine>,
        bind: false,
      }}
    >
      {({ setValue, disabled }) => (
        <Button
          aria-label={`Use Whisper for ${use}`}
          disabled={disabled}
          onClick={() => setValue(notice.switch_value)}
        >
          Use Whisper
        </Button>
      )}
    </SavedSetting>
  );
}

/**
 * Settings › Voice › Language (V8): what the person speaks in Talk, Dictate
 * and chat-app voice notes; engines that can't understand it say so; and the
 * voice that speaks answers in each other language Kokoro knows.
 */
function VoiceLanguageGroup({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['voice'];
  mutation: SettingsMutationIO;
}) {
  const language = snapshot.language;
  const chosen = snapshot.runtime.speech_language ?? 'auto';
  const name = (code: string) =>
    language.options.find((option) => option.value === code)?.label ?? code;
  const kokoro =
    snapshot.tts.installed &&
    snapshot.runtime.speech_output_provider === 'local';
  const spoken = wordList(language.spoken.map(name));
  const voices = language.voice_options
    .filter((row) => chosen === 'auto' || row.language === chosen)
    .map((row) =>
      row.options.length > 1 ? (
        <SelectSetting
          key={row.language}
          mutation={mutation}
          field={`tts.language_voices.${row.language}`}
          label={`${row.label} voice`}
          hint={`Speaks answers in ${row.label}.`}
          value={
            snapshot.tts.language_voices[
              row.language as keyof typeof snapshot.tts.language_voices
            ]
          }
          options={row.options}
        />
      ) : (
        <SettingsItem
          key={row.language}
          label={`${row.label} voice`}
          help={`Speaks answers in ${row.label}.`}
          bind={false}
          control={
            <span className="settings-row-value">{row.options[0]?.label}</span>
          }
        />
      ),
    );
  const unspoken =
    chosen !== 'auto' && !language.spoken.includes(chosen) ? name(chosen) : '';
  // Who speaks answers: a cloud voice with its key (V5), else Kokoro once installed.
  const cloudVoice = cloudSpeech(
    snapshot,
    snapshot.runtime.speech_output_provider,
  );
  const speaker = cloudVoice?.key_saved
    ? cloudVoice.label
    : kokoro
      ? 'Kokoro'
      : '';
  return (
    <SettingsGroup
      title="Language"
      anchor="language"
      note="What you speak in Talk, Dictate and voice notes from chat apps."
    >
      <SelectSetting
        mutation={mutation}
        field="runtime.speech_language"
        label="Language"
        hint={
          chosen === 'auto'
            ? 'Row-Bot hears which language you speak. When it can’t tell, it keeps the last language it heard. Choose one if it guesses wrong.'
            : 'Row-Bot listens for this language only.'
        }
        value={chosen}
        options={language.options}
        savedMessage={(next) =>
          next === 'auto'
            ? 'Row-Bot detects your language'
            : `Row-Bot listens for ${name(String(next))}`
        }
      />
      {language.notices.map((notice) => (
        <LanguageNotice
          key={notice.use}
          mutation={mutation}
          notice={notice}
          current={
            notice.use === 'talk'
              ? snapshot.runtime.talk_model
              : snapshot.runtime.dictation_model
          }
        />
      ))}
      {speaker && unspoken && (
        <SettingsItem
          label="Spoken answers"
          bind={false}
          status={
            <StatusLine>
              {speaker} can’t speak {unspoken} yet, so answers in {unspoken}{' '}
              stay on screen.
            </StatusLine>
          }
        />
      )}
      {kokoro && chosen !== 'auto' && voices}
      {kokoro && chosen === 'auto' && (
        <Disclosure
          className="settings-group-disclosure settings-divided"
          summary="Voices for other languages"
          meta={wordList(language.voice_options.map((row) => row.label))}
        >
          {voices}
          <SettingsItem
            label="Other languages"
            bind={false}
            status={
              <StatusLine>
                Kokoro speaks {spoken}. Answers in other languages stay on
                screen.
              </StatusLine>
            }
          />
        </Disclosure>
      )}
    </SettingsGroup>
  );
}

type CloudSpeech = NonNullable<
  SettingsSnapshot['voice']['cloud_speech']
>[number];

const SPEECH_SPEEDS = [0.75, 1, 1.25, 1.5];

/** Kokoro's pace in four steps, Normal at 1; a speed saved before keeps its own step. */
function SpeechSpeedSetting({
  mutation,
  value,
}: {
  mutation: SettingsMutationIO;
  value: number;
}) {
  const speeds = SPEECH_SPEEDS.includes(value)
    ? SPEECH_SPEEDS
    : [...SPEECH_SPEEDS, value].sort((left, right) => left - right);
  return (
    <SavedSetting
      mutation={mutation}
      field="tts.speed"
      label="Speech speed"
      hint="How fast Row-Bot speaks."
      value={value}
      row={{ bind: false }}
    >
      {({ value: draft, setValue, disabled }) => (
        <Segmented
          label="Speech speed"
          value={String(draft)}
          onChange={(next) => {
            if (!disabled) setValue(Number(next));
          }}
          options={speeds.map((speed) => ({
            value: String(speed),
            label: speed === 1 ? 'Normal' : `${speed}×`,
            disabled,
          }))}
        />
      )}
    </SavedSetting>
  );
}

function cloudSpeech(snapshot: SettingsSnapshot['voice'], id: string) {
  return snapshot.cloud_speech?.find((option) => option.id === id) ?? null;
}

/** A voice can speak answers: Kokoro installed, or the chosen cloud voice with its key. */
export function voiceCanSpeak(snapshot: SettingsSnapshot['voice']): boolean {
  const provider = snapshot.runtime.speech_output_provider;
  if (provider === 'local') return snapshot.tts.installed;
  return Boolean(cloudSpeech(snapshot, provider)?.key_saved);
}

/** "About $0.005 a minute (Deepgram’s prices, 23 Nov 2026)". */
function cloudPrice(option: CloudSpeech) {
  return `${option.price.charAt(0).toUpperCase()}${option.price.slice(1)} (${option.company}’s prices, ${option.price_checked})`;
}

/** A picker entry: its name, where it runs, and whether it still needs a key (its price is in the hint). */
function cloudChoiceLabel(option: CloudSpeech) {
  return `${option.label} · cloud${option.key_saved ? '' : ' · needs key'}`;
}

/** A choice the person may still be making: its draft, else the saved value. */
function useSettingDraft(
  mutation: SettingsMutationIO,
  field: string,
  saved: string,
) {
  const [value, setValue] = useState(() =>
    mutation.drafts.has(mutation.page, field)
      ? String(mutation.drafts.read(mutation.page, field))
      : saved,
  );
  useEffect(() => {
    if (!mutation.drafts.has(mutation.page, field)) setValue(saved);
  }, [mutation.drafts, mutation.page, field, saved]);
  return [value, setValue] as const;
}

/**
 * The chosen cloud speech part's key: entered here (Deepgram, AssemblyAI,
 * ElevenLabs, Cartesia) or in Providers (OpenAI, Google), and what runs
 * until it is there.
 */
function CloudSpeechKey({
  option,
  mutation,
  until,
}: {
  option: CloudSpeech;
  mutation: SettingsMutationIO;
  until: string;
}) {
  const missing = !option.key_saved && (
    <SettingsItem
      label={`Needs your ${option.company} key`}
      help={until}
      status={
        option.key_field ? undefined : (
          <StatusLine
            tone="warning"
            action={
              <Link to="/settings/models#providers-api">
                Add it in Providers
              </Link>
            }
          >
            Not set
          </StatusLine>
        )
      }
    />
  );
  return (
    <>
      {missing}
      {option.key_field && option.key && (
        <SecretSetting
          mutation={mutation}
          field={option.key_field}
          label={`${option.company} API key`}
          configured={option.key.configured}
          source={option.key.source}
          fingerprint={option.key.fingerprint}
        />
      )}
    </>
  );
}

/** A cloud voice: its ready-made voices, and a voice described in words where the company makes one. */
function CloudVoice({
  option,
  mutation,
}: {
  option: CloudSpeech;
  mutation: SettingsMutationIO;
}) {
  return (
    <>
      <SelectSetting
        mutation={mutation}
        field={`runtime.${option.id}_voice`}
        label="Voice"
        hint={
          option.designed
            ? `${option.company}’s ready-made voices, or the one you described.`
            : `${option.company}’s ready-made voices.`
        }
        value={option.voice ?? ''}
        options={option.voices ?? []}
        row={{ trailing: option.key_saved ? <TestVoiceButton /> : undefined }}
      />
      {option.describe === 'style' && (
        <TextSetting
          mutation={mutation}
          field={`runtime.${option.id}_voice_description`}
          label="Describe the voice"
          hint={`How it should sound, in a few words (“warm and unhurried”). Goes to ${option.company} with each sentence.`}
          value={option.description ?? ''}
          maxLength={300}
        />
      )}
      {option.describe === 'design' && (
        <TextSetting
          mutation={mutation}
          field={`runtime.${option.id}_voice_description`}
          label="Describe a voice"
          hint={`How it sounds, not who it is. ${option.company} makes a new voice from your words alone: no recordings, no copies of real people.`}
          value={option.description ?? ''}
          maxLength={300}
          row={{
            trailing:
              option.key_saved &&
              (option.description ?? '').trim().length >= 20 ? (
                <ReviewedSettingsAction
                  mutation={mutation}
                  field={`${option.id}.design_voice`}
                  label="Make this voice"
                  description={`Sends your description to ${option.company}, which makes a new voice and saves it in your ${option.company} account. ${option.company} bills the design.`}
                  presentation="icon"
                  icon={<Wand2 size={16} aria-hidden />}
                  busyText="Making the voice…"
                />
              ) : undefined,
          }}
        />
      )}
    </>
  );
}

export function VoiceSnapshotPanel({
  snapshot,
  conversationId,
  mutation,
  host = null,
}: {
  snapshot: SettingsSnapshot['voice'];
  conversationId: string | null;
  mutation: SettingsMutationIO;
  /** The company that runs this Row-Bot: where its memory grows (A2, A4). */
  host?: SettingsSnapshot['system']['hosted_by'];
}) {
  const place = usePlace();
  const [talkProvider, setTalkProvider] = useSettingDraft(
    mutation,
    'runtime.talk_provider',
    snapshot.runtime.talk_provider,
  );
  const [speakProvider, setSpeakProvider] = useSettingDraft(
    mutation,
    'runtime.speech_output_provider',
    snapshot.runtime.speech_output_provider,
  );
  // A cloud service the person chose to listen or speak with (V5); without its key the local part runs.
  const cloudListen = cloudSpeech(snapshot, talkProvider);
  const cloudSpeak = cloudSpeech(snapshot, speakProvider);
  const remoteTalk = Boolean(cloudListen?.key_saved);
  // The cloud listener the small-server sheet offers: the one chosen now, else one whose key is
  // saved, else the first (its key row then asks for the key). Never Live voice's providers.
  const listeners = (snapshot.cloud_speech ?? []).filter(
    (option) => option.part === 'listen',
  );
  const cloudChoice =
    listeners.find((option) => option.id === snapshot.runtime.talk_provider) ??
    listeners.find((option) => option.key_saved) ??
    listeners[0] ??
    null;
  const localDictation = snapshot.runtime.dictation_provider === 'local';
  // "Hey Row-Bot" only where it can listen: the app on this computer, never a phone.
  const wakeAvailable = useWakeWordAvailable();
  const wakeWord = snapshot.runtime.wake_word === true;
  useEffect(() => announceWakeWord(wakeWord), [wakeWord]);
  const size = whisperSize(
    snapshot.whisper_options,
    snapshot.local.whisper_model,
  );
  const speechEngines = [
    { value: WHISPER_ENGINE, label: 'Whisper' },
    ...(snapshot.local.sensevoice_path_configured
      ? [{ value: SENSEVOICE_ENGINE, label: 'SenseVoice' }]
      : []),
  ];
  // The streaming speech models (VD3): a download finishing chooses it for Talk, so Settings reads again.
  const controller = useContext(RuntimeContext)?.controller;
  const readSettings = () => {
    void mutation.refreshSnapshot?.().then(mutation.onSnapshot, () => {});
  };
  const speech = useSpeechModels(controller, readSettings);
  const talkEngines = [
    ...speechEngines,
    ...(speech.view?.models ?? [])
      .filter((model) => model.installed)
      .map((model) => ({ value: model.engine_id, label: model.name })),
  ];
  // Listening on this computer needs the speech model: until it is downloaded, the header says so.
  // Talk listening with a downloaded streaming model needs no Whisper; Dictation still does.
  const streamingTalk = Boolean(
    speech.view?.models.some(
      (model) =>
        model.installed && model.engine_id === snapshot.runtime.talk_model,
    ),
  );
  const missingSpeech =
    ((!remoteTalk && !streamingTalk) || localDictation) &&
    !snapshot.local.whisper_installed;
  const talkOnly = !remoteTalk && streamingTalk && missingSpeech;
  // Elsewhere the person talks on their own device; only the speech model runs where Row-Bot runs (U7).
  const here = place.kind === 'this_computer';
  const phone = usePhone();
  // Set up voice (audit #1): what Talk, Dictate and Read aloud still need, in one place at the top.
  const setupSpeech = missingSpeech && !talkOnly;
  const setupVoice = !snapshot.tts.installed && !cloudSpeak?.key_saved;
  // A server too small for local speech-to-text (U8): its size ("2 GB"); '' with room or no limit.
  const small = useSmallServer();
  const needsBigger = small
    ? { status: <span className="status-chip">Needs a 4 GB server</span> }
    : undefined;
  // Where the server gets more memory: the host's paid plan on a trial, else
  // the service's own settings (A2, A4).
  const grow = host?.trial
    ? { url: host.trial.upgrade_url, label: `Upgrade in ${host.name}` }
    : host?.settings_url
      ? { url: host.settings_url, label: 'Raise the memory limit' }
      : null;
  // Choosing Whisper there asks first; this makes the choice the person makes in the sheet.
  const [localChoice, setLocalChoice] = useState<
    ((value: string) => void) | null
  >(null);
  const chooseFromSheet = (value: string) => {
    localChoice?.(value);
    setLocalChoice(null);
  };
  return (
    <div className="stack settings-snapshot-page settings-voice-page">
      <SettingsStatus
        tone={missingSpeech && !talkOnly ? 'warning' : 'success'}
        more={[
          remoteTalk && localDictation
            ? here
              ? 'dictation on this computer'
              : `dictation transcribed on ${place.name}`
            : '',
          talkOnly ? 'dictation needs Whisper' : '',
        ]}
      >
        {talkOnly
          ? here
            ? 'Talk on this computer'
            : `Talk transcribed on ${place.name}`
          : missingSpeech
            ? setupVoice
              ? 'Set up voice to talk and hear replies'
              : here
                ? 'Download the speech model to talk on this computer'
                : `Download the speech model to ${place.name} to talk`
            : cloudListen?.key_saved
              ? `Talk listens with ${cloudListen.company}`
              : localDictation
                ? here
                  ? 'Talk and dictation on this computer'
                  : `Talk and dictation transcribed on ${place.name}`
                : here
                  ? 'Talk on this computer'
                  : `Talk transcribed on ${place.name}`}
      </SettingsStatus>
      {(setupSpeech || setupVoice) && (
        <SettingsGroup
          title="Set up voice"
          anchor="voice-setup"
          note={
            here
              ? 'Each downloads once, then works offline.'
              : `Each downloads once to ${place.noun}.`
          }
        >
          {setupSpeech && (
            <SettingsItem
              label="Speech model"
              help={`Whisper ${size}, so Row-Bot hears you in Talk and Dictate. Pick another size under Speech models.`}
              icon={<Mic size={16} aria-hidden />}
              bind={false}
              control={
                <ReviewedSettingsAction
                  mutation={mutation}
                  field="whisper.install"
                  label={`Install Whisper ${size}`}
                  text="Install"
                  variant="primary"
                  busyText={`Downloading Whisper ${size}…`}
                  description={`Downloads the speech recognition model from Hugging Face (Systran) once and keeps it ${place.onAgain}; Talk and Dictate then ${here ? 'work offline' : 'need no speech service'}. This action uses network access.`}
                  presentation="button"
                />
              }
            />
          )}
          {setupVoice && (
            <SettingsItem
              label="Voice"
              help="Kokoro (206 MB), so Row-Bot can answer out loud and read replies to you."
              icon={<Volume2 size={16} aria-hidden />}
              bind={false}
              control={
                <ReviewedSettingsAction
                  mutation={mutation}
                  field="tts.install"
                  label="Install Kokoro TTS"
                  text="Install"
                  variant={setupSpeech ? undefined : 'primary'}
                  busyText="Downloading Kokoro…"
                  description="Downloads the Kokoro model and voices, then keeps speech generation local. This action uses network access."
                  presentation="button"
                />
              }
            />
          )}
        </SettingsGroup>
      )}
      <SettingsGroup
        title="Talk"
        anchor="talk"
        note="A spoken conversation, with the same approvals as chat."
      >
        <SelectSetting
          mutation={mutation}
          field="runtime.talk_provider"
          label="Listen with"
          hint={
            cloudListen
              ? `Your voice goes to ${cloudListen.company} while you talk. ${cloudPrice(cloudListen)}.`
              : here
                ? 'On this computer keeps your voice private.'
                : `Your voice goes only to ${place.noun}, never to a speech service.`
          }
          value={snapshot.runtime.talk_provider}
          options={snapshot.talk_providers.map((option) => {
            const cloud = cloudSpeech(snapshot, option.value);
            return {
              value: option.value,
              label: cloud
                ? cloudChoiceLabel(cloud)
                : voiceProviderLabel(
                    'listen',
                    option,
                    place,
                    talkEngines.find(
                      (engine) => engine.value === snapshot.runtime.talk_model,
                    )?.label,
                  ),
            };
          })}
          onDraftChange={setTalkProvider}
          /* Talk listens where Row-Bot runs unless a cloud listener has its key. */
          row={
            cloudSpeech(snapshot, talkProvider)?.key_saved
              ? undefined
              : needsBigger
          }
          intercept={
            small
              ? (next, choose) => {
                  if (next !== 'local') return false;
                  setLocalChoice(() => choose);
                  return true;
                }
              : undefined
          }
          savedMessage={(next) =>
            cloudSpeech(snapshot, String(next))
              ? `Talk now listens with ${cloudSpeech(snapshot, String(next))?.label}`
              : here
                ? 'Talk now listens on this computer'
                : `Talk now transcribes ${place.onAgain}`
          }
        />
        {cloudListen && (
          <CloudSpeechKey
            option={cloudListen}
            mutation={mutation}
            until={`Until you add it, Talk listens ${here ? 'on this computer' : place.onAgain}.`}
          />
        )}
        <SwitchSetting
          mutation={mutation}
          field="runtime.captions_enabled"
          label="Live captions"
          hint="Show your words while you speak."
          value={snapshot.runtime.captions_enabled}
        />
        <SegmentedSetting
          mutation={mutation}
          field="runtime.turn_eagerness"
          label="When you pause"
          hint="How soon Row-Bot answers after you stop speaking."
          value={snapshot.runtime.turn_eagerness ?? 'normal'}
          options={[
            { value: 'relaxed', label: 'Give me time' },
            { value: 'normal', label: 'Balanced' },
            { value: 'eager', label: 'Answer quickly' },
          ]}
        />
        <SwitchSetting
          mutation={mutation}
          field="runtime.push_to_talk"
          label="Push to talk"
          hint="Row-Bot listens only while you hold the talk button in the voice bar, or Space when you aren’t typing."
          value={snapshot.runtime.push_to_talk ?? false}
        />
        {snapshot.runtime.push_to_talk && <HotkeySetting />}
        {!cloudListen && talkEngines.length > 1 && (
          <SelectSetting
            mutation={mutation}
            field="runtime.talk_model"
            label="Talk listens with"
            hint="A faster speech model shows your words as you speak."
            value={snapshot.runtime.talk_model}
            options={talkEngines}
          />
        )}
        {phone && (
          <SettingsItem
            label="On a phone"
            help="Phones stop listening when the screen locks or turns off, or when you switch apps (an iPhone home-screen app too). Row-Bot keeps the screen on while you talk."
          />
        )}
        <SettingsItem
          label="Try it"
          help="Talk starts from a conversation’s microphone."
          layout="inline"
          bind={false}
          control={
            <Link
              className="button"
              to={conversationId ? `/conversations/${conversationId}` : '/'}
            >
              {conversationId
                ? 'Open conversation voice'
                : 'Open a conversation'}
            </Link>
          }
        />
      </SettingsGroup>
      {wakeAvailable && (
        <SettingsGroup
          title="Wake word"
          anchor="wake-word"
          note="Listens on this computer for “Hey Row-Bot” while a Row-Bot window is open; nothing is recorded or sent anywhere."
        >
          <SwitchSetting
            mutation={mutation}
            field="runtime.wake_word"
            label="Hey Row-Bot"
            hint="Say it to start talking in the open chat, or in a new one."
            value={snapshot.runtime.wake_word ?? false}
            savedMessage={(next) =>
              next
                ? 'Row-Bot listens for “Hey Row-Bot”'
                : 'Wake word turned off'
            }
          />
        </SettingsGroup>
      )}
      <SayToRunList phrases={snapshot.say_to_run ?? []} />
      <SettingsGroup
        title="Microphone and speaker"
        anchor="devices"
        note="Chosen for this browser only."
      >
        <DeviceSettings />
      </SettingsGroup>
      <SettingsGroup
        title="Dictation"
        anchor="dictation"
        note="Speech to text; nothing is sent until you press Send."
      >
        <SelectSetting
          mutation={mutation}
          field="runtime.dictation_provider"
          label="Dictate with"
          hint={`Can differ from Talk: dictate ${place.on} while Talk listens in the cloud, for example.`}
          value={snapshot.runtime.dictation_provider}
          row={localDictation ? needsBigger : undefined}
          options={snapshot.dictation_providers.map((option) => ({
            value: option.value,
            label: voiceProviderLabel(
              'listen',
              option,
              place,
              speechEngines.find(
                (engine) => engine.value === snapshot.runtime.dictation_model,
              )?.label,
            ),
          }))}
        />
      </SettingsGroup>
      <SettingsGroup
        title="Speech models"
        anchor="speech-models"
        note={`What turns your voice into text ${place.on}. Each downloads once.`}
      >
        {/* Dictate needs the chosen Whisper model on this computer (B140); until it has one, Set up voice installs the size picked here. */}
        <SelectSetting
          mutation={mutation}
          field="local.whisper_model"
          label="Speech model"
          hint={
            setupSpeech
              ? 'Set up voice, above, installs the size picked here.'
              : here
                ? 'Downloads once from Hugging Face (Systran), then works offline.'
                : `Downloads once from Hugging Face (Systran), then runs ${place.onAgain}.`
          }
          value={snapshot.local.whisper_model}
          options={snapshot.whisper_options.map((option) => ({
            value: option.value,
            label: whisperOptionLabel(option.label),
          }))}
          savedMessage={() => 'Speech model saved'}
          row={{
            status: snapshot.local.whisper_installed ? (
              <StatusLine tone="success">Whisper {size} installed</StatusLine>
            ) : setupSpeech ? undefined : (
              <StatusLine tone="warning">Not installed</StatusLine>
            ),
            trailing:
              snapshot.local.whisper_installed || setupSpeech ? undefined : (
                <ReviewedSettingsAction
                  mutation={mutation}
                  field="whisper.install"
                  label={`Install Whisper ${size}`}
                  busyText="Downloading…"
                  description={`Downloads the speech recognition model from Hugging Face (Systran) once and keeps it ${place.onAgain}; Dictate then ${here ? 'works offline' : 'needs no speech service'}. This action uses network access.`}
                  presentation="icon"
                />
              ),
          }}
        />
        {!cloudListen && controller && speech.view && (
          <SpeechModels
            controller={controller}
            place={place}
            view={speech.view}
            speed={speech.speed}
            update={speech.update}
            onTalkChanged={readSettings}
          />
        )}
        {!snapshot.local.sensevoice_path_configured && (
          // The same model row as Moonshine and Nemotron: size, languages,
          // licence, and the download icon beside them.
          <SettingsItem
            label="More languages (optional)"
            help="For Talk and Dictation, in the languages Whisper hears less well."
            layout="stacked"
            bind={false}
            className="voice-speech-models"
          >
            <ul
              className="voice-speech-model-list"
              aria-label="More language models"
            >
              <li>
                <div className="voice-speech-model-text">
                  <span className="voice-speech-model-name">
                    <strong>SenseVoice Small</strong>
                  </span>
                  <small>
                    About 940 MB download · Chinese, English, Japanese and
                    Korean ·{' '}
                    <a
                      href="https://modelscope.cn/models/iic/SenseVoiceSmall"
                      target="_blank"
                      rel="noreferrer"
                    >
                      Apache-2.0
                    </a>
                  </small>
                </div>
                <span className="voice-speech-model-actions">
                  <ReviewedSettingsAction
                    mutation={mutation}
                    field="sensevoice.install"
                    label="Install SenseVoice Small"
                    busyText="Downloading…"
                    description="Downloads the Apache-2.0 SenseVoice Small model from ModelScope. No audio, prompts, or usage data are sent."
                    presentation="icon"
                  />
                </span>
              </li>
            </ul>
          </SettingsItem>
        )}
      </SettingsGroup>
      <SettingsGroup
        title="Read aloud"
        anchor="read-aloud"
        note={
          cloudSpeak?.key_saved
            ? `Replies you read aloud, Talk’s answers and voice-note replies in chat apps are spoken by ${cloudSpeak.company}: their text goes to ${cloudSpeak.company}.`
            : `Replies you read aloud, Talk’s answers and voice-note replies speak with Kokoro, ${place.onAgain}.`
        }
      >
        {snapshot.speech_output_providers.length > 1 && (
          <SelectSetting
            mutation={mutation}
            field="runtime.speech_output_provider"
            label="Speak with"
            hint={
              cloudSpeak
                ? `Text goes to ${cloudSpeak.company} to be spoken. ${cloudPrice(cloudSpeak)}.`
                : undefined
            }
            value={snapshot.runtime.speech_output_provider}
            options={snapshot.speech_output_providers.map((option) => {
              const cloud = cloudSpeech(snapshot, option.value);
              return {
                value: option.value,
                label: cloud
                  ? cloudChoiceLabel(cloud)
                  : voiceProviderLabel('speak', option, place),
              };
            })}
            onDraftChange={setSpeakProvider}
          />
        )}
        {cloudSpeak && (
          <>
            <CloudSpeechKey
              option={cloudSpeak}
              mutation={mutation}
              until={`Until you add it, Kokoro speaks ${place.onAgain}.`}
            />
            <CloudVoice option={cloudSpeak} mutation={mutation} />
          </>
        )}
        {!cloudSpeak && snapshot.tts.installed && (
          <>
            <SelectSetting
              mutation={mutation}
              field="tts.voice"
              label="Voice"
              hint="The voice Row-Bot speaks with."
              value={snapshot.tts.voice}
              options={snapshot.tts_voice_options}
              row={{ trailing: <TestVoiceButton /> }}
            />
            <SpeechSpeedSetting
              mutation={mutation}
              value={snapshot.tts.speed}
            />
          </>
        )}
      </SettingsGroup>
      <VoiceLanguageGroup snapshot={snapshot} mutation={mutation} />
      <SettingsAdvanced meta="Live voice, other speech models, costs">
        {/* Live voice: a cloud speech-to-speech front per provider, chosen from a chat's Talk menu. */}
        <SettingsGroup
          title="Live voice"
          anchor="live-voice"
          note="A cloud voice that talks with you and hands real work to Row-Bot. Pick it from a chat's Talk menu."
          meta={
            <Link className="settings-link" to="/settings/models#providers-api">
              Add a key in Models
            </Link>
          }
        >
          {snapshot.live_providers.map((provider) => (
            <Fragment key={provider.id}>
              <VoiceModelRow
                title={provider.label}
                description={`${provider.price.charAt(0).toUpperCase()}${provider.price.slice(1)} (${provider.company}’s prices, ${provider.price_checked}). Your voice, the chat’s recent messages, the agent profile’s name and a few related memories go to ${provider.company} (no memories in an incognito chat).`}
                status={
                  provider.available
                    ? 'Key saved'
                    : `Needs your ${provider.company} API key`
                }
                ready={provider.available ? undefined : false}
              />
              {/* OpenAI Realtime's own voice and model, for Live voice only. */}
              {provider.id === 'openai' && (
                <>
                  <SelectSetting
                    mutation={mutation}
                    field="runtime.realtime_voice"
                    label="Realtime voice"
                    hint="The voice OpenAI Realtime speaks with in Live voice."
                    value={snapshot.runtime.realtime_voice}
                    options={snapshot.realtime_voice_options}
                  />
                  <TextSetting
                    mutation={mutation}
                    field="runtime.realtime_model"
                    label="Realtime model"
                    hint="Leave as gpt-realtime-2 unless you need another gpt-realtime model."
                    value={snapshot.runtime.realtime_model ?? 'gpt-realtime-2'}
                  />
                </>
              )}
            </Fragment>
          ))}
        </SettingsGroup>
        {/* Whisper or SenseVoice for Dictation: a choice only once SenseVoice
            is installed (Talk's speech model is chosen under Talk). Read aloud
            always uses Kokoro, so it has no choice here. */}
        {speechEngines.length > 1 && localDictation && (
          <SettingsGroup title="Speech engine">
            <SelectSetting
              mutation={mutation}
              field="runtime.dictation_model"
              label="Dictation listens with"
              value={snapshot.runtime.dictation_model}
              options={speechEngines}
            />
          </SettingsGroup>
        )}
        {/* What's downloaded, to remove; installing is Set up voice's and Speech models' job. */}
        {(snapshot.local.whisper_installed ||
          snapshot.local.sensevoice_path_configured ||
          snapshot.tts.installed) && (
          <SettingsGroup
            title="Voice models"
            meta={
              <Link
                className="settings-link"
                to="/settings/models#model-catalog"
              >
                Model catalog
              </Link>
            }
          >
            {snapshot.local.whisper_installed && (
              <VoiceModelRow
                title={`Whisper ${snapshot.local.whisper_model}`}
                description={`Dictation and local Talk transcription · on ${place.name}`}
                status={savedStateLabel(snapshot.local.runtime_state)}
                action={
                  <RemoveVoiceModel
                    mutation={mutation}
                    field="whisper.remove"
                    name="the Whisper speech models"
                  />
                }
              />
            )}
            {snapshot.local.sensevoice_path_configured && (
              <VoiceModelRow
                title="SenseVoice"
                description={`Talk and Dictation multilingual transcription · on ${place.name}`}
                status="Configured"
                ready
                action={
                  <RemoveVoiceModel
                    mutation={mutation}
                    field="sensevoice.remove"
                    name="SenseVoice Small"
                  />
                }
              />
            )}
            {snapshot.tts.installed && (
              <VoiceModelRow
                title="Kokoro"
                description={`Speech output · ${
                  snapshot.tts_voice_options.find(
                    (option) => option.value === snapshot.tts.voice,
                  )?.label ?? humanizeToken(snapshot.tts.voice)
                } · on ${place.name}`}
                status="Installed"
                ready
                action={
                  <RemoveVoiceModel
                    mutation={mutation}
                    field="tts.remove"
                    name="the Kokoro voices"
                  />
                }
              />
            )}
          </SettingsGroup>
        )}
        <SettingsGroup title="Costs">
          <SettingsItem
            label="What Talk costs"
            help="Talk can call models and tools, like a chat. Live voice is billed by its provider for each minute you talk."
          />
          {snapshot.availability !== 'available' && (
            <SettingsItem
              label="Some voice settings can’t change here"
              status={
                <StatusLine tone="warning">
                  {humanizeToken(String(snapshot.availability))}
                </StatusLine>
              }
            />
          )}
        </SettingsGroup>
      </SettingsAdvanced>
      <ModalTask
        open={localChoice !== null}
        onOpenChange={(open) => {
          if (!open) setLocalChoice(null);
        }}
        kind="sheet"
        title="Use local speech-to-text?"
        description={`This server has ${small}. Local speech-to-text may make Row-Bot restart.`}
      >
        {grow && webPage(grow.url) && (
          <p className="voice-sheet-grow">
            <a href={grow.url} target="_blank" rel="noopener noreferrer">
              {grow.label}
              <ExternalLink size={12} aria-hidden />
            </a>
          </p>
        )}
        {cloudChoice && (
          <p className="voice-sheet-cloud">
            {cloudChoice.key_saved
              ? `Cloud speech-to-text listens with ${cloudChoice.label}, with your saved key.`
              : `Cloud speech-to-text listens with ${cloudChoice.label} and needs your ${cloudChoice.company} key, which you add next.`}{' '}
            {cloudPrice(cloudChoice)}.
          </p>
        )}
        <div className="button-row">
          <Button onClick={() => chooseFromSheet('local')}>
            Use local anyway
          </Button>
          {cloudChoice && (
            <Button
              variant="primary"
              data-initial-focus
              onClick={() => chooseFromSheet(cloudChoice.id)}
            >
              Use cloud speech-to-text
            </Button>
          )}
        </div>
      </ModalTask>
    </div>
  );
}

function publicHost(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/**
 * The public link in one line (parity row 51, B106): whether it is on, the
 * address with Copy and Stop, or why it is off. Starting it asks first, since
 * the whole app becomes reachable from the internet.
 */
function PublicLinkStatus({
  tunnel,
  mutation,
  writeClipboard,
}: {
  tunnel: SettingsSnapshot['system']['tunnel'];
  mutation: SettingsMutationIO;
  writeClipboard?: ClientPlatform['writeClipboard'];
}) {
  const [copied, setCopied] = useState('');
  const url = tunnel.main_app_url;
  const count = tunnel.active_count ?? 1;
  const line =
    tunnel.runtime_state === 'active'
      ? url
        ? `On at ${publicHost(url)}. Anyone can reach Row-Bot’s sign-in page there; only devices you connect get in.`
        : `On: ${count} public ${count === 1 ? 'address' : 'addresses'}.`
      : tunnel.runtime_state === 'failed'
        ? `Off. It didn’t start: ${tunnel.last_error ?? 'no reason given'}`
        : tunnel.runtime_state === 'not_configured' ||
            !tunnel.credential.configured
          ? 'Not set up: add your ngrok token below.'
          : tunnel.runtime_state === 'idle'
            ? 'Off. Set up and ready to start.'
            : 'Off.';
  return (
    <div
      className="access-status-line"
      data-tone={
        tunnel.runtime_state === 'active'
          ? 'warning'
          : tunnel.runtime_state === 'failed'
            ? 'danger'
            : undefined
      }
    >
      <p role={tunnel.runtime_state === 'failed' ? 'alert' : undefined}>
        <strong>Public</strong> {line}
      </p>
      <div className="settings-action-grid">
        {url && (
          <Button
            variant="secondary"
            onClick={() =>
              void writeClipboardText(url, writeClipboard).then((done) =>
                setCopied(done ? 'Copied.' : 'Row-Bot couldn’t copy it.'),
              )
            }
          >
            Copy address
          </Button>
        )}
        {tunnel.runtime_state === 'active' ? (
          <ReviewedSettingsAction
            mutation={mutation}
            field="tunnel.stop_main"
            label="Stop public link"
            description=""
            confirm="Devices that reach Row-Bot through this public address, this one too if it does, lose their connection until the link is started again."
          />
        ) : tunnel.credential.configured ? (
          <>
            <StartPublicLink mutation={mutation} />
            <ReviewedSettingsAction
              mutation={mutation}
              field="tunnel.check"
              label="Check setup"
              description=""
              variant="ghost"
            />
          </>
        ) : null}
        {copied && <span role="status">{copied}</span>}
      </div>
    </div>
  );
}

/** Start the saved public link, after saying what that means. */
export function StartPublicLink({
  mutation,
  description = '',
}: {
  mutation: SettingsMutationIO;
  description?: string;
}) {
  return (
    <ReviewedSettingsAction
      mutation={mutation}
      field="tunnel.start_main"
      label="Start public link"
      description={description}
      variant="primary"
      confirm="Row-Bot becomes reachable from the internet at a public ngrok address until you stop it, and starts it again after a restart. Anyone can reach its sign-in page there; only a device with a code from this page gets in."
    />
  );
}

export function SystemSnapshotPanel({
  snapshot,
  mutation,
  pickFolder,
  writeClipboard,
  part = 'system',
  connect,
  network,
  privacy,
  diagnostics,
}: {
  snapshot: SettingsSnapshot['system'];
  mutation: SettingsMutationIO;
  pickFolder?: SettingsFolderPicker;
  writeClipboard?: ClientPlatform['writeClipboard'];
  /** System: this machine's capabilities. Access: reaching it from elsewhere. */
  part?: 'system' | 'access';
  /**
   * Access › Advanced, first: Connect a phone or computer. A phone passes it
   * here (C3); a computer shows it at the top of the page.
   */
  connect?: ReactNode;
  /** Access › Advanced › Network: listen mode, addresses, Tailscale. */
  network?: ReactNode;
  /** System › Privacy: install stats and what else Row-Bot contacts (N6). */
  privacy?: ReactNode;
  /** System › Logs: Copy diagnostics for a bug report (P2-10). */
  diagnostics?: ReactNode;
}) {
  const appAvailability = useSyncExternalStore(
    appPwaClient.subscribe,
    appPwaClient.getSnapshot,
  );
  const place = usePlace();
  // A hosted Row-Bot has its own https address and its host runs the
  // network: nothing here sets how it is reached.
  const hosted = place.kind === 'hosted';
  if (part === 'access')
    return (
      <div className="stack settings-snapshot-page settings-access-page">
        <SettingsSummary>
          {!hosted && (
            <SummaryChip
              tone={
                snapshot.remote_access.listen_mode === 'local_only'
                  ? 'success'
                  : 'warning'
              }
            >
              {snapshot.remote_access.listen_mode === 'local_only'
                ? `${place.label} only`
                : 'Your network too'}
            </SummaryChip>
          )}
          <SummaryChip>
            {snapshot.mobile_access.active_devices === 1
              ? '1 device'
              : `${snapshot.mobile_access.active_devices} devices`}
          </SummaryChip>
          {!hosted && snapshot.tunnel.runtime_state === 'active' && (
            <SummaryChip tone="warning">Public link on</SummaryChip>
          )}
        </SettingsSummary>
        {hosted && connect && (
          <SettingsAdvanced
            anchor="advanced"
            meta="Connect a phone or computer"
          >
            {connect}
          </SettingsAdvanced>
        )}
        {!hosted && (
          <SettingsAdvanced
            anchor="advanced"
            meta={
              connect
                ? 'Connect a device, network and the public link'
                : 'Network, allowed addresses and the public link'
            }
          >
            {connect}
            <Section
              title="Network"
              description="Where Row-Bot listens and the addresses it accepts."
              icon={ShieldCheck}
              anchor="network"
            >
              {network}
            </Section>
            <Section
              title="Public link"
              description="Reach Row-Bot from anywhere through ngrok. It opens only when you start it."
              icon={Network}
              anchor="tunnel"
            >
              <PublicLinkStatus
                tunnel={snapshot.tunnel}
                mutation={mutation}
                writeClipboard={writeClipboard}
              />
              <SelectSetting
                mutation={mutation}
                field="tunnel.provider"
                label="Tunnel provider"
                value={snapshot.tunnel.provider}
                options={[{ value: 'ngrok', label: 'ngrok' }]}
              />
              <SecretSetting
                mutation={mutation}
                field="tunnel.credential"
                label="Tunnel credential"
                configured={snapshot.tunnel.credential.configured}
                source={snapshot.tunnel.credential.source}
                fingerprint={snapshot.tunnel.credential.fingerprint}
              />
              <details>
                <summary>Tunnel setup</summary>
                <p className="settings-help">
                  Create an ngrok account at{' '}
                  <a
                    href="https://ngrok.com/"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    ngrok.com
                  </a>
                  , then copy your authtoken from the{' '}
                  <a
                    href="https://dashboard.ngrok.com/get-started/your-authtoken"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    ngrok dashboard
                  </a>{' '}
                  and save it above. Opening Settings never starts the public
                  link.
                </p>
              </details>
            </Section>
          </SettingsAdvanced>
        )}
      </div>
    );
  const cu = snapshot.computer_use;
  const files = snapshot.file_operations;
  const filesAvailable = files.available && files.enabled != null;
  const shellAvailable =
    snapshot.shell.available && snapshot.shell.enabled != null;
  const browserAvailable =
    snapshot.browser.available && snapshot.browser.enabled != null;
  const computerAvailable = cu.available && cu.enabled != null;
  const access = filesAvailable
    ? fileAccessLevel(files.enabled === true, files.selected, files.options)
    : null;
  return (
    <div className="stack settings-snapshot-page settings-system-page">
      <SettingsStatus
        tone={snapshot.workspace.exists ? 'success' : 'warning'}
        more={[
          shellAvailable
            ? snapshot.shell.enabled
              ? 'Shell on'
              : 'Shell off'
            : '',
          access ? `Files: ${fileAccessWords[access]}` : '',
        ]}
      >
        {snapshot.workspace.exists
          ? 'Workspace folder ready'
          : 'Workspace folder missing'}
      </SettingsStatus>
      <SettingsGroup title="Workspace" anchor="workspace-folder">
        <WorkspaceFolderSetting
          key={mutation.revision}
          mutation={mutation}
          configured={snapshot.workspace.configured}
          currentName={snapshot.workspace.label}
          exists={snapshot.workspace.exists}
          pickFolder={pickFolder}
        />
      </SettingsGroup>
      <SettingsGroup
        title="What Row-Bot may do"
        note="Risky actions still ask first, as set per chat."
      >
        {/* Not a setting: a row so Settings search finds where the level is
            chosen (audit #9). */}
        <SettingsItem
          anchor="approval-level"
          icon={<ShieldQuestion size={18} aria-hidden />}
          tone="neutral"
          label="Approval level"
          help="Chosen in each chat, with the shield beside the message box: Ask, Auto, Hands-off or Block. New chats start at the level you last chose (Auto until you choose). Actions you always allow are listed in Settings › Activity."
        />
        {shellAvailable ? (
          <SwitchSetting
            mutation={mutation}
            field="shell.enabled"
            label="Run commands"
            hint={
              place.kind === 'this_computer'
                ? 'Uses this computer’s shell, inside its limits.'
                : `Uses the shell ${place.on}, inside its limits.`
            }
            value={snapshot.shell.enabled === true}
            row={{
              icon: <SquareTerminal size={16} aria-hidden />,
              tone: '6',
            }}
          />
        ) : (
          <SettingsItem
            label="Run commands"
            icon={<SquareTerminal size={16} aria-hidden />}
            tone="neutral"
            off
            anchor="shell.enabled"
            status={
              <StatusLine tone="warning">Shell tool not found</StatusLine>
            }
          />
        )}
        {filesAvailable ? (
          <FileAccessSetting
            mutation={mutation}
            enabled={files.enabled === true}
            selected={files.selected}
            options={files.options}
          />
        ) : (
          <SettingsItem
            label="Work with files"
            icon={<Files size={16} aria-hidden />}
            tone="neutral"
            off
            anchor="file-operations"
            status={
              <StatusLine tone="warning">
                Filesystem tool unavailable
              </StatusLine>
            }
          />
        )}
        <SettingsItem
          label="Browser and computer use"
          help="Lets Row-Bot use websites and apps for you."
          icon={<MousePointerClick size={16} aria-hidden />}
          tone="3"
          anchor="browser-computer-use"
          bind={false}
          status={
            <StatusLine
              tone={
                (browserAvailable && snapshot.browser.enabled) ||
                (computerAvailable && cu.enabled)
                  ? 'success'
                  : browserAvailable || computerAvailable
                    ? 'neutral'
                    : 'warning'
              }
              more={[
                computerAvailable
                  ? cu.enabled
                    ? 'Computer use on'
                    : 'Computer use off'
                  : "Computer use isn't available here",
              ]}
            >
              {browserAvailable
                ? snapshot.browser.enabled
                  ? 'Browser on'
                  : 'Browser off'
                : 'Browser tool not found'}
            </StatusLine>
          }
          control={
            <BrowserComputerSetup
              snapshot={snapshot}
              mutation={mutation}
              browserAvailable={browserAvailable}
              computerAvailable={computerAvailable}
            />
          }
        />
      </SettingsGroup>
      <SettingsGroup title="Logs">
        <SelectSetting
          mutation={mutation}
          field="logging.level"
          label="Log detail"
          hint={
            snapshot.logging.directory_available
              ? `Kept ${place.onAgain}; more detail helps with bug reports.`
              : 'The log folder is created when logging starts.'
          }
          value={snapshot.logging.level}
          options={[
            { value: 'DEBUG', label: 'Everything (debug)' },
            { value: 'INFO', label: 'Normal' },
            { value: 'WARNING', label: 'Warnings and errors' },
            { value: 'ERROR', label: 'Errors only' },
          ]}
          row={{
            trailing: (
              <ReviewedSettingsAction
                mutation={mutation}
                field="logging.open"
                label="Open log folder"
                description={`Opens the folder ${place.onAgain} where Row-Bot keeps its logs.`}
                presentation="icon"
                icon={<FolderOpen size={16} aria-hidden />}
              />
            ),
          }}
        />
        {diagnostics}
      </SettingsGroup>
      {privacy}
      <SettingsAdvanced meta="Blocked commands, offline support">
        <SettingsGroup label="Advanced system settings">
          {shellAvailable && (
            <TextSetting
              mutation={mutation}
              field="shell.blocked_patterns"
              label="Blocked commands"
              hint="Commands that contain any of these never run. Separate them with commas."
              value={snapshot.shell.blocked_patterns}
            />
          )}
          {shellAvailable && (
            <SwitchSetting
              mutation={mutation}
              field="shell.allow_data_folder"
              label="Let the agent read Row-Bot's data folder"
              hint="It holds your conversations, settings and keys. When on, commands that read it follow this chat's approvals."
              value={snapshot.shell.allow_data_folder}
            />
          )}
          <SettingsItem
            label="App availability"
            help={
              <span role="status">
                {appAvailability.phase === 'offline'
                  ? 'Offline. Unsent drafts remain on this device.'
                  : appAvailability.phase === 'error'
                    ? 'Install and offline support are unavailable. Check browser storage and service worker permissions.'
                    : appAvailability.phase === 'unsupported'
                      ? 'This browser does not support install and offline mode.'
                      : appAvailability.phase === 'ready'
                        ? 'Install and offline support are ready.'
                        : 'Checking install and offline support.'}
              </span>
            }
          />
        </SettingsGroup>
      </SettingsAdvanced>
      {cu.available && (
        <SettingsDangerZone>
          <DangerAction
            title="Remove Cua Driver"
            description="Deletes Row-Bot's copy of Cua Driver and turns computer use off. You can install it again later."
          >
            <ReviewedSettingsAction
              mutation={mutation}
              field="computer_use.remove"
              label="Remove Cua Driver"
              description=""
              variant="danger"
              confirm="This deletes Row-Bot's copy of Cua Driver. You can install it again later."
            />
          </DangerAction>
        </SettingsDangerZone>
      )}
    </div>
  );
}

/**
 * Browser and computer use, behind one "Set up…" (B258): the same reviewed
 * switches, installs, disclosure and diagnostics as before, in a dialog.
 */
function BrowserComputerSetup({
  snapshot,
  mutation,
  browserAvailable,
  computerAvailable,
}: {
  snapshot: SettingsSnapshot['system'];
  mutation: SettingsMutationIO;
  browserAvailable: boolean;
  computerAvailable: boolean;
}) {
  const [open, setOpen] = useState(false);
  const place = usePlace();
  const cu = snapshot.computer_use;
  return (
    <>
      <Button onClick={() => setOpen(true)}>Set up…</Button>
      <ModalTask
        open={open}
        onOpenChange={setOpen}
        title="Browser and computer use"
        description={`Row-Bot's browser works on websites. Computer use works in apps ${place.on}, with ${place.kind === 'this_computer' ? 'your' : 'its'} mouse and keyboard, while you watch.`}
      >
        <div className="settings-dialog-rows">
          <SettingsGroup title="Browser">
            {browserAvailable ? (
              <>
                <SwitchSetting
                  mutation={mutation}
                  field="browser.enabled"
                  label="Enable Browser tool"
                  value={snapshot.browser.enabled === true}
                />
                <SettingsItem
                  label="Browser runtime"
                  help="Downloads Row-Bot's managed Playwright Chromium. Installed Chrome or Edge remains preferred."
                  bind={false}
                  status={
                    snapshot.browser.runtime_state === 'installed' ? (
                      <StatusLine tone="success">Installed</StatusLine>
                    ) : snapshot.browser.runtime_state === 'not_installed' ? (
                      <StatusLine tone="neutral">Not installed</StatusLine>
                    ) : undefined
                  }
                  control={
                    snapshot.browser.runtime_state !== 'installed' && (
                      <ReviewedSettingsAction
                        mutation={mutation}
                        field="browser.install"
                        label="Install browser runtime"
                        text="Install"
                        busyText="Downloading the browser…"
                        description="Downloads Row-Bot's managed Playwright Chromium. Installed Chrome or Edge remains preferred."
                        presentation="button"
                      />
                    )
                  }
                />
                <SettingsItem
                  label="Signed-in sites"
                  help="Row-Bot's browser keeps you signed in to sites, as your own browser does. Sign out of one here, or all of them."
                  bind={false}
                  layout="stacked"
                >
                  <BrowserSites />
                </SettingsItem>
              </>
            ) : (
              <SettingsItem
                label="Browser automation"
                status={
                  <StatusLine tone="warning">Browser tool not found</StatusLine>
                }
              />
            )}
          </SettingsGroup>
          <SettingsGroup title="Desktop apps">
            {computerAvailable ? (
              <ComputerUseSetup computer={cu} mutation={mutation} />
            ) : (
              <SettingsItem
                label="Computer use"
                status={
                  <StatusLine tone="warning">
                    Computer use isn't available here
                  </StatusLine>
                }
              />
            )}
            {cu.available && (
              <details className="settings-divided settings-system-detail">
                <summary>Use your own Cua Driver</summary>
                <p className="settings-help">
                  Verifying starts the executable you select on this host. Use
                  only a separately reviewed Cua Driver binary.
                </p>
                <TextSetting
                  mutation={mutation}
                  field="computer_use.system_binary_verify"
                  label="Verify system Cua executable"
                  value=""
                  maxLength={4096}
                />
                {cu.system_binary_configured && (
                  <ReviewedSettingsAction
                    mutation={mutation}
                    field="computer_use.use_managed_runtime"
                    label="Use Row-Bot's Cua Driver"
                    description="Go back to the reviewed copy Row-Bot installs."
                  />
                )}
              </details>
            )}
          </SettingsGroup>
        </div>
      </ModalTask>
    </>
  );
}

type ComputerUse = SettingsSnapshot['system']['computer_use'];
/** Where computer use's setup stands, read from the snapshot alone. */
export type ComputerUseStep =
  'turn_on' | 'install' | 'allow' | 'check' | 'ready';
const NEEDS_INSTALL = new Set([
  'not_installed',
  'version_mismatch',
  'hash_mismatch',
]);
function bothAllowed({ mac_permissions: permissions }: ComputerUse): boolean {
  return Boolean(permissions?.accessibility && permissions.screen_recording);
}
export function computerUseStep(computer: ComputerUse): ComputerUseStep {
  // Readiness says "off" before it looks for Cua, so turning on comes first.
  if (computer.enabled !== true) return 'turn_on';
  if (NEEDS_INSTALL.has(computer.runtime_state)) return 'install';
  // A Mac's permissions (Row-Bot checks them before Cua's diagnostics). Both on
  // with no restart to wait for: whatever still holds it, Check is the next step.
  if (
    computer.runtime_state === 'permission_missing' &&
    computer.platform === 'macos'
  )
    return bothAllowed(computer) && !computer.mac_permissions?.restart_needed
      ? 'check'
      : 'allow';
  return computer.runtime_state === 'ready' ? 'ready' : 'check';
}
const STEP_ORDER: ComputerUseStep[] = [
  'turn_on',
  'install',
  'allow',
  'check',
  'ready',
];
// How often the Mac step looks again while it waits for a switch (CU-MAC-GRANTS).
const MAC_PERMISSION_POLL_MS = 2000;

/** While *watching*, looks at the settings again every couple of seconds, so what lands elsewhere shows here. */
function useSettingsWatch(
  watching: boolean,
  mutation: SettingsMutationIO,
  onSeen?: () => void,
) {
  const refresh = useRef(mutation);
  refresh.current = mutation;
  const seen = useRef(onSeen);
  seen.current = onSeen;
  useEffect(() => {
    if (!watching) return;
    let alive = true;
    const timer = window.setInterval(() => {
      const io = refresh.current;
      io.refreshSnapshot?.().then(
        (next) => {
          if (!alive) return;
          seen.current?.();
          io.onSnapshot(next);
        },
        () => {
          // The next look tries again.
        },
      );
    }, MAC_PERMISSION_POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [watching]);
}

/**
 * Computer use as two steps (three on a Mac): turn on and install, check.
 * Each step is the existing reviewed action, run only by the person's click;
 * the line next to Install says which Cua Driver and that its telemetry is
 * off (S12). Once ready it is the Computer use switch and a test. Shared with the chat's
 * setup card, so it needs nothing from the Settings page but its mutation.
 */
export function ComputerUseSetup({
  computer,
  mutation,
  onDone,
  conversationId,
}: {
  computer: ComputerUse;
  mutation: SettingsMutationIO;
  /** Called once when setup reaches ready. */
  onDone?: () => void;
  /** The chat waiting for computer use: it carries on after a restart for a Mac permission. */
  conversationId?: string;
}) {
  const place = usePlace();
  const step = computerUseStep(computer);
  const done = useRef(onDone);
  done.current = onDone;
  // A Mac step finished by Restart to finish: Row-Bot carries the waiting chat
  // on by itself after the restart, once, so this card doesn't as well.
  const viaRestart = useRef(false);
  const permissions = computer.mac_permissions;
  // After Restart to finish, Row-Bot runs the check by itself: the step ticks when it is done.
  const checking = useRef<HTMLLIElement>(null);
  const checkShown = useShown(checking);
  useSettingsWatch(
    checkShown &&
      step === 'check' &&
      computer.platform === 'macos' &&
      computer.screen_actions_available,
    mutation,
    () => {
      // Not checked by a click here: the chat carries on after the restart by itself.
      viaRestart.current = true;
    },
  );
  useEffect(() => {
    if (permissions)
      viaRestart.current = Boolean(
        conversationId && permissions.restart_needed && permissions.can_restart,
      );
  }, [conversationId, permissions]);
  // Only on reaching ready here: a card opened after setup was finished calls nothing.
  const opened = useRef(step);
  useEffect(() => {
    if (step === 'ready' && opened.current !== 'ready' && !viaRestart.current)
      done.current?.();
  }, [step]);
  if (computer.platform === 'unsupported')
    return (
      <SettingsItem
        label="Computer use"
        status={
          <StatusLine tone="warning">
            Computer use works on Windows and macOS only
          </StatusLine>
        }
      />
    );
  if (step === 'ready')
    return (
      <>
        <SwitchSetting
          mutation={mutation}
          field="computer_use.enabled"
          label="Computer use"
          hint={computer.status_message}
          value
        />
        {computer.screen_actions_available && (
          <SettingsItem
            label="Try it"
            help={
              computer.platform === 'macos'
                ? 'Opens Calculator and takes a picture of it. The first time, macOS asks once more about skipping the window picker: press Allow.'
                : 'Opens Calculator and takes a picture of it.'
            }
            bind={false}
            control={
              <ReviewedSettingsAction
                mutation={mutation}
                field="computer_use.test"
                label="Test with Calculator"
                text="Test"
                description="Opens Calculator and takes a picture of it, to show computer use works."
                presentation="button"
              />
            }
          />
        )}
      </>
    );
  const at = STEP_ORDER.indexOf(step);
  const state = (own: ComputerUseStep, until: ComputerUseStep = own) =>
    at > STEP_ORDER.indexOf(until)
      ? 'done'
      : at >= STEP_ORDER.indexOf(own)
        ? 'current'
        : 'next';
  const installing = state('turn_on', 'install');
  return (
    <ol
      className="access-steps computer-use-steps"
      aria-label="Set up computer use"
    >
      <li className="access-step" data-state={installing}>
        <h4>Turn on and install</h4>
        {step === 'turn_on' && (
          <ReviewedSettingsAction
            mutation={mutation}
            field="computer_use.enabled"
            label="Turn on computer use"
            text="Turn on"
            icon={<Power size={16} aria-hidden />}
            variant="primary"
            description="Turns computer use on; Row-Bot then looks for Cua Driver."
            presentation="button"
          />
        )}
        {step === 'install' && (
          <>
            <p className="settings-help">
              {computer.runtime_state === 'not_installed'
                ? computer.install_note
                : `${computer.status_message} ${computer.install_note}`}
            </p>
            <ReviewedSettingsAction
              mutation={mutation}
              field="computer_use.install"
              label="Install Cua Driver"
              text="Install"
              variant="primary"
              busyText="Installing Cua Driver…"
              showSize
              description={`Downloads the reviewed version of Cua Driver for ${place.again}.`}
              presentation="button"
            />
          </>
        )}
      </li>
      {computer.platform === 'macos' && (
        <li className="access-step" data-state={state('allow')}>
          <h4>Allow on this Mac</h4>
          {step === 'allow' && (
            <MacPermissions
              computer={computer}
              mutation={mutation}
              conversationId={conversationId}
            />
          )}
        </li>
      )}
      <li ref={checking} className="access-step" data-state={state('check')}>
        <h4>Check setup</h4>
        {step === 'check' && (
          <>
            <p className="settings-help">
              {bothAllowed(computer)
                ? 'Both permissions are on. Check that computer use works.'
                : [computer.status_message, computer.remediation]
                    .filter(Boolean)
                    .join(' ')}
            </p>
            <ReviewedSettingsAction
              mutation={mutation}
              field="computer_use.check"
              label="Check setup"
              text="Check"
              variant="primary"
              description="Checks Cua Driver and the permissions it needs."
              presentation="button"
            />
          </>
        )}
      </li>
    </ol>
  );
}

const MAC_PERMISSIONS = [
  {
    key: 'accessibility',
    name: 'Accessibility',
    why: 'To click and type for you.',
    ask: 'computer_use.ask_accessibility',
  },
  {
    key: 'screen_recording',
    name: 'Screen Recording',
    why: 'To see the window it works in.',
    ask: 'computer_use.ask_screen_recording',
  },
] as const;

/**
 * A Mac's two permissions as one guided step (CU-MAC-GRANTS): each missing
 * one has its own Allow, which raises macOS's own prompt and puts Row-Bot in
 * that list. It stays until the permission is on; asking again also opens that
 * permission's pane. The list ticks itself as each switch lands. Screen
 * Recording takes effect after a restart, which Row-Bot does itself.
 */
function MacPermissions({
  computer,
  mutation,
  conversationId,
}: {
  computer: ComputerUse;
  mutation: SettingsMutationIO;
  conversationId?: string;
}) {
  const permissions = computer.mac_permissions;
  const allowed = MAC_PERMISSIONS.filter(
    (item) => permissions?.[item.key],
  ).length;
  const box = useRef<HTMLDivElement>(null);
  const shown = useShown(box);
  // While a switch is still off and the step is on screen, it looks again by
  // itself, so each switch ticks as it lands. Hidden, closed, or off a Mac
  // (this step is macOS only), it doesn't look at all.
  const watching =
    shown &&
    computer.platform === 'macos' &&
    computer.screen_actions_available &&
    allowed < MAC_PERMISSIONS.length;
  useSettingsWatch(watching, mutation);
  if (!computer.screen_actions_available)
    return (
      <p className="settings-help">
        Allow Row-Bot on the Mac it runs on, in the Row-Bot app there.
      </p>
    );
  return (
    <div ref={box} className="mac-permissions-step">
      <p className="settings-help">
        macOS asks you to allow two things before Row-Bot can see and use apps.
      </p>
      <div className="mac-permissions">
        <p className="mac-permissions-count" role="status" aria-live="polite">
          {allowed} of 2 allowed
        </p>
        <ul aria-label="macOS permissions">
          {MAC_PERMISSIONS.map((item) => {
            const on = Boolean(permissions?.[item.key]);
            return (
              <li key={item.key} data-state={on ? 'on' : 'off'}>
                {on ? (
                  <CheckCircle2
                    size={18}
                    className="mac-permission-on"
                    aria-label="Allowed"
                  />
                ) : (
                  <Circle
                    size={18}
                    className="mac-permission-off"
                    aria-label="Not allowed yet"
                  />
                )}
                <span className="mac-permission-words">
                  <strong>{item.name}</strong>
                  <small>{item.why}</small>
                </span>
                {!on && (
                  <ReviewedSettingsAction
                    mutation={mutation}
                    field={item.ask}
                    label={`Allow ${item.name}`}
                    text="Allow"
                    icon={<ShieldCheck size={16} aria-hidden />}
                    description={`Shows macOS's own request for ${item.name}, and adds Row-Bot to its list.`}
                    presentation="button"
                  />
                )}
              </li>
            );
          })}
        </ul>
      </div>
      {permissions?.restart_needed &&
        allowed === MAC_PERMISSIONS.length &&
        (permissions.can_restart ? (
          <div className="mac-permissions-restart">
            <p className="settings-help">
              Row-Bot can use these once it restarts.
              {conversationId ? ' Your chat carries on after it.' : ''}
            </p>
            <ReviewedSettingsAction
              mutation={mutation}
              field="computer_use.restart"
              value={conversationId || true}
              label="Restart Row-Bot to finish"
              text="Restart to finish"
              icon={<RotateCw size={16} aria-hidden />}
              variant="primary"
              busyText="Restarting…"
              description="Restarts Row-Bot so it can use the permissions macOS gave it."
              presentation="button"
            />
          </div>
        ) : (
          <p className="settings-help">
            Row-Bot can use these once it restarts: quit it and open it again.
          </p>
        ))}
      <p className="settings-help">
        The first time Row-Bot looks at your screen, macOS asks once more, about
        skipping the window picker: press Allow.
      </p>
      {permissions?.other_copy && allowed < MAC_PERMISSIONS.length && (
        <p className="settings-help mac-permissions-other">
          Already on in the list, but not ticked here? macOS gave it to another
          copy of Row-Bot, at {permissions.other_copy}. In the list, select
          Row-Bot, remove it with −, then add this copy back with +.
        </p>
      )}
      {permissions?.asked && allowed < MAC_PERMISSIONS.length && (
        <Disclosure
          summary="Row-Bot isn’t in the list?"
          className="mac-permissions-drag"
        >
          <div className="mac-permissions-app">
            <img src="/app-v2/icon-192.png" alt="" width={40} height={40} />
            <p className="settings-help">
              Drag Row-Bot from Finder into the list, or press + under the list
              and choose Row-Bot.
            </p>
            <ReviewedSettingsAction
              mutation={mutation}
              field="computer_use.show_app"
              label="Show Row-Bot in Finder"
              text="Show in Finder"
              icon={<FolderOpen size={16} aria-hidden />}
              description="Selects the Row-Bot app in Finder, to drag into the list."
              presentation="button"
            />
          </div>
        </Disclosure>
      )}
    </div>
  );
}

/** Whether the element is on screen: in view, in a page that isn't hidden. */
function useShown(element: RefObject<HTMLElement | null>): boolean {
  const [inView, setInView] = useState(true);
  const [pageShown, setPageShown] = useState(
    () => document.visibilityState !== 'hidden',
  );
  useEffect(() => {
    const changed = () => setPageShown(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', changed);
    return () => document.removeEventListener('visibilitychange', changed);
  }, []);
  useEffect(() => {
    const target = element.current;
    if (!target || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      const last = entries[entries.length - 1];
      if (last) setInView(last.isIntersecting);
    });
    observer.observe(target);
    return () => observer.disconnect();
  }, [element]);
  return inView && pageShown;
}

const READ_OPERATIONS = ['read_file', 'list_directory', 'file_search'];
const WRITE_OPERATIONS = ['write_file', 'copy_file', 'export_to_pdf'];
const DESTRUCTIVE_OPERATIONS = ['move_file', 'file_delete'];
type FileAccess = 'off' | 'read' | 'write' | 'all' | 'custom';
const fileAccessWords: Record<FileAccess, string> = {
  off: 'off',
  read: 'read only',
  write: 'read and write',
  all: 'all, including move and delete',
  custom: 'chosen each',
};
const operationVerbs: Record<string, string> = {
  read_file: 'read',
  list_directory: 'list',
  file_search: 'search',
  write_file: 'write',
  copy_file: 'copy',
  export_to_pdf: 'save as PDF',
  move_file: 'move',
  file_delete: 'delete',
};

/** The operations each step allows, among the ones this install offers. */
function fileAccessSteps(options: string[]) {
  const offered = (list: string[]) => list.filter((op) => options.includes(op));
  return {
    read: offered(READ_OPERATIONS),
    write: offered([...READ_OPERATIONS, ...WRITE_OPERATIONS]),
    all: [...options],
  };
}

function sameOperations(left: string[], right: string[]) {
  return left.length === right.length && left.every((op) => right.includes(op));
}

function fileAccessLevel(
  enabled: boolean,
  selected: string[],
  options: string[],
): FileAccess {
  if (!enabled) return 'off';
  const steps = fileAccessSteps(options);
  if (sameOperations(selected, steps.read)) return 'read';
  if (sameOperations(selected, steps.write)) return 'write';
  if (sameOperations(selected, steps.all)) return 'all';
  return 'custom';
}

/** "Read, list and search. Moving and deleting stay off." */
function fileAccessSummary(enabled: boolean, selected: string[]) {
  if (!enabled) return 'Row-Bot can’t read or change files.';
  const verbs = selected.map((op) => operationVerbs[op] ?? operationLabel(op));
  if (!verbs.length) return 'No file operations are allowed.';
  const list =
    verbs.length > 1
      ? `${verbs.slice(0, -1).join(', ')} and ${verbs[verbs.length - 1]}`
      : verbs[0];
  const destructiveOff = DESTRUCTIVE_OPERATIONS.every(
    (op) => !selected.includes(op),
  );
  return `${list[0].toUpperCase()}${list.slice(1)}.${
    destructiveOff ? ' Moving and deleting stay off.' : ''
  }`;
}

/** Review and apply one saved field; the receipt carries the new snapshot. */
async function applySetting(
  mutation: SettingsMutationIO,
  revision: string,
  field: string,
  value: SettingsValue,
) {
  const request: SettingsMutationRequest = {
    settings_revision: revision,
    page: mutation.page,
    field,
    value: Array.isArray(value) ? [...value] : value,
  };
  const review = await mutation.review(request);
  if (
    review.operation !== 'settings.update' ||
    review.settings_revision !== revision ||
    review.page !== request.page ||
    review.field !== field
  )
    throw { code: 'revision_conflict' };
  return mutation.execute(request, review, crypto.randomUUID());
}

/**
 * Work with files as four steps (B258): Off, Read, Read & write, All, and
 * "Choose each…" for the operations one by one. A step writes the same two
 * saved fields as before (the Filesystem tool switch and its allowed
 * operations), each through its own review; Destructive stays off unless
 * "All".
 */
function FileAccessSetting({
  mutation,
  enabled,
  selected,
  options,
}: {
  mutation: SettingsMutationIO;
  enabled: boolean;
  selected: string[];
  options: string[];
}) {
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [uncertain, setUncertain] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const level = fileAccessLevel(enabled, selected, options);
  const steps = fileAccessSteps(options);
  const latest = useRef({ mutation, enabled, selected });
  useEffect(() => {
    latest.current = { mutation, enabled, selected };
  });
  async function apply(
    target: { enabled: boolean; selected: string[] },
    message: string,
    undo?: { enabled: boolean; selected: string[] },
  ) {
    const current = latest.current;
    if (busy) return;
    setBusy(true);
    setError('');
    setUncertain(false);
    const changes: [string, SettingsValue][] = [];
    if (target.enabled && !current.enabled)
      changes.push(['file_operations.enabled', true]);
    if (target.enabled && !sameOperations(target.selected, current.selected))
      changes.push(['file_operations.selected', target.selected]);
    if (!target.enabled && current.enabled)
      changes.push(['file_operations.enabled', false]);
    let revision = current.mutation.revision;
    try {
      for (const [field, value] of changes) {
        const receipt = await applySetting(
          current.mutation,
          revision,
          field,
          value,
        );
        if (receipt.status !== 'completed' || !receipt.snapshot) {
          if (receipt.status === 'partial') setUncertain(true);
          else setError('The change was rejected. Refresh and try again.');
          return;
        }
        revision = receipt.snapshot.revision;
        current.mutation.onSnapshot(receipt.snapshot);
      }
      notify(
        message,
        undefined,
        undo
          ? {
              label: 'Undo',
              onAction: () => void apply(undo, 'File access changed back'),
            }
          : undefined,
      );
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  const before = { enabled, selected: [...selected] };
  return (
    <SettingsItem
      label="Work with files"
      help="In the workspace folder. Elsewhere, it asks first."
      icon={<Files size={16} aria-hidden />}
      tone="1"
      anchor="file-operations"
      bind={false}
      control={
        <Segmented
          label="Work with files"
          value={level}
          onChange={(next) => {
            if (next === level || next === 'custom') return;
            const target =
              next === 'off'
                ? { enabled: false, selected }
                : { enabled: true, selected: steps[next] };
            void apply(target, `File access: ${fileAccessWords[next]}`, before);
          }}
          options={[
            { value: 'off', label: 'Off', disabled: busy },
            { value: 'read', label: 'Read', disabled: busy },
            { value: 'write', label: 'Read & write', disabled: busy },
            { value: 'all', label: 'All', disabled: busy },
          ]}
        />
      }
    >
      <div className="settings-file-access-summary">
        <p>
          {level === 'custom' && <strong>Chosen each: </strong>}
          {fileAccessSummary(enabled, selected)}
        </p>
        <Button
          variant="ghost"
          className="settings-link"
          onClick={() => setChoosing(true)}
        >
          Choose each…
        </Button>
      </div>
      {error && <p role="alert">{error}</p>}
      {uncertain && (
        <p role="status">
          Row-Bot couldn’t confirm the change.{' '}
          {mutation.refreshSnapshot && (
            <Button
              variant="ghost"
              className="settings-link"
              onClick={() =>
                void mutation.refreshSnapshot!().then(
                  (snapshot) => {
                    mutation.onSnapshot(snapshot);
                    setUncertain(false);
                  },
                  (cause) => setError(clientError(cause).message),
                )
              }
            >
              Read the saved state again
            </Button>
          )}
        </p>
      )}
      <ModalTask
        open={choosing}
        onOpenChange={setChoosing}
        title="Choose each file operation"
        description="Each one saves when you change it. Destructive operations move or delete files."
      >
        <GroupedOperationSetting
          mutation={mutation}
          field="file_operations.selected"
          label="Allowed operations"
          value={selected}
          options={options}
        />
        <div className="button-row">
          <Button onClick={() => setChoosing(false)}>Done</Button>
        </div>
      </ModalTask>
    </SettingsItem>
  );
}

function WorkspaceFolderSetting({
  mutation,
  configured,
  currentName,
  exists,
  pickFolder,
}: {
  mutation: SettingsMutationIO;
  configured: boolean;
  currentName: string;
  exists?: boolean;
  pickFolder?: SettingsFolderPicker;
}) {
  const [selectedName, setSelectedName] = useState('');
  const [pickError, setPickError] = useState('');
  const [picking, setPicking] = useState(false);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  return (
    <SavedSetting
      mutation={mutation}
      field="workspace.folder_grant"
      label="Workspace folder"
      hint="Row-Bot’s file tools work here freely and ask before reaching outside it. Settings shows its name, never its full path."
      value=""
      savedMessage={() => 'Workspace folder changed'}
      row={{
        bind: false,
        status:
          pickError || selectedName || (configured && exists === false) ? (
            <>
              {configured && exists === false && (
                <StatusLine tone="warning">Folder not found</StatusLine>
              )}
              {selectedName && (
                <span role="status" className="settings-row-status-line">
                  Selected: {selectedName}
                </span>
              )}
              {pickError && (
                <span role="alert" className="settings-row-status-line">
                  {pickError}
                </span>
              )}
            </>
          ) : undefined,
      }}
    >
      {({ setValue, disabled }) => (
        <>
          {/* A chip only for a chosen folder; "none" is plain words, so it
              does not read as a second button beside Choose… */}
          {configured ? (
            <span className="settings-folder-chip">
              <Folder size={14} aria-hidden />
              <span>{currentName || 'Selected local folder'}</span>
            </span>
          ) : (
            <span className="muted">No folder chosen</span>
          )}
          <Button
            aria-label={
              configured ? 'Change workspace folder' : 'Choose workspace folder'
            }
            disabled={disabled || picking || !pickFolder}
            onClick={() => {
              if (!pickFolder || picking) return;
              abort.current?.abort();
              abort.current = new AbortController();
              setPicking(true);
              setPickError('');
              void pickFolder(abort.current.signal)
                .then((result) => {
                  if (result.status === 'unavailable') {
                    setPickError('The local folder picker is unavailable.');
                    return;
                  }
                  if (result.status !== 'selected' || !result.grant_id) return;
                  setSelectedName(result.name || 'Selected local folder');
                  setValue(result.grant_id);
                })
                .catch((cause) => {
                  if (!abort.current?.signal.aborted)
                    setPickError(clientError(cause).message);
                })
                .finally(() => setPicking(false));
            }}
          >
            {picking ? 'Choosing…' : configured ? 'Change…' : 'Choose…'}
          </Button>
        </>
      )}
    </SavedSetting>
  );
}

const trackerKinds: Record<string, string> = {
  boolean: 'Yes or no',
  duration: 'Duration',
  count: 'Count',
  counter: 'Count',
  numeric: 'Number',
  number: 'Number',
  scale: 'Scale',
  categorical: 'Category',
  text: 'Note',
};

/** Trackers are made in chat: this waits in a new chat's composer, unsent. */
const START_TRACKING_DRAFT = 'Start tracking ';

export function TrackerSnapshotPanel({
  snapshot,
  mutation,
  showDanger = true,
}: {
  snapshot: SettingsSnapshot['tracker'];
  mutation: SettingsMutationIO;
  showDanger?: boolean;
}) {
  const newChat = useWorkspaceActions()?.newChat;
  const place = usePlace();
  const kept =
    place.kind === 'this_computer'
      ? 'Kept on this device.'
      : `Kept ${place.on}.`;
  const tracking = snapshot.tool_available && snapshot.enabled === true;
  const empty = snapshot.items.length === 0;
  return (
    <div className="stack settings-snapshot-page">
      <SettingsSummary>
        <SummaryChip>
          {snapshot.items.length === 1
            ? '1 tracker'
            : `${snapshot.items.length} trackers`}
        </SummaryChip>
        <SummaryChip>
          {snapshot.total_entries === 1
            ? '1 entry'
            : `${snapshot.total_entries.toLocaleString()} entries`}
        </SummaryChip>
      </SettingsSummary>
      <Section
        title="Tracking"
        description="Row-Bot logs habits, symptoms and health events when you tell it in a chat, and answers questions about them."
        icon={ListChecks}
        anchor="tracker.enabled"
      >
        {snapshot.tool_available && snapshot.enabled != null ? (
          <SwitchSetting
            mutation={mutation}
            field="enabled"
            label="Track in chat"
            value={snapshot.enabled}
            savedMessage={(next) =>
              `Tracking in chat ${next ? 'turned on' : 'turned off'}`
            }
          />
        ) : (
          <StateChip warning>Tracking isn’t available</StateChip>
        )}
      </Section>
      <Section
        title="Trackers"
        description={
          empty ? kept : `${kept} Open one to see its latest entries.`
        }
        icon={CalendarClock}
        anchor="trackers"
      >
        {!empty && (
          <ul className="settings-row-list" aria-label="Saved trackers">
            {snapshot.items.map((tracker) => (
              <TrackerRow
                key={tracker.tracker_id}
                tracker={tracker}
                mutation={mutation}
              />
            ))}
          </ul>
        )}
        <div className="settings-tracker-add">
          <p className="muted">
            {empty ? 'No trackers yet. ' : ''}
            {tracking
              ? `To ${empty ? 'start one' : 'add a tracker or log an entry'}, ask Row-Bot in a chat, like “Track my water, 8 glasses a day” or “Log my sleep every morning”.`
              : snapshot.tool_available
                ? 'Turn on “Track in chat” above, then ask Row-Bot in a chat to add a tracker, like “Track my water, 8 glasses a day”.'
                : 'Trackers are added by asking Row-Bot in a chat.'}
          </p>
          {tracking && newChat && (
            <Button onClick={() => newChat(START_TRACKING_DRAFT)}>
              <SquarePen size={15} aria-hidden />
              Start a tracker in chat
            </Button>
          )}
        </div>
      </Section>
      {showDanger && snapshot.items.length > 0 && (
        <SettingsDangerZone>
          <TrackerDangerAction mutation={mutation} />
        </SettingsDangerZone>
      )}
    </div>
  );
}

/** Delete every tracker row: a reviewed deletion with its own confirmation. */
export function TrackerDangerAction({
  mutation,
}: {
  mutation: SettingsMutationIO;
}) {
  return (
    <DangerAction
      title="Delete all trackers"
      description="Removes every tracker and all their entries. This cannot be undone."
    >
      <TrackerDeleteAll mutation={mutation} />
    </DangerAction>
  );
}

type SavedTracker = SettingsSnapshot['tracker']['items'][number];

/**
 * A reviewed tracker deletion: every tracker, or one with its entries.
 * Review first, confirm second; an unconfirmed outcome is only re-read.
 */
function useTrackerDeletion(
  mutation: SettingsMutationIO,
  tracker?: Pick<SavedTracker, 'tracker_id' | 'name'>,
) {
  const notify = useNotify();
  const [review, setReview] = useState<SettingsMutationReview | null>(null);
  const [request, setRequest] = useState<SettingsMutationRequest | null>(null);
  const [pendingCommand, setPendingCommand] = useState('');
  const [busy, setBusy] = useState<'review' | 'delete' | ''>('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const abort = useRef<AbortController | null>(null);
  // One tracker's row goes once it is deleted: say so where it stays seen.
  const deleted = (message: string) =>
    tracker ? notify(`${tracker.name} deleted.`) : setNotice(message);

  useEffect(() => {
    if (review && review.settings_revision !== mutation.revision) {
      setReview(null);
      setRequest(null);
      setNotice('Tracker data changed. Review the deletion again.');
    }
  }, [mutation.revision, review]);
  useEffect(() => () => abort.current?.abort(), []);

  async function reviewDeletion() {
    if (busy || pendingCommand) return;
    const next: SettingsMutationRequest = tracker
      ? {
          settings_revision: mutation.revision,
          page: 'tracker',
          field: 'delete_tracker',
          value: tracker.tracker_id,
        }
      : {
          settings_revision: mutation.revision,
          page: 'tracker',
          field: 'delete_all',
          value: true,
        };
    abort.current?.abort();
    abort.current = new AbortController();
    setBusy('review');
    setError('');
    setNotice('');
    try {
      const result = await mutation.review(next, abort.current.signal);
      if (
        result.operation !== 'settings.update' ||
        result.settings_revision !== next.settings_revision ||
        result.page !== next.page ||
        result.field !== next.field
      )
        throw { code: 'settings_review_changed' };
      setRequest(next);
      setReview(result);
    } catch (cause) {
      if (!abort.current.signal.aborted) setError(clientError(cause).message);
    } finally {
      setBusy('');
    }
  }

  async function confirmDeletion() {
    if (!review || !request || busy) return;
    const commandId = crypto.randomUUID();
    const approvedReview = review;
    const approvedRequest = request;
    setPendingCommand(commandId);
    setReview(null);
    setRequest(null);
    setBusy('delete');
    setError('');
    setNotice('');
    try {
      const receipt = await mutation.execute(
        approvedRequest,
        approvedReview,
        commandId,
      );
      if (receipt.status === 'completed' && receipt.snapshot) {
        setPendingCommand('');
        mutation.onSnapshot(receipt.snapshot);
        deleted('All tracker data deleted.');
      } else if (receipt.status === 'partial') {
        setNotice(
          "Row-Bot couldn't confirm the deletion. Check again before retrying.",
        );
      } else {
        setPendingCommand('');
        setError('The reviewed deletion was rejected. Review it again.');
      }
    } catch (cause) {
      setError(clientError(cause).message);
      setNotice(
        'The deletion outcome is unconfirmed. It was not automatically repeated.',
      );
    } finally {
      setBusy('');
    }
  }

  function cancelDeletion() {
    setReview(null);
    setRequest(null);
    setNotice('Deletion cancelled. No tracker data was changed.');
  }

  async function checkReceipt() {
    if (!pendingCommand || busy) return;
    abort.current?.abort();
    abort.current = new AbortController();
    setBusy('delete');
    setError('');
    try {
      const receipt = await mutation.receipt(
        pendingCommand,
        abort.current.signal,
      );
      if (receipt.status === 'partial') {
        setNotice('The original deletion outcome is still unconfirmed.');
        return;
      }
      setPendingCommand('');
      if (receipt.status === 'completed' && receipt.snapshot) {
        mutation.onSnapshot(receipt.snapshot);
        deleted('All tracker data deletion confirmed.');
      } else {
        setError('The original reviewed deletion was rejected.');
      }
    } catch (cause) {
      if (abort.current.signal.aborted) return;
      setError(clientError(cause).message);
      if (cutShort(cause)) {
        setPendingCommand('');
        setNotice('');
        showSavedState(mutation);
      }
    } finally {
      setBusy('');
    }
  }

  return {
    review,
    pendingCommand,
    busy,
    error,
    notice,
    reviewDeletion,
    confirmDeletion,
    cancelDeletion,
    checkReceipt,
  };
}

/** One saved tracker: what it counts, its last entry and its own Delete. */
function TrackerRow({
  tracker,
  mutation,
}: {
  tracker: SavedTracker;
  mutation: SettingsMutationIO;
}) {
  const deletion = useTrackerDeletion(mutation, tracker);
  const { review, pendingCommand, busy, error, notice } = deletion;
  const [open, setOpen] = useState(false);
  const entriesId = useId();
  return (
    <li>
      <span className="settings-row-list-icon" aria-hidden>
        {tracker.icon || <Activity size={15} aria-hidden />}
      </span>
      <button
        type="button"
        className="settings-row-list-text settings-tracker-open"
        aria-expanded={open}
        aria-controls={open ? entriesId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <strong>
          {tracker.name}
          <ChevronRight
            className="settings-tracker-chevron"
            size={14}
            aria-hidden
          />
        </strong>
        <small>
          {trackerKinds[tracker.kind] ?? humanizeToken(tracker.kind)}
          {tracker.unit ? ` · ${tracker.unit}` : ''}
          {tracker.last_event_at ? (
            <>
              {' · Last '}
              {/^\d{4}-\d{2}-\d{2}$/.test(tracker.last_event_at) ? (
                // A day without a time (sleep is dated by its morning): the
                // day, as the entries show it, never "7 hours ago".
                <time dateTime={tracker.last_event_at}>
                  {trackerEntryTime(tracker.last_event_at)}
                </time>
              ) : (
                <time
                  dateTime={tracker.last_event_at}
                  title={absoluteTime(tracker.last_event_at)}
                >
                  {relativeTime(tracker.last_event_at)}
                </time>
              )}
            </>
          ) : (
            ' · No entries yet'
          )}
        </small>
      </button>
      <span className="settings-row-list-meta settings-tracker-meta">
        {tracker.entry_count === 1
          ? '1 entry'
          : `${tracker.entry_count} entries`}
        <IconButton
          size="sm"
          label={`Delete ${tracker.name}`}
          disabled={!!busy || !!review || !!pendingCommand}
          onClick={() => void deletion.reviewDeletion()}
        >
          <Trash2 size={15} aria-hidden />
        </IconButton>
      </span>
      {(review || pendingCommand || error || notice) && (
        <div
          className="settings-row-list-confirm"
          role="group"
          aria-label={`Delete ${tracker.name}`}
          aria-busy={!!busy}
        >
          {review && (
            <>
              <p role="status">{review.value_summary}</p>
              <div className="settings-control-actions">
                <Button
                  variant="danger"
                  disabled={!!busy}
                  onClick={() => void deletion.confirmDeletion()}
                >
                  Delete tracker
                </Button>
                <Button
                  variant="ghost"
                  disabled={!!busy}
                  onClick={deletion.cancelDeletion}
                >
                  Keep it
                </Button>
              </div>
            </>
          )}
          {pendingCommand && (
            <Button
              disabled={!!busy}
              onClick={() => void deletion.checkReceipt()}
            >
              {busy === 'delete' ? 'Checking…' : 'Check again'}
            </Button>
          )}
          {error && <p role="alert">{error}</p>}
          {notice && !review && <p role="status">{notice}</p>}
        </div>
      )}
      {open && <TrackerEntries id={entriesId} tracker={tracker} />}
    </li>
  );
}

/** A saved value in plain words: Yes or No, Started or Ended, “8 glasses”. */
function trackerEntryValue(value: string, unit: string | null) {
  const text = value.trim();
  const word = text.toLowerCase();
  if (word === 'true' || word === 'yes') return 'Yes';
  if (word === 'false' || word === 'no') return 'No';
  if (word === 'started' || word === 'ended') return humanizeToken(word);
  if (!unit || !/^-?\d+(?:\.\d+)?$/.test(text)) return text;
  const range = /^\d+\s*[-–]\s*(\d+)$/.exec(unit.trim());
  return range ? `${text} / ${range[1]}` : `${text} ${unit}`;
}

/** A date-only entry is that local day, not midnight UTC. */
function trackerEntryTime(at: string) {
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(at);
  if (!day) return absoluteTime(at) || at;
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(
    new Date(Number(day[1]), Number(day[2]) - 1, Number(day[3])),
  );
}

/**
 * One tracker's latest entries, newest first and read-only: read again when
 * the saved tracker changes. Entries are added or changed by asking in chat.
 */
function TrackerEntries({
  id,
  tracker,
}: {
  id: string;
  tracker: SavedTracker;
}) {
  const controller = useContext(RuntimeContext)?.controller;
  const [page, setPage] = useState<TrackerEntryPage | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    const read = controller
      ? controller.trackerEntries(tracker.tracker_id, abort.signal)
      : Promise.reject({ code: 'capability_unavailable' });
    read.then(
      (value) => {
        if (abort.signal.aborted) return;
        setPage(value);
        setError('');
      },
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [
    controller,
    tracker.tracker_id,
    tracker.entry_count,
    tracker.last_event_at,
    attempt,
  ]);
  const shown = page?.items.length ?? 0;
  return (
    <div
      id={id}
      className="settings-tracker-entries"
      role="region"
      aria-label={`${tracker.name} entries`}
      aria-busy={!page && !error}
    >
      {error ? (
        <>
          <p role="alert">{error}</p>
          <Button
            onClick={() => {
              setError('');
              setAttempt((value) => value + 1);
            }}
          >
            Try again
          </Button>
        </>
      ) : !page ? (
        <p className="muted">Loading entries…</p>
      ) : !shown ? (
        <p className="muted">No entries yet.</p>
      ) : (
        <>
          <p className="muted">
            {page.total > shown
              ? `Latest ${shown} of ${page.total.toLocaleString()} entries`
              : page.total === 1
                ? '1 entry'
                : `${page.total} entries`}
          </p>
          <ol className="settings-tracker-entry-list">
            {page.items.map((entry, index) => (
              <li key={index}>
                <time dateTime={entry.at}>{trackerEntryTime(entry.at)}</time>
                <span>{trackerEntryValue(entry.value, tracker.unit)}</span>
                {entry.note && <small>{entry.note}</small>}
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}

function TrackerDeleteAll({ mutation }: { mutation: SettingsMutationIO }) {
  const {
    review,
    pendingCommand,
    busy,
    error,
    notice,
    reviewDeletion,
    confirmDeletion: deleteAll,
    cancelDeletion,
    checkReceipt,
  } = useTrackerDeletion(mutation);

  return (
    <div className="settings-saved-control" aria-busy={!!busy}>
      {!review && !pendingCommand && (
        <Button
          variant="danger"
          disabled={!!busy}
          onClick={() => void reviewDeletion()}
        >
          {busy === 'review' ? 'Reviewing deletion…' : 'Delete all trackers'}
        </Button>
      )}
      {review && (
        <>
          <p role="status">{review.value_summary}</p>
          <div className="settings-control-actions">
            <Button
              variant="danger"
              disabled={!!busy}
              onClick={() => void deleteAll()}
            >
              Confirm permanent deletion
            </Button>
            <Button variant="ghost" disabled={!!busy} onClick={cancelDeletion}>
              Cancel
            </Button>
          </div>
        </>
      )}
      {pendingCommand && (
        <Button disabled={!!busy} onClick={() => void checkReceipt()}>
          {busy === 'delete' ? 'Checking…' : 'Check again'}
        </Button>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
    </div>
  );
}

/** After an account action, or a change that was cut short, the page shows what is saved now (B263). */
function showSavedState(mutation: SettingsMutationIO) {
  // A failed reload keeps the page as it was; the action's own result shows.
  mutation.refreshSnapshot?.().then(mutation.onSnapshot, () => undefined);
}

type AccountItem = SettingsSnapshot['accounts']['github'];
type AccountState =
  'connected' | 'reconnect' | 'unchecked' | 'not_connected' | 'unavailable';
/**
 * One status per account (B263), from the saved snapshot, which reports
 * what the last Check found. Google's Gmail and Calendar are one account.
 */
function accountState(states: AccountItem['authentication_state'][]) {
  if (states.some((state) => state === 'invalid' || state === 'expired'))
    return 'reconnect';
  if (states.includes('connected')) return 'connected';
  if (
    states.some(
      (state) =>
        state === 'saved_unchecked' || state === 'configured_unchecked',
    )
  )
    return 'unchecked';
  if (states.every((state) => state === 'unavailable')) return 'unavailable';
  return 'not_connected';
}
/** The same words as each account's app page: signed in or not, and a sign-in that stopped working. */
const ACCOUNT_STATES: Record<AccountState, { tone: Tone; label: string }> = {
  connected: { tone: 'success', label: 'Signed in' },
  reconnect: { tone: 'warning', label: 'Sign-in expired' },
  unchecked: { tone: 'info', label: 'Not checked yet' },
  not_connected: { tone: 'neutral', label: 'Not signed in' },
  unavailable: { tone: 'neutral', label: 'Status unavailable' },
};
/** A sign-in exists (checked or not), so its setup guide is folded away. */
function signedIn(state: AccountState) {
  return state !== 'not_connected' && state !== 'unavailable';
}

/**
 * Check (or Reconnect when a sign-in expired) and a quiet Disconnect. With
 * `nextInGuide` the open guide holds the one next step, so neither shows.
 */
function AccountActions({
  name,
  state,
  locked,
  onCheck,
  onReconnect,
  reconnectLabel = 'Sign in again',
  onDisconnect,
  nextInGuide = false,
}: {
  name: string;
  state: AccountState;
  locked: boolean;
  onCheck: () => void;
  onReconnect?: () => void;
  reconnectLabel?: string;
  onDisconnect?: () => void;
  nextInGuide?: boolean;
}) {
  if (state === 'not_connected') return null;
  return (
    <>
      {nextInGuide ? null : state === 'reconnect' && onReconnect ? (
        <Button
          aria-label={`${reconnectLabel}${reconnectLabel === 'Reconnect' ? '' : ' to'} ${name}`}
          disabled={locked}
          onClick={onReconnect}
        >
          <RotateCw size={14} aria-hidden />
          {reconnectLabel}
        </Button>
      ) : (
        <Button
          variant="ghost"
          aria-label={`Check ${name}`}
          disabled={locked}
          onClick={onCheck}
        >
          <CheckCircle2 size={14} aria-hidden />
          Check
        </Button>
      )}
      {onDisconnect && state !== 'unavailable' && (
        <Button
          variant="ghost"
          aria-label={`Disconnect ${name}`}
          disabled={locked}
          onClick={onDisconnect}
        >
          <Unlink size={14} aria-hidden />
          Disconnect
        </Button>
      )}
    </>
  );
}

/**
 * One account (B263): a row with one status, who and how, and labelled
 * actions; its switches as sub-rows; and its setup guide, folded away once
 * signed in.
 */
function AccountRow({
  anchor,
  name,
  icon,
  tone,
  state,
  meta,
  actions,
  feedback,
  guide,
  guideOpen,
  guideFolded,
  alternative,
  children,
}: {
  anchor: string;
  name: string;
  icon: ReactNode;
  tone: NonNullable<Parameters<typeof SettingsItem>[0]['tone']>;
  state: AccountState;
  meta: ReactNode;
  actions?: ReactNode;
  feedback?: ReactNode;
  guide: ConnectStep[];
  /** Open the guide, and drop its "Done", although the account is signed in (nothing else fixes it). */
  guideOpen?: boolean;
  /** Fold the guide while the row shows its own steps (a sign-in code); it opens again after. */
  guideFolded?: boolean;
  /** Another way to connect, offered under the guide's steps while it isn't done (EC-B1). */
  alternative?: ReactNode;
  children?: ReactNode;
}) {
  const done = signedIn(state) && !guideOpen;
  return (
    <div className="settings-account" data-setting-anchor={anchor}>
      <SettingsItem
        icon={icon}
        tone={tone}
        bind={false}
        className="settings-account-row"
        label={
          <>
            {name}
            <StatusDot {...ACCOUNT_STATES[state]} showLabel />
          </>
        }
        help={meta}
        control={actions}
      >
        {feedback}
      </SettingsItem>
      {children}
      <Disclosure
        // A new disclosure when the account is signed in or no longer is, so
        // the guide folds once it is done and opens when it isn't (G1); the
        // person may still open or fold it in between.
        key={done ? 'done' : guideFolded ? 'folded' : 'to-do'}
        className="settings-group-disclosure settings-divided settings-account-guide"
        summary={`How to set up ${name}`}
        meta={`${done ? 'Done · ' : ''}${guide.length} ${guide.length === 1 ? 'step' : 'steps'}`}
        defaultOpen={!done && !guideFolded}
      >
        <ConnectSheet title={`Connect ${name}`} titleHidden steps={guide} />
        {!done && alternative}
      </Disclosure>
    </div>
  );
}

/**
 * An account's access switch as a sub-row, with "All actions · Choose" (or "3 of 5 actions"):
 * the operations are chosen in a small dialog (B263).
 */
function AccessSwitch({
  mutation,
  field,
  label,
  help,
  value,
  lists,
  more,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  help: string;
  value: boolean | null;
  lists: { field: string; label: string; value: string[]; options: string[] }[];
  /** One more line under the status (a Google product one of several accounts hasn't allowed). */
  more?: ReactNode;
}) {
  const [choosing, setChoosing] = useState(false);
  const total = lists.reduce((sum, list) => sum + list.options.length, 0);
  const on = lists.reduce(
    (sum, list) =>
      sum + list.options.filter((option) => list.value.includes(option)).length,
    0,
  );
  const status = (
    <>
      <StatusLine
        action={
          <Button
            className="settings-link"
            aria-label={`Choose ${label} actions`}
            onClick={() => setChoosing(true)}
          >
            Choose
          </Button>
        }
      >
        {on === total ? 'All actions' : `${on} of ${total} actions`}
      </StatusLine>
      {more}
    </>
  );
  return (
    <>
      {value === null ? (
        <SettingsItem sub label={label} help={help} status={status} />
      ) : (
        <SwitchSetting
          mutation={mutation}
          field={field}
          label={label}
          hint={help}
          value={value}
          row={{ sub: true, status }}
        />
      )}
      <ModalTask
        open={choosing}
        onOpenChange={setChoosing}
        title={`${label}: actions`}
        description="Row-Bot uses only the actions ticked here. Sending, posting and deleting still ask first."
      >
        <div className="stack">
          {lists.map((list) => (
            <ChoiceListSetting
              key={list.field}
              mutation={mutation}
              field={list.field}
              label={list.label}
              value={list.value}
              options={list.options}
            />
          ))}
        </div>
      </ModalTask>
    </>
  );
}

/** Opens the system file picker for Google's sign-in file. */
function SignInFileButton({
  disabled,
  onFile,
}: {
  disabled: boolean;
  onFile: (file: File | undefined) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".json,application/json"
        // Opened by its button; never a visible (1px) control of its own.
        hidden
        onChange={(event) => {
          onFile(event.target.files?.[0]);
          event.target.value = '';
        }}
      />
      <Button
        aria-label="Choose Google sign-in file"
        disabled={disabled}
        onClick={() => input.current?.click()}
      >
        Choose file…
      </Button>
    </>
  );
}

function GitHubAccount({
  account,
  mutation,
  access,
  auth,
}: {
  account: AccountItem;
  mutation: SettingsMutationIO;
  access: GitHubAccess | null;
  /** Sign in with GitHub (GH1), once Row-Bot's GitHub app is registered. */
  auth: AccountAuth | null;
}) {
  const state = accountState([account.authentication_state]);
  const place = usePlace();
  const usable = access && access.snapshot;
  const source = access?.snapshot?.credential_source;
  // Row-Bot's own GitHub app: a code entered on GitHub's page, nothing to install or paste.
  const withCode = auth?.snapshot?.configured === true;
  const login = auth?.snapshot?.address ?? '';
  const how =
    source === 'github_sign_in'
      ? // The row already says "Signed in": who, like Google's address.
        login || 'With your GitHub sign-in'
      : source === 'github_cli'
        ? `Through the GitHub CLI on ${place.name}`
        : account.credential?.source === 'environment' ||
            source === 'environment'
          ? 'With a token from your environment'
          : account.credential?.configured || source === 'keyring'
            ? 'With a token in your keychain'
            : '';
  // Without the CLI a sign-in that stopped working is fixed in the guide.
  // Its sign-in opens a console on the computer Row-Bot runs on: the desktop
  // app there offers it, other devices use a token.
  const cli = access?.snapshot?.cli_installed === true && access.onThisComputer;
  const signIn: ConnectStep | null =
    withCode && auth
      ? {
          id: 'sign-in',
          text: 'Sign in to GitHub with a code: Row-Bot shows it here, and you enter it on GitHub’s page on this device or any other.',
          done: source === 'github_sign_in' && signedIn(state),
          children: (
            <div className="action-cluster">
              <Button
                variant="primary"
                className="small"
                disabled={auth.locked || access?.locked}
                onClick={auth.start}
              >
                Sign in with GitHub
              </Button>
            </div>
          ),
        }
      : null;
  const otherWays: ConnectStep[] = [
    {
      id: 'token',
      text: `Sign in with the GitHub CLI ${place.on}, or create a fine-grained token for the repositories Row-Bot should use.`,
      link: {
        href: ACCOUNT_LINKS.githubToken,
        label: 'Create a token',
      },
      children: usable && cli && (
        <div className="action-cluster">
          <Button
            className="small"
            disabled={access.locked}
            onClick={() => access.send('cli_login')}
          >
            Sign in with the GitHub CLI
          </Button>
        </div>
      ),
    },
    {
      id: 'paste',
      text: 'If you made a token, paste it here. It stays in your keychain.',
      done: account.credential?.configured === true,
      children: (
        <SecretSetting
          mutation={mutation}
          field="github.credential"
          label="GitHub token"
          configured={account.credential?.configured ?? false}
          source={account.credential?.source}
          fingerprint={account.credential?.fingerprint}
        />
      ),
    },
  ];
  const check: ConnectStep = {
    id: 'check',
    text: 'Check that Row-Bot can reach GitHub. No account? Public repositories work without one.',
    done: state === 'connected',
    children: usable && (
      <div className="action-cluster">
        {!signedIn(state) && (
          <Button
            className="small"
            disabled={access.locked}
            onClick={() => access.send('check')}
          >
            Check GitHub
          </Button>
        )}
        <Button
          variant="ghost"
          className="small"
          disabled={access.locked}
          onClick={() => access.send('anonymous')}
        >
          Use public access only
        </Button>
      </div>
    ),
  };
  const signedInHere = source === 'github_sign_in';
  // Sign in with GitHub on the app's page (GH1) lands here and starts it: one press, then GitHub's code.
  const [params, setParams] = useSearchParams();
  const asked = params.get('sign_in') === '1';
  const startedHere = useRef(false);
  useEffect(() => {
    if (!asked || startedHere.current || !auth?.snapshot) return;
    startedHere.current = true;
    setParams(
      (now) => {
        now.delete('sign_in');
        return now;
      },
      { replace: true },
    );
    if (withCode && !signedIn(state) && !auth.locked) auth.start();
  }, [asked, auth, withCode, state, setParams]);
  return (
    <AccountRow
      anchor="github"
      name="GitHub"
      icon={<GitBranch size={16} aria-hidden />}
      tone="neutral"
      state={state}
      meta={
        signedIn(state)
          ? [how, state === 'reconnect' ? 'its sign-in stopped working' : '']
              .filter(Boolean)
              .join(' · ')
          : 'Issues, pull requests and code. Public repositories work without it.'
      }
      actions={
        usable && (
          <AccountActions
            name="GitHub"
            state={state}
            locked={access.locked || Boolean(auth?.locked)}
            onCheck={() => access.send('check')}
            onReconnect={
              signedInHere && withCode && auth
                ? auth.start
                : cli
                  ? () => access.send('cli_refresh')
                  : undefined
            }
            // The GitHub CLI's refresh isn't a sign-in.
            reconnectLabel={signedInHere && withCode ? undefined : 'Reconnect'}
            onDisconnect={signedInHere && auth ? auth.disconnect : undefined}
          />
        )
      }
      feedback={
        <>
          {auth?.feedback}
          {access?.feedback}
        </>
      }
      guideOpen={state === 'reconnect' && !cli && !withCode}
      guideFolded={auth?.showingCode}
      guide={
        signIn
          ? [
              {
                ...signIn,
                children: (
                  <>
                    {signIn.children}
                    <Disclosure
                      className="settings-group-disclosure"
                      summary="Use a token or the GitHub CLI instead"
                      meta="Optional"
                    >
                      <ConnectSheet
                        title="Connect GitHub with a token or the GitHub CLI"
                        titleHidden
                        steps={otherWays}
                      />
                    </Disclosure>
                  </>
                ),
              },
              check,
            ]
          : [...otherWays, check]
      }
    />
  );
}

/**
 * Google's products through Google's own servers (G2): one Google sign-in
 * allows those chosen, and each has its own switch and actions. Services are
 * the Google Cloud services the product's server needs turned on.
 */
type GoogleProduct = GoogleProducts[number];

const GOOGLE_PRODUCTS: {
  key: GoogleProduct;
  name: string;
  help: string;
  options: string[];
  services: string[];
}[] = [
  {
    key: 'gmail',
    name: 'Gmail',
    help: 'Search, read and draft email. Sending asks you first.',
    options: [
      'search_gmail',
      'get_gmail_message',
      'get_gmail_thread',
      'create_gmail_draft',
      'send_gmail_message',
    ],
    services: ['gmailmcp.googleapis.com', 'gmail.googleapis.com'],
  },
  {
    key: 'calendar',
    name: 'Calendar',
    help: 'See and add events. Changing or deleting asks you first.',
    options: [
      'get_current_datetime',
      'search_events',
      'create_calendar_event',
      'create_calendar_events',
      'update_calendar_event',
      'delete_calendar_event',
    ],
    services: ['calendarmcp.googleapis.com', 'calendar-json.googleapis.com'],
  },
  {
    key: 'google_drive',
    name: 'Drive',
    help: 'Search, read and add files. Sharing and the bin ask you first.',
    options: [
      'drive_search_files',
      'drive_read_file',
      'drive_create_file',
      'drive_share_file',
      'drive_trash_file',
    ],
    services: ['drivemcp.googleapis.com', 'drive.googleapis.com'],
  },
  {
    key: 'google_docs',
    name: 'Docs',
    help: 'Read and edit documents. Edits ask you first.',
    options: ['docs_read', 'docs_append_text', 'docs_replace_text'],
    services: ['docsmcp.googleapis.com', 'docs.googleapis.com'],
  },
  {
    key: 'google_sheets',
    name: 'Sheets',
    help: 'Read and change spreadsheets. Changes ask you first.',
    options: [
      'sheets_get_values',
      'sheets_update_values',
      'sheets_append_rows',
    ],
    services: ['sheetsmcp.googleapis.com', 'sheets.googleapis.com'],
  },
  {
    key: 'google_tasks',
    name: 'Tasks',
    help: 'See, add and finish tasks. Deleting asks you first.',
    options: [
      'tasks_list',
      'tasks_list_lists',
      'tasks_create',
      'tasks_complete',
      'tasks_delete',
    ],
    services: ['tasksmcp.googleapis.com'],
  },
];

/**
 * A signed-in account's line, then what Hands-off changes, said once: each
 * product row says what asks you first.
 */
function withHandsOff(line: string) {
  return (
    <>
      {line}
      <br />
      With Hands-off, nothing asks first.
    </>
  );
}

/** Google Cloud's page that turns on these products' services in the person's own project. */
function googleServicesLink(products: GoogleProduct[]): string {
  const services = GOOGLE_PRODUCTS.filter((product) =>
    products.includes(product.key),
  ).flatMap((product) => product.services);
  return `https://console.cloud.google.com/flows/enableapi?apiid=${services.join(',')}`;
}

function GoogleAccount({
  accounts,
  mutation,
  auth,
}: {
  accounts: SettingsSnapshot['accounts'];
  mutation: SettingsMutationIO;
  auth: AccountAuth | null;
}) {
  const items = GOOGLE_PRODUCTS.map((product) => ({
    ...product,
    item: accounts[product.key],
  }));
  const state = accountState(
    items
      .filter(({ key }) => key === 'gmail' || key === 'calendar')
      .map(({ item }) => item.authentication_state),
  );
  const configured = items.some(({ item }) => item.configured);
  const usable = auth && auth.snapshot;
  // A Web application client that doesn't list Row-Bot's public callback: a
  // Desktop app client, made and pasted as the guide shows, replaces it.
  const wrongClient = auth?.snapshot?.sign_in_blocker === 'redirect_not_listed';
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  // A client saved here this visit: after an ended Testing sign-in, signing
  // in leads only once step 2 has a new client (the fix comes first).
  const [newClient, setNewClient] = useState(false);
  // What the sign-in allows: Google lets the person untick any product.
  const allowed = signedIn(state)
    ? items.filter(({ item }) =>
        signedIn(accountState([item.authentication_state])),
      )
    : [];
  // Every connected Google account, the default first (EC-G4); with one, the row reads as it always did.
  const googleAccounts = auth?.snapshot?.google_accounts ?? [];
  const several = googleAccounts.length > 1;
  // With several accounts a product is on once any of them allows it; each row says which don't (EC-G4b).
  const allowedKeys = several
    ? GOOGLE_PRODUCTS.map(({ key }) => key).filter((key) =>
        googleAccounts.some((row) => (row.products ?? []).includes(key)),
      )
    : allowed.map(({ key }) => key);
  // What the next sign-in asks for: what is allowed now, else Gmail and Calendar.
  const [chosen, setChosen] = useState<GoogleProduct[] | null>(null);
  const asking: GoogleProduct[] =
    chosen ?? (allowedKeys.length ? allowedKeys : ['gmail', 'calendar']);
  const asked = (product: GoogleProduct) =>
    asking.includes(product)
      ? asking.filter((key) => key !== product)
      : GOOGLE_PRODUCTS.map(({ key }) => key).filter(
          (key) => key === product || asking.includes(key),
        );
  // When Google said the sign-in ends: a client still in Testing.
  const ends = parseTimestamp(auth?.snapshot?.sign_in_ends_at ?? null);
  const ended = Boolean(ends && ends.getTime() <= Date.now());
  const endsOn = ends ? absoluteTime(ends) : '';
  const testing =
    'Google ends sign-ins from a client in Testing after 7 days. A Personal mode client (step 1) doesn’t need that.';
  // Who is signed in ("you@gmail.com"); a sign-in from before 5.6 didn't ask Google for it, and
  // the row already says "Signed in".
  const who = several
    ? `${googleAccounts.length} Google accounts`
    : auth?.snapshot?.address || 'Your Google account';
  // Signing in again for one more product keeps those allowed now: with
  // several accounts, those the chosen account allows, signed in as it.
  const allow = (product: GoogleProduct, row?: GoogleAccountSummary) =>
    auth?.signInFor(
      GOOGLE_PRODUCTS.map(({ key }) => key).filter(
        (key) =>
          key === product ||
          (row ? (row.products ?? []) : allowedKeys).includes(key),
      ),
      row?.id,
    );
  // The accounts that haven't allowed a product (several accounts only).
  const without = (product: GoogleProduct) =>
    several
      ? googleAccounts.filter((row) => !(row.products ?? []).includes(product))
      : [];
  const turnOn = (
    product: (typeof items)[number],
    rows: GoogleAccountSummary[],
  ) =>
    usable &&
    auth.canSignIn &&
    (rows.length > 1 ? (
      <Menu
        label={`Turn on ${product.name} for an account`}
        className="settings-link"
        variant="ghost"
        disabled={auth.locked || !configured}
        actions={rows.map((row) => ({
          label: row.address || 'Google account',
          description: row.default ? 'Default' : undefined,
          onSelect: () => allow(product.key, row),
        }))}
      >
        Turn on
      </Menu>
    ) : (
      <Button
        className="settings-link"
        aria-label={
          rows.length
            ? `Turn on ${product.name} for ${rows[0].address || 'this account'}: Google asks you to allow it`
            : `Turn on ${product.name}: Google asks you to allow it`
        }
        disabled={auth.locked || !configured}
        onClick={() => allow(product.key, rows[0])}
      >
        Turn on
      </Button>
    ));
  return (
    <AccountRow
      anchor="google"
      name="Google"
      icon={<Mail size={16} aria-hidden />}
      tone="5"
      state={state}
      meta={
        state === 'reconnect' && ended
          ? `Google ended this sign-in on ${endsOn}: its client is in Testing, and Google ends those after 7 days. Make a Personal mode client (step 1), then sign in once more.`
          : state === 'reconnect'
            ? 'Google · the sign-in expired or was turned down'
            : ends && signedIn(state)
              ? withHandsOff(
                  `${who} · this sign-in ends on ${endsOn}. ${testing}`,
                )
              : state === 'unchecked'
                ? withHandsOff(`${who} · Check confirms it works`)
                : signedIn(state)
                  ? withHandsOff(who)
                  : 'Gmail, Calendar, Drive, Docs, Sheets and Tasks. Sending, sharing and deleting ask you first.'
      }
      actions={
        usable && (
          <AccountActions
            name="Google"
            state={state}
            locked={auth.locked}
            onCheck={auth.check}
            onReconnect={
              configured && auth.canSignIn
                ? () => auth.signInFor(asking)
                : undefined
            }
            // With several accounts, each is removed from its own row.
            onDisconnect={several ? undefined : auth.disconnect}
            nextInGuide={ended}
          />
        )
      }
      feedback={auth?.feedback}
      guideOpen={ended}
      // Google's own set-up is long: Composio, labelled and secondary (EC-B1).
      alternative={
        usable &&
        !signedIn(state) && (
          <ComposioOffer app="Gmail" skips="Google Cloud set-up" />
        )
      }
      guide={[
        {
          // One client everywhere (EC-G3): another device pastes back the
          // address Google's sign-in ends on.
          id: 'quick',
          text: 'Open Google’s Quick setup and keep what it suggests: Desktop app, and “Use this client for an AI-powered agent”. Then agree and choose Continue.',
          note: GOOGLE_YOURS,
          link: {
            href: ACCOUNT_LINKS.googlePersonalDesktop,
            label: 'Open Quick setup',
          },
          // An ended Testing sign-in needs a new client: this step is the fix.
          done: configured && !wrongClient && !ended,
        },
        {
          id: 'client',
          text: 'Paste the Client ID and Client secret Google shows. They stay in your keychain.',
          done: configured && !wrongClient && !ended,
          children: usable && (
            <form
              className="stack"
              onSubmit={(event) => {
                event.preventDefault();
                auth.saveGoogleClient(clientId, clientSecret);
                setNewClient(true);
                setClientSecret('');
              }}
            >
              <Field label="Client ID">
                <Input
                  value={clientId}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={
                    configured
                      ? 'Saved; paste another to replace it'
                      : 'Ends in …apps.googleusercontent.com'
                  }
                  onChange={(event) => setClientId(event.target.value)}
                />
              </Field>
              <Field label="Client secret">
                <Input
                  type="password"
                  value={clientSecret}
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={
                    configured
                      ? 'Saved; paste another to replace it'
                      : 'The secret Google shows with the ID'
                  }
                  onChange={(event) => setClientSecret(event.target.value)}
                />
              </Field>
              <div className="action-cluster">
                <Button
                  type="submit"
                  className="small"
                  aria-label="Save Google client"
                  disabled={
                    auth.locked || !clientId.trim() || !clientSecret.trim()
                  }
                >
                  Save
                </Button>
                <span className="muted">or use a client file you have</span>
                <SignInFileButton
                  disabled={auth.locked}
                  onFile={(file) => {
                    if (file) setNewClient(true);
                    auth.importFile(file);
                  }}
                />
              </div>
            </form>
          ),
        },
        {
          id: 'products',
          text: 'Turn on Google’s servers for Row-Bot in your project: one page, then Enable.',
          // All of them at once: a server on gives no access by itself, and adding Drive later is then one press.
          note: 'Row-Bot reaches Google only through them, and only for what you allow when you sign in.',
          done: signedIn(state) && !ended,
          children: (
            <a
              className="button small connect-step-link"
              href={googleServicesLink(GOOGLE_PRODUCTS.map(({ key }) => key))}
              target="_blank"
              rel="noopener noreferrer"
            >
              Turn on in Google Cloud
              <ExternalLink size={12} aria-hidden />
            </a>
          ),
        },
        {
          id: 'authenticate',
          text: 'Choose what Row-Bot may use, then sign in with Google and allow it.',
          note: 'You can turn on more later, from each one’s row.',
          done: signedIn(state) && !ended,
          children:
            usable &&
            (auth.canSignIn ? (
              <div className="stack">
                <div
                  className="settings-choice-grid settings-choice-columns"
                  aria-label="Google products"
                >
                  {GOOGLE_PRODUCTS.map((product) => (
                    <label className="check-field" key={product.key}>
                      <input
                        type="checkbox"
                        checked={asking.includes(product.key)}
                        disabled={auth.locked}
                        onChange={() => setChosen(asked(product.key))}
                      />
                      {product.name}
                    </label>
                  ))}
                </div>
                <div className="action-cluster">
                  <Button
                    variant={ended && !newClient ? undefined : 'primary'}
                    className="small"
                    disabled={auth.locked || !configured || !asking.length}
                    onClick={() => auth.signInFor(asking)}
                  >
                    Sign in with Google
                  </Button>
                </div>
              </div>
            ) : (
              <p className="muted">{auth.blocked}</p>
            )),
        },
      ]}
    >
      {signedIn(state) && (
        <GoogleAccountList
          accounts={googleAccounts}
          auth={usable ? auth : null}
          canAdd={configured && Boolean(auth?.canSignIn)}
        />
      )}
      {/* What Row-Bot may do comes once there is an account: until then the guide is the one next step. */}
      {/* A lapsed sign-in shows Gmail, Calendar and whatever is on, as they were. */}
      {state !== 'not_connected' &&
        items
          .filter(
            ({ key, item }) =>
              signedIn(state) ||
              key === 'gmail' ||
              key === 'calendar' ||
              item.enabled,
          )
          .map((product) =>
            product.item.server_off && allowedKeys.includes(product.key) ? (
              <SettingsItem
                key={product.key}
                sub
                label={product.name}
                help={product.help}
                status={
                  <StatusLine
                    tone="warning"
                    action={
                      <a
                        className="settings-link"
                        href={googleServicesLink([product.key])}
                        target="_blank"
                        rel="noopener noreferrer"
                        aria-label={`Turn on Google’s ${product.name} server in Google Cloud`}
                      >
                        Turn on
                        <ExternalLink size={12} aria-hidden />
                      </a>
                    }
                  >
                    {`Google’s ${product.name} server is off in your project. Turn it on, then press Check.`}
                  </StatusLine>
                }
              />
            ) : allowedKeys.includes(product.key) || !signedIn(state) ? (
              <AccessSwitch
                key={product.key}
                mutation={mutation}
                field={`${product.key}.enabled`}
                label={product.name}
                help={product.help}
                value={product.item.enabled}
                more={
                  signedIn(state) &&
                  without(product.key).length > 0 && (
                    <StatusLine action={turnOn(product, without(product.key))}>
                      {`Not on ${without(product.key)
                        .map((row) => row.address || 'Google account')
                        .join(', ')}`}
                    </StatusLine>
                  )
                }
                lists={[
                  {
                    field: `${product.key}.operations`,
                    label: `${product.name} actions`,
                    value: product.item.operations,
                    options: product.options,
                  },
                ]}
              />
            ) : (
              <SettingsItem
                key={product.key}
                sub
                label={product.name}
                help={product.help}
                status={
                  <StatusLine action={turnOn(product, without(product.key))}>
                    Off · Google asks you once to allow it
                  </StatusLine>
                }
              />
            ),
          )}
    </AccountRow>
  );
}

const GOOGLE_YOURS =
  'It’s for your Google account only, so Google doesn’t need to verify it.';

type GoogleAccountSummary = NonNullable<
  AccountAuthSnapshot['google_accounts']
>[number];

/**
 * Several Google accounts (EC-G4): each address with its status, the default
 * marked (used when a chat doesn't say which), Make default and Remove; then
 * Add another account, which opens Google's account chooser. With one account
 * only the Add button shows: the row above already names it.
 */
function GoogleAccountList({
  accounts,
  auth,
  canAdd,
}: {
  accounts: GoogleAccountSummary[];
  auth: AccountAuth | null;
  canAdd: boolean;
}) {
  const several = accounts.length > 1;
  if (!several && !(auth && canAdd)) return null;
  return (
    <div className="settings-x-accounts">
      {several && (
        <EntityList label="Google accounts">
          {accounts.map((row) => {
            const address = row.address || 'Google account';
            const allows = GOOGLE_PRODUCTS.filter(({ key }) =>
              (row.products ?? []).includes(key),
            )
              .map(({ name }) => name)
              .join(', ');
            // The header already says Connected: a row shows a state only when it needs something.
            const state = accountState([row.state]);
            return (
              <EntityRow
                key={row.id || 'default'}
                title={address}
                icon={<Mail size={16} />}
                status={
                  state === 'connected' || state === 'unchecked'
                    ? undefined
                    : ACCOUNT_STATES[state]
                }
                meta={row.default ? `Default · ${allows}` : allows}
                action={
                  auth && (
                    <>
                      {state === 'reconnect' && auth.canSignIn && (
                        <IconButton
                          size="sm"
                          label={`Sign in again as ${address}`}
                          hint="Sign in again"
                          disabled={auth.locked}
                          onClick={() =>
                            auth.signInFor(
                              GOOGLE_PRODUCTS.map(({ key }) => key).filter(
                                (key) => (row.products ?? []).includes(key),
                              ),
                              row.id,
                            )
                          }
                        >
                          <RefreshCw size={16} aria-hidden />
                        </IconButton>
                      )}
                      {!row.default && (
                        <IconButton
                          size="sm"
                          label={`Make ${address} the default, used when a chat doesn’t say which`}
                          hint="Make default"
                          disabled={auth.locked}
                          onClick={() => auth.makeDefault(row.id)}
                        >
                          <Star size={16} aria-hidden />
                        </IconButton>
                      )}
                      <IconButton
                        size="sm"
                        label={`Remove ${address}`}
                        hint="Remove account"
                        disabled={auth.locked}
                        onClick={() =>
                          auth.removeGoogle({ id: row.id, address })
                        }
                      >
                        <Unlink size={16} aria-hidden />
                      </IconButton>
                    </>
                  )
                }
              />
            );
          })}
        </EntityList>
      )}
      {auth && canAdd && (
        <div className="settings-x-add">
          <Button
            className="small"
            aria-label="Add another Google account"
            disabled={auth.locked}
            onClick={auth.addGoogle}
          >
            <Plus size={14} aria-hidden />
            Add another account
          </Button>
        </div>
      )}
    </div>
  );
}

type XAccountSummary = NonNullable<AccountItem['x_accounts']>[number];

/**
 * Each connected X account (N7): its handle, name and numeric ID, its own
 * status and Remove; then Add another account. X signs in whichever account
 * is open in the browser, so the hint says how to add a different one.
 */
function XAccountList({
  accounts,
  auth,
  canAdd,
}: {
  accounts: XAccountSummary[];
  auth: AccountAuth | null;
  canAdd: boolean;
}) {
  return (
    <div className="settings-x-accounts">
      <EntityList label="X accounts">
        {accounts.map((row) => {
          const handle = row.username ? `@${row.username}` : 'Your X account';
          return (
            <EntityRow
              key={row.id || 'before'}
              title={
                row.username && row.name ? `${handle} · ${row.name}` : handle
              }
              icon={<AtSign size={16} />}
              status={ACCOUNT_STATES[accountState([row.state])]}
              meta={
                row.id
                  ? `ID ${row.id}`
                  : 'Signed in before Row-Bot 5.3; Check shows its name'
              }
              action={
                auth && (
                  <IconButton
                    size="sm"
                    label={`Remove ${handle}`}
                    disabled={auth.locked}
                    onClick={() => auth.removeX({ id: row.id, handle })}
                  >
                    <Unlink size={16} aria-hidden />
                  </IconButton>
                )
              }
            />
          );
        })}
      </EntityList>
      {auth && canAdd && (
        <div className="settings-x-add">
          <Button className="small" disabled={auth.locked} onClick={auth.start}>
            <Plus size={14} aria-hidden />
            Add another account
          </Button>
          <span className="muted">
            X signs in the account open in your browser. To add a different one,
            switch accounts on x.com first.
          </span>
        </div>
      )}
    </div>
  );
}

function XAccount({
  account,
  mutation,
  auth,
}: {
  account: AccountItem;
  mutation: SettingsMutationIO;
  auth: AccountAuth | null;
}) {
  const state = accountState([account.authentication_state]);
  const usable = auth && auth.snapshot;
  const accounts = account.x_accounts ?? [];
  return (
    <AccountRow
      anchor="x"
      name="X"
      icon={<AtSign size={16} aria-hidden />}
      tone="neutral"
      state={state}
      meta={
        state === 'reconnect'
          ? accounts.length > 1
            ? 'An account’s sign-in expired or was turned down'
            : 'The sign-in expired or was turned down'
          : state === 'unchecked'
            ? 'Signed in; Check confirms it works'
            : 'Post and read on X for you. Every post names its account and asks you first.'
      }
      actions={
        usable && (
          <AccountActions
            name="X"
            state={state}
            locked={auth.locked}
            onCheck={auth.check}
            onReconnect={
              account.configured && auth.canSignIn ? auth.start : undefined
            }
          />
        )
      }
      feedback={auth?.feedback}
      guide={[
        {
          id: 'app',
          text: 'In the X developer portal, create a project and an app, with OAuth 2.0 read and write turned on.',
          link: {
            href: ACCOUNT_LINKS.xPortal,
            label: 'Open the developer portal',
          },
        },
        ...(account.callback_url
          ? [
              {
                id: 'callback',
                // The address this device's sign-in returns to: on another
                // device, Row-Bot's public one. X takes several, so both work.
                text: 'Add this callback address to the app’s sign-in settings. Another device may show a different one; X accepts several, so add each one you sign in from.',
                copy: {
                  value: account.callback_url,
                  label: 'X callback address',
                },
              },
            ]
          : []),
        {
          id: 'keys',
          text: 'Paste the app’s client ID and secret.',
          done: account.configured,
          children: (
            <>
              <SecretSetting
                mutation={mutation}
                field="x.client_id"
                label="X client ID"
                configured={account.configured}
                source={account.credential?.source}
              />
              <SecretSetting
                mutation={mutation}
                field="x.client_secret"
                label="X client secret"
                configured={account.credential?.configured ?? false}
                source={account.credential?.source}
                fingerprint={account.credential?.fingerprint}
              />
            </>
          ),
        },
        {
          id: 'authenticate',
          text: 'Sign in to X in your browser.',
          done: signedIn(state),
          children:
            usable &&
            (auth.canSignIn ? (
              <div className="action-cluster">
                <Button
                  variant="primary"
                  className="small"
                  disabled={auth.locked || !account.configured}
                  onClick={auth.start}
                >
                  Connect X
                </Button>
              </div>
            ) : (
              <p className="muted">{auth.blocked}</p>
            )),
        },
      ]}
    >
      {accounts.length > 0 && (
        <XAccountList
          accounts={accounts}
          auth={usable ? auth : null}
          canAdd={Boolean(account.configured && auth?.canSignIn)}
        />
      )}
      <AccessSwitch
        mutation={mutation}
        field="x.enabled"
        label="X access"
        help="Search, read and post on X. Posting and deleting ask first."
        value={account.enabled}
        lists={[
          {
            field: 'x.read_operations',
            label: 'Read',
            value: account.read_operations,
            options: [
              'x_search',
              'x_read_tweet',
              'x_timeline',
              'x_mentions',
              'x_user_info',
            ],
          },
          {
            field: 'x.post_operations',
            label: 'Post',
            value: account.post_operations,
            options: ['x_post_tweet', 'x_reply', 'x_quote', 'x_delete_tweet'],
          },
          {
            field: 'x.engage_operations',
            label: 'Engage',
            value: account.engage_operations,
            options: [
              'x_like',
              'x_unlike',
              'x_repost',
              'x_unrepost',
              'x_bookmark',
              'x_unbookmark',
            ],
          },
        ]}
      />
    </AccountRow>
  );
}

/**
 * Outlook (N10, O1): a sign-in with Row-Bot's Microsoft app, here (this
 * computer's browser) or with a code from any other device. The person's
 * own app registration, in steps, is an option under the sign-in; it is the
 * guide itself while Row-Bot has no app of its own. Mail and Calendar share
 * the sign-in and each have a switch.
 */
function OutlookAccount({
  mail,
  calendar,
  mutation,
  auth,
}: {
  mail: AccountItem;
  calendar: AccountItem;
  mutation: SettingsMutationIO;
  auth: AccountAuth | null;
}) {
  const state = accountState([
    mail.authentication_state,
    calendar.authentication_state,
  ]);
  const configured = mail.configured;
  const usable = auth && auth.snapshot;
  const address = auth?.snapshot?.address ?? mail.address ?? '';
  const byCode = auth?.snapshot?.sign_in === 'device';
  // Row-Bot's own Microsoft app: nothing to register, so signing in is the guide.
  const rowBotApp = auth?.snapshot?.app === 'row_bot';
  const ownApp = configured && !rowBotApp;
  const [clientId, setClientId] = useState('');
  const [tenant, setTenant] = useState('');
  const ownSteps: ConnectStep[] = [
    {
      id: 'register',
      text: 'In Microsoft Entra, open App registrations and choose New registration. Name it Row-Bot.',
      link: {
        href: ACCOUNT_LINKS.microsoftRegistrations,
        label: 'Open App registrations',
      },
      done: ownApp,
    },
    {
      id: 'accounts',
      text: 'Under Supported account types, choose accounts in any organizational directory and personal Microsoft accounts. That covers a work mailbox (GoDaddy’s Microsoft 365, say) and outlook.com.',
      done: ownApp,
    },
    {
      id: 'platform',
      text: 'Under Redirect URI, choose Public client/native (mobile & desktop) and enter this address. Then, in Authentication, turn on Allow public client flows, so you can sign in with a code from a phone. No client secret is needed.',
      copy: { value: 'http://localhost', label: 'Redirect URI' },
      done: ownApp,
    },
    {
      id: 'permissions',
      text: 'In API permissions, add these Microsoft Graph delegated permissions.',
      copy: {
        value: OUTLOOK_PERMISSIONS,
        label: 'Microsoft Graph permissions',
      },
      done: ownApp,
    },
    {
      id: 'client',
      text: 'Paste the Application (client) ID from the app’s Overview. Add the Directory (tenant) ID only to keep sign-in to your own organization.',
      done: ownApp,
      children: usable && (
        <form
          className="stack"
          onSubmit={(event) => {
            event.preventDefault();
            auth.saveApp(clientId, tenant);
          }}
        >
          <Field label="Application (client) ID">
            <Input
              value={clientId}
              autoComplete="off"
              spellCheck={false}
              placeholder={
                ownApp
                  ? 'Saved; paste another to replace it'
                  : '1a2b3c4d-1a2b-1a2b-1a2b-1a2b3c4d5e6f'
              }
              onChange={(event) => setClientId(event.target.value)}
            />
          </Field>
          <Field label="Directory (tenant) ID (optional)">
            <Input
              value={tenant}
              autoComplete="off"
              spellCheck={false}
              placeholder="Any organization or personal account"
              onChange={(event) => setTenant(event.target.value)}
            />
          </Field>
          <div className="action-cluster">
            <Button
              type="submit"
              className="small"
              disabled={auth.locked || !clientId.trim()}
            >
              Save
            </Button>
          </div>
        </form>
      ),
    },
  ];
  const signIn: ConnectStep = {
    id: 'authenticate',
    text: byCode
      ? 'Sign in to Microsoft with a code: Row-Bot shows it here, and you enter it on Microsoft’s page on this device or any other.'
      : 'Sign in to Microsoft in your browser.',
    done: signedIn(state),
    children: usable && (
      <>
        {auth.canSignIn ? (
          <div className="action-cluster">
            <Button
              variant="primary"
              className="small"
              disabled={auth.locked || !configured}
              onClick={auth.start}
            >
              {byCode ? 'Sign in with a code' : 'Sign in with Microsoft'}
            </Button>
          </div>
        ) : (
          <p className="muted">{auth.blocked}</p>
        )}
        <p className="settings-help">
          On a work mailbox your provider manages (GoDaddy, say), Microsoft may
          show “Need admin approval”: only an admin can approve new apps there.
          Ask your Microsoft 365 admin, or GoDaddy, to approve Row-Bot.
        </p>
        {rowBotApp && (
          <Disclosure
            className="settings-group-disclosure"
            summary="Use your own Microsoft app"
            meta="Optional"
          >
            <ConnectSheet
              title="Connect Outlook with your own Microsoft app"
              titleHidden
              steps={ownSteps}
            />
          </Disclosure>
        )}
      </>
    ),
  };
  return (
    <AccountRow
      anchor="outlook"
      name="Outlook"
      icon={<Mail size={16} aria-hidden />}
      tone="4"
      state={state}
      meta={
        state === 'reconnect'
          ? `${address || 'Outlook'} · sign in again to keep using it`
          : state === 'unchecked'
            ? withHandsOff(
                `${address || 'Mail and calendar'} · Check confirms it works`,
              )
            : signedIn(state)
              ? withHandsOff(address || 'Mail and calendar')
              : rowBotApp
                ? 'Mail and calendar. Sending and invitations ask you first.'
                : 'Mail and calendar through your own Microsoft app. Sending and invitations ask you first.'
      }
      actions={
        usable && (
          <AccountActions
            name="Outlook"
            state={state}
            locked={auth.locked}
            onCheck={auth.check}
            onReconnect={configured && auth.canSignIn ? auth.start : undefined}
            onDisconnect={auth.disconnect}
          />
        )
      }
      feedback={auth?.feedback}
      guideOpen={state === 'reconnect' && !configured}
      guideFolded={auth?.showingCode}
      guide={rowBotApp ? [signIn] : [...ownSteps, signIn]}
      // Only where Outlook needs its own Microsoft app: with Row-Bot's, it is one sign-in (EC-B1).
      alternative={
        usable &&
        !rowBotApp &&
        !signedIn(state) && (
          <ComposioOffer app="Outlook" skips="Microsoft app set-up" />
        )
      }
    >
      {/* Its switches once signed in: until then the guide is the one next step. */}
      {signedIn(state) && mail.enabled !== null && (
        <SwitchSetting
          mutation={mutation}
          field="outlook_mail.enabled"
          label="Outlook mail"
          hint="Search, read, draft and file email. Sending, replying, forwarding and deleting ask you first."
          value={mail.enabled}
          row={{ sub: true }}
        />
      )}
      {signedIn(state) && calendar.enabled !== null && (
        <SwitchSetting
          mutation={mutation}
          field="outlook_calendar.enabled"
          label="Outlook calendar"
          hint="See events and free times, and add your own. Invitations, cancelling and answers ask you first."
          value={calendar.enabled}
          row={{ sub: true }}
        />
      )}
    </AccountRow>
  );
}

/**
 * Settings › Accounts (B263): GitHub, Google and X, each one row with one
 * status and labelled actions. Opening the page reads the saved state only;
 * no token is refreshed and no account is contacted until an action is
 * chosen.
 */
export function AccountsSnapshotPanel({
  snapshot,
  mutation,
  showActions = false,
  only,
}: {
  snapshot: SettingsSnapshot['accounts'];
  mutation: SettingsMutationIO;
  showActions?: boolean;
  /** One account only, as its app's settings (Apps › Google › Settings). */
  only?: 'github' | 'google' | 'x' | 'microsoft';
}) {
  if (snapshot.availability !== 'available')
    return (
      <SettingsStatus tone="warning">
        Saved account settings are unavailable
      </SettingsStatus>
    );
  // Gmail and Calendar share one Google sign-in, so Google counts once.
  const states = [
    accountState([snapshot.github.authentication_state]),
    accountState([
      snapshot.gmail.authentication_state,
      snapshot.calendar.authentication_state,
    ]),
    accountState([snapshot.x.authentication_state]),
    accountState([
      snapshot.outlook_mail.authentication_state,
      snapshot.outlook_calendar.authentication_state,
    ]),
  ];
  const count = (state: AccountState) =>
    states.filter((item) => item === state).length;
  const changed = () => showSavedState(mutation);
  const shown = (account: 'github' | 'google' | 'x' | 'microsoft') =>
    !only || only === account;
  return (
    <div className="stack settings-snapshot-page settings-accounts-page">
      {!only && (
        <SettingsStatus
          tone={count('connected') ? 'success' : 'neutral'}
          more={[
            count('reconnect') ? `${count('reconnect')} expired` : '',
            count('unchecked') ? `${count('unchecked')} not checked yet` : '',
            count('not_connected')
              ? `${count('not_connected')} not signed in`
              : '',
          ]}
        >
          {count('connected')} signed in
        </SettingsStatus>
      )}
      <SettingsGroup label="Accounts" className="settings-accounts">
        {!shown('github') ? null : showActions ? (
          <ConnectedGitHubAccess onChanged={changed}>
            {(access) => (
              <ConnectedAccountAuth account="github" onChanged={changed}>
                {(auth) => (
                  <GitHubAccount
                    account={snapshot.github}
                    mutation={mutation}
                    access={access}
                    auth={auth}
                  />
                )}
              </ConnectedAccountAuth>
            )}
          </ConnectedGitHubAccess>
        ) : (
          <GitHubAccount
            account={snapshot.github}
            mutation={mutation}
            access={null}
            auth={null}
          />
        )}
        {!shown('google') ? null : showActions ? (
          <ConnectedAccountAuth account="google" onChanged={changed}>
            {(auth) => (
              <GoogleAccount
                accounts={snapshot}
                mutation={mutation}
                auth={auth}
              />
            )}
          </ConnectedAccountAuth>
        ) : (
          <GoogleAccount accounts={snapshot} mutation={mutation} auth={null} />
        )}
        {!shown('x') ? null : showActions ? (
          <ConnectedAccountAuth account="x" onChanged={changed}>
            {(auth) => (
              <XAccount account={snapshot.x} mutation={mutation} auth={auth} />
            )}
          </ConnectedAccountAuth>
        ) : (
          <XAccount account={snapshot.x} mutation={mutation} auth={null} />
        )}
        {!shown('microsoft') ? null : showActions ? (
          <ConnectedAccountAuth account="microsoft" onChanged={changed}>
            {(auth) => (
              <OutlookAccount
                mail={snapshot.outlook_mail}
                calendar={snapshot.outlook_calendar}
                mutation={mutation}
                auth={auth}
              />
            )}
          </ConnectedAccountAuth>
        ) : (
          <OutlookAccount
            mail={snapshot.outlook_mail}
            calendar={snapshot.outlook_calendar}
            mutation={mutation}
            auth={null}
          />
        )}
      </SettingsGroup>
    </div>
  );
}

export function UtilitiesSnapshotPanel({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['utilities'];
  mutation: SettingsMutationIO;
}) {
  const place = usePlace();
  const availableUtilities = snapshot.items.filter(
    (utility) => utility.available,
  );
  const utilities = availableUtilities.filter(
    (utility) => utility.enabled != null,
  );
  const icons: Record<string, Icon> = {
    task: CalendarClock,
    url_reader: Globe2,
    calculator: Calculator,
    weather: CloudSun,
    chart: BarChart3,
    system_info: MonitorCog,
    conversation_search: Search,
    custom_tool_builder: Hammer,
    developer: Code2,
  };
  if (snapshot.availability !== 'available')
    return (
      <Section
        title="Built-in tools"
        description="Saved built-in tool settings are unavailable."
        icon={Wrench}
        anchor="built-in-tools"
      >
        <StateChip warning>Built-in tool settings unavailable</StateChip>
      </Section>
    );
  return (
    <SettingsGroup
      title="Built-in tools"
      note={`Small tools for everyday tasks · ${utilities.filter((item) => item.enabled).length} of ${utilities.length} on.`}
      anchor="built-in-tools"
    >
      {utilities.map((utility) => {
        const UtilityIcon = icons[utility.utility_id] ?? Wrench;
        const presentation = utilityPresentation[utility.utility_id] ?? {
          label: utility.label,
          description: utility.description,
        };
        return (
          <SettingsItem
            key={utility.utility_id}
            icon={<UtilityIcon size={16} aria-hidden />}
            tone="neutral"
            label={presentation.label}
            help={
              typeof presentation.description === 'function'
                ? presentation.description(place)
                : presentation.description
            }
            layout="inline"
            bind={false}
            control={
              <SwitchSetting
                mutation={mutation}
                field={`${utility.utility_id}.enabled`}
                label={`Enable ${presentation.label}`}
                value={Boolean(utility.enabled)}
                bare
              />
            }
          />
        );
      })}
      {!utilities.length && (
        <SettingsItem label="No built-in tools are available." />
      )}
    </SettingsGroup>
  );
}

/** U45: the model that reads documents, chosen next to the queue. */
export function DocumentModelSetting({
  snapshot,
  mutation,
  models,
}: {
  snapshot: SettingsSnapshot['documents'];
  mutation: SettingsMutationIO;
  models: {
    model_ref: string;
    label: string;
    available: boolean;
    favourite_rank?: number | null;
    hidden?: boolean;
  }[];
}) {
  const current = snapshot.processing_model ?? '';
  return (
    <SelectSetting
      mutation={mutation}
      field="processing_model"
      label="Read documents with"
      hint="Saves what each document says to your knowledge. Your default model is used when none is picked."
      value={current}
      savedMessage={(next) =>
        next
          ? `Documents are read with ${
              models.find((model) => model.model_ref === next)?.label ??
              modelRefName(String(next))
            }`
          : 'Documents are read with your default model'
      }
      options={[
        { value: '', label: 'Default model' },
        // The saved one, by its name, when it's no longer in the list.
        ...(current && !models.some((model) => model.model_ref === current)
          ? [
              {
                value: current,
                label: `${modelRefName(current)} (not available)`,
              },
            ]
          : []),
        // Favourites first, hidden models last (F10).
        ...favouritesFirst(models)
          .filter((model) => model.available || model.model_ref === current)
          .map((model) => ({
            value: model.model_ref,
            label: model.available
              ? model.label
              : `${model.label} (not available)`,
          })),
      ]}
    />
  );
}

/** A saved health state in words: "cached" → "Cached". */
// Every state an index or the search model reports, in words (B339); the server's ids never show.
const INDEX_WORDS: Record<DocumentRuntimeStatus['state'], string> = {
  current: 'Up to date',
  ready: 'Ready',
  stale: 'Needs a rebuild',
  partial: 'Partly built',
  missing: 'Not built yet',
  pending: 'Updating…',
  loading: 'Loading…',
  failed: 'Needs a rebuild',
  not_checked: 'Not checked',
  unavailable: "Couldn't be checked",
  inactive: 'Not in use',
  idle: 'Not loaded',
  cached: 'Downloaded',
};
// The search model is downloaded and loaded rather than built.
const MODEL_WORDS: Partial<Record<DocumentRuntimeStatus['state'], string>> = {
  missing: 'Not downloaded',
  partial: 'Partly downloaded',
  ready: 'Loaded',
  failed: "Couldn't load",
};
function healthWords(state: string, model = false) {
  const key = state as DocumentRuntimeStatus['state'];
  return (
    (model && MODEL_WORDS[key]) || INDEX_WORDS[key] || humanizeToken(state)
  );
}
const MODEL_LOADING_MS = 2000;
function modelFilesHelp({ state, detail }: { state: string; detail: string }) {
  const use =
    'Row-Bot uses them to search your documents and memories by meaning.';
  return state === 'missing'
    ? use
    : state === 'partial'
      ? `${use} ${detail}`
      : ['failed', 'unavailable'].includes(state)
        ? `${detail} Repair downloads the files again.`
        : state === 'loading'
          ? use
          : `${use} Repair downloads them again, if search stops working.`;
}
function healthTone(state: string): 'success' | 'warning' | undefined {
  return ['current', 'cached', 'ready', 'loaded'].includes(state)
    ? 'success'
    : ['unavailable', 'stale', 'partial', 'missing', 'failed'].includes(state)
      ? 'warning'
      : undefined;
}

export function DocumentEmbeddingSnapshot({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['documents'];
  mutation: SettingsMutationIO;
}) {
  const embedding = snapshot.embedding;
  const place = usePlace();
  // A small server (U8): suggest giving the search model's memory back between searches.
  const small = useSmallServer();
  const [provider, setProvider] = useState(() =>
    mutation.drafts.has(mutation.page, 'embedding.provider')
      ? String(mutation.drafts.read(mutation.page, 'embedding.provider'))
      : embedding.provider,
  );
  useEffect(() => {
    if (!mutation.drafts.has(mutation.page, 'embedding.provider'))
      setProvider(embedding.provider);
  }, [embedding.provider, mutation.drafts, mutation.page]);
  // Its files are on their way (Download or Repair).
  const [fetching, setFetching] = useState(false);
  const [needsModel, setNeedsModel] = useState(false);
  // It loads in the background, after a download too: the page follows it.
  const loading = snapshot.local_runtime?.state === 'loading';
  const { refreshSnapshot, onSnapshot } = mutation;
  useEffect(() => {
    if (!loading || !refreshSnapshot) return;
    const timer = window.setInterval(
      () => void refreshSnapshot().then(onSnapshot, () => undefined),
      MODEL_LOADING_MS,
    );
    return () => window.clearInterval(timer);
    // Once for each load, not for each new snapshot's callbacks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading]);
  if (snapshot.availability !== 'available')
    return (
      <SettingsGroup title="Search" anchor="embedding">
        <SettingsItem
          label="Search"
          help="Local models stay private; cloud models send the document text to the provider."
          status={
            <StatusLine tone="warning">Search settings unavailable</StatusLine>
          }
        />
      </SettingsGroup>
    );
  const activeEmbedding =
    snapshot.active_embedding ||
    (embedding.provider === 'local'
      ? `${embedding.local_model} (local)`
      : `${embedding.cloud_model} (cloud)`);
  const vectors = snapshot.document_vectors ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't read the document index.",
  };
  const localRuntime = snapshot.local_runtime ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't check the search model.",
  };
  const memoryIndex = snapshot.memory_index ?? {
    state: 'unavailable',
    detail: "Row-Bot couldn't read the memory index.",
  };
  const local = provider === 'local';
  // Searching needs the search model on this computer: until it is downloaded the header says so. Partly
  // downloaded (a download that stopped) is the same, and Download finishes it.
  const modelMissing = ['missing', 'partial'].includes(localRuntime.state);
  const modelFailed = ['failed', 'unavailable'].includes(localRuntime.state);
  // A model to download or mend comes first, in Search itself, and stays there while it loads; a healthy one is
  // under Advanced.
  if (local && (modelMissing || modelFailed) && !needsModel)
    setNeedsModel(true);
  const modelFiles = (
    <SettingsItem
      label="Search model files"
      anchor="search-model-files"
      help={modelFilesHelp(localRuntime)}
      bind={false}
      status={
        fetching ? undefined : (
          <StatusLine tone={healthTone(localRuntime.state)}>
            {healthWords(localRuntime.state, true)}
          </StatusLine>
        )
      }
      control={
        // What fits its state: it loads by itself, and while its files download there's only their progress.
        modelMissing ? (
          <ReviewedSettingsAction
            mutation={mutation}
            // Another model has another size.
            key={`download ${embedding.local_model}`}
            field="local_model.download"
            label="download search model"
            text="Download"
            busyText="Downloading…"
            showSize
            description="Download the search model's files."
            presentation="button"
            onRunning={setFetching}
          />
        ) : localRuntime.state === 'loading' ? undefined : (
          <>
            {modelFailed && !fetching && (
              <ReviewedSettingsAction
                mutation={mutation}
                field="local_model.retry"
                label="retry loading the search model"
                text="Retry"
                busyText="Loading…"
                icon={<RotateCw size={16} aria-hidden />}
                description="Load the search model again from its files."
                presentation="button"
              />
            )}
            <ReviewedSettingsAction
              mutation={mutation}
              key={`repair ${embedding.local_model}`}
              field="local_model.repair"
              label="repair search model"
              text="Repair"
              busyText="Downloading…"
              showSize
              icon={<Wrench size={16} aria-hidden />}
              description="Download the search model's files again."
              presentation="button"
              onRunning={setFetching}
            />
          </>
        )
      }
    />
  );
  return (
    <>
      <SettingsStatus
        tone={
          vectors.state === 'current' && !(local && modelMissing)
            ? 'success'
            : 'warning'
        }
        more={[
          vectors.state === 'current'
            ? ''
            : `search index ${healthWords(vectors.state).toLowerCase()}`,
          local ? `search runs on ${place.name}` : 'search runs in the cloud',
        ]}
      >
        {local && modelMissing
          ? localRuntime.state === 'partial'
            ? 'Finish downloading the search model to search documents'
            : 'Download the search model to search documents'
          : snapshot.indexed_documents == null
            ? 'Indexed count unavailable'
            : `${snapshot.indexed_documents.toLocaleString()} searchable`}
      </SettingsStatus>
      <SettingsGroup title="Search" anchor="embedding">
        <SegmentedSetting
          mutation={mutation}
          field="embedding.provider"
          label="Search runs"
          hint={
            local
              ? `On ${place.noun}, your documents never leave it. Cloud sends the text of your documents and memories to the search model’s provider to index them.`
              : 'In the cloud, the text of your documents and memories goes to the search model’s provider to be indexed.'
          }
          value={embedding.provider}
          onDraftChange={setProvider}
          savedMessage={(next) =>
            next === 'cloud'
              ? 'Search now runs in the cloud'
              : `Search now runs ${place.onAgain}`
          }
          confirm={(next) =>
            next === 'cloud'
              ? 'Documents and memories will be sent to the cloud embedding provider to be indexed. Change it?'
              : ''
          }
          options={[
            {
              value: 'local',
              label: place.label,
              icon: <HardDrive size={14} aria-hidden />,
            },
            {
              value: 'cloud',
              label: 'Cloud',
              icon: <Cloud size={14} aria-hidden />,
            },
          ]}
        />
        {local ? (
          <SelectSetting
            key="local-embedding-model"
            mutation={mutation}
            field="embedding.local_model"
            label="Search model"
            hint={`Turns text into something searchable. In use: ${activeEmbedding}.`}
            value={embedding.local_model}
            options={embedding.local_options}
            row={
              needsModel
                ? undefined // The row below says it, with its button.
                : {
                    status: (
                      <StatusLine tone={healthTone(localRuntime.state)}>
                        {healthWords(localRuntime.state, true)}
                      </StatusLine>
                    ),
                  }
            }
          />
        ) : (
          <SelectSetting
            key="cloud-embedding-model"
            mutation={mutation}
            field="embedding.cloud_model"
            label="Search model"
            hint={`Turns text into something searchable. In use: ${activeEmbedding}.`}
            value={embedding.cloud_model}
            options={embedding.cloud_options}
          />
        )}
        {local && needsModel && modelFiles}
        <SwitchSetting
          mutation={mutation}
          field="embedding.auto_unload"
          label="Free memory when idle"
          hint="Unloads the search model after a few minutes."
          value={embedding.auto_unload}
          row={
            small && local && !embedding.auto_unload
              ? {
                  status: (
                    <span className="status-chip">
                      Suggested on a {small} server
                    </span>
                  ),
                }
              : undefined
          }
        />
      </SettingsGroup>
      <SettingsAdvanced meta="Index health, rebuild, repair the model">
        <SettingsGroup label="Index health and maintenance">
          <NumberSetting
            mutation={mutation}
            field="embedding.dimension"
            label="Index size"
            hint="Leave it on Automatic unless the search model needs a fixed number of dimensions."
            value={embedding.dimension}
            min={1}
            max={65536}
            optional
          />
          <SettingsItem
            label="Document index"
            help={vectors.detail}
            bind={false}
            status={
              <StatusLine tone={healthTone(vectors.state)}>
                {healthWords(vectors.state)}
              </StatusLine>
            }
            control={
              <ReviewedSettingsAction
                mutation={mutation}
                field="vectors.rebuild"
                label="Rebuild document index"
                text="Rebuild"
                description="Indexes the documents already added again, with the current search model."
                presentation="button"
              />
            }
          />
          <SettingsItem
            label="Memory index"
            anchor="memory-index"
            help={memoryIndex.detail}
            bind={false}
            status={
              local ? (
                <StatusLine tone={healthTone(memoryIndex.state)}>
                  {/* Built or not, it can't be searched by meaning until the model is back. */}
                  {modelMissing
                    ? 'Needs its search model'
                    : healthWords(memoryIndex.state)}
                </StatusLine>
              ) : undefined
            }
            control={
              // Without the search model's files a rebuild can't work: downloading it is what helps.
              local && modelMissing ? (
                <ReviewedSettingsAction
                  mutation={mutation}
                  key={`memory download ${embedding.local_model}`}
                  field="local_model.download"
                  label="download search model for memories"
                  text="Download"
                  busyText="Downloading…"
                  description="Download the search model's files. Memories saved meanwhile are added to search afterwards."
                  presentation="button"
                  onRunning={setFetching}
                />
              ) : (
                <ReviewedSettingsAction
                  mutation={mutation}
                  field="memory_index.rebuild"
                  label="Rebuild memory index"
                  text="Rebuild"
                  description="Recreate the local memory vector index with the saved embedding configuration."
                  presentation="button"
                />
              )
            }
          />
          {local && !needsModel && modelFiles}
        </SettingsGroup>
      </SettingsAdvanced>
    </>
  );
}

export function ToolConfigurationSnapshot({
  snapshot,
  mutation,
  only,
}: {
  snapshot: SettingsSnapshot['tools'];
  mutation: SettingsMutationIO;
  /** One tool's switch and key only, as its app's settings (Apps › Tavily › Settings). */
  only?: string;
}) {
  // An icon tile on each row, as Built-in tools have (one row pattern).
  const toolIcons: Record<string, Icon> = {
    arxiv: GraduationCap,
    duckduckgo: Search,
    web_search: Globe2,
    wikipedia: BookOpen,
    wolfram_alpha: Sigma,
    youtube: Play,
  };
  const toolPresentation: Record<
    string,
    { label: string; order: number; description: string; setupUrl?: string }
  > = {
    arxiv: {
      label: 'arXiv',
      order: 0,
      description: 'Search research papers and preprints.',
    },
    duckduckgo: {
      label: 'DuckDuckGo',
      order: 1,
      description: 'Search the current web without an API key.',
    },
    // Row-Bot's own search with a Tavily key: the same switch as Apps › Tavily, named the same there.
    web_search: {
      label: 'Tavily web search',
      order: 2,
      description: 'Search the live web with your own Tavily key.',
      setupUrl: 'https://app.tavily.com/',
    },
    wikipedia: {
      label: 'Wikipedia',
      order: 3,
      description: 'Look up encyclopedia articles and summaries.',
    },
    wolfram_alpha: {
      label: 'Wolfram Alpha',
      order: 4,
      description: 'Run advanced computation and scientific queries.',
      setupUrl: 'https://developer.wolframalpha.com/',
    },
    youtube: {
      label: 'YouTube',
      order: 5,
      description: 'Search videos and retrieve available transcripts.',
    },
  };
  const [keysOpen, setKeysOpen] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const tools = snapshot.items
    .map((tool) => ({
      ...tool,
      displayLabel: toolPresentation[tool.tool_id]?.label ?? tool.label,
      description:
        toolPresentation[tool.tool_id]?.description ??
        'Saved research capability.',
      setupUrl: toolPresentation[tool.tool_id]?.setupUrl,
    }))
    .filter((tool) => !only || tool.tool_id === only)
    .sort(
      (left, right) =>
        (toolPresentation[left.tool_id]?.order ?? Number.MAX_SAFE_INTEGER) -
          (toolPresentation[right.tool_id]?.order ?? Number.MAX_SAFE_INTEGER) ||
        left.displayLabel.localeCompare(right.displayLabel),
    );
  const toolList = (expanded = false) => (
    <>
      {tools.map((tool) => {
        // A tool that needs a key says so before it is turned on (U50); its
        // key field opens on Add key rather than standing open (audit).
        const missingKey =
          tool.credentials.length > 0 &&
          tool.credentials.some((credential) => !credential.configured);
        const keysShown = expanded || keysOpen.has(tool.tool_id);
        const showKeys = (open: boolean) =>
          setKeysOpen((current) => {
            const next = new Set(current);
            if (open) next.add(tool.tool_id);
            else next.delete(tool.tool_id);
            return next;
          });
        const ToolIcon = toolIcons[tool.tool_id] ?? Wrench;
        return (
          <SettingsItem
            key={tool.tool_id}
            // While its key field waits for Add key, a search for the key
            // lands on this row.
            anchor={
              missingKey && !keysShown
                ? `${tool.tool_id}.credential`
                : undefined
            }
            icon={<ToolIcon size={16} aria-hidden />}
            tone="neutral"
            label={tool.displayLabel}
            help={`${tool.description}${tool.configured_fields.length ? ` · ${tool.configured_fields.length} configured fields` : ''}`}
            status={
              !tool.available ? (
                <StatusLine tone="warning">Unavailable</StatusLine>
              ) : missingKey ? (
                <span className="settings-tool-needs-key">
                  <StatusLine tone="warning">
                    {tool.enabled
                      ? 'On, but it has no key yet: it fails until you add one'
                      : 'Needs a key'}
                  </StatusLine>
                  {!keysShown && (
                    <Button
                      variant="ghost"
                      className="small"
                      onClick={() => showKeys(true)}
                    >
                      Add key
                    </Button>
                  )}
                </span>
              ) : undefined
            }
            layout="inline"
            bind={false}
            control={
              tool.available && tool.enabled != null ? (
                <SwitchSetting
                  mutation={mutation}
                  field={`${tool.tool_id}.enabled`}
                  label={`Enable ${tool.displayLabel}`}
                  value={tool.enabled}
                  bare
                />
              ) : undefined
            }
          >
            {/* A missing key shows only Add key until it is pressed. */}
            {(tool.credentials.length > 0 || tool.setupUrl) &&
              (keysShown || !missingKey) && (
                <details
                  className="settings-snapshot-disclosure settings-tool-detail"
                  open={keysShown}
                  onToggle={(event) => {
                    const open = event.currentTarget.open;
                    if (open !== keysShown) showKeys(open);
                  }}
                >
                  <summary>Key and setup</summary>
                  {tool.setupUrl && (
                    <p className="settings-help">
                      Get a key at{' '}
                      <a href={tool.setupUrl} target="_blank" rel="noreferrer">
                        {new URL(tool.setupUrl).hostname}
                      </a>
                      , then add it below. A saved key is never shown in full
                      again.
                    </p>
                  )}
                  {tool.credentials.map((credential) =>
                    tool.tool_id === 'web_search' ||
                    tool.tool_id === 'wolfram_alpha' ? (
                      <SecretSetting
                        key={credential.name}
                        mutation={mutation}
                        field={`${tool.tool_id}.credential`}
                        label={credential.label}
                        configured={credential.configured}
                        source={credential.source}
                        fingerprint={credential.fingerprint}
                      />
                    ) : (
                      <div
                        className="settings-secret-summary"
                        key={credential.name}
                      >
                        <div className="settings-secret-text">
                          <span className="settings-secret-label">
                            {credential.label}
                          </span>
                          <span className="settings-secret-state">
                            {credential.configured
                              ? `Saved${credential.fingerprint ? ` · ${maskedTail(credential.fingerprint)}` : ''}`
                              : 'Not set'}
                          </span>
                        </div>
                      </div>
                    ),
                  )}
                </details>
              )}
          </SettingsItem>
        );
      })}
    </>
  );
  if (snapshot.availability !== 'available')
    return (
      <Section
        title="Search and knowledge tools"
        description="Saved research-tool settings are unavailable."
        icon={BookOpen}
      >
        <StateChip warning>Tool settings unavailable</StateChip>
      </Section>
    );
  if (only)
    return (
      <div className="stack settings-snapshot-page">
        <Section
          title={tools[0]?.displayLabel ?? 'Tool'}
          description="Turn it on, and save the key it uses. Keys stay in your system keychain."
          icon={BookOpen}
        >
          <div className="settings-group-surface">{toolList(true)}</div>
        </Section>
      </div>
    );
  return (
    <div className="stack settings-snapshot-page">
      <SettingsSummary>
        <SummaryChip>
          {
            snapshot.items.filter((tool) => tool.available && tool.enabled)
              .length
          }{' '}
          research tools on
        </SummaryChip>
      </SettingsSummary>
      <SettingsGroup
        title="Search and knowledge tools"
        note="Research tools the assistant can use. Some need a key."
        anchor="search-tools"
      >
        {toolList()}
      </SettingsGroup>
    </div>
  );
}

/** How tools from apps and plugins reach the model: rarely changed, so last
 *  on the Tools page, under Advanced (audit). */
export function ToolOffering({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['tools'];
  mutation: SettingsMutationIO;
}) {
  if (snapshot.availability !== 'available') return null;
  return (
    <SettingsAdvanced
      anchor="capability-loading"
      meta="How tools from apps and plugins reach the model"
    >
      <SettingsGroup label="How tools are offered">
        <RadioSetting
          mutation={mutation}
          field="external_loading_mode"
          label="Tools from apps and plugins"
          value={snapshot.external_loading_mode}
          options={[
            {
              value: 'auto',
              label: 'Only the ones a request needs (recommended)',
            },
            { value: 'eager', label: 'All of them, every time' },
          ]}
        />
      </SettingsGroup>
      <p className="settings-help">
        Built-in tools are always there to use: a few that follow up on
        something, like checking a running command, are offered once it exists.
        Offering every tool at once can slow replies when many apps are
        connected.
      </p>
    </SettingsAdvanced>
  );
}

export function PreferencesSnapshotPanel({
  snapshot,
  mutation,
  showUpdateControls = false,
  part = 'preferences',
  host = null,
  onImportMemories,
}: {
  snapshot: SettingsSnapshot['preferences'];
  mutation: SettingsMutationIO;
  /** Data: opens Import memories (ChatGPT, Claude, Gemini), beside the full import. */
  onImportMemories?: () => void;
  showUpdateControls?: boolean;
  /** Preferences, or the Updates / Data pages that share its snapshot. */
  part?: 'preferences' | 'updates' | 'data';
  /** The hosting company that runs this Row-Bot and installs its updates (H3). */
  host?: SettingsSnapshot['system']['hosted_by'];
}) {
  // The controls' own check time, newer than this page's snapshot after Check now (B373).
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const place = usePlace();
  const phone = usePhone();
  const importId = useId();
  const lastCheck = checkedAt ?? snapshot.updates.last_check;
  // The host picks the release and installs it: no channel, check time or
  // download details, only the version and who updates it.
  if (part === 'updates' && host && showUpdateControls)
    return (
      <div className="stack settings-snapshot-page settings-updates-page">
        <SettingsStatus tone="neutral">
          Row-Bot {snapshot.updates.current_version}
        </SettingsStatus>
        <SettingsGroup label="Updates" anchor="updates">
          <ConnectedUpdateControls host={host} />
        </SettingsGroup>
      </div>
    );
  if (part === 'updates')
    return (
      <div className="stack settings-snapshot-page settings-updates-page">
        <SettingsStatus
          tone="neutral"
          more={[
            snapshot.updates.channel === 'beta' ? 'Beta' : 'Stable',
            lastCheck ? (
              <>
                checked{' '}
                <time dateTime={lastCheck} title={absoluteTime(lastCheck)}>
                  {relativeTime(lastCheck)}
                </time>
              </>
            ) : (
              'not checked yet'
            ),
          ]}
        >
          Row-Bot {snapshot.updates.current_version}
        </SettingsStatus>
        <SettingsGroup label="Updates" anchor="updates">
          {showUpdateControls ? (
            // A new channel is a new update status: read it again.
            <ConnectedUpdateControls
              key={snapshot.updates.channel}
              onChecked={setCheckedAt}
            />
          ) : (
            <SettingsItem
              label={`Row-Bot ${snapshot.updates.current_version}`}
              help="No update check runs when Settings opens."
            />
          )}
          <SegmentedSetting
            mutation={mutation}
            field="updates.channel"
            label="Channel"
            groupLabel="Update channel"
            hint="Beta gets new features first and may be less stable."
            value={snapshot.updates.channel}
            savedMessage={(next) =>
              next === 'beta'
                ? 'Updates now come from Beta'
                : 'Updates now come from Stable'
            }
            options={[
              { value: 'stable', label: 'Stable' },
              { value: 'beta', label: 'Beta' },
            ]}
          />
        </SettingsGroup>
        <SettingsAdvanced meta="Last check and download details">
          <Facts>
            <Fact
              label="Current version"
              value={versionLabel(snapshot.updates.current_version)}
            />
            <Fact
              label="Last check"
              value={formattedDateTime(snapshot.updates.last_check)}
            />
            <Fact
              label="Last success"
              value={formattedDateTime(snapshot.updates.last_success)}
            />
          </Facts>
        </SettingsAdvanced>
      </div>
    );
  if (part === 'data')
    return (
      <div className="stack settings-snapshot-page settings-data-page">
        {/* Rows in cards, as on every other page (audit J). */}
        {showUpdateControls && (
          <SettingsGroup
            title="Back up and restore"
            note={
              place.kind === 'this_computer'
                ? 'A copy of your Row-Bot on this computer, without passwords or sign-ins.'
                : 'A copy of your conversations, memories, workflows, designs and settings, without passwords or sign-ins.'
            }
            anchor="backup"
          >
            <ConnectedDataBackup host={host} />
          </SettingsGroup>
        )}
        <SettingsGroup
          title="Import from another assistant"
          note="Bring what another assistant knows about you, or everything it kept. Nothing is written until you confirm."
          anchor="migration"
        >
          {/* One place to import (audit #9): memories from a chat assistant
              open the same dialog as Memory's Import memories. */}
          {/* A row that opens its sheet, with a chevron, as Everything
              from … under it. */}
          {onImportMemories && !phone && (
            <button
              type="button"
              className="settings-divided settings-row-open"
              data-setting-anchor="import-memories"
              aria-labelledby={`${importId}-memories-name`}
              aria-describedby={`${importId}-memories`}
              onClick={onImportMemories}
            >
              <span
                className="settings-row-icon"
                data-tone="neutral"
                aria-hidden
              >
                <Brain size={16} />
              </span>
              <span className="settings-row-text">
                <span
                  className="settings-row-label"
                  id={`${importId}-memories-name`}
                >
                  Memories from ChatGPT, Claude or Gemini
                </span>
                <span className="settings-row-help" id={`${importId}-memories`}>
                  What they know about you, from their export or an answer you
                  paste. You check each one before it is saved.
                </span>
              </span>
              <ChevronRight size={16} aria-hidden />
            </button>
          )}
          {/* A phone keeps memory import on the computer, as Memory does
              (B4); the row says so rather than vanish. */}
          {onImportMemories && phone && (
            <SettingsItem
              icon={<Laptop size={16} aria-hidden />}
              tone="neutral"
              label="Memories from ChatGPT, Claude or Gemini"
              help="Import them on your computer, where you check each one before it is saved."
              anchor="import-memories"
            />
          )}
          {/* The import form names the apps it reads from; this line is
              for when there is no form. */}
          {(!showUpdateControls || !snapshot.migration.available) && (
            <SettingsItem
              label="Works with"
              help={
                snapshot.migration.available
                  ? snapshot.migration.sources.join(' and ')
                  : 'Migration is unavailable on this installation.'
              }
            />
          )}
          {/* Most people never import: the form opens on request (U14). It
              reads another assistant's folder on the computer, so a phone
              says to open it there (C3, like Memory's import). */}
          {showUpdateControls && phone && snapshot.migration.available && (
            <SettingsItem
              icon={<Laptop size={16} aria-hidden />}
              tone="neutral"
              label={`Everything from ${snapshot.migration.sources.join(' or ')}`}
              help="Importing reads another assistant’s folder, so it’s on your computer."
            />
          )}
          {showUpdateControls && !phone && (
            <Disclosure
              className="settings-divided settings-row-disclosure"
              summary={
                <>
                  <span
                    className="settings-row-icon"
                    data-tone="neutral"
                    aria-hidden
                  >
                    <Import size={16} />
                  </span>
                  <span className="settings-row-text">
                    <span className="settings-row-label">
                      Everything from {snapshot.migration.sources.join(' or ')}
                    </span>
                    <span className="settings-row-help">
                      Personality, memories, past chats and more
                    </span>
                  </span>
                </>
              }
            >
              <ConnectedMigrationControls />
            </Disclosure>
          )}
        </SettingsGroup>
      </div>
    );
  return <PreferencesPage snapshot={snapshot} mutation={mutation} />;
}

/** Memory › Overnight tidy-up: the Dream Cycle's switch and hours (preferences fields, shown on Memory). */
export function DreamCycleGroup({
  dream,
  mutation,
}: {
  dream: SettingsSnapshot['preferences']['dream_cycle'];
  mutation: SettingsMutationIO;
}) {
  const lastRun = dream.last_run ? (
    <time dateTime={dream.last_run} title={absoluteTime(dream.last_run)}>
      {relativeTime(dream.last_run)}
    </time>
  ) : null;
  return (
    <SettingsGroup title="Overnight tidy-up" anchor="dream-cycle">
      <SwitchSetting
        mutation={mutation}
        field="dream_cycle.enabled"
        label="Dream Cycle"
        hint="Merges duplicate memories and fills gaps while Row-Bot is idle."
        value={dream.enabled}
        row={{
          status: (
            <StatusLine
              tone={dream.last_run ? 'success' : undefined}
              more={dream.last_summary ? [dream.last_summary] : []}
            >
              {lastRun ? <>Last ran {lastRun}</> : 'Has not run yet'}
            </StatusLine>
          ),
        }}
      />
      <SettingsItem
        label="Hours"
        help="Local time. It waits if you’re using Row-Bot."
        bind={false}
        control={
          <>
            <HourSetting
              mutation={mutation}
              field="dream_cycle.window_start"
              label="Start hour"
              value={dream.window_start}
            />
            <span className="settings-inline-label" aria-hidden>
              to
            </span>
            <HourSetting
              mutation={mutation}
              field="dream_cycle.window_end"
              label="End hour"
              value={dream.window_end}
            />
          </>
        }
      />
    </SettingsGroup>
  );
}

/** "1:00 AM" for hour 1, in the reader's locale. */
function hourLabel(hour: number) {
  return new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(2000, 0, 1, hour));
}

/** A Dream Cycle hour as a select of whole hours; saves at once. */
function HourSetting({
  mutation,
  field,
  label,
  value,
}: {
  mutation: SettingsMutationIO;
  field: string;
  label: string;
  value: number;
}) {
  return (
    <SavedSetting
      mutation={mutation}
      field={field}
      label={label}
      value={value}
      layout="bare"
      validate={(draft) =>
        typeof draft === 'number' && draft >= 0 && draft <= 23
          ? ''
          : 'Enter a value from 0 to 23.'
      }
    >
      {({ value: draft, setValue, disabled }) => (
        <Select
          aria-label={label}
          className="settings-hour-select"
          value={String(draft)}
          disabled={disabled}
          onChange={(event) => setValue(Number(event.target.value))}
        >
          {Array.from({ length: 24 }, (_, hour) => (
            <option key={hour} value={hour}>
              {hourLabel(hour)}
            </option>
          ))}
        </Select>
      )}
    </SavedSetting>
  );
}

/** A row that leads to where a notification setting lives, with its chevron. */
export function NotificationsLink({
  icon,
  label,
  help,
  to,
  where,
}: {
  icon: ReactNode;
  label: string;
  help: string;
  to: string;
  where: string;
}) {
  return (
    <SettingsItem
      icon={icon}
      tone="neutral"
      label={label}
      help={help}
      layout="inline"
      trailing={
        <Hint label={`Open ${where}`}>
          <Link
            className="button ghost icon-button icon-action icon-action-md"
            to={to}
            aria-label={`Open ${where}`}
          >
            <ChevronRight size={16} aria-hidden />
          </Link>
        </Hint>
      }
    />
  );
}

/**
 * Every notification setting in one place: this computer's own switch, and
 * rows to the phone and Proactive settings that live with their owners.
 */
function NotificationsGroup({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['preferences'];
  mutation: SettingsMutationIO;
}) {
  const place = usePlace();
  return (
    <SettingsGroup title="Notifications" anchor="notifications">
      {/* A hosted server has no desktop to show them on. */}
      {place.kind !== 'hosted' && (
        <SwitchSetting
          mutation={mutation}
          field="desktop_notifications"
          label="Desktop notifications"
          hint={`A notice and a sound ${place.on} when a workflow finishes, a timer goes off or something needs your approval.`}
          value={snapshot.desktop_notifications !== false}
        />
      )}
      <NotificationsLink
        icon={<Smartphone size={16} aria-hidden />}
        label="Phone notifications"
        help="Turn them on for each phone, and choose whether they show details."
        to="/settings/access#notifications"
        where="Devices & remote access"
      />
      <NotificationsLink
        icon={<Lightbulb size={16} aria-hidden />}
        label="What Proactive brings up"
        help="Follow-ups, meeting prep, the morning brief, and when they may reach you."
        to="/settings/proactive"
        where="Proactive settings"
      />
    </SettingsGroup>
  );
}

/** Keep going's one setting (5.6 K3); a hosted server has no computer to keep awake. */
function KeepGoingGroup({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['preferences'];
  mutation: SettingsMutationIO;
}) {
  const place = usePlace();
  if (place.kind === 'hosted') return null;
  return (
    <SettingsGroup title="Keep going" anchor="keep-going">
      <SwitchSetting
        mutation={mutation}
        field="keep_awake"
        label="Keep the computer awake"
        hint="While Row-Bot keeps going and the computer is plugged in. The screen still turns off."
        value={snapshot.keep_awake !== false}
      />
    </SettingsGroup>
  );
}

function PreferencesPage({
  snapshot,
  mutation,
}: {
  snapshot: SettingsSnapshot['preferences'];
  mutation: SettingsMutationIO;
}) {
  const identity = snapshot.identity;
  const dream = snapshot.dream_cycle;
  const [personality, setPersonality] = useState(() =>
    mutation.drafts.has(mutation.page, 'identity.personality')
      ? String(mutation.drafts.read(mutation.page, 'identity.personality'))
      : identity.personality,
  );
  useEffect(() => {
    if (!mutation.drafts.has(mutation.page, 'identity.personality'))
      setPersonality(identity.personality);
  }, [identity.personality, mutation.drafts, mutation.page]);
  const assistant = identity.name || 'Row-Bot';
  const preview = `You are ${assistant}, a knowledgeable personal assistant with access to tools.${
    personality ? ` ${personality}` : ''
  }`;
  return (
    <div className="stack settings-snapshot-page settings-preferences-page">
      <SettingsStatus tone="neutral">
        {snapshot.window_mode === 'browser'
          ? `${assistant} opens in your browser`
          : `${assistant} opens in its own window`}
      </SettingsStatus>
      <SettingsGroup title="Identity" anchor="identity">
        <TextSetting
          mutation={mutation}
          field="identity.name"
          label="Name"
          hint={`What ${identity.name || 'Row-Bot'} calls itself in chat.`}
          value={identity.name}
          maxLength={80}
        />
        <TextSetting
          mutation={mutation}
          field="identity.personality"
          label="Personality"
          hint={`A short note on tone, up to ${identity.personality_max_length} characters.`}
          value={identity.personality}
          maxLength={identity.personality_max_length}
          multiline
          onDraftChange={setPersonality}
          row={{
            extra: (
              <p className="settings-preferences-preview">
                <span title={preview}>
                  <span className="visually-hidden">Preview: </span>
                  {assistant} starts every chat as: “{preview}”
                </span>
                <span className="settings-preferences-count">
                  {personality.length} / {identity.personality_max_length}
                </span>
              </p>
            ),
          }}
        />
      </SettingsGroup>
      <SettingsGroup title="Opening Row-Bot">
        <SegmentedSetting
          mutation={mutation}
          field="window_mode"
          label="Open in"
          hint="Its own app window, or your default browser. If the window can't open, the browser opens instead."
          value={snapshot.window_mode}
          savedMessage={() => 'Row-Bot opens there from the next launch'}
          options={[
            {
              value: 'native',
              label: 'App window',
              icon: <AppWindow size={14} aria-hidden />,
            },
            {
              value: 'browser',
              label: 'Browser',
              icon: <Globe2 size={14} aria-hidden />,
            },
          ]}
        />
      </SettingsGroup>
      <NotificationsGroup snapshot={snapshot} mutation={mutation} />
      <KeepGoingGroup snapshot={snapshot} mutation={mutation} />
      <SettingsGroup title="Overnight tidy-up" anchor="dream-cycle">
        <NotificationsLink
          icon={<MoonStar size={16} aria-hidden />}
          label="Dream Cycle"
          help={
            dream.enabled
              ? `On, ${hourLabel(dream.window_start)} to ${hourLabel(dream.window_end)}. It tidies your memory, so it lives in Memory, with Review memory.`
              : 'Off. It tidies your memory, so it lives in Memory, with Review memory.'
          }
          to="/settings/knowledge#dream-cycle"
          where="Dream Cycle in Memory"
        />
      </SettingsGroup>
    </div>
  );
}
