import { readLayout } from './panel-helpers';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
  writeEvidence,
} from './evidence';
import {
  assertWorkspaceIdentity,
  composer,
  conversationState,
  fixtureState,
  fixtureResources,
  naturalResourceResult,
  markWorkspaceIdentity,
  newConversation,
  openConversation,
  reloadDocument,
  releaseProducer,
  captureActualResourcePanels,
  assertConversationSummaries,
  dismissContext,
  leavePanels,
  openAddResource,
  revealContext,
  pointOnCanvas,
  settledCanvas,
} from './unified-helpers';

// Playwright's built-in blocker reads a forbidden getter in opaque srcdoc.
// Retain registration blocking without generating an instrumentation exception.
test.use({ serviceWorkers: 'allow' });
test.beforeEach(async ({ context }) => {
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
});

test('a coding request gets a code folder from the assistant, then work continues in it', async ({
  page,
}) => {
  const conversation = await newConversation(page);
  await composer(page).fill('Build a landing page natural code fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  // The model called create_code_folder: a card, not a pre-turn setup.
  const card = page.getByRole('group', {
    name: 'Created code folder Landing page',
  });
  await expect(card).toBeVisible();
  for (const name of ['Open', 'Rename', 'Undo'])
    await expect(card.getByRole('button', { name, exact: true })).toBeVisible();
  // The follow-up step runs with the new folder bound and builds in it.
  await expect(
    page.getByRole('note').filter({ hasText: 'Continuing in Landing page' }),
  ).toBeVisible();
  await expect(
    page
      .getByText('Built the synthetic landing page in the bound draft.')
      .first(),
  ).toBeVisible();
  await expect
    .poll(
      async () => (await naturalResourceResult(page, conversation)).bindings,
    )
    .toMatchObject([
      { kind: 'workspace', file_exists: true, git_present: false },
    ]);
  await expect(
    (await revealContext(page)).getByRole('heading', { name: 'Working on' }),
  ).toBeVisible();
  await dismissContext(page);
  await expect(page.getByRole('region', { name: 'Side panels' })).toHaveCount(
    0,
  );
});

test('a created code folder can be renamed, and Undo never deletes the work added to it', async ({
  page,
}, testInfo) => {
  testInfo.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 1,
      owner: 'resources code-folder Undo',
      fixture:
        'The fixture turn writes index.html into the new folder, so Undo is refused (resource_not_empty)',
    }),
  });
  const conversation = await newConversation(page);
  await composer(page).fill('Build a landing page natural code fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(
    page
      .getByText('Built the synthetic landing page in the bound draft.')
      .first(),
  ).toBeVisible();
  let card = page.getByRole('group', {
    name: 'Created code folder Landing page',
  });
  await card.getByRole('button', { name: 'Rename', exact: true }).click();
  const field = card.getByRole('textbox', {
    name: 'Name of the code folder',
  });
  await field.fill('Fixture site');
  await field.press('Enter');
  card = page.getByRole('group', { name: 'Created code folder Fixture site' });
  await expect(card).toBeVisible();
  // The follow-up turn wrote index.html, so Undo would delete work: it says
  // so and leaves the folder, its file and the conversation's use of it.
  await card.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(card.getByRole('alert')).toHaveText(
    'This code folder has files in it now, and Undo would delete them, so Row-Bot left it as it is. You can still remove it from this conversation in Context; its files stay.',
  );
  await expect(card).toBeVisible();
  await expect(page.getByText('Resource unavailable')).toHaveCount(0);
  expect(
    (await conversationState(page, conversation)).conversation.resource_bindings
      .length,
  ).toBe(1);
  expect((await naturalResourceResult(page, conversation)).bindings).toEqual([
    expect.objectContaining({ kind: 'workspace', file_exists: true }),
  ]);
});

