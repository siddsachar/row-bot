import { Cloud, HardDrive, Server, type LucideIcon } from 'lucide-react';
import type { CachedModelRow, ModelChoice } from '../../api/types';
import { humanizeToken } from '../../ui/format';

/**
 * The icon for where a model runs, as far as Row-Bot knows: this computer, a
 * server the person connected, or a provider's cloud. None when it doesn't know.
 */
export function modelPlaceIcon(
  place: ModelChoice['execution_location'],
): LucideIcon | null {
  switch (place) {
    case 'local':
      return HardDrive;
    case 'remote':
      return Server;
    case 'cloud':
      return Cloud;
    default:
      return null;
  }
}

/**
 * Whether a catalog row's model can be chosen: ready, or a server's model
 * Row-Bot checks when it is first used ("unknown" until then).
 */
export function modelUsable(row: CachedModelRow): boolean {
  return (
    row.configured &&
    (row.runtime_ready || row.runtime_state === 'unknown') &&
    row.installed !== false
  );
}

/** "Claude Opus 4.8 - Claude Subscription" → name and provider label. */
export function splitModelLabel(label: string): {
  name: string;
  provider: string;
} {
  const at = label.lastIndexOf(' - ');
  return at > 0
    ? { name: label.slice(0, at).trim(), provider: label.slice(at + 3).trim() }
    : { name: label.trim(), provider: '' };
}

/** Providers used with the person's own account: their fix says Sign in again, never Reconnect. */
const ACCOUNT_PROVIDERS = new Set([
  'codex',
  'chatgpt_siwc',
  'claude_subscription',
  'xai_oauth',
]);
/** The fix for a provider that isn't connected any more: an account signs in, a key or a server reconnects. */
export function reconnectWords(providerId?: string | null): string {
  return providerId && ACCOUNT_PROVIDERS.has(providerId)
    ? 'Sign in again'
    : 'Reconnect';
}

/** A provider's sheet in Settings › Models (its connection and models), or the page. */
export function providerSheetPath(providerId?: string | null): string {
  // A server of your own (Run on this computer's among them) has no provider sheet: its Probe is in
  // Custom endpoints, which this jumps to (G15).
  if (providerId?.startsWith('custom_openai_'))
    return '/settings/models#custom-endpoints';
  return providerId
    ? `/settings/models?provider=${encodeURIComponent(providerId)}`
    : '/settings/models';
}

/** A short display name for a model reference outside the catalog. */
export function modelRefName(ref: string | undefined | null): string {
  if (!ref) return '';
  return ref.startsWith('model:')
    ? ref.split(':').slice(2).join(':') || ref
    : ref;
}

export type ModelGroup = {
  id: string;
  label: string;
  connected: boolean;
  /** Its models run on this computer. */
  local: boolean;
  models: ModelChoice[];
};

/** A group's name when its models' labels carry none. */
const PROVIDER_NAMES: Record<string, string> = {
  // ChatGPT's official sign-in is its own group, beside the Codex one (C1).
  chatgpt_siwc: 'ChatGPT (official)',
};

/** Provider groups in catalog order; connected providers first. */
export function groupModels(models: readonly ModelChoice[]): ModelGroup[] {
  const groups = new Map<string, ModelGroup>();
  for (const model of models) {
    let group = groups.get(model.provider_id);
    if (!group) {
      group = {
        id: model.provider_id,
        label:
          splitModelLabel(model.label).provider ||
          PROVIDER_NAMES[model.provider_id] ||
          humanizeToken(model.provider_id),
        connected: false,
        local: false,
        models: [],
      };
      groups.set(model.provider_id, group);
    }
    group.models.push(model);
    if (model.available) group.connected = true;
    if (model.execution_location === 'local') group.local = true;
  }
  const ordered = [...groups.values()];
  return [
    ...ordered.filter((group) => group.connected),
    ...ordered.filter((group) => !group.connected),
  ];
}

/**
 * Your starred models first, in their order, then the rest as listed: for
 * lists that can't group, such as a workflow's model.
 */
export function favouritesFirst<T extends Pick<ModelChoice, 'favourite_rank'>>(
  models: readonly T[],
): T[] {
  const favourites = models
    .filter((model) => model.favourite_rank != null)
    .sort((a, b) => (a.favourite_rank ?? 0) - (b.favourite_rank ?? 0));
  return [
    ...favourites,
    ...models.filter((model) => model.favourite_rank == null),
  ];
}

/** One model reached through several providers: the route shown, then the rest. */
export type ModelRoutes<T extends ModelChoice = ModelChoice> = {
  first: T;
  others: T[];
};

// Prefixes that name where a model runs, not who made it: Requesty's
// "vertex/claude-fable-5", "fireworks/qwen3.8-max"; Fireworks' own paths.
const HOSTS = new Set([
  'accountsfireworksmodels',
  'accountsfireworksrouters',
  'azure',
  'bedrock',
  'deepinfra',
  'fireworks',
  'groq',
  'nebius',
  'novita',
  'parasail',
  'runware',
  'tensorx',
  'together',
  'vertex',
]);
// One maker, several spellings across providers.
const MAKERS: Record<string, string> = {
  alibaba: 'qwen',
  deepseekai: 'deepseek',
  metallama: 'meta',
  minimaxai: 'minimax',
  mistralai: 'mistral',
  moonshotai: 'moonshot',
  spacexai: 'xai',
  zai: 'zai',
  zhipu: 'zai',
  zhipuai: 'zai',
};

