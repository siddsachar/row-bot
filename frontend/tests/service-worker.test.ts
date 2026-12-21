import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it, vi } from 'vitest';

// The real public/service-worker.js, run against a fake worker scope.
const source = readFileSync(resolve('public/service-worker.js'), 'utf8');
const ORIGIN = 'https://row-bot.example';

type Listener = (event: Record<string, unknown>) => void;

function worker(
  windows: Array<Record<string, unknown>> = [],
  network: { caches?: unknown; fetch?: unknown } = {},
) {
  const listeners = new Map<string, Listener>();
  const scope = {
    location: new URL(`${ORIGIN}/app-v2/service-worker.js`),
    addEventListener: (type: string, listener: Listener) =>
      listeners.set(type, listener),
    registration: { showNotification: vi.fn().mockResolvedValue(undefined) },
    skipWaiting: vi.fn().mockResolvedValue(undefined),
    clients: {
      matchAll: vi.fn().mockResolvedValue(windows),
      openWindow: vi.fn().mockResolvedValue(null),
      claim: vi.fn().mockResolvedValue(undefined),
    },
  };
  new Function('self', 'caches', 'fetch', 'Response', 'URL', source)(
    scope,
    network.caches ?? {},
    network.fetch ?? vi.fn(),
    Response,
    URL,
  );
  return {
    scope,
    async fire(type: string, event: Record<string, unknown>) {
      let waited: Promise<unknown> = Promise.resolve();
      listeners.get(type)!({
        ...event,
        waitUntil: (promise: Promise<unknown>) => {
          waited = promise;
        },
      });
      await waited;
    },
    /** The answer the worker gives a page's request for an image, a script... */
    answer(path: string, destination: RequestDestination = 'image') {
      let answer: Promise<Response> | undefined;
      const waits: Promise<unknown>[] = [];
      const request = new Request(`${ORIGIN}${path}`);
      Object.defineProperty(request, 'destination', { value: destination });
      listeners.get('fetch')!({
        request,
        respondWith: (promise: Promise<Response>) => (answer = promise),
        waitUntil: (promise: Promise<unknown>) => waits.push(promise),
      });
      return { answer, settled: () => Promise.all(waits) };
    },
  };
}

const pushOf = (value: unknown) => ({
  data: value === undefined ? null : { json: () => value },
});

it('shows the title and line a push carries, and keeps the place it is about', async () => {
  const sw = worker();
  await sw.fire(
    'push',
    pushOf({
      title: 'Approval needed',
      body: 'Send email to Sam?',
      path: '/app-v2/conversations/chat-1',
    }),
  );
  expect(sw.scope.registration.showNotification).toHaveBeenCalledWith(
    'Approval needed',
    expect.objectContaining({
      body: 'Send email to Sam?',
      tag: 'row-bot:/app-v2/conversations/chat-1',
      data: { path: '/app-v2/conversations/chat-1' },
    }),
  );
});

it('falls back to the generic words for a push with nothing readable in it', async () => {
  for (const event of [
    pushOf(undefined),
    { data: { json: () => JSON.parse('not json') } },
    pushOf({ title: '  ', body: 'ignored' }),
  ]) {
    const sw = worker();
    await sw.fire('push', event);
    expect(sw.scope.registration.showNotification).toHaveBeenCalledWith(
      'Row-Bot',
      expect.objectContaining({
        body: 'Row-Bot is waiting for you.',
        data: { path: '/app-v2/' },
      }),
    );
  }
});

it('keeps text short and never opens a place outside Row-Bot', async () => {
  const sw = worker();
  await sw.fire(
    'push',
    pushOf({
      title: 'T'.repeat(200),
      body: 'B'.repeat(500),
      path: 'https://elsewhere.example/app-v2/',
    }),
  );
  const [title, options] = sw.scope.registration.showNotification.mock
    .calls[0] as [string, { body: string; data: { path: string } }];
  expect(title).toHaveLength(60);
  expect(options.body).toHaveLength(120);
  expect(options.data.path).toBe('/app-v2/');
});

