/**
 * "Try Row-Bot on sample data" (X7): Home's Explore and the Setup Center offer
 * a sandbox on a made-up pack, so a new person can try anything before any of
 * their own data goes in. Shown only where sandboxes open on this computer.
 */
import { useState } from 'react';
import { X } from 'lucide-react';
import { useClientSelector } from '../../runtime';
import { Button, IconButton } from '../../ui/primitives';
import { TryInSandbox } from '../settings/TryInSandbox';

const HIDDEN_KEY = 'row-bot.home.sample-data-hidden.v1';

/** Home's offer was hidden on this device. */
export function sampleDataHidden(): boolean {
  try {
    return localStorage.getItem(HIDDEN_KEY) === '1';
  } catch {
    return false;
  }
}

export function hideSampleData(): void {
  try {
    localStorage.setItem(HIDDEN_KEY, '1');
  } catch {
    /* Without storage it is hidden until the page reloads. */
  }
}

/** Sandboxes open only on Row-Bot's own computer, and never inside a sandbox. */
export function sampleDataOffered(
  handshake: { sandbox?: boolean; place?: { kind: string } } | null | undefined,
): boolean {
  return (
    handshake?.sandbox === false && handshake.place?.kind === 'this_computer'
  );
}

export function useSampleDataOffered(): boolean {
  return useClientSelector((state) => sampleDataOffered(state.handshake));
}

export default function SampleDataOffer({ onHide }: { onHide?: () => void }) {
  const [trying, setTrying] = useState(false);
  return (
    <div
      className="overview-setup"
      role="region"
      aria-label="Try Row-Bot on sample data"
    >
      <span className="overview-row-text">
        <strong className="overview-row-title">
          Try Row-Bot on sample data
        </strong>
        <span className="overview-row-meta">
          A second Row-Bot on a made-up shop, charity, paperwork or code.
          Nothing of yours goes in.
        </span>
      </span>
      <Button className="small" onClick={() => setTrying(true)}>
        Try it
      </Button>
      {onHide && (
        <IconButton size="sm" label="Hide sample data" onClick={onHide}>
          <X size={15} aria-hidden />
        </IconButton>
      )}
      {trying && (
        <TryInSandbox open onOpenChange={(open) => !open && setTrying(false)} />
      )}
    </div>
  );
}
