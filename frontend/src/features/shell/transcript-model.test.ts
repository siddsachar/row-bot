import { describe, expect, it } from 'vitest';
import type {
  EventRecord,
  TranscriptRow,
  TranscriptTraceGroup,
} from '../../api/types';
import {
  buildTranscript,
  carriedOnAfterSetup,
  foldLive,
  keepUnchanged,
  liveCheck,
  liveMedia,
  liveTurn,
  messageKeys,
  tracedMedia,
  turnBegins,
  withoutSavedAbove,
  type TranscriptItem,
} from './transcript-model';
import { defaultDownloadName } from './MediaPreview';
import { cardKey } from './TranscriptCards';

/*
 * A turn of several model steps, each with a line of narration and a tool
 * step, some making videos (5.3.3): it reads in the order it happened, live
 * and after a reload.
 */

let revision = 0;
function record(type: string, payload: object): EventRecord {
  revision += 1;
  return {
    cursor: String(revision),
    event: {
      type,
      event_id: `event-${revision}`,
      projection_revision: String(revision),
      payload,
    },
  } as unknown as EventRecord;
}

const PASS = 'pass-1';
const user: TranscriptRow = {
  id: 'user:submission:u1',
  role: 'user',
  blocks: [{ type: 'text', text: 'Make the sign-up videos.' }],
};

/** What the live turn sends: a step's words, its tool step, what it made. */
class LiveRun {
  rows: TranscriptRow[] = [user];
  activity: EventRecord[] = [];

  say(segment: string, text: string) {
    revision += 1;
    const id = `assistant:live:${PASS}:${segment}`;
    const row: TranscriptRow = {
      id,
      role: 'assistant',
      blocks: [{ type: 'text', text }],
      render_revision: String(revision),
    };
    const index = this.rows.findIndex((value) => value.id === id);
    this.rows =
      index < 0
        ? [...this.rows, row]
        : this.rows.map((value, at) => (at === index ? row : value));
  }

  call(segment: string, call: string, tool: string, prompt = '') {
    this.activity.push(
      record('tool.activity', {
        state: 'tool_call',
        tool_call_id: call,
        tool_name: tool,
        pass_id: PASS,
        segment_id: segment,
        group_id: `${segment}:generic:${tool}`,
        status: 'pending',
        safe_input: prompt ? JSON.stringify({ prompt }) : '',
      }),
    );
  }

  done(
    segment: string,
    call: string,
    tool: string,
    {
      media = [] as string[],
      specialization,
    }: { media?: string[]; specialization?: object } = {},
  ) {
    this.activity.push(
      record('tool.activity', {
        state: 'tool_done',
        tool_call_id: call,
        tool_name: tool,
        pass_id: PASS,
        segment_id: segment,
        group_id: `${segment}:generic:${tool}`,
        status: 'succeeded',
        safe_summary: 'Done.',
        ...(specialization ? { specialization } : {}),
      }),
    );
    for (const reference of media)
      this.activity.push(
        record('media.available', {
          media_ref: reference,
          mime_type: reference.startsWith('video') ? 'video/mp4' : 'image/png',
          tool_call_id: call,
        }),
      );
  }

  items() {
    return buildTranscript(liveTurn(this.rows, this.activity).rows);
  }
}

/** The turn as a reader sees it: words, tool steps and media, in order. */
function reading(items: TranscriptItem[]) {
  return items.flatMap((item) => [
    ...item.row.blocks.flatMap((block) =>
      'text' in block && block.text ? [`text: ${block.text}`] : [],
    ),
    ...item.traces.flatMap((group) =>
      group.items.map((step) => `step: ${step.canonical_name}`),
    ),
    ...item.media.map((media) => `media: ${media.reference}`),
    ...item.cards.map((card) => `card: ${cardKey(card)}`),
    ...(item.working?.media ?? []).map(
      (media) => `working: ${media.reference}`,
    ),
    ...(item.working?.cards ?? []).map((card) => `working: ${cardKey(card)}`),
  ]);
}