it('opens the place in a new window, or takes an open Row-Bot window there', async () => {
  const notification = (path: string) => ({
    notification: { close: vi.fn(), data: { path } },
  });
  const fresh = worker();
  await fresh.fire(
    'notificationclick',
    notification('/app-v2/conversations/chat-1'),
  );
  expect(fresh.scope.clients.openWindow).toHaveBeenCalledWith(
    `${ORIGIN}/app-v2/conversations/chat-1`,
  );

  const open = {
    url: `${ORIGIN}/app-v2/`,
    focus: vi.fn(),
    navigate: vi.fn().mockResolvedValue(null),
  };
  open.focus.mockResolvedValue(open);
  const running = worker([open]);
  await running.fire(
    'notificationclick',
    notification('/app-v2/conversations/chat-1'),
  );
  expect(open.focus).toHaveBeenCalled();
  expect(open.navigate).toHaveBeenCalledWith(
    `${ORIGIN}/app-v2/conversations/chat-1`,
  );
  expect(running.scope.clients.openWindow).not.toHaveBeenCalled();
});

it('answers an asset from the network when the cache cannot keep or give it', async () => {
  const asset = '/app-v2/assets/row_bot_glyph_256-BsGsrqiK.png';
  const served = () =>
    new Response('png', {
      headers: { 'Cache-Control': 'public, max-age=31536000, immutable' },
    });
  const failing = new Error('The cache is unavailable');
  for (const caches of [
    // A copy that can't be written.
    {
      open: async () => ({
        match: async () => undefined,
        put: () => Promise.reject(failing),
      }),
    },
    // A cache that can't be read, or opened at all.
    { open: async () => ({ match: () => Promise.reject(failing) }) },
    { open: () => Promise.reject(failing) },
  ]) {
    const sw = worker([], { caches, fetch: vi.fn(async () => served()) });
    const { answer, settled } = sw.answer(asset);
    await expect(answer!.then((response) => response.text())).resolves.toBe(
      'png',
    );
    await expect(settled()).resolves.toBeDefined();
  }
});

it('keeps a copy of an immutable asset and answers from it next time', async () => {
  const kept = new Map<string, Response>();
  const caches = {
    open: async () => ({
      match: async (request: Request) => kept.get(request.url)?.clone(),
      put: async (request: Request, response: Response) => {
        kept.set(request.url, response);
      },
    }),
  };
  // What a browser gives for its own origin.
  const fetch = vi.fn(async () =>
    Object.defineProperty(
      new Response('css', {
        headers: { 'Cache-Control': 'public, max-age=31536000, immutable' },
      }),
      'type',
      { value: 'basic' },
    ),
  );
  const sw = worker([], { caches, fetch });
  const first = sw.answer('/app-v2/assets/index-ChxOOusl.css');
  await expect(first.answer!.then((response) => response.text())).resolves.toBe(
    'css',
  );
  await first.settled();
  const again = sw.answer('/app-v2/assets/index-ChxOOusl.css');
  await expect(again.answer!.then((response) => response.text())).resolves.toBe(
    'css',
  );
  expect(fetch).toHaveBeenCalledTimes(1);
});

it('answers an asset the network could not give as unavailable, typed as the page asked for it', async () => {
  const caches = { open: async () => ({ match: async () => undefined }) };
  const failing = (error: Error) => () => vi.fn(() => Promise.reject(error));
  // Firefox fails the downloads of a page being left as it fails them without
  // a network; neither is an error of the worker's.
  for (const fetch of [
    failing(new TypeError('NetworkError when attempting to fetch')),
    failing(new DOMException('The page was left', 'AbortError')),
  ])
    for (const [path, destination, type] of [
      ['/app-v2/assets/row_bot_glyph_256-BsGsrqiK.png', 'image', null],
      [
        '/app-v2/assets/SettingsSnapshotPanels-CU70-Z6O.js',
        'script',
        'text/javascript',
      ],
      ['/app-v2/assets/index-ChxOOusl.css', 'style', 'text/css'],
    ] as const) {
      const sw = worker([], { caches, fetch: fetch() });
      const response = await sw.answer(path, destination).answer!;
      expect(response.status).toBe(503);
      expect(response.headers.get('Cache-Control')).toBe('no-store');
      if (type) expect(response.headers.get('Content-Type')).toBe(type);
    }
});

