import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ClientController } from '../../../api/controller';
import type { PresenceEvent } from '../../../api/types';
import type { BuddyPetRequest, ClientPlatform } from '../../../platform/types';
import { textRoom } from '../../../../tests/text-room';
import { storyboard } from './fake-driver';
import Surface from './Surface';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const display = [0, 0, 1280, 800] as [number, number, number, number];

/** A controller whose presence stream sends `events`, then stays open until aborted. */
function harness(
  events: PresenceEvent[],
  approvals: Record<string, unknown> = {},
  withBuddy = false,
) {
  const commands: [string, string][] = [];
  /** The surfaces that opened a presence stream of their own. */
  const streams: string[] = [];
  const controller = {
    ...approvals,
    getSnapshot: () => ({
      handshake: withBuddy
        ? { instance_id: 'i', client_session_id: 's' }
        : null,
    }),
    globalBuddy: async () => BUDDY,
    globalBuddyPack: async () => PACK,
    globalBuddyMedia: vi.fn(),
    subscribe: () => () => {},
    presenceLive: (surface: string, signal: AbortSignal) =>
      (async function* () {
        streams.push(surface);
        for (const event of events) yield event;
        await new Promise((resolve) =>
          signal.addEventListener('abort', resolve),
        );
      })(),
    computerUseCommand: vi.fn(async (conversation: string, type: string) => {
      commands.push([conversation, type]);
      return {};
    }),
  } as unknown as ClientController;
  const requests: BuddyPetRequest[] = [];
  const platform = {
    buddyPet: vi.fn(async (request: BuddyPetRequest) => {
      requests.push(request);
      return { status: 'ok' as const, value: { accepted: true } };
    }),
  } as unknown as ClientPlatform;
  return { controller, platform, requests, commands, streams };
}

/**
 * The stage window as the desktop app opens it, with its pill: only the pill
 * reads the server's stream, and the stage reads it through the pill.
 */
function stageWithPill(events: PresenceEvent[]) {
  const made = harness(events);
  const pillPlatform = {
    buddyPet: vi.fn(async () => ({
      status: 'ok' as const,
      value: { accepted: true },
    })),
  } as unknown as ClientPlatform;
  render(
    <Surface
      controller={made.controller}
      platform={pillPlatform}
      surface="pill"
      params={params('pill')}
    />,
  );
  const stage = render(
    <Surface
      controller={made.controller}
      platform={made.platform}
      surface="stage"
      params={params('stage')}
    />,
  );
  return {
    ...made,
    stage: within(stage.container),
    container: stage.container,
  };
}

const BUDDY = {
  schema_version: 1,
  revision: 'r',
  placement: 'docked',
  native_placement_retained: true,
  preferences: {
    visible: true,
    collapsed: false,
    display_name: 'Buddy',
    personality: 'warm_mystical',
    personality_description: '',
    bubble_verbosity: 'normal',
    animation_intensity: 'normal',
    pack_id: 'glyph',
  },
  status: {
    mood: 'curious',
    animation: 'idle',
    energy: 50,
    focus: 50,
    alert: 0,
    event_id: 1,
    label: 'Ready',
  },
};
const PACK = {
  id: 'glyph',
  name: 'Glyph',
  revision: 'r',
  runtime: 'generated_motion_pack',
  available: false,
  generated: false,
  assets: [],
  animation_map: {},
};

const params = (surface: string, extra = '') =>
  new URLSearchParams(
    `surface=${surface}&display=${display.join(',')}${extra}`,
  );

