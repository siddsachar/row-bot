import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, MoreHorizontal } from 'lucide-react';
import { useRuntime } from '../../runtime';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import type {
  AppRef,
  IntegrationDetail,
  IntegrationEntry,
  IntegrationWay,
  PlanInput,
} from '../../api/types';
import {
  Button,
  Disclosure,
  EmptyState,
  ErrorState,
  Field,
  Menu,
  Skeleton,
  StatusDot,
  Toggle,
  type MenuAction,
  type Tone,
} from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { SettingsGroup, StatusLine } from '../settings/anatomy';
import { APP_APPROVALS } from '../shell/approval-levels';
import { usePhone } from '../../ui/on-your-computer';
import { PhoneBack } from '../projects/PhoneProjects';
import { PhonePlace, PhonePlaceActions } from '../shell/PhonePlace';
import { useWorkspaceActions } from '../shell/workspace-actions';
import SkillPhrases from '../skills/SkillPhrases';
import AccessSheet, { ToolGroups } from './AccessSheet';
import { TryInSandbox, useSandboxesOpenHere } from '../settings/TryInSandbox';
import {
  canStop,
  ConsentSheet,
  hostOf,
  InputsForm,
  PlanProgress,
  UnconfirmedBanner,
  usePlan,
} from './SetupFlow';
import {
  AppIcon,
  appCatalog,
  asApp,
  attentionOrder,
  ended,
  outdated,
  idPath,
  ItemCard,
  placedName,
  Publisher,
  starting,
  statusOf,
  UPKEEP,
  UpkeepChip,
  useAppCatalog,
  useYourApps,
  yourItems,
} from './parts';

const WAYS: Record<string, string> = {
  built_in: 'Part of Row-Bot',
  hosted_sign_in: 'Hosted · Sign-in',
  api_key: 'Hosted · API key',
  hosted: 'Hosted',
};

/** How an account built into Row-Bot connects: none of them takes a key. */
const BUILT_IN_ACCOUNTS: Record<string, string> = {
  'builtin:account:github': 'your GitHub sign-in, the GitHub CLI or a token',
  'builtin:account:google': 'your own Google sign-in',
  'builtin:account:microsoft':
    "Row-Bot's Microsoft app, or your own if you'd rather register one",
  'builtin:account:x': 'your own X app and sign-in',
};

function builtInLine(id: string, name: string) {
  const how = BUILT_IN_ACCOUNTS[id] ?? `your own ${name} sign-in or key`;
  return `Part of Row-Bot: it works through ${how}.`;
}

function WayText({ way, purpose }: { way: IntegrationWay; purpose?: string }) {
  const place = usePlace();
  return (
    <span className="app-way-text">
      <strong>{way.name}</strong>
      <small>
        {[
          purpose ?? '',
          way.method === 'local'
            ? `Runs on ${place.name}`
            : (WAYS[way.method] ?? ''),
          {
            official: `Official · by ${way.publisher}`,
            reviewed: `Reviewed · ${way.publisher}`,
            community: `Community · ${way.publisher}`,
            built_in: '',
          }[
            way.label ??
              (way.method === 'built_in'
                ? 'built_in'
                : way.verified
                  ? 'official'
                  : 'community')
          ],
          way.upkeep ? UPKEEP[way.upkeep.state] : '',
          way.recommended ? 'Recommended' : '',
          way.supported ? '' : 'Not available yet',
        ]
          .filter(Boolean)
          .join(' · ')}
      </small>
    </span>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * A server that is no longer kept up says so and what replaces it. Switch asks first, sets the new one up, and
 * removes this one only once that works; nothing moves by itself.
 */
function UpkeepNotice({
  detail,
  busy,
  leads,
  onSwitch,
}: {
  detail: IntegrationDetail;
  busy: boolean;
  leads: boolean;
  onSwitch: () => void;
}) {
  const { entry, about } = detail;
  if (!entry.upkeep) return null;
  const { state, note, since, no_fixes: noFixes } = entry.upkeep;
  const date = since
    ? new Date(since).toLocaleDateString(undefined, {
        month: 'long',
        year: 'numeric',
        timeZone: 'UTC',
      })
    : '';
  const next = about.successor;
  const mine = entry.lifecycle !== 'available';
  return (
    <div
      className="app-banner"
      data-tone={ended(entry) ? 'warning' : undefined}
      role="note"
    >
      <span>
        <strong>
          {UPKEEP[state]}
          {date ? ` since ${date}` : ''}.
        </strong>{' '}
        {note}
        {noFixes ? ' It gets no more security fixes.' : ''}
        {mine && next?.ready
          ? ' You already set up the one that replaces it, so you can remove this one.'
          : mine && next?.installed
            ? ' The one that replaces it isn’t finished yet, so keep this one until it is.'
            : ''}
      </span>
      {next && mine && !next.installed ? (
        <Button
          variant={leads ? 'primary' : 'secondary'}
          disabled={busy}
          onClick={onSwitch}
        >
          Switch
        </Button>
      ) : next ? (
        <Link className="button" to={idPath('app', next.id)}>
          {mine && next.installed && !next.ready
            ? 'Finish the new one'
            : 'Open the current one'}
        </Link>
      ) : null}
    </div>
  );
}

/** A setting as it is now: Yes/No for a switch, and a key only as saved or not. */
function settingValue(input: PlanInput) {
  if (input.secret)
    return input.saved ? 'Saved in your system keychain' : 'Not added yet';
  if (input.format === 'boolean')
    return { true: 'Yes', false: 'No' }[input.default] ?? 'Not set';
  // A choice reads as its list calls it ("EU"), not as the address part it stands for.
  const named = input.choice_labels?.[input.choices.indexOf(input.default)];
  return named || input.default || 'Not set';
}

/** The chat command for a skill, as the composer names it. */
function slashOf(name: string) {
  return (
    '/' +
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '')
  );
}

/** `/settings/apps/notion` names an app: open what is installed, else its best catalog entry. */
function useItemId(kind: 'app' | 'skill', param: string) {
  const { controller } = useRuntime();
  const [found, setFound] = useState(() =>
    param.includes(':') ? param : kind === 'skill' ? `skill:${param}` : '',
  );
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    if (param.includes(':') || kind === 'skill') return;
    let alive = true;
    void (async () => {
      const app = (await appCatalog(controller)).get(param);
      const installed = await controller.integrationItems({
        scope: 'installed',
        kind: 'app',
      });
      const pick = (items: IntegrationEntry[]) =>
        items.find((item) => item.app?.id === param);
      let entry = pick(installed.items);
      let revision = '';
      if (!entry && app) {
        const page = await controller.integrationItems({
          scope: 'catalog',
          kind: 'app',
          query: app.name,
        });
        entry = pick(page.items);
        revision = page.revision;
      }
      if (!alive) return;
      if (entry) setFound(entry.id + (revision ? `\n${revision}` : ''));
      else setMissing(true);
    })().catch(() => alive && setMissing(true));
    return () => {
      alive = false;
    };
  }, [controller, kind, param]);
  return { found, missing };
}

