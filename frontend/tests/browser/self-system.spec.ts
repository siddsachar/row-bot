import type { Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { composer, newConversation } from './unified-helpers';
import { fixtureHeaders } from './surface-helpers';

/*
 * Row-Bot Self: a how-to answered from Row-Bot's own guides, each setting a
 * chip that opens its row, the cited guide in its sheet, a setting change
 * asked in words, and Undo on a change Row-Bot made. The fixture scripts the
 * model; the settings, guides and Undo owners are real.
 */

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

/** The same screen in light and dark, for the SOTA UX review. */
async function bothThemes(page: Page, testInfo: TestInfo, name: string) {
  await screenshot(page, testInfo, `${name}-light`);
  await page.emulateMedia({ colorScheme: 'dark' });
  await screenshot(page, testInfo, `${name}-dark`);
  await page.emulateMedia({ colorScheme: 'light' });
}

test('a how-to links each setting to its row, cites its guide, and Row-Bot’s change can be undone', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  await send(
    page,
    'How do I change when the dream cycle runs? self guide fixture',
  );
  const chip = page.getByRole('link', {
    name: 'Memory & documents › Dream Cycle',
    exact: true,
  });
  await expect(chip).toBeVisible();
  const card = page.getByRole('group', { name: 'Changed Dream Cycle' });
  await expect(card).toContainText('Changed Dream Cycle to 2:00–6:00');
  await bothThemes(page, testInfo, 'self-guide-answer');

  // The guide opens offline in its sheet, at the cited section.
  await page
    .getByRole('button', {
      name: 'Settings: Preferences › Overnight Tidy-Up',
      exact: true,
    })
    .click();
  const sheet = page.getByRole('dialog', {
    name: 'Settings: Preferences › Overnight Tidy-Up',
  });
  await expect(
    sheet.locator('[data-guide-section="overnight-tidy-up"]'),
  ).toBeVisible();
  await expect(
    sheet.getByRole('link', { name: 'Open on row-bot.ai' }),
  ).toHaveAttribute('href', 'https://row-bot.ai/docs/settings/preferences');
  await bothThemes(page, testInfo, 'self-guide-sheet');
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);

  // Undo puts the old hours back: the person's own action, nothing to approve.
  await card
    .getByRole('button', { name: 'Undo: back to 1:00–5:00', exact: true })
    .click();
  await expect(
    page.getByRole('group', { name: 'Undone: Dream Cycle' }),
  ).toContainText('Undone: Dream Cycle is back to 1:00–5:00');
  await bothThemes(page, testInfo, 'self-undone');

  // The chip opens the row in place, as Settings' own search does.
  await chip.click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/knowledge#dream-cycle$/);
  await expect(
    page.locator('[data-setting-anchor="dream-cycle"]').first(),
  ).toBeVisible();
  await bothThemes(page, testInfo, 'self-chip-opened');
});

test('a chat Row-Bot found is a link with its own name that opens it, and nothing else is one', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  await send(page, 'Which chat was the kitchen one? find a chat fixture');

  const link = page.getByRole('link', {
    name: 'Kitchen renovation, final plan',
    exact: true,
  });
  const answer = page
    .locator('.message-text')
    .filter({ hasText: 'You planned it in' });
  await expect(answer.locator('a')).toHaveCount(1);
  await expect(answer).toContainText('Boat trip to Hven (deleted)');
  await expect(answer).toContainText('the other one');
  await expect(answer).toContainText('Approve everything');
  await expect(answer).not.toContainText('Surprise party');
  await assertNoOverflow(page);
  await bothThemes(page, testInfo, 'chat-link-answer');

  await link.click();
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?#]+$/);
  await expect(
    page.getByRole('heading', { name: 'Kitchen renovation, final plan' }),
  ).toBeVisible();
  await bothThemes(page, testInfo, 'chat-link-opened');
});

