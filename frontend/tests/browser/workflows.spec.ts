import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { blockFixtureServiceWorkers } from './unified-helpers';
import { captureBrowserDownload } from './download-helpers';
import type { Page, TestInfo } from '@playwright/test';

async function seed(page: Page, kind: 'tasks' | 'tools', state = 'populated') {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const response = await page.request.post(`/__p4_fixture/${kind}/${state}`, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

async function searchWorkflows(page: Page, query: string) {
  await page.getByRole('searchbox', { name: 'Search workflows' }).fill(query);
  await page
    .getByRole('button', { name: 'Search workflows', exact: true })
    .click();
}

function workflowCards(page: Page) {
  return page.locator('.workflow-grid > li');
}

async function chooseWorkflowAction(
  page: Page,
  workflowName: string,
  action: string,
) {
  const card = workflowCards(page).filter({ hasText: workflowName });
  await card
    .getByRole('button', {
      name: `More actions for ${workflowName}`,
      exact: true,
    })
    .click();
  await page.getByRole('menuitem', { name: action, exact: true }).click();
}

test.use({ serviceWorkers: 'allow', nativeNetwork: true });
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    if (window !== window.top) return;
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({
        version: 1,
        appearance: 'system',
        accent: 'blue',
        density: 'compact',
        reduce_transparency: false,
      }),
    );
  });
});

// 1280 and 1024 wide, and 1280 at 125% zoom (1024 wide in CSS pixels) and 1024 at 125% (819).
for (const width of [1280, 1024, 819]) {
  test(`New workflow stays where it is while the list and its count arrive, ${width} wide`, async ({
    page,
  }, info) => {
    await seed(page, 'tasks', 'populated');
    await page.setViewportSize({ width, height: 900 });
    // Hold the list back, as a slow start does, then answer with a long count and a list that goes on.
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let first: Record<string, unknown> | null = null;
    await page.route(/\/api\/v1\/tasks(\?|$)/, async (route) => {
      await held;
      if (first && new URL(route.request().url()).searchParams.has('cursor')) {
        await route.fulfill({
          json: { ...first, items: [], next_cursor: 'more' },
        });
        return;
      }
      const response = await route.fetch();
      first = { ...(await response.json()), total: 1248, next_cursor: 'more' };
      await route.fulfill({ response, json: first });
    });
    await page.goto('/app-v2/?tab=workflows');
    const create = page.getByRole('button', {
      name: 'New workflow',
      exact: true,
    });
    await expect(create).toBeVisible();
    // The app's own font, as a person sees it once it has loaded.
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    const before = await create.boundingBox();
    const count = page.locator('.workflow-header').getByRole('status');

    release();
    await expect(count).toHaveText('1,248 workflows');
    expect(await create.boundingBox()).toEqual(before);
    // The longest count: a filter Row-Bot checks page by page.
    await page
      .getByRole('radiogroup', { name: 'Show workflows' })
      .getByRole('radio', { name: 'Failed' })
      .click();
    await expect(count).toHaveText(/^\d+ matching in the first \d+$/);
    expect(await create.boundingBox()).toEqual(before);
    await screenshot(page, info, `workflow-header-${width}`);
    await create.click();
    await expect(
      page.getByRole('form', { name: 'Create task', exact: true }),
    ).toBeVisible();
  });
}

