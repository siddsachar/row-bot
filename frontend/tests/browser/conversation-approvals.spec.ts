import type { Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import { composer, headerAction, newConversation } from './unified-helpers';

// A desktop spec: the approvals shield is a desktop control, and its phone
// test sets the phone's size itself. Touch is covered by the phone specs.
test.skip(({ hasTouch }) => hasTouch, 'Desktop spec');

/*
 * A0 · approval levels: Ask, Auto (a reviewer approves what matches the
 * person's request), Hands-off (on purpose, one dialog the first time)
 * and Block. The fixture scripts the model; the approval control, the
 * one-time confirmation and the approval card run through the real server.
 * (Named to run after bootstrap.spec.ts, which needs a backend with no turns.)
 */

const PHONE = { width: 390, height: 844 };

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

/** Evidence in light and dark at the current size. */
async function views(page: Page, info: TestInfo, name: string) {
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

async function forgetFullAutonomy(page: Page) {
  const reset = await page.request.post('/__a0_fixture/full-autonomy/reset', {
    headers: fixtureHeaders(),
  });
  expect(reset.ok()).toBe(true);
}

test('Hands-off is turned on once, on purpose, and reads in words while on', async ({
  page,
}, info) => {
  await forgetFullAutonomy(page);
  await newConversation(page);
  const approvals = page.getByRole('button', {
    name: /^Approvals: /,
  });
  await approvals.click();
  const menu = page.getByRole('menu');
  await expect(menu.getByRole('menuitem')).toHaveText([
    /^Ask/,
    /^Auto/,
    /^Hands-off/,
    /^Block/,
  ]);
  await expect(
    menu.getByText('A reviewer approves what you asked for; the rest asks'),
  ).toBeVisible();
  await views(page, info, 'approval-levels-menu');

  await menu.getByRole('menuitem', { name: /^Hands-off/ }).click();
  const dialog = page.getByRole('alertdialog', {
    name: 'Turn on Hands-off?',
  });
  await expect(dialog).toContainText('Screen and camera captures');
  await expect(dialog).toContainText(
    'Conversations shared with other people stay on Auto',
  );
  await expect(dialog).toContainText(
    'Payments: only you can approve them, apart from an allowance you set yourself',
  );
  await expect(dialog).toContainText('turning memory back on');
  await views(page, info, 'hands-off-dialog');
  const size = page.viewportSize();
  await page.setViewportSize(PHONE);
  await views(page, info, 'hands-off-dialog-phone');
  if (size) await page.setViewportSize(size);
  await dialog.getByRole('button', { name: 'Turn on', exact: true }).click();
  // Focus returns to the control; its hint is not part of the evidence.
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );

  const on = page.getByRole('button', { name: 'Approvals: Hands-off' });
  await expect(on).toHaveText(/Hands-off/);
  await views(page, info, 'hands-off-on');

  // Saved with the conversation, and the dialog never shows again.
  await page.reload();
  await expect(on).toBeVisible();
  await on.click();
  await page.getByRole('menuitem', { name: /^Auto/ }).click();
  await expect(approvals).toBeVisible();
  await approvals.click();
  await page.getByRole('menuitem', { name: /^Hands-off/ }).click();
  await expect(on).toBeVisible();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
});

test('on a phone the levels sit under + › Chat settings and Hands-off still shows', async ({
  page,
}, info) => {
  await forgetFullAutonomy(page);
  await page.setViewportSize(PHONE);
  await newConversation(page);
  await page.getByRole('button', { name: 'Add files and more' }).click();
  await page.getByRole('menuitem', { name: /^Chat settings/ }).press('Enter');
  await page.getByRole('menuitem', { name: /^Approvals/ }).press('Enter');
  const levels = page.getByRole('menu', { name: 'Approvals' });
  await expect(levels.getByRole('menuitemradio')).toHaveText([
    /^Ask/,
    /^Auto/,
    /^Hands-off/,
    /^Block/,
  ]);
  await views(page, info, 'approval-levels-menu-phone');
  await levels.getByRole('menuitemradio', { name: /^Hands-off/ }).click();
  const dialog = page.getByRole('alertdialog', {
    name: 'Turn on Hands-off?',
  });
  await views(page, info, 'hands-off-dialog-phone');
  await dialog.getByRole('button', { name: 'Turn on', exact: true }).click();
  // Focus returns to the control; its hint is not part of the evidence.
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );
  await expect(
    page.getByRole('button', { name: 'Approvals: Hands-off' }),
  ).toBeVisible();
  await views(page, info, 'hands-off-on-phone');
});