it('answers once the whole asset is here, and a download cut off half-way as unavailable', async () => {
  const caches = { open: async () => ({ match: async () => undefined }) };
  let send!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start: (controller) => {
      send = controller;
    },
  });
  const sw = worker([], {
    caches,
    fetch: vi.fn(async () => new Response(body, { status: 200 })),
  });
  let answered = false;
  const { answer } = sw.answer('/app-v2/assets/index-ChxOOusl.js', 'script');
  void answer!.then(() => (answered = true));
  send.enqueue(new TextEncoder().encode('export {};'));
  await new Promise((done) => setTimeout(done));
  // Firefox logs an error of the worker's when a page goes while an answer
  // is still coming in: none goes before the last byte.
  expect(answered).toBe(false);
  send.close();
  await expect(answer!.then((response) => response.text())).resolves.toBe(
    'export {};',
  );

  const broken = new ReadableStream<Uint8Array>({
    start: (controller) => {
      controller.enqueue(new TextEncoder().encode('export'));
      controller.error(new TypeError('NetworkError when reading the body'));
    },
  });
  const cut = worker([], {
    caches,
    fetch: vi.fn(async () => new Response(broken, { status: 200 })),
  });
  const response = await cut.answer(
    '/app-v2/assets/index-ChxOOusl.js',
    'script',
  ).answer!;
  expect(response.status).toBe(503);
  expect(response.headers.get('Content-Type')).toBe('text/javascript');
});

it('takes over as soon as it is installed: no page has to ask for it', async () => {
  const sw = worker([{ url: `${ORIGIN}/app-v2/` }]);
  await sw.fire('install', {});
  expect(sw.scope.skipWaiting).toHaveBeenCalledTimes(1);
});

it('keeps a cache under an older name while a window is open, and clears it once none is', async () => {
  const app = { url: `${ORIGIN}/app-v2/` };
  const buddy = { url: `${ORIGIN}/app-v2/buddy-overlay` };
  for (const [windows, removed] of [
    [[app, buddy], []],
    [[buddy], []],
    [[], ['row-bot-public-shell-v0']],
  ] as const) {
    const deleted: string[] = [];
    const caches = {
      keys: async () => [
        'row-bot-public-shell-v0',
        'row-bot-public-shell-v1',
        'another-cache',
      ],
      delete: async (name: string) => deleted.push(name) > 0,
    };
    const sw = worker([...windows], { caches });
    await sw.fire('activate', {});
    expect(sw.scope.clients.claim).toHaveBeenCalledTimes(1);
    expect(deleted).toEqual(removed);
  }
});

it('answers a part an older page cached under an older name from that copy', async () => {
  const kept = new Response('export {};', {
    headers: { 'Content-Type': 'text/javascript' },
  });
  const caches = {
    keys: async () => ['row-bot-public-shell-v0', 'row-bot-public-shell-v1'],
    open: async (name: string) => ({
      match: async () =>
        name === 'row-bot-public-shell-v0' ? kept : undefined,
      put: vi.fn(),
    }),
  };
  const fetch = vi.fn();
  const sw = worker([], { caches, fetch });
  const { answer } = sw.answer('/app-v2/assets/Older-abcdefgh.js', 'script');
  expect(await answer).toBe(kept);
  expect(fetch).not.toHaveBeenCalled();
});
