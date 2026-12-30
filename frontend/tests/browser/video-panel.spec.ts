import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { composer, dismissNotices, newConversation } from './unified-helpers';

/*
 * 5.3.1 B3 · the Video panel. The model's video step is scripted; the project,
 * its versions, the card, the panel and its API run through the real server.
 * The made video is the fixture's synthetic clip; nothing is spoken or encoded.
 */

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1280, height: 900 };
/** How far, in pixels, a field may be from where it was once its panel is made anew. */
const PLACE_KEPT = 40;

async function views(page: Page, info: TestInfo, name: string, focus: Locator) {
  await expect(page.getByText('Buddy is loading…')).toHaveCount(0);
  await dismissNotices(page);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    // Between the side and a phone's full screen the panel is drawn anew.
    await expect(() =>
      focus.scrollIntoViewIfNeeded({ timeout: 2_000 }),
    ).toPass();
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

test('a video Row-Bot made opens beside the chat as scenes, and an edit there is a new version', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' });
  await expect(card).toContainText('Made');
  await expect(card).toContainText('Version 2 of 2');
  await card.getByRole('button', { name: 'Open' }).click();

  const panel = page.getByRole('region', { name: 'Launch demo video' });
  const player = panel.getByLabel('Launch demo, version 2');
  await expect(player).toHaveAttribute('src', /attachment-frames/);
  const scenes = panel.getByRole('list', { name: 'Storyboard' });
  await expect(scenes.getByRole('listitem')).toHaveCount(2);
  // Row-Bot's last change cut the intro: the panel marks that scene.
  await expect(scenes.getByRole('listitem').first()).toHaveAttribute(
    'data-changed',
    'true',
  );
  await expect(scenes.getByText('1.6 s')).toBeVisible();
  await expect(panel.getByLabel('Scene 2 speed')).toHaveValue('2');
  await expect(panel.getByRole('region', { name: 'Review' })).toContainText(
    'Ready to share',
  );
  await views(page, info, 'video-panel', panel);
  // The same version in other shapes, each saying where it fits.
  const shapes = panel.getByRole('list', { name: 'Other shapes' });
  await expect(shapes.getByRole('listitem')).toHaveCount(5);
  await expect(shapes).toContainText('Portrait 4:5');
  await expect(shapes).toContainText('Tall 9:16');
  await expect(shapes).toContainText('Shorts, Reels');
  await views(page, info, 'video-panel-review', shapes);
  // The brand kit: one look for every video, edited here.
  await panel.getByText('Brand kit', { exact: true }).click();
  const kit = panel.getByRole('group', { name: 'Brand kit' });
  await kit.getByLabel('Outro').fill('row-bot.ai');
  await kit.getByLabel('Caption style').selectOption('bold');
  // C9: what recordings did, spotlit with the view wide instead of zoomed in on.
  const camera = kit.getByLabel('Camera');
  await camera.selectOption('spotlight');
  await expect(camera).toHaveValue('spotlight');
  await views(page, info, 'video-panel-brand', kit);
  await page.setViewportSize(PHONE);
  // The phone's panel is drawn afresh: open the brand kit there and choose again.
  await panel.getByText('Brand kit', { exact: true }).click();
  await camera.selectOption('spotlight');
  await views(page, info, 'video-panel-brand-phone', camera);
  await page.setViewportSize(DESKTOP);
  await panel.getByText('Brand kit', { exact: true }).click();
  await kit.getByLabel('Outro').fill('row-bot.ai');
  await kit.getByLabel('Caption style').selectOption('bold');
  await kit.getByRole('button', { name: 'Save brand kit' }).click();
  await expect(panel).toContainText('Brand kit saved');

  // Its look (C5): a grade and film grain, chosen beside the storyboard, then put back as they were.
  const look = panel.getByRole('group', { name: 'Look' });
  const grain = look.getByRole('button', { name: 'Film grain' });
  await look.getByLabel('Grade').selectOption('cinematic');
  await grain.click();
  await expect(grain).toHaveAttribute('aria-pressed', 'true');
  await page.mouse.move(0, 0);
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );
  await views(page, info, 'c5-look', look);
  await page.setViewportSize(PHONE);
  await views(page, info, 'c5-look-phone', look);
  await page.setViewportSize(DESKTOP);
  await look.getByLabel('Grade').selectOption('natural');
  await grain.click();
  await expect(grain).toHaveAttribute('aria-pressed', 'false');

  // Its captions (C7): turned on, their style chosen beside the toggle, then put back.
  const captions = panel.getByRole('switch', { name: 'Captions' });
  await captions.check();
  // The first one: the brand kit, still open below, has its own.
  const captionStyle = panel
    .getByRole('combobox', { name: 'Caption style' })
    .first();
  await captionStyle.selectOption('word');
  await views(page, info, 'c7-captions', captionStyle);
  await page.setViewportSize(PHONE);
  await views(page, info, 'c7-captions-phone', captionStyle);
  await page.setViewportSize(DESKTOP);
  await captions.uncheck();
  await expect(captions).not.toBeChecked();

  // Its sound (C6): a line given to a character, who joins the voices, and an effect added to the scene.
  await panel.getByLabel('Scene 2: who says its line').fill('Maya');
  const cast = panel.getByRole('group', { name: 'Voices' });
  await expect(cast.getByLabel("Maya's voice")).toHaveValue('');
  await panel.getByRole('button', { name: 'Add a sound to scene 2' }).click();
  await page.getByRole('menuitem', { name: /^Rain/ }).click();
  await panel.getByRole('button', { name: 'Add a sound to scene 2' }).click();
  await page.getByRole('menuitem', { name: /^Whoosh/ }).click();
  const effects = panel.getByRole('list', { name: 'Scene 2 sound effects' });
  await expect(effects.getByRole('listitem')).toHaveCount(2);
  // The add button keeps focus after its menu closes: blur it so its tooltip isn't in the picture.
  await page.mouse.move(0, 0);
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );
  await cast.scrollIntoViewIfNeeded();
  await views(page, info, 'video-panel-sound', cast);
  await page.setViewportSize(PHONE);
  await views(page, info, 'video-panel-sound-phone', effects);
  await page.setViewportSize(DESKTOP);
  await panel.getByRole('radio', { name: 'Timeline' }).click();
  {
    const timeline = panel.getByRole('application', { name: /^Timeline/ });
    await expect(timeline.getByLabel('Voice')).toContainText('Maya:');
    await expect(timeline.getByLabel('Effects')).toContainText('Rain');
    await views(page, info, 'video-panel-sound-timeline', timeline);
  }
  await panel.getByRole('radio', { name: 'Storyboard' }).click();
  await panel
    .getByRole('group', { name: 'Unsaved changes' })
    .getByRole('button', { name: 'Discard' })
    .click();
  await expect(cast).toHaveCount(0);

  // Edit by text: the line changes, a scene moves; nothing is saved until Save.
  const line = panel.getByLabel('Scene 2 line');
  await line.fill('Then pick the plan that fits your team.');
  {
    const preview = panel.getByLabel('Preview of your edits');
    // A card over a picture sits in the lower third on the left, as the made video has it, not over the action.
    const overPicture = preview.locator('.video-preview-card');
    await expect(overPicture).toHaveText('Sign up');
    const stage = await preview.locator('.video-preview-stage').boundingBox();
    const placed = await overPicture.boundingBox();
    expect(stage && placed).toBeTruthy();
    expect(placed!.x - stage!.x).toBeLessThan(stage!.width * 0.1);
    expect(placed!.y + placed!.height / 2 - stage!.y).toBeGreaterThan(
      stage!.height * 0.6,
    );
    await views(page, info, 'video-panel-preview-card', preview);
  }
  await panel.getByRole('button', { name: 'Move scene 2 up' }).click();
  const save = panel.getByRole('group', { name: 'Unsaved changes' });
  await expect(save).toBeVisible();
  // The player previews the edits live, before anything is made.
  const preview = panel.getByLabel('Preview of your edits');
  await expect(preview).toContainText('Scene 1 of 2');
  await expect(preview.getByLabel('Scene 1')).toHaveAttribute(
    'src',
    /attachment-frames/,
  );
  await views(page, info, 'video-panel-preview', preview);
  await views(page, info, 'video-panel-edited', save);

  await page.setViewportSize(PHONE);
  await expect(panel).toBeVisible();
  await views(page, info, 'video-panel-preview-phone', preview);
  await views(page, info, 'video-panel-phone', scenes);
  await save.getByRole('button', { name: 'Discard' }).click();
  await expect(save).toHaveCount(0);
  await expect(panel.getByLabel('Scene 1 line')).toHaveValue(
    'First, sign up in a few seconds.',
  );
  await page.setViewportSize(DESKTOP);

  // The timeline is one click away on a desktop: scenes as blocks on tracks.
  await panel.getByRole('radio', { name: 'Timeline' }).click();
  const timeline = panel.getByRole('application', { name: /^Timeline/ });
  await expect(timeline.getByRole('button')).toHaveCount(2);
  await expect(timeline.getByLabel('Voice')).toContainText('First, sign up');
  await expect(timeline.getByLabel('Cards')).toContainText('Sign up');
  await views(page, info, 'video-panel-timeline', timeline);
  // Delete removes the selected scene; Ctrl+Z brings it back.
  await timeline.getByRole('button', { name: /^Scene 2,/ }).click();
  await timeline.focus();
  await page.keyboard.press('Delete');
  await expect(timeline.getByRole('button')).toHaveCount(1);
  await page.keyboard.press('Control+z');
  await expect(timeline.getByRole('button')).toHaveCount(2);
});