test('Phase 4 workflow create and edit retain saved fields without starting a run', async ({
  page,
}, info) => {
  await seed(page, 'tasks', 'empty');
  await page.goto('/app-v2/?tab=workflows');
  await page.getByRole('button', { name: 'New workflow', exact: true }).click();
  const editor = page.getByRole('form', { name: 'Create task', exact: true });
  const name = `Phase 4 browser workflow ${info.project.name}`;
  await editor.getByRole('textbox', { name: 'Name', exact: true }).fill(name);
  await editor
    .getByRole('textbox', { name: 'Message 1', exact: true })
    .fill('Summarize synthetic sample only');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `workflow-editor-${appearance}`);
    await accessibility(page, info, `workflow-editor-${appearance}`);
  }
  await editor
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();
  await searchWorkflows(page, name);
  const row = workflowCards(page).filter({ hasText: name });
  await expect(row).toHaveCount(1);
  await expect(row.getByText('No runs yet', { exact: true })).toBeVisible();
  await row
    .getByRole('button', { name: `Edit workflow: ${name}`, exact: true })
    .click();
  const edit = page.getByRole('form', { name: 'Edit task', exact: true });
  await expect(
    edit.getByRole('textbox', { name: 'Name', exact: true }),
  ).toHaveValue(name);
  await expect(
    edit.getByRole('textbox', { name: 'Message 1', exact: true }),
  ).toHaveValue('Summarize synthetic sample only');
  await edit
    .getByRole('textbox', { name: 'Description', exact: true })
    .fill('Edited in the unified client');
  await edit.getByRole('button', { name: 'Cancel', exact: true }).click();
  const recovery = page.getByRole('region', {
    name: 'Continue editing workflows',
    exact: true,
  });
  const discard = recovery.getByRole('button', {
    name: 'Discard changes',
    exact: true,
  });
  await discard.click();
  const confirmation = page.getByRole('alertdialog', {
    name: `Discard changes to ${name}?`,
    exact: true,
  });
  await expect(confirmation).toBeVisible();
  await expect(
    confirmation.getByRole('button', { name: 'Cancel', exact: true }),
  ).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(confirmation).toHaveCount(0);
  await expect(discard).toBeFocused();
  await recovery
    .getByRole('button', { name: 'Continue editing', exact: true })
    .click();
  await expect(
    edit.getByRole('textbox', { name: 'Description', exact: true }),
  ).toHaveValue('Edited in the unified client');
  await edit
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();
  await searchWorkflows(page, name);
  await expect(workflowCards(page)).toHaveCount(1);
  // Phones drop a row's description (it stays the row's title).
  const phone = info.project.use.viewport!.width < 640;
  const description = page.getByText('Edited in the unified client', {
    exact: true,
  });
  if (phone)
    await expect(description).toHaveAttribute(
      'title',
      'Edited in the unified client',
    );
  else await expect(description).toBeVisible();
  await expect(page.getByText('No runs yet', { exact: true })).toBeVisible();
  await screenshot(page, info, 'workflow-saved');
});

