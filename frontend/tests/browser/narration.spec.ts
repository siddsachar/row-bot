import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { composer, dismissNotices, newConversation } from './unified-helpers';

/*
 * 5.6 · voice files and videos in the person's ElevenLabs voice. The real tool,
 * card, panel and counts run; a stand-in in the fixture answers for ElevenLabs,
 * so no account, key or credits are used.
 */

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1280, height: 900 };

async function narration(page: Page, answer: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const response = await page.request.post(`/__narration_fixture/${answer}`, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()) as { asked: number };
}

/** The same thing on a computer and a phone, light and dark. */
async function views(page: Page, info: TestInfo, name: string, focus: Locator) {
  await expect(page.getByText('Buddy is loading…')).toHaveCount(0);
  for (const [size, viewport] of [
    ['phone', PHONE],
    ['desktop', DESKTOP],
  ] as const) {
    await page.setViewportSize(viewport);
    await dismissNotices(page);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await expect(page.locator('html')).toHaveAttribute(
        'data-theme',
        appearance,
      );
      await expect(() =>
        focus.scrollIntoViewIfNeeded({ timeout: 2_000 }),
      ).toPass();
      await assertNoOverflow(page);
      await screenshot(page, info, `${name}-${size}-${appearance}`);
    }
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize(DESKTOP);
  await narration(page, 'ok');
});
test.afterEach(async ({ page }) => {
  await narration(page, 'off');
});

test('a voice file asks before its words go to ElevenLabs, and a no sends nothing', async ({
  page,
}, info) => {
  await newConversation(page);
  const send = async () => {
    await composer(page).fill('narration voice file fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
  };
  await send();
  const log = page.getByRole('log', { name: 'Conversation' });
  const question = log.getByText(
    'Send 98 characters to ElevenLabs for a voice file?',
  );
  await expect(question).toBeVisible();
  await expect(log).toContainText('use your ElevenLabs credits');
  await expect(log).toContainText('its own voice on this computer instead');
  await views(page, info, 'narration-card', question);
  await log.getByRole('button', { name: 'Deny' }).click();
  // The reply names the way on: the model isn't asked to go round a no.
  const wayOn = log.getByText('say “use your own voice”', { exact: false });
  await expect(wayOn).toBeVisible();
  await views(page, info, 'narration-no', wayOn);
  expect((await narration(page, 'ok')).asked).toBe(0);

  await send();
  await log.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(log).toContainText('Your voice file is ready');
  expect((await narration(page, 'ok')).asked).toBe(1);
});

test('the Video panel asks before a film’s words go to ElevenLabs, and says why it stopped', async ({
  page,
}, info) => {
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  await panel
    .getByLabel('Scene 2 line')
    .fill('Then pick the plan that fits your team.');
  await panel.getByRole('button', { name: 'Save and make' }).click();
  const question = page.getByRole('dialog', {
    name: 'Send the words to ElevenLabs?',
  });
  await expect(question).toContainText(
    'Sarah, from ElevenLabs, will say 2 scenes.',
  );
  await views(page, info, 'narration-panel-ask', question);
  // Closing it sends nothing: the change is kept, to make when they like.
  await question.getByRole('button', { name: 'Close dialog' }).click();
  const make = panel.getByRole('button', { name: 'Make video' });
  await expect(make).toBeVisible();
  expect((await narration(page, 'ok')).asked).toBe(0);
  await views(page, info, 'narration-panel-kept', make);

  const again = panel.getByRole('button', { name: 'Try again' });
  let first = true;
  for (const [answer, words] of [
    ['402:insufficient_credits', "doesn't have enough credits left"],
    ['401:invalid_api_key', 'refused the key saved'],
    ['404:voice_not_found', 'no longer has the voice Sarah'],
    ['403:subscription_required', "plan doesn't include the voice Sarah"],
    ['429:rate_limit_exceeded', 'Try again in a minute'],
    ['offline', "couldn't be reached, so nothing was sent"],
    ['cut', 'stopped before the end'],
    ['no-key', "its key isn't saved there"],
  ] as const) {
    await narration(page, answer);
    if (first) {
      await make.click();
      await question.getByRole('button', { name: 'Send and make' }).click();
    } else await again.click();
    first = false;
    const why = panel.getByRole('alert').filter({ hasText: words });
    await expect(why).toBeVisible();
    // Their earlier yes covers another try, so nothing asks again.
    await expect(again).toBeEnabled();
    await expect(question).toHaveCount(0);
    await expect(
      panel.getByRole('button', { name: 'Use Row-Bot’s voice' }),
    ).toBeVisible();
    await views(
      page,
      info,
      `narration-failed-${answer.replace(/^\d+:/, '')}`,
      why,
    );
  }
});

test('Stop in the Video panel ends a film whose lines are being said, and only the rest is asked about', async ({
  page,
}, info) => {
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  await panel.getByLabel('Scene 2 line').fill('Then pick your plan.');
  await panel.getByRole('button', { name: 'Save and make' }).click();
  await narration(page, 'hold');
  const question = page.getByRole('dialog', {
    name: 'Send the words to ElevenLabs?',
  });
  await expect(question).toContainText('will say 2 scenes');
  await question.getByRole('button', { name: 'Send and make' }).click();
  const stop = panel.getByRole('button', { name: 'Stop', exact: true });
  await expect(stop).toBeVisible();
  await expect.poll(async () => (await narration(page, 'hold')).asked).toBe(1);
  await views(page, info, 'narration-voicing', stop);

  await stop.click();
  await expect(panel.getByRole('button', { name: 'Stopping…' })).toBeVisible();
  // The line being said ends and is kept; the other never goes.
  await narration(page, 'ok');
  const make = panel.getByRole('button', { name: 'Make video' });
  await make.click();
  await expect(question).toContainText('will say one scene.');
  await question.getByRole('button', { name: 'Close dialog' }).click();
  expect((await narration(page, 'ok')).asked).toBe(1);
  await views(page, info, 'narration-stopped', make);
});

test('Settings › Voice says who speaks voice files and videos', async ({
  page,
}, info) => {
  await page.goto('/app-v2/settings/voice');
  const note = page.getByText(
    'Voice files and videos use this voice too, and Row-Bot asks first in each chat, except on Hands-off.',
    { exact: false },
  );
  await expect(note).toBeVisible();
  await views(page, info, 'narration-settings', note);
});