test('each scene takes a shot and the video its music, chosen on the storyboard (V12, V15)', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' });
  await expect(card).toContainText('Made');
  await card.getByRole('button', { name: 'Open' }).click();

  const panel = page.getByRole('region', { name: 'Launch demo video' });
  const shot = panel.getByLabel('Scene 1 shot');
  await expect(shot).toHaveValue('');
  await shot.selectOption({ label: 'Close' });
  await expect(shot).toHaveValue('close');
  const music = panel.getByRole('group', { name: 'Music' });
  await expect(music.getByLabel('Music for this video')).toBeVisible();
  await expect(
    music.getByRole('button', { name: 'Add your own music file' }),
  ).toBeVisible();
  // Clear of the sticky bar that offers to save the edit.
  const centred = (picker: Locator) =>
    picker.evaluate((element) => element.scrollIntoView({ block: 'center' }));
  await centred(shot);
  await views(page, info, 'v15-shot', shot);
  await views(page, info, 'v12-music', music);
  // Without any sound: its music is kept, not heard.
  await music.getByRole('switch', { name: 'No sound' }).click();
  await expect(music.getByLabel('Music for this video')).toBeDisabled();
  await expect(
    music.getByText('Lines and music are kept, not heard.'),
  ).toBeVisible();
  await page.setViewportSize(PHONE);
  const phoneShot = panel.getByLabel('Scene 1 shot');
  await phoneShot.selectOption({ label: 'Close' });
  await centred(phoneShot);
  await views(page, info, 'v15-shot-phone', phoneShot);
  await views(page, info, 'v12-music-phone', music);
});