test('Say to run: a phrase set in the workflow editor is listed in Settings › Voice with a pencil back', async ({
  page,
}, info) => {
  // Desktop and tablet: a phone gives a phrase from the workflow's sheet.
  test.skip(
    info.project.use.viewport!.width < 768,
    'The editor is the computer’s',
  );
  await seed(page, 'tasks', 'empty');
  await page.goto('/app-v2/?tab=workflows');
  await page.getByRole('button', { name: 'New workflow', exact: true }).click();
  const editor = page.getByRole('form', { name: 'Create task', exact: true });
  const name = 'Daily standup';
  await editor.getByRole('textbox', { name: 'Name', exact: true }).fill(name);
  await editor
    .getByRole('textbox', { name: 'Message 1', exact: true })
    .fill('Summarize synthetic sample only');
  const field = editor.getByRole('textbox', {
    name: 'Say to run',
    exact: true,
  });
  // A phrase Talk keeps for itself is refused on save (422), and the words stay.
  // Its reason phrase depends on the server's Python ("Unprocessable Content" from 3.13).
  for (const phrase of ['Unprocessable Content', 'Unprocessable Entity'])
    test.info().annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        owner: 'say-to-run',
        fixture: 'a Say to run phrase Talk keeps for End voice',
        signature: `Failed to load resource: the server responded with a status of 422 (${phrase})`,
        count: 1,
        upTo: true,
      }),
    });
  await field.fill('end voice');
  await editor
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  // The reason is by the field (its description), not in the page-top alert.
  await expect(field).toHaveAccessibleDescription(
    'Talk keeps that phrase for End voice. Choose other words.',
  );
  await expect(editor.getByRole('alert')).toHaveCount(1);
  await expect(field).toHaveValue('end voice');
  await field.scrollIntoViewIfNeeded();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `say-to-run-editor-refused-${appearance}`);
    await accessibility(page, info, `say-to-run-editor-refused-${appearance}`);
  }
  // Changing the words takes the reason away at once.
  await field.fill('daily standup, standup');
  await expect(editor.getByRole('alert')).toHaveCount(0);
  await editor
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();

  await page.goto('/app-v2/settings/voice');
  const group = page.getByRole('region', { name: 'Say to run', exact: true });
  await expect(group).toContainText('“daily standup”');
  await expect(group).toContainText('“standup”');
  await expect(group).toContainText('Starts Daily standup');
  await expect(group).toContainText('Talk only');
  await group.scrollIntoViewIfNeeded();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `say-to-run-voice-list-${appearance}`);
    await accessibility(page, info, `say-to-run-voice-list-${appearance}`);
  }
  // The pencil opens the workflow's editor, where its phrases are.
  await group
    .getByRole('button', { name: `Edit ${name}`, exact: true })
    .first()
    .click();
  const edit = page.getByRole('form', { name: 'Edit task', exact: true });
  const saved = edit.getByRole('textbox', { name: 'Say to run', exact: true });
  await expect(saved).toHaveValue('daily standup, standup');
  await saved.scrollIntoViewIfNeeded();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `say-to-run-editor-saved-${appearance}`);
    await accessibility(page, info, `say-to-run-editor-saved-${appearance}`);
  }
  await edit.getByRole('button', { name: 'Cancel', exact: true }).click();
  // Leave nothing behind for the specs after this one.
  await searchWorkflows(page, name);
  await chooseWorkflowAction(page, name, 'Delete workflow');
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Delete workflow', exact: true })
    .click();
  await expect(workflowCards(page).filter({ hasText: name })).toHaveCount(0);
});

