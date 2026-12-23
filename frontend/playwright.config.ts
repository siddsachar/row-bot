import { defineConfig } from '@playwright/test';
import path from 'node:path';
import { SIGNED_IN_STATE } from './tests/browser/signed-in';

const baseURL = process.env.ROW_BOT_BROWSER_BASE_URL ?? 'http://127.0.0.1:4173';
const origin = new URL(baseURL);
if (!['127.0.0.1', 'localhost', '[::1]'].includes(origin.hostname)) {
  throw new Error(
    'Shell browser fixtures require an isolated loopback backend',
  );
}
const evidence = path.resolve(
  process.env.ROW_BOT_BROWSER_EVIDENCE ??
    path.resolve(
      '../.local/evidence/unified-client-platform/phase-5/browser/playwright-local',
    ),
);
const sealedEvidence = path.resolve(
  '../.local/evidence/unified-client-platform/phase-3',
);
const relativeEvidence = path.relative(sealedEvidence, evidence);
if (
  relativeEvidence === '' ||
  (!relativeEvidence.startsWith(`..${path.sep}`) &&
    relativeEvidence !== '..' &&
    !path.isAbsolute(relativeEvidence))
) {
  throw new Error('Browser output cannot overwrite sealed Phase 3 evidence');
}
const viewports = [
  { name: 'desktop', width: 1440, height: 900, touch: false },
  { name: 'laptop', width: 1280, height: 720, touch: false },
  { name: 'tablet', width: 820, height: 1180, touch: true },
  { name: 'phone', width: 390, height: 844, touch: true },
  { name: 'narrow', width: 360, height: 800, touch: true },
];
const engines = ['chromium', 'firefox', 'webkit'] as const;
const selectedEngine = process.env.ROW_BOT_BROWSER_ENGINE;
if (selectedEngine && !engines.some((engine) => engine === selectedEngine)) {
  throw new Error('Unknown ROW_BOT_BROWSER_ENGINE');
}

const chromiumLaunch = {
  args: [
    '--disable-background-networking',
    '--disable-component-update',
    '--js-flags=--expose-gc',
    // Edge (ROW_BOT_BROWSER_CHANNEL=msedge) signs a fresh profile in to the
    // computer's Microsoft account by itself; a test browser never does.
    '--disable-features=msImplicitSignin',
  ],
};
const chromiumChannel = process.env.ROW_BOT_BROWSER_CHANNEL
  ? { channel: process.env.ROW_BOT_BROWSER_CHANNEL }
  : {};
// Specs that run only in their own Chromium window below, never in the
// engine x viewport matrix.
const dedicatedSpecs =
  /[\\/](?:compact|auth-state|offline-reconnect|pwa-update|buddy-overlay|remote-resource)\.spec\.ts$/;
