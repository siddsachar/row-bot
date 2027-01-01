import type {
  EventRecord,
  ToolActivity,
  TraceMediaReference,
  TranscriptRow,
  TranscriptTraceGroup,
  TranscriptTraceItem,
} from '../../api/types';
import { publicBlockText } from './TranscriptBlocks';
import type { GeneratedMedia } from './TranscriptMessage';
import { cardKey, tracedCards, type TranscriptCard } from './TranscriptCards';

export type TranscriptItem = {
  row: TranscriptRow;
  traces: TranscriptTraceGroup[];
  /** Chart blocks from folded tool results (B4). */
  embeds: TranscriptRow['blocks'];
  /** Generated media from this turn's tools, rendered once (B22). */
  media: GeneratedMedia[];
  /** Designs and code folders the turn created, connections it needs. */
  cards: TranscriptCard[];
  /** What the turn made on the way (finals first), folded under its steps. */
  working?: WorkingFiles;
  /** Agents the turn started, one stub each (B241). */
  agents: TracedAgent[];
  /** Its steps check a finished job: the answer from before them, shown with them. */
  firstAnswer?: string;
};

/** An agent a turn started, as the turn stored it (B241). */
export type TracedAgent = {
  run_id: string;
  name: string;
  /** Its status when the turn recorded it; the live feed supersedes it. */
  status: string;
  profile_id: string;
};

/** The tools that start agents; the others only look at existing ones. */
const STARTS_AGENTS = new Set(['delegate_work', 'agent_retry']);

/** The agents a turn started, once each, in the order it started them. */
export function tracedAgents(groups: TranscriptTraceGroup[]): TracedAgent[] {
  const agents = new Map<string, TracedAgent>();
  for (const group of groups)
    for (const item of group.items) {
      if (
        item.specialization?.kind !== 'delegated_agent' ||
        !STARTS_AGENTS.has(item.canonical_name)
      )
        continue;
      for (const run of item.specialization.agent_runs ?? [])
        agents.set(run.run_id, {
          run_id: run.run_id,
          name: run.display_name,
          status: run.status,
          profile_id: run.profile_id ?? '',
        });
    }
  return [...agents.values()];
}

/**
 * What the person sent themself: a plain message, one sent from a page, or the
 * one that started Keep going. Any other note is Row-Bot's own line.
 */
export function isPersonsMessage(row: { note?: string | null }): boolean {
  return !row.note || row.note === 'page' || row.note === 'keep_going';
}

/**
 * Where a speaker's turn begins (B271): a person's message after anything
 * else, the first reply after it. Follow-up rows of the same turn (more
 * activity, the next block of the reply) do not begin one.
 */
export function turnStarts(items: readonly TranscriptItem[]): boolean[] {
  return items.map((item, index) => {
    const previous = items[index - 1];
    return (
      !previous ||
      previous.row.role !== item.row.role ||
      Boolean(previous.row.note)
    );
  });
}

/**
 * Whether Row-Bot carried the chat on by itself after its last computer use
 * setup card (a restart for a Mac permission): the card then sends nothing.
 */
export function carriedOnAfterSetup(items: readonly TranscriptItem[]): boolean {
  let waiting = false;
  let carried = false;
  for (const { row, cards } of items)
    if (cards.some((card) => card.kind === 'computer_use')) {
      waiting = true;
      carried = false;
    } else if (waiting && row.note === 'continuation') carried = true;
  return carried;
}

/**
 * Which rows offer Row-Bot's browser pane (U16): each reply that used the
 * browser offers it once, at its last row that did.
 */
export function browserOffers(items: readonly TranscriptItem[]): boolean[] {
  const offers = items.map(() => false);
  let last = -1;
  items.forEach((item, index) => {
    if (item.row.role !== 'assistant') {
      last = -1;
      return;
    }
    if (item.traces.some((group) => group.kind === 'browser')) {
      if (last >= 0) offers[last] = false;
      offers[index] = true;
      last = index;
    }
  });
  return offers;
}

