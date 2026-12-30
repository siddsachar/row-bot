import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type { WaitView } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { PHONE_LAYOUT } from '../../ui/use-media';
import { createTaskEditSessions } from '../tasks/task-edit-sessions';
import { useWaits, WaitingChip, WaitsStrip } from './Waits';

const CI: WaitView = {
  wait_id: 'a1b2c3d4e5f6',
  conversation_id: 'conversation-a',
  conversation_title: 'Ship 5.3.1',
  kind: 'check',
  label: 'CI on PR 590 is green',
  how: 'checks every 2 minutes',
  until: '2026-10-28T15:00:00+00:00',
  status: 'waiting',
};

/** A server time as this device writes it: its own zone and clock style (M5). */
const clock = (iso: string) =>
  new Intl.DateTimeFormat(undefined, { timeStyle: 'short' }).format(
    new Date(iso),
  );

const WATCH: WaitView = {
  wait_id: 'b1b2c3d4e5f6',
  conversation_id: 'conversation-a',
  conversation_title: 'Ship 5.3.1',
  kind: 'watch',
  label: 'PR 590 is ready',
  how: 'every 30 minutes',
  until: '2026-10-29T15:00:00+00:00',
  status: 'waiting',
  watch: {
    mode: 'judged',
    target: 'Is PR 590 ready to merge?',
    checks: 3,
    changes: 1,
    max_changes: 20,
    checked_at: '2026-10-28T14:20:00+00:00',
    result: 'Checks still running (3 of 5).',
    trouble: false,
    checking: false,
    tokens: 12_400,
    cost_usd: 0.04,
    ended: '',
    can_extend: true,
    workflow: {
      name: 'Watch: PR 590 is ready',
      prompt: 'Check: Is PR 590 ready to merge? Tell me only what changed.',
      every_minutes: 30,
      chat_project_id: 'project-ci',
      approval_mode: 'auto',
    },
  },
};

function Where() {
  const location = useLocation();
  return <output aria-label="location">{location.search}</output>;
}

/** The strip and the header's chip, sharing one read of the waits as the chat does. */
function Waiting({
  onOpen,
  compact,
}: {
  onOpen?: () => void;
  compact?: boolean;
}) {
  const waits = useWaits();
  return (
    <>
      <WaitsStrip
        conversationId="conversation-a"
        waits={waits}
        compact={compact}
      />
      <WaitingChip
        conversationId="conversation-a"
        waits={waits.waits}
        onOpen={onOpen}
      />
    </>
  );
}

function setup(
  items: WaitView[],
  control: unknown = { schema_version: 1, items },
  onOpen?: () => void,
  compact?: boolean,
) {
  const snapshot = {
    conversations: [],
    handshake: {
      client_session_id: 'session',
      server_epoch: 'epoch',
      instance_id: 'instance',
    },
  };
  const controller = {
    getSnapshot: () => snapshot,
    subscribe: () => () => undefined,
    waits: vi.fn(async () => ({ schema_version: 1, items })),
    stopWait: vi.fn(async () => ({ schema_version: 1, items: [] })),
    controlWatch: vi.fn(async () => {
      if (control instanceof Error) throw control;
      return control;
    }),
  } as unknown as ClientController & {
    stopWait: ReturnType<typeof vi.fn>;
    controlWatch: ReturnType<typeof vi.fn>;
  };
  const taskEditSessions = createTaskEditSessions(controller);
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform, taskEditSessions }}
      >
        <Waiting onOpen={onOpen} compact={compact} />
        <Where />
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  return { controller, taskEditSessions };
}

it('reads the list once for every part of the screen that shows it', async () => {
  const { controller } = setup([CI]);
  render(
    <MemoryRouter>
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform }}
      >
        <Waiting />
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  expect(await screen.findAllByRole('button', { name: /Stop/ })).toHaveLength(
    2,
  );
  expect(controller.waits).toHaveBeenCalledOnce();
});

it('shows what this conversation waits for, and Stop ends it (5.3.1)', async () => {
  const { controller } = setup([
    CI,
    { ...CI, wait_id: 'f6e5d4c3b2a1', conversation_id: 'conversation-b' },
  ]);

  const strip = await screen.findByRole('region', { name: 'Waiting' });
  expect(strip).toHaveTextContent(
    'Waiting for CI on PR 590 is greenchecks every 2 minutes',
  );
  expect(screen.getAllByRole('listitem')).toHaveLength(1);

  await userEvent.click(screen.getByRole('button', { name: 'Stop waiting' }));
  expect(controller.stopWait).toHaveBeenCalledWith('a1b2c3d4e5f6', false);
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Waiting' })).toBeNull(),
  );
});

