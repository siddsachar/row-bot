import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  BadgeCheck,
  Check,
  Copy,
  Cpu,
  Download,
  Eye,
  HardDrive,
  Image,
  KeyRound,
  Loader2,
  LogIn,
  RefreshCw,
  Server,
  Sparkles,
  type LucideIcon,
} from 'lucide-react';
import type {
  CachedModelRow,
  LocalRuntimeModel,
  LocalRuntimeSnapshot,
  LocalServersSnapshot,
  OnboardingSnapshot,
  ProviderLiveCard,
  SubscriptionFlowSnapshot,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import { RuntimeContext, useRuntime } from '../../runtime';
import { copyTextLater, writeClipboardText } from '../../platform/clipboard';
import {
  Button,
  Disclosure,
  IconButton,
  Input,
  Segmented,
  StatusDot,
} from '../../ui/primitives';
import SubscriptionAccounts from '../settings/SubscriptionAccounts';
import {
  CHATGPT_ROUTE_TITLES,
  ChatGptRoutePicker,
  type ChatGptRoute,
} from '../settings/ChatGptRoutes';
import ClaudePlanSetup, {
  CLAUDE_PLAN_SUMMARY,
  USE_MY_CLAUDE_PLAN,
} from '../settings/ClaudePlanSetup';
import ProviderSettingsPanel from '../settings/ProviderSettingsPanel';
import { RECOMMENDED_KEY_PROVIDERS } from '../settings/provider-keys';
import { BillingTag, SEARCH_DELAY_MS } from './ModelList';
import { useWorkspaceActions } from './workspace-actions';
import {
  importWaiting,
  keepImportWaiting,
  markFirstChat,
  openedSetupFrom,
  setupOpenedFrom,
} from './first-chat';
import { modelUsable } from './model-choices';
import { DESKTOP_APP_URL, OWN_MODEL_SERVER_GUIDE } from './hosted-links';
import HostTrialNote from './HostTrialNote';
import TryFreePanel, { freeFirst } from './TryFree';
import LocalWays from '../local-runtime/LocalWays';
import {
  DOCKER_COMPUTER,
  DOCKER_HOST,
  useInDocker,
} from '../local-runtime/useInDocker';
import RunOnThisComputer from '../local-runtime/RunOnThisComputer';
import { useLocalModelRuntime } from '../local-runtime/useLocalModelRuntime';
import {
  downloadProgressWords,
  modelLabel,
  sizeWords,
} from '../local-runtime/words';
import { deferSetup } from './setup-later';

type Path = 'local' | 'subscription' | 'key' | 'grok' | 'free';
type Step =
  | { kind: 'pick' }
  | { kind: 'testing'; label: string; connected?: string }
  | { kind: 'failed'; label: string; detail: string; onlyLooks?: boolean }
  | { kind: 'import' };

export type FirstRunActions = {
  /** Save the person's pick as the default (decision 9). */
  choose: (modelRef: string) => Promise<OnboardingSnapshot>;
  /**
   * A hosted first run (U3): the provider the person just signed in to starts
   * on its own first model, so a sign-in goes straight to a chat.
   */
  chooseSuggested?: (providerId: string) => Promise<OnboardingSnapshot>;
  /** Finish the first run once the pick answered. */
  finish: () => Promise<OnboardingSnapshot>;
};

/** What a hosted first run's sign-ins are called. */
const SIGN_IN_LABELS: Record<string, string> = {
  codex: 'ChatGPT',
  claude_subscription: 'Claude',
  xai_oauth: 'Grok',
};

/** U3's line while ChatGPT's code waits. */
export const CODE_COPIED =
  'Paste the code (it’s copied) and approve. Row-Bot notices when you’re done.';
export const CODE_NOT_COPIED =
  'Enter this code on OpenAI’s page and approve. Row-Bot notices when you’re done.';

const unsubscribe = () => {};
const nothing = () => unsubscribe;

/** False in a window on this computer that isn't signed in: it can only look (A0). */
function useMayAct(): boolean {
  const { controller } = useRuntime();
  return useSyncExternalStore(
    controller.subscribe ?? nothing,
    // A page's test controller may stand in without the client state.
    () => controller.getSnapshot?.()?.handshake?.may_act !== false,
  );
}

/**
 * Said before the choices, not at the last click (launch P1-5): a window that
 * isn't signed in can look through setup, but Download, a sign-in or a pick is
 * refused. The one step that opens a signed-in Row-Bot here, for this computer.
 */
function ViewOnlySetupNote({
  platform,
}: {
  platform: LocalRuntimeSnapshot['platform'] | undefined;
}) {
  const step =
    platform === 'macos' ? (
      'open Row-Bot from Applications, or choose Open in Browser from its menu-bar icon'
    ) : platform === 'linux' ? (
      <>
        run <code>row-bot</code> in a terminal, or choose Open in Browser from
        its tray icon
      </>
    ) : platform === 'windows' ? (
      'open Row-Bot from the Start menu, or choose Open in Browser from its tray icon'
    ) : (
      'open Row-Bot again, or choose Open in Browser from its icon'
    );
  return (
    <p className="first-run-view-only" role="note">
      <Eye size={16} aria-hidden />
      <span>
        <strong>This window can only look.</strong> To download a model or sign
        in, {step}.
      </span>
    </p>
  );
}

/** A ChatGPT plan makes pictures too (paid plans; codex_media). */
function ChatGptPicturesNote() {
  return (
    <p className="first-run-note">
      <Image size={14} aria-hidden />
      <span>A paid ChatGPT plan makes pictures too.</span>
    </p>
  );
}

const SUBSCRIPTIONS = [
  { value: 'codex', label: 'ChatGPT' },
  { value: 'claude_subscription', label: 'Claude' },
  { value: 'xai_oauth', label: 'Grok' },
] as const;
type Subscription = (typeof SUBSCRIPTIONS)[number]['value'];

const KEY_LABELS: Record<string, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  google: 'Google Gemini',
  openrouter: 'OpenRouter',
  xai: 'xAI',
  minimax: 'MiniMax',
  requesty: 'Requesty',
  opencode_zen: 'OpenCode Console',
  opencode_go: 'OpenCode Go',
  atlascloud: 'Atlas Cloud',
  ollama_cloud: 'Ollama Cloud',
};

/** Re-detects the local runtime every 3 s while Setup is open and visible. */
function useLocalRuntime(enabled: boolean) {
  const { controller } = useRuntime();
  const [runtime, setRuntime] = useState<LocalRuntimeSnapshot | null>(null);
  useEffect(() => {
    // A hosted Row-Bot has no local runtime to look for (U3).
    if (!enabled) return;
    let stopped = false;
    let timer = 0;
    const read = async () => {
      if (stopped) return;
      if (document.visibilityState !== 'hidden') {
        try {
          const next = await controller.localRuntime();
          if (!stopped && next) setRuntime(next);
        } catch {
          /* Detection is best effort; the next read tries again. */
        }
      }
      if (!stopped) timer = window.setTimeout(() => void read(), 3000);
    };
    void read();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [controller, enabled]);
  return runtime;
}

/**
 * Whether this install downloads its updates by itself (D2: on by default and
 * said once in the first run). Development checkouts and installs whose host
 * applies updates don't, so they show nothing.
 */
function useBackgroundUpdates() {
  const { controller } = useRuntime();
  const [on, setOn] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void (async () => {
      try {
        const updates = await controller.updates(abort.signal);
        if (!abort.signal.aborted)
          setOn(updates?.mode === 'self' && updates.auto_download === true);
      } catch {
        /* Settings › Updates says the same; this line is only a pointer. */
      }
    })();
    return () => abort.abort();
  }, [controller]);
  return on;
}

