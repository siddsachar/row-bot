import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { createElement } from 'react';
import PwaStatus from './PwaStatus';
import {
  browserPwaEnvironment,
  PwaClient,
  type PwaEnvironment,
} from './client';

class FakeWorker extends EventTarget {
  state: ServiceWorkerState = 'installed';
  postMessage = vi.fn();
}

class FakeRegistration extends EventTarget {
  waiting: FakeWorker | null = null;
  installing: FakeWorker | null = null;
}

class FakeWorkers extends EventTarget {
  controller: unknown = {};
  registration = new FakeRegistration();
  register = vi.fn(async () => this.registration);
}

function fixture(options: { online?: boolean; active?: boolean } = {}) {
  let online = options.online ?? true;
  let active = options.active ?? true;
  const events = new EventTarget();
  const workers = new FakeWorkers();
  const reload = vi.fn();
  const environment: PwaEnvironment = {
    origin: 'https://row-bot.example',
    online: () => online,
    userActivation: () => active,
    reload,
    serviceWorker: workers,
    addEventListener: (type, listener) =>
      events.addEventListener(type, listener),
    removeEventListener: (type, listener) =>
      events.removeEventListener(type, listener),
  };
  return {
    environment,
    workers,
    reload,
    event(value: string | Event) {
      events.dispatchEvent(
        typeof value === 'string' ? new Event(value) : value,
      );
    },
    setOnline(value: boolean) {
      online = value;
    },
    setActive(value: boolean) {
      active = value;
    },
  };
}

it('registers only the fixed same-origin app-v2 worker and tracks connectivity', async () => {
  const value = fixture();
  const client = new PwaClient(value.environment);
  await client.start();
  expect(value.workers.register).toHaveBeenCalledWith(
    '/app-v2/service-worker.js',
    { scope: '/app-v2/', updateViaCache: 'none' },
  );
  expect(client.getSnapshot()).toMatchObject({
    phase: 'ready',
    online: true,
    updateAvailable: false,
  });
  value.setOnline(false);
  value.event('offline');
  expect(client.getSnapshot()).toMatchObject({
    phase: 'offline',
    online: false,
  });
  value.setOnline(true);
  value.event('online');
  expect(client.getSnapshot().phase).toBe('ready');
  client.dispose();
});

it('keeps registration denial nonfatal and observable', async () => {
  const value = fixture();
  value.workers.register.mockRejectedValueOnce(new DOMException('Denied'));
  const client = new PwaClient(value.environment);
  await expect(client.start()).resolves.toBeUndefined();
  expect(client.getSnapshot()).toMatchObject({
    phase: 'error',
    error: 'pwa_registration_unavailable',
  });
  client.dispose();
});

it('keeps a noncritical registration failure out of the way while warning when offline', async () => {
  const value = fixture();
  value.workers.register.mockRejectedValueOnce(new DOMException('Denied'));
  const client = new PwaClient(value.environment);
  render(createElement(PwaStatus, { client }));
  await waitFor(() => expect(client.getSnapshot().phase).toBe('error'));
  expect(screen.getByTestId('pwa-status')).not.toBeVisible();
  value.setOnline(false);
  value.event('offline');
  const offline = 'This device is offline. Your unsent message is kept.';
  expect(await screen.findByText(offline)).toBeVisible();
  // The workspace's banner says it now: once is enough.
  act(() => client.showBanner(true));
  expect(screen.queryByText(offline)).toBeNull();
  expect(screen.getByTestId('pwa-status')).not.toBeVisible();
  act(() => client.showBanner(false));
  expect(screen.getByText(offline)).toBeVisible();
});

it('ignores a late registration result after its presentation owner is gone', async () => {
  const value = fixture();
  let resolve!: (registration: FakeRegistration) => void;
  value.workers.register.mockImplementationOnce(
    () =>
      new Promise<FakeRegistration>((done) => {
        resolve = done;
      }),
  );
  const client = new PwaClient(value.environment);
  const observed = vi.fn();
  client.subscribe(observed);
  const start = client.start();
  expect(client.getSnapshot().phase).toBe('registering');
  client.dispose();
  resolve(value.workers.registration);
  await start;
  expect(client.getSnapshot().phase).toBe('registering');
  expect(observed).toHaveBeenCalledTimes(1);
});

it.each([
  ['nothing controls the page yet', false],
  ['the browser already names it as the controller', true],
])(
  'does not offer an update when the first worker is still waiting and %s',
  async (_case, early) => {
    const value = fixture();
    const first = new FakeWorker();
    value.workers.controller = early ? first : null;
    value.workers.registration.waiting = first;
    const client = new PwaClient(value.environment);
    render(createElement(PwaStatus, { client }));
    await waitFor(() => expect(client.getSnapshot().phase).toBe('ready'));
    expect(client.getSnapshot().updateAvailable).toBe(false);
    expect(screen.getByTestId('pwa-status')).not.toBeVisible();
    value.setOnline(false);
    value.event('offline');
    value.setOnline(true);
    value.event('online');
    expect(client.getSnapshot().phase).toBe('ready');
  },
);