it("says when a time wait carries on in this device's zone and clock style (M5)", async () => {
  setup([
    {
      ...CI,
      kind: 'time',
      label: 'the deploy has had time to finish',
      how: '',
      at: '2026-10-28T08:25:00+00:00',
    },
  ]);
  const strip = await screen.findByRole('region', { name: 'Waiting' });
  expect(strip).toHaveTextContent(
    `Waiting for the deploy has had time to finishat ${clock('2026-10-28T08:25:00Z')}`,
  );
});

it('shows nothing when this conversation waits for nothing', async () => {
  const { controller } = setup([{ ...CI, conversation_id: 'conversation-b' }]);
  await waitFor(() => expect(controller.waits).toHaveBeenCalled());
  expect(screen.queryByRole('region', { name: 'Waiting' })).toBeNull();
  expect(screen.queryByText(/^Waiting for/)).toBeNull();
});

it('says in the header what the chat waits for, and opens its details (V18)', async () => {
  const onOpen = vi.fn();
  setup(
    [CI, WATCH, { ...CI, wait_id: 'f6e5d4c3b2a1', conversation_id: 'b' }],
    undefined,
    onOpen,
  );

  const chip = await screen.findByRole('button', {
    name: 'Waiting for CI on PR 590 is green +1. Show in Conversation details',
  });
  expect(chip).toHaveAttribute(
    'title',
    'CI on PR 590 is green: checks every 2 minutes\nPR 590 is ready: every 30 minutes',
  );
  await userEvent.click(chip);
  expect(onOpen).toHaveBeenCalledOnce();
});

it('shows a watch as a card with its last check and what it used, and its controls (B4)', async () => {
  const { controller } = setup([WATCH]);
  const card = (await screen.findByText('PR 590 is ready')).closest('li')!;
  expect(card).toHaveTextContent('Watching PR 590 is ready');
  expect(card).toHaveTextContent(
    'Every 30 minutes · 1 of 20 changes · 12k tokens · $0.04',
  );
  expect(card).toHaveTextContent(
    `Checked ${clock('2026-10-28T14:20:00Z')}: Checks still running (3 of 5).`,
  );
  expect(
    screen.queryByRole('button', { name: 'Make this a workflow' }),
  ).toBeNull();

  await userEvent.click(screen.getByRole('button', { name: 'Check now' }));
  expect(controller.controlWatch).toHaveBeenCalledWith('b1b2c3d4e5f6', {
    action: 'check_now',
  });
  await userEvent.click(screen.getByRole('button', { name: 'Pause watching' }));
  expect(controller.controlWatch).toHaveBeenCalledWith('b1b2c3d4e5f6', {
    action: 'pause',
  });
  await userEvent.click(screen.getByRole('button', { name: 'Stop watching' }));
  expect(controller.stopWait).toHaveBeenCalledWith('b1b2c3d4e5f6', false);
});

it('keeps a watch whose stop failed, and says so on its card', async () => {
  const { controller } = setup([WATCH]);
  await screen.findByText('PR 590 is ready');
  controller.stopWait.mockRejectedValueOnce(new Error('network'));
  await userEvent.click(screen.getByRole('button', { name: 'Stop watching' }));
  const card = screen.getByText('PR 590 is ready').closest('li')!;
  expect(card).toHaveTextContent('Couldn’t stop this watch. Try again.');
  // Trying again and succeeding puts it away.
  await userEvent.click(screen.getByRole('button', { name: 'Stop watching' }));
  await waitFor(() => expect(screen.queryByText('PR 590 is ready')).toBeNull());
});

