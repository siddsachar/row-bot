import { mergeConfig } from 'vitest/config';
import base from './vitest.config';

/** The whole client suite with its clock ahead (nightly). */
export default mergeConfig(base, {
  test: { setupFiles: ['./tests/ahead.setup.ts'] },
});