function useProviderCards() {
  const { controller } = useRuntime();
  const [cards, setCards] = useState<ProviderLiveCard[]>([]);
  const reload = useCallback(async () => {
    try {
      const snapshot = await controller.liveProviderStatus();
      if (snapshot) setCards(snapshot.providers);
    } catch {
      /* Connection states are shown once they can be read. */
    }
  }, [controller]);
  useEffect(() => {
    void reload();
  }, [reload]);
  return { cards, reload };
}

function ChoiceCard({
  icon: Icon,
  title,
  detail,
  status,
  pressed,
  onClick,
}: {
  icon: LucideIcon;
  title: string;
  detail: string;
  status?: string;
  pressed: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="first-run-choice"
      aria-pressed={pressed}
      onClick={onClick}
    >
      <span className="first-run-choice-icon" aria-hidden>
        <Icon size={20} />
      </span>
      <span className="first-run-choice-text">
        <strong>{title}</strong>
        <span>{detail}</span>
        {status && <small>{status}</small>}
      </span>
    </button>
  );
}

function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);
  const writer = useContext(RuntimeContext)?.platform.writeClipboard;
  return (
    <span className="first-run-command">
      <code>{command}</code>
      <Button
        variant="ghost"
        className="small"
        aria-label={`Copy ${command}`}
        onClick={() => void writeClipboardText(command, writer).then(setCopied)}
      >
        {copied ? (
          <Check size={14} aria-hidden />
        ) : (
          <Copy size={14} aria-hidden />
        )}
      </Button>
    </span>
  );
}

type LocalModel = ReturnType<typeof useLocalModelRuntime>;
type FoundServer = LocalServersSnapshot['servers'][number];

/** The local model servers answering on this computer: asked once when the page opens, and on Check again. */
function useLocalServers() {
  const { controller } = useRuntime();
  const [servers, setServers] = useState<FoundServer[] | null>(null);
  const read = useCallback(async () => {
    setServers(null);
    try {
      const found = await controller.localServers?.();
      setServers(found?.servers ?? []);
    } catch {
      setServers([]);
    }
  }, [controller]);
  useEffect(() => {
    void read();
  }, [read]);
  return { servers, read };
}

/**
 * The local choice: what is already running on this computer first, then
 * every way to run models here as equal rows (Ollama, LM Studio, vLLM, a
 * llama.cpp server of your own, Row-Bot's own download).
 */
function LocalPanel({
  runtime,
  local,
  onPick,
}: {
  runtime: LocalRuntimeSnapshot | null;
  local: LocalModel;
  onPick: (modelRef: string, label: string) => void;
}) {
  const place = usePlace();
  const found = useLocalServers();
  // In Docker, model servers run on the computer around the container.
  const inDocker = useInDocker();
  // Nothing runs here yet: setup leads with Row-Bot's download (P1-3).
  const nothingFound =
    found.servers !== null &&
    !found.servers.length &&
    runtime?.state !== 'running' &&
    Boolean(local.view) &&
    local.view?.state !== 'unavailable';
  return (
    <div className="first-run-panel-body">
      <FoundServers
        servers={found.servers}
        runtime={runtime}
        onPick={onPick}
        onCheck={() => void found.read()}
        where={inDocker ? DOCKER_COMPUTER : place.name}
        inDocker={inDocker}
      />
      <h3 className="local-ways-title">Or set one up</h3>
      <LocalWays
        from="setup"
        lead={nothingFound}
        othersOpen={runtime?.state === 'installed'}
        ollama={<OllamaPanel runtime={runtime} inDocker={inDocker} />}
        ollamaStatus={ollamaWords(runtime, inDocker)}
        download={
          <RunOnThisComputer
            view={local.view}
            speed={local.speed}
            update={local.update}
            onPick={onPick}
            lead={nothingFound && !inDocker}
          />
        }
        downloadStatus={downloadWords(local.view)}
      />
    </div>
  );
}

