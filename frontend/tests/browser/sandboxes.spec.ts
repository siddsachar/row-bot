import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { composer, dismissNotices, newConversation } from './unified-helpers';

/*
 * 5.3.1 B4 · Sandboxes in Settings › Data: a second Row-Bot on made-up data.
 * Making one seeds its folder through the real server; starting one launches
 * a second app, which the deterministic suite leaves to its slow test.
 */

const PHONE = { width: 390, height: 844 };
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

async function fixture(page: Page, path: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const response = await page.request.post(path, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test('Settings › Data makes a sandbox from a made-up pack, and deletes it after asking', async ({
  page,
}, info) => {
  // A synthetic OpenAI key, in memory only: the person's sign-in a new one may use (SB4).
  await fixture(page, '/__p4_fixture/provider-credentials');
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/settings/data');
  const section = page.getByRole('region', { name: 'Sandboxes' });
  await expect(section).toContainText('A second Row-Bot on made-up data');
  const form = section.getByRole('group', { name: 'New sandbox' });
  await form.getByLabel('Name').fill('Demo shop');
  await form.getByLabel('Starts with').selectOption({ label: 'Small shop' });
  await expect(form).toContainText(
    'A made-up tea shop, with its own web app, orders and an inbox.',
  );
  const lend = form.getByRole('group', { name: 'Sign-ins it may use' });
  await expect(
    lend.getByRole('switch', { name: 'Lend OpenAI API' }),
  ).toBeChecked();
  await views(page, info, 'sandboxes-new', lend);
  await form.getByRole('button', { name: 'New sandbox' }).click();
  const row = section
    .getByRole('list', { name: 'Sandboxes' })
    .getByRole('listitem')
    .filter({ hasText: 'Demo shop' });
  await expect(row).toContainText('Stopped');
  await expect(row).toContainText('Uses your sign-in: OpenAI API');
  await expect(
    row.getByRole('button', { name: 'Start Demo shop' }),
  ).toBeEnabled();
  await views(page, info, 'sandboxes', section);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandboxes-phone', section);
  await page.setViewportSize(DESKTOP);

  // S4: unused for weeks, the idle pass gives a week's notice before deleting it; using it keeps it.
  await fixture(page, '/__l32_fixture/sandboxes-unused');
  await page.reload();
  await expect(row).toContainText(
    /Unused for weeks: deleted on .+ unless you start it/,
  );
  await views(page, info, 'sandboxes-unused', section);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandboxes-unused-phone', section);
  await page.setViewportSize(DESKTOP);

  // X3: saved as its starting point, Reset goes back there, or to the pack when picked.
  await row
    .getByRole('button', { name: 'Save Demo shop as its starting point' })
    .click();
  await expect(row).toContainText('Starting point saved');
  await expect(row).not.toContainText('Unused for weeks');
  await row
    .getByRole('button', { name: 'Reset Demo shop to its starting point' })
    .click();
  const confirm = row.getByRole('group', { name: 'Confirm' });
  await expect(confirm).toContainText(
    'Reset Demo shop? Chats and changes since the starting point go.',
  );
  await expect(
    confirm.getByRole('button', { name: 'Start from the pack' }),
  ).toBeVisible();
  await expect(
    confirm.getByRole('button', { name: 'Reset to starting point' }),
  ).toBeVisible();
  await views(page, info, 'sandboxes-saved-reset', section);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandboxes-saved-reset-phone', section);
  await page.setViewportSize(DESKTOP);
  await confirm.getByRole('button', { name: 'Start from the pack' }).click();
  await expect(row).not.toContainText('Starting point saved');

  await row.getByRole('button', { name: 'Delete Demo shop' }).click();
  await expect(row.getByRole('group', { name: 'Confirm' })).toContainText(
    'Delete this sandbox and everything in it?',
  );
  await row.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(row).toHaveCount(0);
});

test('a new sandbox copies the API keys it may use, borrows a ChatGPT sign-in and may use the Claude plan, copying neither', async ({
  page,
}, info) => {
  // A synthetic OpenAI key and ChatGPT sign-in, in memory only, and a Claude
  // Code that says it is ready (SB4).
  await fixture(page, '/__sb4_fixture/chatgpt-sign-in');
  await fixture(page, '/__s9_fixture/claude-plan/ready');
  try {
    await page.setViewportSize(DESKTOP);
    await page.goto('/app-v2/settings/data');
    const form = page
      .getByRole('region', { name: 'Sandboxes' })
      .getByRole('group', { name: 'New sandbox' });
    const lend = form.getByRole('group', { name: 'Sign-ins it may use' });
    await expect(lend).toContainText(
      'Copied keys are removed when the sandbox is deleted. Others sign in inside it.',
    );
    await expect(lend).toContainText('Lent while it runs, never copied');
    await expect(lend).toContainText('Key copied in');
    await expect(
      lend
        .getByText('Claude (your Claude plan)')
        .locator('xpath=ancestor::label'),
    ).toContainText('Your Claude app’s own sign-in, never copied');
    await expect(
      lend.getByRole('switch', { name: 'Lend Claude (your Claude plan)' }),
    ).toBeChecked();
    await expect(
      lend.getByRole('switch', { name: 'Lend OpenAI API' }),
    ).toBeChecked();
    await expect(
      lend.getByRole('switch', { name: 'Lend ChatGPT / Codex' }),
    ).toBeChecked();
    await views(page, info, 'sandboxes-lent', lend);
    await page.setViewportSize(PHONE);
    await views(page, info, 'sandboxes-lent-phone', lend);
  } finally {
    await fixture(page, '/__sb4_fixture/chatgpt-sign-in?on=0');
    await fixture(page, '/__s9_fixture/claude-plan/restore');
  }
});

test('a sandbox Row-Bot makes in a chat shows as its Settings row, with icon actions, and deletes after asking', async ({
  page,
}, info) => {
  // §5: one card, the same as Settings' row; opening it is the person's choice.
  await fixture(page, '/__p4_fixture/provider-credentials');
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill(
    'Try my workflow somewhere safe. sandbox card fixture',
  );
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page.getByRole('group', { name: 'Sandbox Café demo' });
  await expect(card).toContainText('Café demo');
  await expect(card).toContainText('Small shop');
  await expect(card).toContainText('Uses your sign-in: OpenAI API');
  await expect(card).toContainText('Running');
  await expect(card).not.toContainText('No model yet');
  for (const action of ['Open', 'Stop', 'Save', 'Reset', 'Delete'])
    await expect(
      card.getByRole('button', { name: `${action} Café demo` }),
    ).toBeVisible();
  await views(page, info, 'sandbox-card', card);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-card-phone', card);
  // A finger's size for each action on a phone.
  for (const button of await card.getByRole('button').all()) {
    const box = await button.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThanOrEqual(40);
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(40);
  }
  await page.setViewportSize(DESKTOP);

  // X3: saving a running one restarts it, and its tooltip says so.
  await card
    .getByRole('button', { name: /^Save Café demo as its starting point/ })
    .hover();
  await expect(page.getByRole('tooltip')).toContainText(
    'Save Café demo as its starting point. Restarts the sandbox.',
  );
  await screenshot(page, info, 'sandbox-card-save-tooltip-light');
  await page.mouse.move(0, 0);
  // Stopped first, so the copy starts no second app here.
  await card.getByRole('button', { name: 'Stop Café demo' }).click();
  await expect(card).toContainText('Stopped');
  await card
    .getByRole('button', { name: 'Save Café demo as its starting point' })
    .click();
  await expect(card).toContainText('Starting point saved');
  await card
    .getByRole('button', { name: 'Reset Café demo to its starting point' })
    .click();
  const choices = card.getByRole('group', { name: 'Confirm' });
  await expect(choices).toContainText(
    'Reset Café demo? Chats and changes since the starting point go.',
  );
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-card-saved-reset-phone', card);
  await page.setViewportSize(DESKTOP);
  await views(page, info, 'sandbox-card-saved-reset', card);
  await choices.getByRole('button', { name: 'Cancel' }).click();

  await card.getByRole('button', { name: 'Delete Café demo' }).click();
  await expect(card.getByRole('group', { name: 'Confirm' })).toContainText(
    'Delete this sandbox and everything in it?',
  );
  await views(page, info, 'sandbox-card-confirm', card);
  await card.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(
    page.getByRole('group', { name: 'Sandbox deleted' }),
  ).toContainText('This sandbox was deleted.');
});

test('what a sandbox waits on is asked here in its name, and the answer goes back to it', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill(
    'Send the replies from the café sandbox. sandbox answer fixture',
  );
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  // The approval card the person knows, named for the sandbox: one click.
  const card = page.getByRole('complementary', {
    name: 'Approval required: Café demo sandbox asks: Send an email',
  });
  await expect(card.getByText('Sandbox', { exact: true })).toBeVisible();
  await expect(card).toContainText(
    'Reply to Ana Ortiz: “Your order ships on Friday.”',
  );
  await expect(card).toContainText(
    "It goes ahead this once, in the sandbox, with whatever it's connected to.",
  );
  await expect(card.getByRole('button', { name: 'Deny' })).toBeEnabled();
  await views(page, info, 'sandbox-answer', card);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-answer-phone', card);
  await page.setViewportSize(DESKTOP);

  await card.getByRole('button', { name: 'Approve' }).click();
  const transcript = page.getByRole('log', { name: 'Conversation' });
  // Its reply is its own quoted card, under its name; Row-Bot's words stay its own.
  const reply = transcript.getByRole('figure', {
    name: 'Café demo sandbox replied',
  });
  await expect(reply.getByText('Sandbox', { exact: true })).toBeVisible();
  // Its lines are lines again, one under the other.
  await expect(reply.locator('blockquote p')).toHaveText(
    'Sent the reply to Ana Ortiz.It went to the made-up customer only.',
  );
  await expect(reply.locator('blockquote br')).toHaveCount(1);
  // A line it quotes flows as one line: its code and bold aren't each a row (5.4.1 real-user test R2).
  const quoted = reply.locator('blockquote blockquote');
  await expect(quoted).toHaveText(
    'Subject: Re: order 1042; ships Friday, by post.',
  );
  const code = await quoted.locator('code').boundingBox();
  const bold = await quoted.locator('strong').boundingBox();
  expect(code && bold).toBeTruthy();
  expect(
    Math.abs(code!.y + code!.height / 2 - (bold!.y + bold!.height / 2)),
  ).toBeLessThan(4);
  await expect(
    transcript.getByText(
      'Done: the café sandbox sent its reply, to its made-up customer only.',
    ),
  ).toBeVisible();
  await expect(card).toHaveCount(0);
  await views(page, info, 'sandbox-answered', transcript);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-answered-phone', transcript);
});

test('a workflow changed in a sandbox comes back only on the person’s card, showing each change', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill(
    'Use the café sandbox’s Email replies in my Row-Bot. sandbox keep fixture',
  );
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page.getByRole('complementary', {
    name: 'Use workflow “Email replies” in your Row-Bot',
  });
  await expect(card.getByText('Sandbox', { exact: true })).toBeVisible();
  await expect(card).toContainText(
    'What changes in your Row-Bot, from the Café demo sandbox:',
  );
  // A row per step that changed, the added words emphasised; the schedule in words.
  await expect(card.locator('dt')).toHaveText([
    'Step 2',
    'Added step 3',
    'Added step 4',
    'Schedule',
  ]);
  await expect(card.locator('dd').first().locator('strong')).toHaveText(
    ', signed by the shop',
  );
  await expect(card.locator('dd').nth(3)).toHaveText(
    /^Every day at 9:00.* → Every day at 8:30/,
  );
  await expect(card).toContainText(
    'Not copied: its approval level in the sandbox (Hands-off).',
  );
  await expect(card.getByRole('button', { name: 'Not now' })).toBeEnabled();
  await views(page, info, 'sandbox-keep', card);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-keep-phone', card);
  await page.setViewportSize(DESKTOP);

  // Every word the person approves is one click away: a long step's end shows once the whole change does.
  const longRow = card.locator('dd').nth(2);
  const cut = () =>
    longRow.evaluate((node) => node.scrollHeight > node.clientHeight + 1);
  expect(await cut()).toBe(true);
  await card.getByRole('button', { name: 'Show the whole change' }).click();
  expect(await cut()).toBe(false);
  await expect(longRow).toContainText(
    'never offer a refund without asking the owner.',
  );
  await views(page, info, 'sandbox-keep-whole', card);

  await card.getByRole('button', { name: /Use it/ }).click();
  const transcript = page.getByRole('log', { name: 'Conversation' });
  await expect(
    transcript.getByText(
      'Your Email replies workflow now signs each reply and flags refund requests; it runs at 8:30.',
    ),
  ).toBeVisible();
  await expect(card).toHaveCount(0);
});