test('Phase 4 workflow settings save in one reviewed step and preserve saved configuration', async ({
  page,
}, info) => {
  await seed(page, 'tasks');
  await page.goto('/app-v2/?tab=workflows');
  await searchWorkflows(page, 'Phase 4 saved task 102');
  await expect(workflowCards(page)).toHaveCount(1);
  await chooseWorkflowAction(
    page,
    'Phase 4 saved task 102',
    'Workflow settings',
  );
  const editor = page.getByRole('region', {
    name: 'Workflow settings editor',
    exact: true,
  });
  // A run missed while Row-Bot was closed runs once when it starts.
  await editor
    .getByRole('combobox', {
      name: 'If Row-Bot is closed at a scheduled time',
      exact: true,
    })
    .selectOption('run_once');
  // Results go once a day, each run a line saying what it did (G8).
  await editor
    .getByRole('combobox', { name: 'Send results', exact: true })
    .selectOption('digest');
  await expect(
    editor.getByText(
      'One message from 6 PM with a line for each run that day.',
    ),
  ).toBeVisible();
  await editor
    .getByRole('combobox', { name: 'Trigger', exact: true })
    .selectOption('webhook');
  await page.getByRole('tab', { name: 'Knowledge', exact: true }).click();
  await expect(editor).toHaveCount(0);
  await page.getByRole('tab', { name: 'Workflows', exact: true }).click();
  await expect(
    page.getByRole('tab', { name: 'Workflows', exact: true }),
  ).toHaveAttribute('aria-selected', 'true');
  await expect(
    editor.getByRole('combobox', {
      name: 'If Row-Bot is closed at a scheduled time',
      exact: true,
    }),
  ).toHaveValue('run_once');
  await expect(
    editor.getByRole('combobox', { name: 'Trigger', exact: true }),
  ).toHaveValue('webhook');
  await expect(
    editor.getByRole('button', { name: 'Save settings', exact: true }),
  ).toBeEnabled();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `workflow-settings-${appearance}`);
    await accessibility(page, info, `workflow-settings-${appearance}`);
  }
  // A phone changes a workflow's settings on the computer (C2, D11 A): the
  // same settings say so there, and are back unsaved as they were on a wider
  // window.
  const size = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole('region', { name: 'Workflow settings', exact: true }),
  ).toContainText('Open this on your computer');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `workflow-settings-phone-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  if (size) await page.setViewportSize(size);
  await expect(
    editor.getByRole('combobox', { name: 'Send results', exact: true }),
  ).toHaveValue('digest');
  await expect(
    editor.getByRole('combobox', { name: 'Trigger', exact: true }),
  ).toHaveValue('webhook');
  await editor
    .getByRole('button', { name: 'Save settings', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();
  await searchWorkflows(page, 'Phase 4 saved task 102');
  await expect(workflowCards(page)).toHaveCount(1);
  await expect(page.getByText('No runs yet', { exact: true })).toBeVisible();
  await chooseWorkflowAction(
    page,
    'Phase 4 saved task 102',
    'Workflow settings',
  );
  await expect(
    editor.getByRole('combobox', {
      name: 'If Row-Bot is closed at a scheduled time',
      exact: true,
    }),
  ).toHaveValue('run_once');
  await expect(
    editor.getByRole('combobox', { name: 'Send results', exact: true }),
  ).toHaveValue('digest');
  await expect(
    editor.getByRole('combobox', { name: 'Trigger', exact: true }),
  ).toHaveValue('webhook');
  const download = await captureBrowserDownload(page, () =>
    editor
      .getByRole('button', {
        name: 'Download private webhook configuration',
        exact: true,
      })
      .click(),
  );
  expect(download.name).toBe('workflow-webhook.json');
  // Every save comes from one short-lived offer of its bytes (5.3.3).
  expect(download.mimeType).toBe('application/octet-stream');
  expect(download.bytes.length).toBeLessThanOrEqual(65_536);
  const webhook = JSON.parse(download.bytes.toString('utf8')) as {
    method: string;
    note: string;
    relative_url: string;
    relative_url_with_secret: string;
    headers: Record<string, string>;
  };
  expect(webhook.method).toBe('POST');
  expect(webhook.note).toContain('Keep this file private.');
  // The secret travels in a header, not in the address (B132).
  expect(webhook.relative_url).toBe('/api/webhook/p4-task-102');
  const secret = webhook.headers['X-Row-Bot-Webhook-Secret'];
  expect(secret).toBeTruthy();
  const olderForm = new URL(
    webhook.relative_url_with_secret,
    'http://row-bot.local',
  );
  expect(olderForm.pathname).toBe('/api/webhook/p4-task-102');
  expect(olderForm.searchParams.get('secret')).toBe(secret);
  expect(await editor.textContent()).not.toContain(secret!);
  await expect(
    editor.getByText('Keep the webhook file private: it holds its secret.', {
      exact: true,
    }),
  ).toBeVisible();
  // The address shows with its secret hidden; nothing is public until the
  // person asks for it (parity rows 20, 52). Never clicked here.
  const address = editor.getByRole('group', {
    name: 'Webhook address',
    exact: true,
  });
  await expect(address).toContainText('/api/webhook/p4-task-102');
  await expect(address).toContainText('X-Row-Bot-Webhook-Secret: ••••');
  await expect(
    address.getByRole('button', { name: 'Copy address', exact: true }),
  ).toBeVisible();
  await expect(
    editor.getByText('Not reachable from the internet.', { exact: false }),
  ).toBeVisible();
  expect(await editor.textContent()).not.toContain(secret!);
});

test('Phase 4 Home discovers saved tasks with bounded paging and recorded details', async ({
  page,
}, info) => {
  await seed(page, 'tasks');
  await page.goto('/app-v2/?tab=workflows');
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();
  await searchWorkflows(page, 'Phase 4 saved task');
  await expect(page.getByText('105 matching', { exact: true })).toBeVisible();
  await expect(workflowCards(page)).toHaveCount(50);
  await page
    .getByRole('button', { name: 'Load more workflows', exact: true })
    .click();
  await expect(workflowCards(page)).toHaveCount(100);
  await page
    .getByRole('button', { name: 'Load more workflows', exact: true })
    .click();
  await expect(workflowCards(page)).toHaveCount(105);
  await searchWorkflows(page, 'Phase 4 saved task 104');
  await expect(workflowCards(page)).toHaveCount(1);
  // Phones drop the run sparkline; the meta line still says it never ran.
  if (info.project.use.viewport!.width >= 640)
    await expect(page.getByText('No runs yet', { exact: true })).toBeVisible();
  await expect(page.getByText('Reminder', { exact: true })).toBeVisible();
  const card = workflowCards(page).first();
  const routineActions = [
    card.getByRole('button', {
      name: 'Run workflow: Phase 4 saved task 104',
      exact: true,
    }),
    card.getByRole('button', {
      name: 'Edit workflow: Phase 4 saved task 104',
      exact: true,
    }),
    card.getByRole('button', {
      name: 'More actions for Phase 4 saved task 104',
      exact: true,
    }),
  ];
  for (const action of routineActions) {
    await expect(action).toBeVisible();
    if (info.project.use.hasTouch)
      expect((await action.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  await routineActions[2].click();
  await expect(
    page.getByRole('menuitem', { name: 'Run history', exact: true }),
  ).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(routineActions[2]).toBeFocused();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, `saved-task-${appearance}`);
    await accessibility(page, info, `saved-task-${appearance}`);
  }
  await page
    .getByRole('radiogroup', { name: 'Show workflows' })
    .getByRole('radio', { name: 'Enabled', exact: true })
    .click();
  await expect(page.getByText('No matching workflows')).toBeVisible();
});

test('Phase 4 explicit workflow run records history and opens the unified conversation', async ({
  page,
}, info) => {
  await seed(page, 'tasks');
  await page.goto('/app-v2/?tab=workflows');
  await searchWorkflows(page, 'Phase 4 saved task 104');
  await expect(workflowCards(page)).toHaveCount(1);
  // ▶ reviews and starts the run in one click (B254); Run history follows it.
  const card = workflowCards(page).first();
  await card
    .getByRole('button', {
      name: 'Run workflow: Phase 4 saved task 104',
      exact: true,
    })
    .click();
  // Exact: the floating notice repeats it.
  await expect(page.getByText('Run started.', { exact: true })).toBeVisible();
  await screenshot(page, info, 'workflow-run-started');
  await accessibility(page, info, 'workflow-run-started');
  await card
    .getByRole('button', {
      name: 'More actions for Phase 4 saved task 104',
      exact: true,
    })
    .click();
  await page
    .getByRole('menuitem', { name: 'Run history', exact: true })
    .click();
  const runs = page.getByRole('region', {
    name: 'Task runs and approvals',
    exact: true,
  });
  await expect(
    runs.getByRole('region', { name: 'Selected run', exact: true }),
  ).toContainText('Completed');
  await expect(runs.getByRole('button', { name: /^Show run / })).toHaveCount(1);
  // A finished run is followed by a fresh review: Run now is ready again.
  await expect(
    runs.getByRole('button', { name: 'Run now', exact: true }),
  ).toBeEnabled();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `workflow-run-${appearance}`);
    await accessibility(page, info, `workflow-run-${appearance}`);
  }
  await runs
    .getByRole('button', { name: 'Open conversation', exact: true })
    .click();
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[a-f0-9-]+$/);
  await expect(
    page.getByRole('region', { name: 'Conversation', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('textbox', { name: 'Message', exact: true }),
  ).toHaveCount(1);
});

test('Phase 4 Settings discovers passive tools with source filters and unknown readiness', async ({
  page,
}, info) => {
  await seed(page, 'tools');
  await page.goto('/app-v2/');
  const workspaceNavigation = page.getByRole('navigation', {
    name: 'Workspace navigation',
  });
  if (info.project.use.viewport!.width >= 900) {
    await expect(workspaceNavigation).toBeVisible();
  } else {
    // Phones open the navigation as a drawer.
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  }
  await workspaceNavigation
    .getByRole('link', { name: 'Settings', exact: true })
    .click();
  // Below 900px Settings picks its page from the "Settings section" select.
  if (info.project.use.viewport!.width < 900)
    await page
      .getByRole('combobox', { name: 'Settings section' })
      .selectOption('tools');
  else
    await page
      .getByRole('navigation', { name: 'Settings sections' })
      .getByRole('link', { name: 'Tools', exact: true })
      .click();
  await page.locator('summary').filter({ hasText: 'All tools' }).click();
  await page
    .getByRole('combobox', { name: 'Tool source' })
    .selectOption('core');
  await page
    .getByRole('searchbox', { name: 'Search tools', exact: true })
    .fill('p4-tool-');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(
    page.getByText('105 matching recorded entries', { exact: true }),
  ).toBeVisible();
  await expect(page.locator('.settings-results > li')).toHaveCount(50);
  await page
    .getByRole('button', { name: 'Load more tools', exact: true })
    .click();
  await expect(page.locator('.settings-results > li')).toHaveCount(100);
  await page
    .getByRole('button', { name: 'Load more tools', exact: true })
    .click();
  await expect(page.locator('.settings-results > li')).toHaveCount(105);
  await page
    .getByRole('searchbox', { name: 'Search tools', exact: true })
    .fill('p4-tool-104');
  await page.getByRole('button', { name: 'Search', exact: true }).click();
  await expect(page.locator('.settings-results > li')).toHaveCount(1);
  await page.locator('.settings-results summary').click();
  await expect(
    page.getByText('Runtime readiness', { exact: true }),
  ).toBeVisible();
  await expect(
    page.locator('.settings-results dd').filter({ hasText: /^Unknown$/ }),
  ).toHaveCount(3);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, `saved-tool-${appearance}`);
    await accessibility(page, info, `saved-tool-${appearance}`);
  }
  await seed(page, 'tools', 'empty');
  await page
    .getByRole('button', { name: 'Reload cached tools', exact: true })
    .click();
  await expect(page.getByText('No matching cached tools')).toBeVisible();
});

test('workflow rows and the new-workflow editor fit, retain drafts, and restore focus', async ({
  page,
}, info) => {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const seeded = await page.request.post('/__p4_fixture/tasks/populated', {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);

  await page.goto('/app-v2/?tab=workflows');
  await page
    .getByRole('searchbox', { name: 'Search workflows' })
    .fill('Phase 4 saved task 104');
  await page
    .getByRole('button', { name: 'Search workflows', exact: true })
    .click();
  const card = page.locator('.workflow-grid > li').first();
  await expect(card).toBeVisible();
  await expect(card.locator('.workflow-metadata')).toHaveText(
    /Reminder.*Run manually/,
  );
  await assertNoOverflow(page);
  await screenshot(page, info, 'slice5-card');

  const create = page.getByRole('button', {
    name: 'New workflow',
    exact: true,
  });
  await create.click();
  // New opens in the same full-page editor as Edit (B253).
  const view = page.getByRole('region', { name: 'Workflow editor' });
  const editor = view.getByRole('form', { name: 'Create task' });
  await expect(editor).toBeVisible();
  await expect(
    view.getByRole('heading', { level: 1, name: 'New workflow' }),
  ).toBeFocused();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await editor
    .getByRole('textbox', { name: 'Name', exact: true })
    .fill(`Slice 5 workflow ${info.project.name}`);
  await editor
    .getByRole('textbox', { name: 'Message 1', exact: true })
    .fill('Summarize synthetic sample only');
  await screenshot(page, info, 'slice5-create-editor');
  await assertNoOverflow(page);
  await view.getByRole('button', { name: 'Back to workflows' }).click();
  await expect(view).toHaveCount(0);
  await expect(create).toBeFocused();
  const recovery = page.getByRole('region', {
    name: 'Continue editing workflows',
  });
  await expect(recovery).toBeVisible();
  await recovery.getByRole('button', { name: 'Continue editing' }).click();
  await expect(
    editor.getByRole('textbox', { name: 'Name', exact: true }),
  ).toHaveValue(`Slice 5 workflow ${info.project.name}`);
  await editor.getByRole('button', { name: 'Save workflow' }).click();
  await expect(view).toHaveCount(0);
  await expect(create).toBeFocused();
  await page
    .getByRole('searchbox', { name: 'Search workflows' })
    .fill(`Slice 5 workflow ${info.project.name}`);
  await page
    .getByRole('button', { name: 'Search workflows', exact: true })
    .click();
  await expect(page.locator('.workflow-grid > li')).toHaveCount(1);
  await expect(page.locator('.workflow-metadata')).toContainText('1 message');
  await assertNoOverflow(page);
});

async function seedApps(page: Page, path: string) {
  const origin = new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin;
  const response = await page.request.post(path, {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      'X-Fixture-Origin': origin,
      Origin: origin,
    },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test('app templates start switched off and offer Connect', async ({
  page,
}, info) => {
  test.slow();
  await seedApps(page, '/__p6_fixture/views');
  try {
    await appTemplatesJourney(page, info);
  } finally {
    await seedApps(page, '/__p6_fixture/views/remove');
  }
});

async function appTemplatesJourney(page: Page, info: TestInfo) {
  await page.goto('/app-v2/?tab=workflows');
  const templates = page.getByRole('region', { name: 'Start from a template' });
  await expect(templates.getByText('GitHub pull-request digest')).toBeVisible();
  // A template without apps works with nothing connected.
  await expect(
    templates.getByRole('button', {
      name: 'Use template: Daily brief from the web',
    }),
  ).toBeVisible();
  // Linear isn't connected: its template offers Connect instead, never a workflow that can't work.
  const linear = templates
    .getByRole('listitem')
    .filter({ hasText: 'Linear triage' });
  await expect(
    linear.getByRole('link', { name: 'Connect Linear' }),
  ).toHaveAttribute('href', /\/settings\/apps\/linear$/);
  await expect(linear.getByRole('button')).toHaveCount(0);
  await expect(
    templates.getByText('Every day at 09:00 · starts off').first(),
  ).toBeVisible();
  await templates.scrollIntoViewIfNeeded();
  await assertNoOverflow(page);
  await screenshot(page, info, 'workflow-templates');
}

test('a run’s notice is plain words, without the brief’s list marker or bold marks (R6)', async ({
  page,
}, info) => {
  // 5.4.1 real-user test: a brief that opens with a bold date line and a list read
  // “- **Meetings:** Nothing on the calendar today.” in its run history.
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL!;
  const response = await page.request.post('/__r6_fixture/brief', {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
  const notice = 'Meetings: Nothing on the calendar today.';
  await page.goto('/app-v2/?tab=workflows');
  await searchWorkflows(page, 'R6 Morning Brief');
  const card = workflowCards(page).filter({ hasText: 'R6 Morning Brief' });
  await card
    .getByRole('button', {
      name: 'Run workflow: R6 Morning Brief',
      exact: true,
    })
    .click();
  await expect(page.getByText('Run started.', { exact: true })).toBeVisible();
  await chooseWorkflowAction(page, 'R6 Morning Brief', 'Run history');
  const run = page
    .getByRole('region', { name: 'Task runs and approvals', exact: true })
    .getByRole('region', { name: 'Selected run', exact: true });
  await expect(run.getByText(notice, { exact: true })).toBeVisible({
    timeout: 30_000,
  });
  await expect(run).not.toContainText('**');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `r6-notice-desktop-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  // On a phone, the workflow's sheet lists its recent runs by their notice.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/app-v2/?tab=workflows');
  await page
    .getByRole('list', { name: 'Workflows' })
    .getByRole('listitem')
    .filter({ hasText: 'R6 Morning Brief' })
    .getByRole('button', { name: /^R6 Morning Brief/ })
    .click();
  const runs = page
    .getByRole('dialog', { name: 'R6 Morning Brief' })
    .getByRole('list', { name: 'Recent runs' });
  await expect(runs.getByText(notice)).toBeVisible();
  await expect(runs).not.toContainText('**');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `r6-notice-phone-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
});
