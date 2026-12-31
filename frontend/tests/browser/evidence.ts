import AxeBuilder from '@axe-core/playwright';
import {
  test as base,
  expect,
  type BrowserContext,
  type Page,
  type TestInfo,
} from '@playwright/test';
import fs from 'node:fs/promises';

// Times are milliseconds since the test began, so a page error can be placed
// among the requests and the steps a spec names (its screenshots): failed
// tests keep no Playwright trace, whose headers would carry the fixture's
// credentials.
type BrowserEvidence = {
  networkMode: 'external-abort-routing' | 'native-with-verified-csp';
  console: { at: number; type: string; text: string }[];
  pageErrors: string[];
  pageErrorDetails: {
    at: number;
    name: string;
    stack: string;
    /** The last request answered or failed before it. */
    after: string | null;
  }[];
  network: {
    at: number;
    event: string;
    path: string;
    status?: number;
    method?: string;
    /** Why a failed request failed, in the browser's words. */
    error?: string;
  }[];
  /** The steps a spec names, by their screenshots. */
  marks: { at: number; name: string }[];
  webSockets: { event: 'open' | 'close' | 'error'; path: string }[];
  blockedExternal: string[];
};

/** Each running test's start and named steps, for its evidence. */
const timelines = new Map<
  string,
  { started: number; marks: BrowserEvidence['marks'] }
>();

function publicPath(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return '<invalid-url>';
  }
}

function safeText(value: string): string {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  return token ? value.split(token).join('<fixture-control>') : value;
}

type ExpectedError = {
  signature: string;
  count: number;
  owner: string;
  fixture: string;
  /**
   * The count is an upper bound: a race the test cannot pin (a request in
   * flight when the fixture acts) may produce fewer, but never more.
   */
  upTo?: boolean;
};

/** What Chromium and WebKit log for an answer that says no, with its status. */
const REFUSED =
  /^Failed to load resource: the server responded with a status of (\d{3}) /;

function assertConsoleEvidence(
  evidence: BrowserEvidence,
  testInfo: TestInfo,
): void {
  const firefox = testInfo.project.use.browserName === 'firefox';
  const remaining = evidence.console.filter((entry) => entry.type === 'error');
  for (const annotation of testInfo.annotations.filter(
    (entry) => entry.type === 'expected-console-error',
  )) {
    const expected = JSON.parse(
      annotation.description ?? 'null',
    ) as ExpectedError | null;
    expect(
      expected?.owner,
      'Expected error requires an accountable owner',
    ).toBeTruthy();
    expect(
      expected?.fixture,
      'Expected error requires a named injected fixture',
    ).toBeTruthy();
    expect(
      expected?.signature,
      'Expected errors require an exact observed signature',
    ).toBeTruthy();
    expect(Number.isSafeInteger(expected?.count) && expected!.count > 0).toBe(
      true,
    );
    const refused = firefox && REFUSED.exec(expected!.signature);
    if (refused) {
      // Firefox logs no line for one, so the answers themselves are counted.
      const answers = evidence.network.filter(
        (entry) =>
          entry.event === 'response' && entry.status === Number(refused[1]),
      ).length;
      if (expected!.upTo) expect(answers).toBeLessThanOrEqual(expected!.count);
      else expect(answers, expected!.signature).toBe(expected!.count);
      continue;
    }
    const matched = remaining.filter(
      (entry) => entry.text === expected!.signature,
    );
    if (expected!.upTo)
      expect(matched.length).toBeLessThanOrEqual(expected!.count);
    else expect(matched).toHaveLength(expected!.count);
    for (const entry of matched) remaining.splice(remaining.indexOf(entry), 1);
  }
  expect(remaining, 'Unexplained console errors').toEqual([]);
}

/** Keeps the app's service worker from registering; sandboxed frames have none to ask. */
export async function blockServiceWorkers(
  context: BrowserContext,
): Promise<void> {
  await context.addInitScript(() => {
    let workers: ServiceWorkerContainer | undefined;
    try {
      workers = navigator.serviceWorker;
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'SecurityError'))
        throw error;
    }
    if (workers)
      workers.register = async () => {
        throw new DOMException(
          'Fixture blocks service workers',
          'NotAllowedError',
        );
      };
  });
}

