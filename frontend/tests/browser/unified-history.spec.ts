import { createHash } from 'node:crypto';
import {
  assertNoOverflow,
  expect,
  screenshot,
  test,
  writeEvidence,
} from './evidence';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  openCommands,
  openConversation,
  seedLargeLibrary,
} from './unified-helpers';

test('full-history search jumps to an exact stable row outside the loaded ten-thousand-message window', async ({
  page,
}, testInfo) => {
  test.setTimeout(180_000);
  // Follow the system colour scheme so the theme can change in place below.
  await page.emulateMedia({ colorScheme: 'light' });
  await page.addInitScript(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({ version: 1, appearance: 'system' }),
    );
  });
  await openConversation(page);
  const fixture = await seedLargeLibrary(page);
  expect(fixture.conversation_count).toBeGreaterThan(1000);
  expect(fixture.message_count).toBeGreaterThan(10000);
  await openConversation(page, fixture.conversation_id);
  await composer(page).fill('Keep the large-history draft');
  const transcript = page.getByRole('log', { name: 'Conversation' });
  const early = transcript.locator(`[data-message-id="${fixture.message_id}"]`);
  await expect(early).toHaveCount(0);
  expect(
    await transcript.locator('[data-message-id]').count(),
  ).toBeLessThanOrEqual(100);
  const rowIds = () =>
    transcript
      .locator('[data-message-id]')
      .evaluateAll((rows) =>
        rows.map((row) => row.getAttribute('data-message-id')),
      );
  // History loads by scrolling up: earlier rows are prepended above the live
  // window (the button at the top also loads automatically when reached).
  const earlier = transcript.getByRole('button', {
    name: 'Earlier messages',
    exact: true,
  });
  await expect(earlier).toBeVisible();
  // A chat draws its newest rows first and the ones above them within half a
  // second: the live window is whole once two reads that far apart agree.
  let latestIds: (string | null)[] = [];
  await expect
    .poll(
      async () => {
        const drawn = await rowIds();
        const whole = drawn.length > 0 && drawn.join() === latestIds.join();
        latestIds = drawn;
        return whole;
      },
      { intervals: [600] },
    )
    .toBe(true);
  await earlier.click();
  await expect.poll(rowIds).not.toEqual(latestIds);
  const earlierIds = await rowIds();
  expect(earlierIds.length).toBeGreaterThan(latestIds.length);
  expect(earlierIds.slice(-latestIds.length)).toEqual(latestIds);
  await expect(early).toHaveCount(0);
  // The floating pill returns to the live end and trims the loaded rows, on
  // the newest at once: a scroll before the next frame (as when the browser
  // keeps the first row left in place) finds the reader there, not at the top
  // of the live window, whose button would load the earlier rows again.
  let readsAfter = 0;
  const countRead = (request: { url(): string }) => {
    if (/\/conversations\/[^/]+\/history\b/.test(request.url()))
      readsAfter += 1;
  };
  page.on('request', countRead);
  const loadingAgain = await page
    .getByRole('button', { name: 'Latest messages', exact: true })
    .evaluate(async (pill: HTMLElement) => {
      pill.click();
      await Promise.resolve();
      document
        .querySelector('[role="log"][aria-label="Conversation"]')!
        .dispatchEvent(new Event('scroll'));
      // Two frames: the top button has said whether it was reached.
      await new Promise((done) =>
        requestAnimationFrame(() => requestAnimationFrame(done)),
      );
      return [...document.querySelectorAll('button')].some(
        (button) => button.textContent === 'Loading earlier messages…',
      );
    });
  page.off('request', countRead);
  expect(loadingAgain).toBe(false);
  expect(readsAfter).toBe(0);
  expect(await rowIds()).toEqual(latestIds);
  expect(
    await transcript.evaluate(
      (log) => log.scrollHeight - log.clientHeight - log.scrollTop,
    ),
  ).toBeLessThanOrEqual(24);
  await page.getByRole('button', { name: 'Find', exact: true }).click();
  const dialog = page.getByRole('dialog', {
    name: 'Find in conversation',
    exact: true,
  });
  await dialog
    .getByRole('textbox', { name: 'Find in history', exact: true })
    .fill(fixture.query);
  await dialog.getByRole('button', { name: 'Search', exact: true }).click();
  const hit = dialog
    .getByRole('button')
    .filter({ hasText: 'History row 00007 archival needle' });
  await expect(hit).toBeVisible();
  await hit.click();
  await expect(dialog).toHaveCount(0);
  await expect(early).toBeVisible();
  await expect(early).toBeInViewport();
  await expect(early).toBeFocused();
  expect(
    await transcript.locator('[data-message-id]').count(),
  ).toBeLessThanOrEqual(100);
  await expect(composer(page)).toHaveValue('Keep the large-history draft');
  await assertNoOverflow(page);
  const selectedEarly = await early
    .locator('.message-text')
    .evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const selection = getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      const text = selection.toString();
      selection.removeAllRanges();
      return text;
    });
  expect(selectedEarly).toBe('History row 00007 archival needle');
  const anchorBefore = await early.evaluate(
    (element) => element.getBoundingClientRect().top,
  );
  // Appearance is a Settings page now; a system theme switch changes the
  // theme in place, which is what the anchor must survive.
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await expect(early).toBeInViewport();
  expect(
    Math.abs(
      (await early.evaluate((element) => element.getBoundingClientRect().top)) -
        anchorBefore,
    ),
  ).toBeLessThanOrEqual(1);
  await expect(composer(page)).toHaveValue('Keep the large-history draft');
  await screenshot(page, testInfo, 'exact-history-search-jump');
  await page
    .getByRole('button', { name: 'Latest messages', exact: true })
    .click();
  await expect(early).toHaveCount(0);
  await writeEvidence(testInfo, 'large-history-jump', {
    ...fixture,
    loadedRows: await transcript.locator('[data-message-id]').count(),
    exactStableIdentity: 'resolved',
    unsentDraft: 'retained',
    latestIds,
    earlierIds,
    selectedEarly,
    olderAnchorThroughTheme: 'retained within one CSS pixel',
  });
  await openConversation(page, fixture.oversized_conversation_id);
  const oversized = page
    .getByRole('log', { name: 'Conversation' })
    .locator(`[data-message-id="${fixture.oversized_message_id}"]`);
  await expect(oversized).toBeVisible();
  const selectedPages: string[] = [];
  const renderedSelections: {
    page: number;
    sha256: string;
    terminalRendererNewlineOmitted: boolean;
    terminalWindowsCRLF: boolean;
  }[] = [];
  let load = oversized.getByRole('button', {
    name: 'Load message content',
    exact: true,
  });
  for (let index = 0; index < 10; index++) {
    const response = page.waitForResponse((value) =>
      new URL(value.url()).pathname.includes(
        `/text/${fixture.oversized_message_id}`,
      ),
    );
    await load.click();
    const observed = await response;
    expect(observed.ok()).toBe(true);
    const portion = await observed.json();
    expect(portion.media_type).toBe('text/plain');
    const expected = Buffer.from(portion.data, 'base64').toString('utf8');
    const text = oversized.locator('.message-text');
    await expect.poll(() => text.textContent()).toBe(expected);
    const selected = await text.evaluate((element) => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const selection = getSelection()!;
      selection.removeAllRanges();
      selection.addRange(range);
      const result = {
        rangeText: selection.getRangeAt(0).toString(),
        renderedText: selection.toString(),
      };
      selection.removeAllRanges();
      return result;
    });
    expect(selected.rangeText).toBe(expected);
    const terminalRendererNewlineOmitted =
      !portion.has_more &&
      expected.endsWith('\n') &&
      selected.renderedText === expected.slice(0, -1);
    const terminalWindowsCRLF =
      process.platform === 'win32' &&
      testInfo.project.use.browserName === 'firefox' &&
      !portion.has_more &&
      expected.endsWith('\n') &&
      !expected.endsWith('\r\n') &&
      selected.renderedText === `${expected.slice(0, -1)}\r\n`;
    expect(
      selected.renderedText === expected ||
        terminalRendererNewlineOmitted ||
        terminalWindowsCRLF,
    ).toBe(true);
    selectedPages.push(selected.rangeText);
    renderedSelections.push({
      page: index + 1,
      sha256: createHash('sha256').update(selected.renderedText).digest('hex'),
      terminalRendererNewlineOmitted,
      terminalWindowsCRLF,
    });
    if (!portion.has_more) break;
    load = oversized.getByRole('button', {
      name: 'Load next content page',
      exact: true,
    });
  }
  expect(selectedPages.length).toBeGreaterThanOrEqual(3);
  await expect(
    oversized.getByRole('button', {
      name: 'Load next content page',
      exact: true,
    }),
  ).toHaveCount(0);
  const selectedComplete = selectedPages.join('');
  expect([...selectedComplete].length).toBe(
    fixture.oversized_public_characters,
  );
  expect(createHash('sha256').update(selectedComplete).digest('hex')).toBe(
    fixture.oversized_public_sha256,
  );
  expect(selectedComplete).toContain('FIRST synthetic public text');
  expect(selectedComplete).toContain('MIDDLE marker');
  expect(selectedComplete).toContain('END synthetic public text');
  await writeEvidence(testInfo, 'complete-paged-selection', {
    pages: selectedPages.length,
    renderedSelections,
    characters: [...selectedComplete].length,
    sha256: createHash('sha256').update(selectedComplete).digest('hex'),
    scope:
      'Actual public text route and exact selected DOM Range across every Unicode-safe page; separate rendered Selection digests record only terminal renderer-newline omission or the observed Windows Firefox terminal LF-to-CRLF expansion, with no other whitespace normalization. No OS clipboard access, native clipboard claim or one-click whole-message export claim.',
  });
});