function threeSteps() {
  const run = new LiveRun();
  run.say('s1', 'First, a video of the sign-up flow.');
  run.call('s1', 'c1', 'generate_video', 'The sign-up flow');
  run.done('s1', 'c1', 'generate_video', { media: ['video-a'] });
  run.say('s2', 'Now a still of the finished form.');
  run.call('s2', 'c2', 'generate_image');
  run.done('s2', 'c2', 'generate_image', { media: ['image-b'] });
  // A step that says nothing first.
  run.call('s3', 'c3', 'generate_video');
  run.done('s3', 'c3', 'generate_video', { media: ['video-c'] });
  run.say('s4', 'Next, a shorter cut with captions.');
  run.call('s4', 'c4', 'generate_video');
  return run;
}

describe('a turn of several steps', () => {
  it('reads live in the order it happened, the newest step at the end', () => {
    const run = threeSteps();
    const live = liveTurn(run.rows, run.activity);
    expect(reading(buildTranscript(live.rows))).toEqual([
      'text: Make the sign-up videos.',
      'text: First, a video of the sign-up flow.',
      'step: generate_video',
      'media: video-a',
      'text: Now a still of the finished form.',
      'step: generate_image',
      'media: image-b',
      'step: generate_video',
      'media: video-c',
      'text: Next, a shorter cut with captions.',
    ]);
    // The step in progress stays on the live line, after the newest words.
    expect(live.running.map((group) => group.items[0].call_id)).toEqual(['c4']);
    expect(live.all).toHaveLength(4);
  });

  it('shows a message Row-Bot has just read where it read it, what follows below', () => {
    const run = new LiveRun();
    run.say('s1', 'First, a video of the sign-up flow.');
    run.call('s1', 'c1', 'generate_video');
    run.done('s1', 'c1', 'generate_video');
    revision += 1;
    const sent: TranscriptRow = {
      id: 'user:submission:u2',
      role: 'user',
      blocks: [{ type: 'text', text: 'Make it blue.' }],
      mid_turn: true,
      render_revision: String(revision),
    };
    run.rows = [...run.rows, sent];
    const before = [
      'text: Make the sign-up videos.',
      'text: First, a video of the sign-up flow.',
      'step: generate_video',
      'text: Make it blue.',
    ];
    expect(reading(run.items())).toEqual(before);
    run.say('s2', 'Blue it is.');
    run.call('s2', 'c2', 'generate_image');
    run.done('s2', 'c2', 'generate_image');
    const after = [...before, 'text: Blue it is.', 'step: generate_image'];
    expect(reading(run.items())).toEqual(after);
    // It began no turn: a step still running before or after it is this turn's.
    expect(turnBegins(run.rows)).toBe(0);
  });

  it('shows each picture or video once, live and once the steps settle (B22)', () => {
    const run = threeSteps();
    const items = run.items();
    const placed = items.flatMap((item) =>
      item.media.map((media) => media.reference),
    );
    const pending = liveMedia(run.activity, new Set(placed)).map(
      (media) => media.reference,
    );
    expect([...placed, ...pending].sort()).toEqual([
      'image-b',
      'video-a',
      'video-c',
    ]);
    // Media a step made with no step to sit under stays on the live line.
    run.activity.push(
      record('media.available', {
        media_ref: 'loose',
        mime_type: 'image/png',
        width: 1024,
        height: 768,
      }),
    );
    // With its size, so its place is kept while it loads.
    expect(
      liveMedia(
        run.activity,
        new Set(
          run.items().flatMap((item) => item.media.map((m) => m.reference)),
        ),
      ),
    ).toEqual([
      { reference: 'loose', mime: 'image/png', width: 1024, height: 768 },
    ]);
  });

  it('names a picture from the prompt it was made from, live and after a reload (T9)', () => {
    const run = threeSteps();
    run.activity.push(
      record('media.available', {
        media_ref: 'named',
        mime_type: 'image/png',
        prompt: 'A lighthouse at dawn',
      }),
    );
    const live = liveMedia(run.activity, new Set()).find(
      (media) => media.reference === 'named',
    );
    expect(live?.caption).toBe('A lighthouse at dawn');
    expect(defaultDownloadName('image/png', live?.caption)).toBe(
      'a-lighthouse-at-dawn.png',
    );
    // The image tool's arguments aren't kept, so the prompt comes with the picture.
    const settled = tracedMedia([
      {
        items: [
          {
            canonical_name: 'generate_image',
            safe_input: '{}',
            specialization: {
              media: [
                {
                  media_ref: 'named',
                  mime_type: 'image/png',
                  prompt: 'A lighthouse at dawn',
                  width: 1024,
                  height: 768,
                },
              ],
            },
          },
        ],
      } as unknown as TranscriptTraceGroup,
    ]);
    expect(settled[0]).toMatchObject({
      caption: 'A lighthouse at dawn',
      width: 1024,
      height: 768,
    });
  });

  it('reads the same after a reload as it did live', () => {
    const run = threeSteps();
    run.done('s4', 'c4', 'generate_video', { media: ['video-d'] });
    run.say('s5', 'Here they are.');
    const live = reading(run.items());
    const media = (reference: string) => ({
      kind: 'media' as const,
      media_kind: 'attachment',
      media: [
        {
          media_ref: reference,
          mime_type: reference.startsWith('video') ? 'video/mp4' : 'image/png',
        },
      ],
    });
    const step = (
      id: string,
      text: string,
      tool: string,
      reference: string,
    ): TranscriptRow => ({
      id: `assistant:checkpoint:${id}`,
      message_id: id,
      role: 'assistant',
      blocks: text ? [{ id: `${id}-text`, type: 'markdown', text }] : [],
      traces: [savedTrace(`call-${id}`, tool, media(reference))],
    });
    const saved = buildTranscript([
      user,
      step(
        'a1',
        'First, a video of the sign-up flow.',
        'generate_video',
        'video-a',
      ),
      step(
        'a2',
        'Now a still of the finished form.',
        'generate_image',
        'image-b',
      ),
      step('a3', '', 'generate_video', 'video-c'),
      step(
        'a4',
        'Next, a shorter cut with captions.',
        'generate_video',
        'video-d',
      ),
      {
        id: 'assistant:checkpoint:a5',
        role: 'assistant',
        blocks: [{ id: 'a5-text', type: 'markdown', text: 'Here they are.' }],
      },
    ]);
    expect(reading(saved)).toEqual(live);
  });

  it('folds each edit into its own step as a working file (finals first)', () => {
    const run = new LiveRun();
    const edit = (id: string) => ({ kind: 'video_edit', edit_id: id });
    run.say('s1', 'Recording the page.');
    run.call('s1', 'c1', 'edit_video');
    run.done('s1', 'c1', 'edit_video', { specialization: edit('e1') });
    run.say('s2', 'Trimming it.');
    run.call('s2', 'c2', 'edit_video');
    run.done('s2', 'c2', 'edit_video', { specialization: edit('e2') });
    expect(reading(run.items())).toEqual([
      'text: Make the sign-up videos.',
      'text: Recording the page.',
      'step: edit_video',
      'working: video_edit:e1',
      'text: Trimming it.',
      'step: edit_video',
      'working: video_edit:e2',
    ]);
  });

  it('shows a video under its step when the step was saved before the video came', () => {
    // The chat re-read the turn mid-step: its step is saved, its video only live.
    const run = threeSteps();
    run.rows = [
      user,
      {
        id: 'assistant:checkpoint:a1',
        message_id: 'a1',
        role: 'assistant',
        blocks: [
          {
            id: 'a1-text',
            type: 'markdown',
            text: 'First, a video of the sign-up flow.',
          },
        ],
        traces: [savedTrace('c1', 'generate_video', undefined)],
      },
      ...run.rows.filter((row) => !row.id.endsWith(':s1') && row !== user),
    ];
    const items = run.items();
    expect(reading(items).slice(0, 4)).toEqual([
      'text: Make the sign-up videos.',
      'text: First, a video of the sign-up flow.',
      'step: generate_video',
      'media: video-a',
    ]);
    const shown = new Set(
      items.flatMap((item) => item.media.map((media) => media.reference)),
    );
    expect(liveMedia(run.activity, shown)).toEqual([]);
  });

  it('keeps a step saved before it finished on the live line while it runs (I31)', () => {
    // The chat re-read the turn while its newest step ran: that step is saved, still pending.
    const run = threeSteps();
    const running = savedTrace('c4', 'generate_video', undefined);
    running.status = 'pending';
    running.counts = { pending: 1 };
    running.items[0].status = 'pending';
    run.rows = [
      ...run.rows.filter((row) => !row.id.endsWith(':s4')),
      {
        id: 'assistant:checkpoint:a4',
        message_id: 'a4',
        role: 'assistant',
        blocks: [
          {
            id: 'a4-text',
            type: 'markdown',
            text: 'Next, a shorter cut with captions.',
          },
        ],
        traces: [running],
      },
    ];
    const live = liveTurn(run.rows, run.activity);
    // Under its words it would read as done, and the live line, left empty, said "Thinking…".
    expect(reading(buildTranscript(live.rows)).at(-1)).toBe(
      'text: Next, a shorter cut with captions.',
    );
    expect(live.running.map((group) => group.items[0].call_id)).toEqual(['c4']);
  });

  it('keeps a saved running step on the live line when its live event is gone (R15)', () => {
    // The chat re-read the turn mid-step and its activity no longer holds that step's event.
    const run = threeSteps();
    run.activity.pop();
    const running = savedTrace('c4', 'generate_video', undefined);
    running.status = 'pending';
    running.counts = { pending: 1 };
    running.items[0].status = 'pending';
    run.rows = [
      ...run.rows.filter((row) => !row.id.endsWith(':s4')),
      {
        id: 'assistant:checkpoint:a4',
        message_id: 'a4',
        role: 'assistant',
        blocks: [
          {
            id: 'a4-text',
            type: 'markdown',
            text: 'Next, a shorter cut with captions.',
          },
        ],
        traces: [running],
      },
    ];
    const live = liveTurn(run.rows, run.activity, true);
    // Under its words it read as done, and the live line below said "Thinking…" too.
    expect(reading(buildTranscript(live.rows)).at(-1)).toBe(
      'text: Next, a shorter cut with captions.',
    );
    expect(live.running.map((group) => group.items[0].call_id)).toEqual(['c4']);
    // Once the turn has ended, a step saved as pending stays where it was saved.
    const ended = liveTurn(run.rows, run.activity, false);
    expect(reading(buildTranscript(ended.rows)).at(-1)).toBe(
      'step: generate_video',
    );
    expect(ended.running).toEqual([]);
  });

  it('keeps quiet tool steps at the end on the live line, with the step in progress', () => {
    const run = new LiveRun();
    run.say('s1', 'Filling in the claim.');
    run.call('s1', 'c1', 'generate_video');
    run.done('s1', 'c1', 'generate_video', { media: ['video-a'] });
    run.call('s2', 'c2', 'computer_activity');
    run.done('s2', 'c2', 'computer_activity');
    run.call('s3', 'c3', 'computer_activity');
    run.done('s3', 'c3', 'computer_activity');
    run.call('s4', 'c4', 'computer_activity');
    const live = liveTurn(run.rows, run.activity);
    expect(reading(buildTranscript(live.rows))).toEqual([
      'text: Make the sign-up videos.',
      'text: Filling in the claim.',
      'step: generate_video',
      'media: video-a',
    ]);
    expect(live.running.map((group) => group.items[0].call_id)).toEqual([
      'c2',
      'c3',
      'c4',
    ]);
    // Words that follow put them in their place.
    run.say('s5', 'Now the last page.');
    expect(reading(run.items()).slice(4)).toEqual([
      'step: computer_activity',
      'step: computer_activity',
      'text: Now the last page.',
    ]);
  });

  it('draws no step again that is saved above the rows shown', () => {
    const run = new LiveRun();
    for (const step of ['1', '2', '3', '4']) {
      run.call(`s${step}`, `c${step}`, 'computer_activity');
      run.done(`s${step}`, `c${step}`, 'computer_activity', {
        media: [`image-${step}`],
      });
    }
    run.call('s5', 'c5', 'computer_activity');
    // The newest rows begin at the third step; the fourth is not saved yet, and the fifth still runs.
    const rows: TranscriptRow[] = [
      {
        id: 'assistant:checkpoint:m3',
        role: 'assistant',
        blocks: [],
        traces: [savedTrace('c3', 'computer_activity', undefined)],
      },
    ];
    const live = withoutSavedAbove(rows, run.activity);
    const steps = liveTurn(rows, live).all.map((group) => group.items[0]);
    expect(steps.map((item) => item.call_id)).toEqual(['c4', 'c5']);
    expect(
      liveMedia(live, new Set(['image-3'])).map((media) => media.reference),
    ).toEqual(['image-4']);
    // Nothing saved yet: every step is live.
    expect(withoutSavedAbove([user], run.activity)).toBe(run.activity);
  });

  it('leaves a turn with no finished live step as it is', () => {
    const run = new LiveRun();
    run.say('s1', 'Just an answer.');
    expect(liveTurn(run.rows, run.activity).rows).toBe(run.rows);
    run.call('s1', 'c1', 'web_search');
    expect(liveTurn(run.rows, run.activity).rows).toBe(run.rows);
  });

  it('renders only the step a token streams into again', () => {
    const run = threeSteps();
    const before = run.items();
    run.say('s4', 'Next, a shorter cut with captions, at half speed.');
    const after = keepUnchanged(before, run.items());
    const changed = after.filter((item, index) => item !== before[index]);
    expect(changed.map((item) => item.row.id)).toEqual([
      `assistant:live:${PASS}:s4`,
    ]);
  });
});