test('a made video is got ready to publish: its thumbnail, title, description and subtitles', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' });
  await expect(card).toContainText('Made');
  await card.getByRole('button', { name: 'Open' }).click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  const kit = panel.getByRole('region', { name: 'Ready to publish' });
  await expect(kit.getByRole('list', { name: 'Thumbnails' })).toHaveCount(0);
  await views(page, info, 'c10-ask', kit);
  // Nothing is made until the person names where it's going (G9): the panel asks Row-Bot.
  await kit.getByLabel("Where it's going").selectOption('youtube');
  await kit.getByRole('button', { name: 'Get it ready for YouTube' }).click();
  await expect(
    kit.getByRole('heading', { name: 'Ready to publish · YouTube' }),
  ).toBeVisible();
  const thumbnail = kit.getByRole('img', { name: 'Thumbnail, 16:9' });
  await expect(thumbnail).toHaveAttribute('src', /^blob:/);
  await expect(kit).toContainText('Sign up for Launch in seconds');
  await expect(
    kit.getByRole('button', { name: 'Download subtitles (SRT)' }),
  ).toBeVisible();
  await page.mouse.move(0, 0);
  await views(page, info, 'c10-kit', kit);
  await page.setViewportSize(PHONE);
  await views(page, info, 'c10-kit-phone', kit);
});

test('a title card scene needs no video: it says how long it shows, with no speed or trim', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 title card fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Teaser · video' });
  await card.getByRole('button', { name: 'Open' }).click();

  const panel = page.getByRole('region', { name: 'Teaser video' });
  const scenes = panel.getByRole('list', { name: 'Storyboard' });
  await expect(scenes.getByRole('listitem')).toHaveCount(2);
  await expect(panel.getByLabel('Scene 1 lasts, in seconds')).toHaveValue('3');
  await expect(panel.getByLabel('Scene 1 speed')).toHaveCount(0);
  await expect(panel.getByLabel('Scene 1 card')).toHaveValue('Row-Bot 5.3');
  await expect(scenes).toContainText('A title card on your brand colour');
  await expect(panel.getByLabel('Scene 2 speed')).toHaveValue('1');
  await views(page, info, 'video-panel-title-card', scenes);
  await page.setViewportSize(PHONE);
  await views(page, info, 'video-panel-title-card-phone', scenes);
});

/** Once the panel, made anew at another size, has its whole width. */
async function slidOpen(panel: Locator) {
  await expect
    .poll(() =>
      panel.evaluate(async (it) => {
        const width = it.clientWidth;
        const moving = document
          .getAnimations()
          .filter(
            ({ effect }) =>
              (effect as KeyframeEffect).target?.contains(it) &&
              effect!.getComputedTiming().endTime !== Infinity,
          );
        await Promise.all(moving.map((motion) => motion.finished));
        await new Promise((next) => requestAnimationFrame(next));
        return it.clientWidth === width;
      }),
    )
    .toBe(true);
}

/** The storyboard of a new conversation, open beside its chat. */
async function openStoryboard(page: Page) {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('c1 storyboard fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'First snow · video' })
    .last()
    .getByRole('button', { name: 'Open' })
    .click();
  return page.getByRole('region', { name: 'First snow video' });
}

test('Save and Discard from the keyboard leave it at the scene, and the chat’s card follows (U66, U74)', async ({
  page,
}) => {
  const panel = await openStoryboard(page);
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'First snow · video' })
    .last();
  await expect(card).toContainText('Storyboard');
  const line = panel.getByLabel('Scene 1 line', { exact: true });
  for (const [button, versions] of [
    ['Discard', 'Version 1 of 1'],
    ['Save', 'Version 2 of 2'],
  ] as const) {
    await line.fill(`Snow, at last. ${button}`);
    await panel.getByRole('button', { name: button, exact: true }).focus();
    await page.keyboard.press('Enter');
    await expect(
      panel.getByRole('group', { name: 'Unsaved changes' }),
    ).toHaveCount(0);
    await expect(line).toBeFocused();
    await expect(line).toBeInViewport();
    await expect(card).toContainText(versions);
  }
});