it('shows a paused watch with Resume and no Check now', async () => {
  setup([{ ...WATCH, status: 'paused' }]);
  expect(await screen.findByText(/Paused:/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Resume watching' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull();
});

it('promises a first check only while the watch is on', async () => {
  const fresh = { ...WATCH.watch!, checking: false, checked_at: '' };
  setup([
    { ...WATCH, wait_id: 'on', label: 'the site', watch: fresh },
    {
      ...WATCH,
      wait_id: 'off',
      label: 'the feed',
      status: 'paused',
      watch: fresh,
    },
  ]);
  const card = async (name: string) =>
    (await screen.findByText(name)).closest('li')!;
  expect(await card('the site')).toHaveTextContent('First check soon.');
  expect(await card('the feed')).toHaveTextContent('Not checked yet.');
  expect(await card('the feed')).not.toHaveTextContent('soon');
});

it('says why a watch could not check, in its card', async () => {
  setup([
    {
      ...WATCH,
      watch: {
        ...WATCH.watch!,
        trouble: true,
        result: "Couldn't check: it didn't finish in 60 seconds",
      },
    },
  ]);
  const card = (await screen.findByText('PR 590 is ready')).closest('li')!;
  expect(card).toHaveClass('is-trouble');
  expect(card).toHaveTextContent("Couldn't check: it didn't finish");
});

/** A second watch, whose last check went wrong. */
const STUCK: WaitView = {
  ...WATCH,
  wait_id: 'c1b2c3d4e5f6',
  label: 'Staging is up',
  watch: {
    ...WATCH.watch!,
    trouble: true,
    result: "Couldn't check: it didn't finish in 60 seconds",
  },
};

it('keeps one watch a full card on a phone', async () => {
  setup([WATCH], undefined, undefined, true);
  expect(await screen.findByText('PR 590 is ready')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Check now' })).toBeVisible();
  expect(screen.queryByRole('button', { expanded: false })).toBeNull();
});

it('puts each watch on one line on a phone with two; a tap opens one card, and a problem stays in sight', async () => {
  const { controller } = setup([WATCH, STUCK], undefined, undefined, true);
  const ready = await screen.findByRole('button', {
    name: /PR 590 is ready\s*Watching/,
  });
  const stuck = screen.getByRole('button', { name: /Staging is up/ });
  expect(ready).toHaveAttribute('aria-expanded', 'false');
  // One line each: no controls, no last check, but the problem is said.
  expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull();
  expect(screen.queryByText(/Checks still running/)).toBeNull();
  expect(stuck.closest('li')).toHaveTextContent(
    "Couldn't check: it didn't finish in 60 seconds",
  );

  await userEvent.click(ready);
  // Its card opens under its line, with its controls; the other stays a line.
  expect(ready).toHaveAttribute('aria-expanded', 'true');
  expect(ready).toHaveFocus();
  expect(screen.getByText(/Checks still running/)).toBeVisible();
  expect(ready.closest('li')).not.toHaveTextContent('Watching PR 590 is ready');
  expect(screen.getAllByRole('button', { name: 'Check now' })).toHaveLength(1);
  await userEvent.click(screen.getByRole('button', { name: 'Check now' }));
  expect(controller.controlWatch).toHaveBeenCalledWith('b1b2c3d4e5f6', {
    action: 'check_now',
  });

  await userEvent.click(ready);
  expect(ready).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText(/Checks still running/)).toBeNull();
});

it('folds more than two waits into a count on a phone, keeping a problem in sight', async () => {
  setup([CI, WATCH, STUCK], undefined, undefined, true);
  expect(await screen.findByText('3 waiting')).toBeVisible();
  const show = screen.getByRole('button', { name: 'Show' });
  expect(show).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByRole('button', { name: /Staging is up/ })).toBeVisible();
  expect(screen.queryByText('PR 590 is ready')).toBeNull();
  expect(screen.queryByText('CI on PR 590 is green')).toBeNull();

  await userEvent.click(show);
  expect(screen.getByRole('button', { name: 'Hide' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(screen.getByText('CI on PR 590 is green')).toBeVisible();
  expect(
    screen.getByRole('button', { name: /PR 590 is ready\s*Watching/ }),
  ).toBeVisible();
});

it('keeps a failed stop in sight under its line on a phone, folded or not', async () => {
  const { controller } = setup([CI, WATCH, STUCK], undefined, undefined, true);
  await userEvent.click(await screen.findByRole('button', { name: 'Show' }));
  const ready = screen.getByRole('button', {
    name: /PR 590 is ready\s*Watching/,
  });
  await userEvent.click(ready);
  controller.stopWait.mockRejectedValueOnce(new Error('network'));
  await userEvent.click(screen.getByRole('button', { name: 'Stop watching' }));
  expect(ready.closest('li')).toHaveTextContent(
    'Couldn’t stop this watch. Try again.',
  );
  // Closed, and the strip folded again: the line and its problem stay.
  await userEvent.click(ready);
  await userEvent.click(screen.getByRole('button', { name: 'Hide' }));
  const line = screen
    .getByRole('button', { name: /PR 590 is ready\s*Watching/ })
    .closest('li')!;
  expect(line).toHaveTextContent('Couldn’t stop this watch. Try again.');
  expect(screen.queryByText('CI on PR 590 is green')).toBeNull();

  // Trying again and succeeding puts it away.
  await userEvent.click(
    screen.getByRole('button', { name: /PR 590 is ready\s*Watching/ }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Stop watching' }));
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: /PR 590 is ready/ }),
    ).toBeNull(),
  );
});

it('offers to make a watch a workflow when extending would pass 7 days', async () => {
  const limit = Object.assign(new Error('limit'), {
    code: 'watch_lifetime_max',
  });
  setup([WATCH], limit);
  await userEvent.click(
    await screen.findByRole('button', { name: 'Watch 24 hours longer' }),
  );
  expect(await screen.findByText(/at most 7 days/)).toHaveTextContent(
    'A watch lasts at most 7 days. Make it a workflow to keep checking.',
  );
  expect(
    screen.getByRole('button', { name: 'Make this a workflow' }),
  ).toBeInTheDocument();
});

it('opens the workflow editor filled from an ended watch; saving it puts the watch away', async () => {
  const ended: WaitView = {
    ...WATCH,
    status: 'ended',
    watch: { ...WATCH.watch!, ended: 'capped', changes: 20 },
  };
  const { controller, taskEditSessions } = setup([ended]);
  const card = (await screen.findByText('PR 590 is ready')).closest('li')!;
  expect(card).toHaveTextContent('Stopped watching PR 590 is ready');
  expect(card).toHaveTextContent('Stopped after 20 changes.');
  expect(screen.queryByRole('button', { name: 'Pause watching' })).toBeNull();

  await userEvent.click(
    screen.getByRole('button', { name: 'Make this a workflow' }),
  );
  expect(screen.getByLabelText('location')).toHaveTextContent('?tab=workflows');
  const opened = taskEditSessions.getSnapshot().selected!;
  expect(opened.label).toBe('Watch: PR 590 is ready');
  expect(opened.session.taskId).toBe('');
  expect(opened.session.seed).toEqual(
    expect.objectContaining({
      name: 'Watch: PR 590 is ready',
      prompts: ['Check: Is PR 590 ready to merge? Tell me only what changed.'],
      schedule: 'interval_minutes:30',
      enabled: true,
      chat_project_id: 'project-ci',
    }),
  );
  // Nothing is made, and the watch is kept, until the person saves.
  expect(controller.stopWait).not.toHaveBeenCalled();
  // Kept alive, so the page closing straight after Save doesn't cancel it;
  // the editor waits for it.
  controller.stopWait.mockRejectedValueOnce(new Error('network'));
  let stopped: unknown;
  await act(async () => {
    stopped = await opened.session.afterCreate?.();
  });
  expect(controller.stopWait).toHaveBeenCalledWith('b1b2c3d4e5f6', true);
  expect(stopped).toBe(false);
  expect(card).toHaveTextContent('Couldn’t put this watch away. Try again.');
});

it.each([
  [90, 'interval_minutes:90'],
  [120, 'interval:2'],
  [1440, 'interval:24'],
])('opens a watch of every %i minutes as %s', async (minutes, schedule) => {
  const { taskEditSessions } = setup([
    {
      ...WATCH,
      status: 'ended',
      watch: {
        ...WATCH.watch!,
        ended: 'expired',
        workflow: { ...WATCH.watch!.workflow, every_minutes: minutes },
      },
    },
  ]);
  await userEvent.click(
    await screen.findByRole('button', { name: 'Make this a workflow' }),
  );
  expect(taskEditSessions.getSnapshot().selected!.session.seed).toEqual(
    expect.objectContaining({ schedule }),
  );
});

it('says so on the card when the workflow editor could not open, and stays here', async () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
  const ended: WaitView = {
    ...WATCH,
    status: 'ended',
    watch: { ...WATCH.watch!, ended: 'capped', changes: 20 },
  };
  const { taskEditSessions } = setup([ended]);
  const card = (await screen.findByText('PR 590 is ready')).closest('li')!;
  // The page is closing: the editor can't open.
  act(() => taskEditSessions.dispose());

  await userEvent.click(
    screen.getByRole('button', { name: 'Make this a workflow' }),
  );

  expect(card).toHaveTextContent(
    'Couldn’t open the workflow editor. Try again.',
  );
  expect(screen.getByLabelText('location')).not.toHaveTextContent(
    '?tab=workflows',
  );
  warn.mockRestore();
});

describe('making a watch a workflow on a phone', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  /** A daily watch that ended, in a project's chat, on a phone. */
  async function onPhone(now: WaitView[] | null = null) {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === PHONE_LAYOUT,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    const daily: WaitView = {
      ...WATCH,
      status: 'ended',
      watch: {
        ...WATCH.watch!,
        ended: 'expired',
        workflow: {
          ...WATCH.watch!.workflow,
          every_minutes: 1440,
          chat_project_id: 'garden',
        },
      },
    };
    const { controller: base, taskEditSessions } = setup([daily]);
    const controller = Object.assign(base, {
      projects: vi.fn(async () => ({
        items: [
          { id: 'garden', name: 'Garden', archived: false },
          { id: 'shed', name: 'Shed', archived: false },
        ],
      })),
      command: vi.fn(
        async (_chat: unknown, command: { command_id: string }) => ({
          command_id: command.command_id,
          status: 'completed',
          task_saved: true,
          task_created: true,
          task_id: 'task-new',
        }),
      ),
      retryCommand: vi.fn(),
      receipt: vi.fn(),
      taskEditor: vi.fn(async (id: string) => ({
        id,
        revision: 'r',
        fields: {},
      })),
    });
    const press = await screen.findByRole('button', {
      name: 'Make this a workflow',
    });
    if (now)
      vi.mocked(controller.waits).mockResolvedValue({
        schema_version: 1,
        items: now,
      });
    await userEvent.click(press);
    return { controller, taskEditSessions, daily };
  }
  const sheet = () =>
    screen.findByRole('dialog', { name: 'Make this a workflow' });

  it('shows what it will do first; Cancel makes nothing and keeps the watch', async () => {
    const { controller, taskEditSessions } = await onPhone();
    const review = await sheet();
    expect(
      [...review.querySelectorAll('dl > div')].map((row) => row.textContent),
    ).toEqual([
      'NameWatch: PR 590 is ready',
      'SendsCheck: Is PR 590 ready to merge? Tell me only what changed.',
      'How oftenEvery day',
      'ProjectGarden',
      'ApprovalsAutoA reviewer approves what you asked for; the rest asks',
    ]);
    // The chat stays where it is, and no editor waits on the Workflows page.
    expect(screen.getByLabelText('location')).toBeEmptyDOMElement();
    expect(taskEditSessions.getSnapshot().selected).toBeNull();

    await userEvent.click(
      within(review).getByRole('button', { name: 'Cancel' }),
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(controller.command).not.toHaveBeenCalled();
    expect(controller.stopWait).not.toHaveBeenCalled();
    expect(screen.getByText('PR 590 is ready')).toBeVisible();
  });

  it('shows the project and approval level as they are when it opens', async () => {
    const { workflow } = WATCH.watch!;
    await onPhone([
      {
        ...WATCH,
        watch: {
          ...WATCH.watch!,
          workflow: {
            ...workflow,
            chat_project_id: 'shed',
            approval_mode: 'block',
          },
        },
      },
    ]);
    const review = await sheet();
    expect(await within(review).findByText('Shed')).toBeVisible();
    expect(review).toHaveTextContent(
      'ApprovalsBlockNothing that makes changes runs',
    );
  });

  it('makes it once on a double tap, as the editor saves it, then ends the watch and opens its sheet', async () => {
    const { controller } = await onPhone();
    const make = within(await sheet()).getByRole('button', {
      name: 'Create workflow',
    });
    controller.stopWait.mockImplementation(async () => {
      expect(controller.taskEditor).toHaveBeenCalledWith('task-new');
      return { schema_version: 1, items: [] };
    });
    await userEvent.dblClick(make);
    await waitFor(() =>
      expect(screen.getByLabelText('location')).toHaveTextContent(
        '?tab=workflows&workflow=task-new',
      ),
    );
    expect(controller.command).toHaveBeenCalledTimes(1);
    expect(controller.command.mock.calls[0][1]).toMatchObject({
      type: 'task.create',
      payload: {
        fields: {
          name: 'Watch: PR 590 is ready',
          prompts: [
            'Check: Is PR 590 ready to merge? Tell me only what changed.',
          ],
          schedule: 'interval:24',
          enabled: true,
          chat_project_id: 'garden',
        },
      },
    });
    expect(controller.stopWait).toHaveBeenCalledTimes(1);
    expect(controller.stopWait).toHaveBeenCalledWith('b1b2c3d4e5f6', true);
  });

  it('says so in the sheet when it could not be saved, and keeps the watch', async () => {
    const { controller } = await onPhone();
    const review = await sheet();
    controller.command.mockRejectedValueOnce(
      clientError({ code: 'invalid_task_schedule' }),
    );
    await userEvent.click(
      within(review).getByRole('button', { name: 'Create workflow' }),
    );
    expect(await within(review).findByRole('alert')).toHaveTextContent(
      clientError({ code: 'invalid_task_schedule' }).message,
    );
    expect(controller.stopWait).not.toHaveBeenCalled();
    expect(screen.getByLabelText('location')).toBeEmptyDOMElement();
    expect(
      within(review).getByRole('button', { name: 'Create workflow' }),
    ).toBeEnabled();
  });

  it.each(['project_archived', 'not_found'])(
    'offers to make it outside its project when that closed meanwhile (%s), and makes one',
    async (code) => {
      const { controller, daily } = await onPhone();
      const review = await sheet();
      expect(await within(review).findByText('Garden')).toBeVisible();
      controller.command.mockRejectedValueOnce(clientError({ code }));
      vi.mocked(controller.waits).mockResolvedValue({
        schema_version: 1,
        items: [
          {
            ...daily,
            watch: {
              ...daily.watch!,
              workflow: { ...daily.watch!.workflow, chat_project_id: '' },
            },
          },
        ],
      });
      const make = within(review).getByRole('button', {
        name: 'Create workflow',
      });
      await userEvent.click(make);
      expect(await within(review).findByRole('alert')).toHaveTextContent(
        'Its project was archived or deleted. You can still create it, outside a project.',
      );
      expect(within(review).queryByText('Garden')).toBeNull();
      expect(controller.stopWait).not.toHaveBeenCalled();

      await userEvent.click(make);
      await waitFor(() => expect(controller.stopWait).toHaveBeenCalledTimes(1));
      expect(controller.command.mock.calls[1][1]).toMatchObject({
        type: 'task.create',
        payload: { fields: { chat_project_id: '' } },
      });
    },
  );

  it('checks the first save again after a lost answer, even from a sheet closed and reopened: never a second workflow', async () => {
    const { controller } = await onPhone();
    controller.command.mockRejectedValueOnce(new Error('network'));
    let review = await sheet();
    await userEvent.click(
      within(review).getByRole('button', { name: 'Create workflow' }),
    );
    expect(await within(review).findByRole('alert')).toHaveTextContent(
      'Couldn’t confirm that it was made. Try again: it won’t be made twice.',
    );
    expect(controller.stopWait).not.toHaveBeenCalled();
    await userEvent.click(
      within(review).getByRole('button', { name: 'Cancel' }),
    );

    // It had been made: its receipt says so.
    const first = controller.command.mock.calls[0][1].command_id;
    controller.receipt.mockResolvedValue({
      command_id: first,
      status: 'completed',
      task_saved: true,
      task_created: true,
      task_id: 'task-new',
    });
    await userEvent.click(
      screen.getByRole('button', { name: 'Make this a workflow' }),
    );
    review = await sheet();
    await userEvent.click(
      within(review).getByRole('button', { name: 'Try again' }),
    );
    await waitFor(() => expect(controller.stopWait).toHaveBeenCalledTimes(1));
    expect(controller.receipt).toHaveBeenCalledWith(first);
    expect(controller.command).toHaveBeenCalledTimes(1);
    expect(controller.retryCommand).not.toHaveBeenCalled();
  });
});

it('lists time waits soonest first, and a tap on a phone line opens what it waits for with its Stop', async () => {
  const at = (wait_id: string, label: string, iso: string): WaitView => ({
    ...CI,
    wait_id,
    kind: 'time',
    label,
    how: '',
    at: iso,
    until: iso,
  });
  const { controller } = setup(
    [
      CI,
      at('111111111111', 'The shop opens', '2026-10-28T22:55:00+00:00'),
      at('222222222222', 'The post has come', '2026-10-28T22:50:00+00:00'),
    ],
    undefined,
    undefined,
    true,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Show' }));
  const lines = screen
    .getAllByRole('listitem')
    .slice(1)
    .map((line) => line.querySelector('strong')!.textContent);
  expect(lines).toEqual(['The post has come', 'The shop opens', CI.label]);

  const post = screen.getByRole('button', { name: /The post has come/ });
  expect(screen.queryByRole('button', { name: 'Stop waiting' })).toBeNull();
  await user.click(post);
  expect(post).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText(/carries on by itself at that time/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Stop waiting' }));
  expect(controller.stopWait).toHaveBeenCalledWith('222222222222', false);
});