const dedicatedProjects =
  selectedEngine && selectedEngine !== 'chromium'
    ? []
    : [
        {
          name: 'chromium-compact-phone',
          testMatch: /[\\/]compact\.spec\.ts$/,
          use: {
            viewport: { width: 390, height: 844 },
            hasTouch: true,
            isMobile: true,
          },
        },
        {
          name: 'chromium-compact-tablet',
          testMatch: /[\\/]compact\.spec\.ts$/,
          use: {
            viewport: { width: 820, height: 1180 },
            hasTouch: true,
            isMobile: true,
          },
        },
        {
          name: 'chromium-compact-narrow',
          testMatch: /[\\/]compact\.spec\.ts$/,
          use: {
            viewport: { width: 360, height: 800 },
            hasTouch: true,
            isMobile: true,
          },
        },
        ...(['expired', 'revoked', 'unauthorized'] as const).map(
          (scenario) => ({
            name: `chromium-auth-${scenario}`,
            testMatch: /[\\/]auth-state\.spec\.ts$/,
            metadata: { authScenario: scenario },
            use: { viewport: { width: 1280, height: 720 } },
          }),
        ),
        {
          name: 'chromium-offline-reconnect',
          testMatch: /[\\/]offline-reconnect\.spec\.ts$/,
          use: {
            viewport: { width: 390, height: 844 },
            hasTouch: true,
            isMobile: true,
          },
        },
        {
          name: 'chromium-pwa-update',
          testMatch: /[\\/]pwa-update\.spec\.ts$/,
          use: {
            viewport: { width: 390, height: 844 },
            hasTouch: true,
            isMobile: true,
          },
        },
        {
          // The desktop Buddy window's own size (Phase 7).
          name: 'chromium-buddy-overlay',
          testMatch: /[\\/]buddy-overlay\.spec\.ts$/,
          use: { viewport: { width: 380, height: 230 } },
        },
        {
          name: 'chromium-remote-resource',
          testMatch: /[\\/]remote-resource\.spec\.ts$/,
          use: { viewport: { width: 1440, height: 900 } },
        },
      ].map((project) => ({
        ...project,
        use: {
          browserName: 'chromium' as const,
          ...chromiumChannel,
          launchOptions: chromiumLaunch,
          ...project.use,
        },
      }));

const allProjects = [
  ...engines
    .filter((engine) => !selectedEngine || selectedEngine === engine)
    .flatMap((engine) =>
      viewports.map(({ name, width, height, touch }) => ({
        name: `${engine}-${name}`,
        testIgnore: dedicatedSpecs,
        use: {
          browserName: engine,
          viewport: { width, height },
          hasTouch: touch,
          isMobile: engine === 'firefox' ? false : touch,
          ...(engine === 'chromium' ? chromiumChannel : {}),
          launchOptions: engine === 'chromium' ? chromiumLaunch : {},
        },
      })),
    ),
  ...dedicatedProjects,
];
// A bare `playwright test` runs the desktop project of one engine (Chromium
// unless ROW_BOT_BROWSER_ENGINE says otherwise); other viewports, engines and
// the special windows are opt-in with --project=<name>. Workers inherit the
// choice through the environment, since their command lines have no --project.
process.env.ROW_BOT_BROWSER_ALL_PROJECTS ??= process.argv.some(
  (argument) => argument === '--project' || argument.startsWith('--project='),
)
  ? '1'
  : '0';
const projects =
  process.env.ROW_BOT_BROWSER_ALL_PROJECTS === '1'
    ? allProjects
    : allProjects.filter(
        (project) => project.name === `${selectedEngine ?? 'chromium'}-desktop`,
      );

export default defineConfig({
  testDir: './tests/browser',
  // Signs the suite in once, as the launcher signs in Row-Bot's window (A0).
  globalSetup: './tests/browser/sign-in.setup.ts',
  outputDir: path.join(evidence, 'artifacts'),
  fullyParallel: false,
  forbidOnly: true,
  retries: 0,
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [
    ['list'],
    ['./tests/browser/started-reporter.ts'],
    ['json', { outputFile: path.join(evidence, 'playwright-results.json') }],
  ],
  use: {
    baseURL,
    headless: true,
    storageState: SIGNED_IN_STATE,
    // Playwright's built-in blocker probes navigator.serviceWorker in every
    // frame. That probe raises a page exception in the intentionally opaque
    // Designer preview sandbox. Browser suites that need registration blocked
    // install the sandbox-safe fixture blocker from unified-helpers instead;
    // tests of Playwright's native blocking behavior opt into it explicitly.
    serviceWorkers: 'allow',
    locale: 'en-GB',
    timezoneId: 'UTC',
    colorScheme: 'light',
    deviceScaleFactor: 1,
    // Raw Playwright traces include authentication headers. Evidence helpers
    // record sanitized event timelines, console messages and screenshots instead.
    trace: 'off',
    video: 'off',
    screenshot: 'only-on-failure',
  },
  projects,
});