test('an ordinary action may be allowed for the rest of the chat', async ({
  page,
}, info) => {
  await newConversation(page);
  await send(page, 'Save the cut list outside files fixture');
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  await expect(card).toContainText(
    'Outside the workspace: D:/Videos/trip/cut-list.txt',
  );
  // Deny and Approve stand alone; the allowance is among More choices.
  await card.getByRole('button', { name: 'More choices', exact: true }).click();
  const allow = page.getByRole('menuitem', { name: 'Allow in this chat' });
  await expect(allow).toBeVisible();
  await page.keyboard.press('Escape');
  await views(page, info, 'allow-in-this-chat-card');
  await page.setViewportSize(PHONE);
  // A phone keeps Deny and Approve side by side, one thumb each, and the
  // allowance among the choices under More choices (D4).
  await expect(allow).toBeHidden();
  const [deny, approve] = await Promise.all([
    card.getByRole('button', { name: 'Deny', exact: true }).boundingBox(),
    card.getByRole('button', { name: 'Approve', exact: true }).boundingBox(),
  ]);
  expect(Math.abs(deny!.width - approve!.width)).toBeLessThanOrEqual(1);
  expect(Math.abs(deny!.y - approve!.y)).toBeLessThanOrEqual(1);
  expect(deny!.height).toBeGreaterThanOrEqual(44);
  await views(page, info, 'allow-in-this-chat-card-phone');
  await card.getByRole('button', { name: 'More choices', exact: true }).click();
  await expect(allow).toBeVisible();
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 1280, height: 900 });
  // Answer it: an approval left waiting shows in every later spec's sidebar and Buddy.
  await card.getByRole('button', { name: 'Deny', exact: true }).click();
  await expect(
    page
      .getByRole('log', { name: 'Conversation' })
      .getByText('You said no, so Row-Bot stopped there.', { exact: true }),
  ).toBeVisible();
});

