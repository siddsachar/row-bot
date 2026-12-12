import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { THEME_KEY, type ThemePreference } from './theme-model';
import { ThemeProvider, useTheme } from './theme';

function Preference() {
  const { preference } = useTheme();
  return <p>{preference.appearance}</p>;
}

beforeEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

it('keeps one storage listener through rapid consecutive appearance changes', async () => {
  const add = vi.spyOn(window, 'addEventListener');
  render(
    <ThemeProvider>
      <Preference />
    </ThemeProvider>,
  );

  const setAppearance = async (appearance: 'light' | 'dark') => {
    const previous = localStorage.getItem(THEME_KEY);
    const next = JSON.stringify({
      version: 1,
      appearance,
      accent: 'blue',
      density: 'compact',
      reduce_transparency: false,
    });
    localStorage.setItem(THEME_KEY, next);
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: THEME_KEY,
          oldValue: previous,
          newValue: next,
          storageArea: localStorage,
          url: location.href,
        }),
      );
    });
    await waitFor(() => expect(screen.getByText(appearance)).toBeVisible());
  };

  await setAppearance('light');
  await setAppearance('dark');
  await setAppearance('light');

  expect(add.mock.calls.filter(([event]) => event === 'storage')).toHaveLength(
    1,
  );
  expect(document.documentElement.dataset.theme).toBe('light');
});

it('does not let a delayed system-scheme event overwrite a stored appearance', async () => {
  const schemeListeners = new Set<EventListener>();
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: false,
      addEventListener: vi.fn((event: string, listener: EventListener) => {
        if (event === 'change' && query.includes('color-scheme'))
          schemeListeners.add(listener);
      }),
      removeEventListener: vi.fn(),
    })),
  );
  localStorage.setItem(
    THEME_KEY,
    JSON.stringify({
      version: 1,
      appearance: 'light',
      accent: 'blue',
      density: 'compact',
      reduce_transparency: false,
    }),
  );
  render(
    <ThemeProvider>
      <Preference />
    </ThemeProvider>,
  );
  await waitFor(() => expect(screen.getByText('light')).toBeVisible());

  const previous = localStorage.getItem(THEME_KEY);
  const next = JSON.stringify({
    version: 1,
    appearance: 'dark',
    accent: 'blue',
    density: 'compact',
    reduce_transparency: false,
  });
  act(() => {
    localStorage.setItem(THEME_KEY, next);
    window.dispatchEvent(
      new StorageEvent('storage', {
        key: THEME_KEY,
        oldValue: previous,
        newValue: next,
        storageArea: localStorage,
        url: location.href,
      }),
    );
    for (const listener of schemeListeners) listener(new Event('change'));
  });

  await waitFor(() => expect(screen.getByText('dark')).toBeVisible());
  expect(document.documentElement.dataset.theme).toBe('dark');
});

const LOOK = {
  version: 1,
  appearance: 'dark',
  accent: 'teal',
  density: 'comfortable',
  reduce_transparency: false,
} as const;

function Change() {
  const { preference, update } = useTheme();
  return (
    <button onClick={() => update({ appearance: 'light' })}>
      {preference.appearance} {preference.accent}
    </button>
  );
}

it('follows the appearance the server keeps, so a new address shows it, and saves each change there', async () => {
  localStorage.setItem(THEME_KEY, JSON.stringify({ ...LOOK, accent: 'amber' }));
  const save = vi.fn(async () => undefined);
  render(
    <ThemeProvider saved={LOOK} save={save}>
      <Change />
    </ThemeProvider>,
  );
  const button = screen.getByRole('button', { name: 'dark teal' });
  expect(document.documentElement.dataset.accent).toBe('teal');
  expect(JSON.parse(localStorage.getItem(THEME_KEY)!).accent).toBe('teal');
  expect(save).not.toHaveBeenCalled();

  act(() => button.click());
  expect(save).toHaveBeenCalledWith({ ...LOOK, appearance: 'light' });
  expect(document.documentElement.dataset.theme).toBe('light');
});

it('hands a choice made before the server kept one to the server once', async () => {
  localStorage.setItem(THEME_KEY, JSON.stringify(LOOK));
  const save = vi.fn(async () => undefined);
  render(
    <ThemeProvider saved={null} save={save}>
      <Change />
    </ThemeProvider>,
  );
  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  expect(save).toHaveBeenCalledWith(LOOK);
});

it('shows a look saved elsewhere at once, without saving it again', () => {
  const save = vi.fn(async () => undefined);
  const stop = vi.fn();
  let show: ((preference: ThemePreference) => void) | undefined;
  const { unmount } = render(
    <ThemeProvider
      saved={LOOK}
      save={save}
      follow={(next) => {
        show = next;
        return stop;
      }}
    >
      <Preference />
    </ThemeProvider>,
  );

  act(() => show!({ ...LOOK, appearance: 'light', accent: 'amber' }));

  expect(screen.getByText('light')).toBeTruthy();
  expect(document.documentElement.dataset.theme).toBe('light');
  expect(document.documentElement.dataset.accent).toBe('amber');
  expect(JSON.parse(localStorage.getItem(THEME_KEY)!).accent).toBe('amber');
  expect(save).not.toHaveBeenCalled();
  unmount();
  expect(stop).toHaveBeenCalledTimes(1);
});