test('React Context and detail remain usable across desktop, narrow, mobile, light and dark', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await newConversation(page);
  await screenshot(page, testInfo, 'empty-chat-dark-desktop');
  await composer(page).fill('Build a landing page natural code fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(
    page
      .getByText('Built the synthetic landing page in the bound draft.')
      .first(),
  ).toBeVisible();
  await expect(page.getByRole('region', { name: 'Side panels' })).toHaveCount(
    0,
  );
  // The draft was bound after the chat painted: its details wait for the
  // toggle, which says something is new (5.6 K1).
  const toggle = page.getByRole('button', {
    name: 'Conversation details',
    exact: true,
  });
  await expect(toggle).toHaveAccessibleDescription('Something new');
  await toggle.click();
  const context = page.getByRole('complementary', {
    name: 'Conversation details',
  });
  await context
    .getByRole('button', { name: /Landing page.*Developer/ })
    .click();
  await expect(page.getByRole('region', { name: 'Side panels' })).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Conversation details', exact: true }),
  ).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, testInfo, 'code-detail-dark-desktop');
  const sideBefore = (await readLayout(page)).side.size;
  const resize = await page
    .getByRole('separator', { name: 'Resize side panel' })
    .boundingBox();
  expect(resize).not.toBeNull();
  await page.mouse.move(
    resize!.x + resize!.width / 2,
    resize!.y + resize!.height / 2,
  );
  await page.mouse.down();
  await page.mouse.move(resize!.x - 70, resize!.y + resize!.height / 2, {
    steps: 6,
  });
  await page.mouse.up();
  await expect
    .poll(async () => (await readLayout(page)).side.size)
    .not.toBe(sideBefore);
  await page.getByRole('button', { name: 'Focus mode' }).click();
  await expect(
    page.getByRole('button', { name: 'Exit focus mode' }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'code-detail-maximized');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Focus mode' })).toBeVisible();
  await page.evaluate(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({ version: 1, appearance: 'light' }),
    );
  });
  await reloadDocument(page);
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(page.getByRole('region', { name: 'Side panels' })).toBeVisible();
  await expect(
    page
      .getByText('Built the synthetic landing page in the bound draft.')
      .first(),
  ).toBeVisible();
  await expect(
    page.getByText('Folder is not a Git repository').first(),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Conversation details', exact: true }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'code-detail-light-desktop');
  await page.setViewportSize({ width: 980, height: 800 });
  const narrowBack = page.getByRole('button', {
    name: 'Back to conversation',
    exact: true,
  });
  await expect(narrowBack).toBeVisible();
  await narrowBack.click();
  await expect(
    page.getByRole('button', { name: 'Conversation details', exact: true }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'code-narrow-desktop');
  await page.setViewportSize({ width: 390, height: 844 });
  const back = page.getByRole('button', {
    name: 'Back to conversation',
    exact: true,
  });
  if (await back.isVisible()) await back.click();
  // Phones keep Context in the header's menu.
  await page
    .getByRole('button', { name: 'Conversation menu', exact: true })
    .focus();
  await page.keyboard.press('Enter');
  await page
    .getByRole('menuitem', { name: 'Conversation details', exact: true })
    .click();
  await expect(
    page
      .getByRole('complementary', { name: 'Conversation details' })
      .getByRole('button', { name: /Landing page.*Developer/ }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'context-light-mobile');
  await assertNoOverflow(page);
});

test('generated output is retained explicitly and can be handed to Developer without another generation', async ({
  page,
}) => {
  const conversation = await newConversation(page);
  await composer(page).fill('Build a landing page natural code fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(
    page
      .getByText('Built the synthetic landing page in the bound draft.')
      .first(),
  ).toBeVisible();
  await composer(page).fill('Generate an image rich fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  let call!: Awaited<ReturnType<typeof fixtureState>>['calls'][number];
  await expect
    .poll(async () => {
      call = (await fixtureState(page)).calls.find(
        (item) =>
          item.conversation_id === conversation && item.case === 'tools-media',
      )!;
      return Boolean(call);
    })
    .toBe(true);
  await releaseProducer(page, call);
  await expect(
    page.getByRole('img', { name: 'Generated result', exact: true }),
  ).toBeVisible();
  let context = await revealContext(page);
  await expect(context.getByRole('heading', { name: 'Outputs' })).toBeVisible();
  await expect(
    context.getByRole('button', { name: /^Open Image/ }).first(),
  ).toBeVisible();
  await context
    .getByRole('button', { name: /^Actions for Image/ })
    .first()
    .click();
  await page.getByRole('menuitem', { name: 'Use in code folder' }).click();
  await expect(composer(page)).toHaveValue(/developer's media import/i);
  // The draft save can wait while the media run finalises; reload only once
  // it is saved, as a person would see "Draft saved".
  await dismissContext(page);
  await expect(
    page.getByRole('status').filter({ hasText: /^Draft saved$/ }),
  ).toBeVisible();
  context = await revealContext(page);
  await context
    .getByRole('button', { name: /^Actions for Image/ })
    .first()
    .click();
  await page.getByRole('menuitem', { name: 'Save to workspace' }).click();
  // Kept under its own name in the workspace's Saved outputs folder (W3).
  await expect(
    context.getByText(/^Saved to your workspace as Saved outputs\/[^/]+\.png$/),
  ).toBeVisible();
  expect(
    (await fixtureState(page)).calls.filter(
      (item) =>
        item.conversation_id === conversation && item.case === 'tools-media',
    ),
  ).toHaveLength(1);
  await reloadDocument(page);
  await expect(
    (await revealContext(page)).getByRole('heading', { name: 'Outputs' }),
  ).toBeVisible();
  await expect(composer(page)).toHaveValue(/developer's media import/i);
});

test('a deck request gets a design from the assistant, drafted in the next step', async ({
  page,
}, testInfo) => {
  testInfo.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 1,
      upTo: true,
      owner: 'Phase 11 conversation-first creation',
      fixture:
        'The follow-up step drafts the deck while its panel opens: a preview read for the revision before the draft answers 409 and the panel re-reads the current one',
    }),
  });
  const conversation = await newConversation(page);
  await composer(page).fill('Make a presentation deck natural design fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect
    .poll(
      async () => (await naturalResourceResult(page, conversation)).bindings,
    )
    .toMatchObject([
      { kind: 'artifact', page_count: 1, first_title: 'Fixture cover' },
    ]);
  const card = page.getByRole('group', { name: 'Created design Fixture deck' });
  // The drafted deck may open by itself (the turn changed it; on a phone it
  // then covers the chat); otherwise its card opens it. Either way the design
  // is one step away.
  const preview = page.getByRole('region', {
    name: 'Design preview',
    exact: true,
  });
  await expect(async () => {
    if (await preview.isVisible()) return;
    await card
      .getByRole('button', { name: 'Open', exact: true })
      .click({ timeout: 2_000 });
    await expect(preview).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 20_000 });
  await screenshot(page, testInfo, 'design-created-and-open');
  // Back in the chat: one card for it and the step's reply.
  await leavePanels(page);
  await expect(card).toHaveCount(1);
  await expect(
    page.getByText('Created the synthetic presentation in the bound design.'),
  ).toHaveCount(1);
});

test(
  'two Decks require an explicit captured write target independent of panel focus',
  { tag: '@phone' },
  async ({ page }, info) => {
    const conversation = await newConversation(page);
    // The window closes on each design and opens fresh for the next (U22).
    for (const [index, name] of [
      'First target Deck',
      'Second target Deck',
    ].entries()) {
      await openAddResource(page);
      const setup = page.getByRole('dialog', {
        name: 'Add resource',
        exact: true,
      });
      await setup
        .getByRole('textbox', { name: 'Name (optional)', exact: true })
        .fill(name);
      await setup
        .getByRole('button', { name: 'Create Deck', exact: true })
        .click();
      await expect
        .poll(
          async () =>
            (await conversationState(page, conversation)).conversation
              .resource_bindings.length,
        )
        .toBe(index + 1);
      await expect(setup).toBeHidden();
      await leavePanels(page);
    }
    const targets = (await conversationState(page, conversation)).conversation
      .resource_bindings;
    const first = targets[0].binding_id;
    if (page.viewportSize()!.width < 768) {
      // A phone chooses it in + › Chat settings › Work in a folder or design.
      await page
        .getByRole('button', { name: 'Add files and more', exact: true })
        .click();
      await page.getByRole('menuitem', { name: /^Chat settings/ }).click();
      const where = page.getByRole('menuitem', {
        name: /^Work in a folder or design/,
      });
      await expect(where).toContainText('Not writing to one');
      await where.click();
      await page
        .getByRole('group', { name: 'Design target', exact: true })
        .getByRole('menuitemradio', { name: 'First target Deck', exact: true })
        .click();
      await expect(page.getByRole('menu')).toHaveCount(0);
    } else {
      await expect(
        page.getByRole('button', { name: 'Design target', exact: true }),
      ).toContainText('Design · None');
      await page
        .getByRole('button', { name: 'Design target', exact: true })
        .click();
      await page
        .getByRole('menuitem', { name: 'First target Deck', exact: true })
        .click();
    }
    await composer(page).fill('target fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(
      page.getByText('Captured target is active.', { exact: true }),
    ).toBeVisible();
    const call = (await fixtureState(page)).calls
      .filter((item) => item.conversation_id === conversation)
      .at(-1)!;
    try {
      expect(call.accepted_binding_ids).toEqual([first]);
      await (
        await revealContext(page)
      )
        .getByRole('button', { name: 'Second target Deck Design' })
        .click();
      await expect(
        page.getByRole('region', { name: 'Design preview', exact: true }),
      ).toBeVisible();
      await releaseProducer(page, call);
      await expect
        .poll(
          async () =>
            (await fixtureState(page)).calls.find(
              (item) => item.generation_id === call.generation_id,
            )?.final_binding_ids,
        )
        .toEqual([first]);
      await leavePanels(page);
      if (page.viewportSize()!.width < 768) {
        await page
          .getByRole('button', { name: 'Add files and more', exact: true })
          .click();
        await page.getByRole('menuitem', { name: /^Chat settings/ }).click();
        await expect(
          page.getByRole('menuitem', { name: /^Work in a folder or design/ }),
        ).toContainText('First target Deck');
        await page.keyboard.press('Escape');
        await page.keyboard.press('Escape');
        await expect(page.getByRole('menu')).toHaveCount(0);
      } else {
        await expect(
          page.getByRole('button', { name: 'Design target', exact: true }),
        ).toContainText('First target Deck');
      }
      await writeEvidence(info, 'two-deck-target-capture', {
        conversation,
        targets,
        acceptedBinding: first,
        focusedResource: targets[1].resource_id,
        finalBindings: [first],
      });
      await screenshot(page, info, 'explicit-target-after-other-panel-focus');
    } finally {
      await releaseProducer(page, call).catch(() => undefined);
    }
  },
);

test('optional first-draft provider failure preserves the confirmed Deck and never automatically resubmits', async ({
  page,
}, info) => {
  const conversation = await newConversation(page);
  await composer(page).fill('Unsent chat draft survives first-draft failure');
  await openAddResource(page);
  const setup = page.getByRole('dialog', { name: 'Add resource', exact: true });
  await setup
    .getByRole('textbox', { name: 'Name (optional)', exact: true })
    .fill('Failure retained Deck');
  await setup
    .getByRole('textbox', { name: 'Brief (optional)', exact: true })
    .fill('fail first draft');
  // A brief means "draft it now": Create makes the Deck and starts its
  // first draft in one step, then the dialog closes (U35).
  await expect(
    setup.getByRole('switch', { name: 'Draft it now', exact: true }),
  ).toBeChecked();
  await setup.getByRole('button', { name: 'Create Deck', exact: true }).click();
  await expect(setup).toBeHidden();
  const before = await conversationState(page, conversation);
  expect(before.conversation.resource_bindings).toHaveLength(1);
  await expect
    .poll(
      async () =>
        (await fixtureState(page)).calls
          .filter((item) => item.conversation_id === conversation)
          .at(-1)?.quiesced,
    )
    .toBe(true);
  await leavePanels(page);
  await expect(
    page
      .getByRole('status')
      .filter({ hasText: /^The response was interrupted\./ }),
  ).toBeVisible();
  await expect(composer(page)).toHaveValue(
    'Unsent chat draft survives first-draft failure',
  );
  await reloadDocument(page);
  await expect(composer(page)).toHaveValue(
    'Unsent chat draft survives first-draft failure',
  );
  // Opened again, the form starts fresh: nothing of the Deck that was made, and nothing made by opening it.
  await openAddResource(page);
  await expect(
    setup.getByRole('textbox', { name: 'Name (optional)', exact: true }),
  ).toHaveValue('');
  await expect(
    setup.getByRole('textbox', { name: 'Brief (optional)', exact: true }),
  ).toHaveValue('');
  await expect(
    setup.getByRole('button', { name: 'Create Deck', exact: true }),
  ).toBeEnabled();
  await page.keyboard.press('Escape');
  await expect(setup).toBeHidden();
  const calls = async () =>
    (await fixtureState(page)).calls.filter(
      (item) => item.conversation_id === conversation,
    );
  const after = await conversationState(page, conversation);
  expect(after.conversation.resource_bindings).toEqual(
    before.conversation.resource_bindings,
  );
  const first = await calls();
  expect(first).toHaveLength(1);
  expect(first[0].accepted_binding_ids).toEqual([
    before.conversation.resource_bindings[0].binding_id,
  ]);
  await screenshot(page, info, 'confirmed-deck-after-generation-failure');

  // The chat is where the draft is tried again, once and only when the person asks.
  const resume = page
    .locator('.turn-notice')
    .getByRole('button', { name: 'Resume', exact: true });
  await expect(resume).toBeEnabled();
  await resume.click();
  await expect.poll(async () => (await calls()).length).toBe(2);
  await expect.poll(async () => (await calls()).at(-1)?.quiesced).toBe(true);
  await expect(resume).toHaveCount(0);
  const resumed = await conversationState(page, conversation);
  expect(resumed.conversation.resource_bindings).toEqual(
    before.conversation.resource_bindings,
  );
  await expect(composer(page)).toHaveValue(
    'Unsent chat draft survives first-draft failure',
  );
  await writeEvidence(info, 'first-draft-partial-failure', {
    conversation,
    bindings: resumed.conversation.resource_bindings,
    generation: first[0].generation_id,
    providerInvocations: 1,
    draft: 'retained',
    again: 'one more call, by Resume',
  });
});

test('Context creates and reuses a Deck in ordinary conversations', async ({
  page,
}, testInfo) => {
  const original = await newConversation(page);
  const deckName = `Context Deck ${testInfo.project.name}`;
  await composer(page).fill('Original chat draft survives Context setup');
  const before = await fixtureState(page);
  await expect(
    page.getByRole('button', { name: 'New resource', exact: true }),
  ).toHaveCount(0);
  await openAddResource(page);
  let dialog = page.getByRole('dialog', { name: 'Add resource', exact: true });
  await dialog
    .getByRole('textbox', { name: 'Name (optional)', exact: true })
    .fill(deckName);
  await dialog
    .getByRole('button', { name: 'Create Deck', exact: true })
    .click();
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL(new RegExp(`/conversations/${original}$`));
  await leavePanels(page);
  const created = await conversationState(page, original);
  expect(created.conversation.resource_bindings).toHaveLength(1);
  for (let attempt = 0; attempt < 2; attempt++) {
    const fresh = await newConversation(page);
    await expect(composer(page)).toHaveValue('');
    await openAddResource(page);
    dialog = page.getByRole('dialog', { name: 'Add resource', exact: true });
    await dialog
      .getByRole('radio', { name: 'Open saved', exact: true })
      .click();
    await dialog
      .getByRole('button', {
        name: `${deckName} Resource ID: ${created.conversation.resource_bindings[0].resource_id}`,
        exact: true,
      })
      .click();
    await dialog
      .getByRole('button', { name: 'Add to this conversation', exact: true })
      .click();
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(new RegExp(`/conversations/${fresh}$`));
    await leavePanels(page);
    expect(
      (await conversationState(page, fresh)).conversation.resource_bindings[0]
        .resource_id,
    ).toBe(created.conversation.resource_bindings[0].resource_id);
  }
  await openConversation(page, original);
  await expect(composer(page)).toHaveValue(
    'Original chat draft survives Context setup',
  );
  expect((await fixtureState(page)).calls).toHaveLength(before.calls.length);
  await writeEvidence(testInfo, 'context-resource-origin', {
    original,
    bindings: created.conversation.resource_bindings,
    repeatedReuse: 2,
    providerCalls: 0,
  });
});

test('explicit saved-folder selection reuses its real identity without editing files or Git', async ({
  page,
}, testInfo) => {
  const conversation = await newConversation(page);
  const before = await fixtureResources(page);
  const callsBefore = (await fixtureState(page)).calls.length;
  await composer(page).fill('Folder registration draft');
  await openAddResource(page);
  const dialog = page.getByRole('dialog', {
    name: 'Add resource',
    exact: true,
  });
  await dialog.getByRole('radio', { name: 'Code folder', exact: true }).click();
  await dialog.getByRole('radio', { name: 'Open saved', exact: true }).click();
  await dialog
    .getByRole('button', {
      name: `Phase 1 workspace Resource ID: ${before.workspace_id}`,
      exact: true,
    })
    .click();
  await dialog
    .getByRole('button', { name: 'Add to this conversation', exact: true })
    .click();
  await expect
    .poll(
      async () =>
        (await conversationState(page, conversation)).conversation
          .resource_bindings.length,
    )
    .toBe(1);
  await page.keyboard.press('Escape');
  await leavePanels(page);
  const bound = (await conversationState(page, conversation)).conversation
    .resource_bindings;
  expect(bound[0].resource_id).toBe(before.workspace_id);
  expect(await fixtureResources(page)).toEqual(before);
  expect(before.git_present).toBe(false);
  await expect(composer(page)).toHaveValue('Folder registration draft');
  await screenshot(page, testInfo, 'authorized-existing-folder');
  const fresh = await newConversation(page);
  await openAddResource(page);
  const saved = page.getByRole('dialog', { name: 'Add resource', exact: true });
  await saved.getByRole('radio', { name: 'Code folder', exact: true }).click();
  await saved.getByRole('radio', { name: 'Open saved', exact: true }).click();
  await saved
    .getByRole('button', {
      name: `Phase 1 workspace Resource ID: ${before.workspace_id}`,
      exact: true,
    })
    .click();
  await saved
    .getByRole('button', { name: 'Add to this conversation', exact: true })
    .click();
  await expect
    .poll(
      async () =>
        (await conversationState(page, fresh)).conversation.resource_bindings
          .length,
    )
    .toBe(1);
  const separateBinding = (await conversationState(page, fresh)).conversation
    .resource_bindings[0];
  expect(separateBinding.resource_id).toBe(bound[0].resource_id);
  expect(separateBinding.binding_id).not.toBe(bound[0].binding_id);
  await page.keyboard.press('Escape');
  await leavePanels(page);
  // Leaving retires the document (pagehide), which disposes the client and
  // aborts a draft save still in flight: wait for the save to land first.
  const draftSaved = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname.endsWith('/draft') &&
      response.request().method() !== 'GET' &&
      response.ok(),
  );
  await composer(page).fill('Separate workspace conversation draft');
  await draftSaved;
  await openConversation(page, conversation);
  await expect(composer(page)).toHaveValue('Folder registration draft');
  await openConversation(page, fresh);
  await expect(composer(page)).toHaveValue(
    'Separate workspace conversation draft',
  );
  expect(await fixtureResources(page)).toEqual(before);
  expect((await fixtureState(page)).calls).toHaveLength(callsBefore);
  await writeEvidence(testInfo, 'explicit-shared-workspace-conversation', {
    resourceId: before.workspace_id,
    firstConversation: conversation,
    secondConversation: fresh,
    separateBinding,
    providerInvocations: 0,
    fileChecksumUnchanged: before.fixture_file_sha256,
    gitCreated: false,
  });
  await writeEvidence(testInfo, 'existing-folder-integrity', {
    conversation,
    binding: bound[0],
    checksum: before.fixture_file_sha256,
    gitCreated: false,
  });
  await openConversation(page, conversation);
  await composer(page).fill('rich fixture in its code folder');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  let held!: Awaited<ReturnType<typeof fixtureState>>['calls'][number];
  await expect
    .poll(async () => {
      held = (await fixtureState(page)).calls.find(
        (item) =>
          item.conversation_id === conversation && item.case === 'tools-media',
      )!;
      return Boolean(held);
    })
    .toBe(true);
  try {
    await openConversation(page, fresh);
    await composer(page).fill('Second writer fixture in its code folder');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await revealContext(page);
    await expect
      .poll(
        async () =>
          (await conversationState(page, fresh)).workspace.writer_status,
      )
      .toBe('queued');
    const wait = page
      .getByRole('status')
      .filter({ hasText: 'another chat or helper is working in it' });
    await expect(wait).toBeVisible();
    await expect(
      page.getByText('Waiting for the code folder: it is in use').first(),
    ).toBeVisible();
    await wait.getByRole('button', { name: 'Stop', exact: true }).click();
    await expect(wait).toHaveCount(0);
  } finally {
    await releaseProducer(page, held);
  }
  expect(await fixtureResources(page)).toEqual(before);
});