test('why Make video did nothing stands beside the button, in view, on a computer and a phone', async ({
  page,
  browserName,
}, info) => {
  // Firefox logs no line for an answer that says no.
  if (browserName !== 'firefox')
    info.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        signature:
          'Failed to load resource: the server responded with a status of 409 (Conflict)',
        count: 2,
        owner: 'video panel',
        fixture: 'no ffmpeg',
      }),
    });
  const panel = await openStoryboard(page);
  // Without the shot Row-Bot would make first, the panel makes it itself; the fixture has no ffmpeg.
  await panel.getByRole('button', { name: 'Remove scene 2' }).click();
  await panel.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(
    panel.getByRole('group', { name: 'Unsaved changes' }),
  ).toHaveCount(0);
  const bar = panel.getByRole('region', { name: 'Storyboard' });
  for (const [name, size] of [
    ['desktop', DESKTOP],
    ['phone', PHONE],
  ] as const) {
    await page.setViewportSize(size);
    await slidOpen(panel);
    const make = bar.getByRole('button', { name: 'Make video' });
    await make.click();
    await expect(make).toBeEnabled();
    const why = bar.getByRole('alert');
    await expect(why).toContainText('needs ffmpeg');
    await expect(why).toBeInViewport({ ratio: 1 });
    const [at, button] = [await why.boundingBox(), await make.boundingBox()];
    // Under it, in the same card, nearer than another button would be.
    expect(at!.y - button!.y - button!.height).toBeLessThan(44);
    await assertNoOverflow(page);
    await screenshot(page, info, `video-make-refused-${name}`);
  }
});

test('the chat’s card follows a video made in the panel, without a step of the chat (U74)', async ({
  page,
}) => {
  // The fixture has no ffmpeg: its finished video stands as a storyboard until Make, answered here.
  let now = 'draft';
  await page.route(
    /\/api\/v1\/video-projects\/vid-[^/?]+(\/make|\?.*)?$/,
    async (route) => {
      const making = route.request().method() === 'POST';
      if (making) now = 'rendering';
      const url = route
        .request()
        .url()
        .replace(/\/make$/, '');
      const made = await (await route.fetch({ url, method: 'GET' })).json();
      await route.fulfill({
        status: 200,
        json: now === 'made' ? made : { ...made, status: now, edit: null },
      });
    },
  );
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' });
  await expect(card).toContainText('Storyboard');
  await card.getByRole('button', { name: 'Open' }).click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  await panel.getByRole('button', { name: 'Make video' }).click();
  await expect(card).toContainText('Making');
  now = 'made';
  await expect(panel.getByLabel('Launch demo, version 2')).toBeVisible();
  await expect(card).toContainText('Made');
  await expect(card.locator('video')).toBeVisible();
});

test('a storyboard’s field stays where it is while it is typed in, and when its changes are discarded', async ({
  page,
}) => {
  const panel = await openStoryboard(page);
  await panel.getByRole('button', { name: 'Approve scene 1' }).click();
  await expect(
    panel.getByRole('button', { name: 'Scene 1 approved' }),
  ).toBeEnabled();
  for (const size of [DESKTOP, PHONE]) {
    await page.setViewportSize(size);
    await expect(page.getByLabel('Compact panel')).toHaveCount(
      size === PHONE ? 1 : 0,
    );
    await slidOpen(panel);
    for (const name of ['Scene 1 line', 'Scene 4 line']) {
      const field = panel.getByLabel(name, { exact: true });
      await field.evaluate((it) => it.scrollIntoView({ block: 'center' }));
      await field.click();
      const top = async () => (await field.boundingBox())!.y;
      const before = await top();
      await field.pressSequentially('S');
      const discard = panel.getByRole('button', { name: 'Discard' });
      await expect(discard).toBeVisible();
      expect(Math.abs((await top()) - before)).toBeLessThan(1);
      await discard.click();
      await expect(discard).toHaveCount(0);
      expect(Math.abs((await top()) - before)).toBeLessThan(1);
    }
    // At the panel's very foot, where Save comes: just above it, not under it.
    const field = panel.getByLabel('Scene 2 line', { exact: true });
    await field.evaluate((it) => it.scrollIntoView({ block: 'end' }));
    await field.click();
    await field.pressSequentially('S');
    const save = panel.getByRole('group', { name: 'Unsaved changes' });
    await expect
      .poll(async () => {
        const at = (await field.boundingBox())!;
        return (await save.boundingBox())!.y - at.y - at.height;
      })
      .toBeGreaterThanOrEqual(0);
    await panel.getByRole('button', { name: 'Discard' }).click();
  }
});

test('a phone turned, or a window made narrower, while a line is typed keeps the text, the cursor and the place', async ({
  page,
}) => {
  const panel = await openStoryboard(page);
  const full = page.getByLabel('Compact panel');
  const field = panel.getByLabel('Scene 3 line', { exact: true });
  await field.evaluate((it) => it.scrollIntoView({ block: 'center' }));
  await field.fill('The harbour');
  const at = () =>
    field.evaluate(
      (it) =>
        it.getBoundingClientRect().top -
        it.closest('.video-panel')!.getBoundingClientRect().top,
    );
  let words = 'The harbour';
  // Beside the chat, full screen, and back: each time the panel is made anew.
  for (const size of [PHONE, DESKTOP, PHONE]) {
    const before = await at();
    await page.setViewportSize(size);
    // Typed on at once, not once it has settled.
    await page.keyboard.type(' went');
    words += ' went';
    await expect(full).toHaveCount(size === PHONE ? 1 : 0);
    await expect(field).toBeFocused();
    await expect(field).toHaveValue(words);
    // Once it has slid open.
    await expect
      .poll(async () => Math.abs((await at()) - before))
      .toBeLessThan(PLACE_KEPT);
    await expect(
      panel.getByRole('group', { name: 'Unsaved changes' }),
    ).toBeVisible();
  }
  await panel.getByRole('button', { name: 'Discard' }).click();
  // Nothing typed in: what was at the top of the panel still is.
  const card = panel
    .getByRole('list', { name: 'Storyboard' })
    .getByRole('listitem')
    .nth(1);
  const under = () =>
    card.evaluate(
      (it) =>
        it.getBoundingClientRect().top -
        it.closest('.video-panel')!.getBoundingClientRect().top,
    );
  await field.blur();
  for (const size of [DESKTOP, PHONE]) {
    await slidOpen(panel);
    // Scrolled, and seen so, before the window changes.
    await card.evaluate(async (it) => {
      it.scrollIntoView({ block: 'start' });
      for (let frame = 0; frame < 2; frame += 1)
        await new Promise((next) => requestAnimationFrame(next));
    });
    await expect.poll(async () => Math.abs(await under())).toBeLessThan(80);
    await page.setViewportSize(size);
    await expect(full).toHaveCount(size === PHONE ? 1 : 0);
    await expect.poll(async () => Math.abs(await under())).toBeLessThan(80);
  }
});

