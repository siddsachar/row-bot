import { Component, Suspense, type ComponentType, type ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { loadTheRest, loadedPage } from './loaded-page';

const Settings = () => <h1>Settings</h1>;
const loaded = { default: Settings as ComponentType };
const offline = new TypeError('Failed to fetch dynamically imported module');

function show(Page: ComponentType) {
  return render(
    <>
      <nav aria-label="Workspace" />
      <Suspense fallback="Opening view">
        <Page />
      </Suspense>
    </>,
  );
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('says a page couldn’t load in its own place, and Try again loads it', async () => {
  const load = vi.fn().mockRejectedValueOnce(offline).mockResolvedValue(loaded);
  const reload = vi.fn();
  show(loadedPage(load, undefined, reload));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This page couldn’t load.Check your connection, then try again.',
  );
  expect(screen.getByRole('navigation', { name: 'Workspace' })).toBeVisible();

  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(
    await screen.findByRole('heading', { name: 'Settings' }),
  ).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(load).toHaveBeenCalledTimes(2);
  expect(reload).not.toHaveBeenCalled();
});

it('says nothing of a page cut off as it is left, and opens nothing afresh', async () => {
  vi.useFakeTimers();
  try {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async () => new Response('')),
    );
    const reload = vi.fn();
    show(loadedPage(vi.fn().mockRejectedValue(offline), undefined, reload));

    // The next page is on its way: this one still stands here.
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByText('Opening view')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();

    // It stayed after all: then it says so.
    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByRole('alert')).toHaveTextContent('couldn’t load');
    expect(reload).not.toHaveBeenCalled();
  } finally {
    vi.useRealTimers();
  }
});

it('opens the page afresh when the browser keeps failing it though Row-Bot answers', async () => {
  const answer = vi
    .fn()
    .mockRejectedValueOnce(offline)
    .mockRejectedValueOnce(offline);
  answer.mockResolvedValue(new Response('', { status: 200 }));
  vi.stubGlobal('fetch', answer);
  const reload = vi.fn();
  show(loadedPage(vi.fn().mockRejectedValue(offline), undefined, reload));

  // Never by itself, and not while Row-Bot can't be reached.
  const again = () => screen.findByRole('button', { name: 'Try again' });
  await again();
  await userEvent.click(await again());
  await again();
  expect(reload).not.toHaveBeenCalled();

  const button = await again();
  vi.useFakeTimers();
  try {
    fireEvent.click(button);
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(reload).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});

it('asks again when the page is left and opened again', async () => {
  const load = vi.fn().mockRejectedValueOnce(offline).mockResolvedValue(loaded);
  const Page = loadedPage(load);
  const first = show(Page);
  await screen.findByRole('alert');
  first.unmount();
  show(Page);
  expect(
    await screen.findByRole('heading', { name: 'Settings' }),
  ).toBeVisible();
});

it('leaves a fault in the page itself to the workspace', async () => {
  class Workspace extends Component<
    { children: ReactNode },
    { error: Error | null }
  > {
    state = { error: null as Error | null };
    static getDerivedStateFromError(error: Error) {
      return { error };
    }
    render() {
      return this.state.error ? this.state.error.message : this.props.children;
    }
  }
  const Broken = () => {
    throw new Error('a fault in the page');
  };
  const Page = loadedPage(async () => ({ default: Broken }));
  render(
    <Workspace>
      <Suspense fallback={null}>
        <Page />
      </Suspense>
    </Workspace>,
  );
  expect(await screen.findByText('a fault in the page')).toBeVisible();
  expect(screen.queryByText(/couldn’t load/)).toBeNull();
});

it('opens a page at once when its code came ahead, and asks for it again when it didn’t', async () => {
  const load = vi.fn().mockResolvedValue(loaded);
  const late = vi.fn().mockRejectedValueOnce(offline).mockResolvedValue(loaded);
  const Page = loadedPage(load);
  const Late = loadedPage(late);
  await loadTheRest();

  // No "Opening view", not even for a moment.
  const first = show(Page);
  expect(screen.getByRole('heading', { name: 'Settings' })).toBeVisible();
  expect(load).toHaveBeenCalledTimes(1);
  first.unmount();

  show(Late);
  expect(
    await screen.findByRole('heading', { name: 'Settings' }),
  ).toBeVisible();
  expect(late).toHaveBeenCalledTimes(2);
});