function hasContent(row: TranscriptRow) {
  return (
    Boolean(row.content_ref && row.content_status === 'lazy') ||
    row.blocks.some(
      (block) =>
        (block.type !== 'text' && block.type !== 'markdown') ||
        Boolean(publicBlockText(block).trim()),
    )
  );
}

function prompt(safeInput: string | undefined) {
  if (!safeInput) return undefined;
  try {
    const value: unknown = JSON.parse(safeInput);
    if (value && typeof value === 'object' && !Array.isArray(value)) {
      const record = value as Record<string, unknown>;
      for (const key of ['prompt', 'description', 'instruction'])
        if (typeof record[key] === 'string' && record[key])
          return (record[key] as string).slice(0, 400);
    }
  } catch {
    /* A bounded non-JSON input has no prompt field. */
  }
  return undefined;
}

/**
 * What a reply made on the way (finals first): recordings, edits, frames,
 * contact sheets, screenshots. One quiet row under its steps opens them.
 */
export type WorkingFiles = {
  media: GeneratedMedia[];
  cards: TranscriptCard[];
};

/** A file made on the way, never shown inline. */
export function isWorkingMedia(media: GeneratedMedia) {
  return media.role === 'working';
}

/** A recording or a video edit: the workshop, not the result. */
export function isWorkingCard(card: TranscriptCard) {
  return card.kind === 'recording' || card.kind === 'video_edit';
}

/**
 * Adds media once by reference. A final presented again is never shown
 * twice: the first one shows, marked final.
 */
function addMedia(list: GeneratedMedia[], value: GeneratedMedia) {
  const at = list.findIndex((known) => known.reference === value.reference);
  if (at < 0) list.push(value);
  else if (value.presented && !list[at].presented)
    list[at] = { ...list[at], final: true };
}

/** A picture's or video's size, when the server knows it: its place is kept. */
function mediaSize(media: { width?: number | null; height?: number | null }) {
  return media.width && media.height
    ? { width: media.width, height: media.height }
    : {};
}

export function tracedMedia(groups: TranscriptTraceGroup[]): GeneratedMedia[] {
  const media: GeneratedMedia[] = [];
  for (const group of groups)
    for (const item of group.items)
      for (const value of item.specialization?.media ?? [])
        addMedia(media, {
          reference: value.media_ref,
          mime: value.mime_type,
          // The prompt the server kept names the picture and its download (T9);
          // a presented final carries its caption.
          caption: value.prompt || prompt(item.safe_input),
          // A contact sheet from before roles is a working file too.
          ...(value.role
            ? { role: value.role }
            : item.canonical_name === 'analyze_image'
              ? { role: 'working' as const }
              : {}),
          // A presented final carries its name in the chat's files.
          ...(value.name
            ? { presented: true, label: value.name }
            : item.canonical_name === 'Browser Screenshot'
              ? { label: 'Page screenshot' }
              : item.canonical_name === 'analyze_image'
                ? { label: 'Contact sheet' }
                : {}),
          ...mediaSize(value),
        });
  return media;
}

/** A step that finished in the live turn, as its latest `tool.activity` says. */
export type FinishedStep = Pick<
  TranscriptTraceItem,
  'status' | 'safe_summary' | 'summary_truncated' | 'content_ref'
> &
  Partial<Pick<TranscriptTraceItem, 'specialization' | 'refused'>>;

/** Steps the live turn finished: Row-Bot's question answered after its turn paused (N4), an approved action. */
export function finishedLiveSteps(
  activity: readonly EventRecord[],
): Map<string, FinishedStep> {
  const finished = new Map<string, FinishedStep>();
  for (const record of activity) {
    if (record.event.type !== 'tool.activity') continue;
    const value = record.event.payload;
    if (
      value.state !== 'tool_done' ||
      !value.tool_call_id ||
      !value.status ||
      value.status === 'pending'
    )
      continue;
    finished.set(value.tool_call_id, {
      status: value.status,
      safe_summary: value.safe_summary ?? '',
      summary_truncated: value.summary_truncated ?? false,
      content_ref: value.content_ref ?? '',
      ...(value.specialization ? { specialization: value.specialization } : {}),
      ...(value.refused ? { refused: value.refused } : {}),
    });
  }
  return finished;
}

