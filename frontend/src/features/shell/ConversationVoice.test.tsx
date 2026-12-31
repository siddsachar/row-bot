import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import ConversationVoice from './ConversationVoice';
import { startVoiceOnOpen } from './new-chat';
import type { ClientController } from '../../api/controller';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { FakeAudio, FakeSocket, audioFrame } from '../voice/voice-test-fakes';
import {
  setWakeListener,
  wakeOpenChat,
  type WakeListener,
} from '../voice/wake-word';
const audio = { current: new FakeAudio() };
vi.mock('../voice/voice-audio', () => ({
  BrowserVoiceAudio: vi.fn(function () {
    return audio.current;
  }),
  primeVoicePlayback: vi.fn(),
}));

const scope = {
  conversationId: 'conversation-a',
  clientSessionId: 'session',
  serverEpoch: 'epoch',
  selectionKey: '1',
};
const handle = {
  conversation_id: scope.conversationId,
  server_epoch: scope.serverEpoch,
  voice_session_id: 1,
  lease_id: '11111111-1111-4111-8111-111111111111',
};
const TICKET = 'ticket-xxxxxxxxxxxxxxxxxxxxxxxxxxxx';
const live = (
  id: 'openai' | 'gemini' | 'grok',
  label: string,
  company: string,
  price: string,
  available: boolean,
) => ({
  id,
  label,
  company,
  price,
  price_checked: '22 Nov 2026',
  available,
  reason: available
    ? ('available' as const)
    : ('realtime_key_missing' as const),
});
const liveProviders = [
  live('openai', 'OpenAI Realtime', 'OpenAI', 'about $0.10 a minute', true),
  // Gemini Live sees what the person shares on camera or screen.
  {
    ...live('gemini', 'Gemini Live', 'Google', 'about $0.02 a minute', true),
    shares: true,
  },
  live('grok', 'Grok Voice', 'xAI', 'about $0.08 a minute', false),
];

function setup(
  extra: Record<string, unknown> = {},
  wrapper: typeof MemoryRouter = MemoryRouter,
) {
  audio.current = new FakeAudio();
  const sockets: FakeSocket[] = [];
  const controller = {
    startTalk: vi.fn().mockResolvedValue({
      snapshot: {
        schema_version: 2,
        handle,
        state: 'listening',
        quiesced: true,
        expires_in_ms: 1,
        transport: 'row_bot_voice',
      },
      ticket: TICKET,
      ticket_expires_in_ms: 30000,
    }),
    stopTalk: vi.fn().mockResolvedValue({}),
    talkTicket: vi
      .fn()
      .mockResolvedValue({ ticket: TICKET, expires_in_ms: 30000 }),
    openVoiceSocket: vi.fn(() => {
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket;
    }),
    startRealtime: vi.fn().mockResolvedValue({
      snapshot: {
        schema_version: 1,
        handle,
        state: 'connecting',
        quiesced: true,
        expires_in_ms: 1,
        run_id: null,
        transport: 'gemini_live',
      },
      exchange_available: false,
      ticket: TICKET,
      ticket_expires_in_ms: 30000,
    }),
    stopRealtime: vi.fn().mockResolvedValue({}),
    realtimeTicket: vi
      .fn()
      .mockResolvedValue({ ticket: TICKET, expires_in_ms: 30000 }),
    openLiveSocket: vi.fn(() => {
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket;
    }),
    realtimeExchange: vi.fn(),
  };
  const props = {
    controller: controller as unknown as ClientController,
    scope,
    available: true,
    disabled: false,
    running: false,
    context: {
      conversation_revision: '2',
      model_selection: {
        provider_id: 'fixture',
        model_ref: 'model:fixture:chat',
      },
      write_targets: [
        {
          kind: 'artifact' as const,
          binding_id: 'binding',
          resource_id: 'artifact',
          binding_revision: '3',
          resource_revision: '4',
        },
      ],
    },
    targets: ['Project sketch'],
    onBusy: vi.fn(),
    focusComposer: vi.fn(),
    ...extra,
  };
  const view = render(<ConversationVoice {...props} />, { wrapper });
  return { controller, props, view, sockets };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.clearAllMocks();
});

