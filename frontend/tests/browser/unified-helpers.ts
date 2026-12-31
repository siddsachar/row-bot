import type {
  BrowserContext,
  Dialog,
  Locator,
  Page,
  TestInfo,
} from '@playwright/test';
import {
  blockServiceWorkers,
  expect,
  screenshot,
  writeEvidence,
} from './evidence';

export type FixtureCall = {
  kind: string;
  conversation_id: string;
  case: string;
  generation_id: string;
  submission_id: string;
  barrier_id: string;
  quiesced: boolean;
  accepted_binding_ids?: string[];
  final_binding_ids?: string[];
  emitted_tokens?: number;
};

function fixtureHeaders(): Record<string, string> {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base)
    throw new Error('Use the isolated Phase 3 browser runner');
  return { 'X-Fixture-Token': token, Origin: new URL(base).origin };
}

export async function blockFixtureServiceWorkers(
  context: BrowserContext,
): Promise<void> {
  await blockServiceWorkers(context);
}

/**
 * Nothing needs the person on this page, whatever earlier specs on the shared
 * server left waiting: an app that couldn't connect, an approval or a chat.
 * Home's one sentence and the counts beside it read these three. Call it
 * before the page opens the app; a route added later answers first.
 */
export async function nothingNeedsYou(page: Page): Promise<void> {
  await blockFixtureServiceWorkers(page.context());
  await page.route('**/api/v1/monitor/attention', (route) =>
    route.fulfill({
      json: { schema_version: 1, problems: [], update: null },
    }),
  );
  await page.route('**/api/v1/monitor/approvals', (route) =>
    route.fulfill({ json: { schema_version: 1, items: [], total: 0 } }),
  );
  await page.route(/\/api\/v1\/conversations(\?.*)?$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    const view = (await response.json()) as {
      items: {
        activity_state?: string;
        generation_state?: { status: string }[];
      }[];
    };
    return route.fulfill({
      response,
      json: {
        ...view,
        items: view.items.filter(
          (row) =>
            row.activity_state !== 'attention' &&
            !row.generation_state?.some(
              (state) => state.status === 'waiting_approval',
            ),
        ),
      },
    });
  });
}