/** What a skill's page says about the app it works with (`ways`: yours for that app, null until read). */
function appLine(
  app: string,
  ways: IntegrationEntry[] | null,
): [Tone | undefined, string] {
  if (ways === null) return [undefined, `Works with ${app}.`];
  if (
    ways.some(
      (way) => way.lifecycle === 'installed' && way.readiness === 'ready',
    )
  )
    return ['success', `Works with ${app}, which is connected.`];
  const first = [...ways].sort(
    (a, b) => attentionOrder(a) - attentionOrder(b),
  )[0];
  const status = first ? statusOf(first) : null;
  return status
    ? [status[0], `Works with ${app}, which isn't ready (${status[1]}).`]
    : [undefined, `Works with ${app}, which isn't connected yet.`];
}

/** The skills made for an app: yours first (with their status), then the catalog's; local data only. */
function useAppSkills(app: AppRef | null) {
  const { controller } = useRuntime();
  const [found, setFound] = useState<{
    items: IntegrationEntry[];
    revision: string;
  }>({ items: [], revision: '' });
  const id = app?.id ?? '';
  const name = app?.name ?? '';
  useEffect(() => {
    if (!id) return;
    const abort = new AbortController();
    const ours = (entry: IntegrationEntry) =>
      entry.kind === 'skill' && entry.app?.id === id;
    const read = async () => {
      // A skill made for an app is found by the app's name.
      const listed = controller.integrationItems(
        { scope: 'catalog', kind: 'skill', query: name },
        abort.signal,
      );
      return Promise.all([
        yourItems(controller, 'skill', abort.signal),
        listed,
      ]);
    };
    read().then(
      ([installed, listed]) => {
        if (abort.signal.aborted) return;
        const mine = installed
          .flatMap((item) => [item, ...item.children])
          .filter(ours);
        const more = listed.items.filter(
          (entry) => ours(entry) && !entry.installed,
        );
        setFound({
          items: [...mine, ...more].slice(0, 8),
          revision: listed.revision,
        });
      },
      () => undefined, // Only a list beside the page: the page itself stays as it is.
    );
    return () => abort.abort();
  }, [controller, id, name]);
  return found;
}

/** What the service let its sign-in do, by name; what it asked for and wasn't given can be asked for again. */
function SignInPermissions({
  permissions,
  busy,
  onSignIn,
}: {
  permissions: NonNullable<IntegrationDetail['about']['permissions']>;
  busy: boolean;
  onSignIn: () => void;
}) {
  const { allowed, not_allowed: missing, needed } = permissions;
  const listed = missing.slice(0, 3).map((item) => item.label);
  const rest = missing.length - listed.length;
  const list = (summary: string, items: typeof allowed) =>
    items.length > 0 && (
      <Disclosure summary={summary} meta={String(items.length)}>
        <ul className="access-tools">
          {items.map((item) => (
            <li key={item.name}>
              <strong>{item.label}</strong>
            </li>
          ))}
        </ul>
      </Disclosure>
    );
  return (
    <>
      {missing.length > 0 && (
        <StatusLine
          tone={needed === false ? 'neutral' : 'warning'}
          action={
            <Button
              className="settings-link"
              disabled={busy}
              onClick={onSignIn}
            >
              Sign in again to allow more
            </Button>
          }
        >
          Not allowed: {listed.join(', ')}
          {rest > 0 ? ` and ${rest} more` : ''}
        </StatusLine>
      )}
      <div className="access-groups">
        {list('Allowed when you signed in', allowed)}
        {rest > 0 && list('Not allowed', missing)}
      </div>
    </>
  );
}

