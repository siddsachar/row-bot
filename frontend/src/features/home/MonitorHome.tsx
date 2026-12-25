import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import type { AttentionProblem, ProblemFix } from '../../api/types';
import {
  Brain,
  CalendarClock,
  ChevronRight,
  ClipboardCopy,
  Cpu,
  HardDrive,
  Plug,
  RefreshCw,
  Search,
  Sparkles,
  Stethoscope,
  type LucideIcon,
  TriangleAlert,
} from 'lucide-react';
import type {
  ActivitySummary,
  MonitorLogs,
  SystemDiagnosis,
  SystemDiagnosisCheck,
  TaskSummaryPage,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { writeClipboardText } from '../../platform/clipboard';
import { Drawer } from '../../ui/overlays';
import {
  Button,
  CopyGlyph,
  ErrorState,
  IconButton,
  InlineEmpty,
  Segmented,
  SettingRow,
  Hint,
  StatusDot,
  Toggle,
  useCopyFeedback,
  type Tone,
} from '../../ui/primitives';
import { clientError } from '../../api/errors';
import { useLiveUpdate } from '../../live';
import { absoluteTime, parseTimestamp, relativeTime } from '../../ui/format';
import { FAILED_RUN_STATUSES, When, plural, runStatus } from './home-format';
import { Sparkline, Swimlane, type Lane } from './monitor-charts';
import { settingsLeaves } from '../settings/model';
import FixAction from './FixAction';
import MemoryNoticeActions from './MemoryNotice';
import BackgroundProcesses, {
  type BackgroundProcessesIo,
} from './BackgroundProcesses';
import type { LearningIO } from '../learning/learning-state';
import ActivityToday from './ActivityToday';

export type MonitorAvailability =
  'available' | 'missing' | 'unavailable' | 'corrupt';

export type ExtractionJournalEntry = {
  timestamp: string;
  summary: string;
  contradictions_blocked: number;
  low_confidence_skipped: number;
  islands_repaired: number;
  threads: Array<{ label: string; extracted: number; saved: number }>;
  errors: string[];
};

export type DreamJournalEntry = {
  timestamp: string;
  summary: string;
  merges: Array<{
    duplicate_subject: string;
    survivor_subject: string;
    score: number | null;
  }>;
  enrichments: Array<{
    subject: string;
    old_length: number;
    new_length: number;
    new_description: string;
  }>;
  inferred_relations: Array<{
    source_subject: string;
    target_subject: string;
    relation_type: string;
    confidence: number | null;
    evidence: string;
  }>;
  errors: string[];
  /** How many older memories a newer one replaced. */
  replaced?: number;
  links_weakened?: number;
  links_removed?: number;
  insights?: number;
  /** What it got ready for the next day. */
  prepared?: number;
};

export type MonitorLogEntry = {
  timestamp: string;
  level: string;
  logger: string;
  message: string;
  exception: string;
};

export type MonitorSnapshot = {
  extraction: {
    availability: MonitorAvailability;
    last_run: string | null;
    interval_hours: number;
    threads_scanned: number;
    entities_saved: number;
    islands_repaired: number;
  };
  extraction_journal: ExtractionJournalEntry[];
  dream: {
    availability: MonitorAvailability;
    enabled: boolean;
    window: string;
    last_run: string | null;
    last_summary: string | null;
    recent: Array<{ timestamp: string; summary: string }>;
  };
  dream_journal: DreamJournalEntry[];
  logs: {
    availability: MonitorAvailability;
    authorized: boolean;
    entries: MonitorLogEntry[];
    full_available: boolean;
  };
  /** Row-Bot Voice's recent replies, once it has spoken one. */
  voice?: {
    turns: number;
    first_audio_p50_ms: number;
    first_audio_p90_ms: number;
  } | null;
};

/** Failed workflow runs are fixed on the Workflows tab. */
const WORKFLOWS_FIX: ProblemFix = {
  kind: 'open',
  href: '/?tab=workflows',
  target: null,
  name: 'Workflows',
};

/** Kept results are re-read while Monitor is open; soon on the first run. */
const HEALTH_READ_MS = 60_000;
const FIRST_CHECKS_READ_MS = 5_000;

export type MonitorHomeProps = {
  snapshot: MonitorSnapshot | null;
  loading: boolean;
  error?: string | null;
  onRefresh: () => void;
  /** The last result of every check, kept by the server (B252). */
  loadHealth?: (signal?: AbortSignal) => Promise<SystemDiagnosis>;
  /** Run every check now; the results are kept. */
  onRunDiagnosis: () => Promise<SystemDiagnosis>;
  /** Problems met while Row-Bot started (plugins, tunnel, tokens…). */
  startupWarnings?: readonly string[];
  /** Problems the sidebar indicator counts (parity rows 12, 13). */
  attention?: readonly AttentionProblem[];
  /** A fix changed something (a channel restarted): re-read the problems. */
  onFixed?: () => void;
  /** Up to 200 redacted entries for the console. */
  loadLogs?: (signal?: AbortSignal) => Promise<MonitorLogs>;
  loadTasks?: () => Promise<TaskSummaryPage>;
  writeClipboard?: ClientPlatform['writeClipboard'];
  /** Every background process, with Stop (F1, F6). */
  processes?: BackgroundProcessesIo;
  /** Learning (preview), when this build has it: training shows as a row with Stop. */
  learning?: LearningIO | null;
  /** Today's count from the activity log (D1), linking to Settings › Activity. */
  loadActivitySummary?: (
    since: number,
    signal?: AbortSignal,
  ) => Promise<ActivitySummary>;
  now?: Date;
};

const MAX_HISTORY = 20;

/** Journals arrive newest first; charts and deltas read them oldest first. */
export function chronological<T extends { timestamp: string }>(
  entries: readonly T[] | undefined,
): T[] {
  return [...(entries ?? [])].sort(
    (left, right) =>
      (parseTimestamp(left.timestamp)?.getTime() ?? 0) -
      (parseTimestamp(right.timestamp)?.getTime() ?? 0),
  );
}

function availabilityCopy(subject: string, availability: MonitorAvailability) {
  if (availability === 'missing')
    return `${subject} has not produced status yet.`;
  if (availability === 'corrupt')
    return `${subject} status could not be read safely.`;
  return `${subject} status is unavailable.`;
}

// Health tiles --------------------------------------------------------------

type TileKey =
  'models' | 'channels' | 'mcp' | 'scheduler' | 'knowledge' | 'storage';
const TILES: {
  key: TileKey;
  label: string;
  icon: LucideIcon;
  match: (check: SystemDiagnosisCheck) => boolean;
}[] = [
  {
    key: 'models',
    label: 'Model runtime',
    icon: Cpu,
    match: (check) =>
      ['Ollama', 'Model', 'Cloud API', 'TTS'].includes(check.name) ||
      ['Models', 'Voice'].includes(check.settings_tab),
  },
  {
    key: 'channels',
    label: 'Apps',
    icon: Plug,
    match: (check) =>
      ['MCP', 'Plugins'].includes(check.name) || check.settings_tab === 'Apps',
  },
  {
    key: 'mcp',
    label: 'Skills and tools',
    icon: Sparkles,
    match: (check) =>
      ['Skills', 'Tools', 'Search'].includes(check.name) ||
      ['Skills', 'Tools'].includes(check.settings_tab),
  },
  {
    key: 'scheduler',
    label: 'Scheduler',
    icon: CalendarClock,
    match: (check) =>
      ['Workflows', 'Dream Cycle', 'Tracker'].includes(check.name) ||
      check.settings_tab === 'Tracker',
  },
  {
    key: 'knowledge',
    label: 'Knowledge',
    icon: Brain,
    match: (check) =>
      ['Knowledge', 'Memory Index', 'Wiki Vault', 'Documents'].includes(
        check.name,
      ) || check.settings_tab === 'Memory & documents',
  },
  {
    key: 'storage',
    label: 'System',
    icon: HardDrive,
    match: () => true,
  },
];

/**
 * What a check's link says: the Settings page it opens ("/settings/knowledge#dream-cycle"
 * → Open Memory & documents settings), or the place in Home ("/?tab=workflows" → Open Workflows).
 */
function checkLinkLabel(href: string) {
  if (href.startsWith('/?')) {
    const at = new URLSearchParams(href.slice(2));
    const place = at.get('view') ?? at.get('tab') ?? 'home';
    return `Open ${place[0].toUpperCase()}${place.slice(1)}`;
  }
  const page = href.slice('/settings/'.length).split(/[/?#]/)[0];
  const label = settingsLeaves.find((leaf) => leaf.id === page)?.label;
  return `Open ${label ?? 'the'} settings`;
}

const CHECK_STATUS: Record<
  SystemDiagnosisCheck['status'],
  { tone: Tone; label: string; rank: number }
> = {
  error: { tone: 'danger', label: 'Error', rank: 3 },
  warn: { tone: 'warning', label: 'Needs attention', rank: 2 },
  ok: { tone: 'success', label: 'OK', rank: 1 },
  inactive: { tone: 'neutral', label: 'Not in use', rank: 0 },
};

type TileView = {
  key: TileKey;
  label: string;
  icon: LucideIcon;
  tone: Tone;
  status: string;
  detail: string;
  /** The drawer's one line under its status: the checks below say the rest. */
  headline: string;
  /** "checked 4 minutes ago", or "checked yesterday · Check again". */
  checked: string;
  checks: SystemDiagnosisCheck[];
  /** The worst problem's one fix (Phase 18). */
  fix: ProblemFix | null;
};

const checkedAt = (check: SystemDiagnosisCheck) =>
  new Date(check.checked_at * 1000);

/** When an area was checked: its oldest result once one is out of date. */
function checkedWords(checks: readonly SystemDiagnosisCheck[], now: Date) {
  if (!checks.length) return '';
  const stale = checks.filter((check) => check.stale);
  const times = (stale.length ? stale : checks).map((check) =>
    checkedAt(check).getTime(),
  );
  const at = new Date(stale.length ? Math.min(...times) : Math.max(...times));
  return `checked ${relativeTime(at, now)}${stale.length ? ' · Check again' : ''}`;
}

function groupChecks(checks: readonly SystemDiagnosisCheck[]) {
  const groups = new Map<TileKey, SystemDiagnosisCheck[]>(
    TILES.map((tile) => [tile.key, []]),
  );
  for (const check of checks) {
    const tile = TILES.find((item) => item.match(check))!;
    groups.get(tile.key)!.push(check);
  }
  return groups;
}

function tileFromChecks(
  tile: (typeof TILES)[number],
  checks: SystemDiagnosisCheck[],
  now: Date,
): TileView {
  // Every area has local checks, kept soon after start: none yet means the
  // first run is under way.
  if (!checks.length)
    return {
      ...tile,
      tone: 'neutral',
      status: 'Checking…',
      detail: 'Running the first checks',
      headline: 'Running the first checks',
      checked: '',
      checks,
      fix: null,
    };
  const worst = [...checks].sort(
    (left, right) =>
      CHECK_STATUS[right.status].rank - CHECK_STATUS[left.status].rank,
  )[0];
  const view = CHECK_STATUS[worst.status];
  const ok = checks.filter((check) => check.status === 'ok').length;
  // Name the rest, so "1 of 11 OK" under OK never reads as ten failures (U18).
  const unused = checks.length - ok;
  const problem = worst.status === 'error' || worst.status === 'warn';
  const others = checks.filter(
    (check) => check.status === worst.status && check !== worst,
  ).length;
  const detail = problem
    ? `${worst.name}: ${worst.detail}`
    : worst.status === 'inactive' && !ok
      ? 'Not set up'
      : `${plural(ok, 'check')} OK${unused ? ` · ${unused} not in use` : ''}`;
  return {
    ...tile,
    tone: view.tone,
    status: view.label,
    detail,
    headline: problem
      ? `${worst.name}${others ? ` and ${others} more` : ''}`
      : detail,
    checked: checkedWords(checks, now),
    checks,
    fix: worst.fix ?? null,
  };
}

// Log console ---------------------------------------------------------------

const LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR'] as const;
/** Opens on warnings and errors: the rest is routine (audit: stream lines
 *  flooded the console), one click away under All. */
const FILTERS = ['PROBLEMS', 'ALL', ...LEVELS] as const;
type LogFilter = (typeof FILTERS)[number];
const PROBLEM_LEVELS: readonly string[] = ['WARNING', 'ERROR'];
function matches(filter: LogFilter, entry: MonitorLogEntry) {
  if (filter === 'ALL') return true;
  if (filter === 'PROBLEMS') return PROBLEM_LEVELS.includes(levelOf(entry));
  return levelOf(entry) === filter;
}
function levelOf(entry: MonitorLogEntry) {
  const level = entry.level.toUpperCase();
  if (level === 'CRITICAL') return 'ERROR';
  if (level === 'WARN') return 'WARNING';
  return (LEVELS as readonly string[]).includes(level) ? level : 'INFO';
}

function clock(timestamp: string) {
  const date = parseTimestamp(timestamp);
  if (!date) return timestamp.slice(11, 19) || timestamp;
  return new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date);
}

function LogConsole({
  logs,
  loadLogs,
  writeClipboard,
}: {
  logs: MonitorSnapshot['logs'];
  loadLogs?: (signal?: AbortSignal) => Promise<MonitorLogs>;
  writeClipboard?: ClientPlatform['writeClipboard'];
}) {
  const [entries, setEntries] = useState<MonitorLogEntry[]>(logs.entries);
  const [level, setLevel] = useState<LogFilter>('PROBLEMS');
  const [query, setQuery] = useState('');
  const [follow, setFollow] = useState(true);
  const [collapse, setCollapse] = useState(true);
  const [notice, setNotice] = useState('');
  const [logCopied, setLogCopied] = useCopyFeedback();
  const [error, setError] = useState('');
  const body = useRef<HTMLOListElement>(null);
  const canLoad =
    Boolean(loadLogs) &&
    logs.authorized &&
    logs.availability === 'available' &&
    logs.full_available;

  // Once the full log is read, a snapshot refresh (a few recent lines) must
  // not replace it; the follow poll keeps it current.
  const fullLog = useRef(false);
  useEffect(() => {
    if (!fullLog.current) setEntries(logs.entries);
  }, [logs.entries]);
  useEffect(() => {
    if (!canLoad || !loadLogs) return;
    const abort = new AbortController();
    let timer = 0;
    const read = () => {
      loadLogs(abort.signal).then(
        (value) => {
          if (abort.signal.aborted) return;
          fullLog.current = true;
          setEntries(value.entries);
          setError('');
        },
        () => {
          if (!abort.signal.aborted)
            setError('The full log could not be read. Showing recent lines.');
        },
      );
    };
    read();
    // Follow the tail while the console is on screen.
    if (follow)
      timer = window.setInterval(() => {
        if (document.visibilityState === 'visible') read();
      }, 6000);
    return () => {
      abort.abort();
      window.clearInterval(timer);
    };
  }, [canLoad, follow, loadLogs]);

  const counts = useMemo(() => {
    const value: Record<string, number> = {};
    for (const entry of entries)
      value[levelOf(entry)] = (value[levelOf(entry)] ?? 0) + 1;
    return value;
  }, [entries]);
  const shown = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    const rows: { entry: MonitorLogEntry; repeats: number }[] = [];
    for (const entry of entries) {
      if (!matches(level, entry)) continue;
      if (
        needle &&
        !`${entry.logger} ${entry.message} ${entry.exception}`
          .toLocaleLowerCase()
          .includes(needle)
      )
        continue;
      const last = rows[rows.length - 1];
      if (
        collapse &&
        last &&
        last.entry.message === entry.message &&
        levelOf(last.entry) === levelOf(entry)
      ) {
        last.repeats += 1;
        last.entry = entry;
      } else rows.push({ entry, repeats: 1 });
    }
    return rows;
  }, [collapse, entries, level, query]);

  useEffect(() => {
    if (follow && body.current)
      body.current.scrollTop = body.current.scrollHeight;
  }, [follow, shown]);

  if (!logs.authorized || logs.availability === 'unavailable')
    return (
      <InlineEmpty>
        Logs aren’t available right now. Row-Bot shows no log contents or
        private file paths until they are.
      </InlineEmpty>
    );
  if (logs.availability === 'missing')
    return <InlineEmpty>No local log is available yet.</InlineEmpty>;
  if (logs.availability === 'corrupt')
    return (
      <ErrorState title="Logs unavailable">
        The local log could not be read safely.
      </ErrorState>
    );
  return (
    <div className="log-console">
      <div className="log-console-bar">
        <div role="group" aria-label="Log levels" className="log-levels">
          {FILTERS.map((item) => (
            <button
              key={item}
              type="button"
              className="log-level-chip"
              data-level={item}
              aria-pressed={level === item}
              onClick={() => setLevel(item)}
            >
              {item === 'ALL'
                ? 'All'
                : item === 'PROBLEMS'
                  ? 'Problems'
                  : item.charAt(0) + item.slice(1).toLowerCase()}
              <span>
                {item === 'ALL'
                  ? entries.length
                  : item === 'PROBLEMS'
                    ? (counts.WARNING ?? 0) + (counts.ERROR ?? 0)
                    : (counts[item] ?? 0)}
              </span>
            </button>
          ))}
        </div>
        <label className="log-search">
          <Search size={13} aria-hidden />
          <input
            type="search"
            aria-label="Search logs"
            placeholder="Search logs"
            value={query}
            onChange={(event) => setQuery(event.currentTarget.value)}
          />
        </label>
        <span className="home-page-header-spacer" />
        <label className="log-switch">
          <Toggle
            label="Follow new lines"
            checked={follow}
            onChange={(event) => setFollow(event.currentTarget.checked)}
          />
          <span aria-hidden>Follow</span>
        </label>
        <label className="log-switch">
          <Toggle
            label="Collapse repeated lines"
            checked={collapse}
            onChange={(event) => setCollapse(event.currentTarget.checked)}
          />
          <span aria-hidden>Collapse repeats</span>
        </label>
        <IconButton
          size="sm"
          label="Copy visible log lines"
          disabled={!shown.length}
          onClick={() =>
            void writeClipboardText(
              shown
                .map(
                  ({ entry, repeats }) =>
                    `${entry.timestamp} [${levelOf(entry)}] ${entry.logger ? `[${entry.logger}] ` : ''}${entry.message}${repeats > 1 ? ` (×${repeats})` : ''}${entry.exception ? `\n${entry.exception}` : ''}`,
                )
                .join('\n'),
              writeClipboard,
            ).then((ok) => {
              setLogCopied(ok);
              setNotice(ok ? 'Log lines copied.' : 'Clipboard unavailable.');
            })
          }
        >
          <CopyGlyph copied={logCopied} size={14} idle={ClipboardCopy} />
        </IconButton>
      </div>
      {error && <p className="home-caption">{error}</p>}
      {notice && (
        <p className="visually-hidden" role="status">
          {notice}
        </p>
      )}
      {shown.length ? (
        <ol
          ref={body}
          className="log-lines"
          aria-label="Log lines"
          tabIndex={0}
        >
          {shown.map(({ entry, repeats }, index) => (
            <li
              key={`${entry.timestamp}-${index}`}
              className="log-line"
              data-level={levelOf(entry)}
            >
              <time
                dateTime={entry.timestamp}
                title={absoluteTime(entry.timestamp)}
              >
                {clock(entry.timestamp)}
              </time>
              <span className="log-line-level">
                {levelOf(entry).slice(0, 4)}
              </span>
              {entry.logger && (
                <span className="log-line-logger">{entry.logger}</span>
              )}
              <span className="log-line-message">{entry.message}</span>
              {repeats > 1 && (
                <span
                  className="log-line-repeats"
                  title={`${repeats} identical lines`}
                >
                  ×{repeats}
                </span>
              )}
              {entry.exception && (
                <details className="log-line-exception">
                  <summary>Traceback</summary>
                  <pre>{entry.exception}</pre>
                </details>
              )}
            </li>
          ))}
        </ol>
      ) : (
        <InlineEmpty
          className="log-console-empty"
          action={
            entries.length && level === 'PROBLEMS' && !query.trim() ? (
              <Button className="small" onClick={() => setLevel('ALL')}>
                Show all
              </Button>
            ) : undefined
          }
        >
          {!entries.length
            ? 'No log entries yet.'
            : level === 'PROBLEMS' && !query.trim()
              ? 'No warnings or errors.'
              : 'No lines match.'}
        </InlineEmpty>
      )}
    </div>
  );
}

