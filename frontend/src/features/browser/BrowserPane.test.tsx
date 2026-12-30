import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  BrowserFrame,
  BrowserInputEvent,
  BrowserLiveSize,
  BrowserPaneState,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import BrowserPane from './BrowserPane';
import { actingWords } from './acting-words';
import { BrowserStep } from './BrowserThumbnail';

const PAGE: BrowserPaneState = {
  schema_version: 1,
  conversation_id: 'conversation-a',
  status: 'running',
  acting: '',
  waiting: '',
  url: 'https://www.homeserve.co.uk/claim/1',
  title: 'Make a claim',
  site: 'homeserve.co.uk',
  loading: false,
  sign_in: '',
  recording: false,
  tabs: [
    {
      id: 't1',
      title: 'Make a claim',
      url: 'https://www.homeserve.co.uk/claim/1',
      active: true,
    },
  ],
  revision: 3,
};
const FRAME: BrowserFrame = {
  seq: 1,
  css_width: 1280,
  css_height: 800,
  image_base64: '/9j/4AAQSkZJRg==',
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const DONE = [{ label: 'Done', recommended: true }, { label: "I can't" }];

function setup(
  state: Partial<BrowserPaneState> | null,
  {
    frame = FRAME,
    running = false,
    asked = false,
    options = DONE,
    next,
  }: {
    frame?: BrowserFrame | null;
    running?: boolean;
    asked?: boolean;
    options?: { label: string; recommended?: boolean }[];
    /** What the page's state becomes later. */
    next?: Promise<Partial<BrowserPaneState>>;
  } = {},
) {
  const sent: BrowserInputEvent[][] = [];
  const snapshot = {
    status: 'ready',
    conversation: { id: 'conversation-a', revision: '7', title: 'Plumber' },
    projection: asked
      ? {
          generation: {
            quiesced: true,
            can_stop: true,
            status: 'waiting_approval',
            approval_id: 'approval-1',
          },
        }
      : running
        ? { generation: { quiesced: false, can_stop: true, status: 'running' } }
        : undefined,
    activity: asked
      ? [
          {
            event: {
              type: 'approval.required',
              payload: {
                status: 'waiting_approval',
                approval_id: 'approval-1',
                questions: [
                  {
                    header: 'Sign in',
                    question:
                      'Sign in to ChatGPT in the browser, then press Done.',
                    options,
                  },
                ],
              },
            },
          },
        ]
      : [],
  };
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => snapshot,
    browserLive: vi.fn(async function* (
      _conversation: string,
      _view: string,
      _size: BrowserLiveSize,
      signal: AbortSignal,
    ) {
      if (state) yield { state: { ...PAGE, ...state } };
      if (frame) yield { frame };
      if (next) yield { state: { ...PAGE, ...(await next) } };
      await new Promise((resolve) => signal.addEventListener('abort', resolve));
    }),
    browserAction: vi.fn(async () => ({ ...PAGE, ...state })),
    browserInput: vi.fn(async (_c: string, events: BrowserInputEvent[]) => {
      sent.push(events);
      return {
        status: 'ok',
        copied: events.some((event) => event.type === 'copy')
          ? 'ABCD-1234'
          : '',
      };
    }),
    intent: vi.fn(async () => ({})),
    approval: vi.fn(async () => ({
      nonce: 'n'.repeat(40),
      revision: '0',
      questions: [
        {
          header: 'Sign in',
          question: 'Sign in to ChatGPT in the browser, then press Done.',
          options,
        },
      ],
    })),
    pendingApprovals: vi.fn(async () => ({ items: [] })),
    browserLocalAddresses: vi.fn(),
    removeBrowserLocalAddress: vi.fn(),
    startBrowserDemo: vi.fn(async () => ({
      conversation_id: 'conversation-a',
      demo: null,
    })),
    browserDemo: vi.fn(async () => ({
      conversation_id: 'conversation-a',
      demo: null,
    })),
  } as unknown as ClientController & {
    browserAction: ReturnType<typeof vi.fn>;
    browserInput: ReturnType<typeof vi.fn>;
    intent: ReturnType<typeof vi.fn>;
    browserLive: ReturnType<typeof vi.fn>;
    approval: ReturnType<typeof vi.fn>;
  };
  const platform = {
    managedWindow: vi.fn(async () => ({ status: 'ok' })),
    readClipboard: vi.fn(async () => ({ status: 'ok', value: 'WXYZ-9876' })),
  } as unknown as ClientPlatform & {
    managedWindow: ReturnType<typeof vi.fn>;
    readClipboard: ReturnType<typeof vi.fn>;
  };
  render(
    <RuntimeContext.Provider value={{ controller, platform }}>
      <OverlayProvider>
        <BrowserPane conversationId="conversation-a" />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return { controller, platform, sent };
}

it('shows the live page with the address, and plain words for what Row-Bot is doing', async () => {
  const { controller } = setup(
    { acting: 'Clicking button "Next"' },
    { running: true },
  );
  expect(
    await screen.findByRole('img', { name: 'Live page: Make a claim' }),
  ).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Address' })).toHaveValue(
    'https://www.homeserve.co.uk/claim/1',
  );
  expect(await screen.findByText('Row-Bot: Clicking "Next"')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Stop' }));
  expect(controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.stop',
    {},
    '7',
  );
  // One shared page: nothing to take or give back.
  expect(screen.queryByRole('button', { name: 'Take control' })).toBeNull();
});

it('gives the page the pane’s size, and the new size once a resize settles', async () => {
  let resized: ResizeObserverCallback = () => {};
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: ResizeObserverCallback) {
        resized = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  let area = { width: 420, height: 700 };
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: HTMLElement) {
      return (
        this.classList.contains('browser-viewport')
          ? { ...area, top: 0, left: 0, right: area.width, bottom: area.height }
          : { width: 0, height: 0, top: 0, left: 0, right: 0, bottom: 0 }
      ) as DOMRect;
    },
  );
  vi.stubGlobal('devicePixelRatio', 2);
  const { controller } = setup({});
  await screen.findByRole('img', { name: 'Live page: Make a claim' });
  // Measured before it first connects: one connection, at the pane's size.
  expect(controller.browserLive).toHaveBeenCalledTimes(1);
  expect(controller.browserLive.mock.calls[0][2]).toEqual({
    width: 420,
    height: 700,
    scale: 2,
  });
  // Docked → phone (or a drag): the page follows once the size settles.
  area = { width: 390, height: 780 };
  act(() => resized([], {} as ResizeObserver));
  await waitFor(() =>
    expect(controller.browserLive).toHaveBeenLastCalledWith(
      'conversation-a',
      'pane',
      { width: 390, height: 780, scale: 2 },
      expect.any(AbortSignal),
    ),
  );
  expect(controller.browserLive).toHaveBeenCalledTimes(2);
});

