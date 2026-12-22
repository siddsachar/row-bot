import { detectShortcutPlatform } from './ui/format';

const SLOW_MS = 5_000;

/**
 * Opening usually takes a moment. When it doesn't, the page says what it may
 * be waiting for: on a Mac, Row-Bot can't go on until the person answers
 * macOS's question about the saved sign-ins, which can be behind the window.
 * Returns what to call once the workspace has answered.
 */
export function explainSlowStart(status: Element | null): () => void {
  const timer = setTimeout(() => {
    if (!status) return;
    const title = status.querySelector('strong');
    if (title) title.textContent = 'Still opening your workspace…';
    const why = document.createElement('p');
    why.style.cssText = 'margin: 0; max-width: 46ch; text-wrap: balance';
    why.textContent =
      detectShortcutPlatform() === 'mac'
        ? 'If macOS asks to let Row-Bot use its saved sign-ins (Keychain), answer it to go on. The question may be behind this window.'
        : 'This is taking longer than usual.';
    status.append(why);
  }, SLOW_MS);
  return () => clearTimeout(timer);
}
