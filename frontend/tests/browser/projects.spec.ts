import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { composer, dismissNotices, newConversation } from './unified-helpers';

/*
 * 5.6 Projects (P2): make a project from the sidebar, start a chat in it from
 * its page, move another chat in from its row menu (and by dragging it onto
 * the project), write its instructions, see the chat's project in its header,
 * run it from one chat (P9, P10), and delete it with its chats kept, then Undo. On a phone: the projects as
 * chips on Chats, the page with Back, and Move in the chat's ⋯ menu. Every
 * change goes through the real server.
 */

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1280, height: 900 };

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

async function resize(page: Page, size: { width: number; height: number }) {
  await page.setViewportSize(size);
  await page.evaluate(
    () =>
      new Promise<void>((done) =>
        requestAnimationFrame(() => requestAnimationFrame(() => done())),
      ),
  );
}

function navigation(page: Page): Locator {
  return page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
}

async function showNavigation(page: Page): Promise<Locator> {
  const nav = navigation(page);
  const open = nav.getByRole('button', {
    name: 'New chat options',
    exact: true,
  });
  await expect(async () => {
    if (!(await open.isVisible())) {
      const toggles = page.getByRole('button', {
        name: /^(Toggle|Expand) navigation$/,
      });
      for (const toggle of await toggles.all())
        if (await toggle.isVisible()) {
          await toggle.click();
          break;
        }
    }
    await expect(open).toBeVisible({ timeout: 1000 });
  }).toPass({ timeout: 15_000 });
  return nav;
}

async function rename(page: Page, title: string) {
  // The button shows once the chat can be renamed.
  await page
    .getByRole('button', { name: 'Rename conversation', exact: true })
    .click();
  const field = page.getByRole('textbox', { name: 'Conversation title' });
  await field.fill(title);
  await field.press('Enter');
  await expect(
    page.getByRole('heading', { level: 1, name: title, exact: true }),
  ).toBeVisible();
}

/** Makes a project from the sidebar's Projects (+, or its first-run row). */
async function newProject(page: Page, nav: Locator, name: string) {
  const plus = nav.getByRole('button', { name: 'New project', exact: true });
  await plus.click();
  const dialog = page.getByRole('dialog', { name: 'New project' });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('textbox', { name: 'Name' }).fill(name);
  await dialog
    .getByRole('textbox', { name: 'Description' })
    .fill('Essays, posts and notes');
  await dialog.getByRole('radio', { name: 'Writing' }).click();
  await dialog.getByRole('radio', { name: 'Blue' }).click();
  return dialog;
}