/**
 * Playwright's WebKit sends no click after a tap whose pointerdown the page cancelled. A real iPhone
 * does (only the mouse events are dropped), and the app relies on it: Send keeps the keyboard open.
 * Here the page still reads the press as cancelled, and the browser goes on to the click.
 */
async function tapClicksLikeAnIPhone(context: BrowserContext): Promise<void> {
  await context.addInitScript(() => {
    const cancel = Event.prototype.preventDefault;
    Event.prototype.preventDefault = function preventDefault(this: Event) {
      if (
        this instanceof PointerEvent &&
        this.type === 'pointerdown' &&
        this.pointerType === 'touch'
      )
        Object.defineProperty(this, 'defaultPrevented', { value: true });
      else cancel.call(this);
    };
  });
}

export async function assertLocalContentPolicy(page: Page): Promise<void> {
  const response = await page.request.get('/app-v2/');
  expect(response.ok()).toBe(true);
  const policy = response.headers()['content-security-policy'];
  expect(policy).toBeTruthy();
  const directives = new Map(
    policy.split(';').map((directive) => {
      const [name, ...sources] = directive.trim().split(/\s+/);
      return [name, sources] as const;
    }),
  );
  for (const directive of [
    'default-src',
    'connect-src',
    'base-uri',
    'form-action',
  ])
    expect(directives.get(directive), directive).toEqual(["'self'"]);
  expect(
    directives
      .get('script-src')
      ?.every(
        (source) =>
          source === "'self'" || /^'sha256-[A-Za-z0-9+/]+=*'$/.test(source),
      ),
  ).toBe(true);
  expect(directives.get('img-src')).toEqual(["'self'", 'data:', 'blob:']);
  expect(directives.get('media-src')).toEqual(["'self'", 'blob:']);
  expect(directives.get('font-src')).toEqual(["'self'", 'data:']);
  expect(directives.get('style-src')).toEqual(["'self'", "'unsafe-inline'"]);
  // The client host permits only its own frames, same-origin blob frames for
  // verified PDF attachments and the reviewed privacy-enhanced YouTube embed.
  // Keep this exact allowlist aligned with client_assets.py.
  expect(directives.get('frame-src')).toEqual([
    "'self'",
    'blob:',
    'https://www.youtube-nocookie.com',
  ]);
  expect(directives.get('object-src')).toEqual(["'none'"]);
}