it('says plainly that the person signs in on the page, with nothing to take over', async () => {
  setup({ sign_in: 'password' });
  expect(await screen.findByText('Sign in here.')).toBeVisible();
  expect(screen.getByText(/click the page and sign in/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Take control' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Give back' })).toBeNull();
});

it('when Row-Bot asks for something on the page, Done above it answers', async () => {
  const { controller } = setup({ sign_in: 'password' }, { asked: true });
  expect(await screen.findByText('Row-Bot is waiting for you.')).toBeVisible();
  expect(
    screen.getByText('Sign in to ChatGPT in the browser, then press Done.'),
  ).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Done' }));
  await waitFor(() =>
    expect(controller.intent).toHaveBeenCalledWith(
      'approval-1',
      'approval.resolve',
      {
        decision: 'approve',
        nonce: 'n'.repeat(40),
        answers: [{ choices: [0] }],
      },
      '0',
    ),
  );
});

it('with no option recommended, offers each alike, so none is picked for the person', async () => {
  const { controller } = setup(
    { sign_in: 'password' },
    {
      asked: true,
      options: [
        { label: 'My Claude (your Claude plan) sign-in' },
        { label: 'None' },
      ],
    },
  );
  expect(await screen.findByText('Row-Bot is waiting for you.')).toBeVisible();
  const status = screen
    .getByText('Row-Bot is waiting for you.')
    .closest('[role="status"]') as HTMLElement;
  const buttons = within(status).getAllByRole('button');
  expect(buttons.map((button) => button.textContent)).toEqual([
    'My Claude (your Claude plan) sign-in',
    'None',
  ]);
  await userEvent.click(within(status).getByRole('button', { name: 'None' }));
  await waitFor(() =>
    expect(controller.intent).toHaveBeenCalledWith(
      'approval-1',
      'approval.resolve',
      expect.objectContaining({ answers: [{ choices: [1] }] }),
      '0',
    ),
  );
});

it('Ctrl+C copies the page’s selection to the clipboard', async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const { sent } = setup({});
  await screen.findByRole('img', { name: 'Live page: Make a claim' });
  const keys = screen.getByRole('textbox', { name: /Type into the page/ });
  fireEvent.keyDown(keys, { key: 'c', ctrlKey: true });
  fireEvent.keyUp(keys, { key: 'c', ctrlKey: true });
  await waitFor(() => expect(writeText).toHaveBeenCalledWith('ABCD-1234'));
  expect(await screen.findByText('Copied')).toBeVisible();
  // The copy is read from the page, never sent to it as keys.
  expect(sent.flat()).toEqual([{ type: 'copy' }]);
});