test(
  'adding a real Deck and saved workspace preserves the live conversation, settings and attachment draft',
  { tag: '@phone' },
  async ({ page }, testInfo) => {
    const conversation = await newConversation(page);
    const initial = await conversationState(page, conversation);
    await composer(page).fill('Keep working while I add resources');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(
      page.getByText('Synthetic stream is active.', { exact: true }),
    ).toBeVisible();
    const call = (await fixtureState(page)).calls.at(-1)!;
    try {
      await composer(page).fill('Unsent multi-resource draft');
      // Attaching a file lives in the composer's + menu: Files on a phone's
      // sheet, beside Camera and Photos.
      await page
        .getByRole('button', { name: 'Add files and more', exact: true })
        .click();
      const chooser = page.waitForEvent('filechooser');
      await page
        .getByRole('menuitem', {
          name: page.viewportSize()!.width < 768 ? 'Files' : 'Attach file',
          exact: true,
        })
        .click();
      await (
        await chooser
      ).setFiles({
        name: 'synthetic-note.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from('Synthetic attachment content'),
      });
      await expect(
        page.getByRole('button', {
          name: 'Remove synthetic-note.txt',
          exact: true,
        }),
      ).toBeVisible();
      await expect
        .poll(
          async () =>
            (await conversationState(page, conversation)).draft.attachments
              .length,
        )
        .toBe(1);
      await markWorkspaceIdentity(page);
      await openAddResource(page);
      let dialog = page.getByRole('dialog', {
        name: 'Add resource',
        exact: true,
      });
      await dialog
        .getByRole('textbox', { name: 'Name (optional)', exact: true })
        .fill('Phase 3 review Deck');
      await dialog
        .getByRole('button', { name: 'Create Deck', exact: true })
        .click();
      await expect
        .poll(
          async () =>
            (await conversationState(page, conversation)).conversation
              .resource_bindings.length,
        )
        .toBe(1);
      await expect(dialog).toBeHidden();
      if (page.viewportSize()!.width < 1024)
        await page
          .getByRole('button', { name: 'Back to conversation', exact: true })
          .click();
      await assertWorkspaceIdentity(page);
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');

      await openAddResource(page);
      dialog = page.getByRole('dialog', { name: 'Add resource', exact: true });
      await dialog
        .getByRole('radio', { name: 'Code folder', exact: true })
        .click();
      await dialog
        .getByRole('radio', { name: 'Open saved', exact: true })
        .click();
      await dialog
        .getByRole('button', {
          name: `Phase 1 workspace Resource ID: ${(await fixtureResources(page)).workspace_id}`,
          exact: true,
        })
        .click();
      await dialog
        .getByRole('button', { name: 'Add to this conversation', exact: true })
        .click();
      await expect
        .poll(
          async () =>
            (await conversationState(page, conversation)).conversation
              .resource_bindings.length,
        )
        .toBe(2);
      await expect(dialog).toBeHidden();
      if (page.viewportSize()!.width < 1024)
        await page
          .getByRole('button', { name: 'Back to conversation', exact: true })
          .click();
      await assertWorkspaceIdentity(page);
      await expect(page).toHaveURL(
        new RegExp(`/app-v2/conversations/${conversation}$`),
      );
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
      await expect(
        page.getByRole('button', {
          name: 'Remove synthetic-note.txt',
          exact: true,
        }),
      ).toBeVisible();
      const bound = await conversationState(page, conversation);
      expect(bound.workspace.controls).toEqual(initial.workspace.controls);
      expect(
        bound.conversation.resource_bindings.map((item) => item.kind).sort(),
      ).toEqual(['artifact', 'workspace']);
      expect((await fixtureState(page)).calls.at(-1)?.generation_id).toBe(
        call.generation_id,
      );
      const originalViewport = page.viewportSize()!;
      const registered = (await readLayout(page)).panels;
      for (const viewport of [
        originalViewport.width >= 1024
          ? { width: 390, height: 844 }
          : { width: 1440, height: 900 },
        originalViewport,
      ]) {
        const activeBeforeResize = (await readLayout(page)).activePanelId;
        await page.setViewportSize(viewport);
        const back = page.getByRole('button', {
          name: 'Back to conversation',
          exact: true,
        });
        if (viewport.width < 1024 && activeBeforeResize !== null) {
          await expect(
            page.getByRole('region', { name: 'Compact panel', exact: true }),
          ).toBeVisible();
          await back.click();
        }
        await expect(
          page.getByRole('region', { name: 'Compact panel', exact: true }),
        ).toHaveCount(0);
        await assertWorkspaceIdentity(page);
        await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
        await expect(
          page.getByRole('button', {
            name: 'Remove synthetic-note.txt',
            exact: true,
          }),
        ).toBeVisible();
        expect(
          (await readLayout(page)).panels.map((p) => p.instance_id),
        ).toEqual(registered.map((p) => p.instance_id));
        expect(
          (await conversationState(page, conversation)).conversation
            .resource_bindings,
        ).toEqual(bound.conversation.resource_bindings);
      }
      const persisted = await readLayout(page);
      await reloadDocument(page);
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
      expect((await readLayout(page)).panels).toEqual(persisted.panels);
      await page.evaluate(() => {
        const size =
          innerWidth >= 1024
            ? 'desktop'
            : innerWidth >= 768
              ? 'tablet'
              : 'phone';
        const id = decodeURIComponent(
          location.pathname.split('/conversations/')[1],
        );
        const key = Object.keys(localStorage).find(
          (value) =>
            value.startsWith('row-bot:layout:v2:') &&
            value.endsWith(`:${encodeURIComponent(id)}:${size}`),
        )!;
        const layout = JSON.parse(localStorage.getItem(key)!);
        localStorage.setItem(
          key,
          JSON.stringify({
            ...layout,
            version: 0,
            navigation: 278,
            side: 99999,
            bottom: 1,
            activePanelId: null,
          }),
        );
      });
      await reloadDocument(page);
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
      const migrated = await readLayout(page);
      expect(migrated.version).toBe(2);
      expect(migrated.panels).toEqual(persisted.panels);
      await markWorkspaceIdentity(page);
      await assertWorkspaceIdentity(page);
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
      await expect(
        page.getByRole('button', {
          name: 'Remove synthetic-note.txt',
          exact: true,
        }),
      ).toBeVisible();
      const afterLayout = await conversationState(page, conversation);
      expect(afterLayout.conversation.resource_bindings).toEqual(
        bound.conversation.resource_bindings,
      );
      expect(afterLayout.workspace.controls).toEqual(bound.workspace.controls);
      expect(
        (await fixtureState(page)).calls.find(
          (item) => item.generation_id === call.generation_id,
        )?.quiesced,
      ).toBe(false);
      await writeEvidence(testInfo, 'real-resource-layout-lifecycle', {
        persisted,
        migrated,
        generation: call.generation_id,
        reloads: 2,
        draft: 'retained',
        attachment: 'retained',
        bindings: 'unchanged',
      });
      await releaseProducer(page, call);
      await expect(
        page.getByText(
          'Synthetic stream is active. Synthetic stream settled.',
          {
            exact: true,
          },
        ),
      ).toHaveCount(1);
      await captureActualResourcePanels(
        page,
        testInfo,
        'Phase 3 review Deck',
        'live-multi-resource',
      );
      await assertConversationSummaries(page);
      await assertNoOverflow(page);
      await screenshot(page, testInfo, 'conversation-with-real-resources');
      await accessibility(page, testInfo, 'multi-resource-workspace-axe', {
        opaquePreview: true,
      });
      await reloadDocument(page);
      await expect(composer(page)).toHaveValue('Unsent multi-resource draft');
      await expect(
        page.getByRole('button', {
          name: 'Remove synthetic-note.txt',
          exact: true,
        }),
      ).toBeVisible();
      expect(
        (await conversationState(page, conversation)).conversation
          .resource_bindings,
      ).toEqual(bound.conversation.resource_bindings);
      await writeEvidence(testInfo, 'additive-resource-identities', {
        conversation,
        generation: call.generation_id,
        bindings: bound.conversation.resource_bindings,
        draft: 'retained',
        attachment: 'retained',
        controls: 'unchanged',
      });
    } finally {
      await releaseProducer(page, call).catch(() => undefined);
    }
  },
);

