import type { Page } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { onPhoneWidth } from './phone-helpers';
import {
  composer,
  dismissNotices,
  fixtureState,
  newConversation,
  releaseProducer,
} from './unified-helpers';

/*
 * A person's own text file opens from its card in the chat, and from Library
 * › Media (a phone's Chats › Files) with a way back to its chat. A Markdown
 * file is formatted, its source one toggle away; a picture it names is never
 * loaded. Nothing leaves the machine.
 */

const PLAN = [
  '# Trip plan',
  '',
  'Fly on **Friday**, see [the packing list](packing.md).',
  '',
  '![A map](https://pictures.example/map.png)',
  '',
  '- Tickets',
  '- Passport',
].join('\n');

async function attach(page: Page, name: string, text: string) {
  const chooser = page.waitForEvent('filechooser');
  await page
    .getByRole('button', { name: 'Add files and more', exact: true })
    .click();
  // A narrow window lists it as Files, beside Camera and Photos.
  await page.getByRole('menuitem', { name: /^(Attach file|Files)$/ }).click();
  await (
    await chooser
  ).setFiles({
    name,
    mimeType: 'application/octet-stream',
    buffer: Buffer.from(text),
  });
  await expect(
    page.getByRole('button', { name: `Remove ${name}`, exact: true }),
  ).toBeVisible();
}

test('your own Markdown file opens formatted from its card and from the library, with a way to its chat', async ({
  page,
}, info) => {
  const pictures: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('pictures.example'))
      pictures.push(request.url());
  });
  const conversation = await newConversation(page);
  await attach(page, 'trip-plan.md', PLAN);
  await attach(page, 'costs.csv', 'item,cost\nhotel,240\n');
  await composer(page).fill('Read my plan');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation', exact: true });
  await expect(
    log.getByRole('button', { name: 'Open trip-plan.md' }),
  ).toBeVisible();
  await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);

  await log.getByRole('button', { name: 'Open costs.csv' }).click();
  const table = page.getByRole('dialog', { name: 'costs.csv', exact: true });
  await expect(table.getByText(/hotel,240/)).toBeVisible();
  await expect(table.getByRole('button', { name: 'Show as text' })).toHaveCount(
    0,
  );
  await page.keyboard.press('Escape');
  await expect(table).toBeHidden();

  await dismissNotices(page);
  await assertNoOverflow(page);
  await screenshot(page, info, 'text-files-cards');
  await log.getByRole('button', { name: 'Open trip-plan.md' }).click();
  const viewer = page.getByRole('dialog', {
    name: 'trip-plan.md',
    exact: true,
  });
  await expect(
    viewer.getByRole('heading', { name: 'Trip plan', exact: true }),
  ).toBeVisible();
  await expect(viewer.getByRole('link', { name: 'A map' })).toHaveAttribute(
    'href',
    'https://pictures.example/map.png',
  );
  await expect(viewer.getByText(/see the packing list\./)).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, info, 'text-files-formatted');
  await viewer.getByRole('button', { name: 'Show as text' }).click();
  await expect(viewer.getByText(/^# Trip plan/)).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, info, 'text-files-as-text');
  await page.keyboard.press('Escape');
  await expect(viewer).toBeHidden();

  // The library: the same file, the same viewer, and its chat one press away.
  await page.goto('/app-v2/library?show=media');
  await page.getByRole('radio', { name: 'Uploads', exact: true }).click();
  const files = page.getByRole('list', {
    name: onPhoneWidth(page) ? 'Files' : 'Media items',
    exact: true,
  });
  await files
    .getByRole('button', { name: /^(Open )?trip-plan\.md/ })
    .first()
    .click();
  await expect(
    viewer.getByRole('heading', { name: 'Trip plan', exact: true }),
  ).toBeVisible();
  await dismissNotices(page);
  await assertNoOverflow(page);
  await screenshot(page, info, 'text-files-from-library');
  await viewer
    .getByRole('link', { name: 'Open conversation', exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(`/conversations/${conversation}`));
  await expect(viewer).toBeHidden();
  await expect(
    log.getByRole('button', { name: 'Open trip-plan.md' }),
  ).toBeVisible();
  expect(pictures).toEqual([]);
});