/** An app that shows views in chat: they show unless switched off here (or for every app in Advanced). */
function ViewsSwitch({
  itemId,
  views,
}: {
  itemId: string;
  views: { on: boolean; everywhere: boolean };
}) {
  const { controller } = useRuntime();
  const [on, setOn] = useState(views.on);
  const [error, setError] = useState('');
  const change = async (next: boolean) => {
    setError('');
    try {
      const saved = await controller.setAppViewAppSetting({
        item_id: itemId,
        enabled: next,
      });
      setOn(saved.enabled !== false && (saved.apps?.[itemId] ?? next));
    } catch (cause) {
      setError(clientError(cause).message);
    }
  };
  return (
    <div className="app-section">
      <Field
        label="Show views in chat"
        hint={
          views.everywhere
            ? 'Its results can open as an interactive view. A view runs apart from Row-Bot, and what it changes needs approval as in the chat.'
            : 'App views are off for every app in Apps › Advanced.'
        }
        layout="row"
      >
        <Toggle
          label="Show views in chat"
          checked={on}
          disabled={!views.everywhere}
          onChange={(event) => void change(event.target.checked)}
        />
      </Field>
      {error && <StatusLine tone="danger">{error}</StatusLine>}
    </div>
  );
}

/** Where an app runs. A server at an address with no publisher behind it (this computer's, or a bare address on the
 *  person's network) is never called its publisher's. */