function savedTrace(
  call: string,
  tool: string,
  specialization: TranscriptTraceGroup['items'][number]['specialization'],
): TranscriptTraceGroup {
  return {
    group_id: call,
    name: tool,
    kind: 'generic',
    group_order: 0,
    status: 'succeeded',
    counts: { succeeded: 1 },
    items: [
      {
        item_id: call,
        group_id: call,
        call_id: call,
        call_order: 0,
        group_order: 0,
        canonical_name: tool,
        group_name: tool,
        group_kind: 'generic',
        status: 'succeeded',
        safe_summary: '',
        summary_truncated: false,
        specialization,
      },
    ],
  };
}

describe('finals first', () => {
  const media = (
    reference: string,
    extra: Record<string, string> = {},
  ): TranscriptTraceGroup['items'][number]['specialization'] => ({
    kind: 'media',
    media_kind: 'attachment',
    media: [
      {
        media_ref: reference,
        mime_type: reference.startsWith('video') ? 'video/mp4' : 'image/png',
        ...extra,
      },
    ],
  });
  const reply = (
    id: string,
    traces: TranscriptTraceGroup[],
    text = '',
  ): TranscriptRow => ({
    id: `assistant:checkpoint:${id}`,
    message_id: id,
    role: 'assistant',
    blocks: text ? [{ id: `${id}-text`, type: 'markdown', text }] : [],
    traces,
  });
  const person = (id: string, text: string): TranscriptRow => ({
    id: `user:${id}`,
    role: 'user',
    blocks: [{ type: 'text', text }],
  });
  const card = (kind: string, field: string, id: string) =>
    ({
      kind,
      [field]: id,
    }) as unknown as TranscriptTraceGroup['items'][number]['specialization'];

  it('shows finals and AI media inline and folds working files in every turn', () => {
    const items = buildTranscript([
      person('1', 'Make a birthday montage.'),
      reply(
        'a1',
        [
          savedTrace(
            'c1',
            'generate_video',
            media('video-ai', { role: 'final' }),
          ),
          savedTrace(
            'c2',
            'Browser Record',
            card('recording', 'recording_id', 'rec-00000001'),
          ),
          savedTrace(
            'c3',
            'edit_video',
            card('video_edit', 'edit_id', 'edit-0000000a'),
          ),
          savedTrace(
            'c4',
            'analyze_image',
            media('image-sheet', { role: 'working' }),
          ),
        ],
        'Working on it.',
      ),
      person('2', 'Keep going.'),
      reply(
        'a2',
        [
          savedTrace(
            'c5',
            'Browser Screenshot',
            media('image-shot', { role: 'working' }),
          ),
          // A contact sheet from before roles is a working file too.
          savedTrace('c6', 'analyze_image', media('image-old-sheet')),
          savedTrace(
            'c7',
            'present',
            media('video-final', {
              role: 'final',
              name: 'Birthday montage.mp4',
              prompt: 'For Sam',
            }),
          ),
        ],
        'Here it is.',
      ),
    ]);
    expect(reading(items)).toEqual([
      'text: Make a birthday montage.',
      'text: Working on it.',
      'step: generate_video',
      'step: Browser Record',
      'step: edit_video',
      'step: analyze_image',
      'media: video-ai',
      'working: image-sheet',
      'working: recording:rec-00000001',
      'working: video_edit:edit-0000000a',
      'text: Keep going.',
      'text: Here it is.',
      'step: Browser Screenshot',
      'step: analyze_image',
      'step: present',
      'media: video-final',
      'working: image-shot',
      'working: image-old-sheet',
    ]);
    const [final] = items[3].media;
    expect(final).toMatchObject({
      presented: true,
      label: 'Birthday montage.mp4',
      caption: 'For Sam',
    });
  });

  it('never shows a final twice: presenting a shown video marks it final', () => {
    const items = buildTranscript([
      person('1', 'A clip of waves.'),
      reply(
        'a1',
        [
          savedTrace(
            'c1',
            'generate_video',
            media('video-ai', { role: 'final' }),
          ),
        ],
        'Made.',
      ),
      person('2', 'That one is perfect.'),
      reply(
        'a2',
        [
          savedTrace(
            'c2',
            'present',
            media('video-ai', { role: 'final', name: 'waves.mp4' }),
          ),
        ],
        'Final.',
      ),
    ]);
    expect(items[1].media).toEqual([
      expect.objectContaining({ reference: 'video-ai', final: true }),
    ]);
    expect(items[3].media).toEqual([]);
  });

  it('shows a draft once per output, where it last changed, and beside its presented final without a player (R13)', () => {
    const project = card('video_project', 'project_id', 'vid-00000001');
    const items = buildTranscript([
      person('1', 'Make a tutorial.'),
      reply(
        'a1',
        [savedTrace('c1', 'video', project)],
        'Version 1 to look at.',
      ),
      person('2', 'Shorter intro.'),
      reply('a2', [savedTrace('c2', 'video', project)], 'Version 2.'),
      person('3', 'Good, that is it.'),
      reply(
        'a3',
        [
          savedTrace('c3', 'video', project),
          savedTrace(
            'c4',
            'present',
            media('video-v3', { role: 'final', name: 'Tutorial.mp4' }),
          ),
        ],
        'Here is the final.',
      ),
    ]);
    expect(items.map((item) => item.cards.map(cardKey))).toEqual([
      [],
      [],
      [],
      [],
      [],
      ['video_project:vid-00000001'],
    ]);
    // The way back into the storyboard after a reload: the final is the player.
    expect(items[5].cards).toEqual([
      { kind: 'video_project', projectId: 'vid-00000001', besideFinal: true },
    ]);
    expect(items[5].working).toBeUndefined();
    const asked = buildTranscript([
      person('1', 'Make a tutorial.'),
      reply('a1', [savedTrace('c1', 'video', project)], 'Version 1.'),
      person('2', 'Shorter intro.'),
      reply(
        'a2',
        [savedTrace('c2', 'video', project)],
        'Version 2 to look at.',
      ),
    ]);
    expect(asked.map((item) => item.cards.map(cardKey))).toEqual([
      [],
      [],
      [],
      ['video_project:vid-00000001'],
    ]);
    expect(asked[3].cards[0]).not.toHaveProperty('besideFinal');
  });

  it('shows a sandbox once, as it was last made or changed (§5)', () => {
    const sandbox = card('row_bot_sandbox', 'sandbox_id', 'box-0000000a');
    const items = buildTranscript([
      person('1', 'Try my workflow somewhere safe.'),
      reply('a1', [savedTrace('c1', 'sandbox', sandbox)], 'Made it.'),
      person('2', 'Stop it for now.'),
      reply('a2', [savedTrace('c2', 'sandbox', sandbox)], 'Stopped.'),
    ]);
    expect(items.map((item) => item.cards.map(cardKey))).toEqual([
      [],
      [],
      [],
      ['row_bot_sandbox:box-0000000a'],
    ]);
  });

  it('folds the turn in flight the same way, live', () => {
    const items = buildTranscript([
      person('1', 'Make a tutorial.'),
      reply(
        'a1',
        [
          savedTrace(
            'c1',
            'video',
            card('video_project', 'project_id', 'vid-00000001'),
          ),
        ],
        'Version 1.',
      ),
    ]);
    const activity = [
      record('media.available', {
        media_ref: 'image-shot',
        mime_type: 'image/png',
        role: 'working',
      }),
      record('media.available', {
        media_ref: 'video-ai',
        mime_type: 'video/mp4',
        role: 'final',
      }),
    ];
    const live = foldLive(
      items,
      [
        { kind: 'recording', recordingId: 'rec-00000002' },
        { kind: 'video_project', projectId: 'vid-00000001' },
      ],
      liveMedia(activity, new Set()),
    );
    expect(live.media.map((value) => value.reference)).toEqual(['video-ai']);
    expect(live.working.media.map((value) => value.reference)).toEqual([
      'image-shot',
    ]);
    expect(live.working.cards).toEqual([
      { kind: 'recording', recordingId: 'rec-00000002' },
    ]);
    // The draft moves to the turn in flight: one card per output.
    expect(live.cards).toEqual([
      { kind: 'video_project', projectId: 'vid-00000001' },
    ]);
    expect(live.items[1].cards).toEqual([]);
    // Beside a final the turn presents, the draft's card stays without a player.
    const presented = foldLive(
      items,
      [{ kind: 'video_project', projectId: 'vid-00000001' }],
      liveMedia(
        [
          record('media.available', {
            media_ref: 'video-v2',
            mime_type: 'video/mp4',
            role: 'final',
            name: 'Tutorial.mp4',
          }),
        ],
        new Set(),
      ),
    );
    expect(presented.cards).toEqual([
      { kind: 'video_project', projectId: 'vid-00000001', besideFinal: true },
    ]);
    expect(presented.working.cards).toEqual([]);
    expect(presented.media[0]).toMatchObject({
      presented: true,
      label: 'Tutorial.mp4',
    });
  });
});