// History tables ------------------------------------------------------------

/** Row-Bot takes a memory's words out of its history once the memory is gone. */
const DELETED_SINCE = 'A memory deleted since';

function DreamHistory({
  entries,
  now,
}: {
  entries: DreamJournalEntry[];
  now: Date;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const rows = chronological(entries).slice(-MAX_HISTORY).reverse();
  if (!rows.length)
    return <InlineEmpty>Dream Cycle has not recorded a run yet.</InlineEmpty>;
  return (
    <table className="monitor-table" aria-label="Dream Cycle history">
      <thead>
        <tr>
          <th scope="col">When</th>
          <th scope="col" data-numeric="true">
            Merged
          </th>
          <th scope="col" data-numeric="true">
            Enriched
          </th>
          <th scope="col" data-numeric="true">
            Inferred
          </th>
          <th scope="col" data-numeric="true">
            Errors
          </th>
          <th scope="col" className="monitor-table-wide">
            Summary
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((entry, index) => {
          const expanded = open === index;
          const changes =
            entry.merges.length +
            entry.enrichments.length +
            entry.inferred_relations.length;
          return (
            <Fragment key={`${entry.timestamp}-${index}`}>
              <tr data-expanded={expanded ? 'true' : undefined}>
                <td>
                  <button
                    type="button"
                    className="monitor-table-toggle"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : index)}
                  >
                    <ChevronRight size={13} aria-hidden />
                    <When
                      value={entry.timestamp}
                      fallback="Unknown time"
                      now={now}
                    />
                  </button>
                </td>
                <td data-numeric="true">{entry.merges.length}</td>
                <td data-numeric="true">{entry.enrichments.length}</td>
                <td data-numeric="true">{entry.inferred_relations.length}</td>
                <td
                  data-numeric="true"
                  data-tone={entry.errors.length ? 'danger' : undefined}
                >
                  {entry.errors.length}
                </td>
                <td className="monitor-table-wide" title={entry.summary}>
                  {changes || entry.errors.length
                    ? entry.summary || 'No summary'
                    : 'No changes this cycle'}
                </td>
              </tr>
              {expanded && (
                <tr className="monitor-table-detail">
                  <td colSpan={6}>
                    {entry.merges.length > 0 && (
                      <section aria-label="Merges">
                        <strong>Merged duplicates</strong>
                        <ul>
                          {entry.merges.map((merge, mergeIndex) => (
                            <li
                              key={`${merge.duplicate_subject}-${mergeIndex}`}
                            >
                              {merge.survivor_subject
                                ? `${merge.duplicate_subject} → ${merge.survivor_subject}`
                                : DELETED_SINCE}
                              {merge.score !== null &&
                                ` · ${Math.round(merge.score * 100)}% similar`}
                            </li>
                          ))}
                        </ul>
                      </section>
                    )}
                    {entry.enrichments.length > 0 && (
                      <section aria-label="Enrichments">
                        <strong>Enriched memories</strong>
                        <ul>
                          {entry.enrichments.map((item, itemIndex) => (
                            <li key={`${item.subject}-${itemIndex}`}>
                              {item.subject || DELETED_SINCE} ·{' '}
                              {item.old_length} → {item.new_length} characters
                            </li>
                          ))}
                        </ul>
                      </section>
                    )}
                    {entry.inferred_relations.length > 0 && (
                      <section aria-label="Inferred relations">
                        <strong>Inferred links</strong>
                        <ul>
                          {entry.inferred_relations.map(
                            (relation, relationIndex) => (
                              <li
                                key={`${relation.source_subject}-${relation.target_subject}-${relationIndex}`}
                              >
                                {relation.source_subject
                                  ? `${relation.source_subject} — ${relation.relation_type.replaceAll('_', ' ')} → ${relation.target_subject}`
                                  : DELETED_SINCE}
                                {relation.confidence !== null &&
                                  ` · ${Math.round(relation.confidence * 100)}% confident`}
                              </li>
                            ),
                          )}
                        </ul>
                      </section>
                    )}
                    {entry.errors.length > 0 && (
                      <section aria-label="Dream Cycle errors">
                        <strong>Errors</strong>
                        <ul>
                          {entry.errors.map((message, errorIndex) => (
                            <li key={`${message}-${errorIndex}`}>{message}</li>
                          ))}
                        </ul>
                      </section>
                    )}
                    {!changes && !entry.errors.length && (
                      <p className="home-caption">No changes this cycle.</p>
                    )}
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

function ExtractionHistory({
  entries,
  now,
}: {
  entries: ExtractionJournalEntry[];
  now: Date;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const rows = chronological(entries).slice(-MAX_HISTORY).reverse();
  if (!rows.length)
    return (
      <InlineEmpty>
        Knowledge extraction has not recorded a run yet.
      </InlineEmpty>
    );
  return (
    <table className="monitor-table" aria-label="Extraction history">
      <thead>
        <tr>
          <th scope="col">When</th>
          <th scope="col" data-numeric="true">
            Conversations
          </th>
          <th scope="col" data-numeric="true">
            Saved
          </th>
          <th scope="col" data-numeric="true">
            Blocked
          </th>
          <th scope="col" data-numeric="true">
            Skipped
          </th>
          <th scope="col" data-numeric="true">
            Errors
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((entry, index) => {
          const expanded = open === index;
          const saved = entry.threads.reduce(
            (sum, thread) => sum + thread.saved,
            0,
          );
          return (
            <Fragment key={`${entry.timestamp}-${index}`}>
              <tr data-expanded={expanded ? 'true' : undefined}>
                <td>
                  <button
                    type="button"
                    className="monitor-table-toggle"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : index)}
                  >
                    <ChevronRight size={13} aria-hidden />
                    <When
                      value={entry.timestamp}
                      fallback="Unknown time"
                      now={now}
                    />
                  </button>
                </td>
                <td data-numeric="true">{entry.threads.length}</td>
                <td data-numeric="true">{saved}</td>
                <td data-numeric="true">{entry.contradictions_blocked}</td>
                <td data-numeric="true">{entry.low_confidence_skipped}</td>
                <td
                  data-numeric="true"
                  data-tone={entry.errors.length ? 'danger' : undefined}
                >
                  {entry.errors.length}
                </td>
              </tr>
              {expanded && (
                <tr className="monitor-table-detail">
                  <td colSpan={6}>
                    <p>{entry.summary || 'No summary.'}</p>
                    {entry.threads.length > 0 && (
                      <ul>
                        {entry.threads.map((thread, threadIndex) => (
                          <li key={`${thread.label}-${threadIndex}`}>
                            {thread.label}: extracted {thread.extracted}, saved{' '}
                            {thread.saved}
                          </li>
                        ))}
                      </ul>
                    )}
                    {entry.errors.length > 0 && (
                      <ul aria-label="Extraction errors">
                        {entry.errors.map((message, errorIndex) => (
                          <li key={`${message}-${errorIndex}`}>{message}</li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

// Metrics -------------------------------------------------------------------

type Metric = {
  key: string;
  label: string;
  values: number[];
  source: string;
};

function MetricTile({ metric }: { metric: Metric }) {
  const latest = metric.values[metric.values.length - 1];
  const previous = metric.values[metric.values.length - 2];
  const delta =
    previous === undefined
      ? ''
      : latest === previous
        ? 'same as last run'
        : `${latest > previous ? '+' : '−'}${Math.abs(latest - previous)} vs last run`;
  return (
    <div className="metric-tile">
      <span className="metric-label">{metric.label}</span>
      <span className="metric-value">
        {latest ?? '—'}
        <small>{metric.source}</small>
      </span>
      <span className="metric-foot">
        <span className="metric-delta">{delta || 'first run'}</span>
        <Sparkline values={metric.values.slice(-12)} label={metric.label} />
      </span>
    </div>
  );
}

// Page ----------------------------------------------------------------------

export default function MonitorHome({
  snapshot,
  loading,
  error,
  onRefresh,
  loadHealth,
  onRunDiagnosis,
  startupWarnings,
  attention,
  onFixed,
  loadLogs,
  loadTasks,
  writeClipboard,
  processes,
  learning = null,
  loadActivitySummary,
  now: suppliedNow,
}: MonitorHomeProps) {
  const [healthReload, setHealthReload] = useState(0);
  // The Workflows check counts runs and their approvals (B414): an answered
  // approval clears its warning at once.
  useLiveUpdate(['runs', 'approvals'], () =>
    setHealthReload((value) => value + 1),
  );
  const [diagnosisBusy, setDiagnosisBusy] = useState(false);
  const [diagnosisError, setDiagnosisError] = useState('');
  const [copyNotice, setCopyNotice] = useState('');
  const [diagnosisCopied, setDiagnosisCopied] = useCopyFeedback();
  const [drawer, setDrawer] = useState<TileKey | null>(null);
  const [range, setRange] = useState<'24h' | '7d'>('24h');
  const [history, setHistory] = useState<'dream' | 'extraction'>('dream');
  const [details, setDetails] = useState(false);
  const [tasks, setTasks] = useState<TaskSummaryPage | null>(null);
  // A workflow run started, finished or waits (B407): its lane shows it at once.
  const [tasksReload, setTasksReload] = useState(0);
  useLiveUpdate(['runs'], () => setTasksReload((value) => value + 1));
  const [health, setHealth] = useState<SystemDiagnosis | null>(null);
  const [clock, setClock] = useState(() => new Date());
  const now = suppliedNow ?? clock;
  // New data is dated from now, not from the last minute tick.
  useEffect(() => {
    if (suppliedNow) return;
    setClock(new Date());
    const timer = window.setInterval(() => setClock(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, [suppliedNow, snapshot, health, tasks]);

  useEffect(() => {
    if (!loadTasks) return;
    let active = true;
    loadTasks().then(
      (page) => active && setTasks(page),
      () => {},
    );
    return () => {
      active = false;
    };
  }, [loadTasks, tasksReload]);

  // The server checks by itself and keeps every result (B252); the page
  // reads them, never runs a check. Soon again while the first run is on.
  useEffect(() => {
    if (!loadHealth) return;
    const load = loadHealth;
    const abort = new AbortController();
    let timer = 0;
    const later = (delay: number) => {
      timer = window.setTimeout(read, delay);
    };
    const read = () => {
      if (document.visibilityState === 'hidden') return later(HEALTH_READ_MS);
      load(abort.signal).then(
        (value) => {
          if (abort.signal.aborted) return;
          setHealth(value);
          later(value.checks.length ? HEALTH_READ_MS : FIRST_CHECKS_READ_MS);
        },
        () => {
          if (!abort.signal.aborted) later(HEALTH_READ_MS);
        },
      );
    };
    read();
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [healthReload, loadHealth]);

  async function runDiagnosis() {
    if (diagnosisBusy) return;
    setDiagnosisBusy(true);
    setDiagnosisError('');
    setCopyNotice('');
    try {
      setHealth(await onRunDiagnosis());
    } catch (cause) {
      setDiagnosisError(clientError(cause).message);
    } finally {
      setDiagnosisBusy(false);
    }
  }

  /** After a fix: the kept results and the problems are read again. */
  function fixed() {
    setHealthReload((value) => value + 1);
    onFixed?.();
  }

  async function copyDiagnosis() {
    if (!health?.checks.length) return;
    const report = [
      'Row-Bot System Diagnosis',
      '========================================',
      ...health.checks.map(
        (check) => `${check.name}: ${check.status} — ${check.detail}`,
      ),
    ].join('\n');
    const ok = await writeClipboardText(report, writeClipboard);
    setDiagnosisCopied(ok);
    setCopyNotice(
      ok
        ? 'Diagnosis report copied.'
        : 'Could not copy the report. Check clipboard permission and retry.',
    );
  }

  const tiles = useMemo<TileView[]>(() => {
    const failing = (tasks?.items ?? []).filter((task) =>
      FAILED_RUN_STATUSES.has(String(task.last_status ?? '').toLowerCase()),
    ).length;
    const groups = groupChecks(health?.checks ?? []);
    return TILES.map((tile) => {
      const view = tileFromChecks(tile, groups.get(tile.key)!, now);
      // The scheduler check sees the scheduler; failed runs still need you.
      if (tile.key === 'scheduler' && failing && view.tone !== 'danger')
        return {
          ...view,
          tone: 'warning',
          status: 'Needs attention',
          detail: `${plural(failing, 'workflow')} failed last time · ${view.detail}`,
          headline: `${plural(failing, 'workflow')} failed last time`,
          fix: view.fix ?? WORKFLOWS_FIX,
        };
      return view;
    });
  }, [health, now, tasks]);

  const lanes = useMemo<Lane[]>(() => {
    const dated = (value: string) => parseTimestamp(value);
    const extraction = (snapshot?.extraction_journal ?? []).flatMap((entry) => {
      const at = dated(entry.timestamp);
      return at
        ? [
            {
              at,
              failed: entry.errors.length > 0,
              label: `Extraction: ${entry.summary || 'ran'}`,
            },
          ]
        : [];
    });
    const dreams = (snapshot?.dream_journal ?? []).flatMap((entry) => {
      const at = dated(entry.timestamp);
      return at
        ? [
            {
              at,
              failed: entry.errors.length > 0,
              label: `Dream Cycle: ${entry.summary || 'ran'}`,
            },
          ]
        : [];
    });
    const runs = (tasks?.items ?? []).flatMap((task) =>
      (task.recent_runs ?? []).flatMap((run) => {
        const at = dated(run.started_at);
        return at
          ? [
              {
                at,
                failed: FAILED_RUN_STATUSES.has(run.status.toLowerCase()),
                label: `${task.name}: ${runStatus(run.status).label}`,
              },
            ]
          : [];
      }),
    );
    const channels = (snapshot?.logs.entries ?? []).flatMap((entry) => {
      const at = dated(entry.timestamp);
      return at &&
        /channel|telegram|whatsapp|slack|discord|sms/i.test(entry.logger)
        ? [
            {
              at,
              failed: levelOf(entry) === 'ERROR',
              label: `Channel event (${levelOf(entry).toLowerCase()})`,
            },
          ]
        : [];
    });
    return [
      { key: 'extraction', label: 'Extraction', events: extraction },
      { key: 'dream', label: 'Dream Cycle', events: dreams },
      { key: 'workflows', label: 'Workflow runs', events: runs },
      {
        key: 'channels',
        label: 'Channel events',
        events: channels,
        note: 'from recent log lines',
      },
    ];
  }, [snapshot, tasks]);

  const metrics = useMemo<Metric[]>(() => {
    const extraction = chronological(snapshot?.extraction_journal);
    const dreams = chronological(snapshot?.dream_journal);
    return [
      {
        key: 'saved',
        label: 'Memories saved',
        source: 'extraction',
        values: extraction.length
          ? extraction.map((entry) =>
              entry.threads.reduce((sum, thread) => sum + thread.saved, 0),
            )
          : snapshot
            ? [snapshot.extraction.entities_saved]
            : [],
      },
      {
        key: 'scanned',
        label: 'Conversations read',
        source: 'extraction',
        values: extraction.length
          ? extraction.map((entry) => entry.threads.length)
          : snapshot
            ? [snapshot.extraction.threads_scanned]
            : [],
      },
      {
        key: 'blocked',
        label: 'Contradictions blocked',
        source: 'extraction',
        values: extraction.map((entry) => entry.contradictions_blocked),
      },
      {
        key: 'merged',
        label: 'Duplicates merged',
        source: 'Dream Cycle',
        values: dreams.map((entry) => entry.merges.length),
      },
      {
        key: 'enriched',
        label: 'Memories enriched',
        source: 'Dream Cycle',
        values: dreams.map((entry) => entry.enrichments.length),
      },
      {
        key: 'inferred',
        label: 'Links inferred',
        source: 'Dream Cycle',
        values: dreams.map((entry) => entry.inferred_relations.length),
      },
    ].filter((metric) => metric.values.length > 0);
  }, [snapshot]);

  const open = tiles.find((tile) => tile.key === drawer) ?? null;
  const newest = health?.checks.length
    ? Math.max(...health.checks.map((check) => check.checked_at))
    : null;
  // When every check passes and nothing needs you, one line says so and the
  // dashboard waits behind Show details; any problem opens it (U38).
  const allGood =
    Boolean(health?.checks.length) &&
    !diagnosisBusy &&
    !error &&
    !attention?.length &&
    !startupWarnings?.length &&
    tiles.every((tile) => tile.tone === 'success' || tile.tone === 'neutral');
  const showDetails = details || !allGood;
  return (
    <section
      className="monitor-home home-page"
      aria-labelledby="monitor-heading"
    >
      <header className="home-page-header">
        <h2 id="monitor-heading">System Monitor</h2>
        <p className="home-caption" role="status">
          {diagnosisBusy
            ? 'Checking every service…'
            : newest
              ? `Checked ${relativeTime(new Date(newest * 1000), now)}`
              : 'Checking…'}
        </p>
        <span className="home-page-header-spacer" />
        {newest && (
          <IconButton
            size="sm"
            label="Copy diagnosis report"
            onClick={() => void copyDiagnosis()}
          >
            <CopyGlyph
              copied={diagnosisCopied}
              size={14}
              idle={ClipboardCopy}
            />
          </IconButton>
        )}
        <IconButton
          size="sm"
          label={loading ? 'Refreshing…' : 'Refresh monitor'}
          disabled={loading}
          onClick={() => {
            onRefresh();
            setHealthReload((value) => value + 1);
          }}
        >
          <RefreshCw size={15} aria-hidden />
        </IconButton>
        <Button
          variant="primary"
          className="small"
          disabled={diagnosisBusy}
          onClick={() => void runDiagnosis()}
        >
          <Stethoscope size={14} aria-hidden />
          {diagnosisBusy ? 'Checking…' : 'Run diagnosis'}
        </Button>
      </header>
      {copyNotice && (
        <p className="home-caption" role="status">
          {copyNotice}
        </p>
      )}
      {diagnosisError && (
        <ErrorState title="Diagnosis unavailable">{diagnosisError}</ErrorState>
      )}
      {error && (
        <ErrorState
          title="Monitor refresh failed"
          action={
            <Button className="small" onClick={onRefresh}>
              Try again
            </Button>
          }
        >
          {error}
        </ErrorState>
      )}
      {attention && attention.length > 0 && (
        // What the sidebar's indicator counts (parity rows 12, 13), each
        // with the place to fix it.
        <section
          className="monitor-section monitor-startup"
          aria-labelledby="attention-heading"
        >
          <header className="monitor-section-head">
            <h3 id="attention-heading">Needs attention</h3>
          </header>
          <ul className="monitor-startup-list monitor-attention-list">
            {attention.map((problem) => (
              <li key={problem.id}>
                <TriangleAlert size={14} aria-hidden />
                <span>
                  <strong>{problem.title}</strong> {problem.detail}
                </span>
                {problem.place === 'memory' && (
                  // Row-Bot restarted for lack of memory (U8): how to resize, cloud speech-to-text, Dismiss.
                  <span className="monitor-attention-fix">
                    <MemoryNoticeActions
                      problem={problem}
                      onDismissed={fixed}
                    />
                  </span>
                )}
                {problem.fix && (
                  <span className="monitor-attention-fix">
                    <FixAction
                      fix={problem.fix}
                      onCheckAgain={() => void runDiagnosis()}
                      onFixed={fixed}
                    />
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {allGood && (
        <div className="monitor-all-good" role="status">
          <StatusDot tone="success" label="Everything’s working" showLabel />
          <Button
            variant="ghost"
            className="small"
            aria-expanded={details}
            onClick={() => setDetails((value) => !value)}
          >
            {details ? 'Hide details' : 'Show details'}
          </Button>
        </div>
      )}
      {showDetails && (
        <ul className="health-strip" aria-label="Health">
          {tiles.map((tile) => {
            const Icon = tile.icon;
            return (
              <li key={tile.key} className="health-tile-cell">
                <button
                  type="button"
                  className="health-tile"
                  data-tone={tile.tone}
                  aria-busy={diagnosisBusy || undefined}
                  onClick={() => setDrawer(tile.key)}
                >
                  <span className="health-tile-head">
                    <Icon size={15} aria-hidden />
                    <span className="health-tile-name">{tile.label}</span>
                  </span>
                  <StatusDot
                    tone={tile.tone}
                    label={tile.status}
                    showLabel
                    pulse={diagnosisBusy || !tile.checks.length}
                  />
                  <span className="health-tile-detail">{tile.detail}</span>
                  {tile.checked && (
                    <span className="health-tile-time">{tile.checked}</span>
                  )}
                </button>
                {tile.fix && (
                  // One fix per tile, beside its button (Phase 18).
                  <div className="health-tile-fix">
                    <FixAction
                      fix={tile.fix}
                      onCheckAgain={() => void runDiagnosis()}
                      onFixed={fixed}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {health && showDetails && (
        <SettingRow
          className="monitor-connection-checks"
          label="Hourly connection checks"
          description={
            health.hourly_network_checks
              ? 'On: they contact your providers, accounts and the internet every hour. Turn them off in Settings › System › Privacy.'
              : 'Off: they run only when you choose Run diagnosis. Turn them on in Settings › System › Privacy.'
          }
          control={
            <Hint label="Open Settings › System › Privacy">
              <Link
                className="button ghost icon-button icon-action icon-action-md"
                to="/settings/system#connection-checks"
                aria-label="Open Settings › System › Privacy"
              >
                <ChevronRight size={16} aria-hidden />
              </Link>
            </Hint>
          }
        />
      )}
      {loadActivitySummary && (
        <ActivityToday load={loadActivitySummary} now={suppliedNow} />
      )}
      {processes && <BackgroundProcesses io={processes} learning={learning} />}
      {startupWarnings && startupWarnings.length > 0 && (
        <section
          className="monitor-section monitor-startup"
          aria-labelledby="startup-heading"
        >
          <header className="monitor-section-head">
            <h3 id="startup-heading">Start-up warnings</h3>
          </header>
          <ul className="monitor-startup-list">
            {startupWarnings.map((warning, index) => (
              <li key={index}>
                <TriangleAlert size={14} aria-hidden />
                <span>{warning}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {!snapshot && loading && (
        <p className="home-caption" role="status">
          Loading System Monitor…
        </p>
      )}
      {snapshot && showDetails && (
        <>
          <section
            className="monitor-section"
            aria-labelledby="activity-heading"
          >
            <header className="monitor-section-head">
              <h3 id="activity-heading">Activity</h3>
              <Segmented
                label="Activity range"
                size="sm"
                value={range}
                onChange={setRange}
                options={[
                  { value: '24h', label: '24 hours' },
                  { value: '7d', label: '7 days' },
                ]}
              />
            </header>
            <Swimlane
              lanes={lanes}
              hours={range === '24h' ? 24 : 24 * 7}
              now={now}
            />
          </section>
          <section
            className="monitor-section"
            aria-labelledby="maintenance-heading"
          >
            <header className="monitor-section-head">
              <h3 id="maintenance-heading">Maintenance</h3>
              <p className="home-caption">
                {snapshot.extraction.availability === 'available'
                  ? snapshot.extraction.last_run
                    ? `Extraction every ${snapshot.extraction.interval_hours}h · ran ${relativeTime(snapshot.extraction.last_run, now)}`
                    : 'Extraction has not run yet; it starts automatically.'
                  : availabilityCopy(
                      'Knowledge extraction',
                      snapshot.extraction.availability,
                    )}
                {' · '}
                {snapshot.dream.availability !== 'available'
                  ? availabilityCopy('Dream Cycle', snapshot.dream.availability)
                  : !snapshot.dream.enabled
                    ? 'Dream Cycle is off (Settings › Memory & documents).'
                    : `Dream Cycle ${snapshot.dream.window} · ${snapshot.dream.last_run ? `ran ${relativeTime(snapshot.dream.last_run, now)}` : 'not run yet'}`}
                {snapshot.voice &&
                  ` · Voice replies start in ${(snapshot.voice.first_audio_p50_ms / 1000).toFixed(1)} s (9 in 10 within ${(snapshot.voice.first_audio_p90_ms / 1000).toFixed(1)} s)`}
              </p>
            </header>
            {metrics.length ? (
              <div
                className="metric-grid"
                aria-label="Maintenance metrics"
                role="group"
              >
                {metrics.map((metric) => (
                  <MetricTile key={metric.key} metric={metric} />
                ))}
              </div>
            ) : (
              <InlineEmpty>No maintenance runs recorded yet.</InlineEmpty>
            )}
          </section>
          <section
            className="monitor-section"
            aria-labelledby="history-heading"
          >
            <header className="monitor-section-head">
              <h3 id="history-heading">History</h3>
              <Segmented
                label="History"
                size="sm"
                value={history}
                onChange={setHistory}
                options={[
                  { value: 'dream', label: 'Dream Cycle' },
                  { value: 'extraction', label: 'Extraction' },
                ]}
              />
            </header>
            {history === 'dream' ? (
              <DreamHistory entries={snapshot.dream_journal} now={now} />
            ) : (
              <ExtractionHistory
                entries={snapshot.extraction_journal}
                now={now}
              />
            )}
          </section>
          <section className="monitor-section" aria-labelledby="logs-heading">
            <header className="monitor-section-head">
              <h3 id="logs-heading">Logs</h3>
            </header>
            <LogConsole
              logs={snapshot.logs}
              loadLogs={loadLogs}
              writeClipboard={writeClipboard}
            />
          </section>
        </>
      )}
      <Drawer
        open={open !== null}
        onOpenChange={(next) => {
          if (!next) setDrawer(null);
        }}
        title={open?.label ?? ''}
        description={open ? `${open.status} · ${open.headline}` : undefined}
        closeLabel="Close health detail"
        className="health-drawer"
      >
        {open && (
          <div className="health-detail">
            {open.checks.length ? (
              <ul className="health-checks" aria-label={`${open.label} checks`}>
                {open.checks.map((check, index) => {
                  const view = CHECK_STATUS[check.status];
                  const href = check.settings_href;
                  return (
                    <li key={`${check.name}-${index}`}>
                      <div className="health-check-head">
                        <strong>{check.name}</strong>
                        <StatusDot
                          tone={view.tone}
                          label={view.label}
                          showLabel
                        />
                      </div>
                      <p>{check.detail}</p>
                      <p className="health-check-time">
                        <time
                          dateTime={checkedAt(check).toISOString()}
                          title={absoluteTime(checkedAt(check))}
                        >
                          checked {relativeTime(checkedAt(check), now)}
                        </time>
                        {check.stale && (
                          <>
                            {' · '}
                            <button
                              type="button"
                              className="settings-inline-action"
                              disabled={diagnosisBusy}
                              onClick={() => void runDiagnosis()}
                            >
                              Check again
                            </button>
                          </>
                        )}
                      </p>
                      {check.fix ? (
                        <FixAction
                          fix={check.fix}
                          onCheckAgain={() => void runDiagnosis()}
                          onFixed={fixed}
                        />
                      ) : (
                        href && (
                          <Link className="overview-section-link" to={href}>
                            {checkLinkLabel(href)}
                          </Link>
                        )
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <InlineEmpty>
                The first checks are running; their results appear here in a
                moment.
              </InlineEmpty>
            )}
            <Button
              className="small"
              disabled={diagnosisBusy}
              onClick={() => void runDiagnosis()}
            >
              <Stethoscope size={14} aria-hidden />
              {diagnosisBusy
                ? 'Checking…'
                : open.checks.length
                  ? 'Run again'
                  : 'Run diagnosis'}
            </Button>
          </div>
        )}
      </Drawer>
    </section>
  );
}
