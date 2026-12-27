import type { Page, Request, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  writeEvidence,
} from './evidence';
import type { LearningSnapshot } from '../../src/api/types';
import { openConversation } from './unified-helpers';

export function fixtureHeaders(): Record<string, string> {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  return {
    'X-Fixture-Token': token,
    Origin: new URL(base).origin,
    // A fresh connection each time: a kept-alive socket the server closes
    // after its idle timeout (5 s) can be reused at that moment, and the
    // fixture call then fails with ECONNRESET.
    Connection: 'close',
  };
}

/**
 * Turns on "Train during quiet hours" on Settings › Learning, and waits until
 * the page has read the change: an answer to the download ask sent before that
 * is refused (409) and sent again, which the browser logs.
 */
export async function trainInQuietHours(page: Page) {
  const changed = page.waitForResponse(
    async (response) =>
      new URL(response.url()).pathname === '/api/v1/learning' &&
      (await response
        .json()
        .then(
          (learning: LearningSnapshot) =>
            learning.personal_model.train_in_quiet_hours,
        )
        .catch(() => false)),
  );
  await page.getByRole('switch', { name: 'Train during quiet hours' }).click();
  await changed;
}

/** The same, answering its download ask with "Not now". */
export async function trainWithoutDownload(page: Page) {
  await trainInQuietHours(page);
  await page
    .getByRole('dialog', { name: /^Download the training engine/ })
    .getByRole('button', { name: 'Not now', exact: true })
    .click();
  await expect(
    page
      .locator('.toast-message')
      .filter({ hasText: 'Not downloading for now.' }),
  ).toBeVisible();
}

/**
 * Folder choices come from the desktop bridge: the browser platform cannot
 * mint a folder grant. This stand-in performs the bridge's host half through
 * the same loopback routes the pywebview bridge uses (attest the handshake's
 * one-shot attestation, then complete one exact selection) and always
 * "chooses" the fixture's disposable parent folder.
 */
