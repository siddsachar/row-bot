import {
  ChevronRight,
  FlaskConical,
  HardDrive,
  KeyRound,
  Link2Off,
  LogIn,
  Network,
  Plus,
  RefreshCw,
  Search,
  Server,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type {
  ProviderCatalogRefresh,
  ProviderLiveCard,
  ProviderLiveSnapshot,
  ProviderRuntimeProbe,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace, type PlaceWords } from '../../api/place';
import {
  Button,
  Disclosure,
  ErrorState,
  IconButton,
  Input,
  Skeleton,
  StatusDot,
  Tabs,
  type Tone,
} from '../../ui/primitives';
import { humanizeToken, savedKeyWords } from '../../ui/format';
import { SettingsGroup, SettingsRefresh, useTabForAnchor } from './anatomy';
import { Drawer, ModalTask } from '../../ui/overlays';
import ProviderSettingsPanel from './ProviderSettingsPanel';
import type { createProviderSettingsSessions } from './provider-settings-sessions';
import { BillingTag, billingLabel } from '../shell/ModelList';
import ClaudePlanSetup, {
  CLAUDE_PLAN_SUMMARY,
  claudePlanSummary,
} from './ClaudePlanSetup';
import { localServers as usualLocalServers } from './local-servers';
import { RECOMMENDED_KEY_PROVIDERS } from './provider-keys';
import { shownInLocal } from '../local-runtime/local-cards';
import {
  CHATGPT_ROUTE_LINES,
  CHATGPT_ROUTE_TITLES,
  CHATGPT_ROUTES,
  CONTINUE_WITH_CHATGPT,
  ChatGptPlanNotice,
  OfficialRouteNotice,
  isChatGptRoute,
  officialNotice,
  useChatGptAccounts,
  type ChatGptAccountsIO,
  type ChatGptRoute,
} from './ChatGptRoutes';

const groups = {
  local: 'On this computer',
  subscription: 'Subscriptions',
  api: 'API providers',
  custom: 'Your servers',
} as const;
/** A group's heading; local models run where Row-Bot runs (U7). */
function groupLabel(group: keyof typeof groups, place: PlaceWords) {
  return group === 'local' && place.kind !== 'this_computer'
    ? `On ${place.name}`
    : groups[group];
}
const stateTones: Record<string, Tone> = {
  enabled: 'success',
  saved: 'info',
  warning: 'warning',
  unknown: 'neutral',
};
const sourceLabels: Record<string, string> = {
  keyring: 'Saved in keyring',
  encrypted_file: 'Saved in encrypted server storage',
  environment: 'Using environment variable',
  secret_file: 'Using read-only server secret',
  session: 'Using session key',
  api_keys: 'Saved API key',
  oauth_device: 'Signed in to ChatGPT',
  oauth_pkce: 'Signed in through Row-Bot',
  no_auth: 'No API key required',
  not_running: 'Not running',
};
function notConnectedDetail(card: ProviderLiveCard) {
  if (card.group !== 'subscription') return 'Needs an API key';
  // ChatGPT's card has two ways in (C1); neither is named here.
  if (isChatGptRoute(card.provider_id)) return 'Use your ChatGPT account';
  return `Sign in with your ${card.display_name} account`;
}
// Another app's sign-in on this computer (Codex's) is never offered: Row-Bot's
// chats can't use it, so ChatGPT is signed in to here (V3).
function sourceLabel(card: ProviderLiveCard, place: PlaceWords) {
  if (card.source === 'local_daemon')
    return `Running on ${card.server_name || place.name}`;
  return sourceLabels[card.source];
}
/** One mark style for every provider: its initial on a tile. */
function providerMark(card: ProviderLiveCard) {
  const icon = card.icon.trim();
  return /^[\p{L}\p{N}]{1,2}$/u.test(icon)
    ? icon
    : (card.display_name.trim().charAt(0) || '?').toUpperCase();
}
/** Whether a row has a model list worth refreshing on its own. */
function hasModels(card: ProviderLiveCard) {
  return card.configured || card.runtime_enabled || card.group === 'local';
}
/** A saved subscription sign-in that can't be used any more. */
function needsReconnect(card: ProviderLiveCard) {
  return (
    card.configured && card.group === 'subscription' && !card.runtime_enabled
  );
}
function cardState(card: ProviderLiveCard) {
  // Claude runs the person's own Claude Code: its state is what Claude Code says.
  if (card.claude_plan) {
    const plan = claudePlanSummary(card.claude_plan);
    return {
      label: plan.label,
      tone: plan.tone === 'success' ? 'enabled' : plan.tone,
    };
  }
  if (needsReconnect(card))
    return { label: 'Sign-in expired', tone: 'warning' };
  // The provider refused the saved key when Row-Bot last read its models.
  if (card.configured && card.key_refused)
    return { label: 'Check key', tone: 'warning' };
  if (card.configured && card.source === 'external_cli')
    return { label: 'Linked', tone: 'saved' };
  // A subscription is an account: the same words as the accounts under Apps.
  const account = card.group === 'subscription';
  if (card.configured)
    return { label: account ? 'Signed in' : 'Connected', tone: 'enabled' };
  // Signed in on this computer but not in Row-Bot: its hint says so, and its
  // dialog says Not signed in too (U4).
  if (card.source === 'not_running')
    return { label: 'Not running', tone: 'warning' };
  return {
    label: account ? 'Not signed in' : 'Not connected',
    tone: 'unknown',
  };
}
function canConnect(card: ProviderLiveCard) {
  if (card.provider_id === 'codex')
    return (
      card.source !== 'oauth_device' || !card.configured || needsReconnect(card)
    );
  if (card.provider_id === 'xai_oauth')
    return (
      card.oauth_client_id_configured &&
      (!card.configured || !card.runtime_enabled || !!card.reconnect_required)
    );
  if (card.provider_id === 'chatgpt_siwc')
    return (
      !card.configured || !card.runtime_enabled || !!card.reconnect_required
    );
  return false;
}
function canDisconnect(card: ProviderLiveCard) {
  return (
    card.configured ||
    (card.provider_id === 'codex' && card.source === 'external_cli')
  );
}
function cardDetail(
  card: ProviderLiveCard,
  place: PlaceWords,
  // In Add a provider's API key tab every row needs a key: the tab says it.
  inKeyTab = false,
) {
  if (card.claude_plan) {
    const details = [claudePlanSummary(card.claude_plan).detail];
    if (card.claude_plan.state === 'ready') {
      if (card.claude_plan.plan) details.push(card.claude_plan.plan);
      if (card.model_count) details.push(`${card.model_count} models`);
    }
    return details.join(' · ');
  }
  if (card.configured && card.key_refused)
    return [
      `${card.display_name} refused this key. Check it, or save a new one`,
      savedKeyWords(card),
    ]
      .filter(Boolean)
      .join(' · ');
  const source =
    card.configured && card.provider_id === 'codex' && !card.runtime_enabled
      ? 'Sign in again to use Codex models in chat'
      : card.configured &&
          card.provider_id === 'chatgpt_siwc' &&
          !card.runtime_enabled
        ? 'Sign in again to use it in chat'
        : card.configured &&
            card.provider_id === 'xai_oauth' &&
            !card.runtime_enabled
          ? 'Sign in again to use its models in chat'
          : card.provider_id === 'xai_oauth' && !card.configured
            ? card.oauth_client_id_configured
              ? 'Ready to sign in with your xAI account'
              : 'Needs an xAI client ID first: Set up xAI sign-in'
            : sourceLabel(card, place) ||
              (card.configured
                ? cardState(card).label
                : inKeyTab
                  ? ''
                  : notConnectedDetail(card));
  const details = [source];
  if (card.plan_type) details.push(`${humanizeToken(card.plan_type)} plan`);
  if (card.model_count !== null)
    details.push(
      `${card.model_count} ${card.model_count_source.includes('fallback') ? 'known models' : 'models'}`,
    );
  else if (card.configured || card.runtime_enabled)
    details.push('model count not known yet');
  if (card.last_runtime_probe_ok != null)
    details.push(
      card.last_runtime_probe_ok ? 'last test worked' : 'last test failed',
    );
  if (card.group === 'api' && card.configured && savedKeyWords(card))
    details.push(savedKeyWords(card));
  return details.filter(Boolean).join(' · ');
}

type SheetAction = {
  label: string;
  icon: ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  danger?: boolean;
};
/** What a tile says under its name: how it is paid and its models, or what's wrong. */
function tileDetail(card: ProviderLiveCard, plan = false) {
  const state = cardState(card);
  if (state.tone === 'warning' || !card.configured) return state.label;
  return [
    billingLabel(card.billing ?? null),
    plan && card.plan_type ? `${humanizeToken(card.plan_type)} plan` : '',
    card.model_count != null
      ? `${card.model_count} model${card.model_count === 1 ? '' : 's'}`
      : '',
  ]
    .filter(Boolean)
    .join(' · ');
}
/**
 * A sheet's line under its title: its state, then payment, plan and models,
 * or in full what's wrong (and what Claude Code says).
 */
function sheetSummary(card: ProviderLiveCard, place: PlaceWords) {
  const state = cardState(card);
  const detail =
    card.claude_plan || state.tone === 'warning' || !card.configured
      ? cardDetail(card, place)
      : tileDetail(card, true);
  return [state.label, detail].filter(Boolean).join(' · ');
}
/** Connected providers are tiles; the rest wait in Add a provider. Local runtimes always show. */
function isTile(card: ProviderLiveCard) {
  return card.configured || card.group === 'local';
}
const galleryTabs: { id: keyof typeof groups | 'server'; label: string }[] = [
  { id: 'local', label: 'On this computer' },
  { id: 'subscription', label: 'Subscription' },
  { id: 'api', label: 'API key' },
  { id: 'server', label: 'Your server' },
];

/**
 * Settings › Models › Connected: a tile for each connected provider, which
 * opens its sheet (status, the one way to connect, its models with stars),
 * and Add a provider, a gallery of the rest by how they are paid for.
 */
export default function ProviderStatus({
  load,
  refresh,
  refreshState,
  testRuntime,
  owner,
  onSubscription,
  onSubscriptionOption,
  hideCustom = false,
  hideLocal = false,
  localAbove = false,
  models,
  openProvider = '',
  onSheetClosed,
  onAddServer,
  noServers = false,
  onDownload,
  onTraceEngine,
  chatgptAccounts,
}: {
  load: (
    signal?: AbortSignal,
    recent?: boolean,
  ) => Promise<ProviderLiveSnapshot>;
  refresh: (provider: string) => Promise<ProviderCatalogRefresh>;
  refreshState: (signal?: AbortSignal) => Promise<ProviderCatalogRefresh>;
  testRuntime?: (provider: string) => Promise<ProviderRuntimeProbe>;
  owner?: ReturnType<typeof createProviderSettingsSessions>;
  onSubscription?: (
    provider: string,
    action: 'connect' | 'manage' | 'disconnect',
    expired: boolean,
    /** The card counts the sign-in as connected: an unreadable one isn't (R1). */
    connected: boolean,
  ) => void;
  onSubscriptionOption?: (provider: string) => void;
  /** Custom endpoints listed by their own editor below. */
  hideCustom?: boolean;
  /**
   * A hosted Row-Bot (U3): the server has no GPU, so Ollama on it isn't
   * offered. A local runtime that is connected still shows.
   */
  hideLocal?: boolean;
  /** Models' Local section lists the runtimes on this computer, so they get no tile here. */
  localAbove?: boolean;
  /** A provider's models in its sheet, with their stars. */
  models?: (card: ProviderLiveCard) => ReactNode;
  /** The provider whose sheet opens first (`?provider=` in a link). */
  openProvider?: string;
  /** No server of the person's own is saved, so links to them lead to Add a provider. */
  noServers?: boolean;
  /** The sheet closed, so the link that opened it can open it again. */
  onSheetClosed?: () => void;
  /**
   * Add a provider › Your server, or a model server on this computer (LM Studio,
   * vLLM, llama.cpp): the custom endpoint dialog, set up for that server type.
   */
  onAddServer?: (profile?: string) => void;
  /** Add a provider › Download with Row-Bot: Local's Add, with Row-Bot's download open. */
  onDownload?: () => void;
  /** Add a provider › Trace Engine: connect its app on this computer. */
  onTraceEngine?: () => void;
  /** The ChatGPT accounts: the official sign-in's notices and its one-time plan notice (C1). */
  chatgptAccounts?: ChatGptAccountsIO;
}) {
  const place = usePlace();
  const [snapshot, setSnapshot] = useState<ProviderLiveSnapshot | null>(null);
  const [open, setOpen] = useState(openProvider);
  // A link followed while this page shows (Local's Manage) opens its sheet too.
  const [asked, setAsked] = useState(openProvider);
  if (asked !== openProvider) {
    setAsked(openProvider);
    if (openProvider) setOpen(openProvider);
  }
  const closeSheet = () => {
    setOpen('');
    onSheetClosed?.();
  };
  const [adding, setAdding] = useState(false);
  // A link to where a key goes, or a sign-in, opens Add a provider on that kind.
  const [tab, setTab] = useTabForAnchor<string>('', {
    'providers-api': 'api',
    'providers-subscription': 'subscription',
    'custom-endpoints': 'server',
  });
  const [find, setFind] = useState('');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState('');
  const [testing, setTesting] = useState('');
  const [reload, setReload] = useState(0);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const statusAbort = useRef<AbortController | null>(null);
  useEffect(() => () => statusAbort.current?.abort(), []);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError('');
    // Opening the page: the local models above it have just asked.
    load(abort.signal, reload === 0).then(
      (value) => {
        if (!abort.signal.aborted) {
          setSnapshot(value);
          setLoading(false);
        }
      },
      (cause) => {
        if (!abort.signal.aborted) {
          setError(clientError(cause).message);
          setLoading(false);
        }
      },
    );
    return () => abort.abort();
  }, [load, reload]);
  async function refreshProvider(card: ProviderLiveCard) {
    if (refreshing || statusAbort.current) return;
    const abort = new AbortController();
    statusAbort.current = abort;
    setRefreshing(card.provider_id);
    setNotice(`Refreshing ${card.display_name}...`);
    try {
      const start = await refresh(card.provider_id);
      if (abort.signal.aborted) return;
      if (!start.started) {
        setNotice('Row-Bot is already updating the model list.');
        setReload((value) => value + 1);
        return;
      }
      let result: ProviderCatalogRefresh = { running: true, started: false };
      for (
        let count = 0;
        count < 120 && result.running && !abort.signal.aborted;
        count++
      ) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (abort.signal.aborted) return;
        result = await refreshState(abort.signal);
      }
      if (abort.signal.aborted) return;
      setNotice(
        result.running
          ? `${card.display_name} refresh is still running.`
          : result.ok === false
            ? `${card.display_name} refresh failed.`
            : result.provider_id !== card.provider_id
              ? `${card.display_name} refresh result is unavailable.`
              : result.message ||
                `${card.display_name} catalog refreshed${result.model_count != null ? `: ${result.model_count} models` : ''}.`,
      );
      setReload((value) => value + 1);
    } catch (cause) {
      if (!abort.signal.aborted) setError(clientError(cause).message);
    } finally {
      if (statusAbort.current === abort) statusAbort.current = null;
      if (!abort.signal.aborted) setRefreshing('');
    }
  }
  async function runtimeTest(card: ProviderLiveCard) {
    if (!testRuntime || testing) return;
    setTesting(card.provider_id);
    setNotice(`Testing ${card.display_name} runtime...`);
    try {
      const result = await testRuntime(card.provider_id);
      setNotice(`${card.display_name}: ${result.detail.replace(/\.$/, '')}.`);
      setReload((value) => value + 1);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setTesting('');
    }
  }
  const shown = (snapshot?.providers ?? []).filter(
    (card) =>
      !(card.group === 'custom' && hideCustom) &&
      !(card.group === 'local' && hideLocal && !card.configured),
  );
  const offersOfficial = shown.some(
    (card) => card.provider_id === 'chatgpt_siwc',
  );
  const [accounts, setAccounts] = useChatGptAccounts(
    chatgptAccounts,
    offersOfficial,
  );
  // ChatGPT's two ways in are one card (C1), Codex first; it stands for the
  // first one connected, or Codex. A managed host has no official sign-in:
  // its accounts leave it out, and so does the card (it waits for them, so
  // the row never shows and then goes).
  const officialHere = chatgptAccounts
    ? !!accounts?.accounts.some((item) => item.provider_id === 'chatgpt_siwc')
    : true;
  const routes = CHATGPT_ROUTES.filter(
    (id) => id !== 'chatgpt_siwc' || officialHere,
  ).flatMap((id) => shown.filter((card) => card.provider_id === id));
  const chatgptCard: ProviderLiveCard | null = routes.length
    ? {
        ...(routes.find((card) => card.configured) ?? routes[0]),
        display_name: 'ChatGPT',
      }
    : null;
  const firstRoute = shown.find((card) => routes.includes(card));
  const cards = shown.flatMap((card) =>
    !isChatGptRoute(card.provider_id)
      ? [card]
      : card === firstRoute && chatgptCard
        ? [chatgptCard]
        : [],
  );
  const [modelsRoute, setModelsRoute] = useState('');
  // A link to the official way in (an agent's connect card) opens ChatGPT's
  // card with that row in view.
  const officialInView = useCallback(
    (row: HTMLElement | null) => {
      if (row && open === 'chatgpt_siwc')
        row.scrollIntoView?.({ block: 'nearest' });
    },
    [open],
  );
  const tiles = cards.filter(
    (card) =>
      isTile(card) &&
      !(localAbove && (card.group === 'local' || shownInLocal(card))),
  );
  // API keys in first-run's order: the recommended four, then A to Z.
  const recommended: readonly string[] = RECOMMENDED_KEY_PROVIDERS;
  const rank = (card: ProviderLiveCard) => {
    const index = recommended.indexOf(card.provider_id);
    return index < 0 ? recommended.length : index;
  };
  const waiting = (id: string) => {
    // A runtime Local lists is connected; one that isn't running waits here.
    const list = cards.filter(
      (card) =>
        card.group === id &&
        !tiles.includes(card) &&
        !(localAbove && shownInLocal(card)),
    );
    return id === 'api'
      ? list.sort(
          (a, b) =>
            rank(a) - rank(b) ||
            a.display_name.localeCompare(b.display_name, undefined, {
              sensitivity: 'base',
            }),
        )
      : list;
  };
  const matches = (name: string) =>
    name.toLowerCase().includes(find.trim().toLowerCase());
  const found = (id: string) =>
    waiting(id).filter((card) => matches(card.display_name));
  // LM Studio, vLLM and llama.cpp on this computer; a hosted server runs none.
  const localServers = onAddServer && !hideLocal ? usualLocalServers() : [];
  const foundServers = (id: string) =>
    id === 'local' ? localServers.filter((server) => matches(server.name)) : [];
  // Row-Bot's own download is a way to run models here too, as under Local's Add (G13).
  const DOWNLOAD = 'Download with Row-Bot (llama.cpp)';
  const offerDownload = (id: string) =>
    id === 'local' && !hideLocal && !!onDownload && matches(DOWNLOAD);
  // Approved in its own app, so only where that app's screen is.
  const TRACE = 'Trace Engine';
  const offerTrace = (id: string) =>
    id === 'local' &&
    !hideLocal &&
    !!onTraceEngine &&
    place.kind === 'this_computer' &&
    matches(TRACE);
  const tabs = galleryTabs.filter((item) =>
    item.id === 'server'
      ? !!onAddServer
      : waiting(item.id).length > 0 ||
        (item.id === 'local' &&
          (localServers.length > 0 || (!hideLocal && !!onDownload))),
  );
  const SERVER = 'OpenAI-compatible server';
  // The other tabs a search matches on: the search reads the whole gallery (F6).
  const elsewhere = (id: string) =>
    find.trim()
      ? tabs.filter(
          (item) =>
            item.id !== id &&
            ((item.id === 'server' && matches(SERVER)) ||
              found(item.id).length > 0 ||
              foundServers(item.id).length > 0 ||
              offerDownload(item.id) ||
              offerTrace(item.id)),
        )
      : [];
  // Links to a kind with nothing connected lead to Add a provider: its key goes there.
  const addAnchors = [
    ...(['subscription', 'api'] as const)
      .filter(
        (group) =>
          waiting(group).length > 0 &&
          !tiles.some((card) => card.group === group),
      )
      .map((group) => `providers-${group}`),
    ...(onAddServer && noServers ? ['custom-endpoints'] : []),
  ].join(' ');
  const galleryTab = tabs.some((item) => item.id === tab)
    ? tab
    : (tabs[0]?.id ?? '');
  // A link to either way in (the chat's Sign in again) opens ChatGPT's card.
  const current = isChatGptRoute(open)
    ? chatgptCard
    : cards.find((card) => card.provider_id === open);
  /** A subscription's sign-in steps open their own dialog, so the sheet closes first. */
  const handOff = (run: () => void) => () => {
    closeSheet();
    run();
  };
  const merged = !!current && current === chatgptCard;
  /** A sheet's Refresh: ChatGPT's refreshes each way in that has models. */
  async function refreshSheet(card: ProviderLiveCard) {
    if (card !== chatgptCard) return refreshProvider(card);
    for (const route of routes.filter(hasModels)) await refreshProvider(route);
  }
  const sheetActions = (card: ProviderLiveCard): SheetAction[] => {
    const actions: SheetAction[] = [];
    if (
      card.group !== 'subscription' ||
      card.claude_plan ||
      card === chatgptCard
    )
      return actions;
    if (onSubscription && canConnect(card))
      actions.push({
        label: `${card.configured ? 'Sign in again to' : 'Connect'} ${card.display_name}`,
        icon: <LogIn size={16} aria-hidden />,
        onSelect: handOff(() =>
          onSubscription(
            card.provider_id,
            'connect',
            needsReconnect(card),
            card.configured,
          ),
        ),
      });
    if (card.provider_id === 'xai_oauth' && onSubscriptionOption)
      actions.push({
        label: 'Set up xAI sign-in',
        icon: <KeyRound size={16} aria-hidden />,
        onSelect: handOff(() => onSubscriptionOption(card.provider_id)),
      });
    if (
      card.provider_id === 'xai_oauth' &&
      card.runtime_enabled &&
      card.configured &&
      testRuntime
    )
      actions.push({
        label: `Test ${card.display_name} runtime`,
        icon: <FlaskConical size={16} aria-hidden />,
        disabled: !!testing,
        onSelect: () => void runtimeTest(card),
      });
    if (canDisconnect(card) && onSubscription)
      actions.push({
        label: `Disconnect ${card.display_name}`,
        icon: <Link2Off size={16} aria-hidden />,
        danger: true,
        onSelect: handOff(() =>
          onSubscription(
            card.provider_id,
            'disconnect',
            needsReconnect(card),
            card.configured,
          ),
        ),
      });
    return actions;
  };
  /** One way into ChatGPT in its card: its state, what needs the person, and its own sign-in and Sign out. */
  const chatgptRow = (card: ProviderLiveCard) => {
    const route = card.provider_id as ChatGptRoute;
    const official = route === 'chatgpt_siwc';
    const state = cardState(card);
    const notice = official ? officialNotice(accounts) : null;
    const detail =
      state.tone === 'warning'
        ? cardDetail(card, place)
        : card.configured
          ? tileDetail(card, true)
          : '';
    const connect =
      !!onSubscription &&
      (canConnect(card) || (official && notice === 'plan_usage_off'));
    const signOut = !!onSubscription && canDisconnect(card);
    return (
      <section
        key={route}
        ref={official ? officialInView : undefined}
        className="settings-chatgpt-route"
        aria-label={CHATGPT_ROUTE_TITLES[route]}
      >
        <div className="settings-chatgpt-route-head">
          <span className="settings-provider-copy">
            <strong>{CHATGPT_ROUTE_TITLES[route]}</strong>
            <small>{CHATGPT_ROUTE_LINES[route]}</small>
          </span>
          <StatusDot
            tone={stateTones[state.tone] ?? 'neutral'}
            label={state.label}
            showLabel
          />
        </div>
        {detail && <p className="settings-chatgpt-route-detail">{detail}</p>}
        {official && <OfficialRouteNotice notice={notice} />}
        {official &&
          card.configured &&
          routes.length > 1 &&
          routes.every((item) => item.configured) && (
            <p className="settings-chatgpt-route-detail">
              Pictures use your Codex sign-in
            </p>
          )}
        {(connect || signOut) && (
          <div className="settings-chatgpt-route-actions">
            {connect && (
              <Button
                variant={official ? 'primary' : undefined}
                className={official ? 'chatgpt-continue' : undefined}
                onClick={handOff(() =>
                  onSubscription?.(
                    route,
                    'connect',
                    needsReconnect(card),
                    card.configured,
                  ),
                )}
              >
                {official ? (
                  CONTINUE_WITH_CHATGPT
                ) : (
                  <>
                    <LogIn size={16} aria-hidden />
                    {card.configured ? 'Sign in again' : 'Connect'}
                  </>
                )}
              </Button>
            )}
            {signOut && (
              <IconButton
                size="sm"
                label="Sign out"
                onClick={handOff(() =>
                  onSubscription?.(
                    route,
                    'disconnect',
                    needsReconnect(card),
                    card.configured,
                  ),
                )}
              >
                <Link2Off size={16} aria-hidden />
              </IconButton>
            )}
          </div>
        )}
      </section>
    );
  };
  // One model list at a time, by the way in; a signed-in way opens first.
  const routeModels = routes.filter(hasModels);
  const shownModelsRoute = routes.some(
    (card) => card.provider_id === modelsRoute,
  )
    ? modelsRoute
    : ((routeModels[0] ?? routes[0])?.provider_id ?? '');
  const mark = (card: ProviderLiveCard) => (
    <span className="settings-provider-mark" aria-hidden>
      {providerMark(card)}
    </span>
  );
  const tile = (card: ProviderLiveCard) => {
    const state = cardState(card);
    return (
      <li key={card.provider_id}>
        <button
          type="button"
          className="settings-provider-tile"
          aria-haspopup="dialog"
          onClick={() => setOpen(card.provider_id)}
        >
          {mark(card)}
          <span className="settings-provider-copy">
            <strong>{card.display_name}</strong>
            <small>{tileDetail(card)}</small>
          </span>
          <StatusDot
            tone={stateTones[state.tone] ?? 'neutral'}
            label={state.label}
          />
        </button>
      </li>
    );
  };
  return (
    <SettingsGroup
      title="Connected"
      anchor="connections"
      surface={false}
      className="settings-provider-status"
      meta={
        <SettingsRefresh
          label="Reload provider status"
          busy={loading}
          onRefresh={() => setReload((value) => value + 1)}
        />
      }
    >
      <div
        className="stack"
        id="provider-saved-status"
        aria-label="Provider connections"
        aria-busy={loading}
      >
        {notice && (
          <p className="settings-provider-notice" role="status">
            {notice}
          </p>
        )}
        {loading && !snapshot && (
          <Skeleton label="Checking provider connections" />
        )}
        {error && (
          <ErrorState title="Provider information unavailable">
            {error}
          </ErrorState>
        )}
        {snapshot && (
          <>
            {!tiles.length && (
              <p className="settings-provider-empty">
                No subscription or API key yet. Add a provider to choose its
                models.
              </p>
            )}
            {(Object.keys(groups) as Array<keyof typeof groups>).map(
              (group) => {
                const members = tiles.filter((card) => card.group === group);
                if (!members.length) return null;
                return (
                  <section
                    className="settings-provider-group"
                    aria-label={groupLabel(group, place)}
                    key={group}
                    data-setting-anchor={`providers-${group}`}
                  >
                    <h4 className="settings-provider-group-heading">
                      {groupLabel(group, place)}
                    </h4>
                    <ul className="settings-provider-tiles">
                      {members.map(tile)}
                    </ul>
                  </section>
                );
              },
            )}
            {tabs.length > 0 && (
              <button
                type="button"
                className="settings-provider-add"
                data-setting-anchor={addAnchors || undefined}
                aria-haspopup="dialog"
                onClick={() => setAdding(true)}
              >
                <Plus size={16} aria-hidden />
                Add a provider
              </button>
            )}
          </>
        )}
      </div>
      {current && (
        <Drawer
          open
          modal
          title={current.display_name}
          description={
            merged
              ? 'Two ways to sign in. Use either, or both.'
              : sheetSummary(current, place)
          }
          className="settings-provider-sheet"
          onOpenChange={(value) => {
            if (!value) closeSheet();
          }}
          actions={
            (merged ? routeModels.length > 0 : hasModels(current)) ? (
              <IconButton
                size="sm"
                label={`Refresh ${current.display_name} model list`}
                disabled={!!refreshing}
                onClick={() => void refreshSheet(current)}
              >
                <RefreshCw
                  size={16}
                  aria-hidden
                  data-spinning={!!refreshing || undefined}
                />
              </IconButton>
            ) : undefined
          }
        >
          <div className="stack settings-provider-sheet-body">
            {notice && (
              <p className="settings-provider-notice" role="status">
                {notice}
              </p>
            )}
            {current.group === 'api' && owner && (
              <Disclosure
                className="settings-provider-key"
                summary="API key"
                meta={
                  current.configured
                    ? savedKeyWords(current) || 'Saved'
                    : 'Not saved'
                }
                defaultOpen={!current.configured}
              >
                <ProviderSettingsPanel
                  compact
                  owner={owner}
                  providerId={current.provider_id}
                  onSaved={() => void refreshProvider(current)}
                  onCancel={closeSheet}
                />
              </Disclosure>
            )}
            {current.claude_plan && (
              <p className="settings-help">{CLAUDE_PLAN_SUMMARY}</p>
            )}
            {current.claude_plan && (
              <ClaudePlanSetup
                plan={current.claude_plan}
                checking={loading}
                onCheck={() => setReload((value) => value + 1)}
                onDone={closeSheet}
              />
            )}
            {merged && routes.map(chatgptRow)}
            {sheetActions(current).length > 0 && (
              <div className="settings-provider-sheet-actions">
                {sheetActions(current).map((action) => (
                  <Button
                    key={action.label}
                    variant={action.danger ? 'danger' : undefined}
                    disabled={action.disabled}
                    onClick={() => action.onSelect()}
                  >
                    {action.icon}
                    {action.label}
                  </Button>
                ))}
              </div>
            )}
            {models &&
              (merged ? (
                routes.length > 1 ? (
                  <Tabs
                    label="Models from"
                    value={shownModelsRoute}
                    onChange={setModelsRoute}
                    items={routes.map((card) => ({
                      id: card.provider_id,
                      label:
                        card.provider_id === 'codex' ? 'Codex' : 'Official',
                      content: hasModels(card) ? (
                        models(card)
                      ) : (
                        <p className="settings-help settings-chatgpt-route-models-off">
                          Sign in to{' '}
                          {
                            CHATGPT_ROUTE_TITLES[
                              card.provider_id as ChatGptRoute
                            ]
                          }{' '}
                          to see its models.
                        </p>
                      ),
                    }))}
                  />
                ) : (
                  routeModels[0] && models(routeModels[0])
                )
              ) : (
                hasModels(current) && models(current)
              ))}
          </div>
        </Drawer>
      )}
      <ChatGptPlanNotice
        accounts={accounts}
        io={chatgptAccounts}
        onAccounts={setAccounts}
      />
      {adding && (
        <ModalTask
          open
          title="Add a provider"
          description="Grouped by how you pay. Pick one to connect it."
          ariaLabel="Add a provider"
          className="settings-provider-gallery"
          onOpenChange={(value) => {
            if (!value) {
              setAdding(false);
              setFind('');
            }
          }}
        >
          <label className="settings-inline-search">
            <span className="visually-hidden">Find a provider</span>
            <Search size={14} aria-hidden />
            <Input
              type="search"
              maxLength={80}
              placeholder="Find a provider"
              value={find}
              onChange={(event) => setFind(event.target.value)}
            />
          </label>
          <Tabs
            label="Kinds of provider"
            value={galleryTab}
            onChange={setTab}
            items={tabs.map((item) => ({
              id: item.id,
              label: item.label,
              content:
                item.id === 'server' && matches(SERVER) ? (
                  <ul className="settings-provider-options">
                    <li>
                      <button
                        type="button"
                        className="settings-provider-option"
                        onClick={() => {
                          setAdding(false);
                          setFind('');
                          onAddServer?.();
                        }}
                      >
                        <span className="settings-provider-mark" aria-hidden>
                          <Network size={16} aria-hidden />
                        </span>
                        <span className="settings-provider-copy">
                          <strong>{SERVER}</strong>
                          <small>Its address, and a key if it needs one</small>
                        </span>
                        <ChevronRight size={16} aria-hidden />
                      </button>
                    </li>
                  </ul>
                ) : !found(item.id).length &&
                  !foundServers(item.id).length &&
                  !offerDownload(item.id) &&
                  !offerTrace(item.id) ? (
                  <div className="settings-provider-empty">
                    <p>No provider here matches “{find.trim()}”.</p>
                    {elsewhere(item.id).map((other) => (
                      <Button
                        key={other.id}
                        variant="ghost"
                        onClick={() => setTab(other.id)}
                      >
                        <Search size={14} aria-hidden />
                        Show matches in {other.label}
                      </Button>
                    ))}
                  </div>
                ) : (
                  <ul className="settings-provider-options">
                    {offerDownload(item.id) && (
                      <li>
                        <button
                          type="button"
                          className="settings-provider-option"
                          onClick={() => {
                            setAdding(false);
                            setFind('');
                            onDownload?.();
                          }}
                        >
                          <span className="settings-provider-mark" aria-hidden>
                            <HardDrive size={16} aria-hidden />
                          </span>
                          <span className="settings-provider-copy">
                            <strong>{DOWNLOAD}</strong>
                            <small>
                              Row-Bot downloads a model that fits and runs it
                              only while a chat needs it
                            </small>
                          </span>
                          <BillingTag billing="local" />
                          <ChevronRight size={16} aria-hidden />
                        </button>
                      </li>
                    )}
                    {foundServers(item.id).map((server) => (
                      <li key={server.profile}>
                        <button
                          type="button"
                          className="settings-provider-option"
                          onClick={() => {
                            setAdding(false);
                            setFind('');
                            onAddServer?.(server.profile);
                          }}
                        >
                          <span className="settings-provider-mark" aria-hidden>
                            <Server size={16} aria-hidden />
                          </span>
                          <span className="settings-provider-copy">
                            <strong>{server.name}</strong>
                            <small>{new URL(server.url).host}</small>
                          </span>
                          <BillingTag billing="local" />
                          <ChevronRight size={16} aria-hidden />
                        </button>
                      </li>
                    ))}
                    {offerTrace(item.id) && (
                      <li>
                        <button
                          type="button"
                          className="settings-provider-option"
                          onClick={() => {
                            setAdding(false);
                            setFind('');
                            onTraceEngine?.();
                          }}
                        >
                          <span className="settings-provider-mark" aria-hidden>
                            <Network size={16} aria-hidden />
                          </span>
                          <span className="settings-provider-copy">
                            <strong>{TRACE}</strong>
                            <small>
                              Its app runs models on your computers, or online
                            </small>
                          </span>
                          <ChevronRight size={16} aria-hidden />
                        </button>
                      </li>
                    )}
                    {found(item.id).map((card) => (
                      <li key={card.provider_id}>
                        <button
                          type="button"
                          className="settings-provider-option"
                          onClick={() => {
                            setAdding(false);
                            setFind('');
                            setOpen(card.provider_id);
                          }}
                        >
                          {mark(card)}
                          <span className="settings-provider-copy">
                            <strong>{card.display_name}</strong>
                            {cardDetail(card, place, item.id === 'api') && (
                              <small>
                                {cardDetail(card, place, item.id === 'api')}
                              </small>
                            )}
                          </span>
                          <BillingTag billing={card.billing ?? null} />
                          <ChevronRight size={16} aria-hidden />
                        </button>
                      </li>
                    ))}
                  </ul>
                ),
            }))}
          />
        </ModalTask>
      )}
    </SettingsGroup>
  );
}