it('does not offer an update when the first worker reports "installed" after taking control', async () => {
  // WebKit can name the new worker as the controller before the page hears
  // its "installed" state change.
  const value = fixture();
  const first = new FakeWorker();
  first.state = 'installing';
  value.workers.controller = null;
  value.workers.registration.installing = first;
  const client = new PwaClient(value.environment);
  render(createElement(PwaStatus, { client }));
  await waitFor(() => expect(client.getSnapshot().phase).toBe('ready'));
  value.workers.controller = first;
  first.state = 'installed';
  first.dispatchEvent(new Event('statechange'));
  expect(client.getSnapshot()).toMatchObject({
    phase: 'ready',
    updateAvailable: false,
  });
  expect(screen.getByTestId('pwa-status')).not.toBeVisible();
});

it('offers an update when a new worker installs behind an older controller', async () => {
  const value = fixture();
  const next = new FakeWorker();
  next.state = 'installing';
  const client = new PwaClient(value.environment);
  await client.start();
  expect(client.getSnapshot().updateAvailable).toBe(false);
  value.workers.registration.installing = next;
  value.workers.registration.dispatchEvent(new Event('updatefound'));
  next.state = 'installed';
  next.dispatchEvent(new Event('statechange'));
  expect(client.getSnapshot()).toMatchObject({
    phase: 'update_available',
    updateAvailable: true,
  });
  client.dispose();
});

it('requires a direct user activation before a waiting worker can reload', async () => {
  const value = fixture({ active: false });
  const waiting = new FakeWorker();
  value.workers.registration.waiting = waiting;
  const client = new PwaClient(value.environment);
  await client.start();
  expect(client.getSnapshot()).toMatchObject({
    phase: 'update_available',
    updateAvailable: true,
  });
  expect(client.applyUpdate()).toBe('user_activation_required');
  expect(waiting.postMessage).not.toHaveBeenCalled();
  expect(value.reload).not.toHaveBeenCalled();
  value.setActive(true);
  expect(client.applyUpdate()).toBe('requested');
  expect(waiting.postMessage).toHaveBeenCalledWith({ type: 'SKIP_WAITING' });
  expect(value.reload).not.toHaveBeenCalled();
  value.workers.dispatchEvent(new Event('controllerchange'));
  expect(value.reload).toHaveBeenCalledTimes(1);
  client.dispose();
});

it('presents stable offline and explicit update controls', async () => {
  const value = fixture({ online: false });
  const waiting = new FakeWorker();
  value.workers.registration.waiting = waiting;
  const client = new PwaClient(value.environment);
  const user = userEvent.setup();
  render(createElement(PwaStatus, { client }));
  await waitFor(() =>
    expect(screen.getByTestId('pwa-status')).toHaveAttribute(
      'data-pwa-state',
      'offline',
    ),
  );
  expect(screen.getByText(/^This device is offline/)).toBeVisible();
  value.setOnline(true);
  value.event('online');
  expect(await screen.findByTestId('pwa-apply-update')).toBeVisible();
  // It says why it's there, not just a button (T15).
  expect(screen.getByText('A new version of Row-Bot is ready.')).toBeVisible();
  await user.click(screen.getByTestId('pwa-apply-update'));
  expect(waiting.postMessage).toHaveBeenCalledTimes(1);
});

it('captures an install prompt in memory and invokes it only from activation', async () => {
  const value = fixture({ active: false });
  const client = new PwaClient(value.environment);
  await client.start();
  const prompt = Object.assign(new Event('beforeinstallprompt'), {
    prompt: vi.fn(async () => undefined),
    userChoice: Promise.resolve({ outcome: 'accepted' as const }),
  });
  value.event(prompt);
  expect(client.getSnapshot().installAvailable).toBe(true);
  expect(await client.requestInstall()).toBe('user_activation_required');
  expect(prompt.prompt).not.toHaveBeenCalled();
  value.setActive(true);
  expect(await client.requestInstall()).toBe('accepted');
  expect(prompt.prompt).toHaveBeenCalledTimes(1);
  expect(client.getSnapshot().installAvailable).toBe(false);
  client.dispose();
});

it('a page from this computer is not offline when the network drops; one from another is', () => {
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
  vi.stubGlobal('location', new URL('http://127.0.0.1:8080/app-v2/'));
  expect(browserPwaEnvironment().online()).toBe(true);
  vi.stubGlobal('location', new URL('https://row-bot.example/app-v2/'));
  expect(browserPwaEnvironment().online()).toBe(false);
  online.mockReturnValue(true);
  expect(browserPwaEnvironment().online()).toBe(true);
  vi.unstubAllGlobals();
  online.mockRestore();
});
