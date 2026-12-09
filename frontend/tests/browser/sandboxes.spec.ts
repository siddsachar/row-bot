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

test('a running sandbox’s row brings items in, uses one of its own here after its card, copies diagnostics, and asks before a busy Save', async ({
  page,
  context,
}, info) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  // The busy Save is refused once (409) before the person is asked.
  test.info().annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'sandboxes',
      fixture: 'a Save while a chat in the sandbox works',
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 1,
    }),
  });
  await fixture(page, '/__l34_fixture/sandbox-row');
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/settings/data');
  const section = page.getByRole('region', { name: 'Sandboxes' });
  const row = section
    .getByRole('list', { name: 'Sandboxes' })
    .getByRole('listitem')
    .filter({ hasText: 'Café demo' });
  await expect(row).toContainText('Running');
  await views(page, info, 'sandbox-row-running', section);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-row-running-phone', section);
  for (const button of await row.getByRole('button').all()) {
    const box = await button.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThanOrEqual(40);
  }
  await page.setViewportSize(DESKTOP);

  // X2: Bring in lists the person's own items by kind, and says a line each what came.
  const more = row.getByRole('button', { name: 'More actions for Café demo' });
  await more.click();
  await views(page, info, 'sandbox-row-more', page.getByRole('menu'));
  await page.getByRole('menuitem', { name: /Bring items in/ }).click();
  const bring = page.getByRole('dialog', {
    name: 'Bring items into Café demo',
  });
  await expect(
    bring.getByRole('group', { name: 'App connections' }),
  ).toContainText('GitHub');
  await bring.getByLabel('Morning brief').check();
  await bring.getByLabel('Order notes').check();
  await expect(bring.getByRole('button', { name: 'Bring in 2' })).toBeEnabled();
  await views(page, info, 'sandbox-bring', bring);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-bring-phone', bring);
  await page.setViewportSize(DESKTOP);
  await bring.getByRole('button', { name: 'Bring in 2' }).click();
  await expect(bring.getByRole('status')).toContainText(
    'Brought workflow “Morning brief”.',
  );
  await views(page, info, 'sandbox-brought', bring);
  await page.keyboard.press('Escape');
  await expect(bring).toHaveCount(0);

  // "Use in my Row-Bot": the sandbox's own items; one picked shows its card before anything is kept.
  await more.click();
  await page
    .getByRole('menuitem', { name: /Use an item in your Row-Bot/ })
    .click();
  const use = page.getByRole('dialog', { name: 'Use an item from Café demo' });
  await use.getByRole('button', { name: 'Email replies' }).click();
  const card = use.getByRole('complementary', {
    name: 'Use workflow “Email replies” in your Row-Bot',
  });
  await expect(card).toContainText('Flag any refund request.');
  await views(page, info, 'sandbox-use-card', use);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-use-card-phone', use);
  await page.setViewportSize(DESKTOP);
  await card.getByRole('button', { name: /Use it/ }).click();
  await expect(use.getByRole('status')).toHaveText(
    'Kept workflow "Email replies" in your Row-Bot.',
  );
  await views(page, info, 'sandbox-used', use);
  await page.keyboard.press('Escape');
  await expect(use).toHaveCount(0);

  // X8: Copy diagnostics, and the notice says what was copied.
  await more.click();
  await page.getByRole('menuitem', { name: /Copy diagnostics/ }).click();
  const notice = page.getByText(
    /^Copied diagnostics for Café demo: .+\. No keys\.$/,
  );
  await expect(notice).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain('Sandbox Café demo (shop): running');
  await screenshot(page, info, 'sandbox-diagnostics-copied-light');

  // Save would restart it while one of its chats works: asked first.
  await row
    .getByRole('button', { name: /^Save Café demo as its starting point/ })
    .click();
  const ask = row.getByRole('group', { name: 'Confirm' });
  await expect(ask).toContainText(
    'Saving restarts the sandbox, and a chat in it is still working. Save anyway?',
  );
  await views(page, info, 'sandbox-busy-save', section);
  await page.setViewportSize(PHONE);
  await views(page, info, 'sandbox-busy-save-phone', section);
  await page.setViewportSize(DESKTOP);
  await ask.getByRole('button', { name: 'Cancel' }).click();

  await fixture(page, '/__l34_fixture/sandbox-row?on=0');
  await row.getByRole('button', { name: 'Delete Café demo' }).click();
  await row.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(row).toHaveCount(0);
});