describe("Buddy's stage and pill pages", () => {
  it("shows the stage once the pill's stream is open, points, and closes after done", async () => {
    const events = storyboard('sheet', display).map((beat) => beat.event);
    const { requests, streams, container } = stageWithPill([
      ...events.slice(0, 2),
      { schema_version: 1, seq: 9, kind: 'state', state: 'done' },
    ]);
    await vi.waitFor(() =>
      expect(requests[0]).toEqual({ action: 'stage_ready' }),
    );
    // One stream for the pill and every stage window: the app's windows share six connections, and a
    // stream per stage window left none for the pill's Stop, Deny and Approve.
    expect(streams).toEqual(['pill']);
    // While Row-Bot works nothing on the stage takes a click, and it asks for none.
    expect(container.querySelector('.stage-hit')).toBeNull();
    expect(requests.some((request) => request.action === 'stage_hit')).toBe(
      false,
    );
    expect(requests).not.toContainEqual({ action: 'stage_done' });
    await vi.waitFor(
      () => expect(requests).toContainEqual({ action: 'stage_done' }),
      { timeout: 2000 },
    );
  });

  it('says a run the person stopped is stopped, not done', async () => {
    for (const [label, words] of [
      ['Stopped', 'Stopped'],
      ['', 'Done'],
    ]) {
      const { controller, platform } = harness([
        { schema_version: 1, seq: 1, kind: 'state', state: 'acting' },
        { schema_version: 1, seq: 2, kind: 'state', state: 'done', label },
      ]);
      const pill = render(
        <Surface
          controller={controller}
          platform={platform}
          surface="pill"
          params={params('pill')}
        />,
      );
      expect(await pill.findByText(words)).toBeInTheDocument();
      pill.unmount();
    }
  });

  it('draws Buddy on the stage, but none while the desktop pet is out: one Buddy on screen', async () => {
    const events = storyboard('sheet', display)
      .map((beat) => beat.event)
      .slice(0, 2);
    for (const extra of ['', '&pet=1']) {
      const { controller, platform } = harness(events, {}, true);
      const pill = render(
        <Surface
          controller={controller}
          platform={platform}
          surface="pill"
          params={params('pill')}
        />,
      );
      const { container, unmount } = render(
        <Surface
          controller={controller}
          platform={platform}
          surface="stage"
          params={params('stage', extra)}
        />,
      );
      await vi.waitFor(() =>
        expect(container.querySelector('.buddy-stage')).not.toBeNull(),
      );
      if (extra)
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 50));
        });
      else
        await vi.waitFor(() =>
          expect(container.querySelector('.stage-buddy')).not.toBeNull(),
        );
      expect(container.querySelector('.stage-buddy') !== null).toBe(!extra);
      unmount();
      pill.unmount();
    }
  });

  it('offers Show again after teach mode even with no Buddy on the stage (the pet is out)', async () => {
    const events = storyboard('teach', display).map((beat) => beat.event);
    const { stage, container, requests, commands } = stageWithPill(events);
    const again = await stage.findByRole('button', { name: /Show again/ });
    await vi.waitFor(() =>
      expect(requests.some((request) => request.action === 'stage_hit')).toBe(
        true,
      ),
    );
    expect(container.querySelector('.stage-mark-group')).not.toBeNull();
    // Row-Bot draws them afresh: the window may have moved.
    fireEvent.click(again);
    expect(commands).toEqual([
      ['demo-conversation', 'computer_use.show_again'],
    ]);
  });

  it('draws no mark once its window changed, and says why Show again did not work', async () => {
    const events = storyboard('teach', display).map((beat) => beat.event);
    const { stage, container } = stageWithPill([
      ...events,
      {
        schema_version: 1,
        seq: 99,
        kind: 'lapse',
        text: 'The Notepad window is closed.',
      } as PresenceEvent,
    ]);
    expect(
      await stage.findByText('The Notepad window is closed.'),
    ).toBeTruthy();
    expect(stage.getByRole('button', { name: /Show again/ })).toBeTruthy();
    expect(container.querySelector('.stage-mark-group')).toBeNull();
    expect(container.querySelector('.stage-annotate')).toBeNull();
    expect(container.querySelector('.stage-badge')).toBeNull();
  });

  it("says what Row-Bot is doing in the pill, and Stop stops that conversation's run", async () => {
    const { controller, platform, commands } = harness(
      storyboard('sheet', display)
        .map((beat) => beat.event)
        .slice(0, 1),
    );
    render(
      <Surface
        controller={controller}
        platform={platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    expect(screen.getByRole('status').textContent).toContain(
      'Fix the totals in Budget.xlsx',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(commands).toEqual([['demo-conversation', 'computer_use.stop']]);
    expect(screen.getByRole('button', { name: 'Stop' })).toBeDisabled();
  });

  it('moves the pill to the bottom when Row-Bot is about to click under it', async () => {
    const { controller, platform, requests } = harness([
      {
        schema_version: 1,
        seq: 1,
        kind: 'state',
        state: 'acting',
        conversation_id: 'c',
        rect: [0, 0, 1280, 800],
      },
      {
        schema_version: 1,
        seq: 2,
        kind: 'point',
        x: 640,
        y: 40,
        rect: [600, 30, 80, 20],
      },
    ]);
    vi.stubGlobal('devicePixelRatio', 1);
    render(
      <Surface
        controller={controller}
        platform={platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    expect(requests).toContainEqual({
      action: 'stage_pill',
      side: 'bottom',
      display,
    });
    // The desktop pet hops clear of where Row-Bot acts: told once, in screen units.
    expect(
      requests.filter((request) => request.action === 'stage_target'),
    ).toEqual([{ action: 'stage_target', x: 640, y: 40 }]);
    vi.unstubAllGlobals();
  });

  it('once done, a card can be dismissed: the stage says where its buttons are', async () => {
    const { requests, stage } = stageWithPill(
      storyboard('cards', display).map((beat) => beat.event),
    );
    await vi.waitFor(() =>
      expect(stage.getByLabelText('From Outlook').textContent).toContain(
        'From Outlook · 3 notes',
      ),
    );
    const hit = requests.filter((request) => request.action === 'stage_hit');
    expect(hit.at(-1)).toMatchObject({ action: 'stage_hit' });
    expect((hit.at(-1) as { rects: number[][] }).rects).toHaveLength(3);
    fireEvent.click(stage.getByRole('button', { name: 'Dismiss Payroll' }));
    expect(stage.queryByText('Payroll')).toBeNull();
    expect(stage.getByText('Leah Ortiz')).toBeTruthy();
  });

  it('waits for the person in amber', async () => {
    const { controller, platform } = harness(
      storyboard('approval', display).map((beat) => beat.event),
    );
    render(
      <Surface
        controller={controller}
        platform={platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    expect(screen.getByRole('status').dataset.state).toBe('waiting');
    expect(screen.getByRole('status').textContent).toContain(
      'waiting for your OK',
    );
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  it('answers a plain yes-or-no from the pill, as the card answers it; a payment stays on its card', async () => {
    textRoom();
    const pending = {
      id: 'approval-1',
      source: 'conversation',
      kind: 'approval',
      title: 'Reply to Leah',
      what: 'Send',
      requested_at: '2026-12-15T00:00:00Z',
      expires_at: null,
      conversation_id: 'demo-conversation',
      task_id: null,
    };
    const view = {
      nonce: 'n-1',
      revision: 'r-1',
      question: 'Send from Outlook?',
    };
    const intent = vi.fn(async () => ({
      command_id: 'c',
      status: 'completed',
    }));
    const { controller, platform } = harness(
      storyboard('approval', display).map((beat) => beat.event),
      {
        pendingApprovals: async () => ({ items: [pending] }),
        approval: async () => view,
        intent,
      },
    );
    render(
      <Surface
        controller={controller}
        platform={platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    expect(screen.getByRole('status').textContent).toContain(
      'Send from Outlook?',
    );
    // Not in the first moment: it may have come up under a click meant for the app.
    vi.spyOn(performance, 'now').mockReturnValue(performance.now() + 600);
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await act(async () => {});
    expect(intent).toHaveBeenCalledWith(
      'approval-1',
      'approval.resolve',
      { decision: 'approve', nonce: 'n-1' },
      'r-1',
    );
    expect(screen.getByRole('button', { name: 'Approve' })).toBeDisabled();
    cleanup();

    const paying = harness(
      storyboard('approval', display).map((beat) => beat.event),
      {
        pendingApprovals: async () => ({ items: [pending] }),
        approval: async () => ({ ...view, payment: { amount: '60.00' } }),
        intent,
      },
    );
    render(
      <Surface
        controller={paying.controller}
        platform={paying.platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  /** The pill asking for an approval that says `reason`; its unseen copy measures `needs` px. */
  async function asking(reason: string, needs: number, window = 300) {
    textRoom();
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(
      needs,
    );
    vi.stubGlobal('innerHeight', window);
    const clock = vi.spyOn(performance, 'now').mockReturnValue(1000);
    const intent = vi.fn(
      (..._args: unknown[]) => new Promise<never>(() => undefined),
    );
    const approval = vi.fn(async () => ({
      nonce: 'n-1',
      revision: 'r-1',
      question: 'Send from Outlook?',
      reason,
      ...(reason.includes('cut here') && { cut: true }),
    }));
    const { controller, platform, requests } = harness(
      storyboard('approval', display).map((beat) => beat.event),
      {
        pendingApprovals: async () => ({
          items: [
            {
              id: 'approval-1',
              kind: 'approval',
              requested_at: '2026-12-15T00:00:00Z',
              conversation_id: 'demo-conversation',
            },
          ],
        }),
        approval,
        intent,
      },
    );
    render(
      <Surface
        controller={controller}
        platform={platform}
        surface="pill"
        params={params('pill')}
      />,
    );
    await act(async () => {});
    const heights = () =>
      requests
        .filter((request) => request.action === 'stage_pill')
        .map((request) => ('height' in request ? request.height : 64));
    return { intent, clock, approval, requests, heights };
  }

  it('grows to show the whole request with Approve and Deny, and goes back once answered', async () => {
    const { intent, clock, heights } = await asking('To ana@example.com', 200);
    expect(heights().at(-1)).toBe(200);
    expect(screen.getByRole('status')).toHaveTextContent('To ana@example.com');
    const approve = screen.getByRole('button', { name: 'Approve' });
    // It came up a moment ago, maybe under the pointer: this press isn't an answer.
    clock.mockReturnValue(1300);
    fireEvent.click(approve);
    expect(intent).not.toHaveBeenCalled();
    clock.mockReturnValue(1600);
    fireEvent.click(approve);
    await act(async () => {});
    expect(intent).toHaveBeenCalledWith(
      'approval-1',
      'approval.resolve',
      { decision: 'approve', nonce: 'n-1' },
      'r-1',
    );
    expect(heights().at(-1)).toBe(64);
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
  });

  it('reads what waits again when its answer was refused, and a changed request settles anew', async () => {
    const { intent, clock, approval } = await asking('To ana@example.com', 200);
    intent.mockRejectedValueOnce(new Error('changed'));
    approval.mockResolvedValue({
      nonce: 'n-2',
      revision: 'r-2',
      question: 'Send from Outlook?',
      reason: 'To everyone@example.com',
    });
    clock.mockReturnValue(1600);
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await act(async () => {});
    expect(screen.getByRole('status')).toHaveTextContent(
      'To everyone@example.com',
    );
    // The same press again, meant for what was there before.
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await act(async () => {});
    expect(intent).toHaveBeenCalledTimes(1);
    clock.mockReturnValue(2200);
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(intent).toHaveBeenLastCalledWith(
      'approval-1',
      'approval.resolve',
      { decision: 'approve', nonce: 'n-2' },
      'r-2',
    );
  });

  it('measures its request again when its width changes, and only then', async () => {
    const sizes: (() => void)[] = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(changed: ResizeObserverCallback) {
          sizes.push(() => changed([], this as unknown as ResizeObserver));
        }
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    const { requests, heights } = await asking('To ana@example.com', 200);
    const approve = () => screen.queryByRole('button', { name: 'Approve' });
    expect(approve()).toBeVisible();
    const asked = requests.length;
    // The window grew or shrank, its width the same: nothing to ask for.
    vi.stubGlobal('innerHeight', 280);
    act(() => {
      fireEvent(window, new Event('resize'));
      sizes.forEach((changed) => changed());
    });
    expect(requests).toHaveLength(asked);
    expect(approve()).toBeVisible();
    const needs = (height: number) =>
      vi
        .spyOn(HTMLElement.prototype, 'offsetHeight', 'get')
        .mockReturnValue(height);
    // Narrower, the request no longer fits: Approve is gone before anything is painted.
    needs(400);
    act(() => {
      sizes.forEach((changed) => changed());
      expect(approve()).toBeNull();
    });
    expect(heights().at(-1)).toBe(64);
    needs(200);
    act(() => sizes.forEach((changed) => changed()));
    expect(heights().at(-1)).toBe(200);
    expect(approve()).toBeVisible();
  });

  it('takes a No at once', async () => {
    const { intent } = await asking('To ana@example.com', 200);
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }));
    expect(intent).toHaveBeenCalledTimes(1);
  });

  it.each([
    [
      'it needs more than a third of the screen',
      'To ana@example.com',
      400,
      300,
    ],
    ['its window has not grown', 'To ana@example.com', 200, 64],
    [
      'the server had to cut it',
      'It says: aaa… (cut here: 20,000 characters in all)',
      200,
      300,
    ],
  ])(
    'leaves Approve to Row-Bot while %s; Deny stays',
    async (_why, reason, needs, window) => {
      const { intent } = await asking(reason, needs, window);
      expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
      expect(screen.getByRole('status')).toHaveTextContent(
        'Read it in Row-Bot to approve',
      );
      fireEvent.click(screen.getByRole('button', { name: 'Deny' }));
      expect(intent).toHaveBeenCalledTimes(1);
    },
  );
});