test('history continuation reaches a hit after many bounded scan pages', async ({
  page,
}, testInfo) => {
  test.setTimeout(180_000);
  await openConversation(page);
  const fixture = await seedLargeLibrary(page);
  await openConversation(page, fixture.conversation_id);
  await page.getByRole('button', { name: 'Find', exact: true }).click();
  const dialog = page.getByRole('dialog', {
    name: 'Find in conversation',
    exact: true,
  });
  await dialog
    .getByRole('textbox', { name: 'Find in history', exact: true })
    .fill('History row 09999 archival needle');
  const pages: { scanned: number; hits: number; hasMore: boolean }[] = [];
  let button = dialog.getByRole('button', { name: 'Search', exact: true });
  for (let index = 0; index < 24; index++) {
    const response = page.waitForResponse(
      (value) => new URL(value.url()).pathname === '/api/v1/search',
    );
    await button.click();
    const observed = await response;
    expect(observed.ok()).toBe(true);
    const data = await observed.json();
    expect(data.scanned_messages).toBeLessThanOrEqual(500);
    pages.push({
      scanned: data.scanned_messages,
      hits: data.items.length,
      hasMore: data.has_more,
    });
    if (data.items.length) break;
    expect(data.has_more).toBe(true);
    button = dialog.getByRole('button', {
      name: 'Continue search',
      exact: true,
    });
  }
  expect(pages.length).toBeGreaterThan(10);
  expect(pages.at(-1)?.hits).toBe(1);
  await dialog
    .getByRole('button')
    .filter({ hasText: 'History row 09999 archival needle' })
    .click();
  await expect(
    page
      .getByRole('log', { name: 'Conversation' })
      .getByText('History row 09999 archival needle', { exact: true }),
  ).toBeVisible();
  await writeEvidence(testInfo, 'history-search-continuation', pages);
});

