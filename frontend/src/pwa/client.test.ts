import { act, render, screen, waitFor } from '@testing-library/react';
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
  const environment: PwaEnvironment = {
    origin: 'https://row-bot.example',
    online: () => online,
    userActivation: () => active,
    serviceWorker: workers,
    addEventListener: (type, listener) =>
      events.addEventListener(type, listener),
    removeEventListener: (type, listener) =>
      events.removeEventListener(type, listener),
  };
  return {
    environment,
    workers,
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

it('offers no update when a new worker waits or installs behind an older one: it takes over by itself', async () => {
  const value = fixture();
  value.workers.registration.waiting = new FakeWorker();
  const client = new PwaClient(value.environment);
  render(createElement(PwaStatus, { client }));
  await waitFor(() => expect(client.getSnapshot().phase).toBe('ready'));
  const next = new FakeWorker();
  next.state = 'installing';
  value.workers.registration.installing = next;
  value.workers.registration.dispatchEvent(new Event('updatefound'));
  next.state = 'installed';
  next.dispatchEvent(new Event('statechange'));
  value.setOnline(false);
  value.event('offline');
  value.setOnline(true);
  value.event('online');
  expect(client.getSnapshot().phase).toBe('ready');
  expect(screen.getByTestId('pwa-status')).not.toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
  expect(next.postMessage).not.toHaveBeenCalled();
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