test('a notice never covers Save and Discard: it sits above them', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  await page.setViewportSize(PHONE);
  await expect(page.getByLabel('Compact panel')).toBeVisible();
  await panel.getByRole('button', { name: 'Download', exact: true }).click();
  const notice = page.locator('.toast').first();
  await expect(notice).toBeVisible();
  await panel.getByLabel('Scene 1 line', { exact: true }).fill('Sign up.');
  const save = panel.getByRole('group', { name: 'Unsaved changes' });
  await expect(save).toBeVisible();
  const between = async () => {
    const above = (await notice.boundingBox())!;
    return (await save.boundingBox())!.y - above.y - above.height;
  };
  await expect.poll(between).toBeGreaterThanOrEqual(0);
  // Also at the panel's very end.
  await panel.evaluate((it) => it.scrollTo(0, it.scrollHeight));
  await expect.poll(between).toBeGreaterThanOrEqual(0);
  await panel.getByRole('button', { name: 'Discard' }).click();
  await expect(save).toHaveCount(0);
});

test('a new video is a storyboard first: cards to approve and comment on, made on approval, then made again only where it changed', async ({
  page,
}, info) => {
  // Light and dark at desktop and phone width for each step: longer than the default minute.
  test.setTimeout(180_000);
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('c1 storyboard fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const card = log.getByRole('group', { name: 'First snow · video' }).last();
  await expect(card).toContainText('Storyboard');
  await card.getByRole('button', { name: 'Open' }).click();

  const panel = page.getByRole('region', { name: 'First snow video' });
  const bar = panel.getByRole('region', { name: 'Storyboard' });
  await expect(bar).toContainText('4 scenes · about 0:13 · 0 of 4 approved');
  await expect(bar).toContainText('1 scene needs its footage');
  // C6: music made to fit the cut, changing where the cue does.
  await expect(bar).toContainText(
    'Made to fit · calm · changes at scenes 2, 4',
  );
  await expect(panel).toContainText('A fox, a harbour and a small town wake');
  const cards = panel
    .getByRole('list', { name: 'Storyboard' })
    .getByRole('listitem');
  await expect(cards).toHaveCount(4);
  // Mixed footage, each card with its type; the frames are read from the footage as the cards show.
  for (const [index, kind] of [
    [0, 'Title card'],
    [1, 'AI shot'],
    [2, 'Picture'],
    [3, 'Clip'],
  ] as const)
    await expect(
      cards
        .nth(index)
        .getByRole('img', { name: `Scene ${index + 1}: ${kind}` }),
    ).toBeVisible();
  // Each frame loads as its card comes near the screen.
  for (const index of [1, 2, 3]) {
    await cards.nth(index).scrollIntoViewIfNeeded();
    await expect(cards.nth(index).locator('img')).toHaveAttribute(
      'src',
      /^blob:/,
    );
  }
  await expect(cards.nth(1)).toContainText('AI shot to make');
  await expect(cards.nth(1)).toContainText('strings swell');
  // A picture is held for its seconds: no speed or trim.
  await expect(panel.getByLabel('Scene 3 lasts, in seconds')).toHaveValue(
    '3.5',
  );
  await expect(panel.getByLabel('Scene 3 speed')).toHaveCount(0);

  await cards.nth(0).getByRole('button', { name: 'Approve scene 1' }).click();
  await expect(cards.nth(0)).toHaveAttribute('data-approved', 'true');
  await expect(bar).toContainText('1 of 4 approved');
  await views(page, info, 'c1-storyboard', bar);
  await page.setViewportSize(PHONE);
  await expect(panel).toBeVisible();
  await views(page, info, 'c1-storyboard-phone', cards.nth(1));
  await page.setViewportSize(DESKTOP);

  // Make: the AI shot is Row-Bot's to make, so the panel asks in the chat, and follows the video it makes.
  await bar.getByRole('button', { name: 'Make video' }).click();
  await expect(log).toContainText('Make the video "First snow" (vid-');
  await expect(panel.getByLabel(/^First snow, version 2$/)).toHaveAttribute(
    'src',
    /attachment-frames/,
  );
  await expect(panel.getByRole('region', { name: 'Review' })).toContainText(
    'Ready to share',
  );

  // A comment on one card reaches Row-Bot as the person's words; only that scene is made again.
  await cards
    .nth(1)
    .getByRole('button', { name: 'Comment on scene 2' })
    .click();
  const comment = cards.nth(1).getByLabel('What to change in scene 2');
  await comment.fill('make this one moodier');
  await expect(
    cards.nth(1).getByRole('button', { name: 'Send to Row-Bot' }),
  ).toBeEnabled();
  await expect(
    log.getByRole('group', { name: 'First snow · video' }).last(),
  ).toContainText('Version 2 of 2');
  await views(page, info, 'c1-storyboard-comment', cards.nth(1));
  await page.setViewportSize(PHONE);
  await views(page, info, 'c1-storyboard-comment-phone', cards.nth(1));
  await page.setViewportSize(DESKTOP);
  await comment.press('Enter');
  await expect(log).toContainText('make this one moodier');
  await expect(panel).toContainText(
    'Made again: 1 changed scene drawn, 2 reused.',
  );
  await expect(cards.nth(1)).toContainText('Made again');
  await expect(cards.nth(2)).toContainText('Reused');
  await expect(cards.nth(1)).toContainText('cold blue dusk');
  await views(
    page,
    info,
    'c1-storyboard-partial-make',
    panel.getByText('Made again: 1 changed scene drawn, 2 reused.'),
  );
  await page.setViewportSize(PHONE);
  await views(page, info, 'c1-storyboard-partial-make-phone', cards.nth(1));
});

test('the cards under the player stay where they are when its video arrives', async ({
  browserName,
  page,
}) => {
  test.skip(
    browserName !== 'chromium',
    'Other engines’ test builds may not play this video',
  );
  await page.setViewportSize(DESKTOP);
  let arrive = () => {};
  const held = new Promise<void>((resolve) => (arrive = resolve));
  let address = () => {};
  const unsigned = new Promise<void>((resolve) => (address = resolve));
  await page.route('**/api/v1/attachments/*/frame', async (route) => {
    await unsigned;
    await route.continue();
  });
  await page.route('**/api/v1/attachment-frames/**', async (route) => {
    await held;
    await route.continue();
  });
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const card = log.getByRole('group', { name: 'Launch demo · video' }).last();
  await card.getByRole('button', { name: 'Open' }).click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  const cards = panel.locator('.video-scenes-head');
  await expect(cards).toBeVisible();
  const top = () => cards.evaluate((head) => head.getBoundingClientRect().top);
  // Its address not known yet: the player's tools hold their place, not usable yet.
  const waiting = await top();
  await expect(
    panel.getByRole('button', { name: 'Download', exact: true }),
  ).toBeDisabled();
  address();
  const player = panel.getByLabel('Launch demo, version 2');
  await expect(player).toHaveAttribute('src', /attachment-frames/);
  expect(Math.abs((await top()) - waiting)).toBeLessThan(1);
  arrive();
  await expect
    .poll(() => player.evaluate((video: HTMLVideoElement) => video.videoWidth))
    .toBeGreaterThan(0);
  await expect(
    panel.getByRole('button', { name: 'Download', exact: true }),
  ).toBeEnabled();
  expect(Math.abs((await top()) - waiting)).toBeLessThan(1);
});

test('what the person is about to press stays where it is when the video arrives', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  let arrive = () => {};
  const held = new Promise<void>((resolve) => (arrive = resolve));
  await page.route('**/api/v1/attachments/*/frame', async (route) => {
    await held;
    await route.continue();
  });
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  // Near the panel's end: had the player's place gone for a moment, there'd be less to scroll.
  const make = panel
    .getByRole('listitem')
    .filter({ hasText: 'Tall 9:16' })
    .getByRole('button', { name: 'Make' });
  await make.scrollIntoViewIfNeeded();
  const top = () => make.evaluate((it) => it.getBoundingClientRect().top);
  const before = await top();
  arrive();
  await expect(panel.getByLabel('Launch demo, version 2')).toHaveAttribute(
    'src',
    /attachment-frames/,
  );
  expect(Math.abs((await top()) - before)).toBeLessThan(1);
});