async function openMenu() {
  fireEvent.pointerDown(screen.getByRole('button', { name: 'Talk' }), {
    button: 0,
  });
  return screen.findAllByRole('menuitem');
}

async function tapTalk() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Talk' }));
  });
}

it('one tap starts Row-Bot Voice with the chat’s exact context and opens the bar on its socket', async () => {
  const { controller, props, sockets } = setup();
  await tapTalk();
  const [, body] = controller.startTalk.mock.calls[0];
  expect(body).toMatchObject(props.context);
  expect(body.request_id).toMatch(/^[0-9a-f-]{36}$/);
  expect(sockets).toHaveLength(1);
  await act(async () => {
    sockets[0].open();
    sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  });
  expect(sockets[0].json()[0]).toEqual({ type: 'hello', ticket: TICKET });
  expect(
    screen.getByRole('region', { name: 'Voice conversation' }),
  ).toHaveAttribute('data-state', 'listening');
  expect(
    screen.getByText(/Spoken requests can change Project sketch/),
  ).toBeVisible();
  // Typing stays possible: voice never holds the composer busy.
  expect(props.onBusy).not.toHaveBeenCalledWith(true);
});

it('a card voice asked about before a drop is pointed to until the person answers it', async () => {
  const { props, sockets, view } = setup({ waiting: new Set(['card']) });
  await tapTalk();
  await act(async () => {
    sockets[0].open();
    sockets[0].emit({ type: 'state', state: 'listening', muted: false });
    sockets[0].emit({
      type: 'approval',
      approval_id: 'card',
      voice: true,
      card: { action_label: 'workspace_move_file', question: '' },
    });
  });
  expect(screen.getByText('Say yes or no, or tap the card')).toBeVisible();
  await act(async () => sockets[0].drop());
  await act(async () => {
    sockets[1].open();
    sockets[1].emit({ type: 'state', state: 'listening', muted: false });
  });
  expect(screen.queryByText('Say yes or no, or tap the card')).toBeNull();
  expect(screen.getByText('Needs a tap on Approve')).toBeVisible();
  view.rerender(<ConversationVoice {...props} waiting={new Set()} />);
  expect(screen.queryByText('Needs a tap on Approve')).toBeNull();
});

it('type instead mutes the microphone and hands over to the composer', async () => {
  const { props, sockets } = setup();
  await tapTalk();
  await act(async () => sockets[0].open());
  fireEvent.click(screen.getByRole('button', { name: 'Type instead' }));
  expect(props.focusComposer).toHaveBeenCalled();
  expect(sockets[0].json().at(-1)).toEqual({ type: 'mute', muted: true });
  fireEvent.click(screen.getByRole('button', { name: 'Hide the keyboard' }));
  expect(sockets[0].json().at(-1)).toEqual({ type: 'mute', muted: false });
});

it('ending or leaving the chat stops the voice lease', async () => {
  const { controller, sockets, view } = setup();
  await tapTalk();
  await act(async () => sockets[0].open());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'End voice' }));
  });
  expect(controller.stopTalk).toHaveBeenCalledWith(scope, handle);
  expect(
    screen.queryByRole('region', { name: 'Voice conversation' }),
  ).toBeNull();
  await tapTalk();
  view.unmount();
  expect(controller.stopTalk).toHaveBeenCalledTimes(2);
});

it('the wake word starts Row-Bot Voice in the open chat, and waits while voice runs', async () => {
  const hold = vi.fn();
  setWakeListener({ hold } as unknown as WakeListener);
  try {
    const { controller, sockets } = setup();
    await act(async () => {
      await wakeOpenChat();
    });
    expect(controller.startTalk).toHaveBeenCalledTimes(1);
    expect(hold).toHaveBeenLastCalledWith(true);
    await act(async () => sockets[0].open());
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'End voice' }));
    });
    expect(hold).toHaveBeenLastCalledWith(false);
    expect(hold).toHaveBeenCalledTimes(2);
  } finally {
    setWakeListener(null);
  }
});