export const test = base.extend<{
  evidence: BrowserEvidence;
  nativeNetwork: boolean;
  localSinks: string[];
  consoleJudged: boolean;
}>({
  // WebKit reports routed, same-origin requests cancelled by an intentional
  // document navigation as access-control page exceptions. Exercise its
  // native cancellation path after verifying the app's local-only CSP; the
  // request listener below still fails any attempted external request.
  nativeNetwork: [
    async ({ browserName }, provide) => provide(browserName === 'webkit'),
    { option: true },
  ],
  // Origins a test deliberately sends a browser to and answers itself with a
  // route (an address that doesn't load on another device, F27): they are
  // fulfilled locally, never fetched, so they aren't external requests.
  localSinks: [[], { option: true }],
  // Off for a test that keeps one of the app's files from loading: every
  // engine logs that in its own words. What the page shows is judged instead.
  consoleJudged: [true, { option: true }],
  evidence: [
    async (
      {
        context,
        page,
        baseURL,
        browserName,
        nativeNetwork,
        localSinks,
        consoleJudged,
      },
      use,
      testInfo,
    ) => {
      const evidence: BrowserEvidence = {
        networkMode: nativeNetwork
          ? 'native-with-verified-csp'
          : 'external-abort-routing',
        console: [],
        pageErrors: [],
        pageErrorDetails: [],
        network: [],
        marks: [],
        webSockets: [],
        blockedExternal: [],
      };
      const started = Date.now();
      const at = () => Date.now() - started;
      timelines.set(testInfo.testId, { started, marks: evidence.marks });
      const origin = new URL(baseURL!).origin;
      if (browserName === 'webkit') {
        await tapClicksLikeAnIPhone(context);
        // A request WebKit's service worker passes on never reaches page.route(): the spec's
        // prepared answers would not arrive after a reload.
        await blockServiceWorkers(context);
      }
      if (nativeNetwork) await assertLocalContentPolicy(page);
      else
        await context.route(
          (url) =>
            ['http:', 'https:'].includes(url.protocol) && url.origin !== origin,
          async (route) => {
            await route.abort();
          },
        );
      const heard = new Set<string>();
      // Firefox: the assets each document of a page asked for, a new set at
      // each navigation of its main frame, and the worker messages to weigh
      // against them once the test is over.
      const documents = new Map<Page, Set<string>[]>();
      const leaving: { observed: Page; url: string; text: string }[] = [];
      let resizedAgain = false;
      const observe = (observed: Page) => {
        const asked: Set<string>[] = [new Set()];
        documents.set(observed, asked);
        observed.on('request', (request) => {
          if (
            request.isNavigationRequest() &&
            request.frame() === observed.mainFrame()
          )
            asked.push(new Set());
          else asked.at(-1)!.add(request.url());
          const url = new URL(request.url());
          if (
            ['http:', 'https:'].includes(url.protocol) &&
            url.origin !== origin &&
            !localSinks.includes(url.origin)
          )
            evidence.blockedExternal.push(publicPath(url.href));
        });
        observed.on('console', (event) => {
          // Firefox logs a font download that a navigation cancels
          // (NS_BINDING_ABORTED) as an error; nothing failed.
          if (
            browserName === 'firefox' &&
            event.text().includes('downloadable font: download failed') &&
            event.text().includes('status=2152398850 ')
          )
            return;
          // An installed Edge or Chrome keeps sandboxed frames in a process of
          // their own, and repeats that process's log whenever another frame
          // opens there: the same message, from the same frame, at the same time.
          const message = `${event.timestamp()} ${event.location().url} ${event.text()}`;
          if (event.location().url && heard.has(message)) return;
          heard.add(message);
          // Firefox reports audio still starting when its page is left.
          if (
            browserName === 'firefox' &&
            event.text().includes('InvalidStateError: Navigated away from page')
          )
            return;
          // Firefox logs this when a worker's answer lands just as a navigation
          // tears its page down, a race in Firefox and not a failed answer (an
          // answer at 280 ms against a leave at 300 ms logged it in 4 of 6, at
          // 200, 320 or 400 ms never), so it is let through only for an asset a
          // document asked for before its page went elsewhere.
          const torn =
            browserName === 'firefox'
              ? /^\[JavaScript Error: "Failed to load ‘([^’]+)’\. A ServiceWorker intercepted the request and encountered an unexpected error\." \{file: "([^"]+)\/app-v2\/service-worker\.js" line: \d+\}\]$/.exec(
                  event.text(),
                )
              : null;
          if (
            torn &&
            torn[2] === origin &&
            new URL(torn[1]).origin === origin &&
            new URL(torn[1]).pathname.startsWith('/app-v2/assets/')
          ) {
            leaving.push({ observed, url: torn[1], text: event.text() });
            return;
          }
          // WebKit logs a microphone link closed while it was still opening.
          if (
            browserName === 'webkit' &&
            /\/api\/v1\/voice\/stream' failed: WebSocket is closed before the connection is established\.$/.test(
              event.text(),
            )
          )
            return;
          // Firefox says the same of it in its own words (a click stopped
          // Row-Bot Voice as its link opened).
          const unopened =
            browserName === 'firefox'
              ? /^\[JavaScript Error: "Firefox can’t establish a connection to the server at (ws:\/\/[^/"]+)\/api\/v1\/voice\/stream\."/.exec(
                  event.text(),
                )
              : null;
          if (unopened && unopened[1] === origin.replace(/^http/, 'ws')) return;
          // Firefox looks for an icon on a page that names none, and logs that
          // the page's own policy (an exported design's) refuses it. The page asked for nothing.
          if (
            browserName === 'firefox' &&
            event
              .text()
              .includes(
                `blocked the loading of a resource (img-src) at ${origin}/favicon.ico because`,
              ) &&
            event.text().includes('resource:///modules/FaviconLoader.sys.mjs')
          )
            return;
          // WebKit logs a picture still loading when its page is left, without a
          // reason; a failed request says why after a colon.
          if (
            browserName === 'webkit' &&
            event.text() === 'Failed to load resource'
          )
            return;
          // The WebKit set-up above runs in every frame; a script-free design
          // preview refuses it, as it should.
          if (
            browserName === 'webkit' &&
            event
              .text()
              .startsWith("Blocked script execution in 'about:srcdoc'")
          )
            return;
          // WebKit looks up a page's made-up host before the runner can abort it.
          if (
            browserName === 'webkit' &&
            localSinks.some((sink) =>
              event.text().includes(`“${new URL(sink).hostname}”`),
            )
          )
            return;
          evidence.console.push({
            at: at(),
            type: event.type(),
            text: safeText(event.text()),
          });
        });
        observed.on('pageerror', (error) => {
          // WebKit reports a same-origin fetch that a reload or navigation
          // cancels as an access-control failure; other engines just drop it.
          if (
            browserName === 'webkit' &&
            // Playwright splits the message at the address's first colon and keeps only what follows.
            error.message.includes(`/${new URL(origin).host}/`) &&
            error.message.endsWith(' due to access control checks.')
          )
            return;
          // The browser's notice that a size changed again while it told the page of the last change; it does the rest
          // in the next frame. Every engine says it inside the page, but only WebKit's Playwright passes it on as a page
          // error. Once in a test is that; more often would be a page that keeps resizing itself.
          if (
            browserName === 'webkit' &&
            !resizedAgain &&
            error.message ===
              'ResizeObserver loop completed with undelivered notifications.'
          ) {
            resizedAgain = true;
            return;
          }
          evidence.pageErrors.push(safeText(error.message));
          const last = evidence.network.at(-1);
          evidence.pageErrorDetails.push({
            at: at(),
            name: error.name,
            stack: safeText(error.stack ?? ''),
            after: last
              ? safeText(`${last.method} ${last.path} (${last.at} ms)`)
              : null,
          });
        });
        observed.on('response', (response) =>
          evidence.network.push({
            at: at(),
            event: 'response',
            path: publicPath(response.url()),
            status: response.status(),
            method: response.request().method(),
          }),
        );
        observed.on('requestfailed', (request) =>
          evidence.network.push({
            at: at(),
            event: 'failed',
            path: publicPath(request.url()),
            method: request.method(),
            error: safeText(request.failure()?.errorText ?? ''),
          }),
        );
        observed.on('websocket', (socket) => {
          const path = publicPath(socket.url());
          evidence.webSockets.push({ event: 'open', path });
          socket.on('close', () =>
            evidence.webSockets.push({ event: 'close', path }),
          );
          socket.on('socketerror', () =>
            evidence.webSockets.push({ event: 'error', path }),
          );
        });
      };
      // Send and its neighbours ignore a press in the first moment after they
      // change places (fresh-press.ts). A test is quicker than a person: its
      // clicks and taps wait that moment out. Raw mouse and touch don't.
      const patient = (observed: Page) =>
        observed.addLocatorHandler(
          observed.locator('.composer-actions[data-fresh]'),
          async () => undefined,
        );
      observe(page);
      await patient(page);
      context.on('page', (opened) => {
        observe(opened);
        // One that closes at once needs no patience.
        patient(opened).catch(() => undefined);
      });
      await use(evidence);
      timelines.delete(testInfo.testId);
      // Playwright passes such a message on before its navigation's request.
      for (const { observed, url, text } of leaving) {
        const asked = documents.get(observed)!;
        if (!asked.slice(0, -1).some((document) => document.has(url)))
          evidence.console.push({
            at: at(),
            type: 'error',
            text: safeText(text),
          });
      }
      await writeEvidence(testInfo, 'browser-observations', evidence);
      expect(
        evidence.pageErrors,
        'Unexplained JavaScript page exceptions',
      ).toEqual([]);
      expect(
        evidence.webSockets.filter(
          (socket) =>
            socket.path !== '/api/v1/voice/stream' &&
            socket.path !== '/api/v1/voice/live',
        ),
        'The client uses authenticated SSE; its only WebSockets are the voice sockets (Row-Bot Voice, Live voice)',
      ).toEqual([]);
      if (consoleJudged) assertConsoleEvidence(evidence, testInfo);
      expect(
        evidence.blockedExternal,
        'New client must use local assets only',
      ).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/** Skips the test outside Chromium: its setup uses something only Chromium has. */