test('a cited guide opens at once while the page is busy with background reads', async ({
  page,
}) => {
  await newConversation(page);
  await send(
    page,
    'How do I change when the dream cycle runs? self guide fixture',
  );
  const card = page.getByRole('group', { name: 'Changed Dream Cycle' });
  await expect(card).toContainText('Changed Dream Cycle to 2:00–6:00');
  // A busy page: the shell's background reads (approvals, processes,
  // recordings, Learning…) are asked for again and again, so they use up
  // their budget and wait their turn.
  await page.evaluate(async () => {
    for (let round = 0; round < 12; round += 1) {
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('focus'));
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
  });
  // The person clicked the guide: it opens at once, never behind them.
  await page
    .getByRole('button', {
      name: 'Settings: Preferences › Overnight Tidy-Up',
      exact: true,
    })
    .click();
  const sheet = page.getByRole('dialog', {
    name: 'Settings: Preferences › Overnight Tidy-Up',
  });
  await expect(
    sheet.locator('[data-guide-section="overnight-tidy-up"]'),
  ).toBeVisible({ timeout: 3000 });
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  // The hours go back, so the next test starts from 1:00–5:00.
  await card
    .getByRole('button', { name: 'Undo: back to 1:00–5:00', exact: true })
    .click();
  await expect(
    page.getByRole('group', { name: 'Undone: Dream Cycle' }),
  ).toBeVisible();
});