/**
 * "anthropic/claude-opus-4.7" → maker "anthropic", name "claudeopus47"; a
 * host prefix ("vertex/…") and a region ("…@us-east-1") are not part of it.
 */
function routeName(ref: string): { maker: string; name: string } | null {
  if (!ref.startsWith('model:')) return null;
  const id = ref.split(':').slice(2).join(':').toLowerCase();
  const slash = id.lastIndexOf('/');
  const name = id
    .slice(slash + 1)
    .replace(/@.*$/, '')
    .replace(/[^a-z0-9]/g, '');
  if (!name) return null;
  const clean = (part: string) => part.replace(/[^a-z0-9]/g, '');
  const prefix = slash > 0 ? id.slice(0, slash) : '';
  // "groq/openai/gpt-oss-120b": the maker is the last part that isn't a host.
  const maker = HOSTS.has(clean(prefix))
    ? ''
    : (prefix
        .split('/')
        .map(clean)
        .filter((part) => part && !HOSTS.has(part))
        .at(-1) ?? '');
  return { maker: MAKERS[maker] ?? maker, name };
}

/** Your plan, this computer, the maker's own API, then a router; unavailable last. */
function routeOrder(model: ModelChoice, maker: string) {
  if (!model.available) return 4;
  if (model.billing === 'subscription') return 0;
  if (model.billing === 'local') return 1;
  return maker ? 3 : 2;
}

/**
 * Folds the same model offered by several providers into one entry (§4.4):
 * "claude-opus-4-7", "anthropic/claude-opus-4.7" and Requesty's
 * "vertex/claude-opus-4-7@us-east-1" are one model, but two
 * makers' models of one name stay apart. The route shown is the current
 * one, then a starred one, then by `routeOrder`. Display only: each route
 * keeps its own reference, and nothing switches routes by itself.
 */
export function foldRoutes<T extends ModelChoice>(
  models: readonly T[],
  current?: string,
): ModelRoutes<T>[] {
  const named = new Map<string, { model: T; maker: string }[]>();
  const alone: T[] = [];
  for (const model of models) {
    const parsed = routeName(model.model_ref);
    if (!parsed) alone.push(model);
    else
      named
        .set(parsed.name, named.get(parsed.name) ?? [])
        .get(parsed.name)!
        .push({ model, maker: parsed.maker });
  }
  const sets: { model: T; maker: string }[][] = [];
  for (const routes of named.values()) {
    const makers = new Set(routes.map((route) => route.maker).filter(Boolean));
    if (makers.size <= 1) sets.push(routes);
    else
      for (const maker of makers)
        sets.push(routes.filter((route) => route.maker === maker));
    // With two makers, a route that names none could be either: it stays alone.
    if (makers.size > 1)
      alone.push(...routes.filter((route) => !route.maker).map((r) => r.model));
  }
  const rank = (route: { model: T; maker: string }) => [
    route.model.model_ref === current ? 0 : 1,
    route.model.favourite_rank != null && route.model.available
      ? route.model.favourite_rank
      : Infinity,
    routeOrder(route.model, route.maker),
  ];
  const byRank = (
    a: { model: T; maker: string },
    b: { model: T; maker: string },
  ) => {
    const [x, y] = [rank(a), rank(b)];
    return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
  };
  const folded = new Map<T, ModelRoutes<T>>();
  for (const routes of sets) {
    // One route per provider: Requesty's other hosts and regions of the
    // same model stay rows of their own rather than look-alike routes.
    const seen = new Set<string>();
    const [first, ...others] = [...routes]
      .sort(byRank)
      .map((r) => r.model)
      .filter((model) => {
        if (!seen.has(model.provider_id)) return seen.add(model.provider_id);
        alone.push(model);
        return false;
      });
    folded.set(routes[0].model, { first, others });
  }
  for (const model of alone) folded.set(model, { first: model, others: [] });
  // In the order the models came, by each one's first appearance.
  return models.flatMap((model) => folded.get(model) ?? []);
}

export function matchesModel(model: ModelChoice, query: string) {
  const terms = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return true;
  const haystack =
    `${model.label} ${model.model_ref} ${model.provider_id}`.toLocaleLowerCase();
  return terms.every((term) => haystack.includes(term));
}

const RECENT_KEY = 'row-bot.recent-models.v1';

/** Recently chosen model references on this device (a per-viewer convenience). */
export function readRecentModels(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
    return Array.isArray(value)
      ? value
          .filter((item): item is string => typeof item === 'string')
          .slice(0, 5)
      : [];
  } catch {
    return [];
  }
}

export function rememberRecentModel(ref: string) {
  try {
    const next = [ref, ...readRecentModels().filter((item) => item !== ref)];
    localStorage.setItem(RECENT_KEY, JSON.stringify(next.slice(0, 5)));
  } catch {
    /* The list is a convenience; private browsing simply has none. */
  }
}