export async function installDesktopFolderBridge(page: Page) {
  const response = await page.request.get('/__p4_fixture/workspace-parent', {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
  const { path } = (await response.json()) as { path: string };
  await page.addInitScript((parent) => {
    try {
      if (window !== window.top) return;
    } catch {
      return;
    }
    const windowId = 'phase4-desktop-window';
    const epoch = 1;
    let instance = '';
    let grant: {
      session_id: string;
      policy_revision: string;
      authority_grant: string;
    } | null = null;
    const post = async (route: string, body: unknown) => {
      const reply = await fetch(`/api/v1${route}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!reply.ok) throw new Error(`${route} ${reply.status}`);
      return reply.json();
    };
    Object.assign(window, {
      __ROW_BOT_NATIVE_CLIENT__: {
        async dispatch(operation: string, payload: Record<string, unknown>) {
          if (operation === 'discover') {
            // Attestations are one-shot, like the desktop bridge's: exchange
            // the first one and keep its grant for this document.
            if (!grant) {
              const identity = await fetch('/api/v1/native/bootstrap');
              instance = ((await identity.json()) as { instance_id: string })
                .instance_id;
              grant = await post('/native/attest', {
                attestation: payload.attestation,
                instance_id: instance,
                window_id: windowId,
                window_epoch: epoch,
              });
            }
            return {
              status: 'ok',
              value: {
                kind: 'pywebview',
                platform: 'windows',
                capabilities: ['select_folder'],
                instanceId: instance,
                windowId,
                epoch,
              },
            };
          }
          if (operation === 'select_folder' && grant) {
            const view = await post('/native/selections/complete', {
              ...grant,
              instance_id: instance,
              window_id: windowId,
              window_epoch: epoch,
              selection_kind: 'folder',
              intent_id: payload.intentId,
              intent: payload.intent,
              conversation_id: payload.conversationId ?? null,
              destination: payload.destination,
              path: parent,
            });
            return {
              status: 'ok',
              value: { kind: 'folder', reference: view.reference },
            };
          }
          return { status: 'unavailable' };
        },
      },
    });
  }, path);
}

/**
 * Watches the page's API reads from now on. `settled()` waits until none is
 * in flight and none has started for a second: by then the reads the first
 * screen doesn't show (Buddy, Proactive, voice, Monitor), which start a
 * moment after it, have answered. The open streams and Buddy's steady
 * 2-second status read never settle, so they are not counted.
 */
export function watchReads(page: Page): { settled(): Promise<void> } {
  const inFlight = new Set<Request>();
  let lastStart = Date.now();
  const counted = (request: Request) => {
    const path = new URL(request.url()).pathname;
    return (
      path.startsWith('/api/v1/') &&
      !['/api/v1/events', '/api/v1/live'].includes(path) &&
      !/^\/api\/v1\/conversations\/[^/]+\/buddy$/.test(path)
    );
  };
  page.on('request', (request) => {
    if (!counted(request)) return;
    inFlight.add(request);
    lastStart = Date.now();
  });
  const end = (request: Request) => inFlight.delete(request);
  page.on('requestfinished', end);
  page.on('requestfailed', end);
  return {
    async settled() {
      // Unsettled, it names the reads still in flight.
      await expect
        .poll(
          () =>
            inFlight.size
              ? [...inFlight].map(
                  (request) =>
                    `${request.method()} ${new URL(request.url()).pathname}`,
                )
              : Date.now() - lastStart >= 1_000,
          { timeout: 15_000, intervals: [250] },
        )
        .toBe(true);
    },
  };
}

export async function openHome(page: Page): Promise<void> {
  await page.goto('/app-v2/');
  await expect(
    page.getByRole('heading', { name: 'Home', exact: true }),
  ).toBeVisible();
}

export async function openSeedConversation(page: Page): Promise<void> {
  await openConversation(page);
  await expect(
    page.getByRole('heading', {
      name: 'Phase 1 conversation A',
      exact: true,
    }),
  ).toBeVisible();
}

export async function publicHandshake(page: Page): Promise<{
  authenticationKind: string;
  compatibility: string;
  applicationCapabilities: string[];
  presentationCapabilities: string[];
  nativeProofRequired: boolean;
}> {
  return page.evaluate(async () => {
    const response = await fetch('/api/v1/handshake', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        protocol_major: 1,
        minimum_minor: 0,
        maximum_minor: 0,
        client_build: 'row-bot-client-v2',
        presentation_features: ['panels', 'responsive'],
      }),
    });
    if (!response.ok) throw new Error(`Handshake failed: ${response.status}`);
    const value = (await response.json()) as {
      authentication_kind: string;
      client_compatibility: string;
      application_capabilities: string[];
      presentation_capabilities: string[];
      native_adapter: { proof_required: boolean };
    };
    // Deliberately return no CSRF, session, device or instance identifiers.
    return {
      authenticationKind: value.authentication_kind,
      compatibility: value.client_compatibility,
      applicationCapabilities: value.application_capabilities,
      presentationCapabilities: value.presentation_capabilities,
      nativeProofRequired: value.native_adapter.proof_required,
    };
  });
}

export async function assertCompactSurface(
  page: Page,
  testInfo: TestInfo,
  name: string,
): Promise<void> {
  await assertNoOverflow(page);
  const controls = await page
    .locator('button:visible, [role="button"]:visible')
    .evaluateAll((elements) =>
      elements.slice(0, 80).map((element) => {
        const box = element.getBoundingClientRect();
        return {
          name:
            element.getAttribute('aria-label') ||
            element.textContent?.trim().slice(0, 80) ||
            '<unnamed>',
          width: box.width,
          height: box.height,
        };
      }),
    );
  expect(controls.length).toBeGreaterThan(0);
  expect(
    controls.filter((control) => control.width < 43 || control.height < 43),
    'Visible compact controls retain a 44 CSS pixel target, allowing sub-pixel rounding.',
  ).toEqual([]);
  await writeEvidence(testInfo, `${name}-touch-targets`, controls);
}

export async function installVisualViewportFixture(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const listeners = new Map<string, Set<EventListener>>();
    const viewport = {
      width: window.innerWidth,
      height: window.innerHeight,
      offsetLeft: 0,
      offsetTop: 0,
      pageLeft: 0,
      pageTop: 0,
      scale: 1,
      addEventListener(type: string, listener: EventListener) {
        const registered = listeners.get(type) ?? new Set<EventListener>();
        registered.add(listener);
        listeners.set(type, registered);
      },
      removeEventListener(type: string, listener: EventListener) {
        listeners.get(type)?.delete(listener);
      },
      setHeight(height: number, offsetTop = 0) {
        this.height = height;
        this.offsetTop = offsetTop;
        for (const listener of listeners.get('resize') ?? [])
          listener.call(this, new Event('resize'));
      },
    };
    Object.defineProperty(window, 'visualViewport', {
      configurable: true,
      value: viewport,
    });
    Object.assign(window, { __P5_VISUAL_VIEWPORT__: viewport });
  });
}

export async function setVisualViewportHeight(
  page: Page,
  height: number,
): Promise<void> {
  await page.evaluate((next) => {
    (
      window as unknown as {
        __P5_VISUAL_VIEWPORT__: { setHeight(value: number): void };
      }
    ).__P5_VISUAL_VIEWPORT__.setHeight(next);
  }, height);
}

export async function captureSurface(
  page: Page,
  testInfo: TestInfo,
  name: string,
  options: { axe?: boolean } = {},
): Promise<void> {
  await assertNoOverflow(page);
  if (options.axe !== false) await accessibility(page, testInfo, `${name}-axe`);
  await screenshot(page, testInfo, name);
}

/** The browser offers to install Row-Bot as an app. */
export async function offerInstall(page: Page): Promise<void> {
  await page.evaluate(() =>
    window.dispatchEvent(
      Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
        prompt: async () => {},
        userChoice: Promise.resolve({ outcome: 'dismissed', platform: 'web' }),
      }),
    ),
  );
}