it('a paste reaches the page as its own paste, from the keyboard or the menu', async () => {
  const { sent, platform } = setup({});
  await screen.findByRole('img', { name: 'Live page: Make a claim' });
  const keys = screen.getByRole('textbox', { name: /Type into the page/ });
  fireEvent.paste(keys, {
    clipboardData: { getData: () => 'ABCD-1234' },
  });
  await waitFor(() =>
    expect(sent.flat()).toContainEqual({ type: 'paste', text: 'ABCD-1234' }),
  );

  await userEvent.click(
    screen.getByRole('button', { name: 'More browser actions' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', { name: 'Paste into the page' }),
  );
  await waitFor(() =>
    expect(sent.flat()).toContainEqual({ type: 'paste', text: 'WXYZ-9876' }),
  );

  platform.readClipboard.mockResolvedValueOnce({
    status: 'unavailable',
    message: '',
  });
  await userEvent.click(
    screen.getByRole('button', { name: 'More browser actions' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', { name: 'Paste into the page' }),
  );
  expect(await screen.findByText(/couldn't read the clipboard/)).toBeVisible();
});

it('a crash says so and restarts on one click', async () => {
  const { controller } = setup(
    { status: 'crashed', tabs: [] },
    { frame: null },
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "Row-Bot's browser stopped. Restart it?",
  );
  await userEvent.click(screen.getByRole('button', { name: 'Restart' }));
  expect(controller.browserAction).toHaveBeenCalledWith('conversation-a', {
    action: 'restart',
  });
});

it('with nothing open it says what will show here and the address bar opens a page', async () => {
  const { controller } = setup(
    { status: 'stopped', tabs: [], url: '', title: '', site: '' },
    { frame: null },
  );
  expect(await screen.findByText('Nothing open yet')).toBeVisible();
  const address = screen.getByRole('textbox', { name: 'Address' });
  await userEvent.type(address, 'homeserve.co.uk{Enter}');
  expect(controller.browserAction).toHaveBeenCalledWith('conversation-a', {
    action: 'navigate',
    url: 'homeserve.co.uk',
  });
});

it('the person clicks and types into the page in its own CSS pixels', async () => {
  const { sent } = setup({});
  const picture = await screen.findByRole('img', {
    name: 'Live page: Make a claim',
  });
  vi.spyOn(picture, 'getBoundingClientRect').mockReturnValue({
    left: 100,
    top: 50,
    width: 640,
    height: 400,
    right: 740,
    bottom: 450,
    x: 100,
    y: 50,
    toJSON: () => ({}),
  });
  const viewport = picture.parentElement!;
  fireEvent.pointerDown(viewport, {
    clientX: 420,
    clientY: 250,
    button: 0,
    pointerType: 'mouse',
    detail: 1,
  });
  fireEvent.pointerUp(viewport, {
    clientX: 420,
    clientY: 250,
    button: 0,
    pointerType: 'mouse',
    detail: 1,
  });
  const keys = screen.getByRole('textbox', { name: /Type into the page/ });
  fireEvent.keyDown(keys, { key: 'a' });
  fireEvent.keyUp(keys, { key: 'a' });
  await waitFor(() =>
    expect(sent.flat()).toEqual([
      {
        type: 'mouse',
        action: 'down',
        x: 640,
        y: 400,
        button: 'left',
        clicks: 1,
      },
      {
        type: 'mouse',
        action: 'up',
        x: 640,
        y: 400,
        button: 'left',
        clicks: 1,
      },
      { type: 'key', action: 'down', key: 'a' },
      { type: 'key', action: 'up', key: 'a' },
    ]),
  );
});

it('pops out to its own window in the desktop app', async () => {
  const { platform } = setup({});
  await userEvent.click(await screen.findByRole('button', { name: 'Pop out' }));
  expect(platform.managedWindow).toHaveBeenCalledWith(
    '/app-v2/browser/conversation-a',
  );
});

it('shows the conversation’s tabs when there are several', async () => {
  const { controller } = setup({
    tabs: [
      {
        id: 't1',
        title: 'Make a claim',
        url: 'https://a.example/',
        active: false,
      },
      {
        id: 't2',
        title: 'Your engineer',
        url: 'https://a.example/e',
        active: true,
      },
    ],
  });
  const tab = await screen.findByRole('tab', { name: 'Make a claim' });
  expect(screen.getByRole('tab', { name: 'Your engineer' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await userEvent.click(tab);
  expect(controller.browserAction).toHaveBeenCalledWith('conversation-a', {
    action: 'switch_tab',
    tab: 't1',
  });
});

it('the chat’s live step names the site and opens the pane', async () => {
  const onOpen = vi.fn();
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({ status: 'ready' }),
    browserLive: async function* (
      _c: string,
      _v: string,
      _s: BrowserLiveSize,
      signal: AbortSignal,
    ) {
      yield { state: { ...PAGE, acting: 'Typing into textbox "Details"' } };
      yield { frame: FRAME };
      await new Promise((resolve) => signal.addEventListener('abort', resolve));
    },
  } as unknown as ClientController;
  await act(async () => {
    render(
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform }}
      >
        <BrowserStep conversationId="conversation-a" onOpen={onOpen} />
      </RuntimeContext.Provider>,
    );
  });
  expect(await screen.findByText(/Using the browser/)).toHaveTextContent(
    'Using the browser · homeserve.co.uk',
  );
  expect(screen.getByText('Typing into "Details"')).toBeVisible();
  await userEvent.click(
    screen.getByRole('button', { name: 'Open the browser: homeserve.co.uk' }),
  );
  expect(onOpen).toHaveBeenCalled();
});

it('Show Row-Bot how starts from the toolbar once a page is open, and waits while Row-Bot acts', async () => {
  const { controller } = setup({});
  const start = await screen.findByRole('button', {
    name: /^Show Row-Bot how/,
  });
  await userEvent.click(start);
  expect(
    (controller as unknown as { startBrowserDemo: ReturnType<typeof vi.fn> })
      .startBrowserDemo,
  ).toHaveBeenCalledWith('conversation-a');
});

it('Show Row-Bot how is disabled with its reason while Row-Bot is mid-step', async () => {
  setup({ acting: 'Clicking button "Next"' }, { running: true });
  expect(
    await screen.findByRole('button', {
      name: 'Wait for Row-Bot to finish in the browser',
    }),
  ).toBeDisabled();
});

it('while a demo records, the pane says so in place of its status line', async () => {
  setup({
    demo: {
      id: 'a'.repeat(32),
      status: 'recording',
      ended: '',
      steps: 3,
      elapsed_seconds: 5,
    },
  });
  expect(
    await screen.findByRole('status', { name: 'Show Row-Bot how' }),
  ).toHaveTextContent('Showing Row-Bot how 3 steps · 0:05');
  expect(
    screen.queryByRole('button', { name: /^Show Row-Bot how/ }),
  ).toBeNull();
  expect(screen.getByRole('button', { name: 'Done' })).toBeVisible();
});

it('reads Row-Bot’s action words without control roles', () => {
  expect(actingWords('Clicking button "Confirm and pay £60"')).toBe(
    'Clicking "Confirm and pay £60"',
  );
  expect(actingWords('Opening https://example.com')).toBe(
    'Opening https://example.com',
  );
});

it('rings the control Row-Bot is about to use, as Buddy does on the desktop, only while it acts', async () => {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(400);
  setup(
    { acting: 'Clicking button "Next"', target: [400, 300, 96, 32] },
    { running: true },
  );
  await screen.findByRole('img', { name: 'Live page: Make a claim' });
  // The page is 1280 CSS pixels wide, shown at 640: half size.
  const ring = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('.browser-aim');
    expect(found).not.toBeNull();
    return found!;
  });
  expect([
    ring.style.left,
    ring.style.top,
    ring.style.width,
    ring.style.height,
  ]).toEqual(['200px', '150px', '48px', '16px']);
  expect(ring).not.toHaveAttribute('data-leaving');
  expect(ring).not.toHaveAttribute('data-leaving');
  cleanup();
  setup({ target: [400, 300, 96, 32] });
  await screen.findByRole('img', { name: 'Live page: Make a claim' });
  expect(document.querySelector('.browser-aim')).toBeNull();
});

it('keeps the ring a moment after a quick step, fading, then takes it away', async () => {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(400);
  let done: (state: Partial<BrowserPaneState>) => void = () => {};
  setup(
    { acting: 'Clicking button "Next"', target: [400, 300, 96, 32] },
    { running: true, next: new Promise((resolve) => (done = resolve)) },
  );
  const ring = () => document.querySelector<HTMLElement>('.browser-aim');
  await waitFor(() => expect(ring()).not.toBeNull());
  done({ acting: '', target: null });
  await waitFor(() => expect(ring()).toHaveAttribute('data-leaving'));
  expect(ring()!.style.left).toBe('200px');
  await waitFor(() => expect(ring()).toBeNull(), { timeout: 2500 });
});