function runsAt(about: IntegrationDetail['about'], placeName: string) {
  const host = about.destination ? hostOf(about.destination) : '';
  const bare = host.replace(/:\d+$/, '');
  if (
    about.runs_locally ||
    /^(?:localhost|\[::1\]|127(?:\.\d+){3})$/.test(bare)
  )
    return `On ${placeName}`;
  return /^\[|^\d+(?:\.\d+){3}$|^[^.\s]+$|\.(?:local|lan|home|internal)$/.test(
    bare,
  )
    ? `At ${host}`
    : 'Hosted by its publisher';
}

export default function ItemPage({
  kind,
  param,
}: {
  kind: 'app' | 'skill';
  param: string;
}) {
  const { found, missing } = useItemId(kind, param);
  const [search] = useSearchParams();
  const [itemId, resolvedRevision = ''] = found.split('\n');
  const back = kind === 'skill' ? '/settings/skills' : '/settings/apps';
  if (missing)
    return (
      <EmptyState
        title="This app isn't available"
        action={
          <Link className="button" to={back}>
            Browse apps
          </Link>
        }
      >
        Search for it by name, or add it from a link.
      </EmptyState>
    );
  if (!itemId) return <Skeleton label="Opening app" />;
  return (
    <Detail
      key={itemId}
      kind={kind}
      itemId={itemId}
      revision={search.get('r') ?? resolvedRevision}
      back={back}
    />
  );
}

/** An item's last change hasn't finished: Retry checks it again. */
const RECOVERING = [
  'change_unconfirmed',
  'configuration_recovery',
  'change_in_progress',
];

function Detail({
  kind,
  itemId,
  revision,
  back,
}: {
  kind: 'app' | 'skill';
  itemId: string;
  revision: string;
  back: string;
}) {
  const { controller } = useRuntime();
  const navigate = useNavigate();
  const workspace = useWorkspaceActions();
  const phone = usePhone();
  const catalog = useAppCatalog();
  const heading = useRef<HTMLHeadingElement>(null);
  const [detail, setDetail] = useState<IntegrationDetail | null>(null);
  const [error, setError] = useState('');
  const [changing, setChanging] = useState(false);
  // "Try in a sandbox" (X1): its sheet is open; offered only on Row-Bot's own computer.
  const [trying, setTrying] = useState(false);
  const sandboxesHere = useSandboxesOpenHere();
  const [editing, setEditing] = useState(false);
  // Opened from Home's "Needs you" with ?fix=1: the fix starts once, here.
  const [search, setSearch] = useSearchParams();
  const fixing = useRef(search.get('fix') === '1');
  const [settling, setSettling] = useState(false);
  // Retry checked the last change again and it hasn't finished yet: say so, rather than look unchanged.
  const [still, setStill] = useState(false);
  const [stopping, setStopping] = useState(false);
  const load = useCallback(
    (signal?: AbortSignal) =>
      controller.integrationDetail({ item_id: itemId, revision }, signal).then(
        (value) => {
          setDetail(value);
          setError('');
        },
        (cause) => {
          if (!signal?.aborted) setError(clientError(cause).message);
        },
      ),
    [controller, itemId, revision],
  );
  useEffect(() => {
    const abort = new AbortController();
    void load(abort.signal);
    return () => abort.abort();
  }, [load]);
  const settle = async () => {
    setSettling(true);
    try {
      const settled = await controller.settleIntegration({ item_id: itemId });
      setDetail(settled);
      setStill(settled.entry.blockers.some((b) => RECOVERING.includes(b.code)));
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setSettling(false);
    }
  };
  // Row-Bot is starting it (when it opens, say) and checks its files first: how far it is, kept up to date.
  const checking = detail?.entry.blockers.find(
    (b) => b.code === 'checking_files',
  )?.message;
  const waiting = Boolean(detail && starting(detail.entry));
  useEffect(() => {
    if (!waiting) return;
    const abort = new AbortController();
    const timer = setInterval(() => void load(abort.signal), 1000);
    return () => {
      clearInterval(timer);
      abort.abort();
    };
  }, [waiting, load]);
  const stopChecking = async () => {
    setStopping(true);
    try {
      setDetail(await controller.stopIntegration({ item_id: itemId }));
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setStopping(false);
    }
  };
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, [Boolean(detail)]); // eslint-disable-line react-hooks/exhaustive-deps
  const entry = detail?.entry;
  const place = usePlace();
  // An account built into Row-Bot is how you connect its app: its page is the app's ("GitHub", not "GitHub
  // account"). Channels and key tools keep their own names: Telegram the channel is not Telegram the app.
  const named =
    entry &&
    (asApp(entry) || entry.id.startsWith('builtin:account:')) &&
    entry.app?.name;
  const name = entry ? placedName(named || entry.name, place) : '';
  // One app, its ways and its skills: which of them are yours, and the skills made for it.
  const yours = useYourApps(Boolean(entry?.app));
  const appSkills = useAppSkills(
    entry && entry.kind !== 'skill' ? entry.app : null,
  );
  /** Follow to what a stopped plan saved, if it still opens (a Remove may have deleted it since). */
  const followSaved = (installed: string) =>
    controller.integrationDetail({ item_id: installed, revision: '' }).then(
      () => navigate(idPath(kind, installed), { replace: true }),
      () => void load(),
    );
  const control = usePlan(
    { itemId, revision, name },
    (plan) => {
      // Set up from a catalog entry: follow it to the installed item; removed: back to the library.
      const installed = plan.installed_id;
      if (plan.state === 'completed' && plan.intent === 'remove')
        navigate(back, { replace: true });
      else if (plan.state === 'completed' && installed && installed !== itemId)
        navigate(idPath(kind, installed), { replace: true });
      else if (plan.state === 'cancelled' && installed && installed !== itemId)
        void followSaved(installed);
      else void load();
    },
    (plan) => {
      // Added, then it failed to start: Close shows what was added and why it needs attention, not Add again.
      const installed = plan.installed_id;
      if (plan.state === 'failed' && installed && installed !== itemId)
        void followSaved(installed);
    },
  );
  const openPlan = detail?.plan?.plan_id ? detail.plan : null;
  useEffect(() => {
    // An unfinished plan for this item (from another visit or device) shows its progress.
    if (openPlan && !control.plan) void control.review(openPlan.intent);
  }, [openPlan?.plan_id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!fixing.current || !detail) return;
    fixing.current = false;
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete('fix');
        return next;
      },
      { replace: true },
    );
    const fix = detail.entry.next_action;
    if (['none', 'try', 'delete_data', 'retry'].includes(fix.kind)) return;
    if (detail.entry.kind === 'builtin') {
      navigate(`${idPath(kind, detail.entry.id)}&edit=1`, { replace: true });
      return;
    }
    if (!control.plan && (!detail.plan || detail.plan.supported))
      void control.review('', fix.label);
  }, [detail]); // eslint-disable-line react-hooks/exhaustive-deps
  // A built-in way not set up yet (Google, a channel, a key tool) has little
  // to show here: when it is the only way, it opens straight into its setup,
  // whose Back returns to the library (audit, Apps).
  useEffect(() => {
    const entry = detail?.entry;
    if (!entry || entry.kind !== 'builtin' || entry.installed) return;
    if (search.get('fix') === '1') return;
    // With another way to choose (Tavily's hosted server), the page stays.
    if ((detail.about.ways ?? []).filter((way) => way.supported).length > 1)
      return;
    navigate(`${idPath(kind, entry.id)}&edit=1`, {
      replace: true,
      state: { back: kind === 'app' ? '/settings/apps' : '/settings/skills' },
    });
  }, [detail?.entry.id, detail?.entry.installed]); // eslint-disable-line react-hooks/exhaustive-deps
  if (error && !detail)
    return (
      <ErrorState
        title="Couldn't open this"
        action={<Button onClick={() => void load()}>Retry</Button>}
      >
        {error}
      </ErrorState>
    );
  if (!detail || !entry) return <Skeleton label="Opening details" />;
  const about = detail.about;
  const app = entry.app ? catalog.get(entry.app.id) : undefined;
  // An app you can both chat through and let Row-Bot work in says which way is which.
  const isChannel = (way: IntegrationWay) =>
    way.id.startsWith('builtin:channel:');
  const purposeOf = (way: IntegrationWay) =>
    !entry.app || !(about.ways ?? []).some(isChannel)
      ? undefined
      : isChannel(way)
        ? `Chat with Row-Bot from ${entry.app.name}`
        : `Row-Bot works in ${entry.app.name} for you`;
  const others = (about.ways ?? []).filter((way) => way.id !== entry.id);
  // The app its note points to ("For your mail and calendar, use Outlook").
  const seeAlso = app?.see_also ? catalog.get(app.see_also) : undefined;
  // An account says whether you're signed in, and as whom: "Ready" would say neither. A saved sign-in or token that
  // was never checked says so, as in the account's own settings.
  const account = entry.id.startsWith('builtin:account:');
  const listed = statusOf(entry);
  const status: [Tone, string] | null = !account
    ? listed
    : !entry.installed
      ? ['neutral', 'Not signed in']
      : listed?.[1] === 'Ready' && entry.account_unchecked
        ? ['info', 'Not checked yet']
        : listed?.[1] === 'Ready'
          ? [
              'success',
              entry.account_label
                ? `Signed in as ${entry.account_label}`
                : 'Signed in',
            ]
          : // A sign-in that stopped working: the same words as the account's own settings.
            entry.readiness === 'needs_sign_in'
            ? ['warning', 'Sign-in expired']
            : listed;
  const action = entry.next_action;
  const recovering = entry.blockers.some((b) => RECOVERING.includes(b.code));
  // Still at it (connecting, signing in), or a change whose end Row-Bot can't tell.
  const unconfirmed = entry.blockers.some(
    (b) => b.code !== 'change_in_progress' && RECOVERING.includes(b.code),
  );
  // What Fix fixes, in words: never a lone Fix button (B349).
  const blocking = entry.blockers.find(
    (b) => b.severity === 'blocking' && b.message,
  )?.message;
  // Its plan can say the same (a package that can't be read), below.
  const reason =
    action.kind === 'fix' && blocking !== detail.plan?.unsupported_reason
      ? blocking
      : undefined;
  const tryIt = () => {
    const prompt =
      entry.kind === 'skill'
        ? `${slashOf(entry.name)} `
        : `${app?.example_prompts[0] ?? `Use ${name} to `}`;
    workspace?.newChat?.(prompt);
  };
  // A built-in way (an account, a channel, a key tool) is set up and changed in
  // its own settings, scoped to it here: Row-Bot runs no plan for it.
  const builtIn = entry.kind === 'builtin';
  const ownSettings = `${idPath(kind, entry.id)}&edit=1`;
  const start = () => {
    if (action.kind === 'try') tryIt();
    else if (builtIn)
      navigate(
        account && !entry.installed ? `${ownSettings}&sign_in=1` : ownSettings,
      );
    else if (action.kind === 'delete_data') void control.review('remove');
    else void control.review('', action.label);
  };
  const refused =
    detail.plan && !detail.plan.supported && !detail.plan.plan_id
      ? detail.plan.unsupported_reason
      : undefined;
  // Finishing what its vendor replaced is still there, in the menu: the page leads to what replaces it.
  const old = outdated(detail);
  const usable = refused === undefined && !recovering && !control.plan;
  const primary =
    action.kind !== 'none' && usable && !old ? (
      <Button
        // Adding what is no longer kept up is a choice, not what the page leads to.
        variant={
          entry.lifecycle === 'available' && ended(entry)
            ? 'secondary'
            : 'primary'
        }
        aria-disabled={control.busy}
        onClick={() => !control.busy && start()}
      >
        {action.label}
      </Button>
    ) : null;
  const menu: MenuAction[] = [];
  if (old && usable && !control.busy)
    menu.push({ label: action.label, onSelect: start });
  // While its setup runs or waits for them, the person can stop it here too; its other changes come after.
  const settingUp = ['running', 'paused'].includes(control.plan?.state ?? '');
  if (canStop(control.plan) && !control.busy)
    menu.push({ label: 'Stop', onSelect: () => void control.cancel() });
  if (!settingUp && about.actions.includes('turn_off'))
    menu.push({
      label: 'Turn off',
      onSelect: () => void control.review('turn_off'),
    });
  if (!settingUp && about.actions.includes('update'))
    menu.push({
      label: 'Check for updates',
      onSelect: () => void control.review('update'),
    });
  if (builtIn && entry.installed)
    menu.push({
      label: 'Open its settings',
      onSelect: () => navigate(ownSettings),
    });
  else if (entry.installed && (entry.kind !== 'mcp' || !entry.parent_id))
    menu.push({
      label: 'Advanced settings',
      onSelect: () => {
        const path = idPath(kind, entry.id);
        navigate(`${path}${path.includes('?') ? '&' : '?'}edit=1`);
      },
    });
  // The person's own skills and connected MCP servers can be tried in a sandbox (X1).
  const tryable =
    sandboxesHere &&
    entry.installed &&
    (entry.kind === 'skill' || (entry.kind === 'mcp' && !entry.parent_id));
  if (tryable)
    menu.push({
      label: 'Try in a sandbox…',
      onSelect: () => setTrying(true),
    });
  // Remove takes the place of a setup that waits (U71); one still running is stopped first.
  if (control.plan?.state !== 'running' && about.actions.includes('remove'))
    menu.push({
      label: 'Remove…',
      danger: true,
      onSelect: () => void control.review('remove'),
    });
  const files = about.files;
  const scripts = files.filter((file) => file.executable).length;
  const settings = about.settings ?? [];
  // A skill made for an app says which, whether it is connected here, and opens it.
  const worksWith = entry.kind === 'skill' ? entry.app : null;
  const appWays =
    worksWith && yours
      ? yours.filter(
          (item) =>
            item.app?.id === worksWith.id && item.lifecycle !== 'data_retained',
        )
      : null;
  const appState = worksWith ? appLine(worksWith.name, appWays) : null;
  // A package's own skills are under Included already.
  const skillsFor = appSkills.items.filter(
    (skill) => skill.parent_id !== entry.id,
  );
  const more = menu.length > 0 && (
    <Menu
      label={`More for ${name}`}
      actions={menu}
      iconOnly
      variant="ghost"
      className={phone ? 'icon-action icon-action-sm' : undefined}
    >
      <MoreHorizontal size={phone ? 20 : 18} aria-hidden />
    </Menu>
  );
  return (
    <article className="app-detail stack" aria-labelledby="app-detail-title">
      {phone ? (
        <>
          <PhonePlace back={<PhoneBack to={back} />}>
            <h1 id="app-detail-title" ref={heading} tabIndex={-1}>
              {name}
            </h1>
          </PhonePlace>
          <PhonePlaceActions>{more}</PhonePlaceActions>
        </>
      ) : (
        <Link className="settings-link app-back" to={back}>
          <ArrowLeft size={14} aria-hidden />{' '}
          {kind === 'skill' ? 'Skills' : 'Apps'}
        </Link>
      )}
      <header className="app-detail-header">
        <AppIcon icon={entry.icon} size={phone ? 40 : 56} />
        <div className="app-detail-title">
          {!phone && (
            <h3 id="app-detail-title" ref={heading} tabIndex={-1}>
              {name}
            </h3>
          )}
          <span className="app-card-meta">
            {/* An account's overview says it's part of Row-Bot: no "Built in" chip as well. */}
            {!account && <Publisher entry={entry} />}
            <UpkeepChip entry={entry} />
            {status && (
              <StatusDot tone={status[0]} label={status[1]} showLabel />
            )}
          </span>
        </div>
        <div className="app-detail-actions">
          {primary}
          {!phone && more}
        </div>
      </header>
      {about.package && (
        <p className="settings-help">
          Installed as part of{' '}
          <Link to={idPath('app', entry.parent_id ?? '')}>{about.package}</Link>
          .
        </p>
      )}
      {!recovering && !control.plan && (
        <UpkeepNotice
          detail={detail}
          busy={control.busy}
          leads={old}
          onSwitch={() => void control.review('switch', 'Switch')}
        />
      )}
      {recovering && !control.plan && unconfirmed && (
        <UnconfirmedBanner
          name={name}
          still={still}
          busy={settling || control.busy}
          onRetry={() => void settle()}
          onSetUpAgain={
            entry.kind === 'mcp' ? () => void control.setUpAgain() : undefined
          }
        />
      )}
      {checking && !control.plan && (
        <div className="app-banner" role="status" aria-live="off">
          <span>{checking}</span>
          <Button disabled={stopping} onClick={() => void stopChecking()}>
            {stopping ? 'Stopping…' : 'Stop'}
          </Button>
        </div>
      )}
      {recovering && !checking && !control.plan && !unconfirmed && (
        <div className="app-banner" role="status">
          <span>
            {still
              ? 'Still finishing your last change. Try again in a minute.'
              : 'Finishing your last change…'}
          </span>
          <Button disabled={settling} onClick={() => void settle()}>
            Retry
          </Button>
        </div>
      )}
      {!recovering &&
        !control.plan &&
        !builtIn &&
        entry.installed &&
        action.kind === 'continue_setup' && (
          <p className="settings-help" role="status">
            {/* What is left, in words: never a stop with no reason (G33). What was replaced is not worth finishing. */}
            Setup isn’t finished yet.
            {!old &&
              `${blocking ? ` ${blocking}` : ''} Anything already done is kept.`}
          </p>
        )}
      {!recovering && !control.plan && reason && (
        <p className="settings-help" role="status">
          {reason}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {refused !== undefined && (
        <p className="settings-help" role="status">
          {refused}
        </p>
      )}
      {control.error && <p role="alert">{control.error}</p>}
      {control.notice && (
        <p className="settings-help" role="status">
          {control.notice}
        </p>
      )}
      <PlanProgress control={control} name={name} />
      <SettingsGroup title="Overview">
        <div className="app-section">
          <p>{(asApp(entry) && app?.summary) || entry.description}</p>
          {asApp(entry) && app?.note && (
            <p className="settings-help">
              {app.note}
              {seeAlso && (
                <>
                  {' '}
                  <Link
                    className="settings-link"
                    to={`/settings/apps/${seeAlso.id}`}
                  >
                    Open {seeAlso.name}
                  </Link>
                </>
              )}
            </p>
          )}
          {entry.kind === 'skill' ? (
            <p>
              Use it in chat with <code>{slashOf(entry.name)}</code>
              {entry.installed ? '' : ' once added'}.
            </p>
          ) : app?.example_prompts.length &&
            (!builtIn || action.kind === 'try') ? (
            <ul className="app-prompts" aria-label="Things to ask">
              {app.example_prompts.slice(0, 3).map((prompt) => (
                <li key={prompt}>“{prompt}”</li>
              ))}
            </ul>
          ) : null}
          {worksWith && appState && (
            <StatusLine
              tone={appState[0]}
              action={
                <Link
                  className="settings-link"
                  to={`/settings/apps/${worksWith.id}`}
                >
                  {appWays?.length === 0 ? 'Connect' : 'Open'} {worksWith.name}
                </Link>
              }
            >
              {appState[1]}
            </StatusLine>
          )}
          {/* Nothing goes anywhere for one Row-Bot can't set up. */}
          {(refused === undefined || entry.installed) && (
            <StatusLine>
              {entry.kind === 'skill'
                ? `Instructions stay ${place.on}.`
                : builtIn
                  ? builtInLine(entry.id, entry.app?.name || name)
                  : about.destination
                    ? `What you ask goes to ${hostOf(about.destination)}.`
                    : about.runs_locally
                      ? `Runs ${place.on}.`
                      : 'Hosted by its publisher.'}
            </StatusLine>
          )}
        </div>
      </SettingsGroup>
      {about.access && !about.access.tools.length && (
        <SettingsGroup title="Access">
          <div className="app-section">
            <p className="settings-help">
              What it can do shows here once Row-Bot has connected to it.
            </p>
          </div>
        </SettingsGroup>
      )}
      {about.access && about.access.tools.length > 0 && (
        <SettingsGroup title="Access">
          <div className="app-section">
            <StatusLine
              action={
                <Button
                  className="settings-link"
                  onClick={() => setChanging(true)}
                >
                  Choose
                </Button>
              }
            >
              {about.access.tools.filter((tool) => tool.state !== 'off').length}{' '}
              of {about.access.tools.length} actions on ·{' '}
              {
                {
                  read_only: 'Read only',
                  ask: 'Ask before changes',
                  full: 'Full access',
                  custom: 'Custom',
                }[about.access.preset]
              }
            </StatusLine>
            {about.access.note && (
              <p className="settings-help">{about.access.note}</p>
            )}
            {about.access.preset !== 'read_only' && (
              <p className="settings-help">{APP_APPROVALS}</p>
            )}
            <ToolGroups tools={about.access.tools} />
            {about.permissions && (
              <SignInPermissions
                permissions={about.permissions}
                busy={control.busy || Boolean(control.plan)}
                onSignIn={() => void control.apply('sign_in', {})}
              />
            )}
          </div>
          <AccessSheet
            open={changing}
            name={name}
            access={about.access}
            change
            busy={control.busy}
            onCancel={() => setChanging(false)}
            onAllow={(choice) => {
              setChanging(false);
              void control.apply('access', choice);
            }}
          />
        </SettingsGroup>
      )}
      {entry.kind === 'skill' && entry.installed && (
        <SettingsGroup title="Settings">
          <div className="app-section">
            <p>
              {entry.lifecycle === 'off'
                ? 'Turned off: chats don’t use it.'
                : 'Available in every chat without a profile.'}{' '}
              {about.profiles.length
                ? `Also in these agent profiles: ${about.profiles.join(', ')}.`
                : 'No agent profile includes it yet.'}
            </p>
            {/* A skill that came with an app has no words of its own to run it. */}
            {entry.id.startsWith('skill:') && (
              <SkillPhrases skillId={entry.id.replace(/^skill:/, '')} />
            )}
            {files.length > 0 && (
              <Disclosure
                summary="What's inside"
                meta={`${files.length} file${files.length === 1 ? '' : 's'}${scripts ? ` · ${scripts} script${scripts > 1 ? 's' : ''}` : ''}`}
              >
                {scripts > 0 && (
                  <p className="settings-help">
                    Scripts never run when you add a skill. If Row-Bot runs one
                    later, your approval rules apply.
                  </p>
                )}
                <ul className="app-files">
                  {files.map((file) => (
                    <li key={file.path}>
                      <code>{file.path}</code>
                      {file.executable && (
                        <span className="app-chip">Script</span>
                      )}
                    </li>
                  ))}
                </ul>
              </Disclosure>
            )}
          </div>
        </SettingsGroup>
      )}
      {builtIn && entry.installed && (
        <SettingsGroup title="Settings">
          <StatusLine
            action={
              <Link className="settings-link" to={ownSettings}>
                Open
              </Link>
            }
          >
            {`Change how ${name} works in its own settings.`}
          </StatusLine>
        </SettingsGroup>
      )}
      {entry.kind !== 'skill' && !builtIn && entry.installed && (
        <SettingsGroup title="Settings">
          {settings.length > 0 && (
            <StatusLine
              action={
                <Button
                  className="settings-link"
                  disabled={Boolean(control.plan) || control.busy}
                  onClick={() => setEditing(true)}
                >
                  Change settings
                </Button>
              }
            >
              {settings.some((input) => input.secret)
                ? 'Keys are never shown once saved.'
                : 'What this app is set to now.'}
            </StatusLine>
          )}
          <dl className="app-facts-list">
            {entry.account_label && (
              <Fact label="Account">{entry.account_label}</Fact>
            )}
            {(about.signs_in ||
              (about.saved_key && !settings.some((s) => s.secret))) && (
              <Fact label={about.signs_in ? 'Sign-in' : 'Key'}>
                {!about.signed_in
                  ? 'Not added yet'
                  : about.access?.limited
                    ? `Saved in your system keychain. ${
                        about.access.tools.some(
                          (tool) =>
                            tool.effect !== 'read_only' && tool.state !== 'off',
                        )
                          ? 'Read access and your credits only.'
                          : 'Read access only.'
                      }`
                    : 'Saved in your system keychain'}
              </Fact>
            )}
            {settings.map((input) => (
              <Fact key={input.key} label={input.label}>
                {settingValue(input)}
              </Fact>
            ))}
            {about.requirements.map((need) => (
              <Fact key={need.label} label={need.label}>
                {need.available ? 'Ready' : 'Needed'}
              </Fact>
            ))}
            <Fact label="Runs">{runsAt(about, place.name)}</Fact>
          </dl>
          {about.views && <ViewsSwitch itemId={entry.id} views={about.views} />}
        </SettingsGroup>
      )}
      {others.length > 0 && (
        <Disclosure
          className="settings-group-disclosure app-other-ways"
          summary="Other ways to connect"
        >
          <ul className="app-ways">
            {others.map((way) => {
              // Another way you set up opens as yours (the server lists it by its id), with its status.
              const mine = yours?.find((item) => item.id === way.id);
              const state = mine ? statusOf(mine) : null;
              return (
                <li key={way.id}>
                  <Link className="app-way" to={idPath('app', way.id)}>
                    <WayText way={way} purpose={purposeOf(way)} />
                    {state && (
                      <StatusDot tone={state[0]} label={state[1]} showLabel />
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
        </Disclosure>
      )}
      {skillsFor.length > 0 && entry.app && (
        <SettingsGroup
          title={`Skills for ${entry.app.name}`}
          note={`Skills teach Row-Bot how to do a task with ${entry.app.name}.`}
        >
          <ul className="app-grid">
            {skillsFor.map((skill) => (
              <ItemCard
                key={skill.id}
                entry={skill}
                revision={appSkills.revision}
              />
            ))}
          </ul>
        </SettingsGroup>
      )}
      {entry.children.length > 0 && (
        <SettingsGroup title="Included">
          <ul className="app-grid">
            {entry.children.map((child) => (
              <ItemCard key={child.id} entry={child} />
            ))}
          </ul>
        </SettingsGroup>
      )}
      <Disclosure summary="Details">
        <dl className="app-facts-list">
          <Fact label="Source">
            {about.source_url ? (
              <a href={about.source_url} target="_blank" rel="noreferrer">
                {entry.source}
              </a>
            ) : (
              entry.source
            )}
          </Fact>
          {entry.version && <Fact label="Version">{entry.version}</Fact>}
          {about.license && <Fact label="Licence">{about.license}</Fact>}
          {entry.attributions.length > 1 && (
            <Fact label="Also listed in">
              {entry.attributions
                .slice(1)
                .map((a) => a.source)
                .join(', ')}
            </Fact>
          )}
          <Fact label="Identifier">
            <code>{about.identifier}</code>
            {about.pin && <code> @ {about.pin}</code>}
          </Fact>
        </dl>
      </Disclosure>
      <ModalTask
        open={editing}
        onOpenChange={setEditing}
        title={`Settings for ${name}`}
        description="Row-Bot checks the connection again after you save."
      >
        <InputsForm
          step={{ inputs: settings, plain_http: about.plain_http }}
          busy={control.busy}
          submitLabel="Save"
          secondary={<Button onClick={() => setEditing(false)}>Cancel</Button>}
          onSubmit={(inputs) => {
            setEditing(false);
            void control.apply('settings', { inputs });
          }}
        />
      </ModalTask>
      {tryable && trying && (
        <TryInSandbox
          itemRef={entry.id}
          itemName={name}
          open
          onOpenChange={setTrying}
        />
      )}
      <ConsentSheet
        control={control}
        name={name}
        cleanupOffered={
          (entry.kind === 'plugin' && entry.lifecycle !== 'data_retained') ||
          (entry.kind === 'mcp' && about.signed_in)
        }
      />
    </article>
  );
}