describe('a tool result whose step is in an older part of a long chat (V6)', () => {
  const orphan = (blocks: TranscriptRow['blocks']): TranscriptRow => ({
    id: 'tool:checkpoint:t1',
    role: 'tool',
    tool_call_id: 'call-older',
    blocks,
  });
  const reply: TranscriptRow = {
    id: 'assistant:checkpoint:a2',
    role: 'assistant',
    blocks: [{ type: 'text', text: 'Here is the summary.' }],
  };

  it('never shows its raw text as a message of its own', () => {
    const items = buildTranscript([
      orphan([{ type: 'text', text: '{"status": "ok", "rows": 42}' }]),
      reply,
    ]);
    expect(items.map((item) => item.row.id)).toEqual([reply.id]);
  });

  it('still shows a chart it made', () => {
    const items = buildTranscript([
      orphan([
        {
          type: 'chart',
          figure_json: '{"data":[],"layout":{}}',
          text: 'Revenue',
        },
      ] as TranscriptRow['blocks']),
      reply,
    ]);
    expect(items.map((item) => item.row.id)).toEqual([
      'tool:checkpoint:t1',
      reply.id,
    ]);
  });
});

it('knows when Row-Bot carried a chat on after its computer use setup card', () => {
  const item = (row: Partial<TranscriptRow>, card = false) =>
    ({
      row: { ...user, ...row },
      cards: card ? [{ kind: 'computer_use', callId: 'call-1' }] : [],
    }) as unknown as TranscriptItem;
  const asked = item({ id: 'u1' });
  const card = item({ id: 'a1', role: 'assistant' }, true);
  const carried = item({ id: 'u2', note: 'continuation' });
  expect(carriedOnAfterSetup([asked, card])).toBe(false);
  expect(carriedOnAfterSetup([asked, card, item({ id: 'u2' })])).toBe(false);
  expect(carriedOnAfterSetup([asked, card, carried])).toBe(true);
  // A note with no card, or from before the card: nothing was carried on from setup.
  expect(carriedOnAfterSetup([asked, carried])).toBe(false);
  expect(carriedOnAfterSetup([carried, card])).toBe(false);
});

