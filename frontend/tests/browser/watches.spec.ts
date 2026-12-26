import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  dismissNotices,
  fixtureState,
  newConversation,
} from './unified-helpers';

/*
 * B4 · a watch: a page, a command or a question checked on a schedule, which
 * speaks up only when it changes. The fixture seeds watches as records whose
 * next check is a day away, so nothing runs while the spec looks at their
 * cards; a page watch set with /watch reads a synthetic page.
 */

const PHONE = { width: 375, height: 812 };
const DESKTOP = { width: 1280, height: 900 };

async function views(page: Page, info: TestInfo, name: string, focus: Locator) {
  await dismissNotices(page);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await focus.scrollIntoViewIfNeeded();
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

/**
 * Evidence at desktop and phone size, light and dark. `phone` is what a
 * phone shows in its place, when that differs (C2: a workflow's sheet, or
 * "Open this on your computer" for its editor and settings).
 */
async function everywhere(
  page: Page,
  info: TestInfo,
  name: string,
  focus: Locator,
  phone: Locator = focus,
) {
  await views(page, info, name, focus);
  await page.setViewportSize(PHONE);
  await views(page, info, `${name}-phone`, phone);
  await page.setViewportSize(DESKTOP);
}

async function seed(
  page: Page,
  conversation: string,
  state: string,
  mode = 'judged',
  more: { every_minutes?: number; project?: boolean } = {},
) {
  const seeded = await page.request.post('/__b4_fixture/watch', {
    headers: fixtureHeaders(),
    data: { conversation_id: conversation, state, mode, ...more },
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);
}

async function reset(page: Page) {
  const done = await page.request.post('/__b4_fixture/reset', {
    headers: fixtureHeaders(),
  });
  expect(done.ok(), await done.text()).toBe(true);
}

function card(page: Page) {
  return page
    .getByRole('region', { name: 'Waiting', exact: true })
    .locator('.watch-card');
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  await reset(page);
});
test.afterEach(async ({ page }) => {
  await reset(page);
});

test('a watch card shows its last check and what it used, with Check now, Pause and Stop', async ({
  page,
}, info) => {
  const conversation = await newConversation(page);
  await seed(page, conversation, 'watching');
  const watch = card(page);
  await expect(watch).toContainText('Watching PR 590 is ready to merge');
  await expect(watch).toContainText(
    'Every 30 minutes · 1 of 20 changes · 12k tokens · $0.04',
  );
  await expect(watch).toContainText(': Checks still running (3 of 5).');
  for (const name of ['Check now', 'Pause watching', 'Stop watching'])
    await expect(
      watch.getByRole('button', { name, exact: true }),
    ).toBeVisible();
  await everywhere(page, info, 'watch-watching', watch);

  await watch.getByRole('button', { name: 'Pause watching' }).click();
  await expect(watch).toContainText('Paused: PR 590 is ready to merge');
  await expect(watch.getByRole('button', { name: 'Check now' })).toHaveCount(0);
  await everywhere(page, info, 'watch-paused', watch);
  await watch.getByRole('button', { name: 'Resume watching' }).click();
  await expect(watch).toContainText('Watching PR 590 is ready to merge');

  await watch.getByRole('button', { name: 'Stop watching' }).click();
  await expect(watch).toHaveCount(0);

  await seed(page, conversation, 'trouble', 'command');
  await expect(card(page)).toHaveClass(/is-trouble/);
  await expect(card(page)).toContainText(
    "Couldn't check: it didn't finish in 60 seconds",
  );
  await everywhere(page, info, 'watch-trouble', card(page));
});

test('the header says what the chat waits for, and opens its details (V18)', async ({
  page,
}, info) => {
  const conversation = await newConversation(page);
  await seed(page, conversation, 'watching');
  const header = page.locator('header.conversation-heading');
  const chip = header.locator('.conversation-waiting-chip');
  await expect(chip).toHaveText('Watching PR 590 is ready to merge');
  await expect(chip).toHaveAttribute(
    'title',
    'PR 590 is ready to merge: every 30 minutes',
  );
  await everywhere(page, info, 'watch-header', header);

  await chip.click();
  const details = page.getByRole('complementary', {
    name: 'Conversation details',
  });
  await expect(details.locator('.watch-card')).toContainText(
    'Watching PR 590 is ready to merge',
  );
  // Details stay open for the next chat: closed again for the next test.
  await page
    .getByRole('button', { name: 'Conversation details', exact: true })
    .click();
  await expect(details).toHaveCount(0);
});

test('a watch made before the window’s live stream says where things stand still shows', async ({
  page,
}) => {
  // The window's screens read as they open; its first live frame came after
  // the watch was made, so nothing read the waits again (CI, 14 Dec).
  const hold = await page.request.post('/__b4_fixture/live/hold', {
    headers: fixtureHeaders(),
  });
  expect(hold.ok(), await hold.text()).toBe(true);
  const conversation = await newConversation(page);
  await seed(page, conversation, 'watching');
  const release = await page.request.post('/__b4_fixture/live/release', {
    headers: fixtureHeaders(),
  });
  expect(release.ok(), await release.text()).toBe(true);
  await expect(
    page
      .locator('header.conversation-heading')
      .locator('.conversation-waiting-chip'),
  ).toHaveText('Watching PR 590 is ready to merge');
});

test('/watch with a page sets a watch at once, with no model call, and the palette says how', async ({
  page,
}, info) => {
  await newConversation(page);
  const before = (await fixtureState(page)).calls.length;
  // The palette shows while the composer holds "/wat": dismissing a notice or
  // resizing can close it, so it is opened again before each picture.
  const option = page
    .getByRole('listbox', { name: 'Slash commands' })
    .getByRole('option', { name: '/watch Watch' });
  for (const [size, suffix] of [
    [DESKTOP, ''],
    [PHONE, '-phone'],
  ] as const) {
    await page.setViewportSize(size);
    await dismissNotices(page);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await composer(page).fill('');
      await composer(page).fill('/wat');
      await expect(option).toContainText(
        '/watch [interval] page, `command` or what to watch',
      );
      await assertNoOverflow(page);
      await screenshot(page, info, `watch-hint${suffix}-${appearance}`);
    }
  }
  await page.setViewportSize(DESKTOP);
  await page.emulateMedia({ colorScheme: 'light' });

  await composer(page).fill('/watch 10m https://status.example.com');
  await composer(page).press('Escape');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(
    page.getByText('Watching. Row-Bot speaks up here only when it changes.', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(card(page)).toContainText('Watching https://status.example.com');
  await expect(card(page)).toContainText('Every 10 minutes');
  await expect(composer(page)).toHaveValue('');
  expect((await fixtureState(page)).calls).toHaveLength(before);
});

/** Whether the middle of `target` is what a tap there reaches: nothing covers it. */
function reachable(target: Locator) {
  return target.evaluate((element) => {
    const box = element.getBoundingClientRect();
    const hit = document.elementFromPoint(
      box.left + box.width / 2,
      box.top + box.height / 2,
    );
    return Boolean(hit && (hit === element || element.contains(hit)));
  });
}

test('on a phone the Waiting strip covers nothing: an empty chat scrolls on under a fade, a chat keeps its last reply above it', async ({
  page,
}, info) => {
  await page.setViewportSize(PHONE);
  const conversation = await newConversation(page);
  // Two watches: a compact line each.
  await seed(page, conversation, 'capped', 'command');
  await seed(page, conversation, 'trouble');
  const strip = page.getByRole('region', { name: 'Waiting', exact: true });
  const rows = strip.locator('.waits-compact-row');
  await expect(rows).toHaveCount(2);
  await dismissNotices(page);
  const transcript = page.getByRole('log', { name: 'Conversation' });
  const more = page.getByRole('button', { name: 'More ideas' });
  const hides = () =>
    transcript.evaluate(
      (element) => element.scrollHeight > element.clientHeight + 1,
    );
  // The fade shows only where something is hidden: with all of it in sight,
  // none.
  if (await hides())
    await expect(transcript).toHaveAttribute('data-clipped', 'end');
  else await expect(transcript).not.toHaveAttribute('data-clipped');
  // On a short phone the suggestions run on under the strip: the cut edge
  // fades, and nothing sits on them.
  await page.setViewportSize({ width: 375, height: 667 });
  await expect.poll(hides).toBe(true);
  await expect(transcript).toHaveAttribute('data-clipped', 'end');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `watch-strip-empty-chat-phone-${appearance}`);
  }
  await transcript.evaluate((element) =>
    element.scrollTo(0, element.scrollHeight),
  );
  await expect(transcript).toHaveAttribute('data-clipped', 'start');
  await expect(more).toBeInViewport({ ratio: 1 });
  expect(await reachable(more)).toBe(true);
  // A chat with no messages has no Latest to go to.
  await expect(
    page.getByRole('button', { name: 'Latest messages' }),
  ).toHaveCount(0);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(
      page,
      info,
      `watch-strip-empty-chat-end-phone-${appearance}`,
    );
  }
  await page.emulateMedia({ colorScheme: 'light' });

  // A chat of three exchanges, on a short phone, opens at its last reply,
  // whole above the strip.
  const seeded = await page.request.post('/__b1_fixture/seed', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);
  await seed(page, 'b1-workshop-chat', 'capped', 'command');
  await seed(page, 'b1-workshop-chat', 'trouble');
  await page.setViewportSize({ width: 375, height: 667 });
  await page.goto('/app-v2/conversations/b1-workshop-chat');
  await expect(rows).toHaveCount(2);
  const last = page
    .getByRole('article', { name: 'Row-Bot message' })
    .last()
    .getByText('Welcome, neighbours');
  await expect(last).toBeInViewport({ ratio: 1 });
  expect(await reachable(last)).toBe(true);
  await expect(transcript).not.toHaveAttribute('data-clipped');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `watch-strip-chat-end-phone-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
});

test('an ended watch offers to become a workflow; saving the workflow puts the watch away', async ({
  page,
}, info) => {
  const conversation = await newConversation(page);
  await seed(page, conversation, 'capped', 'command');
  const watch = card(page);
  await expect(watch).toContainText('Stopped watching CI on PR 590');
  await expect(watch).toContainText('Stopped after 20 changes.');
  const make = watch.getByRole('button', { name: 'Make this a workflow' });
  await expect(make).toBeVisible();
  await everywhere(page, info, 'watch-ended', watch);

  await make.click();
  await expect(page).toHaveURL(/tab=workflows/);
  const editor = page.getByRole('region', { name: 'Workflow editor' });
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue(
    'Watch: CI on PR 590',
  );
  await expect(page.getByRole('textbox', { name: /^Message 1/ })).toHaveValue(
    /^Run `gh pr checks 590` and compare its output with the last run/,
  );
  await everywhere(
    page,
    info,
    'watch-workflow-editor',
    page.getByLabel('Name', { exact: true }),
    // A phone edits workflows on the computer (C2, D11 A).
    page.getByRole('region', { name: 'The workflow editor' }),
  );
  await page
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(editor).toHaveCount(0);

  await page.goto(`/app-v2/conversations/${conversation}`);
  await expect(composer(page)).toBeVisible();
  await expect(card(page)).toHaveCount(0);
});

test('on a phone an ended watch becomes a workflow in the chat: a sheet says what it will do, Cancel keeps the watch, Create opens the new workflow, where it turns off', async ({
  page,
}, info) => {
  await page.setViewportSize(PHONE);
  const conversation = await newConversation(page);
  await seed(page, conversation, 'expired', 'command', {
    every_minutes: 1440,
    project: true,
  });
  const make = card(page).getByRole('button', { name: 'Make this a workflow' });
  const review = page.getByRole('dialog', { name: 'Make this a workflow' });
  await make.click();
  await expect(review.locator('dl > div')).toHaveText([
    'NameWatch: CI on PR 590',
    /^SendsRun `gh pr checks 590` and compare its output with the last run/,
    'How oftenEvery day',
    'ProjectRelease 5.6',
    /^Approvals(Ask|Auto|Block)/,
  ]);
  // Opened with a press, not a key: no focus ring on its Close.
  await expect(review.locator(':focus-visible')).toHaveCount(0);
  await views(page, info, 'watch-workflow-phone-sheet', review);
  const level = await review
    .locator('dl > div')
    .last()
    .locator('dd')
    .innerText();

  // Cancel, and Back, change nothing: the chat and the watch stay.
  await review.getByRole('button', { name: 'Cancel' }).click();
  await expect(review).toHaveCount(0);
  await expect(make).toBeFocused();
  await expect(card(page)).toContainText('Stopped watching CI on PR 590');
  await make.click();
  await expect(review).toBeVisible();
  await page.goBack();
  await expect(review).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`/conversations/${conversation}`));

  // A double tap makes one, and its own sheet opens.
  await make.click();
  await review.getByRole('button', { name: 'Create workflow' }).dblclick();
  const made = page.getByRole('dialog', { name: 'Watch: CI on PR 590' });
  await expect(made).toBeVisible();
  await expect(made).toContainText('Every day');
  await expect(made).toContainText('Release 5.6');
  await expect(made).toContainText(
    {
      Ask: 'Asks before actions',
      Auto: 'Auto approvals',
      Block: 'Blocks actions',
    }[level.split('\n')[0]]!,
  );
  await views(page, info, 'watch-workflow-phone-made', made);
  await made.locator('.toggle-control').click();
  await expect(
    made.getByRole('switch', { name: 'Turn on workflow: Watch: CI on PR 590' }),
  ).not.toBeChecked();
  await made.getByRole('button', { name: 'Close dialog' }).click();
  await expect(made).toHaveCount(0);
  await expect(
    page
      .getByRole('list', { name: 'Workflows' })
      .getByRole('listitem')
      .filter({ hasText: 'Watch: CI on PR 590' }),
  ).toHaveCount(1);

  // The watch ended with it.
  await page.goto(`/app-v2/conversations/${conversation}`);
  await expect(composer(page)).toBeVisible();
  await expect(card(page)).toHaveCount(0);
});

test('on a phone, a watch pressed while its new chat still opens gets the focus back after Cancel', async ({
  page,
}) => {
  await page.setViewportSize(PHONE);
  const hold = async (pattern: RegExp) => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route(pattern, async (route) => {
      await held;
      await route.continue();
    });
    return release;
  };
  const open = await hold(/\/conversations\/[^/]+\/open$/);
  await page.goto('/app-v2/?new=chat');
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
  const conversation = new URL(page.url()).pathname.split('/').at(-1)!;
  await seed(page, conversation, 'expired', 'command');
  const make = card(page).getByRole('button', { name: 'Make this a workflow' });
  await expect(make).toBeVisible();
  const read = await hold(/\/api\/v1\/waits$/);
  await make.click();
  // The chat has opened: it follows what happens there now.
  const following = page.waitForResponse(/\/subscriptions$/);
  open();
  await following;
  await expect(make).toBeFocused();
  read();
  const review = page.getByRole('dialog', { name: 'Make this a workflow' });
  await review.getByRole('button', { name: 'Cancel' }).click();
  await expect(review).toHaveCount(0);
  await expect(make).toBeFocused();
});

test('a watch that could not be put away when its workflow was saved keeps its card, which says so', async ({
  page,
}, info) => {
  // Chromium says the stop it never sent failed; WebKit's line gives no reason,
  // and the evidence leaves it out.
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'watches',
      fixture: 'a stop that never reaches the server',
      signature: 'Failed to load resource: net::ERR_FAILED',
      count: 1,
      upTo: true,
    }),
  });
  const conversation = await newConversation(page);
  // A second watch: on a phone the strip shows a line each.
  await seed(page, conversation, 'watching');
  await seed(page, conversation, 'capped', 'command');
  await page.reload();
  const watch = card(page).filter({ hasText: 'CI on PR 590' });
  await watch.getByRole('button', { name: 'Make this a workflow' }).click();
  await expect(page).toHaveURL(/tab=workflows/);
  // The stop never reaches the server.
  await page.route('**/api/v1/waits/*/stop', (route) => route.abort('failed'));
  await page
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(
    page.getByRole('region', { name: 'Workflow editor' }),
  ).toHaveCount(0);

  // Back to the chat in the app: the watch still runs, and its card says so.
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`/conversations/${conversation}`));
  await expect(watch).toContainText('Stopped watching CI on PR 590');
  await expect(watch).toContainText('Couldn’t put this watch away. Try again.');
  await dismissNotices(page);
  await watch.scrollIntoViewIfNeeded();
  await assertNoOverflow(page);
  await screenshot(page, info, 'watch-unstopped-light');
  // On a phone, a line each: the problem stays under its line while it's
  // closed, as the strip's other problems do.
  await page.setViewportSize(PHONE);
  const strip = page.getByRole('region', { name: 'Waiting', exact: true });
  const line = strip
    .locator('.waits-compact')
    .filter({ hasText: 'CI on PR 590' });
  await expect(strip.locator('.waits-compact-row')).toHaveCount(2);
  await expect(card(page)).toHaveCount(0);
  await expect(line.locator('.waits-compact-problem')).toHaveText(
    'Couldn’t put this watch away. Try again.',
  );
  await expect(
    strip
      .locator('.waits-compact')
      .filter({ hasText: 'PR 590 is ready to merge' })
      .locator('.waits-compact-problem'),
  ).toHaveCount(0);
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await line.scrollIntoViewIfNeeded();
  await assertNoOverflow(page);
  await screenshot(page, info, 'watch-unstopped-phone-dark');
  await page.emulateMedia({ colorScheme: 'light' });
  // Open, its card (under the line, without the name again) says so instead.
  await line.locator('.waits-compact-row').click();
  await expect(line.locator('.watch-card')).toContainText(
    'Couldn’t put this watch away. Try again.',
  );
  await expect(line.locator('.waits-compact-problem')).toHaveCount(0);

  // Trying again puts it away.
  await page.unroute('**/api/v1/waits/*/stop');
  await line.getByRole('button', { name: 'Dismiss' }).click();
  await expect(line).toHaveCount(0);
  await expect(strip.locator('.waits-compact-row')).toHaveCount(0);
});

test('on a phone the Waiting strip stays within a quarter of the screen: a line per watch past one, a count past two, a problem in sight', async ({
  page,
}, info) => {
  const strip = page.getByRole('region', { name: 'Waiting', exact: true });
  const share = () =>
    strip.evaluate(
      (element) => element.getBoundingClientRect().height / window.innerHeight,
    );
  const shots = async (name: string) => {
    await dismissNotices(page);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `${name}-${appearance}`);
    }
    await page.emulateMedia({ colorScheme: 'light' });
  };
  await page.setViewportSize(PHONE);
  const conversation = await newConversation(page);
  const reload = async (count: number) => {
    await page.reload();
    await expect(composer(page)).toBeVisible();
    await expect(
      page.getByRole('heading', { name: 'What would you like to work on?' }),
    ).toBeVisible();
    await expect(strip).toBeVisible();
    if (count < 3) await expect(card(page)).toHaveCount(count === 1 ? 1 : 0);
  };

  // One watch: its card, whole. The header says nothing the strip says.
  await seed(page, conversation, 'watching');
  await reload(1);
  await expect(strip.getByRole('button', { name: 'Check now' })).toBeVisible();
  await expect(page.locator('.conversation-waiting-chip')).toHaveCount(0);
  await shots('watch-strip-1-phone');

  // Two: a line each, the problem under its line.
  await seed(page, conversation, 'trouble');
  await reload(2);
  const rows = strip.locator('.waits-compact-row');
  await expect(rows).toHaveCount(2);
  await expect(strip.locator('.waits-compact-problem')).toHaveText(
    /Couldn’t check|Couldn't check/,
  );
  await expect(strip.getByRole('button', { name: 'Check now' })).toHaveCount(0);
  expect(await share()).toBeLessThanOrEqual(0.25);
  await shots('watch-strip-2-phone');
  // A tap opens that one watch's card under its line, and closes it again.
  await rows.first().click();
  await expect(rows.first()).toHaveAttribute('aria-expanded', 'true');
  await expect(card(page)).toHaveCount(1);
  await shots('watch-strip-2-open-phone');
  await rows.first().click();
  await expect(card(page)).toHaveCount(0);

  // Three: a count, with the problem still in sight.
  await seed(page, conversation, 'capped', 'command');
  await reload(3);
  await expect(strip.getByText('3 waiting')).toBeVisible();
  await expect(rows).toHaveCount(1);
  await expect(strip.locator('.waits-compact-problem')).toBeVisible();
  expect(await share()).toBeLessThanOrEqual(0.25);
  await shots('watch-strip-3-phone');
  await strip.getByRole('button', { name: 'Show', exact: true }).click();
  await expect(rows).toHaveCount(3);
  await shots('watch-strip-3-shown-phone');

  // A computer is as it was: a card each, and the header's chip.
  await page.setViewportSize(DESKTOP);
  await page.reload();
  await expect(card(page)).toHaveCount(3);
  await expect(strip.locator('.waits-compact-row')).toHaveCount(0);
  await expect(page.locator('.conversation-waiting-chip')).toBeVisible();
  await shots('watch-strip-3-desktop');
});
