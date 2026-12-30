import { act, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SearchHealthView } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { windowWidth } from '../home/knowledge-test-data';
import SearchHealth from './SearchHealth';

const ready: SearchHealthView = {
  schema_version: 1,
  state: 'ready',
  line: 'Search ready · on this computer',
  detail: '',
  percent: null,
  action: null,
};
const needsModel: SearchHealthView = {
  ...ready,
  state: 'needs_model',
  line: 'Search needs its model (671 MB).',
  detail: 'Memories are still saved and found by their words.',
  action: {
    kind: 'download',
    label: 'Download',
    href: '/settings/models#search-model-files',
  },
};
const downloading: SearchHealthView = {
  ...ready,
  state: 'downloading',
  line: 'Downloading the search model… 41%',
  percent: 41,
};

async function show(searchHealth: (signal: AbortSignal) => unknown) {
  const shown = render(
    <MemoryRouter>
      <RuntimeContext.Provider
        value={{ controller: { searchHealth } } as never}
      >
        <SearchHealth />
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => undefined);
  return shown;
}

describe('Knowledge’s search pill', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it('says search is ready, with nothing to press', async () => {
    await show(async () => ready);
    expect(screen.getByRole('status')).toHaveTextContent(ready.line);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('opens the setting that fixes it, and starts nothing itself', async () => {
    await show(async () => needsModel);
    expect(screen.getByRole('status')).toHaveTextContent(needsModel.line);
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/settings/models#search-model-files',
    );
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('follows a download until search is ready, then stops reading', async () => {
    const read = vi
      .fn()
      .mockResolvedValueOnce(downloading)
      .mockRejectedValueOnce(new Error('busy'))
      .mockResolvedValue(ready);
    await show(read);
    expect(screen.getByRole('status')).toHaveTextContent('41%');
    // One read that fails doesn't stop it following.
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole('status')).toHaveTextContent('41%');
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole('status')).toHaveTextContent(ready.line);
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('reads again when the person comes back to the window', async () => {
    const read = vi
      .fn()
      .mockResolvedValueOnce(needsModel)
      .mockResolvedValue(ready);
    await show(read);
    await act(async () => void window.dispatchEvent(new Event('focus')));
    expect(screen.getByRole('status')).toHaveTextContent(ready.line);
  });

  it('on a phone, shows only when there is something to do', async () => {
    windowWidth(375);
    const quiet = await show(async () => ready);
    expect(quiet.container).toBeEmptyDOMElement();
    quiet.unmount();
    await show(async () => needsModel);
    expect(screen.getByRole('status')).toHaveTextContent(needsModel.line);
    expect(screen.getByRole('link', { name: 'Download' })).toBeVisible();
  });

  it('shows nothing when it can’t be read', async () => {
    const { container } = await show(async () => {
      throw new Error('offline');
    });
    expect(container).toBeEmptyDOMElement();
  });
});
