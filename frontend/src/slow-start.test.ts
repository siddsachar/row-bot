import { afterEach, expect, it, vi } from 'vitest';
import { explainSlowStart } from './slow-start';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function opening() {
  const status = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = 'Opening your workspace…';
  status.append(title);
  return status;
}

it('says what a Mac may be waiting for once opening takes more than a few seconds', () => {
  vi.useFakeTimers();
  vi.stubGlobal('navigator', { platform: 'MacIntel', userAgent: '' });
  const status = opening();
  explainSlowStart(status);
  vi.advanceTimersByTime(4_000);
  expect(status).toHaveTextContent('Opening your workspace…');
  vi.advanceTimersByTime(2_000);
  expect(status).toHaveTextContent(
    /^Still opening your workspace….*If macOS asks/,
  );
  expect(status).toHaveTextContent('may be behind this window');
});

it('never mentions the Keychain elsewhere, and says nothing once opened', () => {
  vi.useFakeTimers();
  vi.stubGlobal('navigator', { platform: 'Win32', userAgent: '' });
  const slow = opening();
  explainSlowStart(slow);
  const quick = opening();
  explainSlowStart(quick)();
  vi.advanceTimersByTime(10_000);
  expect(slow).toHaveTextContent('longer than usual');
  expect(slow).not.toHaveTextContent('Keychain');
  expect(quick).toHaveTextContent('Opening your workspace…');
});