describe('a saved answer keeps the key of the live row it replaced', () => {
  const item = (row: Partial<TranscriptRow> & { id: string }) =>
    ({
      row: { role: 'assistant', blocks: [], tool_call_ids: [], ...row },
    }) as unknown as TranscriptItem;
  const LIVE = 'assistant:live:pass:one';

  it('takes the live row’s key once it has settled', () => {
    expect(
      messageKeys([
        item({ id: 'user:submission:asked', role: 'user' }),
        item({ id: 'assistant:checkpoint:a', live_row_id: LIVE }),
      ]),
    ).toEqual(['user:submission:asked', LIVE]);
  });

  it('keeps its own id when it replaced no live row (read in afresh, or from an older server)', () => {
    expect(
      messageKeys([
        item({ id: 'assistant:checkpoint:a' }),
        item({ id: 'assistant:checkpoint:b', live_row_id: null }),
      ]),
    ).toEqual(['assistant:checkpoint:a', 'assistant:checkpoint:b']);
  });

  it('keeps its own id while the live row is still shown', () => {
    expect(
      messageKeys([
        item({ id: 'assistant:checkpoint:a', live_row_id: LIVE }),
        item({ id: LIVE }),
      ]),
    ).toEqual(['assistant:checkpoint:a', LIVE]);
  });

  it('keeps the key it had: a saved answer shown beside its live row keeps its own id once the live row goes', () => {
    const saved = item({ id: 'assistant:checkpoint:a', live_row_id: LIVE });
    const beside = messageKeys([saved, item({ id: LIVE })]);
    expect(beside).toEqual(['assistant:checkpoint:a', LIVE]);
    const had = new Map([
      ['assistant:checkpoint:a', beside[0]],
      [LIVE, beside[1]],
    ]);
    expect(messageKeys([saved], had)).toEqual(['assistant:checkpoint:a']);
  });

  it('keeps the live row’s key once a saved answer took it in its place', () => {
    const saved = item({ id: 'assistant:checkpoint:a', live_row_id: LIVE });
    const took = messageKeys([saved]);
    expect(took).toEqual([LIVE]);
    expect(
      messageKeys([saved], new Map([['assistant:checkpoint:a', took[0]]])),
    ).toEqual([LIVE]);
  });

  it('gives a kept key back when its own row is shown again', () => {
    // The live row back in the list: the saved answer yields its key.
    const saved = item({ id: 'assistant:checkpoint:a', live_row_id: LIVE });
    expect(
      messageKeys(
        [saved, item({ id: LIVE })],
        new Map([['assistant:checkpoint:a', LIVE]]),
      ),
    ).toEqual(['assistant:checkpoint:a', LIVE]);
  });

  it('gives a live row’s key to one saved answer only', () => {
    // Two saved rows naming one live row: the first has it, the second its own id.
    expect(
      messageKeys([
        item({ id: 'assistant:checkpoint:a', live_row_id: LIVE }),
        item({ id: 'assistant:checkpoint:b', live_row_id: LIVE }),
      ]),
    ).toEqual([LIVE, 'assistant:checkpoint:b']);
  });

  it('keys two live rows saved as two answers apart', () => {
    expect(
      messageKeys([
        item({ id: 'assistant:checkpoint:a', live_row_id: LIVE }),
        item({
          id: 'assistant:checkpoint:b',
          live_row_id: 'assistant:live:pass:two',
        }),
        item({ id: 'assistant:live:pass:three' }),
      ]),
    ).toEqual([LIVE, 'assistant:live:pass:two', 'assistant:live:pass:three']);
  });
});