async function lookFixture(page: Page, state: 'keep' | 'release') {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const response = await page.request.post(`/__look_fixture/${state}`, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test('the look changed from a chat shows at once, and Undo puts it back', async ({
  page,
}, testInfo) => {
  const html = page.locator('html');
  await lookFixture(page, 'keep');
  try {
    for (const [width, height, size] of [
      [1440, 900, 'desktop'],
      [390, 844, 'phone'],
    ] as const) {
      await page.setViewportSize({ width, height });
      await newConversation(page);
      await expect(html).toHaveAttribute('data-theme', 'light');
      await send(page, 'Switch to dark mode look change fixture');
      const card = page.getByRole('group', { name: 'Changed Light or dark' });
      await expect(card).toContainText('Changed Light or dark to Dark');
      // The server's live update, not a reload: the window follows the saved look.
      await expect(html).toHaveAttribute('data-theme', 'dark');
      await screenshot(page, testInfo, `look-from-chat-${size}-dark`);

      await card
        .getByRole('button', { name: 'Undo: back to Light', exact: true })
        .click();
      await expect(
        page.getByRole('group', { name: 'Undone: Light or dark' }),
      ).toBeVisible();
      await expect(html).toHaveAttribute('data-theme', 'light');
      await screenshot(page, testInfo, `look-undone-${size}-light`);
    }
  } finally {
    await lookFixture(page, 'release');
  }
});

test('a provider not connected yet gets a Connect card that opens it in Models', async ({
  page,
}, testInfo) => {
  // A shard's specs share one server: a key another spec saved would show OpenAI connected.
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const cleared = await page.request.post(
    '/__p4_fixture/provider-credentials/none',
    { headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin } },
  );
  expect(cleared.ok(), await cleared.text()).toBe(true);
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [390, 844, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    await newConversation(page);
    await send(page, 'Use GPT-5.5 connect provider fixture');
    const card = page.getByRole('group', { name: 'Connect OpenAI API' });
    await expect(card).toContainText('Your key never appears in this chat');
    await bothThemes(page, testInfo, `connect-provider-card-${size}`);
    await card.getByRole('button', { name: 'Connect OpenAI API' }).click();
    await expect(page).toHaveURL(/\/settings\/models\?provider=openai$/);
    const sheet = page.getByRole('dialog', { name: 'OpenAI API' });
    // The form, once the key's status has loaded: never the loading bars.
    await expect(
      sheet.getByRole('heading', { name: 'OpenAI API key' }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(sheet.getByRole('textbox', { name: 'API key' })).toBeVisible();
    await expect(sheet.getByRole('status', { name: /Loading/ })).toHaveCount(0);
    await bothThemes(page, testInfo, `connect-provider-sheet-${size}`);
  }
});

test('a chat made stricter from the chat shows its new level at once', async ({
  page,
}, testInfo) => {
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [390, 844, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    await newConversation(page);
    if (size === 'desktop') {
      // The chat starts on Auto, chosen in its level menu.
      await page.getByRole('button', { name: /^Approvals: / }).click();
      await page.getByRole('menuitem', { name: /^Auto/ }).click();
      await expect(
        page.getByRole('button', { name: 'Approvals: Auto' }),
      ).toBeVisible();
    }
    await send(page, 'Make this chat ask first stricter level fixture');
    await expect(
      page.getByText('This chat is on Ask now', { exact: false }),
    ).toBeVisible();
    if (size === 'desktop') {
      // The level menu follows the saved level, without a reload.
      await expect(
        page.getByRole('button', { name: 'Approvals: Ask' }),
      ).toBeVisible();
    }
    await bothThemes(page, testInfo, `stricter-level-${size}`);
  }
});

test('a setting change is asked in words, with its row and Not now', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  await send(page, 'Move the dream hours to 2-6 self change fixture');
  const card = page.getByRole('complementary', {
    name: 'Change Dream Cycle',
    exact: true,
  });
  await expect(card).toContainText('Change Dream Cycle?');
  await expect(card).toContainText('1:00–5:00 → 2:00–6:00');
  await expect(
    card.getByRole('link', { name: 'Show in Settings' }),
  ).toBeVisible();
  await bothThemes(page, testInfo, 'self-change-card');
  // Not now answers the card: it leaves the chat and the setting stays as it was.
  await card.getByRole('button', { name: 'Not now', exact: true }).click();
  await expect(card).toHaveCount(0);
});

test('an action is asked as itself, with why and its own verb, on a wide screen and a phone', async ({
  page,
}, testInfo) => {
  const actions = [
    {
      ask: 'Restart Telegram self action fixture restart',
      title: 'Restart Telegram',
      why: 'nothing is sent',
      verb: 'Restart',
      shot: 'restart-telegram',
    },
    {
      ask: 'Pause payments self action fixture pause',
      title: 'Pause payments',
      why: 'Only you resume them',
      verb: 'Pause',
      shot: 'pause-payments',
    },
    {
      ask: 'Back up now self action fixture back up',
      title: 'Back up now',
      why: 'Keys and passwords are never in it',
      verb: 'Back up',
      shot: 'back-up-now',
    },
  ];
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [390, 844, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const action of actions) {
      await newConversation(page);
      await send(page, action.ask);
      const card = page.getByRole('complementary', {
        name: action.title,
        exact: true,
      });
      await expect(card.getByText(`${action.title}?`)).toBeVisible();
      await expect(card).toContainText(action.why);
      await expect(card).not.toContainText('Change');
      await expect(
        card.getByRole('button', { name: action.verb, exact: true }),
      ).toBeEnabled();
      await assertNoOverflow(page);
      await bothThemes(page, testInfo, `action-${action.shot}-${size}`);
      // Not now leaves it undone: the card leaves the chat.
      await card.getByRole('button', { name: 'Not now', exact: true }).click();
      await expect(card).toHaveCount(0);
    }
    // A plain setting change beside them still reads as a change.
    await newConversation(page);
    await send(page, 'Move the dream hours to 2-6 self change fixture');
    const change = page.getByRole('complementary', {
      name: 'Change Dream Cycle',
      exact: true,
    });
    await expect(change).toContainText('1:00–5:00 → 2:00–6:00');
    await expect(
      change.getByRole('button', { name: 'Change', exact: true }),
    ).toBeEnabled();
    await bothThemes(page, testInfo, `action-plain-change-${size}`);
    await change.getByRole('button', { name: 'Not now', exact: true }).click();
    await expect(change).toHaveCount(0);
  }
});

test('computer use not set up shows its steps in the chat, pressed only by the person', async ({
  page,
}, testInfo) => {
  const fixture = (action: string) =>
    page.request
      .post(`/__cu_setup_fixture/${action}`, { headers: fixtureHeaders() })
      .then((response) => expect(response.ok()).toBe(true));
  await fixture('fresh');
  try {
    await showComputerUseCard(page, testInfo);
  } finally {
    await fixture('restore');
  }
});

async function showComputerUseCard(page: Page, testInfo: TestInfo) {
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [390, 844, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    await newConversation(page);
    await send(page, 'Open Calculator computer use setup fixture');
    const card = page.getByRole('region', { name: 'Set up computer use' });
    await expect(card).toContainText('Only you can do these steps');
    // Settings' own first step, waiting for the person: turning it on. No notice to accept (S12).
    await expect(
      card.getByRole('button', { name: 'Turn on computer use' }),
    ).toBeVisible({ timeout: 30_000 });
    await expect(card.getByText(/telemetry/i)).toHaveCount(0);
    await bothThemes(page, testInfo, `computer-use-card-${size}`);
  }
}
