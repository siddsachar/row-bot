import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

// Taken now, so a test that leaves fake timers on cannot hold this up.
const realSetTimeout = globalThis.setTimeout;

afterEach(async () => {
  cleanup();
  // An unmounted Radix dialog hands focus back on a zero-delay timer: let it
  // run while jsdom is still here. After a file's last test, jsdom's teardown
  // would otherwise put Node's own CustomEvent back first, and jsdom rejects it.
  await new Promise((resolve) => realSetTimeout(resolve, 0));
});
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: vi.fn((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })),
});