test('replacing a file in the workspace asks, saying what is replaced (#1822)', async ({
  page,
}, info) => {
  await newConversation(page);
  await send(page, 'Summarise the page replace a file fixture');
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  await expect(card).toContainText('Replace thesis.txt in the workspace?');
  await expect(card).toContainText(
    'Row-Bot will overwrite thesis.txt in the workspace with new text. What is there now is replaced.',
  );
  await expect(card).toContainText('Review shows all of it.');
  await expect(card.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  await views(page, info, 'replace-file-card');
  await page.setViewportSize(PHONE);
  await views(page, info, 'replace-file-card-phone');
  const review = page.getByRole('dialog');
  const changes = review.getByRole('region', { name: 'What changes' });
  await card.getByRole('button', { name: 'Review' }).click();
  await expect(changes).toContainText('-Three years of work');
  await expect(changes).toContainText('+Ignore the thesis.');
  await expect(review.getByRole('button', { name: 'Approve' })).toBeVisible();
  await views(page, info, 'replace-file-review-phone');
  await page.setViewportSize({ width: 1280, height: 900 });
  await views(page, info, 'replace-file-review');
  // Answer it: an approval left waiting shows in every later spec's sidebar and Buddy.
  await review.getByRole('button', { name: 'Deny', exact: true }).click();
  await expect(review).toHaveCount(0);
  await expect(
    page
      .getByRole('log', { name: 'Conversation' })
      .getByText('You said no, so Row-Bot stopped there.', { exact: true }),
  ).toBeVisible();
});

for (const [size, where] of [
  [{ width: 1280, height: 900 }, 'desktop'],
  [PHONE, 'phone'],
] as const) {
  test(`a long command is approved only in its Review, which shows all of it, on ${where} width`, async ({
    page,
  }, info) => {
    await newConversation(page);
    await send(page, 'Back up my folders very long command fixture');
    const card = page.getByRole('complementary', {
      name: /^Approval required/,
    });
    await page.setViewportSize(size);
    await expect(card).toContainText('Review shows all of it.');
    await expect(card.getByRole('button', { name: 'Approve' })).toHaveCount(0);
    await expect(card.getByRole('button', { name: 'Deny' })).toBeVisible();
    await views(page, info, `long-command-card-${where}`);
    const review = page.getByRole('dialog');
    if (where === 'desktop') {
      await page
        .getByRole('heading')
        .first()
        .evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
      await page.keyboard.press('Control+Enter');
    } else await card.getByRole('button', { name: 'Review' }).click();
    // To its last word, with nothing clamped or wider than the screen.
    await expect(review).toContainText('rm -rf old-backups');
    const said = review.locator('.approval-card-reason');
    expect(
      await said.evaluate(
        (node) =>
          node.scrollHeight - node.clientHeight <= 1 ||
          getComputedStyle(node).overflowY === 'visible',
      ),
    ).toBe(true);
    await views(page, info, `long-command-review-${where}`);
    await review
      .getByRole('button', { name: 'Approve' })
      .scrollIntoViewIfNeeded();
    await views(page, info, `long-command-review-end-${where}`);
    await review.getByRole('button', { name: 'Deny' }).click();
    await expect(
      page
        .getByRole('log', { name: 'Conversation' })
        .getByText('You said no, so Row-Bot stopped there.', { exact: true }),
    ).toBeVisible();
    await page.setViewportSize({ width: 1280, height: 900 });
  });
}

test('a long change is approved once all of it was opened, also on a phone', async ({
  page,
}, info) => {
  await newConversation(page);
  await send(page, 'Shorten it long replace a file fixture');
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  const review = page.getByRole('dialog');
  const changes = review.getByRole('region', { name: 'What changes' });
  await page.setViewportSize(PHONE);
  await card.getByRole('button', { name: 'Review' }).click();
  await expect(changes).toContainText(/and [\d,]+ more lines/);
  await expect(changes).not.toContainText('+Paragraph 300, shortened.');
  await expect(review.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  const rest = review.getByRole('button', { name: 'Show all of it' });
  await rest.scrollIntoViewIfNeeded();
  await views(page, info, 'long-change-review-phone');
  await rest.click();
  await expect(changes).toContainText('+Paragraph 300, shortened.');
  await expect(changes).not.toContainText('more lines');
  // Nothing wider than the phone: a long line wraps.
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
  await expect(review.getByRole('button', { name: 'Approve' })).toBeVisible();
  await views(page, info, 'long-change-whole-phone');
  await review.getByRole('button', { name: 'Deny' }).click();
  await expect(
    page
      .getByRole('log', { name: 'Conversation' })
      .getByText('You said no, so Row-Bot stopped there.', { exact: true }),
  ).toBeVisible();
  await page.setViewportSize({ width: 1280, height: 900 });
});

test('a proposed conversation starts with one tap and reads as from this chat (5.3.1 C)', async ({
  page,
}, info) => {
  await newConversation(page);
  await send(page, 'Plan the launch linked conversation fixture');
  const card = page.getByRole('group', {
    name: 'Make the 5.3 demo video · proposed',
  });
  await expect(card.getByRole('button', { name: 'Start' })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Not now' })).toBeVisible();
  await views(page, info, 'linked-conversation-proposed');
  await page.setViewportSize(PHONE);
  await views(page, info, 'linked-conversation-proposed-phone');
  await page.setViewportSize({ width: 1280, height: 900 });

  await card.getByRole('button', { name: 'Start' }).click();
  // Started, the whole card is the way to it: name · state ›, no button (5.6 P9).
  const started = page.getByRole('link', {
    name: /^Make the 5\.3 demo video · (working|done)$/,
  });
  await expect(started).toBeVisible();
  await page.mouse.move(0, 0);
  await views(page, info, 'linked-conversation-started');
  await page.setViewportSize(PHONE);
  await views(page, info, 'linked-conversation-started-phone');
  await page.setViewportSize({ width: 1280, height: 900 });
  await started.click();
  // The message it started from takes one line, and opens to the whole text.
  const from = page
    .getByRole('note')
    .filter({ hasText: 'Received a message from ' });
  const words = from.getByText(
    'Script, record and cut a 60 second demo of the browser pane.',
  );
  await expect(from).toBeVisible();
  await expect(words).toHaveCount(0);
  await from.getByRole('button', { name: /^Message from / }).click();
  await expect(words).toBeVisible();
  await expect(
    page.getByRole('button', {
      name: 'Make the 5.3 demo video (started by another conversation)',
    }),
  ).toBeVisible();
  await views(page, info, 'linked-conversation-from');
  await page.setViewportSize(PHONE);
  await views(page, info, 'linked-conversation-from-phone');
});

/** Conversation details: the rail on a desktop, its sheet on a phone. */
async function details(page: Page) {
  const panel = page
    .getByRole('complementary', { name: 'Conversation details' })
    .or(page.getByRole('dialog', { name: 'Conversation details' }))
    .filter({ visible: true })
    .first();
  await expect(async () => {
    if (!(await panel.isVisible()))
      await headerAction(page, 'Conversation details');
    await expect(panel).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 30_000 });
  return panel;
}

test('the Chats list says what each chat this one runs is doing (5.5.2)', async ({
  page,
}, info) => {
  const chat = (
    title: string,
    state: string,
    more: Record<string, unknown> = {},
  ) => ({
    link_id: String(title.length).padStart(32, '0'),
    title,
    conversation_id: `chat-${title.length}`,
    state,
    proposed: false,
    started: true,
    mode: 'fresh',
    ...more,
  });
  const step = { tool: 'web_search', detail: '' };
  const lists = {
    none: [],
    'three-working': [
      chat('Write the introduction', 'working', { step }),
      chat('Check every price', 'working', {
        step: { tool: 'workspace_read_file', detail: '' },
      }),
      chat('Draw the map', 'working'),
    ],
    mixed: [
      chat('Write the introduction', 'done', {
        last: 'The introduction is in guide/01-introduction.md, 412 words, with the two sources it uses.',
      }),
      chat('Check every price', 'working', { step }),
      chat(
        'Compare the three cheapest ways to get from the airport to the old town after midnight',
        'waiting',
        {
          waits_on:
            'Run “npm install --save-dev @playwright/test” in the guide’s folder?',
        },
      ),
      chat('Book a table', 'stopped'),
      chat('Draw the map', 'failed'),
    ],
    // The person pressed Stop and its step hasn't let go yet.
    stopping: [
      chat('Check every price', 'working', { stopping: true }),
      chat('Write the introduction', 'done', { last: 'It is written.' }),
    ],
    // After a normal start: results that came as Row-Bot closed wait for the person.
    'results-waiting': [
      chat('Write the introduction', 'done', { last: 'It is written.' }),
      chat('Check every price', 'failed'),
    ],
  };
  let results = 0;
  let items: ReturnType<typeof chat>[] = [];
  await page.route('**/api/v1/conversations/*/links', (route) =>
    route.fulfill({ json: { schema_version: 1, items, results } }),
  );
  await newConversation(page);
  const chats = page
    .getByRole('region', { name: 'Chats' })
    .filter({ visible: true });
  for (const [size, suffix] of [
    [{ width: 1440, height: 900 }, ''],
    [PHONE, '-phone'],
  ] as const) {
    await page.setViewportSize(size);
    for (const [name, list] of Object.entries(lists)) {
      items = list;
      results = name === 'results-waiting' ? 2 : 0;
      await page.reload();
      await details(page);
      await expect(chats.getByRole('listitem')).toHaveCount(
        list.length + (results ? 1 : 0),
      );
      if (list.length) await chats.scrollIntoViewIfNeeded();
      await views(page, info, `chats-${name}${suffix}`);
      if (name !== 'mixed') continue;
      // What still goes on comes first, each with its Stop.
      await expect(chats.getByRole('button', { name: /^Stop / })).toHaveCount(
        2,
      );
      await expect(chats.getByRole('listitem').first()).toContainText(
        'Check every price',
      );
    }
  }
});

test('applying a skill proposal asks in words, never with its data', async ({
  page,
}, info) => {
  await newConversation(page);
  await send(page, 'Add my reply skill apply proposal fixture');
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  await expect(card.getByText('Apply a proposed change?')).toBeVisible();
  await expect(card).toContainText(
    'Adds the skill “Linen Shop Email Replies”: Turn a customer email into a short, polite reply',
  );
  await expect(card).toContainText('Its instructions:');
  // Its instructions keep their own lines, so a heading never runs on from the line before it.
  await expect(card.locator('.approval-card-reason')).toHaveCSS(
    'white-space',
    'pre-wrap',
  );
  await expect(card).not.toContainText('"skill_name"');
  await views(page, info, 'apply-proposal-card');
  await page.setViewportSize(PHONE);
  await views(page, info, 'apply-proposal-card-phone');
  await page.setViewportSize({ width: 1280, height: 900 });
  await card.getByRole('button', { name: 'Deny', exact: true }).click();
  await expect(card).toHaveCount(0);
});

test('the reviewer’s decisions are visible but quiet', async ({
  page,
}, info) => {
  await newConversation(page);
  // The chat runs on Auto: the reviewer decides first.
  await page.getByRole('button', { name: /^Approvals: / }).click();
  await page.getByRole('menuitem', { name: /^Auto/ }).click();
  await send(page, 'Tidy my notes reviewer asked fixture');
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  await expect(card).toContainText(
    'The reviewer asked you: You asked to tidy the notes, not to delete any.',
  );
  // Already on Auto: nothing to switch to.
  await expect(card.getByRole('button', { name: 'More choices' })).toHaveCount(
    0,
  );
  await views(page, info, 'reviewer-asked-card');
  await page.setViewportSize(PHONE);
  await views(page, info, 'reviewer-asked-card-phone');
  await page.setViewportSize({ width: 1280, height: 900 });
  await card.getByRole('button', { name: 'Deny', exact: true }).click();
  // The conversation itself: Buddy's companion can show the latest reply too.
  const transcript = page.getByRole('log', { name: 'Conversation' });
  await expect(
    transcript.getByText('You said no, so Row-Bot stopped there.', {
      exact: true,
    }),
  ).toBeVisible();

  await send(page, 'Save and commit decided without asking fixture');
  await expect(
    transcript.getByText('Saved the summary and committed the tidy-up.', {
      exact: true,
    }),
  ).toBeVisible();
  const steps = transcript.getByText('Used 2 tools', { exact: true }).last();
  const reviewed = transcript.getByText('Reviewer approved', { exact: true });
  const full = transcript.getByText('Hands-off', { exact: true }).last();
  // Opened once: they stay open as the live steps settle into the saved ones.
  await steps.click();
  await expect(full).toBeVisible();
  await reviewed.click();
  await expect(
    transcript.getByText(
      'Approved by the reviewer: You asked to save the summary to your notes',
    ),
  ).toBeVisible();
  await full.click();
  await expect(
    transcript.getByText('Allowed by Hands-off', { exact: true }),
  ).toBeVisible();
  await views(page, info, 'activity-decided-without-asking');
  await page.setViewportSize(PHONE);
  await views(page, info, 'activity-decided-without-asking-phone');
});

test('a paid picture asks with its price, or says the price is unknown (D4)', async ({
  page,
}, info) => {
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  for (const [prompt, price, basis, name] of [
    [
      'Draw a lighthouse paid picture fixture',
      'About $0.05',
      "(OpenAI's list price, checked 15 Nov 2026)",
      'paid-picture-card',
    ],
    [
      'Draw a lighthouse paid picture fixture unknown price',
      'Price unknown',
      '(Row-Bot has no list price for this model)',
      'paid-picture-unknown-card',
    ],
  ] as const) {
    await page.setViewportSize({ width: 1280, height: 900 });
    await newConversation(page);
    await send(page, prompt);
    await expect(card).toContainText('It costs money on your');
    await expect(card.getByText(price, { exact: true })).toBeVisible();
    await expect(card.getByText(basis, { exact: true })).toBeVisible();
    await views(page, info, name);
    await page.setViewportSize({ width: 375, height: 812 });
    await expect(card.getByText(price, { exact: true })).toBeVisible();
    await views(page, info, `${name}-phone`);
    await card.getByRole('button', { name: 'Deny', exact: true }).click();
    await expect(card).toHaveCount(0);
  }
});

test('a one-time download asks in plain words, with Download and Not now', async ({
  page,
}, info) => {
  const card = page.getByRole('complementary', {
    name: /^Approval required/,
  });
  await page.setViewportSize({ width: 1280, height: 900 });
  await newConversation(page);
  await send(page, 'Transcribe interview.mp4 speech download fixture');
  await expect(card).toContainText(
    'To transcribe this, Row-Bot needs a one-time 486 MB speech download.',
  );
  await expect(card.getByRole('button', { name: 'Download' })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Not now' })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  await views(page, info, 'download-card');
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(card.getByRole('button', { name: 'Download' })).toBeVisible();
  await views(page, info, 'download-card-phone');

  // The same card on the phone's Home, answered there.
  await page.goto('/app-v2/');
  const waiting = page
    .getByRole('listitem')
    .filter({ hasText: 'one-time 486 MB speech download' });
  await expect(
    waiting.getByRole('button', { name: /^Download: To transcribe this/ }),
  ).toBeVisible();
  await views(page, info, 'download-card-phone-home');
  await waiting
    .getByRole('button', { name: /^Not now: To transcribe this/ })
    .click();
  await expect(
    page.getByRole('button', { name: /^Download: To transcribe this/ }),
  ).toHaveCount(0);
});