const NO_BLOCKS: TranscriptRow['blocks'] = [];

/**
 * The message that began the newest turn. One sent while Row-Bot worked, which
 * that turn read, began nothing: it stands among the turn's steps.
 */
export function turnBegins(rows: readonly TranscriptRow[]) {
  return rows
    .map((row) => row.role === 'user' && !row.mid_turn)
    .lastIndexOf(true);
}

/** The model step a live row streams: `assistant:live:<pass>:<segment>`. */
function liveSegment(row: TranscriptRow) {
  return row.id.startsWith('assistant:live:')
    ? row.id.slice(row.id.lastIndexOf(':') + 1)
    : '';
}

type Specialization = NonNullable<TranscriptTraceItem['specialization']>;

/** A step's specialization with the media it made added, once each. */
function withMedia(
  specialization: Specialization | null | undefined,
  media: readonly TraceMediaReference[] | undefined,
): Specialization | undefined {
  const known = specialization?.media ?? [];
  const added = (media ?? []).filter(
    (value) => !known.some((item) => item.media_ref === value.media_ref),
  );
  if (!added.length) return specialization ?? undefined;
  return {
    ...(specialization ?? { kind: 'media' }),
    media_kind: specialization?.media_kind || 'attachment',
    media: [...known, ...added],
  };
}

/**
 * A saved step read in before its result came (a re-read mid-turn) shows the
 * media the live turn says it made, in its own place.
 */
function withLiveMedia(
  rows: readonly TranscriptRow[],
  made: ReadonlyMap<string, TraceMediaReference[]>,
): readonly TranscriptRow[] {
  if (!made.size) return rows;
  const missing = (item: TranscriptTraceItem) =>
    withMedia(item.specialization, made.get(item.call_id)) !==
    item.specialization;
  let changed = false;
  const next = rows.map((row) => {
    if (!row.traces?.some((group) => group.items.some(missing))) return row;
    changed = true;
    return {
      ...row,
      traces: row.traces.map((group) =>
        group.items.some(missing)
          ? {
              ...group,
              items: group.items.map((item) =>
                missing(item)
                  ? {
                      ...item,
                      specialization: withMedia(
                        item.specialization,
                        made.get(item.call_id),
                      ),
                    }
                  : item,
              ),
            }
          : group,
      ),
    };
  });
  return changed ? next : rows;
}

/** The rows without the saved, still pending items of these calls; the same rows when none is there. */
function withoutSteps(
  rows: readonly TranscriptRow[],
  calls: ReadonlySet<string>,
): readonly TranscriptRow[] {
  if (!calls.size) return rows;
  let changed = false;
  const next = rows.map((row) => {
    if (
      !row.traces?.some((group) =>
        group.items.some(
          (item) => item.status === 'pending' && calls.has(item.call_id),
        ),
      )
    )
      return row;
    changed = true;
    return {
      ...row,
      traces: (row.traces ?? [])
        .map((group) =>
          withItems(
            group,
            group.items.filter(
              (item) => !(item.status === 'pending' && calls.has(item.call_id)),
            ),
          ),
        )
        .filter((group) => group.items.length),
    };
  });
  return changed ? next : rows;
}

