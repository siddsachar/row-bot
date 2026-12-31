import type { Locator, Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { onPhone, PHONES } from './phone-helpers';
import { nothingNeedsYou } from './unified-helpers';

// What Buddy brings up on a phone: its strip, the greeting and a notice's tap
// lead to a list on Home that is there only while something waits, and a
// draft opens over it and settles its moment only then. The server's answers
// are made up, so nothing here reads a calendar, a mailbox or a model.
const iso = (minutes: number) =>
  new Date(Date.now() + minutes * 60_000).toISOString();

type Moment = Record<string, unknown> & { moment_id: string; state: string };

function moment(id: string, title: string, fields: object = {}): Moment {
  return {
    moment_id: id.repeat(16),
    kind: 'follow_up',
    title,
    body: '',
    urgency: 'normal',
    state: 'pending',
    surface: '',
    created_at: iso(-60),
    due_at: '',
    expires_at: '',
    shown_at: '',
    actions: [{ id: 'open_draft', label: 'Review draft' }],
    prepared_ref: id.repeat(16),
    evidence_count: 1,
    group: 'ready',
    starts_at: '',
    ...fields,
  };
}

/** Buddy has just brought it up. */
const shown = () => ({ state: 'shown', surface: 'buddy', shown_at: iso(0) });

const draft = (id: string, subject: string) => ({
  schema_version: 1,
  draft_id: id.repeat(16),
  moment_id: id.repeat(16),
  kind: 'reply',
  title: subject,
  body: 'Hi Priya, just checking on the Q3 numbers.',
  created_at: iso(-60),
  reply_to: 'priya@example.com',
  subject,
  thread: 'Q3 numbers',
  app: 'Gmail',
  updated_at: '',
  sent_at: '',
  send_blocked: '',
  send: null,
});

/** Proactive on, with these moments and drafts; answers what was reported. */
async function stage(
  page: Page,
  moments: Moment[],
  drafts: ReturnType<typeof draft>[] = [],
) {
  const reported: object[] = [];
  let open = moments;
  // Home says what needs the person before what waits here.
  await nothingNeedsYou(page);
  await page.route('**/api/v1/proactive/settings', async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    return route.fulfill({
      response,
      json: { ...(await response.json()), level: 'quiet', introduced: true },
    });
  });
  await page.route(/\/api\/v1\/proactive\/moments(\?.*)?$/, (route) =>
    route.fulfill({ json: { schema_version: 1, items: open } }),
  );
  await page.route(/\/api\/v1\/proactive\/moments\/\w+\/feedback$/, (route) => {
    const id = route.request().url().split('/').at(-2);
    const feedback = route.request().postDataJSON() as { action_id: string };
    reported.push({ id, ...feedback });
    const found = moments.find((item) => item.moment_id === id)!;
    // As the server does: opened in For you, a brief stays to be read.
    const settled = feedback.action_id !== 'open_for_you';
    if (settled) open = open.filter((item) => item !== found);
    return route.fulfill({
      json: {
        schema_version: 1,
        moment: { ...found, state: settled ? 'acted' : 'shown' },
        conversation_id: '',
        workflow_id: '',
        summary: '',
        evidence: [],
        why: [],
        history: [],
      },
    });
  });
  await page.route(/\/api\/v1\/proactive\/drafts(\?.*)?$/, (route) =>
    route.fulfill({ json: { schema_version: 1, items: drafts } }),
  );
  await page.route(/\/api\/v1\/proactive\/drafts\/\w+$/, (route) => {
    const id = route.request().url().split('/').at(-1);
    const found = drafts.find((item) => item.draft_id === id);
    return found
      ? route.fulfill({ json: found })
      : route.fulfill({
          status: 404,
          contentType: 'application/problem+json',
          body: JSON.stringify({
            type: 'urn:row-bot:error:not_found',
            title: 'Not found',
            status: 404,
            code: 'not_found',
            request_id: '00000000-0000-4000-8000-000000000404',
          }),
        });
  });
  return reported;
}

const list = (page: Page) => page.getByRole('region', { name: 'For you' });
const strip = (page: Page) => page.locator('.proactive-strip');

/** Its first line stands under the header and clear of the docked Ask box. */
async function onScreen(page: Page, target: Locator) {
  await expect(target).toBeInViewport({ ratio: 1 });
  const { y, height } = (await target.boundingBox())!;
  const dock = (await page.locator('.phone-home-dock').boundingBox())!;
  expect(y + height).toBeLessThanOrEqual(dock.y + 1);
}

async function largeText(page: Page) {
  await page.addStyleTag({
    content: ':root { font-size: calc(87.5% * 2) !important }',
  });
  await expect(page.locator('html')).toHaveAttribute('data-large-text', '');
}