/** "Found on this computer": each running server with its models and Use. */
function FoundServers({
  servers,
  runtime,
  onPick,
  onCheck,
  where,
  inDocker = false,
}: {
  servers: FoundServer[] | null;
  runtime: LocalRuntimeSnapshot | null;
  onPick: (modelRef: string, label: string) => void;
  onCheck: () => void;
  where: string;
  inDocker?: boolean;
}) {
  const { controller } = useRuntime();
  const [error, setError] = useState<string | null>(null);
  // Ollama follows Setup's own Ollama watch; the other servers were asked when the page opened.
  const ollama: FoundServer | null =
    runtime?.state === 'running'
      ? {
          kind: 'ollama',
          label: 'Ollama',
          // The port Ollama answers on here (OLLAMA_HOST's), not always its default (G20).
          port: runtime.port ?? 11434,
          base_url: `http://127.0.0.1:${runtime.port ?? 11434}`,
          models: runtime.models.map((model) => model.name),
          provider_id: 'ollama',
        }
      : null;
  const shown = [
    ...(ollama ? [ollama] : []),
    ...(servers ?? []).filter((server) => server.kind !== 'ollama'),
  ];
  async function use(server: FoundServer, name: string) {
    setError(null);
    try {
      const connected = await controller.connectLocalServer(
        server.kind,
        server.port,
        name,
      );
      const ref = connected?.model_refs.find((item) =>
        item.endsWith(`:${name}`),
      );
      if (!ref) throw new Error(`${server.label} no longer lists ${name}.`);
      onPick(ref, name);
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }
  return (
    <section className="local-found" aria-label={`Found on ${where}`}>
      <div className="local-found-head">
        <h3>Found on {where}</h3>
        <IconButton
          label="Check again"
          disabled={servers === null}
          onClick={onCheck}
        >
          <RefreshCw size={14} aria-hidden />
        </IconButton>
      </div>
      {servers === null && !ollama ? (
        <p className="first-run-waiting" role="status">
          <Loader2 size={14} className="spin" aria-hidden /> Looking for model
          servers on {where}…
        </p>
      ) : !shown.length ? (
        <p className="local-found-none" role="status">
          No model server is running on {where} right now.
          {inDocker && ' Start Ollama or LM Studio there, then check again.'}
        </p>
      ) : (
        shown.map((server) => (
          <div
            key={`${server.kind}:${server.port}`}
            className="local-found-server"
          >
            <p className="local-found-name">
              <StatusDot tone="success" label="Running" />
              <strong>{server.label}</strong>
              <small>port {server.port}</small>
            </p>
            {server.kind === 'ollama' && runtime?.models.length ? (
              <LocalModels models={runtime.models} onPick={onPick} />
            ) : server.models.length ? (
              <ModelOptions
                label={`${server.label} models`}
                options={server.models.map((name) => ({
                  ref: `found:${server.kind}:${server.port}:${name}`,
                  name,
                  chatOnly: false,
                }))}
                onPick={(_ref, name) => void use(server, name)}
              />
            ) : (
              <p>It is running but lists no models yet.</p>
            )}
          </div>
        ))
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

/** Ollama's own steps, under its row: install it, start it, pull a model. Its models show under Found. */
function OllamaPanel({
  runtime,
  inDocker = false,
}: {
  runtime: LocalRuntimeSnapshot | null;
  inDocker?: boolean;
}) {
  const place = usePlace();
  if (!runtime)
    return (
      <p className="first-run-waiting" role="status">
        <Loader2 size={14} className="spin" aria-hidden /> Looking for Ollama{' '}
        {inDocker ? `on ${DOCKER_COMPUTER}` : place.on}…
      </p>
    );
  // In Docker, Ollama runs on the computer around the container, which Row-Bot
  // asks every few seconds; until it answers, its steps say where and how.
  if (inDocker && runtime.state !== 'running')
    return (
      <div className="first-run-panel-body">
        <h3>Run Ollama on {DOCKER_COMPUTER}</h3>
        <p>
          Row-Bot in Docker uses Ollama on {DOCKER_COMPUTER}: free, and your
          chats go to no AI provider.
        </p>
        <ol className="first-run-steps">
          <li>Install Ollama on that computer and start it.</li>
          <li>
            On Linux, start it so the container can reach it:{' '}
            <CopyCommand command="OLLAMA_HOST=0.0.0.0 ollama serve" />
          </li>
        </ol>
        <a
          className="button secondary first-run-download"
          href="https://ollama.com/download"
          target="_blank"
          rel="noopener noreferrer"
        >
          <Download size={16} aria-hidden /> Download Ollama
        </a>
        <p className="first-run-waiting" role="status">
          Row-Bot looks for it at {DOCKER_HOST}:{runtime.port ?? 11434} every
          few seconds.
        </p>
      </div>
    );
  const watching = (
    <p className="first-run-waiting" role="status">
      <Loader2 size={14} className="spin" aria-hidden /> Row-Bot notices by
      itself when Ollama is running.
    </p>
  );
  // From a phone or another device, a download would land on that device.
  const here = runtime.on_this_computer;
  if (runtime.state === 'not_installed')
    return (
      <div className="first-run-panel-body">
        <h3>Install Ollama</h3>
        <p>
          {place.kind === 'this_computer'
            ? 'Ollama runs models on this computer: private, free and offline once a model is downloaded.'
            : `Ollama runs models ${place.onAgain}: free, and your chats go to no AI provider.`}
        </p>
        {!here && <p>Install it on that computer, not on this device.</p>}
        {runtime.platform === 'linux' ? (
          <ol className="first-run-steps">
            <li>
              In a terminal, run{' '}
              <CopyCommand command="curl -fsSL https://ollama.com/install.sh | sh" />
            </li>
            <li>
              Start it with <CopyCommand command="ollama serve" />
            </li>
          </ol>
        ) : (
          <ol className="first-run-steps">
            <li>
              Download Ollama for{' '}
              {runtime.platform === 'macos' ? 'Mac' : 'Windows'}
              {here ? '' : ' from ollama.com'} and run the installer.
            </li>
            <li>
              {runtime.platform === 'macos'
                ? 'Open Ollama from Applications.'
                : 'Ollama starts by itself when the installer finishes.'}
            </li>
          </ol>
        )}
        {here && runtime.platform !== 'linux' && (
          <a
            className="button primary first-run-download"
            href={runtime.download_url}
            target="_blank"
            rel="noopener noreferrer"
          >
            <Download size={16} aria-hidden /> Download Ollama
          </a>
        )}
        {watching}
      </div>
    );
  if (runtime.state === 'installed')
    return (
      <div className="first-run-panel-body">
        <h3>Start Ollama</h3>
        <p>
          Ollama is installed but not running.{' '}
          {runtime.platform === 'windows'
            ? 'Open Ollama from the Start menu.'
            : runtime.platform === 'macos'
              ? 'Open Ollama from Applications.'
              : 'Start it in a terminal:'}
        </p>
        {runtime.platform === 'linux' && <CopyCommand command="ollama serve" />}
        {watching}
      </div>
    );
  if (!runtime.models.length)
    return (
      <div className="first-run-panel-body">
        <h3>Download a model</h3>
        <p>
          Ollama is running but has no models yet. Download one in a terminal,
          then pick it here (a few gigabytes).
        </p>
        <CopyCommand command="ollama pull qwen3" />
        {watching}
      </div>
    );
  return (
    <div className="first-run-panel-body">
      <p>
        Ollama is running with {runtime.models.length} model
        {runtime.models.length === 1 ? '' : 's'}: pick one above, under Found.
        To add one, run <CopyCommand command="ollama pull qwen3.8:27b" />
      </p>
    </div>
  );
}

/** Ollama's state in a few words, for its row and the local card. */
function ollamaWords(
  runtime: LocalRuntimeSnapshot | null,
  inDocker = false,
): string {
  return !runtime
    ? 'Looking for Ollama…'
    : runtime.state === 'running'
      ? `Ollama is running · ${runtime.models.length} model${runtime.models.length === 1 ? '' : 's'}`
      : inDocker
        ? `Not running on ${DOCKER_COMPUTER} yet`
        : runtime.state === 'installed'
          ? 'Ollama is installed · not running'
          : "Ollama isn't installed yet";
}

/** Row-Bot's download in a few words, for its row: the model that fits, downloading, or ready. */
function downloadWords(
  view: ReturnType<typeof useLocalModelRuntime>['view'],
): string | undefined {
  if (!view || !view.on_this_computer || view.state === 'unavailable')
    return undefined;
  const progress = downloadProgressWords(view);
  if (progress) return progress;
  const pick = view.models.find((model) => model.id === view.recommended);
  return pick
    ? `${modelLabel(pick)} fits this computer · ${sizeWords(pick.download_bytes)} download`
    : undefined;
}

type Option = {
  ref: string;
  name: string;
  chatOnly: boolean;
  /** Short facts beside the name ("Recommended", "Free"). */
  tags?: string[];
};

const localOption = (model: LocalRuntimeModel): Option => ({
  ref: model.model_ref,
  name: model.name,
  chatOnly: model.agent_ready === false,
});

/**
 * The local models, short list first: the person's starred models, then
 * Row-Bot's suggested picks, with every other model one "Show all models"
 * away. Without either, every model is listed as before.
 */
function LocalModels({
  models,
  onPick,
}: {
  models: readonly LocalRuntimeModel[];
  onPick: (modelRef: string, label: string) => void;
}) {
  const place = usePlace();
  const favourites = models
    .filter((model) => model.favourite_rank != null)
    .sort((a, b) => (a.favourite_rank ?? 0) - (b.favourite_rank ?? 0));
  const picks = models.filter(
    (model) => model.recommended && model.favourite_rank == null,
  );
  const short = new Set([...favourites, ...picks]);
  const others = models.filter((model) => !short.has(model));
  if (!short.size)
    return (
      <ModelOptions
        label={`Models on ${place.name}`}
        options={others.map(localOption)}
        onPick={onPick}
      />
    );
  return (
    <div className="first-run-model-groups">
      {favourites.length > 0 && (
        <ModelOptions
          label="Your models"
          title="Your models"
          options={favourites.map(localOption)}
          onPick={onPick}
        />
      )}
      {picks.length > 0 && (
        <ModelOptions
          label="Recommended"
          title="Recommended"
          options={picks.map(localOption)}
          onPick={onPick}
        />
      )}
      {others.length > 0 && (
        <Disclosure
          className="first-run-all-models"
          summary={`Show all models (${others.length})`}
        >
          <ModelOptions
            label={`All models on ${place.name}`}
            options={others.map(localOption)}
            onPick={onPick}
          />
        </Disclosure>
      )}
    </div>
  );
}

function ModelOptions({
  label,
  title,
  options,
  search,
  onPick,
}: {
  label: string;
  /** A short heading over the list (a short list among others). */
  title?: string;
  options: Option[];
  /** Finds models past the ones listed, when these are only the first of them. */
  search?: (query: string, signal: AbortSignal) => Promise<Option[]>;
  onPick: (modelRef: string, label: string) => void;
}) {
  const [query, setQuery] = useState('');
  const text = query.trim();
  const [found, setFound] = useState<{ text: string; options: Option[] }>();
  useEffect(() => {
    if (!search || !text) return;
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      search(text, abort.signal)
        // The listed models still match when the wider search fails.
        .catch((): Option[] => [])
        .then((options) => {
          if (!abort.signal.aborted) setFound({ text, options });
        });
    }, SEARCH_DELAY_MS);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [search, text]);
  const searched = found?.text === text;
  const listed = options.filter((option) =>
    option.name.toLocaleLowerCase().includes(text.toLocaleLowerCase()),
  );
  const refs = new Set(listed.map((option) => option.ref));
  const shown = [
    ...listed,
    ...(searched ? found.options : []).filter(({ ref }) => !refs.has(ref)),
  ];
  return (
    <div className="first-run-models">
      {title && <h4 className="first-run-models-title">{title}</h4>}
      {(search || options.length > 8) && (
        <Input
          type="search"
          aria-label="Search models"
          placeholder="Search models"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      )}
      <ul aria-label={label}>
        {shown.map((option) => (
          <li key={option.ref}>
            <button
              type="button"
              className="first-run-model"
              onClick={() => onPick(option.ref, option.name)}
            >
              <span>{option.name}</span>
              {option.tags?.map((tag) => (
                <span key={tag} className="first-run-model-tag">
                  {tag}
                </span>
              ))}
              {option.chatOnly && (
                <span className="first-run-model-tag">Chat only</span>
              )}
              <span className="first-run-model-use" aria-hidden>
                Use
              </span>
            </button>
          </li>
        ))}
      </ul>
      {!shown.length && (
        <p role="status">
          {search && text && !searched ? 'Searching…' : 'No models match.'}
        </p>
      )}
    </div>
  );
}

function usableChat(rows: readonly CachedModelRow[] = []): CachedModelRow[] {
  return rows.filter(
    (row) => row.categories.includes('chat') && modelUsable(row),
  );
}

function providerOption(row: CachedModelRow): Option {
  return {
    ref: row.selection_ref,
    name: row.display_name || row.model_id,
    chatOnly: row.runtime_mode === 'chat_only' || row.tool_calling === false,
  };
}

/** A connected provider's chat models, after its catalog is read. */
function ProviderModels({
  providerId,
  label,
  free = false,
  onPick,
}: {
  providerId: string;
  label: string;
  /** Only its free models, recommended first ("Try it free"). */
  free?: boolean;
  onPick: (modelRef: string, label: string) => void;
}) {
  const { controller } = useRuntime();
  const [rows, setRows] = useState<CachedModelRow[] | null>(null);
  const [partial, setPartial] = useState(false);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const search = useCallback(
    async (query: string, signal: AbortSignal) => {
      const page = await controller.modelCatalogPage(
        'chat',
        providerId,
        query,
        undefined,
        signal,
      );
      return usableChat(page?.items).map((row) => providerOption(row));
    },
    [controller, providerId],
  );
  useEffect(() => {
    let stopped = false;
    setRows(null);
    setPartial(false);
    setError('');
    void (async () => {
      try {
        // Load the provider's models (this contacts the provider).
        await controller.refreshLiveProvider(providerId).catch(() => null);
        for (let tries = 0; tries < 90 && !stopped; tries += 1) {
          const state = await controller.liveProviderRefresh();
          if (!state?.running) break;
          await new Promise((resolve) => window.setTimeout(resolve, 1000));
        }
        // The catalog read that assesses readiness (as Settings › Models does).
        // Free models are a few among hundreds: ask for them, not the first page.
        const page = await controller.modelCatalogPage(
          'chat',
          providerId,
          free ? 'free' : '',
          undefined,
        );
        if (stopped) return;
        const usable = usableChat(page?.items);
        setPartial(!free && !!page?.next_cursor);
        setRows(free ? freeFirst(usable) : usable);
      } catch (cause) {
        if (!stopped) setError(clientError(cause).message);
      }
    })();
    return () => {
      stopped = true;
    };
  }, [controller, providerId, free, attempt]);
  if (error)
    return (
      <div className="first-run-panel-body" role="alert">
        <p>
          Row-Bot couldn't load {label}'s models. {error}
        </p>
        <Button onClick={() => setAttempt((value) => value + 1)}>
          Try again
        </Button>
      </div>
    );
  if (!rows)
    return (
      <p className="first-run-waiting" role="status">
        <Loader2 size={14} className="spin" aria-hidden /> Loading {label}'s
        models…
      </p>
    );
  if (!rows.length)
    return (
      <div className="first-run-panel-body">
        <p role="status">No chat models are available from {label} yet.</p>
        <Button onClick={() => setAttempt((value) => value + 1)}>
          Try again
        </Button>
      </div>
    );
  return (
    <div className="first-run-panel-body">
      <h3>{free ? 'Pick a free model' : `Pick a model from ${label}`}</h3>
      <ModelOptions
        label={free ? 'Free models' : `${label} models`}
        options={rows.map((row, index) => ({
          ...providerOption(row),
          tags: free ? (index ? ['Free'] : ['Recommended', 'Free']) : undefined,
        }))}
        search={partial ? search : undefined}
        onPick={onPick}
      />
    </div>
  );
}

/** "With an API key": the providers, then the chosen one's key and models. */
function KeyPanel({
  keyProvider,
  setKeyProvider,
  cards,
  connected,
  billing,
  onPick,
  onSaved,
}: {
  keyProvider: string | null;
  setKeyProvider: (id: string | null) => void;
  /** Every provider Row-Bot knows, as Settings › Models lists them. */
  cards: readonly ProviderLiveCard[];
  connected: Set<string>;
  billing: (id: string) => ProviderLiveCard['billing'] | null;
  onPick: (modelRef: string, label: string) => void;
  onSaved: () => void;
}) {
  const { providerSettingsSessions } = useRuntime();
  const label = (id: string) =>
    KEY_LABELS[id] ??
    cards.find((card) => card.provider_id === id)?.display_name ??
    id;
  // Every other API-key provider, the same list as Settings › Models › Add a provider.
  const recommended: readonly string[] = RECOMMENDED_KEY_PROVIDERS;
  const more = cards
    .filter(
      (card) => card.group === 'api' && !recommended.includes(card.provider_id),
    )
    .map((card) => card.provider_id)
    .sort((a, b) =>
      label(a).localeCompare(label(b), undefined, { sensitivity: 'base' }),
    );
  if (keyProvider)
    return (
      <div className="first-run-panel-body">
        <Button
          variant="ghost"
          className="small first-run-back"
          onClick={() => setKeyProvider(null)}
        >
          <ArrowLeft size={14} aria-hidden /> All providers
        </Button>
        {connected.has(keyProvider) ? (
          <ProviderModels
            key={keyProvider}
            providerId={keyProvider}
            label={label(keyProvider)}
            onPick={onPick}
          />
        ) : providerSettingsSessions ? (
          <ProviderSettingsPanel
            compact
            owner={providerSettingsSessions}
            providerId={keyProvider}
            onSaved={(saved) => {
              if (saved.configured) onSaved();
            }}
            onCancel={() => setKeyProvider(null)}
          />
        ) : (
          <p role="status">Keys can be added once Row-Bot is connected.</p>
        )}
      </div>
    );
  return (
    <div className="first-run-panel-body">
      <ul className="first-run-providers" aria-label="Providers">
        {RECOMMENDED_KEY_PROVIDERS.map((id) => (
          <li key={id}>
            <button
              type="button"
              className="first-run-provider"
              onClick={() => setKeyProvider(id)}
            >
              <span>{label(id)}</span>
              {connected.has(id) && (
                <span className="first-run-model-tag">Connected</span>
              )}
              <BillingTag billing={billing(id) ?? 'pay_per_use'} />
            </button>
          </li>
        ))}
      </ul>
      <Disclosure summary="More providers">
        <ul className="first-run-providers" aria-label="More providers">
          {more.map((id) => (
            <li key={id}>
              <button
                type="button"
                className="first-run-provider"
                onClick={() => setKeyProvider(id)}
              >
                <span>{label(id)}</span>
                {connected.has(id) && (
                  <span className="first-run-model-tag">Connected</span>
                )}
                <BillingTag billing={billing(id)} />
              </button>
            </li>
          ))}
        </ul>
      </Disclosure>
    </div>
  );
}

type Hosted = 'chatgpt' | 'claude' | 'key' | 'grok' | 'free';

/**
 * The hosted first run's ChatGPT button: the Codex sign-in, which works on
 * every plan. OpenAI's "Sign in with ChatGPT" words belong to its official
 * programme only, which a managed host doesn't offer (C1).
 */
export const USE_MY_CHATGPT_PLAN = 'Use my ChatGPT plan';

/** A promise the click that starts ChatGPT's sign-in copies from (U3). */
function deferred() {
  let resolve: (value: string) => void = () => undefined;
  let reject: () => void = () => undefined;
  const promise = new Promise<string>((done, fail) => {
    resolve = done;
    reject = () => fail(new Error('not started'));
  });
  promise.catch(() => undefined);
  return { promise, resolve, reject };
}

/** Opens a sign-in page in a new tab; false when the browser blocked it. */
function openSignInPage(url: string | null | undefined): boolean {
  if (!url) return false;
  try {
    const opened = window.open(url, '_blank');
    if (!opened) return false;
    opened.opener = null;
    return true;
  } catch {
    return false;
  }
}

/**
 * U3, a hosted first run: two big buttons, "Use my ChatGPT plan" and "Use my
 * Claude plan"; "Other ways" holds an API key, your own model server and Grok.
 * Models can't run on the server itself, so there is no local choice: one
 * quiet line says so and points to the desktop app.
 */
function HostedChoices({
  cards,
  connected,
  listed,
  onListedClose,
  reload,
  signedIn,
  pick,
  keyPanel,
  endpointModels,
  setUpLater,
  trialNote,
}: {
  cards: ProviderLiveCard[];
  connected: Set<string>;
  listed: string | null;
  onListedClose: () => void;
  reload: () => Promise<void>;
  signedIn: (providerId: string) => void;
  pick: (modelRef: string, label: string) => void;
  keyPanel: ReactNode;
  endpointModels: ReactNode;
  setUpLater: ReactNode;
  /** A host's trial server: what works there (A4). */
  trialNote?: ReactNode;
}) {
  const { controller, subscriptionAccountsOwner } = useRuntime();
  const writer = useContext(RuntimeContext)?.platform.writeClipboard;
  const [path, setPath] = useState<Hosted | null>(null);
  const [checkingClaude, setCheckingClaude] = useState(false);
  const [copied, setCopied] = useState(false);
  const code = useRef<ReturnType<typeof deferred> | null>(null);
  const copying = useRef<Promise<boolean>>(Promise.resolve(false));
  const continued = useRef(new Set<string>());
  const provider =
    path === 'chatgpt'
      ? 'codex'
      : path === 'claude'
        ? 'claude_subscription'
        : path === 'grok'
          ? 'xai_oauth'
          : null;

  // A sign-in that connects (here, or already before) carries straight on.
  useEffect(() => {
    if (!provider || !connected.has(provider)) return;
    if (continued.current.has(provider)) return;
    continued.current.add(provider);
    signedIn(provider);
  }, [provider, connected, signedIn]);

  /** Inside the click: copy ChatGPT's code the moment the server has it. */
  function prepareCopy() {
    code.current?.reject();
    const next = deferred();
    code.current = next;
    setCopied(false);
    copying.current = copyTextLater(next.promise, writer);
  }

  function started(flow: SubscriptionFlowSnapshot | null) {
    if (!flow) {
      code.current?.reject();
      return;
    }
    if (flow.device_code) {
      code.current?.resolve(flow.device_code);
      // Copy first: the new tab takes the focus a copy needs.
      void copying.current.then((done) => {
        setCopied(done);
        openSignInPage(flow.authorization_url);
      });
    } else openSignInPage(flow.authorization_url);
  }

  function choose(next: Hosted) {
    if (next === 'chatgpt' && path !== 'chatgpt' && !connected.has('codex'))
      prepareCopy();
    setPath(next);
  }

  const session = subscriptionAccountsOwner?.get();
  const signIn = (id: 'codex' | 'xai_oauth') =>
    session ? (
      <SubscriptionAccounts
        key={id}
        compact
        autoStart
        quiet
        remote
        initialProvider={id}
        initialAction="connect"
        guide={id === 'codex' ? (copied ? CODE_COPIED : CODE_NOT_COPIED) : null}
        beforeStart={id === 'codex' ? prepareCopy : undefined}
        onStarted={started}
        session={session}
        load={controller.subscriptionAccounts}
        review={controller.reviewSubscriptionAction}
        apply={controller.applySubscriptionAction}
        readFlow={controller.subscriptionFlow}
        cancel={controller.cancelSubscriptionFlow}
        cancelStart={controller.cancelSubscriptionStart}
        receipt={controller.subscriptionReceipt}
        onSaved={() => void reload()}
        onClose={() => setPath(null)}
        closeLabel="Back"
      />
    ) : (
      <p role="status">Signing in is available once Row-Bot is connected.</p>
    );

  const panel = (body: ReactNode, label: string) => (
    <section className="first-run-panel" aria-label={label}>
      {body}
    </section>
  );
  const listedLabel = listed ? (SIGN_IN_LABELS[listed] ?? listed) : '';

  return (
    <section className="first-run first-run-hosted" aria-label="First run">
      <header className="first-run-header">
        <StepTitle>How should Row-Bot think?</StepTitle>
        <p>
          Sign in with a plan you already have, or try it free. You can add
          others later.
        </p>
      </header>
      <div
        className="first-run-big"
        role="group"
        aria-label="How should Row-Bot think?"
      >
        <button
          type="button"
          className="first-run-big-choice"
          aria-pressed={path === 'chatgpt'}
          onClick={() => choose('chatgpt')}
        >
          <LogIn size={20} aria-hidden />
          <span>{USE_MY_CHATGPT_PLAN}</span>
        </button>
        <button
          type="button"
          className="first-run-big-choice"
          aria-pressed={path === 'claude'}
          onClick={() => choose('claude')}
        >
          <BadgeCheck size={20} aria-hidden />
          <span>{USE_MY_CLAUDE_PLAN}</span>
        </button>
        <button
          type="button"
          className="first-run-big-choice first-run-big-choice-wide"
          aria-pressed={path === 'free'}
          onClick={() => choose('free')}
        >
          <Sparkles size={20} aria-hidden />
          <span>No plan? Try it free</span>
        </button>
      </div>
      {listed &&
        panel(
          <div className="first-run-panel-body">
            <ProviderModels
              key={listed}
              providerId={listed}
              label={listedLabel}
              onPick={pick}
            />
            <Button
              variant="ghost"
              className="small first-run-back"
              onClick={() => {
                // Back to the two buttons; the same one carries on again.
                if (listed) continued.current.delete(listed);
                setPath(null);
                onListedClose();
              }}
            >
              <ArrowLeft size={14} aria-hidden /> Back
            </Button>
          </div>,
          `${listedLabel} models`,
        )}
      {!listed &&
        path === 'chatgpt' &&
        !connected.has('codex') &&
        panel(
          <div className="stack">
            {signIn('codex')}
            <ChatGptPicturesNote />
          </div>,
          USE_MY_CHATGPT_PLAN,
        )}
      {!listed &&
        path === 'claude' &&
        !connected.has('claude_subscription') &&
        panel(
          <div className="stack">
            <p>{CLAUDE_PLAN_SUMMARY}</p>
            <ClaudePlanSetup
              autoStart
              plan={
                cards.find((card) => card.provider_id === 'claude_subscription')
                  ?.claude_plan
              }
              checking={checkingClaude}
              onCheck={() => {
                setCheckingClaude(true);
                void reload().finally(() => setCheckingClaude(false));
              }}
            />
          </div>,
          USE_MY_CLAUDE_PLAN,
        )}
      {!listed &&
        path === 'free' &&
        panel(
          <TryFreePanel
            connected={connected.has('openrouter')}
            models={
              <ProviderModels
                providerId="openrouter"
                label="OpenRouter"
                free
                onPick={pick}
              />
            }
            onConnected={() => void reload()}
            onUseKey={() => choose('key')}
          />,
          'Try it free',
        )}
      <Disclosure
        className="first-run-other"
        summary="Other ways"
        defaultOpen={path === 'key' || path === 'grok'}
      >
        <ul className="first-run-other-list" aria-label="Other ways">
          <li>
            <button
              type="button"
              className="first-run-other-choice"
              aria-pressed={path === 'key'}
              onClick={() => choose('key')}
            >
              <KeyRound size={18} aria-hidden />
              <span>
                <strong>Use an API key</strong>
                <small>OpenAI, Anthropic, Google, OpenRouter and more</small>
              </span>
            </button>
          </li>
          <li>
            <Link
              className="first-run-other-choice"
              to="/settings/models?add=custom-endpoint&type=ollama&from=setup"
            >
              <Server size={18} aria-hidden />
              <span>
                <strong>Use my own model server</strong>
                <small>Ollama, llama.cpp, vLLM, LM Studio and more</small>
              </span>
            </Link>
            <a
              className="first-run-other-guide"
              href={OWN_MODEL_SERVER_GUIDE}
              target="_blank"
              rel="noopener noreferrer"
            >
              How to reach it safely
            </a>
          </li>
          <li>
            <button
              type="button"
              className="first-run-other-choice"
              aria-pressed={path === 'grok'}
              onClick={() => choose('grok')}
            >
              <Sparkles size={18} aria-hidden />
              <span>
                <strong>Sign in with Grok</strong>
                <small>Your xAI account</small>
              </span>
            </button>
          </li>
        </ul>
        {!listed && path === 'key' && panel(keyPanel, 'Use an API key')}
        {!listed &&
          path === 'grok' &&
          !connected.has('xai_oauth') &&
          panel(signIn('xai_oauth'), 'Sign in with Grok')}
      </Disclosure>
      {endpointModels}
      <p className="first-run-note">
        <Cpu size={14} aria-hidden />
        <span>
          Running models on this server needs a GPU. Use your own model server,
          or{' '}
          <a href={DESKTOP_APP_URL} target="_blank" rel="noopener noreferrer">
            get the desktop app →
          </a>
        </span>
      </p>
      {trialNote}
      <footer className="first-run-footer">{setUpLater}</footer>
    </section>
  );
}

/**
 * A step's title. When the step before it took the focused button away, or the
 * page just opened, the title takes the focus: it is read out, and Tab goes on
 * from here instead of from the top of the page (U48).
 */
function StepTitle({ children }: { children: ReactNode }) {
  const title = useRef<HTMLHeadingElement>(null);
  const words = [children].flat().join('');
  useEffect(() => {
    if (!document.activeElement || document.activeElement === document.body)
      title.current?.focus({ preventScroll: true });
  }, [words]);
  return (
    <h1 ref={title} tabIndex={-1}>
      {children}
    </h1>
  );
}

/**
 * The first run (decision 10): one question, "How should Row-Bot think?".
 * The pick becomes the default, a quick test runs, then Home opens. The only
 * extra step is an import offer when another assistant's data is found.
 */
export default function FirstRun({
  snapshot,
  actions,
}: {
  snapshot: OnboardingSnapshot;
  actions: FirstRunActions;
}) {
  const { controller, subscriptionAccountsOwner } = useRuntime();
  const navigate = useNavigate();
  const workspace = useWorkspaceActions();
  const place = usePlace();
  const mayAct = useMayAct();
  // A known host runs this Row-Bot (U3): two big buttons, and no local runtime.
  const host = snapshot.host_name ?? null;
  const runtime = useLocalRuntime(!host);
  const local = useLocalModelRuntime(!host, 5000);
  const backgroundUpdates = useBackgroundUpdates();
  const { cards, reload } = useProviderCards();
  const [path, setPath] = useState<Path | null>(null);
  const [subscription, setSubscription] = useState<Subscription>('codex');
  // ChatGPT's two ways in (C1), Codex first.
  const [chatgptRoute, setChatgptRoute] = useState<ChatGptRoute>('codex');
  const chosen = subscription === 'codex' ? chatgptRoute : subscription;
  const [keyProvider, setKeyProvider] = useState<string | null>(null);
  // A reload at the import question asks it again.
  const [waitingImport] = useState(importWaiting);
  const [step, setStep] = useState<Step>(
    waitingImport ? { kind: 'import' } : { kind: 'pick' },
  );
  const [checkingClaude, setCheckingClaude] = useState(false);
  // A hosted sign-in whose provider had no model ready to start on: its list.
  const [listed, setListed] = useState<string | null>(null);
  const importSources = useRef(waitingImport ?? snapshot.import_sources ?? []);
  const asking = step.kind === 'import';
  // With the question itself, not after it is drawn: an answer comes later.
  useLayoutEffect(() => {
    if (!asking) return;
    keepImportWaiting(importSources.current);
    // Answered, or the person went elsewhere; a reload doesn't get here.
    return () => keepImportWaiting(null);
  }, [asking]);
  const connected = useMemo(
    () =>
      new Set(
        cards.filter((card) => card.configured).map((card) => card.provider_id),
      ),
    [cards],
  );
  const billing = (id: string) =>
    cards.find((card) => card.provider_id === id)?.billing ?? null;
  const endpoints = cards.filter(
    (card) => card.group === 'custom' && card.configured,
  );
  // Ollama running with models says so; then a model Row-Bot downloaded or is
  // downloading. With no Ollama here, the model Row-Bot can download itself,
  // and Ollama is named only where it is installed: Row-Bot runs models itself
  // (E1), so "Ollama isn't installed" would read as something missing.
  const inDocker = useInDocker();
  const ownStatus = inDocker ? undefined : downloadWords(local.view);
  const localStatus =
    runtime?.state === 'running' && runtime.models.length > 0
      ? ollamaWords(runtime)
      : ownStatus &&
          (downloadProgressWords(local.view) ||
            runtime?.state === 'not_installed')
        ? ownStatus
        : inDocker ||
            runtime?.state === 'running' ||
            runtime?.state === 'installed'
          ? ollamaWords(runtime, inDocker)
          : undefined;

  /** A refusal, not the model: a window that isn't signed in can only look. */
  function refused(label: string, cause: unknown) {
    const error = clientError(cause);
    setStep({
      kind: 'failed',
      label,
      detail: error.message,
      onlyLooks: error.code === 'sign_in_required',
    });
  }

  async function pick(modelRef: string, label: string) {
    setStep({ kind: 'testing', label });
    try {
      await actions.choose(modelRef);
    } catch (cause) {
      refused(label, cause);
      return;
    }
    await verify(label);
  }

  /** The quick test, then the first chat (or the import offer). */
  async function verify(label: string, connected?: string) {
    setStep({ kind: 'testing', label, connected });
    let result: { ok: boolean; detail: string } | null;
    try {
      result = (await controller.testChosenModel()) ?? null;
    } catch (cause) {
      refused(label, cause);
      return;
    }
    if (!result?.ok) {
      setStep({
        kind: 'failed',
        label,
        detail: result?.detail || `${label} didn't answer.`,
      });
      return;
    }
    try {
      await actions.finish();
    } catch (cause) {
      refused(label, cause);
      return;
    }
    void controller.refreshChoices().catch(() => undefined);
    if (importSources.current.length) setStep({ kind: 'import' });
    else openFirstChat();
  }

  /**
   * Straight into a chat with one suggested first message (U3; on the desktop
   * too, First run P2-2): the "it works" moment. The person who was in a chat
   * goes back to it, where their message waits (U173): it stays the open one
   * behind Setup, until it is deleted or they open another.
   */
  function openFirstChat() {
    keepImportWaiting(null);
    const open = controller.getSnapshot?.()?.selectedConversationId;
    const from = setupOpenedFrom();
    openedSetupFrom(null);
    if (open) {
      const { text, attachments } = controller.getDraft(open);
      if (open === from || text.trim() || attachments.length) {
        markFirstChat();
        // It was read before there was a model.
        void controller.refreshWorkspace();
        navigate(`/conversations/${encodeURIComponent(open)}`, {
          replace: true,
        });
        return;
      }
    }
    if (workspace?.newChat) {
      markFirstChat();
      workspace.newChat();
    } else navigate('/', { replace: true });
  }

  /**
   * A hosted sign-in finished: load the provider's models, start on its own
   * first pick and test it. With none ready yet, its models are listed.
   */
  async function signedIn(providerId: string) {
    const label = SIGN_IN_LABELS[providerId] ?? providerId;
    setStep({ kind: 'testing', label, connected: label });
    try {
      await controller.refreshLiveProvider(providerId).catch(() => null);
      for (let tries = 0; tries < 90; tries += 1) {
        const state = await controller.liveProviderRefresh();
        if (!state?.running) break;
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
      }
      if (!actions.chooseSuggested) throw new Error('unavailable');
      await actions.chooseSuggested(providerId);
    } catch {
      setListed(providerId);
      setStep({ kind: 'pick' });
      return;
    }
    await verify(label, label);
  }

  if (step.kind === 'testing' || step.kind === 'failed')
    return (
      <section className="first-run" aria-label="First run">
        <header className="first-run-header">
          <StepTitle>
            {step.kind === 'testing'
              ? 'Checking the model'
              : step.onlyLooks
                ? 'This window can only look'
                : 'That model didn’t answer'}
          </StepTitle>
        </header>
        {step.kind === 'testing' && step.connected && (
          <p className="first-run-connected" role="status">
            <StatusDot
              tone="success"
              label={`Connected to ${step.connected}`}
              showLabel
            />
          </p>
        )}
        {step.kind === 'testing' ? (
          <p className="first-run-waiting" role="status">
            <Loader2 size={16} className="spin" aria-hidden /> Sending{' '}
            {step.label} a short test message.
            {!host &&
              ' A local model can take a minute to load the first time.'}
          </p>
        ) : (
          <div className="first-run-panel-body" role="alert">
            <p>{step.detail}</p>
            {/* Trying again here would be refused the same way. */}
            {step.onlyLooks ? null : (
              <div className="actions">
                <Button
                  variant="primary"
                  onClick={() => void verify(step.label)}
                >
                  Try again
                </Button>
                <Button onClick={() => setStep({ kind: 'pick' })}>
                  Choose another model
                </Button>
              </div>
            )}
          </div>
        )}
      </section>
    );

  if (step.kind === 'import') {
    const source = importSources.current[0];
    return (
      <section className="first-run" aria-label="First run">
        <header className="first-run-header">
          <StepTitle>Bring your {source.label} data along?</StepTitle>
          <p>
            Row-Bot found {source.label} {place.on}. Import its memories,
            persona and skills now, or later from Settings › Data.
          </p>
        </header>
        <div className="actions">
          <Button
            variant="primary"
            onClick={() => {
              keepImportWaiting(null);
              // The first chat after the import still has its suggestion.
              markFirstChat();
              navigate('/settings/data#import-everything');
            }}
          >
            Import from {source.label}
          </Button>
          <Button onClick={openFirstChat}>Not now</Button>
        </div>
      </section>
    );
  }

  const setUpLater = (
    <button
      type="button"
      className="first-run-later"
      onClick={() => {
        deferSetup(controller.getSnapshot().handshake?.instance_id);
        navigate('/');
      }}
    >
      Set up later
    </button>
  );
  const endpointModels = endpoints.length > 0 && (
    <section className="first-run-panel" aria-label="Your endpoints">
      {endpoints.map((card) => (
        <ProviderModels
          key={card.provider_id}
          providerId={card.provider_id}
          label={card.display_name}
          onPick={pick}
        />
      ))}
    </section>
  );
  const keyPanel = (
    <KeyPanel
      keyProvider={keyProvider}
      setKeyProvider={setKeyProvider}
      cards={cards}
      connected={connected}
      billing={billing}
      onPick={pick}
      onSaved={() => void reload()}
    />
  );

  if (host)
    return (
      <HostedChoices
        cards={cards}
        connected={connected}
        listed={listed}
        onListedClose={() => setListed(null)}
        reload={reload}
        signedIn={(providerId) => void signedIn(providerId)}
        pick={pick}
        keyPanel={keyPanel}
        endpointModels={endpointModels}
        setUpLater={setUpLater}
        trialNote={
          snapshot.host_trial && (
            <HostTrialNote trial={snapshot.host_trial} hostName={host} />
          )
        }
      />
    );

  return (
    <section className="first-run" aria-label="First run">
      <header className="first-run-header">
        <StepTitle>How should Row-Bot think?</StepTitle>
        <p>
          Pick one to get started. The model you choose becomes the default; you
          can add others later.
        </p>
      </header>
      {!mayAct && place.kind === 'this_computer' && (
        <ViewOnlySetupNote platform={runtime?.platform} />
      )}
      <div
        className="first-run-choices"
        role="group"
        aria-label="How should Row-Bot think?"
      >
        <ChoiceCard
          icon={HardDrive}
          title={`On ${place.name}`}
          detail={
            place.kind === 'this_computer'
              ? 'Private and free. No account needed.'
              : 'Free, and your chats go to no AI provider.'
          }
          status={localStatus}
          pressed={path === 'local'}
          onClick={() => setPath('local')}
        />
        <ChoiceCard
          icon={BadgeCheck}
          title="With my subscription"
          detail="ChatGPT, Claude or Grok."
          pressed={path === 'subscription'}
          onClick={() => setPath('subscription')}
        />
        <ChoiceCard
          icon={KeyRound}
          title="With an API key"
          detail="OpenAI, Anthropic, Google, OpenRouter and more."
          pressed={path === 'key'}
          onClick={() => setPath('key')}
        />
        <ChoiceCard
          icon={Sparkles}
          title="Try it free"
          detail="Free models with a free OpenRouter account."
          pressed={path === 'free'}
          onClick={() => setPath('free')}
        />
      </div>
      {path && (
        <section
          className="first-run-panel"
          aria-label={
            path === 'local'
              ? `On ${place.name}`
              : path === 'subscription'
                ? 'With my subscription'
                : path === 'free'
                  ? 'Try it free'
                  : 'With an API key'
          }
        >
          {path === 'local' && (
            <LocalPanel runtime={runtime} local={local} onPick={pick} />
          )}
          {path === 'subscription' && (
            <div className="first-run-panel-body">
              <Segmented
                label="Subscription"
                value={subscription}
                onChange={setSubscription}
                options={SUBSCRIPTIONS.map((item) => ({ ...item }))}
              />
              {subscription === 'codex' && (
                <ChatGptRoutePicker
                  value={chatgptRoute}
                  onChange={setChatgptRoute}
                  connected={connected}
                />
              )}
              {connected.has(chosen) ? (
                <ProviderModels
                  key={chosen}
                  providerId={chosen}
                  label={
                    chosen === 'chatgpt_siwc'
                      ? CHATGPT_ROUTE_TITLES.chatgpt_siwc
                      : SUBSCRIPTIONS.find((item) => item.value === chosen)!
                          .label
                  }
                  onPick={pick}
                />
              ) : chosen === 'claude_subscription' ? (
                <div className="stack">
                  <p>{CLAUDE_PLAN_SUMMARY}</p>
                  <ClaudePlanSetup
                    plan={
                      cards.find(
                        (card) => card.provider_id === 'claude_subscription',
                      )?.claude_plan
                    }
                    checking={checkingClaude}
                    onCheck={() => {
                      setCheckingClaude(true);
                      void reload().finally(() => setCheckingClaude(false));
                    }}
                  />
                </div>
              ) : subscriptionAccountsOwner?.get() ? (
                <SubscriptionAccounts
                  key={chosen}
                  compact
                  initialProvider={chosen}
                  initialAction="connect"
                  session={subscriptionAccountsOwner.get()!}
                  load={controller.subscriptionAccounts}
                  review={controller.reviewSubscriptionAction}
                  apply={controller.applySubscriptionAction}
                  readFlow={controller.subscriptionFlow}
                  cancel={controller.cancelSubscriptionFlow}
                  cancelStart={controller.cancelSubscriptionStart}
                  receipt={controller.subscriptionReceipt}
                  onSaved={() => void reload()}
                  onClose={() => setPath(null)}
                  closeLabel="Back"
                />
              ) : (
                <p role="status">
                  Signing in is available once Row-Bot is connected.
                </p>
              )}
              {chosen === 'codex' && <ChatGptPicturesNote />}
            </div>
          )}
          {path === 'key' && keyPanel}
          {path === 'free' && (
            <TryFreePanel
              connected={connected.has('openrouter')}
              models={
                <ProviderModels
                  providerId="openrouter"
                  label="OpenRouter"
                  free
                  onPick={pick}
                />
              }
              onConnected={() => void reload()}
              onUseKey={() => {
                setKeyProvider('openrouter');
                setPath('key');
              }}
            />
          )}
        </section>
      )}
      {endpointModels}
      <footer className="first-run-footer">
        <Link to="/settings/models?add=custom-endpoint&from=setup">
          Other (custom endpoint)
        </Link>
        <span aria-hidden>·</span>
        {setUpLater}
      </footer>
      {backgroundUpdates && (
        <p className="first-run-note">
          <Download size={14} aria-hidden />
          <span>
            Row-Bot downloads updates in the background. You can turn this off
            in <Link to="/settings/updates">Settings › Updates</Link>.
          </span>
        </p>
      )}
    </section>
  );
}