export async function fixtureState(page: Page): Promise<{
  calls: FixtureCall[];
  external_calls: number;
}> {
  const response = await page.request.get('/__p3_fixture/calls', {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

// Earlier specs may choose another default model; Thinking controls belong to
// the one synthetic model that supplies reasoning capabilities.
export async function restoreThinkingDefault(page: Page): Promise<void> {
  const response = await page.request.post('/__p4_fixture/reasoning-default', {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
}

export async function releaseProducer(
  page: Page,
  call: FixtureCall,
): Promise<void> {
  const response = await page.request.post(
    `/__p1_fixture/release/${call.barrier_id}`,
    {
      headers: fixtureHeaders(),
    },
  );
  expect(response.ok()).toBe(true);
}

/** The message just sent has its answer under way: from here on finishReplies() finds it. */
export async function replyBegun(page: Page): Promise<void> {
  await expect(stopButton(page)).toBeVisible();
}

const stopButton = (page: Page) =>
  page
    .getByRole('form', { name: 'Message composer' })
    .getByRole('button', { name: 'Stop', exact: true });

/**
 * Lets every reply still going finish. The fixture holds one until it is released, or for 45 seconds: left behind,
 * it ends in the middle of a later test, where its chat moves to the top of the sidebar and Buddy says so.
 */
export async function finishReplies(page: Page): Promise<void> {
  await expect
    .poll(async () => {
      const going = (await fixtureState(page)).calls.filter(
        (call) => !call.quiesced,
      );
      for (const call of going) await releaseProducer(page, call);
      // One that has only just begun isn't in the list yet, but its Stop is there.
      return going.length + (await stopButton(page).count());
    })
    .toBe(0);
}

/** Lose every client session and cursor key, as a server restart does. */
export async function forgetClientSessions(page: Page): Promise<number> {
  const response = await page.request.post('/__p4_fixture/sessions/forget', {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
  return (await response.json()).forgotten;
}

export async function startExpiryProducer(
  page: Page,
  call: FixtureCall,
): Promise<void> {
  const response = await page.request.post(
    `/__p3_fixture/expiry/${call.barrier_id}/start`,
    { headers: fixtureHeaders() },
  );
  expect(response.ok()).toBe(true);
}

export async function installResetProbe(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const audit = window as unknown as { __QA_RESET_COUNT__: number };
    audit.__QA_RESET_COUNT__ = 0;
    const original = ReadableStreamDefaultReader.prototype.read;
    const decoders = new WeakMap<
      object,
      { decoder: TextDecoder; tail: string }
    >();
    ReadableStreamDefaultReader.prototype.read = async function (...args) {
      const result = await original.apply(this, args);
      if (result.value instanceof Uint8Array) {
        let state = decoders.get(this);
        if (!state) {
          state = { decoder: new TextDecoder(), tail: '' };
          decoders.set(this, state);
        }
        const text =
          state.tail + state.decoder.decode(result.value, { stream: true });
        if (text.includes('event: snapshot_required'))
          audit.__QA_RESET_COUNT__++;
        state.tail = text.slice(-64);
      }
      return result;
    };
  });
}

export async function advanceCadence(
  page: Page,
  barrier: string,
  index: number,
): Promise<void> {
  const response = await page.request.post(
    `/__p3_fixture/cadence/${barrier}/${index}`,
    {
      headers: fixtureHeaders(),
    },
  );
  expect(response.ok()).toBe(true);
}

export async function fixtureResources(page: Page): Promise<{
  workspace_id: string;
  artifact_id: string;
  fixture_file_sha256: string;
  git_present: boolean;
}> {
  const response = await page.request.get('/__p3_fixture/resources', {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

export async function naturalResourceResult(
  page: Page,
  conversation: string,
): Promise<{
  bindings: {
    kind: 'workspace' | 'artifact';
    id: string;
    file_exists?: boolean;
    git_present?: boolean;
    page_count?: number;
    first_title?: string;
  }[];
}> {
  const response = await page.request.get(
    `/__p3_fixture/natural/${conversation}`,
    {
      headers: fixtureHeaders(),
    },
  );
  if (!response.ok())
    throw new Error(`Natural resource fixture ${response.status()}`);
  return response.json();
}

export async function advanceOrchestration(
  page: Page,
  conversation: string,
  action: 'state' | 'pass' | 'begin-pass' | 'release-pass' | 'finish-child',
): Promise<{
  child_id: string;
  child_conversation_id: string;
  child_status: string;
  parent_state: string;
  batches: string[][];
  steering: { items: { id: string; text: string; state: string }[] };
}> {
  const response = await page.request.post(
    `/__p3_fixture/orchestration/${conversation}/${action}`,
    {
      headers: fixtureHeaders(),
    },
  );
  expect(response.ok()).toBe(true);
  return response.json();
}

export async function seedLargeLibrary(page: Page): Promise<{
  conversation_count: number;
  message_count: number;
  conversation_id: string;
  message_id: string;
  short_conversation_id: string;
  short_last_message_id: string;
  query: string;
  oversized_conversation_id: string;
  oversized_message_id: string;
  oversized_public_sha256: string;
  oversized_public_characters: number;
}> {
  const response = await page.request.post('/__p3_fixture/large-library', {
    headers: fixtureHeaders(),
    timeout: 120_000,
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

export async function conversationState(
  page: Page,
  id: string,
): Promise<{
  conversation: {
    id: string;
    resource_bindings: {
      binding_id: string;
      resource_id: string;
      kind: string;
    }[];
  };
  workspace: {
    controls: unknown;
    resources: { resource_revision: string; title: string }[];
    writer_status: string;
  };
  draft: {
    text: string;
    attachments: { attachment_ref: string; name: string }[];
  };
}> {
  const response = await page.request.get(`/__p3_fixture/conversation/${id}`, {
    headers: fixtureHeaders(),
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

/**
 * Dismisses the notices on screen. A notice can time out between counting it
 * and clicking it, so each click gives up quietly instead of waiting out the
 * test, and a notice that will not close stops the loop after a few tries.
 */
export async function dismissNotices(page: Page): Promise<void> {
  const notices = page.getByRole('button', { name: 'Dismiss notification' });
  for (let tries = 0; tries < 10 && (await notices.count()); tries++)
    await notices
      .first()
      .click({ timeout: 2_000 })
      .catch(() => undefined);
}

export function composer(page: Page) {
  return page.getByRole('textbox', {
    name: 'Message',
    exact: true,
    includeHidden: true,
  });
}

/** Retire authenticated observers before an intentional cross-document test navigation. */
export async function retireDocument(page: Page): Promise<void> {
  let current: URL;
  try {
    current = new URL(page.url());
  } catch {
    return;
  }
  if (!['http:', 'https:'].includes(current.protocol)) return;
  await page.evaluate(() => {
    window.dispatchEvent(
      new PageTransitionEvent('pagehide', { persisted: false }),
    );
  });
  // The lifecycle binding disposes synchronously. Firefox may retain the
  // closing event stream long enough that networkidle is not a valid signal.
}

/**
 * Retires the page, then makes the test's intentional navigation. Retiring
 * disposes the client first, which aborts work still in flight (a draft that
 * was saving), so the page's leave guard may ask to stay; the browser's own
 * order asks before disposing. Playwright dismisses that prompt by default,
 * which cancels the navigation and waits out the test: this one leaves.
 */
export async function leaveDocument(
  page: Page,
  navigate: () => Promise<unknown>,
): Promise<void> {
  await retireDocument(page);
  const leave = (dialog: Dialog) =>
    void (dialog.type() === 'beforeunload'
      ? dialog.accept()
      : dialog.dismiss());
  page.on('dialog', leave);
  try {
    await navigate();
  } finally {
    page.off('dialog', leave);
  }
}

export async function reloadDocument(page: Page): Promise<void> {
  await leaveDocument(page, () => page.reload());
}

export async function openConversation(
  page: Page,
  id = 'p1-browser-a',
): Promise<void> {
  const opened = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/api/v1/conversations/${id}/open` &&
      response.ok(),
  );
  await leaveDocument(page, () => page.goto(`/app-v2/conversations/${id}`));
  await opened;
  await expect(
    page.getByLabel('Opening conversation', { exact: true }),
  ).toHaveCount(0);
  // History now loads by scrolling up; the transcript is the readiness signal.
  await expect(
    page.getByRole('log', { name: 'Conversation', exact: true }),
  ).toBeVisible();
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  await expect(composer(page)).toBeVisible();
  await expect(composer(page)).toHaveCount(1);
}

export async function newConversation(page: Page): Promise<string> {
  // A phone has no drawer (D1): it opens the installed app's New chat link.
  const phone = page.viewportSize()!.width < 768;
  await leaveDocument(page, () =>
    page.goto(phone ? '/app-v2/?new=chat' : '/app-v2/'),
  );
  // Home no longer shows a connected label (parity slice 1); the shell's
  // announced connection status is the stable readiness signal.
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  const newChat = page.getByRole('button', {
    name: 'New chat',
    exact: true,
  });
  if (!phone && !(await newChat.isVisible())) {
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  }
  if (!phone) await newChat.click();
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
  await expect(
    page.getByLabel('Opening conversation', { exact: true }),
  ).toHaveCount(0);
  await expect(composer(page)).toBeVisible();
  await expect(composer(page)).toHaveCount(1);
  const id = new URL(page.url()).pathname.split('/').at(-1);
  if (!id)
    throw new Error('New chat did not select its confirmed conversation');
  return id;
}

export async function markWorkspaceIdentity(page: Page): Promise<void> {
  await composer(page).evaluate((element) => {
    element.setAttribute('data-qa-composer-identity', 'retained');
  });
  await page
    .getByRole('log', { name: 'Conversation', includeHidden: true })
    .evaluate((element) => {
      element.setAttribute('data-qa-transcript-identity', 'retained');
    });
}

export async function assertWorkspaceIdentity(page: Page): Promise<void> {
  await expect(composer(page)).toHaveAttribute(
    'data-qa-composer-identity',
    'retained',
  );
  await expect(
    page.getByRole('log', { name: 'Conversation', includeHidden: true }),
  ).toHaveAttribute('data-qa-transcript-identity', 'retained');
}

export async function assertControlTextUnclipped(
  control: Locator,
): Promise<void> {
  // Playwright's helper can miscalculate a scroll container at CSS zoom in
  // Firefox. Exercise the browser's native nearest-edge scroll first.
  await control.evaluate((element) =>
    element.scrollIntoView({ block: 'nearest', inline: 'nearest' }),
  );
  await control.scrollIntoViewIfNeeded();
  // The visual-alignment contract intentionally compacts fine-pointer actions.
  // Touch and comfortable/compact-viewport controls retain the literal 44px
  // minimum; text clipping and actual hit testing below remain unchanged.
  const minimumHeight = await control.evaluate(() => {
    const controlSize = Number.parseFloat(
      getComputedStyle(document.documentElement).getPropertyValue(
        '--control-size',
      ),
    );
    return matchMedia('(pointer: coarse)').matches || controlSize >= 44
      ? 44
      : 34;
  });
  await expect
    .poll(() =>
      control.evaluate((element) => element.getBoundingClientRect().height),
    )
    .toBeGreaterThanOrEqual(minimumHeight);
  await expect
    .poll(
      async () => {
        const geometry = await control.evaluate((element) => {
          const range = document.createRange();
          range.selectNodeContents(element);
          const text = range.getBoundingClientRect();
          let top = 0,
            left = 0,
            bottom = innerHeight,
            right = innerWidth;
          const clipping: {
            tag: string;
            id: string;
            classes: string;
            top: number;
            right: number;
            bottom: number;
            left: number;
            overflowX: string;
            overflowY: string;
            clientHeight: number;
            scrollHeight: number;
            scrollTop: number;
          }[] = [];
          for (
            let parent = element.parentElement;
            parent;
            parent = parent.parentElement
          ) {
            const style = getComputedStyle(parent),
              box = parent.getBoundingClientRect(),
              scaleX = parent.offsetWidth ? box.width / parent.offsetWidth : 1,
              scaleY = parent.offsetHeight
                ? box.height / parent.offsetHeight
                : 1;
            if (
              /(auto|scroll|hidden|clip)/.test(style.overflowX) ||
              /(auto|scroll|hidden|clip)/.test(style.overflowY)
            )
              clipping.push({
                tag: parent.tagName,
                id: parent.id,
                classes: parent.className,
                top: box.top,
                right: box.right,
                bottom: box.bottom,
                left: box.left,
                overflowX: style.overflowX,
                overflowY: style.overflowY,
                clientHeight: parent.clientHeight,
                scrollHeight: parent.scrollHeight,
                scrollTop: parent.scrollTop,
              });
            if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
              top = Math.max(top, box.top + parent.clientTop * scaleY);
              bottom = Math.min(
                bottom,
                box.top + (parent.clientTop + parent.clientHeight) * scaleY,
              );
            }
            if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
              left = Math.max(left, box.left + parent.clientLeft * scaleX);
              right = Math.min(
                right,
                box.left + (parent.clientLeft + parent.clientWidth) * scaleX,
              );
            }
          }
          return {
            fits:
              text.height > 0 &&
              text.top >= top - 1 &&
              text.bottom <= bottom + 1 &&
              text.left >= left - 1 &&
              text.right <= right + 1,
            text: {
              top: text.top,
              right: text.right,
              bottom: text.bottom,
              left: text.left,
              width: text.width,
              height: text.height,
            },
            clip: { top, right, bottom, left },
            clipping,
          };
        });
        if (!geometry.fits)
          throw new Error(`Control text geometry: ${JSON.stringify(geometry)}`);
        return true;
      },
      { message: 'Control text must fit its clipping ancestors and viewport' },
    )
    .toBe(true);
}

export async function assertConversationSummaries(page: Page): Promise<void> {
  // Waiting messages show above the composer while some wait.
  const summary = page.locator('.composer .waiting-messages-title');
  if (await summary.count()) await assertControlTextUnclipped(summary);
}

export async function addReviewResourcePair(
  page: Page,
  deck: string,
): Promise<void> {
  for (const kind of ['artifact', 'workspace']) {
    await openAddResource(page);
    const setup = page.getByRole('dialog', {
      name: 'Add resource',
      exact: true,
    });
    if (kind === 'workspace') {
      await setup
        .getByRole('radio', { name: 'Code folder', exact: true })
        .click();
      await setup
        .getByRole('radio', { name: 'Open saved', exact: true })
        .click();
      await setup
        .getByRole('button', {
          name: `Phase 1 workspace Resource ID: ${(await fixtureResources(page)).workspace_id}`,
          exact: true,
        })
        .click();
      await setup
        .getByRole('button', { name: 'Add to this conversation', exact: true })
        .click();
    } else {
      await setup
        .getByRole('textbox', { name: 'Name (optional)', exact: true })
        .fill(deck);
      await setup
        .getByRole('button', { name: 'Create Deck', exact: true })
        .click();
    }
    await expect(setup).toBeHidden();
    if (page.viewportSize()!.width < 1024)
      await page
        .getByRole('button', { name: 'Back to conversation', exact: true })
        .click();
    // A new Deck opens in the side panel in place of Context: wait for it, so
    // the next Add resource is chosen from what stays on screen.
    else if (kind === 'artifact')
      await expect(
        page.getByRole('region', { name: 'Design preview', exact: true }),
      ).toBeVisible();
  }
}

export async function captureActualResourcePanels(
  page: Page,
  info: TestInfo,
  deck: string,
  label: string,
): Promise<void> {
  const desktop = page.viewportSize()!.width >= 1024;
  const context = page.getByRole('complementary', {
    name: 'Conversation details',
  });
  // Conversation details is pinned open on desktop, a header button on
  // tablets and an item in the header's menu on phones; reveal it if hidden.
  await showConversationDetails(page, context);
  await context.getByRole('button', { name: `${deck} Design` }).click();
  const preview = page.getByRole('region', {
    name: 'Design preview',
    exact: true,
  });
  await expect(preview).toBeVisible();
  await expect(preview.locator('iframe')).toBeVisible();
  const assertSlideVisible = async () => {
    const frame = preview.locator('iframe');
    await frame.scrollIntoViewIfNeeded();
    await expect
      .poll(
        () =>
          frame.evaluate((element) => {
            const box = element.getBoundingClientRect();
            let left = Math.max(0, box.left),
              right = Math.min(innerWidth, box.right);
            let top = Math.max(0, box.top),
              bottom = Math.min(innerHeight, box.bottom);
            for (
              let parent = element.parentElement;
              parent;
              parent = parent.parentElement
            ) {
              const style = getComputedStyle(parent),
                clip = parent.getBoundingClientRect(),
                scaleX = parent.offsetWidth
                  ? clip.width / parent.offsetWidth
                  : 1,
                scaleY = parent.offsetHeight
                  ? clip.height / parent.offsetHeight
                  : 1;
              if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
                left = Math.max(left, clip.left + parent.clientLeft * scaleX);
                right = Math.min(
                  right,
                  clip.left + (parent.clientLeft + parent.clientWidth) * scaleX,
                );
              }
              if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
                top = Math.max(top, clip.top + parent.clientTop * scaleY);
                bottom = Math.min(
                  bottom,
                  clip.top + (parent.clientTop + parent.clientHeight) * scaleY,
                );
              }
            }
            return (
              right - left >= 100 &&
              bottom - top >= 64 &&
              document.elementFromPoint(
                box.left + box.width / 2,
                box.top + box.height / 2,
              ) === element
            );
          }),
        {
          message:
            'Actual slide centre must be visible and hit-testable inside its dock',
        },
      )
      .toBe(true);
  };
  if (desktop) {
    const bottom = page.getByRole('region', {
      name: 'Bottom panels',
      exact: true,
    });
    if (
      !(await bottom
        .getByRole('region', { name: 'Design preview', exact: true })
        .count())
    ) {
      await page
        .getByRole('region', { name: 'Side panels', exact: true })
        .getByRole('button', { name: 'Panel actions', exact: true })
        .click();
      await page
        .getByRole('menuitem', { name: 'Move to bottom', exact: true })
        .click();
    }
    await expect(
      bottom.getByRole('region', { name: 'Design preview', exact: true }),
    ).toBeVisible();
  } else {
    await assertSlideVisible();
    await screenshot(page, info, `${label}-deck-compact`);
    await page
      .getByRole('button', { name: 'Back to conversation', exact: true })
      .click();
  }
  await showConversationDetails(page, context);
  await page
    .getByRole('complementary', { name: 'Conversation details' })
    .getByRole('button', { name: 'Phase 1 workspace Developer' })
    .click();
  const inspector = page.getByRole('region', {
    name: 'Phase 1 workspace inspector',
    exact: true,
  });
  await expect(inspector).toBeVisible();
  await expect(inspector).toContainText('Folder is not a Git repository');
  if (desktop) {
    await expect(
      page
        .getByRole('region', { name: 'Side panels', exact: true })
        .getByRole('region', {
          name: 'Phase 1 workspace inspector',
          exact: true,
        }),
    ).toBeVisible();
    await expect(preview).toBeVisible();
    await assertSlideVisible();
    await expect(composer(page)).toBeVisible();
    await assertConversationSummaries(page);
    await screenshot(page, info, `${label}-both-desktop-panels`);
  } else {
    await screenshot(page, info, `${label}-inspector-compact`);
    await page
      .getByRole('button', { name: 'Back to conversation', exact: true })
      .click();
    await expect(composer(page)).toBeVisible();
    await assertConversationSummaries(page);
  }
  await assertWorkspaceIdentity(page);
  await writeEvidence(info, `${label}-actual-panel-presence`, {
    desktop,
    deck,
    inspector: 'Phase 1 workspace inspector',
    composerCount: await composer(page).count(),
  });
}

/**
 * Add resource: the Context card's button where Context is on screen, else
 * the composer's + menu (tablets and phones show Context as a sheet). A
 * phone's is in + › Chat settings › Work in a folder or design (B2): the row
 * itself, or "Add a folder or design…" under it once one is bound.
 */
export async function openAddResource(page: Page): Promise<void> {
  const inline = page.getByRole('button', {
    name: 'Add resource',
    exact: true,
  });
  if (await inline.isVisible()) {
    await inline.click();
    return;
  }
  await page
    .getByRole('button', { name: 'Add files and more', exact: true })
    .click();
  const plusItem = page.getByRole('menuitem', {
    name: 'Add resource…',
    exact: true,
  });
  const chatSettings = page.getByRole('menuitem', { name: /^Chat settings/ });
  await expect(plusItem.or(chatSettings)).toBeVisible();
  if (await plusItem.isVisible()) {
    await plusItem.click();
    return;
  }
  await chatSettings.click();
  await page
    .getByRole('menuitem', { name: /^Work in a folder or design/ })
    .click();
  const add = page.getByRole('menuitem', {
    name: 'Add a folder or design…',
    exact: true,
  });
  const setup = page.getByRole('dialog', { name: 'Add resource', exact: true });
  await expect(add.or(setup)).toBeVisible();
  if (await add.isVisible()) await add.click();
}

/**
 * New chat from the sidebar, opening the drawer on a tablet. A phone has no
 * drawer (D1): it opens the installed app's New chat link.
 */
export async function clickNewChat(page: Page): Promise<void> {
  if (page.viewportSize()!.width < 768) {
    await page.goto('/app-v2/?new=chat');
    await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
    return;
  }
  // The collapsed rail and the full sidebar each have one; use the shown one.
  const newChat = page
    .getByRole('button', { name: 'New chat', exact: true })
    .filter({ visible: true });
  const toggle = page.getByRole('button', {
    name: 'Toggle navigation',
    exact: true,
  });
  // Wait for the shell before choosing: the sidebar, or the drawer toggle.
  await expect(newChat.or(toggle).first()).toBeVisible();
  if ((await newChat.count()) > 0) {
    await newChat.first().click();
    return;
  }
  await toggle.click();
  await page
    .getByRole('dialog', { name: 'Conversations' })
    .getByRole('button', { name: 'New chat', exact: true })
    .click();
}

/**
 * Shows the Conversation details card's controls: already pinned open on a
 * wide desktop chat, its header toggle on tablets, the header menu on phones.
 */
export async function revealContextControl(
  page: Page,
  name: string,
): Promise<void> {
  const control = page.getByRole('button', { name, exact: true });
  const card = page.getByRole('complementary', {
    name: 'Conversation details',
  });
  const context = page.getByRole('button', {
    name: 'Conversation details',
    exact: true,
  });
  const menu = page.getByRole('button', {
    name: 'Conversation menu',
    exact: true,
  });
  // Wait for the card or the header before choosing; an open card whose row
  // has not arrived yet must not be toggled closed.
  await expect(control.or(card).or(context).or(menu).first()).toBeVisible();
  if (!(await control.isVisible())) await showConversationDetails(page, card);
  await expect(control).toBeVisible();
}

/**
 * Shows the Conversation details card and returns it: pinned open on a wide
 * desktop chat, the header toggle when a panel narrows it or on tablets, the
 * header menu on phones.
 */
export async function revealContext(page: Page): Promise<Locator> {
  const card = page.getByRole('complementary', {
    name: 'Conversation details',
  });
  const context = page.getByRole('button', {
    name: 'Conversation details',
    exact: true,
  });
  const menu = page.getByRole('button', {
    name: 'Conversation menu',
    exact: true,
  });
  await expect(card.or(context).or(menu).first()).toBeVisible();
  await showConversationDetails(page, card);
  return card;
}

/** Closes the details sheet or floating card when it covers the chat. */
export async function dismissContext(page: Page): Promise<void> {
  const sheet = page.getByRole('dialog').filter({
    has: page.getByRole('complementary', { name: 'Conversation details' }),
  });
  if (await sheet.isVisible()) {
    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
  }
}

/**
 * Leaves open panels: Close all panels where the side region shows them,
 * Back to conversation where a compact panel covers the chat.
 */
export async function leavePanels(page: Page): Promise<void> {
  const close = page.getByRole('button', {
    name: 'Close all panels',
    exact: true,
  });
  const back = page.getByRole('button', {
    name: 'Back to conversation',
    exact: true,
  });
  if (await close.isVisible()) await close.click();
  else if (await back.isVisible()) await back.click();
}

/** ⌘K's dialog and its field: Workspace commands, or a phone's Search (D15). */
export function commandsDialog(page: Page): {
  dialog: Locator;
  field: Locator;
} {
  const phone = page.viewportSize()!.width < 768;
  const dialog = page.getByRole('dialog', {
    name: phone ? 'Search' : 'Workspace commands',
    exact: true,
  });
  const field = dialog.getByRole('searchbox', {
    name: phone
      ? 'Search chats, files and settings'
      : 'Find a workspace command',
    exact: true,
  });
  return { dialog, field };
}

/** Opens ⌘K from the conversation header; returns the control focus goes back to. */
export async function openCommands(
  page: Page,
): Promise<{ dialog: Locator; field: Locator; opener: Locator }> {
  const phone = page.viewportSize()!.width < 768;
  const search = page.getByRole('button', { name: 'Search', exact: true });
  if (phone && !(await search.isVisible())) {
    // A phone chat has no Search entry (D15: Search lives in the tabs); the
    // shortcut opens the same phone Search from the composer.
    const opener = composer(page);
    await opener.focus();
    await page.keyboard.press('ControlOrMeta+k');
    return { ...commandsDialog(page), opener };
  }
  const opener = await headerAction(
    page,
    phone ? 'Search' : 'Workspace commands',
  );
  return { ...commandsDialog(page), opener };
}

/**
 * Runs a conversation header action: its icon button on desktop and tablets,
 * the same item in the header's ⋯ menu on phones. Returns the control that
 * keeps focus afterwards (the icon, or the ⋯ trigger).
 */
/**
 * Open Conversation details if they are hidden. In a wide chat the header's
 * toggle says whether they are shown once the chat's agents and outputs are
 * known (5.6 K1); wait for that, as a person would see it, then press once.
 */
export async function showConversationDetails(
  page: Page,
  details: Locator,
): Promise<void> {
  const toggle = page.getByRole('button', {
    name: 'Conversation details',
    exact: true,
  });
  if (await toggle.isVisible())
    await expect(toggle).toHaveAttribute('aria-pressed', /^(true|false)$/);
  if (!(await details.isVisible()))
    await headerAction(page, 'Conversation details');
  await expect(details).toBeVisible();
}

export async function headerAction(page: Page, name: string): Promise<Locator> {
  const button = page.getByRole('button', { name, exact: true });
  const menu = page.getByRole('button', {
    name: 'Conversation menu',
    exact: true,
  });
  // The header re-renders after navigation; wait for it before choosing.
  // Right after a change of width the other one may still show for a moment.
  let used = button;
  await expect(async () => {
    used = (await button.isVisible()) ? button : menu;
    await used.click({ timeout: 2000 });
  }).toPass({ timeout: 15_000 });
  if (used === button) return button;
  await page
    .getByRole('menuitem', {
      name: name === 'Find' ? 'Find in conversation' : name,
      exact: true,
    })
    .click();
  return menu;
}

/** Whether this browser can draw the living Buddy (a build machine's Firefox has no WebGL). */
export function drawsBuddy(page: Page): Promise<boolean> {
  return page.evaluate(
    () => document.createElement('canvas').getContext('webgl2') !== null,
  );
}

/** The middle of *target* on the screen. The canvas draws its page smaller, which boundingBox() leaves out. */
export async function pointOnCanvas(frame: Locator, target: Locator) {
  const canvas = (await frame.boundingBox())!;
  const inside = await target.evaluate((element) => {
    const box = element.getBoundingClientRect();
    return {
      x: (box.x + box.width / 2) / window.innerWidth,
      y: (box.y + box.height / 2) / window.innerHeight,
    };
  });
  return [
    canvas.x + inside.x * canvas.width,
    canvas.y + inside.y * canvas.height,
  ] as const;
}

/** The canvas has shown the saved design and stopped reloading. */
export async function settledCanvas(region: Locator, frame: Locator) {
  let seen: string | null = null;
  await expect
    .poll(
      async () => {
        const now = await frame.getAttribute('srcdoc');
        const updating = await region
          .getByText('Updating preview…', { exact: true })
          .count();
        const settled = now !== null && now === seen && updating === 0;
        seen = now;
        return settled;
      },
      { intervals: [300] },
    )
    .toBe(true);
}
