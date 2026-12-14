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
  'teach',
  'cards',
] as const;
export type StoryboardName = (typeof STORYBOARDS)[number];

const state = (
  value: NonNullable<PresenceEvent['state']>,
  label: string,
  window: Box,
  extra: Partial<Draft> = {},
): Draft => ({
  kind: 'state',
  state: value,
  conversation_id: 'demo-conversation',
  label,
  app: 'Budget.xlsx – Excel',
  rect: window,
  ...extra,
});

function drafts(name: StoryboardName, d: Box): Array<[number, Draft]> {
  // Positions as fractions of the display, so every size shows the same scene.
  const x = (f: number) => Math.round(d[0] + d[2] * f);
  const y = (f: number) => Math.round(d[1] + d[3] * f);
  const window: Box = [x(0.08), y(0.12), x(0.7) - x(0.08), y(0.86) - y(0.12)];
  const cell: Box = [x(0.42), y(0.5), x(0.08), y(0.035)];
  switch (name) {
    case 'sheet':
      return [
        [0, state('acting', 'Fix the totals in Budget.xlsx', window)],
        [
          400,
          {
            kind: 'point',
            x: x(0.46),
            y: y(0.517),
            why: 'Clicked "D14"',
            rect: cell,
          },
        ],
        [
          900,
          {
            kind: 'type',
            text: '=SUM(D2:D13)',
            x: x(0.46),
            y: y(0.517),
            rect: cell,
          },
        ],
        [
          1800,
          {
            kind: 'caption',
            text: 'Row 13 was left out',
            rect: [x(0.1), y(0.53), x(0.25), y(0.035)],
          },
        ],
      ];
    case 'paused':
      return [
        [0, state('acting', 'Fix the totals in Budget.xlsx', window)],
        [
          300,
          {
            kind: 'point',
            x: x(0.46),
            y: y(0.517),
            why: 'Clicked "D14"',
            rect: cell,
          },
        ],
        [600, state('paused', 'Paused while you use the computer', window)],
      ];
    case 'approval': {
      const send: Box = [x(0.56), y(0.78), x(0.08), y(0.045)];
      return [
        [
          0,
          state('acting', 'Reply to Leah about Friday', window, {
            app: 'Outlook',
          }),
        ],
        [300, { kind: 'point', x: x(0.6), y: y(0.8), why: 'Send', rect: send }],
        [
          700,
          state('waiting', 'Send to Leah? Approve in Row-Bot', window, {
            app: 'Outlook',
            x: x(0.6),
            y: y(0.8),
          }),
        ],
      ];
    }
    case 'teach': {
      const menu: Box = [x(0.12), y(0.15), x(0.07), y(0.04)];
      return [
        [
          0,
          state('thinking', 'Where do I turn on dark mode?', window, {
            app: 'Notepad',
          }),
        ],
        [
          400,
          { kind: 'annotate', shape: 'circle', rect: menu, text: 'Click here' },
        ],
        [
          900,
          {
            kind: 'annotate',
            shape: 'arrow',
            points: [
              [x(0.22), y(0.3)],
              [x(0.32), y(0.42)],
            ],
            text: 'Then Theme',
          },
        ],
        [
          1300,
          {
            kind: 'annotate',
            shape: 'box',
            rect: [x(0.32), y(0.42), x(0.16), y(0.05)],
            text: '',
          },
        ],
      ];
    }
    case 'cards':
      return [
        [
          0,
          state('acting', 'Summarise my unread mail', window, {
            app: 'Outlook',
          }),
        ],
        [
          300,
          {
            kind: 'card',
            title: 'Leah Ortiz',
            body: 'Friday works; she booked the room for 10:00.',
            rect: window,
          },
        ],
        [
          600,
          {
            kind: 'card',
            title: 'Payroll',
            body: 'December run closes Thursday. Nothing needed from you.',
            rect: window,
          },
        ],
        [
          900,
          {
            kind: 'card',
            title: 'Sam (Contoso)',
            body: 'Asks for the signed SOW by Monday.',
            rect: window,
          },
        ],
        [1200, state('done', '', window)],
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