test('Search finds an older chat by its title, beyond the newest loaded page, and opens it', async ({
  page,
}, info) => {
  test.setTimeout(180_000);
  await page.addInitScript(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({ version: 1, appearance: 'system' }),
    );
  });
  await openConversation(page);
  const fixture = await seedLargeLibrary(page);
  expect(fixture.conversation_count).toBeGreaterThan(1000);
  // The oldest chats of the thousand: far past the 50 the sidebar loads.
  const title = 'Library conversation 0003';
  for (const size of [
    { width: 1440, height: 900, name: '', group: 'Conversations' },
    { width: 390, height: 844, name: '-phone', group: 'Chats' },
  ]) {
    await page.setViewportSize(size);
    await openConversation(page, fixture.conversation_id);
    const { dialog, field } = await openCommands(page);
    await field.fill(title);
    const chat = dialog
      .getByRole('group', { name: size.group, exact: true })
      .getByRole('option', { name: title });
    await expect(chat).toBeVisible();
    // Listed once: its title isn't found again among the messages.
    await expect(dialog.getByRole('option', { name: title })).toHaveCount(1);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await expect(page.locator('html')).toHaveAttribute(
        'data-theme',
        appearance,
      );
      await assertNoOverflow(page);
      await screenshot(
        page,
        info,
        `search-older-chat${size.name}-${appearance}`,
      );
    }
    await page.emulateMedia({ colorScheme: 'light' });
    await chat.click();
    await expect(dialog).toHaveCount(0);
    await expect(page).not.toHaveURL(
      new RegExp(`/conversations/${fixture.conversation_id}$`),
    );
    await expect(page.getByRole('heading', { name: title })).toBeVisible();
  }
});

