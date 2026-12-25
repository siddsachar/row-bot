import type { PresenceEvent } from '../../../api/types';
import type { Box } from './scene';

/**
 * A fake presence driver (WP0): the plan's storyboards as timed events in a
 * display's screen units, for tests, the browser specs and the review
 * screens. Nothing here reaches the server.
 */
type Draft = Omit<PresenceEvent, 'seq' | 'schema_version'>;
export type Beat = { at: number; event: PresenceEvent };

export const STORYBOARDS = [
  'sheet',
  'paused',
  'approval',
  'approval-long',
  'approval-too-long',
  'teach',
  'lapsed',
  'cards',
] as const;
export type StoryboardName = (typeof STORYBOARDS)[number];

const LETTER =
  "Hi Leah, thanks for the update. I'm free on Friday from two, so let's go through the garden plan then. I'll bring the list of plants and what the volunteers asked for.";
/** What a storyboard's approval says beside its question (the plain one says no more). */
export const ASKED: Record<string, string | undefined> = {
  'approval-long': `Row-Bot will click "Send" in Outlook ("Re: Friday"). To: leah.ortiz@example.com; sam@example.com. Subject: "Re: Friday". It says: "${LETTER}" It can't be unsent.`,
  'approval-too-long': `Row-Bot will click "Send" in Outlook ("Re: Friday"). To: leah.ortiz@example.com. It says: "${`${LETTER} `.repeat(9)}"`,
};

const state = (
  value: NonNullable<PresenceEvent['state']>,
  label: string,
  window: Box,
  app: string,
  extra: Partial<Draft> = {},
): Draft => ({
  kind: 'state',
  state: value,
  conversation_id: 'demo-conversation',
  label,
  app,
  rect: window,
  ...extra,
});

/**
 * The storyboards' places, in pixels of a 1440×900 display: the browser
 * suite draws stand-in apps (a budget sheet, Outlook, a settings page) with
 * their controls at exactly these places, and every display size scales them.
 */
export const DESIGN = { width: 1440, height: 900 } as const;
export const PLACES = {
  window: [115, 108, 893, 666],
  /** Budget.xlsx: cell D14 (the total) and row 13 (December). */
  d14: [489, 512, 110, 24],
  row13: [159, 488, 440, 24],
  /** Outlook: Send in the reply, and three unread messages in the list. */
  send: [611, 192, 76, 32],
  unread: [
    [275, 180, 320, 64],
    [275, 244, 320, 64],
    [275, 372, 320, 64],
  ],
  /** A settings page: Appearance in its sidebar, the Dark theme card. */
  appearance: [139, 288, 184, 32],
  dark: [539, 296, 160, 110],
  arrow: [
    [724, 520],
    [632, 414],
  ],
} as const;

const range = (count: number) => Array.from({ length: count }, (_, i) => i);
const cell = (col: number, row: number) => [
  159 + col * 110,
  200 + (row - 1) * 24,
  110,
  24,
];
/**
 * Where each stand-in app shows something, as Cua's control boxes give it
 * (boxes only): the stage keeps its notes off them while there is room.
 */
export const BUSY = {
  sheet: [
    [115, 144, 893, 32],
    ...range(8).map((col) => [159 + col * 110, 176, 110, 24]),
    ...range(24).map((row) => [115, 200 + row * 24, 44, 24]),
    ...range(14).flatMap((row) => range(4).map((col) => cell(col, row + 1))),
    cell(4, 1),
    cell(4, 13),
  ],
  outlook: [
    [115, 144, 893, 36],
    ...range(7).map((i) => [115, 186 + i * 34, 160, 34]),
    ...range(9).map((i) => [275, 180 + i * 64, 320, 64]),
    [615, 196, 370, 28],
    [615, 226, 220, 20],
    [615, 260, 370, 120],
  ],
  reply: [
    [115, 144, 893, 36],
    ...range(7).map((i) => [115, 186 + i * 34, 160, 34]),
    ...range(9).map((i) => [275, 180 + i * 64, 320, 64]),
    [611, 192, 76, 32],
    [697, 192, 76, 32],
    [611, 240, 381, 30],
    [611, 270, 381, 30],
    [611, 314, 381, 100],
    [611, 432, 381, 80],
  ],
  settings: [
    [127, 112, 140, 28],
    [127, 146, 860, 28],
    [151, 188, 80, 16],
    ...range(7).map((i) => [139, 216 + i * 36, 184, 32]),
    [363, 200, 160, 32],
    [363, 236, 240, 20],
    [363, 270, 50, 20],
    ...[363, 539, 715].map((x) => [x, 296, 160, 110]),
    [363, 440, 70, 20],
    [363, 466, 220, 34],
    [363, 530, 60, 20],
    [363, 556, 170, 20],
  ],
} as const;