/** A live tool step as one trace group, as the saved row will show it. */
function liveGroup(
  record: EventRecord,
  order: number,
  media: TraceMediaReference[] | undefined,
): TranscriptTraceGroup {
  const value = record.event.payload as ToolActivity;
  const status = value.status ?? 'pending';
  // Its media and cards with it, as its saved step carries them (B22).
  const specialization = withMedia(value.specialization, media);
  return {
    group_id: value.group_id || value.tool_call_id || record.event.event_id,
    name: value.group_name || value.tool_name || 'tool',
    kind: value.group_kind ?? 'generic',
    group_order: order,
    status,
    counts: { [status]: 1 },
    items: [
      {
        item_id: value.item_id || value.tool_call_id || record.event.event_id,
        group_id: value.group_id || value.tool_call_id || record.event.event_id,
        call_id: value.tool_call_id || record.event.event_id,
        result_message_id: value.message_id ?? '',
        call_order: 0,
        group_order: order,
        canonical_name: value.tool_name || 'tool',
        group_name: value.group_name || value.tool_name || 'tool',
        group_kind: value.group_kind ?? 'generic',
        status,
        safe_input: value.safe_input ?? '',
        safe_summary: value.safe_summary ?? '',
        summary_truncated: value.summary_truncated ?? false,
        content_ref: value.content_ref ?? '',
        ...(value.app ? { app: value.app } : {}),
        ...(value.refused ? { refused: value.refused } : {}),
        ...(status !== 'pending' && specialization ? { specialization } : {}),
      },
    ],
  };
}

/**
 * The live events without the finished steps that are saved above the rows
 * shown. Steps are saved in the order they began, so one that began before a
 * step these rows hold is saved too, further up the chat.
 */
export function withoutSavedAbove(
  rows: readonly TranscriptRow[],
  activity: readonly EventRecord[],
): readonly EventRecord[] {
  const held = new Set(
    rows.flatMap((row) =>
      (row.traces ?? []).flatMap((group) =>
        group.items.map((item) => item.call_id),
      ),
    ),
  );
  const pending = new Map<string, boolean>();
  for (const { event } of activity)
    if (event.type === 'tool.activity' && event.payload.tool_call_id)
      pending.set(
        event.payload.tool_call_id,
        (event.payload.status ?? 'pending') === 'pending',
      );
  const began = [...pending.keys()];
  const above = new Set(
    began
      .slice(0, began.map((call) => held.has(call)).lastIndexOf(true) + 1)
      .filter((call) => !held.has(call) && !pending.get(call)),
  );
  if (!above.size) return activity;
  return activity.filter(
    ({ event }) =>
      !(
        (event.type === 'tool.activity' || event.type === 'media.available') &&
        event.payload.tool_call_id &&
        above.has(event.payload.tool_call_id)
      ),
  );
}

export type LiveTurn = {
  /** The rows, with each finished live step under the model step that took it. */
  rows: readonly TranscriptRow[];
  /** Steps still running, or with no model step to sit under: the turn's live line. */
  running: TranscriptTraceGroup[];
  /** Every live step, wherever it shows. */
  all: TranscriptTraceGroup[];
};

/**
 * The turn in flight in the order it happened (5.3.3): each model step's
 * words, then the tool steps it took with what they made, then the next
 * step's words, as the saved turn reads after a reload. A step that wrote no
 * words gets a row of its own, between the steps around it. Steps still
 * running stay on the turn's live line at its end, the newest thing it does.
 */
