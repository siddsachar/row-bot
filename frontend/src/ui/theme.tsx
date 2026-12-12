import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  bootstrapTheme,
  THEME_KEY,
  TOKENS,
  type ThemePreference,
} from './theme-model';

const ThemeContext = createContext<{
  preference: ThemePreference;
  update: (patch: Partial<ThemePreference>) => void;
} | null>(null);
function remember(preference: ThemePreference) {
  try {
    localStorage.setItem(THEME_KEY, JSON.stringify(preference));
  } catch {
    /* Session-only preference remains usable. */
  }
}

/**
 * The look, applied before the first paint from this browser's copy. With
 * ``saved`` (the server's, SB2) it follows the server, which keeps the
 * person's choice for every address and browser, and ``save`` keeps each
 * change there; a choice made before the server kept one is handed to it once.
 * ``follow`` hands it the look saved elsewhere (another window, or Row-Bot
 * from a chat), shown at once without saving it again; it returns its stop.
 */
export function ThemeProvider({
  children,
  saved,
  save,
  follow,
}: {
  children: ReactNode;
  saved?: ThemePreference | null;
  save?: (preference: ThemePreference) => Promise<unknown>;
  follow?: (show: (preference: ThemePreference) => void) => () => void;
}) {
  const [preference, setPreference] = useState(() =>
    bootstrapTheme(TOKENS, saved ?? undefined),
  );
  const preferenceRef = useRef(preference);
  preferenceRef.current = preference;
  const saveRef = useRef(save);
  saveRef.current = save;
  useEffect(() => {
    if (saved) remember(preferenceRef.current);
    else if (save && localStorage.getItem(THEME_KEY) !== null)
      void save(preferenceRef.current).catch(() => undefined);
    // Once, at start: later changes go through update.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(
    () =>
      follow?.((saved) => {
        const next = bootstrapTheme(TOKENS, saved);
        preferenceRef.current = next;
        remember(next);
        setPreference(next);
      }),
    // Once: the subscription lasts as long as the app.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  useEffect(() => {
    const scheme = matchMedia('(prefers-color-scheme: dark)');
    const transparency = matchMedia('(prefers-reduced-transparency: reduce)');
    const apply = () => {
      bootstrapTheme(TOKENS, preferenceRef.current);
    };
    const storage = (event: StorageEvent) => {
      if (event.key === THEME_KEY) {
        const next = bootstrapTheme(TOKENS);
        preferenceRef.current = next;
        setPreference(next);
      }
    };
    scheme.addEventListener('change', apply);
    transparency.addEventListener('change', apply);
    window.addEventListener('storage', storage);
    return () => {
      scheme.removeEventListener('change', apply);
      transparency.removeEventListener('change', apply);
      window.removeEventListener('storage', storage);
    };
  }, []);
  function update(patch: Partial<ThemePreference>) {
    const next = bootstrapTheme(TOKENS, {
      ...preference,
      ...patch,
      version: 1,
    });
    preferenceRef.current = next;
    remember(next);
    void saveRef.current?.(next).catch(() => undefined);
    setPreference(next);
  }
  return (
    <ThemeContext.Provider value={{ preference, update }}>
      {children}
    </ThemeContext.Provider>
  );
}
export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) throw new Error('ThemeProvider is required');
  return context;
}

/** The theme where a ThemeProvider exists (⌘K's appearance actions). */
export function useOptionalTheme() {
  return useContext(ThemeContext);
}

/** The theme actually applied ("light" or "dark"), following system changes. */
export function useResolvedTheme(): 'light' | 'dark' {
  const read = () =>
    document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  const [mode, setMode] = useState<'light' | 'dark'>(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setMode(read()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    });
    setMode(read());
    return () => observer.disconnect();
  }, []);
  return mode;
}
