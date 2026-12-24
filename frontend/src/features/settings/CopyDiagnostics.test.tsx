import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { CapabilityResult } from '../../platform/types';
import { OverlayProvider } from '../../ui/overlays';
import { CopyDiagnostics } from './CopyDiagnostics';

const TEXT = [
  'Row-Bot diagnostics',
  'Version: 5.6.0',
  'Runs: on this computer',
  '',
  '== row_bot.log: last 1 warnings and errors ==',
  '2026-12-24 00:10:00 WARNING row_bot.test: couldn’t open ~/plan.txt',
].join('\n');

function show(
  load = vi.fn(async () => ({ text: TEXT, log_lines: 1 })),
  status: 'ok' | 'unavailable' = 'ok',
) {
  const writeClipboard = vi.fn(
    async (_text: string): Promise<CapabilityResult<null>> =>
      status === 'ok'
        ? { status: 'ok', value: null }
        : { status: 'unavailable', reason: 'No clipboard here' },
  );
  render(
    <MemoryRouter>
      <OverlayProvider>
        <CopyDiagnostics load={load} writeClipboard={writeClipboard} />
      </OverlayProvider>
    </MemoryRouter>,
  );
  return { load, writeClipboard };
}

it('shows the exact text first and copies only it, only when the person presses Copy (P2-10)', async () => {
  const { load, writeClipboard } = show();
  expect(load).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Copy diagnostics' }));
  const dialog = await screen.findByRole('dialog', {
    name: 'Copy diagnostics',
  });
  expect(dialog).toHaveTextContent('never sends it anywhere');
  expect(screen.getByLabelText('Diagnostics').textContent).toBe(TEXT);
  expect(writeClipboard).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  await waitFor(() => expect(writeClipboard).toHaveBeenCalledWith(TEXT));
  expect(writeClipboard).toHaveBeenCalledTimes(1);
  await waitFor(() =>
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
  );
  expect(
    await screen.findByText('Diagnostics copied. Paste them where you choose.'),
  ).toBeInTheDocument();
});

it('copies nothing when the person cancels', async () => {
  const { writeClipboard } = show();
  fireEvent.click(screen.getByRole('button', { name: 'Copy diagnostics' }));
  await screen.findByRole('dialog', { name: 'Copy diagnostics' });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() =>
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
  );
  expect(writeClipboard).not.toHaveBeenCalled();
});

it('says so when the clipboard is not available, and keeps the text to try again', async () => {
  show(undefined, 'unavailable');
  fireEvent.click(screen.getByRole('button', { name: 'Copy diagnostics' }));
  await screen.findByRole('dialog', { name: 'Copy diagnostics' });
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "Couldn't copy: the clipboard isn't available.",
  );
  expect(screen.getByLabelText('Diagnostics').textContent).toBe(TEXT);
});