function drafts(name: StoryboardName, d: Box): Array<[number, Draft]> {
  const sx = d[2] / DESIGN.width;
  const sy = d[3] / DESIGN.height;
  const x = (px: number) => Math.round(d[0] + px * sx);
  const y = (py: number) => Math.round(d[1] + py * sy);
  const rect = (b: readonly number[]): Box => [
    x(b[0]),
    y(b[1]),
    Math.round(b[2] * sx),
    Math.round(b[3] * sy),
  ];
  const mid = (b: readonly number[]) => ({
    x: x(b[0] + b[2] / 2),
    y: y(b[1] + b[3] / 2),
  });
  const window = rect(PLACES.window);
  const busy = (app: keyof typeof BUSY) => ({ busy: BUSY[app].map(rect) });
  const cell = rect(PLACES.d14);
  const sheet = 'Budget.xlsx – Excel';
  const clicking = (target: readonly number[], words: string): Draft => ({
    kind: 'point',
    ...mid(target),
    why: words,
    rect: rect(target),
  });
  const clicked = (target: readonly number[], words: string): Draft => ({
    ...clicking(target, words),
    done: true,
  });
  switch (name) {
    case 'sheet':
      return [
        [
          0,
          state(
            'acting',
            'Fix the totals in Budget.xlsx',
            window,
            sheet,
            busy('sheet'),
          ),
        ],
        [400, clicking(PLACES.d14, 'Clicking "D14"')],
        [760, clicked(PLACES.d14, 'Clicked "D14"')],
        [
          1000,
          {
            kind: 'type',
            text: '=SUM(D2:D13)',
            ...mid(PLACES.d14),
            rect: cell,
          },
        ],
        [
          1900,
          {
            kind: 'caption',
            text: 'Row 13 (December) was left out',
            rect: rect(PLACES.row13),
          },
        ],
        [3400, state('done', '', window, sheet)],
      ];
    case 'paused':
      return [
        [
          0,
          state(
            'acting',
            'Fix the totals in Budget.xlsx',
            window,
            sheet,
            busy('sheet'),
          ),
        ],
        [300, clicking(PLACES.d14, 'Clicking "D14"')],
        [
          600,
          state('paused', 'Paused while you use the computer', window, sheet),
        ],
      ];
    case 'approval':
    case 'approval-long':
    case 'approval-too-long':
      return [
        [
          0,
          state(
            'acting',
            'Reply to Leah about Friday',
            window,
            'Outlook',
            busy('reply'),
          ),
        ],
        [300, clicking(PLACES.send, 'Clicking "Send"')],
        [
          700,
          state(
            'waiting',
            'Row-Bot is waiting for your OK in the chat',
            window,
            'Outlook',
            { ...mid(PLACES.send), ...busy('reply') },
          ),
        ],
      ];
    case 'lapsed':
      // Teach mode's marks, taken away because their window changed, and "Show again" that couldn't.
      return [
        ...drafts('teach', d),
        [3000, { kind: 'lapse', text: '' }],
        [3100, { kind: 'lapse', text: 'The Microsoft Edge window is closed.' }],
      ];
    case 'teach': {
      const page = 'Settings – Microsoft Edge';
      return [
        [
          0,
          state(
            'thinking',
            'Where do I turn on dark mode?',
            window,
            page,
            busy('settings'),
          ),
        ],
        [
          400,
          {
            kind: 'annotate',
            shape: 'circle',
            rect: rect(PLACES.appearance),
            text: 'Open Appearance in the sidebar',
          },
        ],
        [
          1200,
          {
            kind: 'annotate',
            shape: 'arrow',
            points: PLACES.arrow.map(([px, py]) => [x(px), y(py)]),
            text: 'Choose Dark under Theme',
          },
        ],
        [
          1500,
          {
            kind: 'annotate',
            shape: 'box',
            rect: rect(PLACES.dark),
            text: '',
          },
        ],
        [2400, state('done', '', window, page)],
      ];
    }
    case 'cards':
      return [
        [
          0,
          state(
            'acting',
            'Summarise my unread mail',
            window,
            'Outlook',
            busy('outlook'),
          ),
        ],
        ...(
          [
            ['Leah Ortiz', 'Friday works; she booked the room for 10:00.'],
            [
              'Payroll',
              'December run closes Thursday. Nothing needed from you.',
            ],
            ['Sam (Contoso)', 'Asks for the signed SOW by Monday.'],
          ] as const
        ).map(([title, body], index): [number, Draft] => [
          300 + index * 300,
          { kind: 'card', title, body, rect: rect(PLACES.unread[index]) },
        ]),
        [1200, state('done', '', window, 'Outlook')],
      ];
  }
}

/** A storyboard's events on `display`, numbered from `first`. */
export function storyboard(
  name: StoryboardName,
  display: Box,
  first = 1,
): Beat[] {
  return drafts(name, display).map(([at, draft], index) => ({
    at,
    event: { schema_version: 1, seq: first + index, ...draft } as PresenceEvent,
  }));
}

export const isStoryboard = (value: string | null): value is StoryboardName =>
  (STORYBOARDS as readonly string[]).includes(value ?? '');