export function liveTurn(
  saved: readonly TranscriptRow[],
  activity: readonly EventRecord[],
  turnRunning = false,
): LiveTurn {
  // Each step's latest event, in the order the steps began.
  const steps = new Map<string, { record: EventRecord; began: bigint }>();
  const made = new Map<string, TraceMediaReference[]>();
  for (const record of activity) {
    const event = record.event;
    if (event.type === 'tool.activity') {
      const key = event.payload.tool_call_id ?? event.event_id;
      steps.set(key, {
        record,
        began:
          steps.get(key)?.began ?? BigInt(event.projection_revision || '0'),
      });
    } else if (event.type === 'media.available' && event.payload.tool_call_id) {
      const known = made.get(event.payload.tool_call_id) ?? [];
      if (!known.some((media) => media.media_ref === event.payload.media_ref))
        made.set(event.payload.tool_call_id, [
          ...known,
          {
            media_ref: event.payload.media_ref,
            mime_type: event.payload.mime_type,
            ...(event.payload.prompt ? { prompt: event.payload.prompt } : {}),
            ...(event.payload.role ? { role: event.payload.role } : {}),
            ...(event.payload.name ? { name: event.payload.name } : {}),
            ...mediaSize(event.payload),
          },
        ]);
    }
  }
  // A step the chat re-read mid-step is saved before it finishes: while it
  // still runs it stays on the live line. Under its words it read as done, and
  // the live line, left with nothing, said "Thinking…" (I31).
  const inFlight = new Set(
    [...steps]
      .filter(
        ([, { record }]) =>
          record.event.type === 'tool.activity' &&
          (record.event.payload.status ?? 'pending') === 'pending',
      )
      .map(([key]) => key),
  );
  // A step saved while it ran whose live event the chat no longer holds
  // still runs too: it stays on the live line, not under its words with
  // "Thinking…" below (R15).
  const turnStart = turnBegins(saved);
  const savedRunning = turnRunning
    ? saved.slice(turnStart + 1).flatMap((row) =>
        (row.traces ?? []).flatMap((group) => {
          const items = group.items.filter(
            (item) => item.status === 'pending' && !steps.has(item.call_id),
          );
          return items.length ? [withItems(group, items)] : [];
        }),
      )
    : [];
  for (const group of savedRunning)
    for (const item of group.items) inFlight.add(item.call_id);
  const rows = withoutSteps(withLiveMedia(saved, made), inFlight);
  const settled = new Set(
    rows.flatMap((row) =>
      (row.traces ?? []).flatMap((group) =>
        group.items.map((item) => item.call_id),
      ),
    ),
  );
  const all: TranscriptTraceGroup[] = [...savedRunning];
  const running: TranscriptTraceGroup[] = [...savedRunning];
  const placed = new Map<
    string,
    { groups: TranscriptTraceGroup[]; began: bigint }
  >();
  for (const [key, { record, began }] of steps) {
    if (settled.has(key) || record.event.type !== 'tool.activity') continue;
    const value = record.event.payload;
    const group = liveGroup(record, all.length, made.get(key));
    all.push(group);
    if (group.status === 'pending' || !value.segment_id) {
      running.push(group);
      continue;
    }
    const step = placed.get(value.segment_id);
    if (step) step.groups.push(group);
    else placed.set(value.segment_id, { groups: [group], began });
  }
  if (!placed.size) return { rows, running, all };
  // A live row's words end before its own steps begin and after the steps
  // of the model steps before it: the projection revisions order them.
  const slots: { at: bigint; row: TranscriptRow }[] = [];
  const others: TranscriptRow[] = [];
  let first = -1;
  rows.forEach((row) => {
    const segment = liveSegment(row);
    // So is a message the turn has just read, until its step is saved.
    if (!segment && !(row.mid_turn && row.render_revision)) {
      others.push(row);
      return;
    }
    if (first < 0) first = others.length;
    const step = placed.get(segment);
    placed.delete(segment);
    slots.push({
      at: BigInt(row.render_revision || '0'),
      row: step ? { ...row, traces: step.groups } : row,
    });
  });
  for (const [segment, step] of placed)
    slots.push({
      at: step.began,
      row: {
        id: `assistant:live-step:${segment}`,
        role: 'assistant',
        blocks: NO_BLOCKS,
        traces: step.groups,
      },
    });
  slots.sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0));
  // Tool steps at the turn's end that said nothing and made nothing to show
  // stay on its live line, one group with the step in progress, until words
  // or a picture follow them.
  for (let last = slots.at(-1); last; last = slots.at(-1)) {
    const traces = last.row.traces ?? [];
    if (
      liveSegment(last.row) ||
      last.row.role === 'user' ||
      tracedMedia(traces).length ||
      tracedCards(traces).length
    )
      break;
    running.unshift(...traces);
    slots.pop();
  }
  const at = first < 0 ? others.length : first;
  return {
    rows: [
      ...others.slice(0, at),
      ...slots.map((slot) => slot.row),
      ...others.slice(at),
    ],
    running,
    all,
  };
}

const GROUP_ORDER = [
  'uncertain',
  'blocked',
  'failed',
  'cancelled',
  'pending',
] as const;

