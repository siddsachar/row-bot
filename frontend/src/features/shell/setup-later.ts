/** "Set up later" for this window: Home stops opening Setup until next time. */
export const SETUP_LATER_KEY = 'row-bot:setup-later:v1';

export function setupDeferred(): boolean {
  try {
    return sessionStorage.getItem(SETUP_LATER_KEY) === '1';
  } catch {
    return false;
  }
}
