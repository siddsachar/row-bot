import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { fixtureHeaders } from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

/*
 * PAY4 · Payments (preview): Settings › Payments from off to on, the
 * allowance sheet, Pause and its banner, the latest payments, Link marked as
 * test mode, and the payment cards in a chat (the warned one after a payment
 * Row-Bot can't tell went through). The preview is on only for this spec
 * (/__pay4_fixture/preview); the cards are the ones flow.ask_person builds.
 * No money, no shop and no Link account: Link is the fake link-cli.
 */

const DESKTOP = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };

async function preview(
  page: Page,
  state: {
    on: boolean;
    history?: boolean;
    activity?: boolean;
    link?: 'signed_out' | 'signed_in';
  },
) {
  const response = await page.request.post('/__pay4_fixture/preview', {
    headers: fixtureHeaders(),
    data: state,
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test.afterEach(async ({ page }) => {
  await preview(page, { on: false });
});

/** Light and dark at the current size, then an accessibility scan. */
async function shoot(page: Page, info: TestInfo, name: string) {
  const suffix = (page.viewportSize()?.width ?? 1440) < 700 ? '-phone' : '';
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}${suffix}-${appearance}`);
  }
  await accessibility(page, info, `${name}${suffix}`);
  await page.emulateMedia({ colorScheme: 'light' });
}

async function openPayments(page: Page) {
  await page.goto('/app-v2/settings/payments');
  await expect(page.getByRole('switch', { name: 'Payments' })).toBeVisible();
}

for (const [size, viewport] of [
  ['desktop', DESKTOP],
  ['phone', PHONE],
] as const) {
  test(`Settings › Payments from off to on, Pause and an allowance (${size})`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    await preview(page, { on: true });
    await openPayments(page);

    // Off with no limit; Link isn't on this computer yet, and says it is test mode.
    const payments = page.getByRole('switch', { name: 'Payments' });
    await expect(payments).not.toBeChecked();
    await expect(
      page.getByText('Off · Turning it on asks for a monthly limit'),
    ).toBeVisible();
    await expect(
      page.getByText('npm install -g @stripe/link-cli'),
    ).toBeVisible();
    await expect(
      page.getByRole('button', { name: 'Copy command' }),
    ).toBeVisible();
    await expect(
      page.getByRole('textbox', { name: 'A site Row-Bot never pays' }),
    ).toHaveAttribute('placeholder', 'e.g. casino.example');
    const pill = page.getByText(/test mode/i).first();
    await expect(pill).toBeVisible();
    // The test-mode pill and the command chip stay inside Link's card, a phone's too.
    const card = await page
      .locator('.settings-group-surface', { has: pill })
      .boundingBox();
    for (const inside of [
      pill,
      page.getByRole('button', { name: 'Copy command' }),
    ]) {
      const box = await inside.boundingBox();
      expect(box!.x + box!.width).toBeLessThanOrEqual(
        card!.x + card!.width - 8,
      );
    }
    await shoot(page, info, 'payments-off');

    // Turning on asks for the limit, then turns on in one save.
    await payments.click();
    const turnOn = page.getByRole('dialog', { name: 'Turn on Payments' });
    const limit = turnOn.getByRole('textbox', { name: 'Monthly limit' });
    // Empty, with Turn on waiting for an amount: no figure is suggested.
    await expect(limit).toHaveValue('');
    await expect(
      turnOn.getByRole('button', { name: 'Turn on' }),
    ).toBeDisabled();
    await shoot(page, info, 'payments-turn-on-sheet');
    await limit.fill('200');
    await turnOn.getByRole('button', { name: 'Turn on' }).click();
    await expect(turnOn).toHaveCount(0);
    await expect(payments).toBeChecked();
    await expect(
      page.getByText(/On · £0.00 of £200.00 this month/),
    ).toBeVisible();
    await shoot(page, info, 'payments-on');

    await page.getByRole('button', { name: 'Add an allowance' }).click();
    const sheet = page.getByRole('dialog', {
      name: 'Let Row-Bot pay a shop without asking',
    });
    await sheet.getByRole('textbox', { name: 'Shop' }).fill('tesco.com');
    await sheet
      .getByRole('textbox', { name: 'Up to a payment (GBP)' })
      .fill('90');
    await sheet
      .getByRole('textbox', { name: 'At most a month (GBP)' })
      .fill('360');
    await shoot(page, info, 'payments-allowance-sheet');
    await sheet.getByRole('button', { name: 'Save allowance' }).click();
    await expect(sheet).toBeHidden();
    await expect(
      page.getByText('Up to £90.00 a payment, £360.00 a month'),
    ).toBeVisible();

    await page.getByRole('button', { name: 'Pause', exact: true }).click();
    const banner = page.getByText(
      'Payments are paused. Nothing pays until you resume.',
    );
    await expect(banner).toBeVisible();
    await shoot(page, info, 'payments-paused');
    await page.getByRole('button', { name: 'Resume payments' }).click();
    await expect(banner).toBeHidden();
  });

  test(`the latest payments say why each ended; Link signs in on its own page (${size})`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    // Link's sign-in page opens in a new tab the person's click asks for:
    // noted here, never fetched. (Under phone emulation Playwright hears the
    // new tab's first request, an outside address, which no test may ask for.)
    await page.addInitScript(() => {
      const follow = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function (this: HTMLAnchorElement) {
        if (this.target === '_blank' && this.origin !== location.origin) {
          const seen = window as unknown as { opened?: string[] };
          seen.opened = [...(seen.opened ?? []), this.href];
          return;
        }
        follow.call(this);
      };
    });
    await preview(page, { on: true, history: true, link: 'signed_out' });
    await openPayments(page);

    const recent = page.getByRole('list', { name: 'Latest payments' });
    await expect(recent.getByText('Order A-1042')).toBeVisible();
    await expect(
      recent.getByText("You didn't approve it in Link in time."),
    ).toBeVisible();
    await expect(recent.getByText('Payments were paused.')).toBeVisible();
    await expect(recent.getByText('Not sure it went through')).toBeVisible();
    // It may have gone through, so it counts, and the page says so.
    await expect(
      page.getByText(
        'Spent this month: £96.35, including £24.50 not confirmed',
      ),
    ).toBeVisible();
    await page
      .getByText('Spent this month: £96.35, including £24.50 not confirmed')
      .scrollIntoViewIfNeeded();
    await shoot(page, info, 'payments-spent-unconfirmed');
    await recent.scrollIntoViewIfNeeded();
    await shoot(page, info, 'payments-history');

    await page.getByRole('button', { name: 'Sign in to Link' }).click();
    await expect(page.getByText('brave-otter-42')).toBeVisible();
    // The person's click opened Link's own page, and nothing else.
    expect(
      await page.evaluate(
        () => (window as unknown as { opened?: string[] }).opened ?? [],
      ),
    ).toEqual(['https://link.example/device']);
    await page.getByText('brave-otter-42').scrollIntoViewIfNeeded();
    await shoot(page, info, 'payments-link-sign-in');
  });

  test(`a payment card in a chat, and the warned one (${size})`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    await preview(page, { on: true });
    for (const [prompt, name] of [
      ['pay4 card fixture', 'payment-card'],
      ['pay4 warned fixture', 'payment-card-warned'],
    ] as const) {
      await newConversation(page);
      await composer(page).fill(prompt);
      await page.getByRole('button', { name: 'Send', exact: true }).click();
      const card = page.getByRole('complementary', {
        name: 'Approval required: Pay £35.99 to anker.com?',
      });
      await expect(card).toContainText('Only you can approve payments.');
      await expect(card).toContainText('Nano 65W charger');
      const warned = name === 'payment-card-warned';
      await expect(
        card.getByRole('button', {
          name: warned ? 'I’ve checked, pay again' : 'Pay £35.99',
        }),
      ).toBeVisible();
      if (warned)
        await expect(card).toContainText('check before you pay again');
      await card.scrollIntoViewIfNeeded();
      await shoot(page, info, name);
      // The real card stays reachable from where every approval waits (the
      // attention bar; Home's Needs you on a phone): a look-alike drawn in
      // the chat is never the only thing on screen.
      if (size === 'desktop') {
        // Its words count what earlier specs left waiting too.
        const waiting = page.getByRole('button', {
          name: /(waiting|needs? you)\. Review$/,
        });
        await waiting.click();
        const list = page.getByRole('list', {
          name: 'Waiting for your approval',
        });
        // Listed by the card's own question, not its lines run on (PAY2).
        await expect(
          list.getByText('Pay £35.99 to anker.com?', { exact: true }),
        ).toBeVisible();
        await expect(list).not.toContainText('Total:');
        if (!warned) await shoot(page, info, 'payment-card-waiting');
        await page.keyboard.press('Escape');
        await expect(list).toBeHidden();
      } else {
        const chat = page.url();
        await page.goto('/app-v2/');
        // The question is the heading, said once; the card's lines aren't run on under it (PAY2).
        const needs = page.getByRole('list', { name: 'Needs you' });
        await expect(
          needs.getByText('Pay £35.99 to anker.com?', { exact: true }),
        ).toHaveCount(1);
        await expect(needs).not.toContainText('Total:');
        if (!warned) await shoot(page, info, 'payment-card-waiting');
        await page.goto(chat);
        await expect(card).toBeVisible();
      }
      await card
        .getByRole('button', {
          name: warned ? 'I’ve checked, pay again' : 'Pay £35.99',
        })
        .click();
      await expect(
        page.getByText('Paid £35.99 to anker.com (order 1042).'),
      ).toBeVisible();
    }
  });

  test(`Settings › Activity's Payments chip shows who paid each (${size})`, async ({
    page,
  }, info) => {
    await page.setViewportSize(viewport);
    const region = page.getByRole('region', {
      name: 'Every action',
      exact: true,
    });
    const shows = region.getByRole('radiogroup', { name: 'Show' });
    /** Every chip on one row, each on one line. */
    async function oneRow() {
      const boxes = await shows
        .getByRole('radio')
        .evaluateAll((radios) =>
          radios.map((radio) => radio.getBoundingClientRect()),
        );
      expect(new Set(boxes.map((box) => Math.round(box.top))).size).toBe(1);
      expect(new Set(boxes.map((box) => Math.round(box.height))).size).toBe(1);
    }

    // Without the Payments preview the filters are as they always were.
    await page.goto('/app-v2/settings/activity');
    await expect(region).toBeVisible({ timeout: 15_000 });
    await expect(shows.getByRole('radio')).toHaveText([
      'Needed approval',
      'All',
      'You said no',
      'Blocked',
    ]);
    await oneRow();
    await shoot(page, info, 'activity-filters-preview-off');

    await preview(page, { on: true, activity: true });
    await page.goto('/app-v2/settings/activity');
    await expect(region).toBeVisible({ timeout: 15_000 });
    await oneRow();
    // A phone's chips scroll sideways: the edge that hides one fades, and a
    // desktop's row, with room for all, fades nowhere.
    if (size === 'phone') await expect(shows).toHaveClass(/alog-clip-end/);
    else await expect(shows).not.toHaveClass(/alog-clip/);
    await region.getByRole('radio', { name: 'Payments' }).click();
    if (size === 'phone') {
      await expect(shows).toHaveClass(/alog-clip-start/);
      await expect(shows).not.toHaveClass(/alog-clip-end/);
    }
    await expect(region.getByText('£35.99 to anker.com')).toBeVisible();
    for (const outcome of ['You approved', 'Paid by your allowance', 'Blocked'])
      await expect(
        region.locator('.alog-outcome', { hasText: outcome }).first(),
      ).toBeVisible();
    await expect(region.getByText('£4.50 to coffee.example')).toBeVisible();
    await expect(region.getByText('£250.00 to tvs.example')).toBeVisible();
    // Only payments: the read that needed no approval isn't under Payments.
    await expect(region.getByText(/read_file|Read a file/i)).toHaveCount(0);
    await shoot(page, info, 'activity-payments');
  });
}