/** A trace group with these items, its counts and status worked out again. */
function withItems(
  group: TranscriptTraceGroup,
  items: TranscriptTraceGroup['items'],
): TranscriptTraceGroup {
  const counts: TranscriptTraceGroup['counts'] = {};
  for (const item of items)
    counts[item.status] = (counts[item.status] ?? 0) + 1;
  const status: TranscriptTraceItem['status'] =
    GROUP_ORDER.find((value) => counts[value]) ?? 'succeeded';
  return { ...group, items, counts, status };
}

/**
 * Saved rows read as the live turn left them: a step still pending in its
 * saved row but finished live reads as finished in its own place, with its
 * card (so an answered question shows "You chose: …" where it was asked,
 * before the reply that follows), until the saved row catches up.
 */
export function settleFinishedSteps(
  rows: readonly TranscriptRow[],
  finished: ReadonlyMap<string, FinishedStep>,
): readonly TranscriptRow[] {
  if (!finished.size) return rows;
  let changed = false;
  const settled = rows.map((row) => {
    const traces = row.traces ?? [];
    if (
      !traces.some((group) =>
        group.items.some(
          (item) => item.status === 'pending' && finished.has(item.call_id),
        ),
      )
    )
      return row;
    changed = true;
    return {
      ...row,
      traces: traces.map((group) => {
        return withItems(
          group,
          group.items.map((item) =>
            item.status === 'pending' && finished.has(item.call_id)
              ? { ...item, ...finished.get(item.call_id)! }
              : item,
          ),
        );
      }),
    };
  });
  return changed ? settled : rows;
}

/**
 * Display items for a transcript: tool result rows fold into their parent,
 * their charts and generated media hoist onto that parent, and consecutive
 * assistant rows that only called tools merge into one activity row. A result
 * whose step is in an older part of a long chat is left out, as it is under
 * its step: its raw text is never a message of its own, for anyone or any
 * screen reader (V6); only a chart it made still shows.
 */
export function buildTranscript(
  rows: readonly TranscriptRow[],
): TranscriptItem[] {
  const charts = new Map<string, TranscriptRow['blocks']>();
  for (const row of rows) {
    if (row.role !== 'tool' || !row.trace_parent_id) continue;
    const blocks = row.blocks.filter((block) => block.type === 'chart');
    if (blocks.length)
      charts.set(row.trace_parent_id, [
        ...(charts.get(row.trace_parent_id) ?? []),
        ...blocks,
      ]);
  }
  const items: TranscriptItem[] = [];
  for (const row of rows) {
    if (
      row.role === 'tool' &&
      (row.trace_parent_id ||
        !row.blocks.some((block) => block.type === 'chart'))
    )
      continue;
    const traces = row.traces ?? [];
    const item: TranscriptItem = {
      row,
      traces,
      embeds: charts.get(row.id) ?? [],
      media: tracedMedia(traces),
      cards: tracedCards(traces),
      agents: tracedAgents(traces),
      ...(row.first_answer ? { firstAnswer: row.first_answer } : {}),
    };
    const content = hasContent(row);
    const previous = items.at(-1);
    if (
      row.role === 'assistant' &&
      !content &&
      !item.firstAnswer &&
      previous?.row.role === 'assistant' &&
      !hasContent(previous.row)
    ) {
      previous.traces = [...previous.traces, ...item.traces];
      previous.embeds = [...previous.embeds, ...item.embeds];
      const media = [...previous.media];
      for (const value of item.media) addMedia(media, value);
      previous.media = media;
      previous.cards = [
        ...previous.cards,
        ...item.cards.filter(
          (card) =>
            !previous.cards.some((known) => cardKey(known) === cardKey(card)),
        ),
      ];
      previous.agents = tracedAgents(previous.traces);
      continue;
    }
    if (
      !content &&
      !item.firstAnswer &&
      !traces.length &&
      !item.embeds.length &&
      !item.cards.length &&
      row.role !== 'user'
    )
      continue;
    items.push(item);
  }
  return foldWorkingFiles(items);
}

/**
 * The check of a finished job still at work, when it is the newest thing in
 * the chat: the turn's live line stands for it. One that made something to
 * show stays in its place.
 */