for (const way of ['side list', 'Back'] as const)
  test(`a chat left for Home comes back where it was read, by ${way === 'Back' ? 'the browser’s Back' : 'the side list'}`, async ({
    page,
  }, testInfo) => {
    test.skip(
      testInfo.project.name.includes('phone'),
      'Home and the side list are beside the chat on a wider window',
    );
    const title = `Read up ${way === 'Back' ? 'back' : 'list'} ${testInfo.project.name} ${testInfo.retry}`;
    const made = await page.request.post(
      `/__p3_fixture/named-conversation/${encodeURIComponent(title)}?messages=120`,
      { headers: fixtureHeaders() },
    );
    expect(made.ok()).toBe(true);
    const { conversation_id: id } = await made.json();
    await openConversation(page, id);
    const transcript = page.getByRole('log', {
      name: 'Conversation',
      exact: true,
    });
    await expect(transcript.getByText(/^Message 119\./)).toBeVisible();
    // Read up the chat, then note the message at the top and where it sits.
    await transcript.evaluate((log) => {
      log.scrollTop = Math.round(log.scrollHeight * 0.3);
      log.dispatchEvent(new Event('scroll'));
    });
    const place = () =>
      transcript.evaluate((log) => {
        const top = log.getBoundingClientRect().top;
        const row = [
          ...log.querySelectorAll<HTMLElement>('[data-message-id]'),
        ].find((each) => each.getBoundingClientRect().bottom > top + 40)!;
        return {
          message: row.dataset.messageId,
          top: Math.round(row.getBoundingClientRect().top - top),
        };
      });
    const latest = page.getByRole('button', {
      name: 'Latest messages',
      exact: true,
    });
    await expect(latest).toBeVisible();
    const left = await place();

    await page
      .getByRole('navigation')
      .getByRole('link', { name: 'Home', exact: true })
      .click();
    await expect(
      page.getByRole('heading', { name: 'Home', exact: true }),
    ).toBeVisible();
    if (way === 'Back') await page.goBack();
    else
      await page
        .getByRole('navigation')
        .getByText(title, { exact: true })
        .first()
        .click();
    await expect(page).toHaveURL(new RegExp(`/conversations/${id}$`));
    await expect(transcript.getByText(/^Message 119\./)).toBeAttached();
    await expect.poll(place).toEqual(left);
    // Nothing arrived while away: nothing is counted as new.
    await expect(latest).toBeVisible();
    await expect(latest).not.toHaveAttribute('aria-description', /new/);
  });