export function onlyInChromium(reason: string): void {
  test.skip(test.info().project.use.browserName !== 'chromium', reason);
}

/** Skips the test on one engine: its setup needs something that engine lacks. */
export function notOn(engine: 'firefox' | 'webkit', reason: string): void {
  test.skip(test.info().project.use.browserName === engine, reason);
}

export async function writeEvidence(
  testInfo: TestInfo,
  name: string,
  value: unknown,
): Promise<void> {
  const file = testInfo.outputPath(`${name}.json`);
  await fs.mkdir(testInfo.outputDir, { recursive: true });
  await fs.writeFile(file, JSON.stringify(value, null, 2) + '\n');
  await testInfo.attach(name, { path: file, contentType: 'application/json' });
}

export async function screenshot(
  page: Page,
  testInfo: TestInfo,
  name: string,
): Promise<void> {
  const timeline = timelines.get(testInfo.testId);
  timeline?.marks.push({ at: Date.now() - timeline.started, name });
  const file = testInfo.outputPath(`${name}.png`);
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' });
  await testInfo.attach(name, { path: file, contentType: 'image/png' });
}

export async function assertNoOverflow(page: Page): Promise<void> {
  const dimensions = await page.evaluate(() => {
    const root = document.documentElement;
    const viewport = root.clientWidth;
    const content = root.scrollWidth;
    const bounds = (element: Element | null) => {
      const box = element?.getBoundingClientRect();
      return box
        ? { left: box.left, right: box.right, width: box.width }
        : null;
    };
    const offenders = [...document.querySelectorAll<HTMLElement>('body *')]
      // A visually hidden element (clipped to nothing, e.g. a toast's focus
      // proxy) never shows or scrolls, whatever its box.
      .filter((element) => {
        const own = getComputedStyle(element);
        return !(
          own.clip === 'rect(0px, 0px, 0px, 0px)' ||
          /inset\(50%\)/.test(own.clipPath)
        );
      })
      .map((element) => {
        const box = element.getBoundingClientRect();
        let visibleLeft = box.left;
        let visibleRight = box.right;
        for (
          let parent = element.parentElement;
          parent;
          parent = parent.parentElement
        ) {
          const style = getComputedStyle(parent);
          if (!/(auto|scroll|hidden|clip)/.test(style.overflowX)) continue;
          const parentBox = parent.getBoundingClientRect();
          const scale = parent.offsetWidth
            ? parentBox.width / parent.offsetWidth
            : 1;
          visibleLeft = Math.max(
            visibleLeft,
            parentBox.left + parent.clientLeft * scale,
          );
          visibleRight = Math.min(
            visibleRight,
            parentBox.left + (parent.clientLeft + parent.clientWidth) * scale,
          );
        }
        return {
          tag: element.tagName,
          id: element.id,
          classes: element.className,
          left: box.left,
          right: box.right,
          width: box.width,
          visibleLeft,
          visibleRight,
        };
      })
      .filter(
        (item) =>
          item.visibleRight > item.visibleLeft &&
          (item.visibleLeft < -1 || item.visibleRight > viewport + 1),
      )
      .sort(
        (left, right) =>
          Math.max(right.visibleRight - viewport, -right.visibleLeft) -
          Math.max(left.visibleRight - viewport, -left.visibleLeft),
      )
      .slice(0, 12);
    return {
      viewport,
      content,
      root: bounds(root),
      body: bounds(document.body),
      workspace: bounds(document.querySelector('.workspace')),
      columns: bounds(document.querySelector('#workspace-columns')),
      offenders,
    };
  });
  expect(
    dimensions.offenders,
    `Horizontal overflow geometry: ${JSON.stringify(dimensions)}`,
  ).toEqual([]);
}