export function liveCheck(
  items: readonly TranscriptItem[],
): TranscriptItem | undefined {
  const last = items.at(-1);
  return last?.firstAnswer &&
    !last.media.length &&
    !last.cards.length &&
    !last.agents.length &&
    !last.embeds.length &&
    !last.working
    ? last
    : undefined;
}

const PARTS = [
  'traces',
  'embeds',
  'media',
  'cards',
  'working',
  'agents',
] as const;

function sameItem(a: TranscriptItem, b: TranscriptItem) {
  return (
    (a.row === b.row ||
      (a.row.blocks === b.row.blocks &&
        JSON.stringify({ ...a.row, blocks: null }) ===
          JSON.stringify({ ...b.row, blocks: null }))) &&
    PARTS.every(
      (part) =>
        a[part] === b[part] ||
        JSON.stringify(a[part]) === JSON.stringify(b[part]),
    )
  );
}

/**
 * Items that read the same as before keep their identity, so a token
 * streaming into the newest step renders that step alone, never every
 * earlier step's media again.
 */
export function keepUnchanged(
  previous: readonly TranscriptItem[],
  next: TranscriptItem[],
): TranscriptItem[] {
  const known = new Map(previous.map((item) => [item.row.id, item]));
  return next.map((item) => {
    const before = known.get(item.row.id);
    return before && sameItem(before, item) ? before : item;
  });
}

/**
 * A card shown once in the chat, in the reply that last made or changed what
 * it shows: a video project's draft, a sandbox (§5); "" for any other.
 */
function onceKey(card: TranscriptCard) {
  return card.kind === 'video_project'
    ? `video_project:${card.projectId}`
    : card.kind === 'row_bot_sandbox'
      ? `row_bot_sandbox:${card.sandboxId}`
      : '';
}

/**
 * Finals first, across the whole transcript: working files fold under the
 * steps of the reply that made them; a video project's draft (and a sandbox)
 * shows once, in the reply that last made or changed it, and in a reply that
 * presents its final it stays as the way back into the storyboard, without its
 * own player (R13); a final presented again marks the one already shown.
 */
export function foldWorkingFiles(items: TranscriptItem[]): TranscriptItem[] {
  const newest = new Map<string, number>();
  items.forEach((item, index) => {
    for (const card of item.cards)
      if (onceKey(card)) newest.set(onceKey(card), index);
  });
  const presents = items.map(() => false);
  let start = 0;
  for (let index = 0; index <= items.length; index++) {
    if (index < items.length && items[index].row.role !== 'user') continue;
    if (
      items
        .slice(start, index)
        .some((item) => item.media.some((m) => m.presented))
    )
      presents.fill(true, start, index);
    start = index + 1;
  }
  const folded = items.map((item) => ({ ...item, media: [...item.media] }));
  const shown = new Map<string, [number, number]>();
  folded.forEach((item, index) => {
    const media: GeneratedMedia[] = [];
    const working: WorkingFiles = { media: [], cards: [] };
    const made = item.media;
    item.media = media;
    for (const value of made) {
      if (isWorkingMedia(value)) {
        working.media.push(value);
        continue;
      }
      const before = shown.get(value.reference);
      if (before && value.presented) {
        const [at, position] = before;
        folded[at].media[position] = {
          ...folded[at].media[position],
          final: true,
        };
        continue;
      }
      if (!before) shown.set(value.reference, [index, media.length]);
      media.push(value);
    }
    const cards: TranscriptCard[] = [];
    for (const card of item.cards) {
      if (onceKey(card) && newest.get(onceKey(card)) !== index) continue;
      if (isWorkingCard(card)) working.cards.push(card);
      else cards.push(besideFinal(card, presents[index]));
    }
    item.cards = cards;
    if (working.media.length || working.cards.length) item.working = working;
    else delete item.working;
  });
  return folded;
}

/** A video project's card in a reply that presents a final: shown without its player. */
function besideFinal(card: TranscriptCard, presents: boolean): TranscriptCard {
  return presents && card.kind === 'video_project'
    ? { ...card, besideFinal: true }
    : card;
}