test.describe('phone 375', () => {
  onPhone(PHONES[0]);

  // A read still under way when a test ends has nobody left to answer it.
  test.afterEach(({ page }) => page.unrouteAll({ behavior: 'ignoreErrors' }));

  test('one draft from Buddy’s strip opens, settles its moment and stays open when the list goes', async ({
    page,
  }, info) => {
    const reported = await stage(
      page,
      [moment('a', 'No reply from Priya Shah · Q3 numbers', shown())],
      [draft('a', 'Re: Q3 numbers')],
    );
    await page.goto('/app-v2/');
    await expect(list(page)).toContainText('No reply from Priya Shah');
    await expect(
      list(page).getByRole('button', { name: /^Drafts/ }),
    ).toBeVisible();
    // Only what waits: nothing of the computer's longer list.
    await expect(list(page)).not.toContainText('Ready when you are');
    await expect(list(page)).not.toContainText('That’s everything for today');
    await assertNoOverflow(page);
    await accessibility(page, info, 'phone-for-you-one');
    await screenshot(page, info, 'phone-for-you-one');

    await strip(page).getByRole('button', { name: 'Review draft' }).click();
    const sheet = page.getByRole('dialog', { name: 'Drafts' });
    await expect(sheet.getByLabel('Subject')).toHaveValue('Re: Q3 numbers');
    await expect
      .poll(() => reported)
      .toEqual([
        { id: 'a'.repeat(16), action: 'act', action_id: 'open_draft' },
      ]);
    // The list has left Home behind the sheet; what is typed in it stays.
    await sheet.getByLabel('Reply text').fill('Hi Priya, any news?');
    await expect(page.locator('#for-you')).toHaveCount(0);
    await expect(sheet.getByLabel('Reply text')).toHaveValue(
      'Hi Priya, any news?',
    );
    await screenshot(page, info, 'phone-for-you-draft');
  });

  test('a draft that can’t open says why and its moment stays', async ({
    page,
  }, info) => {
    info.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        owner: 'phone-for-you',
        fixture: 'a draft that is gone',
        signature:
          'Failed to load resource: the server responded with a status of 404 (Not Found)',
        count: 4,
        upTo: true,
      }),
    });
    const reported = await stage(page, [
      moment('a', 'No reply from Priya Shah · Q3 numbers', shown()),
    ]);
    await page.goto('/app-v2/');
    await strip(page).getByRole('button', { name: 'Review draft' }).click();
    const sheet = page.getByRole('dialog', { name: 'Drafts' });
    await expect(sheet.getByRole('alert')).toHaveText(
      'That is no longer available.',
    );
    await sheet.getByRole('button', { name: 'Close' }).click();
    await expect(sheet).toHaveCount(0);
    await expect(list(page)).toContainText('No reply from Priya Shah');
    expect(reported).toEqual([]);
  });

  test('Open For you, the greeting and a notice bring several moments into view', async ({
    page,
  }, info) => {
    const reported = await stage(
      page,
      [
        moment('a', 'No reply from Priya Shah · Q3 numbers', shown()),
        moment('b', 'Design review with Priya and Tom', {
          ...shown(),
          kind: 'meeting_prep',
          group: 'later_today',
          prepared_ref: '',
          actions: [{ id: 'open_source', label: 'Open event' }],
        }),
      ],
      [draft('a', 'Re: Q3 numbers')],
    );
    await page.goto('/app-v2/');
    const heading = list(page).getByRole('heading', { name: 'For you' });
    const away = () =>
      page.evaluate(() => {
        for (const node of document.querySelectorAll('*'))
          node.scrollTop = node.scrollHeight;
      });

    await expect(strip(page)).toContainText('2 things for you');
    await away();
    await strip(page).getByRole('button', { name: 'Open For you' }).click();
    await onScreen(page, heading);
    await expect(heading).toBeFocused();
    await expect(list(page).getByRole('listitem')).toHaveCount(2);
    await expect(list(page)).not.toContainText('Later today');

    await page.getByRole('link', { name: '2 things for you' }).click();
    await onScreen(page, heading);

    // As a notice's tap opens it, and twice the size.
    await page.goto('/app-v2/?tab=overview#for-you');
    await onScreen(page, heading);
    await largeText(page);
    await away();
    await page.evaluate(() => {
      location.hash = '#for-you';
    });
    await onScreen(page, heading);
    await assertNoOverflow(page);
    await accessibility(page, info, 'phone-for-you-large');
    await screenshot(page, info, 'phone-for-you-large');
    expect(reported).toEqual([]);
  });

  test('a morning brief opened in For you stays to be read', async ({
    page,
  }) => {
    const reported = await stage(page, [
      moment('c', 'Your morning brief is ready', {
        ...shown(),
        kind: 'brief',
        body: '- 10:00 Design review\n- Priya hasn’t replied',
        prepared_ref: '',
        actions: [{ id: 'open_for_you', label: 'Open For you' }],
      }),
    ]);
    await page.goto('/app-v2/');
    await strip(page).getByRole('button', { name: 'Open For you' }).click();
    await expect.poll(() => reported.length).toBe(1);
    await expect(list(page)).toContainText('10:00 Design review');
    await onScreen(
      page,
      list(page).getByRole('heading', { name: 'For you', exact: true }),
    );
  });

  test('with nothing waiting Home has no For you, and a late tap says so', async ({
    page,
  }) => {
    await stage(page, [], [draft('a', 'Re: Q3 numbers')]);
    await page.goto('/app-v2/');
    await expect(
      page.getByRole('heading', { level: 2, name: /^Good / }),
    ).toBeVisible();
    await expect(page.getByRole('region', { name: 'Recent' })).toBeVisible();
    await expect(page.locator('#for-you')).toHaveCount(0);
    await expect(page.getByText('Nothing is waiting for you now.')).toHaveCount(
      0,
    );

    await page.goto('/app-v2/?tab=overview#for-you');
    await expect(
      page.getByText('Nothing is waiting for you now.').first(),
    ).toBeVisible();
    // The drafts' own address still opens them.
    await page.goto('/app-v2/?tab=overview&draft=all');
    await expect(
      page
        .getByRole('dialog', { name: 'Drafts' })
        .getByRole('button', { name: /Re: Q3 numbers/ }),
    ).toBeVisible();
  });
});