export async function accessibility(
  page: Page,
  testInfo: TestInfo,
  name: string,
  options: { opaquePreview?: boolean } = {},
): Promise<void> {
  // A system appearance follows the colour scheme a test just emulated only
  // once the page hears the change: until then no colour has started to
  // change, so there is nothing to wait for below and the scan catches the
  // colours on their way (a dark row with light-theme text). Bounded.
  await page
    .waitForFunction(
      () => {
        const root = document.documentElement.dataset;
        const scheme = matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light';
        return root.appearance !== 'system' || root.theme === scheme;
      },
      undefined,
      { timeout: 2000 },
    )
    .catch(() => undefined);
  // Scan what stays on screen: a card still fading in (Overview's staggered
  // entrance) measures as low contrast. Endless animations (spinners) are
  // left running, and the wait is bounded.
  await page.evaluate(() =>
    Promise.race([
      Promise.all(
        document
          .getAnimations()
          .filter(
            (animation) =>
              animation.effect?.getComputedTiming().iterations !== Infinity,
          )
          .map((animation) => animation.finished.catch(() => undefined)),
      ),
      new Promise((resolve) => setTimeout(resolve, 2000)),
    ]),
  );
  const builder = new AxeBuilder({ page }).withTags([
    'wcag2a',
    'wcag2aa',
    'wcag21aa',
  ]);
  const opaquePreviewScope = [];
  if (options.opaquePreview) {
    // Design artwork shows in the Design preview and in its share and
    // presentation views; axe cannot run inside these script-free frames.
    const selector = 'iframe[sandbox=""], iframe[sandbox="allow-scripts"]';
    const frames = page.locator(selector);
    for (let index = 0; index < (await frames.count()); index++) {
      const frame = frames.nth(index);
      const sandbox = await frame.getAttribute('sandbox');
      expect(['', 'allow-scripts']).toContain(sandbox);
      await expect(frame).toHaveAttribute(
        'title',
        /^(?:(Slide|Page) preview|Presentation|Thumbnail): .+/,
      );
      const title = await frame.getAttribute('title');
      if (title?.startsWith('Presentation:') || title?.startsWith('Thumbnail:'))
        expect(sandbox, 'Presentation artwork must remain script-free').toBe(
          '',
        );
      opaquePreviewScope.push({
        selector,
        index,
        title: await frame.getAttribute('title'),
        sandbox,
      });
    }
    if (opaquePreviewScope.length) builder.exclude(selector);
  }
  const result = await builder.analyze();
  await writeEvidence(testInfo, name, {
    opaquePreviewScope,
    scope: opaquePreviewScope.length
      ? 'Only generated artwork inside the named opaque preview iframe is excluded from cross-frame axe injection. Chrome and controls remain scanned; iframe title/sandbox are asserted and artwork geometry/visual evidence is separate. Artwork accessibility requires separate verification. No sandbox or CSP permission is changed.'
      : 'Complete default axe context; no preview exclusions.',
    violations: result.violations,
    incomplete: result.incomplete,
    passes: result.passes.length,
  });
  expect(result.violations, 'Integrated automated accessibility scan').toEqual(
    [],
  );
}

export function distribution(samples: number[]): {
  n: number;
  p50: number;
  p95: number;
  max: number;
} {
  const sorted = [...samples].sort((a, b) => a - b);
  const percentile = (p: number) =>
    sorted[Math.max(0, Math.ceil(p * sorted.length) - 1)] ?? 0;
  return {
    n: samples.length,
    p50: percentile(0.5),
    p95: percentile(0.95),
    max: sorted.at(-1) ?? 0,
  };
}