test('a tall video has the panel’s whole width, as a wide one', async ({
  page,
}) => {
  await page.setViewportSize(DESKTOP);
  await page.route(/\/api\/v1\/video-projects\/vid-[^/]+$/, async (route) => {
    const response = await route.fetch();
    const view = await response.json();
    view.edit = { ...view.edit, width: 1080, height: 1920 };
    await route.fulfill({ response, json: view });
  });
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const panel = page.getByRole('region', { name: 'Launch demo video' });
  const video = panel.getByLabel('Launch demo, version 2');
  await expect(video).toHaveAttribute('src', /attachment-frames/);
  const width = async (it: Locator) => (await it.boundingBox())!.width;
  expect(await width(video)).toBeCloseTo(
    await width(panel.getByRole('list', { name: 'Storyboard' })),
    0,
  );
});

for (const [name, width, height] of [
  ['wide', 1920, 1080],
  ['tall', 1080, 1920],
  ['square', 1080, 1080],
] as const)
  test(`a ${name} video keeps its shape while it is edited and made again, and nothing below moves`, async ({
    page,
  }) => {
    // Its next version, once saved: being made, with no size of its own yet, then made. Its scenes look as before.
    await page.route(/\/frame\?version=3$/, (route) =>
      route.continue({ url: route.request().url().replace(/\?.*/, '') }),
    );
    let next = '';
    let made: { versions: object[]; edit?: object } = { versions: [] };
    await page.route(
      /\/api\/v1\/video-projects\/vid-[^/?]+(\?.*)?$/,
      async (route) => {
        // Save is answered here: nothing is voiced or made.
        if (route.request().method() === 'GET')
          made = await (await route.fetch()).json();
        else next = 'rendering';
        const edit = { ...made.edit, width, height };
        const making = { status: 'editing', progress: 0.4, media_ref: null };
        const view = !next
          ? { ...made, edit }
          : {
              ...made,
              versions: [{ ...made.versions[0], number: 3 }, ...made.versions],
              number: 3,
              latest: 3,
              status: next,
              edit:
                next === 'rendering'
                  ? { ...edit, ...making, width: null, height: null }
                  : edit,
            };
        await route.fulfill({ status: 200, json: view });
      },
    );
    await page.setViewportSize(DESKTOP);
    await newConversation(page);
    await composer(page).fill('b3 video fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await page
      .getByRole('log', { name: 'Conversation' })
      .getByRole('group', { name: 'Launch demo · video' })
      .getByRole('button', { name: 'Open' })
      .click();
    const panel = page.getByRole('region', { name: 'Launch demo video' });
    const player = panel.getByLabel('Launch demo, version 2');
    await expect(player).toHaveAttribute('src', /attachment-frames/);
    for (const size of [PHONE, DESKTOP]) {
      await page.setViewportSize(size);
      // Between the side and a phone's full screen the panel is drawn anew.
      await expect
        .poll(async () => {
          const at = await player
            .boundingBox({ timeout: 1000 })
            .catch(() => null);
          if (!at || at.width < 300) return 'on its way';
          return at.x < 100 ? 'full screen' : 'side';
        })
        .toBe(size === PHONE ? 'full screen' : 'side');
      await expect(player).toHaveAttribute('src', /attachment-frames/);
      const below = () =>
        panel.evaluate(
          (it) =>
            it.querySelector('.video-scenes-head')!.getBoundingClientRect()
              .top -
            it.querySelector('.video-player')!.getBoundingClientRect().top,
        );
      const before = await below();
      await panel.getByLabel('Captions', { exact: true }).check();
      const line = panel.getByLabel('Scene 1 line');
      await line.fill('First, sign up in a minute.');
      const frame = panel.locator('.video-preview-stage');
      const caption = frame.getByText('First, sign up in a minute.');
      await expect(caption).toBeVisible();
      expect(Math.abs((await below()) - before)).toBeLessThan(1);
      // The preview's picture has the video's shape, and its words sit on it.
      const picture = (await frame.boundingBox())!;
      expect(picture.width / picture.height).toBeCloseTo(width / height, 1);
      const card = frame.locator('.video-preview-card');
      expect(
        (await caption.boundingBox())!.y - (await card.boundingBox())!.y,
      ).toBeGreaterThanOrEqual((await card.boundingBox())!.height);
      for (const words of [caption, card]) {
        const box = (await words.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(picture.x);
        expect(box.x + box.width).toBeLessThanOrEqual(
          picture.x + picture.width,
        );
        expect(box.y + box.height).toBeLessThanOrEqual(
          picture.y + picture.height,
        );
      }
      if (size === PHONE) {
        await panel.getByRole('button', { name: 'Discard' }).click();
        await expect(frame).toHaveCount(0);
        expect(Math.abs((await below()) - before)).toBeLessThan(1);
        continue;
      }
      await panel.getByRole('button', { name: 'Save and make' }).click();
      await expect(panel.getByLabel('Making the video')).toBeVisible();
      expect(Math.abs((await below()) - before)).toBeLessThan(1);
      next = 'made';
      await expect(panel.getByLabel('Launch demo, version 3')).toHaveAttribute(
        'src',
        /attachment-frames/,
        { timeout: 15_000 },
      );
      expect(Math.abs((await below()) - before)).toBeLessThan(1);
    }
  });

test('another shape says why it couldn’t be made, shows Making at once, also after a reload, and its file comes by itself', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await composer(page).fill('b3 video fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  // The render itself is scripted: it fails, then asked for again its edit isn't there yet, then it's saved.
  const reason =
    "Footage can't be found: scene 1 (signup.mp4). Put it back and try again, or give it other footage.";
  let exported: 'no' | 'failed' | 'starting' | 'saved' = 'no';
  const answer = (view: Record<string, unknown>) => ({
    ...view,
    exports_starting: exported === 'starting' ? ['9:16'] : [],
    export_problems: exported === 'failed' ? [{ shape: '9:16', reason }] : [],
    exports:
      exported === 'saved'
        ? [
            {
              shape: '9:16',
              edit: {
                ...(view.edit as object),
                edit_id: 'edit-00000009',
                output_name: 'Launch demo v2 9x16.mp4',
              },
            },
          ]
        : [],
  });
  let project: Record<string, unknown> = {};
  await page.route(/\/api\/v1\/video-projects\/vid-[^/]+$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    project = await response.json();
    await route.fulfill({ response, json: answer(project) });
  });
  await page.route(/\/video-projects\/vid-[^/]+\/export$/, async (route) => {
    exported = exported === 'no' ? 'failed' : 'starting';
    await route.fulfill({ json: answer(project) });
  });
  await page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('group', { name: 'Launch demo · video' })
    .getByRole('button', { name: 'Open' })
    .click();
  const tall = page
    .getByRole('region', { name: 'Launch demo video' })
    .getByRole('list', { name: 'Other shapes' })
    .getByRole('listitem')
    .filter({ hasText: 'Tall 9:16' });
  await tall.getByRole('button', { name: 'Make' }).click();
  await expect(tall.getByRole('alert')).toHaveText(reason);
  await views(page, info, 'video-panel-not-made', tall);
  await page.setViewportSize(PHONE);
  await views(page, info, 'video-panel-not-made-phone', tall);
  await page.setViewportSize(DESKTOP);
  await page.reload();
  await expect(tall.getByRole('alert')).toHaveText(reason);

  await tall.getByRole('button', { name: 'Make' }).click();
  await expect(tall).toContainText('Making');
  await expect(tall.getByRole('alert')).toHaveCount(0);
  await expect(tall.getByRole('button')).toHaveCount(0);
  await views(page, info, 'video-panel-making', tall);
  await page.setViewportSize(PHONE);
  await views(page, info, 'video-panel-making-phone', tall);
  await page.setViewportSize(DESKTOP);

  await page.reload();
  await expect(tall).toContainText('Making');
  exported = 'saved';
  await expect(
    tall.getByRole('button', { name: 'Download Tall 9:16' }),
  ).toBeVisible();
  await views(page, info, 'video-panel-made', tall);
});

test('before a video is made its preview shows each scene’s own picture for as long as the scene lasts', async ({
  page,
}, info) => {
  const panel = await openStoryboard(page);
  const preview = panel.getByLabel('Preview of the storyboard');
  for (const size of [DESKTOP, PHONE]) {
    await page.setViewportSize(size);
    await expect(page.getByLabel('Compact panel')).toHaveCount(
      size === PHONE ? 1 : 0,
    );
    await slidOpen(panel);
    await preview.getByRole('button', { name: 'Play the preview' }).click();
    // The title card's 3 seconds, the shot's 4, then the harbour picture.
    for (const scene of [2, 3]) {
      const picture = preview.getByAltText(`Scene ${scene}`);
      await expect(picture).toBeVisible();
      await expect
        .poll(() =>
          picture.evaluate((it) => (it as HTMLImageElement).naturalWidth),
        )
        .toBeGreaterThan(0);
      await screenshot(
        page,
        info,
        `video-preview-scene-${scene}${size === PHONE ? '-phone' : ''}`,
      );
    }
    await preview.getByRole('button', { name: 'Pause the preview' }).click();
  }
});

test('unsaved changes are kept through closing, a reload and a new version from the chat, with Save in sight', async ({
  page,
}, info) => {
  test.setTimeout(120_000);
  const panel = await openStoryboard(page);
  const log = page.getByRole('log', { name: 'Conversation' });
  const open = () =>
    log
      .getByRole('group', { name: 'First snow · video' })
      .last()
      .getByRole('button', { name: 'Open' })
      .click();
  await page.setViewportSize(PHONE);
  await expect(page.getByLabel('Compact panel')).toBeVisible();
  await slidOpen(panel);
  const title = panel.getByLabel('Scene 1 card', { exact: true });
  await title.fill('First snow, at last');
  const bar = panel.getByRole('group', { name: 'Unsaved changes' });
  for (const [place, top] of [
    ['top', 0],
    ['end', 1e6],
  ] as const) {
    await panel.evaluate((it, to) => it.scrollTo(0, to), top);
    await expect(bar.getByRole('button', { name: 'Save' })).toBeInViewport({
      ratio: 1,
    });
    await screenshot(page, info, `video-unsaved-${place}-phone`);
  }

  await page.getByRole('button', { name: 'Close panel' }).click();
  await expect(panel).toHaveCount(0);
  await open();
  await expect(title).toHaveValue('First snow, at last');
  await page.reload();
  // On a phone the panel comes back over the chat.
  await slidOpen(panel);
  await expect(title).toHaveValue('First snow, at last');
  await expect(bar).toBeVisible();

  // Row-Bot changes scene 2 meanwhile, as asked: a newer version, and the person's change stays.
  await page.setViewportSize(DESKTOP);
  await slidOpen(panel);
  await panel.getByRole('button', { name: 'Comment on scene 2' }).click();
  const comment = panel.getByLabel('What to change in scene 2');
  await comment.fill('make this one moodier');
  await comment.press('Enter');
  const choose = bar.getByRole('button', { name: 'Choose which to keep' });
  await expect(choose).toBeVisible();
  await expect(title).toHaveValue('First snow, at last');
  for (const size of [DESKTOP, PHONE]) {
    const tail = size === PHONE ? '-phone' : '';
    await page.setViewportSize(size);
    await slidOpen(panel);
    await dismissNotices(page);
    await screenshot(page, info, `video-newer-version${tail}`);
    await choose.click();
    const question = page.getByRole('dialog', {
      name: 'Which do you want to keep?',
    });
    await expect(question).toContainText('Version 2 · Row-Bot');
    await assertNoOverflow(page);
    await screenshot(page, info, `video-which-to-keep${tail}`);
    await page.keyboard.press('Escape');
    await expect(question).toHaveCount(0);
  }
  await choose.click();
  await page.getByRole('button', { name: 'Keep version 2' }).click();
  await expect(bar).toHaveCount(0);
  await expect(title).toHaveValue('First snow');
  await expect(panel.getByLabel('Scene 2 line', { exact: true })).toHaveValue(
    'The fox knew first, and kept moving.',
  );
});
