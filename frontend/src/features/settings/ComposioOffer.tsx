import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useRuntime } from '../../runtime';
import { clientError } from '../../api/errors';
import type { IntegrationSourceView } from '../../api/types';
import { Button } from '../../ui/primitives';
import { StatusLine } from './anatomy';
import { idPath } from '../apps/parts';

/** Composio's own way, as Apps lists it once the person turns Composio on. */
const COMPOSIO_WAY = 'mcp:composio:composio';

/**
 * A hosted broker offered where an account's own set-up is long (EC-B1):
 * labelled and secondary, under the account's guide. Nothing changes until
 * the person has read Composio's disclosure (the same words as Apps ›
 * Advanced › Catalogs) and turned it on; then Composio's page opens to
 * connect.
 */
export default function ComposioOffer({
  app,
  skips,
}: {
  /** The app Composio would connect, such as Gmail or Outlook. */
  app: string;
  /** The set-up it saves, such as "Google Cloud set-up". */
  skips: string;
}) {
  const { controller } = useRuntime();
  const navigate = useNavigate();
  const [source, setSource] = useState<IntegrationSourceView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const open = () => navigate(idPath('app', COMPOSIO_WAY));
  const ask = async () => {
    setBusy(true);
    setError('');
    try {
      const found = (await controller.integrationSources())?.items.find(
        (item) => item.id === 'composio',
      );
      if (!found?.opt_in) throw new Error('Composio isn’t available here.');
      if (found.opt_in.on) open();
      else setSource(found);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  };
  const turnOn = async () => {
    setBusy(true);
    setError('');
    try {
      await controller.setIntegrationSourceOptIn('composio', true);
      open();
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  };
  const optIn = source?.opt_in;
  return (
    <div className="composio-offer">
      {optIn && !optIn.on ? (
        <section
          className="catalog-disclosure"
          aria-label="Before you use Composio"
        >
          <p>{optIn.disclosure}</p>
          <ul className="catalog-links">
            {optIn.links.map((link) => (
              <li key={link.url}>
                <a href={link.url} target="_blank" rel="noreferrer">
                  {link.label}
                </a>
              </li>
            ))}
          </ul>
          <div className="button-row">
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => void turnOn()}
            >
              Turn on Composio
            </Button>
            <Button disabled={busy} onClick={() => setSource(null)}>
              Cancel
            </Button>
          </div>
        </section>
      ) : (
        // One sentence ending in its link: nothing is left on a line alone when it wraps.
        <p className="settings-status-line composio-offer-line">
          {`Or connect ${app} through Composio, a separate service, with no ${skips}. `}
          <Button
            className="settings-link"
            disabled={busy}
            onClick={() => void ask()}
          >
            Use Composio
          </Button>
        </p>
      )}
      {error && <StatusLine tone="danger">{error}</StatusLine>}
    </div>
  );
}