test('a project is made from the sidebar, holds its chats and instructions, and goes with its chats kept and Undo (P2)', async ({
  page,
}, info) => {
  await resize(page, DESKTOP);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  // A chat outside any project, to move in later.
  await newConversation(page);
  await rename(page, 'Tides essay notes');

  const nav = await showNavigation(page);
  await expect(
    nav.getByRole('button', { name: 'Projects', exact: true }),
  ).toHaveAttribute('aria-expanded', 'true');
  const dialog = await newProject(page, nav, 'Writing');
  await views(page, info, 'project-new');
  await dialog
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(page).toHaveURL(/\/app-v2\/projects\/[^/?]+$/);
  const projectUrl = page.url();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Writing', exact: true }),
  ).toBeVisible();
  await expect(page.getByText('Essays, posts and notes')).toBeVisible();
  await expect(
    nav.getByRole('link', { name: 'Writing', exact: true }),
  ).toHaveAttribute('aria-current', 'page');
  await expect(
    page.getByText(
      'No chats yet. Start one above, or move chats here from their menu.',
    ),
  ).toBeVisible();
  await views(page, info, 'project-page-empty');

  // Its instructions, written in place.
  await page
    .getByRole('button', { name: 'Edit instructions', exact: true })
    .click();
  await page
    .getByRole('textbox', { name: 'Instructions' })
    .fill('Answer in British English. Keep answers short.');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(
    page.getByText('Answer in British English. Keep answers short.'),
  ).toBeVisible();

  // A chat started from the page is in the project: its header says so.
  await page
    .getByRole('button', { name: 'Start an empty chat', exact: true })
    .click();
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
  await expect(composer(page)).toBeVisible();
  const crumb = page.getByRole('link', {
    name: 'Project: Writing',
    exact: true,
  });
  await expect(crumb).toBeVisible();
  await rename(page, 'Essay outline');
  await views(page, info, 'project-chat-header');

  // Moving a chat that is in Writing: the dialog says so, and can take it out.
  await nav
    .getByRole('button', { name: 'Actions for Essay outline', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Move to project…' }).click();
  const current = page.getByRole('dialog', {
    name: "Move 'Essay outline' to a project",
  });
  await expect(current.getByRole('button', { name: /^Writing/ })).toContainText(
    'Here now',
  );
  await expect(
    current.getByRole('button', { name: 'Remove from project' }),
  ).toBeVisible();
  await views(page, info, 'project-move');
  await page.keyboard.press('Escape');
  await expect(current).toHaveCount(0);

  // Its settings become what new chats in the project start with (5.6 P3).
  await nav
    .getByRole('button', { name: 'Actions for Essay outline', exact: true })
    .click();
  await page
    .getByRole('menuitem', { name: /^Use this chat's settings for new chats/ })
    .click();
  await expect(
    page.getByText("New chats in 'Writing' start with this chat's settings.", {
      exact: true,
    }),
  ).toBeVisible();

  // Another chat moves in from its sidebar row, with Undo.
  await nav
    .getByRole('button', { name: 'Actions for Tides essay notes', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Move to project…' }).click();
  const move = page.getByRole('dialog', {
    name: "Move 'Tides essay notes' to a project",
  });
  await expect(move.getByRole('button', { name: 'Writing' })).toBeVisible();
  await move.getByRole('button', { name: 'Writing' }).click();
  await expect(
    page.getByText("Moved 'Tides essay notes' to Writing.", { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Undo the move' }).click();
  await crumb.click();
  await expect(page).toHaveURL(projectUrl);
  const chats = page.getByRole('region', { name: 'Chats' });
  await expect(
    chats.getByRole('link', { name: /^Essay outline/ }),
  ).toBeVisible();
  await expect(
    chats.getByRole('link', { name: /^Tides essay notes/ }),
  ).toHaveCount(0);

  // Dragged onto the project in the sidebar, it moves in.
  await nav
    .getByRole('button', { name: 'Tides essay notes', exact: true })
    .dragTo(nav.getByRole('link', { name: 'Writing', exact: true }));
  await expect(
    page.getByText("Moved 'Tides essay notes' to Writing.", { exact: true }),
  ).toBeVisible();
  await expect(
    chats.getByRole('link', { name: /^Tides essay notes/ }),
  ).toBeVisible();
  await dismissNotices(page);
  const starts = page.getByRole('region', { name: 'New chats start with' });
  await expect(starts.getByRole('term')).toHaveText(['Approval']);
  await expect(starts.getByRole('definition')).toHaveText(['Auto']);

  // Run from one chat (P9): with two chats, one quiet line under Chats offers
  // it; its coordinator opens, and heads the board (P10).
  const runThem = chats.getByRole('button', {
    name: 'Run them from one chat',
    exact: true,
  });
  await expect(runThem).toBeVisible();
  await views(page, info, 'project-page-two-chats');
  await runThem.click();
  await expect(composer(page)).toBeVisible();
  await expect(crumb).toBeVisible();
  // The new chat says what it is for.
  await expect(
    page.getByRole('heading', { name: 'What should get done in Writing?' }),
  ).toBeVisible();
  await page.mouse.move(640, 890);
  await views(page, info, 'project-coordinator-new');
  await resize(page, PHONE);
  await views(page, info, 'project-coordinator-new-phone');
  await resize(page, DESKTOP);
  await crumb.click();
  await expect(page).toHaveURL(projectUrl);
  await expect(chats.getByRole('link').first()).toContainText(
    'Writing coordinatorRuns the other chats',
  );
  await expect(
    page.getByRole('button', { name: /^Run from one chat/ }),
  ).toHaveCount(0);
  await expect(runThem).toHaveCount(0);
  // The pointer leaves the ‹ Home link it landed on, so the shot shows no hover.
  await page.mouse.move(640, 890);
  await views(page, info, 'project-page');

  // The board's live states (P10): a chat working with Stop, one waiting for
  // the person, and results waiting for the coordinator with Continue now.
  // Only the activity in the server's answers is set here; nothing runs.
  await page.route(
    (url) =>
      url.pathname.endsWith('/conversations') &&
      Boolean(url.searchParams.get('project')),
    async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      for (const item of body.items ?? []) {
        // It works, and only waits for the code folder now.
        if (item.title === 'Essay outline')
          Object.assign(item, { activity_state: 'active', folder_wait: true });
        if (item.title === 'Tides essay notes')
          item.activity_state = 'attention';
      }
      await route.fulfill({ response, json: body });
    },
  );
  await page.route(/\/conversations\/[^/]+\/links$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, results: 2 } });
  });
  await page.reload();
  await expect(chats.getByRole('link').first()).toContainText(
    'Writing coordinator2 results waiting',
  );
  await expect(
    chats.getByRole('button', { name: 'Continue now', exact: true }),
  ).toBeVisible();
  await expect(
    chats.getByRole('link', { name: /^Essay outline.*Waiting for the folder/ }),
  ).toBeVisible();
  await expect(
    chats.getByRole('button', { name: 'Stop Essay outline', exact: true }),
  ).toBeVisible();
  await expect(
    chats.getByRole('button', {
      name: 'Stop Tides essay notes',
      exact: true,
    }),
  ).toBeVisible();
  await page.mouse.move(640, 890);
  await views(page, info, 'project-board-live');
  await resize(page, PHONE);
  await expect(
    chats.getByRole('button', { name: 'Continue now', exact: true }),
  ).toBeVisible();
  await views(page, info, 'project-board-live-phone');
  await resize(page, DESKTOP);
  await page.unrouteAll({ behavior: 'wait' });

  // One that was stopped and one that didn't finish say so, beside their time.
  await page.route(
    (url) =>
      url.pathname.endsWith('/conversations') &&
      Boolean(url.searchParams.get('project')),
    async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      for (const item of body.items ?? []) {
        if (item.title === 'Essay outline') item.last_turn = 'stopped';
        if (item.title === 'Tides essay notes') item.last_turn = 'failed';
      }
      await route.fulfill({ response, json: body });
    },
  );
  await page.reload();
  await expect(
    chats.getByRole('link', { name: /^Essay outline.*Stopped/ }),
  ).toBeVisible();
  await expect(
    chats.getByRole('link', { name: /^Tides essay notes.*Didn't finish/ }),
  ).toBeVisible();
  await page.mouse.move(640, 890);
  await views(page, info, 'project-board-ended');
  await resize(page, PHONE);
  await views(page, info, 'project-board-ended-phone');
  await resize(page, DESKTOP);
  await page.unrouteAll({ behavior: 'wait' });
  await page.reload();
  await expect(chats.getByRole('link').first()).toContainText(
    'Writing coordinatorRuns the other chats',
  );

  // Upload reads what it adds in one press; nothing is sent here.
  await page.getByRole('button', { name: 'Upload', exact: true }).click();
  const upload = page.getByRole('dialog', { name: 'Upload documents' });
  await upload.getByLabel('Choose documents').setInputFiles({
    name: 'Tide tables.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('High water at four.'),
  });
  await expect(
    upload.getByRole('button', { name: 'Add and read', exact: true }),
  ).toBeVisible();
  await views(page, info, 'project-upload');
  await resize(page, PHONE);
  await views(page, info, 'project-upload-phone');
  await resize(page, DESKTOP);
  await upload.getByRole('button', { name: /^Don't add/ }).click();
  await page.keyboard.press('Escape');
  await expect(upload).toHaveCount(0);

  // Its Search opens the Library's box, ready to type in.
  await chats.getByRole('button', { name: /^Search Writing/ }).click();
  await expect(
    page.getByRole('searchbox', { name: 'Search Writing' }),
  ).toBeFocused();
  await page.goto(projectUrl);

  // Delete: the chats move out and stay, unless asked; Undo brings it back.
  await page
    .getByRole('button', { name: 'Project actions', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Delete…' }).click();
  const remove = page.getByRole('dialog', { name: "Delete 'Writing'?" });
  await expect(
    remove.getByRole('radio', { name: /^Move the chats out and keep them/ }),
  ).toBeChecked();
  await views(page, info, 'project-delete');
  await remove
    .getByRole('button', { name: 'Delete project', exact: true })
    .click();
  await expect(page).toHaveURL(/\/app-v2\/projects$/);
  await expect(
    page.getByText("Deleted 'Writing'.", { exact: true }),
  ).toBeVisible();
  await expect(
    nav.getByRole('link', { name: 'Writing', exact: true }),
  ).toHaveCount(0);
  await expect(
    nav.getByRole('button', { name: 'Tides essay notes', exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Undo the delete' }).click();
  await expect(
    nav.getByRole('link', { name: 'Writing', exact: true }),
  ).toBeVisible();
  // All projects lists it again, with its chats.
  await expect(
    page
      .getByRole('list', { name: 'Projects', exact: true })
      .getByRole('link', { name: /^Writing/ }),
  ).toContainText('3 chats');
  await dismissNotices(page);
  await views(page, info, 'projects-index');
  await nav.getByRole('link', { name: 'Writing', exact: true }).click();
  await expect(
    chats.getByRole('link', { name: /^Tides essay notes/ }),
  ).toBeVisible();
  await expect(
    chats.getByRole('link', { name: /^Essay outline/ }),
  ).toBeVisible();
});

test('a project’s starting settings are set in its card, and a chat starts in it from the sidebar or New chat ▾ (P10)', async ({
  page,
}, info) => {
  await resize(page, DESKTOP);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/app-v2/');
  const nav = await showNavigation(page);
  const dialog = await newProject(page, nav, 'Garden');
  await dialog
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Garden', exact: true }),
  ).toBeVisible();
  const projectUrl = page.url();

  // Set in the card, with the lists a chat picks from.
  const starts = page.getByRole('region', { name: 'New chats start with' });
  await starts.getByRole('button', { name: 'Change', exact: true }).click();
  const form = starts.getByRole('form', { name: 'New chats start with' });
  await expect(form.getByRole('button', { name: 'Model' })).toBeFocused();
  // Its lists load, so every setting can be picked.
  for (const name of ['Model', 'Agent', 'Approval', 'Code folder'])
    await expect(form.getByRole('button', { name, exact: true })).toBeEnabled();
  // All four are the app's picker; Hands-off is never a starting level.
  await form.getByRole('button', { name: 'Approval', exact: true }).click();
  const levels = page.getByRole('listbox', { name: 'Approval' });
  await expect(levels.getByRole('option')).toHaveText([
    'Your usual level',
    /^Ask/,
    /^Auto/,
    /^Block/,
  ]);
  await levels.getByRole('option', { name: /^Ask/ }).click();
  await expect(
    form.getByRole('button', { name: 'Approval', exact: true }),
  ).toContainText('Ask');
  await views(page, info, 'project-defaults-form');
  await form.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(form).toHaveCount(0);
  await expect(starts.getByRole('term')).toHaveText(['Approval']);
  await expect(starts.getByRole('definition')).toHaveText(['Ask']);
  await expect(
    starts.getByRole('button', { name: 'Change', exact: true }),
  ).toBeFocused();

  // Each sidebar project starts a chat in it, on hover or focus.
  const row = nav.getByRole('link', { name: 'Garden', exact: true });
  await row.hover();
  const here = nav.getByRole('button', {
    name: 'New chat in Garden',
    exact: true,
  });
  await expect(here).toBeVisible();
  await views(page, info, 'project-sidebar-new-chat');
  await here.click();
  await expect(composer(page)).toBeVisible();
  const crumb = page.getByRole('link', {
    name: 'Project: Garden',
    exact: true,
  });
  await expect(crumb).toBeVisible();
  // It starts at the project's level.
  await expect(
    page.getByRole('button', { name: /^Approvals: Ask/ }),
  ).toBeVisible();

  const saved = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname.endsWith('/draft') &&
      response.request().method() !== 'GET' &&
      response.ok(),
  );
  await composer(page).fill('When do the beans go in?');
  await saved;

  // New chat ▾ asks which project.
  await nav
    .getByRole('button', { name: 'New chat options', exact: true })
    .click();
  await page.getByRole('menuitem', { name: /^New chat in a project…/ }).click();
  const choose = page.getByRole('dialog', { name: 'New chat in a project' });
  const garden = choose.getByRole('button', { name: 'Garden', exact: true });
  await expect(garden).toBeVisible();
  // With more than six projects (other specs may leave some) a search comes first and takes the focus.
  const find = choose.getByRole('textbox', { name: 'Find a project' });
  await expect((await find.count()) ? find : garden).toBeFocused();
  await views(page, info, 'project-new-chat-choose');
  // A new project from the chooser, and the chat starts in it (an unused chat in
  // Garden would open again instead of a second one).
  await choose.getByRole('button', { name: 'New project…' }).click();
  const made = page.getByRole('dialog', { name: 'New project' });
  await made.getByRole('textbox', { name: 'Name' }).fill('Shed');
  await made
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(made).toHaveCount(0);
  await expect(
    page.getByRole('link', { name: 'Project: Shed', exact: true }),
  ).toBeVisible();
  await expect(composer(page)).toBeVisible();

  // The chat with something written in it is on Garden's page, also after a reload.
  await page.goto(projectUrl);
  await expect(
    page.getByRole('region', { name: 'Chats' }).getByRole('listitem'),
  ).toHaveCount(1);
});

test('a phone shows projects as chips on Chats, a project page with Back, and Move in a chat’s ⋯ menu (P2)', async ({
  page,
}, info) => {
  // Named at desktop size: on a phone the title opens the model sheet.
  await resize(page, DESKTOP);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await newConversation(page);
  await rename(page, 'Packing list');
  await resize(page, PHONE);
  await page
    .getByRole('button', { name: 'Conversation menu', exact: true })
    .click();
  await page.getByRole('menuitem', { name: 'Move to project…' }).click();
  const move = page.getByRole('dialog', {
    name: "Move 'Packing list' to a project",
  });
  await move.getByRole('button', { name: 'New project…' }).click();
  const dialog = page.getByRole('dialog', { name: 'New project' });
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Travel');
  await dialog.getByRole('radio', { name: 'Travel' }).click();
  await dialog.getByRole('radio', { name: 'Teal' }).click();
  await views(page, info, 'project-new-phone');
  await dialog
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(
    page.getByText("Moved 'Packing list' to Travel.", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('link', { name: 'Project: Travel', exact: true }),
  ).toBeVisible();
  await dismissNotices(page);
  await views(page, info, 'project-chat-header-phone');

  await page.goto('/app-v2/library');
  const chips = page.getByRole('navigation', { name: 'Projects', exact: true });
  await expect(
    chips.getByRole('link', { name: 'Travel', exact: true }),
  ).toBeVisible();
  await views(page, info, 'project-chips-phone');
  await chips.getByRole('link', { name: 'Travel', exact: true }).click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Travel', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('region', { name: 'Chats' }).getByRole('link', {
      name: /^Packing list/,
    }),
  ).toBeVisible();
  await views(page, info, 'project-page-phone');
  await page.getByRole('button', { name: 'Back', exact: true }).click();
  await expect(page).toHaveURL(/\/app-v2\/library$/);

  // Chats ⋯ starts a chat in a project too (P10).
  await page
    .getByRole('button', { name: 'More for Chats', exact: true })
    .click();
  await page
    .getByRole('menuitem', { name: 'New chat in a project…', exact: true })
    .click();
  const choose = page.getByRole('dialog', { name: 'New chat in a project' });
  // Each project is a full-width row a thumb can hit, as in the phone's other sheets.
  const dialogBox = await choose.boundingBox();
  for (const row of await choose
    .getByRole('button', { name: /Travel|New project/ })
    .all()) {
    const box = await row.boundingBox();
    expect(box?.height).toBeGreaterThanOrEqual(44);
    expect(box?.width).toBeGreaterThan((dialogBox?.width ?? 0) * 0.8);
  }
  await views(page, info, 'project-new-chat-choose-phone');
  await choose.getByRole('button', { name: 'Travel' }).click();
  await expect(composer(page)).toBeVisible();
  await expect(
    page.getByRole('link', { name: 'Project: Travel', exact: true }),
  ).toBeVisible();
});

test('a workflow is put in a project from its editor’s Project menu, and stays there (P7)', async ({
  page,
}, info) => {
  await resize(page, DESKTOP);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/app-v2/');
  const nav = await showNavigation(page);
  const dialog = await newProject(page, nav, 'Garden notes');
  await dialog
    .getByRole('button', { name: 'Create project', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Garden notes', exact: true }),
  ).toBeVisible();

  await page.goto('/app-v2/?tab=workflows');
  await page.getByRole('button', { name: 'New workflow', exact: true }).click();
  const editor = page.getByRole('form', { name: 'Create task', exact: true });
  await editor
    .getByRole('textbox', { name: 'Name', exact: true })
    .fill('Weekly garden plan');
  await editor
    .getByRole('textbox', { name: 'Message 1', exact: true })
    .fill('Plan this week in the garden.');
  await editor
    .getByRole('button', { name: 'Project: No project', exact: true })
    .click();
  const menu = page.getByRole('menu');
  // Other specs' projects share this server: ours is offered, No project last.
  await expect(
    menu.getByRole('menuitem', { name: 'Garden notes', exact: true }),
  ).toBeVisible();
  await expect(menu.getByRole('menuitem').last()).toHaveText('No project');
  await views(page, info, 'workflow-project-menu');
  await menu.getByRole('menuitem', { name: 'Garden notes' }).click();
  const chosen = editor.getByRole('button', {
    name: 'Project: Garden notes',
    exact: true,
  });
  await expect(chosen).toBeVisible();
  await views(page, info, 'workflow-project-chosen');
  await editor
    .getByRole('button', { name: 'Save workflow', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Workflows', exact: true }),
  ).toBeVisible();

  await page
    .getByRole('button', { name: 'Edit workflow: Weekly garden plan' })
    .click();
  await expect(
    page
      .getByRole('form', { name: 'Edit task', exact: true })
      .getByRole('button', { name: 'Project: Garden notes', exact: true }),
  ).toBeVisible();
});
