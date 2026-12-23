import path from 'node:path';
import type { Reporter, TestCase } from '@playwright/test/reporter';

/**
 * A line as each test starts. The list reporter writes a test's line when it
 * ends, so a run stopped mid-test (a CI job's time limit) would not say which
 * test was running.
 */
export default class StartedReporter implements Reporter {
  onTestBegin(test: TestCase) {
    const [, project, , ...titles] = test.titlePath();
    const where = `${path.relative(process.cwd(), test.location.file)}:${test.location.line}`;
    process.stdout.write(
      `  start [${project}] › ${where} › ${titles.join(' › ')}\n`,
    );
  }

  printsToStdio() {
    return true;
  }
}