/**
 * The turn in flight: its working files fold as the settled ones do, a draft
 * it brings shows once (here, not in the reply that showed it before), and
 * beside a final it presents a draft's card shows without its player.
 */
export function foldLive(
  items: TranscriptItem[],
  cards: TranscriptCard[],
  media: GeneratedMedia[],
): {
  items: TranscriptItem[];
  cards: TranscriptCard[];
  media: GeneratedMedia[];
  working: WorkingFiles;
} {
  const working: WorkingFiles = {
    media: media.filter(isWorkingMedia),
    cards: cards.filter(isWorkingCard),
  };
  const shownMedia = media.filter((value) => !isWorkingMedia(value));
  const presents = shownMedia.some((value) => value.presented);
  const shownCards = cards
    .filter((card) => !isWorkingCard(card))
    .map((card) => besideFinal(card, presents));
  const drafts = new Set(shownCards.map(onceKey).filter(Boolean));
  const moved = (card: TranscriptCard) =>
    !!onceKey(card) && drafts.has(onceKey(card));
  return {
    items: drafts.size
      ? items.map((item) =>
          item.cards.some(moved)
            ? { ...item, cards: item.cards.filter((card) => !moved(card)) }
            : item,
        )
      : items,
    cards: shownCards,
    media: shownMedia,
    working,
  };
}

/** Media announced live that no settled row renders yet. */
export function liveMedia(
  activity: readonly EventRecord[],
  settled: ReadonlySet<string>,
): GeneratedMedia[] {
  const media: GeneratedMedia[] = [];
  for (const record of activity) {
    if (record.event.type !== 'media.available') continue;
    const {
      media_ref: reference,
      prompt: caption,
      role,
      name,
    } = record.event.payload;
    if (settled.has(reference)) continue;
    addMedia(media, {
      reference,
      mime: record.event.payload.mime_type,
      ...(caption ? { caption } : {}),
      ...(role ? { role } : {}),
      // A presented final carries its name in the chat's files.
      ...(name ? { presented: true, label: name } : {}),
      ...mediaSize(record.event.payload),
    });
  }
  return media;
}

/**
 * True while answer text is the newest thing the turn produced: its live row
 * changed after the last tool or reasoning event (B233).
 */
export function answerStreaming(
  rows: readonly TranscriptRow[],
  activity: readonly EventRecord[],
): boolean {
  const last = rows.at(-1);
  if (!last?.id.startsWith('assistant:live:') || !last.render_revision)
    return false;
  if (!hasContent(last)) return false;
  const latest = [...activity]
    .reverse()
    .find(
      (record) =>
        record.event.type === 'tool.activity' ||
        record.event.type === 'generation.activity',
    );
  return (
    !latest ||
    BigInt(last.render_revision) > BigInt(latest.event.projection_revision)
  );
}

/**
 * Each message's key. A saved answer takes the key of the live row it
 * replaced, as the server says (`live_row_id`), so it is not drawn anew as it
 * settles: what it shows (a playing video, a selection) stays. Its own ID
 * when that key is taken.
 *
 * A message keeps the key it had (`previous`, by row ID) while no other
 * message holds it: a key that changed would draw it anew. A saved answer
 * shown beside its live row for a moment keeps its own ID once the live row
 * goes, or its visual would load a second time.
 */
export function messageKeys(
  items: readonly TranscriptItem[],
  previous: ReadonlyMap<string, string> = new Map(),
): string[] {
  const ids = new Set(items.map((item) => item.row.id));
  const used = new Set<string>();
  const kept = items.map(({ row }) => {
    const key = previous.get(row.id);
    if (!key || used.has(key) || (key !== row.id && ids.has(key)))
      return undefined;
    used.add(key);
    return key;
  });
  return items.map(({ row }, index) => {
    const had = kept[index];
    if (had) return had;
    const key =
      row.live_row_id && !ids.has(row.live_row_id) && !used.has(row.live_row_id)
        ? row.live_row_id
        : !used.has(row.id)
          ? row.id
          : `${row.id}:${index}`;
    used.add(key);
    return key;
  });
}