it('waits for the current reply before it can start, and a tap says so', async () => {
  const { controller } = setup({ running: true });
  const talk = screen.getByRole('button', { name: 'Talk' });
  // It can't start, but it still takes a tap: a touch screen shows no tooltip.
  expect(talk).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(talk);
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Talk starts when the current reply finishes.',
  );
  expect(controller.startTalk).not.toHaveBeenCalled();
  // The next press anywhere puts it away.
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('a Talk menu that can’t start Row-Bot Voice says why on its row', async () => {
  setup({ liveProviders, running: true });
  const [first] = await openMenu();
  expect(first).toHaveTextContent(
    'Talk with Row-BotTalk starts when the current reply finishes.',
  );
  expect(first).toHaveAttribute('aria-disabled', 'true');
});

it('the Talk menu lists each ready Live voice in one short line, and folds the rest into one row (R28)', async () => {
  setup({ liveProviders }, ({ children }) => (
    <MemoryRouter>
      <Routes>
        <Route
          path="*"
          element={
            <>
              {children}
              <Place />
            </>
          }
        />
      </Routes>
    </MemoryRouter>
  ));
  const items = await openMenu();
  expect(items.map((item) => item.textContent)).toEqual([
    'Talk with Row-BotRow-Bot Voice, with this chat’s model',
    'OpenAI RealtimeLive voice · about $0.10 a minute',
    'Gemini LiveLive voice · about $0.02 a minute',
    'Add a Live voiceGrok Voice needs your xAI API key',
  ]);
  fireEvent.click(items[3]);
  expect(screen.getByRole('status', { name: 'Place' })).toHaveTextContent(
    '/settings/models#providers-api',
  );
});

it('names every voice still waiting for a key in the one Add row', async () => {
  setup({
    liveProviders: liveProviders.map((provider) => ({
      ...provider,
      available: provider.id === 'openai',
    })),
  });
  const items = await openMenu();
  expect(items.at(-1)).toHaveTextContent(
    'Add a Live voiceGemini Live and Grok Voice need an API key',
  );
});

it('says everything that leaves the device before first use, then Live voice runs in the voice bar', async () => {
  const { controller, sockets } = setup({ liveProviders });
  fireEvent.click((await openMenu())[2]);
  expect(
    screen.getByText(
      'Your voice, this chat’s recent messages, the agent profile’s name, a few related memories and what you share on camera or screen go to Google while you talk. About $0.02 a minute, from Google’s published prices (22 Nov 2026), billed to your Google key.',
    ),
  ).toBeVisible();
  // No Talk tooltip over the open disclosure.
  expect(screen.getByRole('button', { name: 'Talk' })).not.toHaveAttribute(
    'aria-description',
  );
  expect(controller.startRealtime).not.toHaveBeenCalled();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start Gemini Live' }));
  });
  const [, body] = controller.startRealtime.mock.calls[0];
  expect(body.live_provider).toBe('gemini');
  expect(controller.startTalk).not.toHaveBeenCalled();
  // The page speaks only to Row-Bot: its own socket, with the ticket.
  expect(sockets).toHaveLength(1);
  await act(async () => {
    sockets[0].open();
    sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
    sockets[0].emit({ type: 'caption', role: 'user', text: 'Good morning' });
    sockets[0].emit(audioFrame(1));
  });
  expect(sockets[0].json()[0]).toEqual({ type: 'hello', ticket: TICKET });
  expect(screen.getByText('Gemini Live · Listening')).toBeVisible();
  expect(screen.getByText('Good morning')).toBeVisible();
  expect(audio.current.played).toEqual([1]);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'End voice' }));
  });
  expect(controller.stopRealtime).toHaveBeenCalledWith(scope, handle);
  // Read once: the next start goes straight to the bar.
  fireEvent.click((await openMenu())[2]);
  await act(async () => undefined);
  expect(controller.startRealtime).toHaveBeenCalledTimes(2);
});

