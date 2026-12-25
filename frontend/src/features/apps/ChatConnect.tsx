import { MessageCircle } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useRuntime } from '../../runtime';
import type { IntegrationDetail, TraceAppRef } from '../../api/types';
import { usePlace } from '../../api/place';
import { Button, StatusDot } from '../../ui/primitives';
import { ConsentSheet, PlanProgress, usePlan } from './SetupFlow';
import { AppIcon, idPath, placedName, Publisher, statusOf } from './parts';

/**
 * The Connect card the agent leaves in a chat: apps from Row-Bot's own
 * catalog, each shown as the catalog knows it (never as the chat described
 * it). Connecting runs that app's normal consent sheet and plan right here;
 * nothing is installed until the person agrees. Once an app is ready,
 * Continue sends the request on in this chat.
 */
export default function ChatConnect({
  apps,
  onContinue,
}: {
  apps: TraceAppRef[];
  onContinue(): void;
}) {
  // A service with no app of its own: said first, so a community server is never taken for its.
  const without = apps[0]?.no_app_from;
  const alone = without && apps.every((app) => app.no_app_from === without);
  return (
    <div
      className="transcript-card chat-connect"
      data-kind="apps"
      role="group"
      aria-label="Apps to connect"
    >
      <span className="chat-connect-intro">
        {alone
          ? `${without} has no app of its own. ${apps.length > 1 ? 'These are community servers' : 'This is a community server'}, not made by ${without}.`
          : `Row-Bot can do this with ${apps.length > 1 ? 'one of these apps' : 'an app'}.`}
      </span>
      <ul className="chat-connect-apps">
        {apps.map((app) => (
          <SuggestedApp
            key={app.item_id}
            app={app}
            choice={apps.length > 1 || Boolean(app.no_app_from)}
            onContinue={onContinue}
          />
        ))}
      </ul>
    </div>
  );
}

function SuggestedApp({
  app,
  choice,
  onContinue,
}: {
  app: TraceAppRef;
  /** One of several, or a community server: it says what it does, and isn't pushed as the answer. */
  choice: boolean;
  onContinue(): void;
}) {
  const { controller } = useRuntime();
  const [itemId, setItemId] = useState(app.item_id);
  const [detail, setDetail] = useState<IntegrationDetail | null>(null);
  const load = useCallback(
    (signal?: AbortSignal) =>
      controller
        .integrationDetail({ item_id: itemId, revision: '' }, signal)
        .then(setDetail, () => undefined),
    [controller, itemId],
  );
  useEffect(() => {
    const abort = new AbortController();
    void load(abort.signal);
    return () => abort.abort();
  }, [load]);
  const entry = detail?.entry;
  const place = usePlace();
  // A channel by its own name ("Slack channel"): talking to Row-Bot from the app, beside connecting it.
  const channel = itemId.startsWith('builtin:channel:');
  const name = placedName(
    entry ? (channel ? entry.name : entry.app?.name || entry.name) : app.name,
    place,
  );
  const variant = choice ? 'secondary' : 'primary';
  const control = usePlan({ itemId, revision: '', name }, (plan) => {
    // Set up from the catalog: follow the app to what it became.
    if (plan.installed_id && plan.installed_id !== itemId)
      setItemId(plan.installed_id);
    else void load();
  });
  const status = entry ? statusOf(entry) : null;
  const ready = entry?.lifecycle === 'installed' && entry.readiness === 'ready';
  const action = entry?.next_action;
  // Offered for a change, ready but it only looks things up: the card allows changes (a sign-in made for
  // reads signs in once more). Offered to connect or turn on, a ready app continues the request.
  const access = ready && app.allow_changes ? detail?.about.access : null;
  const readsOnly =
    access &&
    (access.limited ||
      (access.preset === 'read_only' &&
        access.tools.some((tool) => tool.effect !== 'read_only')));
  // Its own app, but one Row-Bot can't set up by itself: its page and the custom connection, never a lookalike.
  const byHand =
    entry?.compatibility === 'unsupported' && entry.lifecycle === 'available';
  const label = `${name}${status ? `, ${status[1]}` : ''}`;
  return (
    <li className="chat-connect-app" aria-label={label}>
      <div className="chat-connect-row">
        <span className="chat-connect-icon">
          <AppIcon icon={entry?.icon ?? app.icon} size={32} />
          {channel && (
            <span className="chat-connect-badge" aria-hidden>
              <MessageCircle size={11} />
            </span>
          )}
        </span>
        <span className="chat-connect-text">
          <strong>{name}</strong>
          {choice && entry?.description && (
            <span className="chat-connect-about">{entry.description}</span>
          )}
          {byHand && (
            <span className="chat-connect-about">
              Row-Bot can’t set this up by itself. You can add it in Advanced.
            </span>
          )}
          <span className="app-card-meta">
            {entry ? (
              <Publisher entry={entry} />
            ) : (
              app.publisher && (
                <span className="app-publisher">by {app.publisher}</span>
              )
            )}
            {status && (
              <StatusDot tone={status[0]} label={status[1]} showLabel />
            )}
          </span>
        </span>
        <span className="transcript-card-actions">
          <Link className="button ghost" to={idPath('app', itemId)}>
            Details
          </Link>
          {byHand ? (
            <Link
              className={`button ${variant}`}
              to="/settings/apps/custom?edit=1"
            >
              Set up in Advanced
            </Link>
          ) : readsOnly ? (
            <Button
              variant="primary"
              disabled={control.busy || Boolean(control.plan)}
              onClick={() =>
                void control.apply('access', {
                  preset: 'ask',
                  tools_digest: access.tools_digest,
                  overrides: {},
                })
              }
            >
              Allow more
            </Button>
          ) : ready ? (
            <Button variant="primary" onClick={() => onContinue()}>
              Continue
            </Button>
          ) : action &&
            entry?.kind === 'builtin' &&
            !['none', 'try'].includes(action.kind) ? (
            // Part of Row-Bot: it is set up in its own settings.
            <Link
              className={`button ${variant}`}
              to={`${idPath('app', itemId)}&edit=1`}
            >
              {action.label}
            </Link>
          ) : action &&
            !['none', 'try'].includes(action.kind) &&
            !control.plan ? (
            <Button
              variant={variant}
              disabled={control.busy}
              onClick={() => void control.review('', action.label)}
            >
              {action.label}
            </Button>
          ) : null}
        </span>
      </div>
      {readsOnly && !control.plan && access.note && (
        <p className="settings-help">{access.note}</p>
      )}
      {control.error && <p role="alert">{control.error}</p>}
      <PlanProgress control={control} name={name} />
      <ConsentSheet control={control} name={name} cleanupOffered={false} />
    </li>
  );
}