test('cancel before creating a resource keeps the chat draft and creates no binding', async ({
  page,
}, testInfo) => {
  const conversation = await newConversation(page);
  await composer(page).fill('Keep this draft after cancellation');
  const initial = await conversationState(page, conversation);
  await markWorkspaceIdentity(page);
  // Focus returns to what opened the dialog: Context's Add resource, or the
  // composer's + where Context is a sheet.
  const inline = page.getByRole('button', {
    name: 'Add resource',
    exact: true,
  });
  const opener = (await inline.isVisible())
    ? inline
    : page.getByRole('button', { name: 'Add files and more', exact: true });
  await openAddResource(page);
  const dialog = page.getByRole('dialog', {
    name: 'Add resource',
    exact: true,
  });
  await dialog
    .getByRole('textbox', { name: 'Name (optional)', exact: true })
    .fill('Never created');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
  await assertWorkspaceIdentity(page);
  await expect(composer(page)).toHaveValue(
    'Keep this draft after cancellation',
  );
  expect(
    (await conversationState(page, conversation)).conversation
      .resource_bindings,
  ).toEqual(initial.conversation.resource_bindings);
  await screenshot(page, testInfo, 'cancelled-setup-draft');
});

test(
  'a late resource setup receipt retains its original A binding after navigation through B to C',
  { tag: '@phone' },
  async ({ page }, testInfo) => {
    const createThroughNavigation = async () => {
      if (page.viewportSize()!.width < 768) {
        // A phone has no drawer: a chat's header has New chat.
        await page
          .locator('header.conversation-heading')
          .getByRole('button', { name: 'New chat', exact: true })
          .click();
        return;
      }
      const navigation = page.getByRole('navigation', {
        name: 'Workspace navigation',
        exact: true,
      });
      if (!(await navigation.isVisible()))
        await page
          .getByRole('button', { name: 'Toggle navigation', exact: true })
          .click();
      await navigation
        .getByRole('button', { name: 'New chat', exact: true })
        .click();
    };
    const a = await newConversation(page);
    await composer(page).fill('Conversation A retained draft');
    let resolveEntered!: () => void;
    const entered = new Promise<void>((resolve) => {
      resolveEntered = resolve;
    });
    let release!: () => void;
    const barrier = new Promise<void>((resolve) => {
      release = resolve;
    });
    let releaseOpen = () => {};
    const endpoint = `/api/v1/conversations/${a}/commands`;
    await page.route(`**${endpoint}`, async (route) => {
      const response = await route.fetch();
      resolveEntered();
      await barrier;
      await route.fulfill({ response });
    });
    await openAddResource(page);
    const dialog = page.getByRole('dialog', {
      name: 'Add resource',
      exact: true,
    });
    await dialog
      .getByRole('textbox', { name: 'Name (optional)', exact: true })
      .fill('Late A Deck');
    await dialog
      .getByRole('button', { name: 'Create Deck', exact: true })
      .click();
    try {
      await entered;
      await page.keyboard.press('Escape');
      await createThroughNavigation();
      await expect(page).not.toHaveURL(new RegExp(`/conversations/${a}$`));
      const b = new URL(page.url()).pathname.split('/').at(-1)!;
      await composer(page).fill('Conversation B retained draft');
      let openEntered!: () => void;
      const enteredOpen = new Promise<void>((resolve) => {
        openEntered = resolve;
      });
      const heldOpen = new Promise<void>((resolve) => {
        releaseOpen = resolve;
      });
      const openPattern = '**/api/v1/conversations/*/open';
      await page.route(openPattern, async (route) => {
        const response = await route.fetch();
        openEntered();
        await heldOpen;
        await route.fulfill({ response });
      });
      await createThroughNavigation();
      await expect(page).not.toHaveURL(new RegExp(`/conversations/${b}$`));
      const c = new URL(page.url()).pathname.split('/').at(-1)!;
      await enteredOpen;
      await composer(page).fill('Conversation C stays in focus');
      await expect(composer(page)).toHaveValue('Conversation C stays in focus');
      const openedC = page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname ===
          `/api/v1/conversations/${c}/open`,
      );
      releaseOpen();
      await openedC;
      await page.unroute(openPattern);
      await expect(
        page.getByRole('status').filter({ hasText: /^Draft saved$/ }),
      ).toBeVisible();
      const arrived = page.waitForResponse(
        (response) => new URL(response.url()).pathname === endpoint,
      );
      release();
      await arrived;
      await expect(page).toHaveURL(new RegExp(`/conversations/${c}$`));
      await expect(composer(page)).toHaveValue('Conversation C stays in focus');
      expect(
        (await conversationState(page, a)).conversation.resource_bindings,
      ).toHaveLength(1);
      expect(
        (await conversationState(page, b)).conversation.resource_bindings,
      ).toHaveLength(0);
      expect(
        (await conversationState(page, c)).conversation.resource_bindings,
      ).toHaveLength(0);
      await expect(
        page.getByRole('tab', { name: 'Late A Deck', exact: true }),
      ).toHaveCount(0);
      await openConversation(page, b);
      await expect(composer(page)).toHaveValue('Conversation B retained draft');
      await openConversation(page, c);
      await expect(composer(page)).toHaveValue('Conversation C stays in focus');
      await writeEvidence(testInfo, 'late-setup-original-owner', {
        a,
        b,
        c,
        finalFocus: c,
        bindingOwner: a,
        earlyTypedCWhileOpenPending: true,
        distinctBDraftAndCDraftPersisted: true,
      });
    } finally {
      releaseOpen();
      release();
    }
  },
);