it('a Live call that reached its limit says so plainly and starts again on one press', async () => {
  const { controller, sockets } = setup({ liveProviders });
  // Voice is let go of before it starts again.
  let stopped!: () => void;
  controller.stopRealtime.mockReturnValue(
    new Promise<void>((resolve) => (stopped = resolve)),
  );
  fireEvent.click((await openMenu())[2]);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start Gemini Live' }));
  });
  await act(async () => {
    sockets[0].open();
    sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  });
  expect(screen.queryByRole('button', { name: 'Start again' })).toBeNull();
  await act(async () =>
    sockets[0].emit({ type: 'ended', code: 'voice_quiet', minutes: 5 }),
  );
  expect(screen.getByText('Gemini Live · Voice ended')).toBeVisible();
  expect(
    screen.getByText(
      'Live voice stopped after 5 quiet minutes. Start it again to go on talking.',
    ),
  ).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
  });
  expect(controller.startRealtime).toHaveBeenCalledTimes(1);
  await act(async () => stopped());
  expect(controller.startRealtime).toHaveBeenCalledTimes(2);
  expect(controller.startRealtime.mock.calls[1][1].live_provider).toBe(
    'gemini',
  );
  await act(async () => {
    sockets[1].open();
    sockets[1].emit({ type: 'ready', output_sample_rate: 24000 });
  });
  expect(screen.getByText('Gemini Live · Listening')).toBeVisible();
});

it('an incognito chat’s disclosure leaves out memories, which it does not send', async () => {
  setup({ liveProviders, incognito: true });
  fireEvent.click((await openMenu())[1]);
  expect(
    screen.getByText(
      /^Your voice, this chat’s recent messages and the agent profile’s name go to OpenAI while you talk\./,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/related memories/)).toBeNull();
});

it('a chat opened from Home’s Talk starts voice once, when it can (D3)', async () => {
  startVoiceOnOpen(scope.conversationId, 'talk');
  const first = setup({ available: false, context: null });
  expect(first.controller.startTalk).not.toHaveBeenCalled();
  await act(async () =>
    first.view.rerender(<ConversationVoice {...first.props} available />),
  );
  expect(first.controller.startTalk).not.toHaveBeenCalled();
  cleanup();
  const second = setup();
  await act(async () => undefined);
  expect(second.controller.startTalk).toHaveBeenCalledTimes(1);
  cleanup();
  const third = setup();
  await act(async () => undefined);
  expect(third.controller.startTalk).not.toHaveBeenCalled();
});

function Place() {
  const place = useLocation();
  return <output aria-label="Place">{place.pathname + place.hash}</output>;
}

/** Talk in an app with pages, so a fix can open its setting. */
function setupInApp(extra: Record<string, unknown> = {}) {
  const runtime = {
    controller: {} as ClientController,
    platform: {} as ClientPlatform,
  };
  return setup(extra, ({ children }) => (
    <RuntimeContext.Provider value={runtime}>
      <MemoryRouter>
        <Routes>
          <Route
            path="*"
            element={
              <>
                {children}
                <Place />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </RuntimeContext.Provider>
  ));
}

const refuseTalk = (
  controller: ReturnType<typeof setup>['controller'],
  code: string,
) =>
  controller.startTalk.mockRejectedValueOnce(
    Object.assign(new Error('conflict'), { status: 409, code }),
  );

it('Talk before a speech model is set up says what to set up and opens Voice settings (R26)', async () => {
  const { controller } = setupInApp();
  controller.startTalk.mockRejectedValueOnce(
    Object.assign(new Error('conflict'), {
      status: 409,
      code: 'whisper_model_missing',
    }),
  );
  await tapTalk();
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent(
    'Row-Bot needs a speech model to hear you. Set one up in Voice settings.',
  );
  expect(alert).not.toHaveTextContent('Voice stopped working');
  fireEvent.click(screen.getByRole('button', { name: 'Open Voice settings' }));
  expect(screen.getByRole('status', { name: 'Place' })).toHaveTextContent(
    '/settings/voice#voice-setup',
  );
});

it('a voice failure with no setting to fix it offers no button', async () => {
  const { controller } = setup();
  controller.startTalk.mockRejectedValueOnce(
    Object.assign(new Error('gone'), { status: 500, code: 'internal_error' }),
  );
  await tapTalk();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Voice stopped working. End it and start again.',
  );
  expect(screen.queryByRole('button', { name: /^Open / })).toBeNull();
});

