import { FlaskConical } from 'lucide-react';
import { useClientSelector } from '../../runtime';
import { Hint } from '../../ui/primitives';

export const SANDBOX_TITLE = 'Sandbox · separate from your data';
export const SANDBOX_DETAIL =
  'This sandbox has its own chats, memory and files, and nothing in it changes your Row-Bot.';

/** How a sentence names one: "Invoice trial sandbox", but "Sandbox" or "Test sandbox" as they are. */
export function sandboxCalled(name: string): string {
  return /sandbox$/i.test(name.trim()) ? name : `${name} sandbox`;
}

/**
 * A sandbox's mark (5.3.1 B4): every window of a sandbox says so where the
 * sidebar shows what needs the person, so a demo or a trial is never taken
 * for the real thing; the rail shows its icon.
 */
export default function SandboxNotice({
  compact = false,
}: {
  compact?: boolean;
}) {
  const sandbox = useClientSelector(
    (state) => state.handshake?.sandbox === true,
  );
  if (!sandbox) return null;
  return (
    <Hint label={SANDBOX_DETAIL}>
      <p
        className={`nav-attention${compact ? ' is-compact button ghost icon-button icon-action icon-action-md' : ''}`}
        data-tone="warning"
        role="status"
        tabIndex={0}
        aria-label={`Sandbox. ${SANDBOX_DETAIL}`}
      >
        <FlaskConical size={compact ? 18 : 15} aria-hidden />
        {!compact && <span>{SANDBOX_TITLE}</span>}
      </p>
    </Hint>
  );
}