test('Try in a sandbox on a workflow brings it into the running sandbox and opens it, and New chat ▾ opens a running sandbox (X1)', async ({
  page,
  context,
}, info) => {
  await fixture(page, '/__p4_fixture/tasks/populated');
  await fixture(page, '/__l34_fixture/sandbox-row');
  // The sandbox's own address answers here; nothing leaves this machine.
  const opened: string[] = [];
  await context.route('http://127.0.0.1:51234/**', (route) => {
    opened.push(route.request().url());
    return route.fulfill({
      contentType: 'text/html',
      body: '<title>Café demo</title>',
    });
  });
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/?tab=workflows');
  const name = 'Phase 4 saved task 000';
  const card = page.locator('.workflow-grid > li').filter({ hasText: name });
  await card
    .getByRole('button', { name: `More actions for ${name}`, exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Try in a sandbox…' }).click();
  const sheet = page.getByRole('dialog', { name: `Try ${name} in a sandbox` });
  // The running sandbox is offered first; a new one stays one choice away.
  await expect(sheet.getByRole('combobox', { name: 'Sandbox' })).toHaveValue(
    /^box-/,
  );
  await expect(
    sheet.getByRole('combobox', { name: 'Sandbox' }).locator('option:checked'),
  ).toHaveText('Café demo (running)');
  await views(page, info, 'try-in-sandbox', sheet);
  await sheet.getByRole('combobox', { name: 'Sandbox' }).selectOption('new');
  await expect(
    sheet.getByRole('combobox', { name: 'Starts with' }),
  ).toBeVisible();
  await views(page, info, 'try-in-sandbox-new', sheet);
  await sheet
    .getByRole('combobox', { name: 'Sandbox' })
    .selectOption({ label: 'Café demo (running)' });
  const popup = context.waitForEvent('page');
  await sheet.getByRole('button', { name: 'Try it' }).click();
  await (await popup).waitForLoadState();
  await expect(sheet).toHaveCount(0);
  expect(opened).toEqual(['http://127.0.0.1:51234/']);

  // The New chat menu lists the running sandbox, and Sandboxes… leads to them all.
  await page.goto('/app-v2/');
  await page.getByRole('button', { name: 'New chat options' }).click();
  const menu = page.getByRole('menu', { name: 'New chat options' });
  await expect(
    menu.getByRole('menuitem', { name: /Open Café demo/ }),
  ).toContainText('Sandbox · made-up data');
  await views(page, info, 'new-chat-sandboxes', menu);
  await menu.getByRole('menuitem', { name: 'Sandboxes…' }).click();
  await expect(page.getByRole('region', { name: 'Sandboxes' })).toBeVisible();

  // The person's own agent offers it too, and the sheet fits a phone.
  await page.goto('/app-v2/');
  await page.getByRole('button', { name: /^All agents/ }).click();
  const library = page.getByRole('dialog', { name: 'Agents' });
  await library.getByRole('button', { name: 'Duplicate Plan' }).click();
  await library
    .getByRole('button', { name: 'Duplicate profile', exact: true })
    .click();
  const copy = 'Plan Copy';
  await expect(
    library.getByRole('button', { name: `Try ${copy} in a sandbox` }),
  ).toHaveCount(1);
  await expect(
    library.getByRole('button', {
      name: 'Try Plan in a sandbox',
    }),
  ).toHaveCount(0);
  await page.setViewportSize(PHONE);
  await library
    .getByRole('button', { name: `Try ${copy} in a sandbox` })
    .click();
  const agentSheet = page.getByRole('dialog', {
    name: `Try ${copy} in a sandbox`,
  });
  await views(page, info, 'try-in-sandbox-phone', agentSheet);
  await agentSheet
    .getByRole('combobox', { name: 'Sandbox' })
    .selectOption('new');
  await views(page, info, 'try-in-sandbox-new-phone', agentSheet);
  await page.keyboard.press('Escape');
  await expect(agentSheet).toHaveCount(0);
  await library.getByRole('button', { name: `Delete ${copy}` }).click();
  await library
    .getByRole('region', { name: 'Goal or profile change review' })
    .getByRole('button', { name: 'Confirm removal' })
    .click();
  await expect(
    library.getByRole('button', { name: `View ${copy}` }),
  ).toHaveCount(0);
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/settings/data');

  await fixture(page, '/__l34_fixture/sandbox-row?on=0');
  await fixture(page, '/__p4_fixture/tasks/empty');
  const row = page
    .getByRole('region', { name: 'Sandboxes' })
    .getByRole('listitem')
    .filter({ hasText: 'Café demo' });
  await row.getByRole('button', { name: 'Delete Café demo' }).click();
  await row.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(row).toHaveCount(0);
});

test('Home and the Setup Center offer Row-Bot on sample data, and a sandbox’s new chat suggests its pack’s first messages (X7)', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/');
  const offer = page.getByRole('region', {
    name: 'Try Row-Bot on sample data',
  });
  await expect(offer).toContainText(
    'A second Row-Bot on a made-up shop, charity, paperwork or code.',
  );
  await views(page, info, 'home-sample-data', offer);
  await offer.getByRole('button', { name: 'Try it' }).click();
  const sheet = page.getByRole('dialog', {
    name: 'Try Row-Bot on sample data',
  });
  await expect(sheet.getByRole('radio')).toHaveCount(4);
  await expect(
    sheet.getByRole('radio', { name: /Try Row-Bot on a small shop/ }),
  ).toBeChecked();
  await views(page, info, 'sample-data-sheet', sheet);
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  // A narrow window on Row-Bot's own computer keeps the offer: it goes by place, not width.
  await page.setViewportSize(PHONE);
  await expect(offer).toBeVisible();
  await expect(offer.getByRole('button', { name: 'Try it' })).toBeEnabled();
  await views(page, info, 'home-sample-data-phone', offer);
  await offer.getByRole('button', { name: 'Try it' }).click();
  await views(page, info, 'sample-data-sheet-phone', sheet);
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await page.setViewportSize(DESKTOP);

  // Hidden on Home, it stays in the Setup Center.
  await offer.getByRole('button', { name: 'Hide sample data' }).click();
  await expect(offer).toHaveCount(0);
  await page.goto('/app-v2/setup');
  const setupOffer = page.getByRole('region', {
    name: 'Try Row-Bot on sample data',
  });
  await expect(setupOffer).toBeVisible();
  await expect(
    setupOffer.getByRole('button', { name: 'Hide sample data' }),
  ).toHaveCount(0);
  await views(page, info, 'setup-sample-data', setupOffer);

  // Inside a sandbox made from the shop pack: no offer, and a new chat suggests the shop's messages.
  await fixture(page, '/__x7_fixture/inside-shop');
  try {
    await page.goto('/app-v2/');
    await expect(
      page.getByText('Sandbox · made-up data').first(),
    ).toBeVisible();
    await expect(
      page.getByRole('region', { name: 'Try Row-Bot on sample data' }),
    ).toHaveCount(0);
    await newConversation(page);
    const tries = page.getByRole('group', { name: 'Example prompts' });
    await expect(
      page.getByRole('heading', { name: 'What would you like to try here?' }),
    ).toBeVisible();
    await expect(tries.getByRole('button')).toHaveText([
      /Answer customer emails/,
      /Try the shop's web app/,
      /Sum up October/,
    ]);
    await views(page, info, 'sandbox-first-messages', tries);
    await page.setViewportSize(PHONE);
    await views(page, info, 'sandbox-first-messages-phone', tries);
    await page.setViewportSize(DESKTOP);
    await tries.getByRole('button', { name: 'Answer customer emails' }).click();
    await expect(composer(page)).toHaveValue(
      'Read the customer emails in inbox/ and draft a reply to each.',
    );
  } finally {
    await fixture(page, '/__x7_fixture/inside-shop?on=0');
    await page.evaluate(() =>
      localStorage.removeItem('row-bot.home.sample-data-hidden.v1'),
    );
  }
});
