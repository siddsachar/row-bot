/** "Set up later": Home stops opening Setup in this window, and in this browser from then on. */
export const SETUP_LATER_KEY = 'row-bot:setup-later:v1';

/** Remember it for this Row-Bot (*instance*), until it has a model. */
export function deferSetup(instance: string | undefined): void {
  try {
    sessionStorage.setItem(SETUP_LATER_KEY, '1');
    if (instance) localStorage.setItem(SETUP_LATER_KEY, instance);
  } catch {
    /* Private windows simply ask again next time. */
  }
}

export function setupDeferred(instance: string | undefined): boolean {
  try {
    return (
      sessionStorage.getItem(SETUP_LATER_KEY) === '1' ||
      (Boolean(instance) && localStorage.getItem(SETUP_LATER_KEY) === instance)
    );
  } catch {
    return false;
  }
}

/** A model was chosen: should it ever be gone, Home opens Setup again. */
export function setupDone(): void {
  try {
    localStorage.removeItem(SETUP_LATER_KEY);
  } catch {
    /* Nothing was remembered. */
  }
}