describe('a finished job being checked', () => {
  const words = (id: string, text: string): TranscriptRow => ({
    id: `assistant:checkpoint:${id}`,
    message_id: id,
    role: 'assistant',
    blocks: text ? [{ type: 'text', text }] : [],
  });
  const work = {
    ...words('work', ''),
    traces: [savedTrace('call-1', 'read_file', null)],
  };
  const closing = { ...words('closing', ''), first_answer: 'It is ready.' };
  const step = {
    ...words('step', ''),
    traces: [savedTrace('call-2', 'read_file', null)],
  };

  it('keeps the check apart from the work, with the first answer and its own steps', () => {
    const items = buildTranscript([user, work, closing, step]);

    expect(items.map((item) => item.firstAnswer)).toEqual([
      undefined,
      undefined,
      'It is ready.',
    ]);
    expect(items[1].traces).toHaveLength(1);
    expect(items[2].traces).toHaveLength(1);
    // The live line stands for it while it is the newest thing in the chat.
    expect(liveCheck(items)).toBe(items[2]);
  });

  it('leaves its place in the chat once the answer is written', () => {
    const items = buildTranscript([
      user,
      work,
      closing,
      step,
      words('answer', 'It is ready, with one correction.'),
    ]);

    expect(items).toHaveLength(4);
    expect(items[2].firstAnswer).toBe('It is ready.');
    expect(liveCheck(items)).toBeUndefined();
  });
});