test.describe('text in a design', () => {
  test.use({ hasTouch: true });

  test('a double-click or double-tap edits it, one click offers to ask about it', async ({
    page,
  }, testInfo) => {
    testInfo.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        signature:
          'Failed to load resource: the server responded with a status of 409 (Conflict)',
        count: 4,
        upTo: true,
        owner: 'Design panel reads',
        fixture:
          'A panel read for the version before a save answers 409 and the panel reads the new one',
      }),
    });
    await newConversation(page);
    await openAddResource(page);
    const setup = page.getByRole('dialog', {
      name: 'Add resource',
      exact: true,
    });
    await setup
      .getByRole('combobox', { name: 'Design type', exact: true })
      .selectOption('deck');
    await setup
      .getByRole('button', { name: 'Create Deck', exact: true })
      .click();
    await expect(setup).toBeHidden();
    const region = page.getByRole('region', {
      name: 'Design preview',
      exact: true,
    });
    const frame = region.locator('iframe[title*=" preview: "]');
    const text = frame.contentFrame().locator('[data-row-bot-text]').first();
    const prompt = region.getByRole('textbox', {
      name: 'Ask Row-Bot to change this',
    });
    await region.getByRole('radio', { name: 'Edit', exact: true }).click();
    await expect(frame).toHaveAttribute('sandbox', 'allow-scripts');

    // Real presses at the pace of a person's double-click, on text that isn't
    // selected: every save shows a new page, with nothing selected in it.
    const press = {
      mouse: async (x: number, y: number) => page.mouse.click(x, y),
      touch: async (x: number, y: number) => page.touchscreen.tap(x, y),
    };
    for (const [by, pause] of [
      ['mouse', 100],
      ['mouse', 250],
      ['mouse', 450],
      ['touch', 200],
    ] as const) {
      await settledCanvas(region, frame);
      const [x, y] = await pointOnCanvas(frame, text);
      await press[by](x, y);
      await page.waitForTimeout(pause);
      await press[by](x, y);
      await expect(text).toHaveAttribute('contenteditable', 'true');
      // Past the moment the prompt would have taken the keyboard.
      await page.waitForTimeout(700);
      await expect(prompt).toHaveCount(0);
      await page.keyboard.press('ControlOrMeta+a');
      const words = `By ${by} after ${pause}`;
      await page.keyboard.type(words);
      await expect(text).toHaveText(words);
      await page.keyboard.press('Enter');
      await expect(frame).toHaveAttribute('srcdoc', new RegExp(words));
    }

    // One click: the prompt is there, and typing goes to it straight away.
    await settledCanvas(region, frame);
    await page.mouse.click(...(await pointOnCanvas(frame, text)));
    await page.keyboard.type('Shorter', { delay: 60 });
    await expect(prompt).toHaveValue('Shorter');
    await expect(prompt).toBeFocused();
    await expect(text).toHaveText('By touch after 200');
    await screenshot(page, testInfo, 'design-ask-prompt');
    await page.emulateMedia({ colorScheme: 'dark' });
    await screenshot(page, testInfo, 'design-ask-prompt-dark');
    await page.mouse.dblclick(...(await pointOnCanvas(frame, text)));
    await expect(text).toHaveAttribute('contenteditable', 'true');
    await screenshot(page, testInfo, 'design-text-editing-dark');
    await page.emulateMedia({ colorScheme: 'light' });
    await screenshot(page, testInfo, 'design-text-editing');
  });
});