it('Talk without the voice it answers in says so, and opens the set-up (5.5.2 T31)', async () => {
  const { controller } = setupInApp();
  refuseTalk(controller, 'kokoro_model_missing');
  await tapTalk();
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent(
    'Row-Bot needs the Kokoro voice to answer you. Set it up in Voice settings.',
  );
  expect(alert).not.toHaveTextContent('Voice stopped working');
  fireEvent.pointerDown(
    screen.getByRole('button', { name: 'Open Voice settings' }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Open Voice settings' }));
  expect(screen.getByRole('status', { name: 'Place' })).toHaveTextContent(
    '/settings/voice#voice-setup',
  );
});

it('every other model Talk can miss is named too, with its setting', async () => {
  const { controller } = setupInApp();
  refuseTalk(controller, 'speech_model_missing');
  await tapTalk();
  expect(screen.getByRole('alert')).toHaveTextContent(
    /The speech model Talk listens with isn't downloaded/,
  );
  expect(
    screen.getByRole('button', { name: 'Open Voice settings' }),
  ).toBeVisible();
});

it('what stopped Talk goes at the next press or key, so Dictate’s own line shows (5.5.2 T31)', async () => {
  const { controller } = setupInApp();
  refuseTalk(controller, 'kokoro_model_missing');
  await tapTalk();
  fireEvent.keyDown(document.body, { key: 'Tab' });
  expect(screen.getByRole('alert')).toBeVisible();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('alert')).toBeNull();

  refuseTalk(controller, 'kokoro_model_missing');
  await tapTalk();
  expect(screen.getByRole('alert')).toBeVisible();
  fireEvent.keyDown(document.body, { key: 'Enter' });
  expect(screen.queryByRole('alert')).toBeNull();
});

it('Talk that still needs a model isn’t offered as ready, and starts once it is there (5.5.2 T31)', async () => {
  const needs =
    'Row-Bot needs the Kokoro voice to answer you. Set it up in Voice settings.';
  const { controller } = setupInApp({ needs: 'kokoro_model_missing' });
  expect(screen.getByRole('button', { name: 'Talk' })).toHaveAttribute(
    'title',
    needs,
  );
  refuseTalk(controller, 'kokoro_model_missing');
  await tapTalk();
  expect(screen.getByRole('alert')).toHaveTextContent(needs);
  // Installed since: the server answers, not what was read when the chat opened.
  await tapTalk();
  expect(
    screen.getByRole('region', { name: 'Voice conversation' }),
  ).toBeVisible();
});

it('the Talk menu says what Talk needs, and Live voice still starts', async () => {
  setup({
    needs: 'kokoro_model_missing',
    liveProviders,
  });
  await openMenu();
  expect(
    screen.getByRole('menuitem', { name: /Talk with Row-Bot/ }),
  ).toHaveTextContent(/needs the Kokoro voice/);
  expect(
    screen.getByRole('menuitem', { name: /Gemini Live/ }),
  ).not.toHaveAttribute('aria-disabled');
});

it('is drawn disabled while its chat opens, with no reason it does not have yet', async () => {
  const { controller } = setup({ opening: true, context: undefined });
  const talk = screen.getByRole('button', { name: 'Talk' });
  expect(talk).toBeDisabled();
  expect(talk).not.toHaveAttribute('title');
  expect(talk).not.toHaveAttribute('aria-disabled');
  fireEvent.click(talk);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(controller.startTalk).not.toHaveBeenCalled();
  cleanup();
  // With Live voices too: the menu does not open meanwhile.
  setup({ liveProviders, opening: true, context: undefined });
  expect(screen.getByRole('button', { name: 'Talk' })).toBeDisabled();
});
