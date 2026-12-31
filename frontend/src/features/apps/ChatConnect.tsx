import { MessageCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useRuntime } from '../../runtime';
import type { IntegrationDetail, TraceAppRef } from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import { Button, StatusDot } from '../../ui/primitives';
import { ConsentSheet, PlanProgress, usePlan } from './SetupFlow';
import {
  AppIcon,
  communityLine,
  idPath,
  outdated,
  placedName,
  Publisher,
  starting,
  statusOf,
  UpkeepChip,
} from './parts';

/** A read that failed is tried again after each of these waits; then the person's Try again does it. */
const READ_AGAIN = [1_000, 3_000, 8_000];
/** A read this slow offers the way on already, and still counts when it comes. */
const SLOW_READ = 5_000;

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
  const community = apps.length > 0 && apps.every((app) => app.community);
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
          : community
            ? `Row-Bot can do this with ${apps.length > 1 ? 'one of these community servers' : 'a community server'}.`
            : `Row-Bot can do this with ${apps.length > 1 ? 'one of these apps' : 'an app'}.`}
      </span>
      <ul className="chat-connect-apps">
        {apps.map((app) => (
          <SuggestedApp
            key={app.item_id}
            app={app}
            choice={apps.length > 1 || Boolean(app.community)}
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
  // Its details couldn't be read (yet): the card still offers a way on, never a name and nothing to press.
  const [unread, setUnread] = useState(false);
  // Row-Bot has no such app any more (removed): said so, with nothing to try again.
  const [gone, setGone] = useState(false);
  const [trying, setTrying] = useState(false);
  const [reads, setReads] = useState(0);
  const load = () => setReads((n) => n + 1);
  useEffect(() => {
    const abort = new AbortController();
    let again: ReturnType<typeof setTimeout> | undefined;
    const slow = setTimeout(() => setUnread(true), SLOW_READ);
    const read = (failed: number) =>
      void controller
        .integrationDetail({ item_id: itemId, revision: '' }, abort.signal)
        .then(
          (value) => {
            if (abort.signal.aborted) return;
            clearTimeout(slow);
            setDetail(value);
            setUnread(false);
            setGone(false);
            setTrying(false);
          },
          (reason) => {
            if (abort.signal.aborted) return;
            setGone(clientError(reason).code === 'not_found');
            setUnread(true);
            setTrying(false);
            if (failed < READ_AGAIN.length)
              again = setTimeout(() => read(failed + 1), READ_AGAIN[failed]);
          },
        );
    read(0);
    return () => {
      abort.abort();
      clearTimeout(slow);
      clearTimeout(again);
    };
  }, [controller, itemId, reads]);
  const entry = detail?.entry;
  // Still connecting: the card follows it to what comes next (Continue, or a sign-in).
  const waiting = Boolean(entry && starting(entry));
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(load, 2_000);
    return () => clearTimeout(timer);
  }, [waiting, detail]);
  const lost = unread && (!entry || waiting);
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
    else load();
  });
  const openPlan = detail?.plan?.plan_id ? detail.plan : null;
  useEffect(() => {
    // Its setup still runs or waits (a sign-in the person left, say): the card shows it again, with Stop.
    if (openPlan && !control.plan) void control.review(openPlan.intent);
  }, [openPlan?.plan_id]); // eslint-disable-line react-hooks/exhaustive-deps
  const status = entry ? statusOf(entry) : null;
  const ready = entry?.lifecycle === 'installed' && entry.readiness === 'ready';
  const action = entry?.next_action;
  // Offered for a change, ready but it only looks things up: the card allows changes (a sign-in made for
  // reads signs in once more). Offered to connect or turn on, a ready app continues the request.
  // Replaced by its vendor before it was usable here: the card leads to what replaces it, as its page does.
  const after = detail && outdated(detail) ? detail.about.successor : null;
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
              (app.community || app.publisher) && (
                <span className="app-publisher">
                  {app.community
                    ? communityLine(app.publisher, app.not_made_by)
                    : `by ${app.publisher}`}
                </span>
              )
            )}
            {entry && <UpkeepChip entry={entry} />}
            {lost && (
              <span>
                {gone
                  ? 'This app isn’t in Row-Bot any more.'
                  : 'Row-Bot couldn’t read this app just now.'}
              </span>
            )}
            {status && (
              <StatusDot tone={status[0]} label={status[1]} showLabel />
            )}
          </span>
        </span>
        <span className="transcript-card-actions">
          <Link
            className="button ghost"
            to={lost && gone ? '/settings/apps' : idPath('app', itemId)}
          >
            {lost ? (gone ? 'Open Apps' : 'Open in Apps') : 'Details'}
          </Link>
          {lost && gone ? null : lost ? (
            <Button
              variant={variant}
              disabled={trying}
              onClick={() => {
                setTrying(true);
                load();
              }}
            >
              {trying ? 'Trying…' : 'Try again'}
            </Button>
          ) : byHand ? (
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
          ) : after?.installed ? (
            <Link className={`button ${variant}`} to={idPath('app', after.id)}>
              {after.ready ? 'Open the current one' : 'Finish the new one'}
            </Link>
          ) : after && !control.plan ? (
            <Button
              variant={variant}
              disabled={control.busy}
              onClick={() => void control.review('switch', 'Switch')}
            >
              Switch
            </Button>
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
