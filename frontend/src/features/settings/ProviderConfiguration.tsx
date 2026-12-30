import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  Network,
  Plus,
  Search,
  RefreshCw,
  FlaskConical,
  Pencil,
  Trash2,
  ListChecks,
  KeyRound,
  Link,
  MoreHorizontal,
  ShieldAlert,
} from 'lucide-react';
import type {
  ProviderConfigurationPage,
  ProviderEndpointFields,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { usePlace } from '../../api/place';
import { readFirst } from '../../api/read-place';
import {
  Button,
  CompactAction,
  Field,
  Input,
  Menu,
  Select,
  Skeleton,
  StatusDot,
  Toggle,
  type MenuAction,
} from '../../ui/primitives';
import { apiKeyLabel, humanizeToken } from '../../ui/format';
import { ModalTask } from '../../ui/overlays';
import { OWN_MODEL_SERVER_GUIDE } from '../shell/hosted-links';
import { isPublicAddress } from './endpoint-address';
import { localServer } from './local-servers';
import { useInDocker } from '../local-runtime/useInDocker';
import { isTraceEngine } from './trace-engine';
import { plainHttpElsewhere } from './plain-http';
import { PlainHttpWarning } from './PlainHttpWarning';

type Operation =
  | 'provider.endpoint.create'
  | 'provider.endpoint.save'
  | 'provider.endpoint.delete'
  | 'provider.endpoint.probe'
  | 'provider.endpoint.refresh';
type Fields = ProviderEndpointFields | { endpoint_id: string };
type Review = {
  configuration_revision: string;
  operation: string;
  action_digest: string;
  nonce?: string;
};
type Pending = {
  commandId: string;
  operation: Operation;
  revision: string;
  fields: Fields;
  review: Review;
};
const blank = (): ProviderEndpointFields => ({
  endpoint_id: '',
  display_name: '',
  base_url: '',
  profile: 'generic_openai',
  execution_location: 'local',
  enabled: true,
  auth_required: false,
  vision_mode: 'auto',
  tool_mode: 'auto',
  context_window: null,
  reasoning_mode: 'auto',
  thinking_budget: null,
  supports_reasoning_content: false,
  supports_reasoning_replay: false,
  extra_body_json: '{}',
  allow_private_address: false,
  api_format: 'openai',
  anthropic_key_header: 'x-api-key',
  model_names: [],
});

/** An endpoint's id, made from its name ("Home GPU" → home-gpu); the server accepts only these letters. */
const endpointIdFrom = (name: string) =>
  name
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
    .slice(0, 60)
    .replace(/[-_]+$/, '') || 'server';
/** That id, or the next free one: home-gpu-2. */
function uniqueId(id: string, taken: ReadonlySet<string>) {
  let free = id;
  for (let n = 2; taken.has(free); n++) free = `${id}-${n}`;
  return free;
}

/** Ollama has no server type of its own: Row-Bot talks to its OpenAI-compatible
 * API at its `/v1` address, so the choice saves as OpenAI-compatible. */
const OLLAMA = 'ollama';
const sendable = (draft: ProviderEndpointFields): ProviderEndpointFields => ({
  ...structuredClone(draft),
  profile: draft.profile === OLLAMA ? 'generic_openai' : draft.profile,
  model_names: (draft.model_names ?? [])
    .map((name) => name.trim())
    .filter(Boolean),
});
const speaksAnthropic = (draft: ProviderEndpointFields) =>
  draft.api_format === 'anthropic';
/** OpenAI-compatible and Ollama first, then the others by name. */
function serverTypes(page: ProviderConfigurationPage | null) {
  const types = (page?.profiles ?? [])
    .filter(({ id }) => id !== 'generic_openai')
    .map(({ id, name }) => ({ value: id, label: name }))
    .sort((a, b) =>
      a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }),
    );
  const generic = page?.profiles.find(({ id }) => id === 'generic_openai');
  return [
    ...(generic ? [{ value: generic.id, label: generic.name }] : []),
    { value: OLLAMA, label: 'Ollama' },
    ...types,
  ];
}
function serverTypeName(
  page: ProviderConfigurationPage | null,
  fields: ProviderEndpointFields,
) {
  const id = fields.profile;
  if (speaksAnthropic(fields)) return 'Anthropic-compatible';
  return (
    page?.profiles.find((profile) => profile.id === id)?.name ??
    humanizeToken(id)
  );
}
function urlHost(url: string) {
  try {
    return new URL(url).hostname.replace(/^\[|\]$/g, '');
  } catch {
    return url;
  }
}
const possessive = (name: string) =>
  name.endsWith('s') ? `${name}'` : `${name}'s`;
/** Refreshes and probes that end with one of these were refused with a reason: nothing to check again. */
const ENDPOINT_PROBLEMS = new Set([
  'endpoint_unreachable',
  'endpoint_slow',
  'endpoint_key_rejected',
  'endpoint_key_missing',
  'endpoint_no_model_list',
  'endpoint_private_address',
  'endpoint_address_blocked',
]);
const KEY_PROBLEMS = new Set(['endpoint_key_rejected', 'endpoint_key_missing']);
const THIS_SERVER = /^(?:localhost|::1|0\.0\.0\.0|127(?:\.\d+){3})$/;
/** What went wrong with an endpoint at `url`, in words that name it. */
function endpointProblem(
  failure: { code: string; message: string },
  { url, allowed }: { url: string; allowed: boolean },
  hostName: string | null,
) {
  if (!url) return failure.message;
  if (failure.code === 'endpoint_unreachable')
    // A hosted server reaches the endpoint over the internet, unless it runs on the
    // server itself or at a private address its owner allowed.
    return hostName && !allowed && !THIS_SERVER.test(urlHost(url))
      ? `Row-Bot couldn't reach ${url}. Check it's running and reachable from the internet.`
      : `Row-Bot couldn't reach ${url}. Check the address and that the server is running.`;
  if (failure.code === 'endpoint_slow')
    return `${url} took too long to answer Row-Bot's check. Try again when it's less busy.`;
  if (failure.code === 'endpoint_private_address')
    return `${urlHost(url)} is on ${hostName ? possessive(hostName) : "your host's"} private network. Edit the endpoint to allow it.`;
  return failure.message;
}

const probeLabels = {
  agent_ready: 'Agent ready',
  chat_only: 'Chat only',
  unavailable: 'Unavailable',
  unknown: 'Not checked',
} as const;
type State = {
  page: ProviderConfigurationPage | null;
  query: string;
  fields: ProviderEndpointFields;
  revision: string;
  existing: boolean;
  editing: boolean;
  dirty: boolean;
  operation: Operation;
  busy: string;
  error: string;
  notice: string;
  reviewed: Review | null;
  pending: Pending | null;
  active: boolean;
  /** The person chose a new endpoint's Execution location: it no longer follows the address. */
  placeChosen: boolean;
  /** The address the owner is asked about (H16), while asking. */
  ask: string;
  /** The endpoint whose key was refused or is missing, for "Enter API key". */
  keyFor: string;
};
const initial = (): State => ({
  page: null,
  query: '',
  fields: blank(),
  revision: '',
  existing: false,
  editing: false,
  dirty: false,
  operation: 'provider.endpoint.save',
  busy: '',
  error: '',
  notice: '',
  reviewed: null,
  pending: null,
  active: true,
  placeChosen: false,
  ask: '',
  keyFor: '',
});

/** One bounded private configuration editor, retained by the authenticated runtime. */
export class ProviderConfigurationSession {
  private state = initial();
  private listeners = new Set<() => void>();
  private reads = new Set<AbortController>();
  getSnapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  update(patch: Partial<State>) {
    if (!this.state.active) return;
    const candidate = { ...this.state, ...patch };
    if (JSON.stringify(candidate).length > 512 * 1024) {
      this.state = {
        ...this.state,
        error: 'This configuration exceeds the supported editor size.',
      };
    } else this.state = candidate;
    this.listeners.forEach((listener) => listener());
  }
  read() {
    const abort = new AbortController();
    this.reads.add(abort);
    return abort;
  }
  finishRead(abort: AbortController) {
    this.reads.delete(abort);
  }
  /** No key is typed here, and Row-Bot tells any sign-in of one person what became of a save. */
  signedOut() {}
  hasRetained() {
    return !!(this.state.dirty || this.state.pending || this.state.busy);
  }
  dispose() {
    this.reads.forEach((read) => read.abort());
    this.reads.clear();
    this.state = { ...initial(), active: false };
    this.listeners.forEach((listener) => listener());
  }
}

/** The servers are read and none is saved. */
export function useNoServers(session?: ProviderConfigurationSession) {
  return useSyncExternalStore(
    session?.subscribe ?? noSubscription,
    () => session?.getSnapshot().page?.items.length === 0,
  );
}
const noSubscription = () => () => {};
/** Brings the setting a link names to the middle of the form. */
const intoView = (element: HTMLElement | null) => {
  if (element)
    requestAnimationFrame(() =>
      element.scrollIntoView?.({ block: 'center', behavior: 'auto' }),
    );
};

export type ProviderConfigurationProps = {
  compact?: boolean;
  /**
   * Models adds a server from Add a provider › Your server, so the list has no
   * Add of its own and shows only once a server is saved.
   */
  addFromGallery?: boolean;
  /** Open "Add custom endpoint" once the list has loaded (Setup's link). */
  autoAdd?: boolean;
  /** That form was saved or closed: the link is used up. */
  onAutoAdded?: () => void;
  /** Open this saved endpoint at Vision input (the message box's "Open endpoint"). */
  openVisionInput?: string | null;
  /** It opened, or there is no such endpoint any more: the link is used up. */
  onVisionInputOpened?: () => void;
  /** The server type it opens with: a hosted first run's "Use my own model server" picks Ollama (U3). */
  addProfile?: string | null;
  /** A new or edited endpoint answered with its models (not when it couldn't be reached). */
  onModelsReady?: () => void;
  credentialRefreshRequest?: { providerId: string; token: number };
  session?: ProviderConfigurationSession;
  load: (
    query: string,
    cursor?: string,
    signal?: AbortSignal,
  ) => Promise<ProviderConfigurationPage>;
  review: (
    operation: Operation,
    revision: string,
    fields: Fields,
    signal?: AbortSignal,
  ) => Promise<Review>;
  apply: (
    operation: Operation,
    revision: string,
    fields: Fields,
    commandId: string,
    review: Review,
  ) => Promise<{ configuration_revision: string }>;
  receipt: (
    commandId: string,
    signal?: AbortSignal,
  ) => Promise<'completed' | 'rejected' | 'uncertain'>;
  onSaved: () => void;
  onCredentials: (providerId?: string) => void;
  /** The company hosting this Row-Bot, when one is known. */
  hostName?: string | null;
  /** Connect Trace Engine again, for a new key: on the computer it runs on. */
  onReconnectTraceEngine?: () => void;
};

export default function ProviderConfiguration(
  props: ProviderConfigurationProps,
) {
  const local = useRef<ProviderConfigurationSession | null>(null);
  if (!local.current) local.current = new ProviderConfigurationSession();
  const session = props.session ?? local.current;
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  // In Docker, a server's usual address is on the computer that runs Docker.
  const inDocker = useInDocker();
  const place = usePlace();
  const [probeDetails, setProbeDetails] = useState<
    ProviderConfigurationPage['items'][number] | null
  >(null);
  const [removing, setRemoving] = useState<
    ProviderConfigurationPage['items'][number] | null
  >(null);
  const epoch = useRef(0);
  const handledCredentialRefresh = useRef(0);
  const { page, fields, pending, operation } = state;
  const locked = !!state.busy || !!pending || !state.active;
  const autoAdded = useRef(false);
  const { autoAdd, onAutoAdded } = props;
  useEffect(() => {
    if (!autoAdd || state.editing || !autoAdded.current) return;
    onAutoAdded?.();
  }, [autoAdd, onAutoAdded, state.editing]);
  useEffect(() => {
    // A form left open while another page was read is still the link's.
    if (props.autoAdd && state.editing) autoAdded.current = true;
    if (!props.autoAdd || autoAdded.current || !page || locked) return;
    autoAdded.current = true;
    const known = serverTypes(page).some(
      (type) => type.value === props.addProfile,
    );
    // A server on this computer starts with its name and usual address; a hosted
    // Row-Bot's own localhost isn't where it runs.
    const server = localServer(props.addProfile, inDocker);
    // Its id is the server's own name, made unique among the endpoints here.
    const taken = new Set(page.items.map((item) => item.fields.endpoint_id));
    const endpointId = uniqueId(props.addProfile ?? '', taken);
    const usual =
      server && !props.hostName
        ? {
            endpoint_id: endpointId,
            display_name: server.name,
            base_url: server.url,
          }
        : {};
    session.update({
      fields: known
        ? { ...blank(), profile: props.addProfile!, ...usual }
        : blank(),
      revision: page.revision,
      existing: false,
      placeChosen: false,
      editing: true,
      operation: 'provider.endpoint.create',
      reviewed: null,
    });
  }, [
    props.autoAdd,
    props.addProfile,
    props.hostName,
    page,
    locked,
    state.editing,
    session,
    inDocker,
  ]);
  const [atVision, setAtVision] = useState('');
  const { openVisionInput, onVisionInputOpened, load: loadEndpoints } = props;
  const visionAsked = useRef('');
  useEffect(() => {
    if (!openVisionInput) {
      visionAsked.current = '';
      return;
    }
    if (!page || locked || visionAsked.current === openVisionInput) return;
    visionAsked.current = openVisionInput;
    const named = (row: ProviderConfigurationPage['items'][number]) =>
      row.fields.endpoint_id === openVisionInput;
    const abort = session.read();
    // The list shows only its first endpoints: another is asked for by its id.
    // It is what the person pressed for, so neither read waits behind the page's.
    void Promise.resolve(
      page.items.some(named)
        ? page
        : loadEndpoints(openVisionInput, undefined, readFirst(abort.signal)),
    )
      .then((found) => {
        const now = session.getSnapshot();
        if (abort.signal.aborted || !now.active) return;
        const item = found.items.find(named);
        // Unsaved changes in the form stay as they are.
        if (item && !(now.editing && now.dirty)) {
          setAtVision(openVisionInput);
          session.update({
            fields: structuredClone(item.fields),
            revision: found.revision,
            existing: true,
            editing: true,
            operation: 'provider.endpoint.save',
            reviewed: null,
          });
        } else if (!item)
          session.update({ error: 'This endpoint was removed.' });
        onVisionInputOpened?.();
      })
      .catch((cause) => {
        if (!abort.signal.aborted)
          session.update({ error: clientError(cause).message });
      })
      .finally(() => session.finishRead(abort));
  }, [
    openVisionInput,
    onVisionInputOpened,
    loadEndpoints,
    page,
    locked,
    session,
  ]);
  const showVision =
    !!atVision && state.existing && fields.endpoint_id === atVision;
  useEffect(() => {
    if (!state.editing) setAtVision('');
  }, [state.editing]);
  const networkAction =
    operation === 'provider.endpoint.probe' ||
    operation === 'provider.endpoint.refresh';
  const payload = (): Fields =>
    operation === 'provider.endpoint.save' ||
    operation === 'provider.endpoint.create'
      ? sendable(fields)
      : { endpoint_id: fields.endpoint_id };

  async function load(cursor?: string) {
    if (
      !session.getSnapshot().active ||
      session.getSnapshot().busy ||
      session.getSnapshot().pending
    )
      return;
    const abort = session.read();
    session.update({ busy: 'load', error: '' });
    try {
      const result = await props.load(
        session.getSnapshot().query,
        cursor,
        openVisionInput ? readFirst(abort.signal) : abort.signal,
      );
      if (abort.signal.aborted || !session.getSnapshot().active) return;
      if (cursor && result.revision !== session.getSnapshot().page?.revision)
        throw { code: 'cursor_expired' };
      session.update({ page: result });
    } catch (cause) {
      if (!abort.signal.aborted)
        session.update({ error: clientError(cause).message });
    } finally {
      session.finishRead(abort);
      session.update({ busy: '' });
    }
  }
  useEffect(() => {
    epoch.current += 1;
    if (!session.getSnapshot().page && !session.getSnapshot().busy) void load();
    return () => {
      epoch.current += 1;
      if (!props.session) session.dispose();
    };
    // The retained owner survives presentation remounts; callback changes never reload drafts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);

  function changed(patch: Partial<State>) {
    if (!locked)
      session.update({
        ...patch,
        dirty: true,
        reviewed: null,
        error: '',
        notice: '',
        ask: '',
        keyFor: '',
      });
  }
  function field<K extends keyof ProviderEndpointFields>(
    name: K,
    value: ProviderEndpointFields[K],
  ) {
    const next = { ...fields, [name]: value };
    if (name === 'base_url') {
      // An OK for a private address is for that address only (H16).
      next.allow_private_address = false;
      // A saved endpoint keeps its mark.
      if (!state.existing && !state.placeChosen)
        next.execution_location = isPublicAddress(next.base_url)
          ? 'remote'
          : 'local';
    }
    changed({
      fields: next,
      ...(name === 'execution_location' ? { placeChosen: true } : {}),
    });
  }
  /** A new server's id follows its name until the person types one. */
  function rename(name: string) {
    const follows =
      !state.existing &&
      (!fields.endpoint_id ||
        fields.endpoint_id === freeId(fields.display_name));
    changed({
      fields: {
        ...fields,
        display_name: name,
        ...(follows ? { endpoint_id: name.trim() ? freeId(name) : '' } : {}),
      },
    });
  }
  function freeId(name: string) {
    const taken = new Set(page?.items.map((item) => item.fields.endpoint_id));
    return uniqueId(endpointIdFrom(name), taken);
  }
  const hostName = props.hostName ?? null;
  const addressOf = (captured: Fields) => {
    const endpoint =
      'base_url' in captured
        ? captured
        : page?.items.find(
            (item) =>
              'endpoint_id' in captured &&
              item.fields.endpoint_id === captured.endpoint_id,
          )?.fields;
    return {
      url: endpoint?.base_url ?? '',
      allowed: endpoint?.allow_private_address ?? false,
    };
  };
  const keyOf = (captured: Fields, code: string) =>
    KEY_PROBLEMS.has(code) && 'endpoint_id' in captured
      ? `custom_openai_${captured.endpoint_id}`
      : '';
  async function review() {
    if (
      locked ||
      !page ||
      session.getSnapshot().busy ||
      session.getSnapshot().pending
    )
      return;
    const abort = session.read(),
      captured = payload(),
      revision = state.revision || page.revision;
    session.update({ busy: 'review', reviewed: null, error: '' });
    try {
      const result = await props.review(
        operation,
        revision,
        captured,
        abort.signal,
      );
      if (abort.signal.aborted || !session.getSnapshot().active) return;
      if (
        result.operation !== operation ||
        result.configuration_revision !== revision
      )
        throw { code: 'revision_conflict' };
      session.update({ reviewed: result });
    } catch (cause) {
      if (!abort.signal.aborted)
        session.update({ error: clientError(cause).message });
    } finally {
      session.finishRead(abort);
      session.update({ busy: '' });
    }
  }
  async function confirm() {
    const current = session.getSnapshot();
    if (current.busy || current.pending || !current.reviewed || !current.active)
      return;
    const original: Pending = {
      commandId: crypto.randomUUID(),
      operation,
      revision: current.reviewed.configuration_revision,
      fields: payload(),
      review: structuredClone(current.reviewed),
    };
    const generation = epoch.current;
    session.update({
      pending: original,
      busy: 'apply',
      reviewed: null,
      error: '',
    });
    try {
      await props.apply(
        original.operation,
        original.revision,
        structuredClone(original.fields),
        original.commandId,
        structuredClone(original.review),
      );
      if (!session.getSnapshot().active) return;
      session.update({
        pending: null,
        dirty: false,
        editing: false,
        notice: networkAction
          ? 'Endpoint check completed. Reload saved status for its result.'
          : 'Configuration saved. No model was started.',
        page: null,
      });
      if (generation === epoch.current) props.onSaved();
    } catch (cause) {
      session.update({
        error: clientError(cause).message,
        notice:
          "Row-Bot couldn't confirm the change. Check again; it won't be sent twice.",
      });
    } finally {
      session.update({ busy: '' });
    }
  }
  async function receipt() {
    if (!pending || state.busy) return;
    const abort = session.read();
    session.update({ busy: 'receipt', error: '' });
    try {
      const outcome = await props.receipt(pending.commandId, abort.signal);
      if (abort.signal.aborted) return;
      if (outcome === 'uncertain')
        session.update({
          notice: 'Still unconfirmed. Nothing was sent twice.',
        });
      else
        session.update({
          pending: null,
          reviewed: null,
          dirty: outcome === 'rejected',
          notice:
            outcome === 'completed'
              ? 'The original change is confirmed. Reload saved status.'
              : 'The original change was rejected. Reload saved status before a fresh review.',
        });
    } catch (cause) {
      if (!abort.signal.aborted)
        session.update({ error: clientError(cause).message });
    } finally {
      session.finishRead(abort);
      session.update({ busy: '' });
    }
  }
  async function performDirect(
    next: Operation,
    captured: Fields,
    fresh?: string,
  ) {
    if (
      locked ||
      !page ||
      session.getSnapshot().busy ||
      session.getSnapshot().pending
    )
      return;
    const generation = epoch.current;
    const revision = fresh ?? page.revision;
    const wasReady = page.items.some(
      (item) =>
        item.fields.endpoint_id === captured.endpoint_id &&
        ['agent_ready', 'chat_only'].includes(item.probe_state),
    );
    const abort = session.read();
    session.update({ busy: 'review', error: '', notice: '', keyFor: '' });
    let reviewed: Review;
    try {
      reviewed = await props.review(
        next,
        revision,
        structuredClone(captured),
        abort.signal,
      );
    } catch (cause) {
      if (abort.signal.aborted) return;
      const failure = clientError(cause);
      // A private address on a hosted server: ask the owner here (H16).
      if (failure.code === 'endpoint_private_address' && 'base_url' in captured)
        session.update({ busy: '', ask: captured.base_url });
      else session.update({ busy: '', error: failure.message });
      return;
    } finally {
      session.finishRead(abort);
    }
    if (!session.getSnapshot().active || abort.signal.aborted) return;
    if (
      reviewed.operation !== next ||
      reviewed.configuration_revision !== revision
    ) {
      session.update({
        busy: '',
        error: clientError({ code: 'revision_conflict' }).message,
      });
      return;
    }
    const original: Pending = {
      commandId: crypto.randomUUID(),
      operation: next,
      revision,
      fields: captured,
      review: reviewed,
    };
    session.update({ pending: original, busy: 'apply' });
    try {
      await props.apply(
        next,
        revision,
        structuredClone(captured),
        original.commandId,
        structuredClone(reviewed),
      );
      if (!session.getSnapshot().active) return;
      // The list stays on screen while it re-reads (B114).
      session.update({
        pending: null,
        busy: '',
        dirty: false,
        editing: false,
        fields: blank(),
        notice:
          next === 'provider.endpoint.probe'
            ? 'Endpoint probe finished.'
            : next === 'provider.endpoint.refresh'
              ? 'Endpoint models refreshed.'
              : next === 'provider.endpoint.delete'
                ? 'Endpoint removed.'
                : 'Endpoint settings saved.',
      });
      if (generation === epoch.current) props.onSaved();
      if (
        (next === 'provider.endpoint.create' ||
          next === 'provider.endpoint.save') &&
        'auth_required' in captured
      ) {
        if (next === 'provider.endpoint.create' && captured.auth_required) {
          void load();
          if (generation === epoch.current)
            props.onCredentials(`custom_openai_${captured.endpoint_id}`);
        } else if (captured.enabled) {
          session.update({ notice: 'Endpoint saved; refreshing models...' });
          try {
            const current = await props.load('', undefined);
            if (!session.getSnapshot().active) return;
            const fields = { endpoint_id: captured.endpoint_id };
            const refreshReview = await props.review(
              'provider.endpoint.refresh',
              current.revision,
              fields,
            );
            if (
              refreshReview.operation !== 'provider.endpoint.refresh' ||
              refreshReview.configuration_revision !== current.revision
            )
              throw { code: 'revision_conflict' };
            const refresh: Pending = {
              commandId: crypto.randomUUID(),
              operation: 'provider.endpoint.refresh',
              revision: current.revision,
              fields,
              review: refreshReview,
            };
            session.update({ pending: refresh, busy: 'refresh' });
            await props.apply(
              refresh.operation,
              refresh.revision,
              refresh.fields,
              refresh.commandId,
              refresh.review,
            );
            if (!session.getSnapshot().active) return;
            session.update({
              pending: null,
              busy: '',
              notice: 'Endpoint saved and models refreshed.',
            });
            if (generation === epoch.current) {
              props.onSaved();
              props.onModelsReady?.();
            }
            // A new endpoint's models can be chosen only once a probe has
            // checked them, so check it now rather than leave it Not checked.
            if (next === 'provider.endpoint.create')
              void load().then(() =>
                performDirect(
                  'provider.endpoint.probe',
                  fields,
                  session.getSnapshot().page?.revision,
                ),
              );
            else
              // A changed setting drops the endpoint's check, and chats can't
              // use its models without one: check one that was ready again.
              void load().then(() => {
                const saved = session.getSnapshot().page;
                const item = saved?.items.find(
                  (row) => row.fields.endpoint_id === captured.endpoint_id,
                );
                if (wasReady && item?.probe_state === 'unknown')
                  void performDirect(
                    'provider.endpoint.probe',
                    fields,
                    saved!.revision,
                  );
              });
          } catch (cause) {
            const failure = clientError(cause);
            // An endpoint that doesn't answer, refuses its key or may not be
            // reached is a definite outcome: nothing to check again, and the
            // list shows it as Unavailable (B114).
            const definite = ENDPOINT_PROBLEMS.has(failure.code);
            if (definite) session.update({ pending: null });
            session.update({
              busy: '',
              error: definite ? '' : failure.message,
              keyFor: keyOf(captured, failure.code),
              notice: session.getSnapshot().pending
                ? "Endpoint saved, but Row-Bot couldn't confirm the model refresh. Check again."
                : definite
                  ? `Endpoint saved. ${endpointProblem(failure, addressOf(captured), hostName)}`
                  : 'Endpoint saved, but model refresh did not start.',
            });
            if (!session.getSnapshot().pending) void load();
          }
        } else void load();
      } else void load();
    } catch (cause) {
      const failure = clientError(cause);
      if (failure.code === 'provider_key_not_removed') {
        session.update({
          pending: null,
          busy: '',
          notice:
            'Nothing was removed: your computer’s keychain wouldn’t delete the saved key. Unlock it, then choose Remove again.',
        });
        void load();
        return;
      }
      if (ENDPOINT_PROBLEMS.has(failure.code)) {
        session.update({
          pending: null,
          busy: '',
          notice: endpointProblem(failure, addressOf(captured), hostName),
          keyFor: keyOf(captured, failure.code),
        });
        void load();
        return;
      }
      session.update({
        busy: '',
        error: failure.message,
        notice:
          "Row-Bot couldn't confirm that. Check again before another action.",
      });
    }
  }
  useEffect(() => {
    const request = props.credentialRefreshRequest;
    if (
      !props.compact ||
      !request ||
      request.token <= handledCredentialRefresh.current ||
      locked ||
      !page
    )
      return;
    handledCredentialRefresh.current = request.token;
    // Saving the key changed the configuration: refresh against a fresh read.
    void load().then(() =>
      performDirect(
        'provider.endpoint.refresh',
        { endpoint_id: request.providerId.replace(/^custom_openai_/, '') },
        session.getSnapshot().page?.revision,
      ),
    );
    // Refresh requests come only from a successfully saved endpoint credential.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.credentialRefreshRequest, props.compact, locked, page]);
  const keyAction = state.keyFor ? (
    <div className="action-cluster">
      <Button
        variant="ghost"
        className="small"
        disabled={locked}
        onClick={() => props.onCredentials(state.keyFor)}
      >
        <KeyRound size={16} aria-hidden /> Enter API key
      </Button>
    </div>
  ) : null;
  const askHost = urlHost(state.ask);
  const ask = state.ask ? (
    <div
      role="alertdialog"
      aria-label="Allow a private address"
      className="settings-endpoint-ask"
    >
      <strong>
        <ShieldAlert size={16} aria-hidden /> Allow a private address?
      </strong>
      <p>
        {askHost}{' '}
        {/^[\d.]+$/.test(askHost) || askHost.includes(':')
          ? 'is a private address'
          : 'leads to a private address'}{' '}
        inside {hostName ? possessive(hostName) : "your host's"} network, not on
        the internet. Row-Bot connects there only if you allow it for this
        endpoint. Allow it only if your model server runs there.
      </p>
      <div className="action-cluster">
        <Button
          variant="primary"
          disabled={locked}
          onClick={() => {
            const allowed = { ...fields, allow_private_address: true };
            session.update({ fields: allowed, ask: '' });
            void performDirect(
              state.existing
                ? 'provider.endpoint.save'
                : 'provider.endpoint.create',
              sendable(allowed),
            );
          }}
        >
          Allow and save
        </Button>
        <Button
          variant="ghost"
          disabled={locked}
          onClick={() => session.update({ ask: '' })}
        >
          Cancel
        </Button>
      </div>
    </div>
  ) : null;
  // A new server on this computer whose usual port is Row-Bot's own says why
  // its address was moved.
  const movedNote = state.existing
    ? undefined
    : localServer(fields.profile)?.note;
  const allowedNote =
    state.existing && fields.allow_private_address ? (
      <p className="settings-help">
        Allowed to use a private address inside{' '}
        {hostName ? possessive(hostName) : "your host's"} network.
      </p>
    ) : null;
  const serverType = (
    <Field label="Server type">
      <Select
        value={fields.profile}
        disabled={locked || state.existing}
        onChange={(event) => field('profile', event.target.value)}
      >
        {serverTypes(page).map((type) => (
          <option key={type.value} value={type.value}>
            {type.label}
          </option>
        ))}
      </Select>
    </Field>
  );
  // Decides what Row-Bot treats as private: the person's word, and theirs to change.
  const whereItRuns = (
    <Field
      label="Where it runs"
      hint={
        state.existing
          ? 'If it can pass messages on to another service, choose Over the internet.'
          : undefined
      }
    >
      <Select
        value={fields.execution_location}
        disabled={locked}
        onChange={(event) =>
          field(
            'execution_location',
            event.target.value as ProviderEndpointFields['execution_location'],
          )
        }
      >
        <option value="local">On your own network</option>
        <option value="remote">Over the internet</option>
      </Select>
    </Field>
  );
  // What the gateway's own setup page calls it: OpenAI's API or Anthropic's.
  const apiFormat = (
    <Field label="API format">
      <Select
        value={fields.api_format ?? 'openai'}
        disabled={locked || state.existing}
        onChange={(event) =>
          changed({
            fields: {
              ...fields,
              api_format: event.target
                .value as ProviderEndpointFields['api_format'],
              // The server types are kinds of OpenAI-compatible server.
              profile: 'generic_openai',
            },
          })
        }
      >
        <option value="openai">OpenAI</option>
        <option value="anthropic">Anthropic</option>
      </Select>
    </Field>
  );
  const keyHeader = speaksAnthropic(fields) && fields.auth_required && (
    <Field label="Send the key as">
      <Select
        value={fields.anthropic_key_header ?? 'x-api-key'}
        disabled={locked}
        onChange={(event) =>
          field(
            'anthropic_key_header',
            event.target
              .value as ProviderEndpointFields['anthropic_key_header'],
          )
        }
      >
        <option value="x-api-key">x-api-key</option>
        <option value="Authorization">Authorization: Bearer</option>
      </Select>
    </Field>
  );
  // The reasoning settings are for OpenAI-compatible servers.
  const modes: ('vision_mode' | 'tool_mode' | 'reasoning_mode')[] =
    speaksAnthropic(fields)
      ? ['vision_mode', 'tool_mode']
      : ['vision_mode', 'tool_mode', 'reasoning_mode'];
  const modelNames = (
    <Field
      label="Model names"
      hint="One per line. Only needed when the server doesn't list its models."
    >
      <textarea
        className="input"
        value={(fields.model_names ?? []).join('\n')}
        disabled={locked}
        onChange={(event) =>
          field('model_names', event.target.value.split('\n'))
        }
      />
    </Field>
  );
  const ollamaHint = (
    <>
      {fields.profile === OLLAMA && !state.existing && (
        <p className="settings-help">
          Ollama's address ends in /v1, such as
          http://&lt;computer&gt;:11434/v1. Set its context size under Advanced:
          Ollama doesn't report it.
        </p>
      )}
      {hostName && !state.existing && (
        // A hosted Row-Bot reaches a model server over the internet (U3, W4.5).
        <p className="settings-help">
          <a
            href={OWN_MODEL_SERVER_GUIDE}
            target="_blank"
            rel="noopener noreferrer"
          >
            How to reach your model server safely
          </a>
        </p>
      )}
    </>
  );
  if (props.compact)
    return (
      <section
        className="stack settings-provider-endpoints"
        aria-label="Custom / Self-Hosted Endpoints"
        aria-busy={!!state.busy}
        // With none saved there is nothing here: Add a provider takes its links.
        data-setting-anchor={
          props.addFromGallery && !page?.items.length && !state.error
            ? undefined
            : 'custom-endpoints'
        }
      >
        {(!props.addFromGallery || !!page?.items.length) && (
          <h3 className="settings-provider-group-heading">Your servers</h3>
        )}
        {state.busy === 'load' && <Skeleton label="Loading custom endpoints" />}
        {/* While the dialog is open its errors show inside it (B114). */}
        {state.error && !state.editing && <p role="alert">{state.error}</p>}
        {state.notice && <p role="status">{state.notice}</p>}
        {keyAction}
        {page && page.items.length > 0 && (
          <ul className="settings-provider-list settings-custom-endpoint-list">
            {page.items.map((item) => {
              const menu: MenuAction[] = [
                {
                  label: `Probe ${item.fields.display_name}`,
                  icon: <FlaskConical size={16} />,
                  disabled: locked,
                  onSelect: () =>
                    void performDirect('provider.endpoint.probe', {
                      endpoint_id: item.fields.endpoint_id,
                    }),
                },
                ...(item.probe_components?.length
                  ? [
                      {
                        label: `Show ${item.fields.display_name} probe details`,
                        icon: <ListChecks size={16} />,
                        onSelect: () => setProbeDetails(item),
                      },
                    ]
                  : []),
                {
                  label: `Edit ${item.fields.display_name}`,
                  icon: <Pencil size={16} />,
                  disabled: locked,
                  onSelect: () =>
                    session.update({
                      fields: structuredClone(item.fields),
                      revision: page.revision,
                      existing: true,
                      editing: true,
                      operation: 'provider.endpoint.save',
                      reviewed: null,
                    }),
                },
                ...(props.onReconnectTraceEngine &&
                place.kind === 'this_computer' &&
                isTraceEngine(item.fields)
                  ? [
                      {
                        label: `Reconnect ${item.fields.display_name}`,
                        icon: <Link size={16} />,
                        disabled: locked,
                        onSelect: props.onReconnectTraceEngine,
                      },
                    ]
                  : []),
                ...(item.fields.auth_required
                  ? [
                      {
                        label: `Manage ${apiKeyLabel(item.fields.display_name)}`,
                        icon: <KeyRound size={16} />,
                        disabled: locked,
                        onSelect: () => props.onCredentials(item.provider_id),
                      },
                    ]
                  : []),
                {
                  label: `Remove ${item.fields.display_name}`,
                  icon: <Trash2 size={16} />,
                  danger: true,
                  disabled: locked,
                  onSelect: () => setRemoving(item),
                },
              ];
              const tone =
                item.probe_state === 'agent_ready'
                  ? 'success'
                  : item.probe_state === 'chat_only'
                    ? 'info'
                    : item.probe_state === 'unavailable'
                      ? 'danger'
                      : 'neutral';
              const meta = [
                item.fields.base_url,
                humanizeToken(item.fields.execution_location),
                serverTypeName(page, item.fields),
                item.model_count !== null
                  ? `${item.model_count} model${item.model_count === 1 ? '' : 's'}`
                  : '',
              ]
                .filter(Boolean)
                .join(' · ');
              return (
                <li key={item.provider_id} className="settings-provider-row">
                  <span className="settings-provider-mark" aria-hidden>
                    <Network size={16} aria-hidden />
                  </span>
                  <span className="settings-provider-copy">
                    <span className="settings-provider-title">
                      <strong>{item.fields.display_name}</strong>
                      <StatusDot
                        tone={tone}
                        label={probeLabels[item.probe_state]}
                        showLabel
                      />
                    </span>
                    <small title={meta}>{meta}</small>
                  </span>
                  <span className="settings-provider-risk">
                    {humanizeToken(item.transport ?? 'openai_chat')}
                  </span>
                  <span className="settings-provider-actions">
                    <CompactAction
                      label={`Refresh ${item.fields.display_name} models`}
                      disabled={locked}
                      onClick={() =>
                        void performDirect('provider.endpoint.refresh', {
                          endpoint_id: item.fields.endpoint_id,
                        })
                      }
                    >
                      <RefreshCw size={16} aria-hidden />
                    </CompactAction>
                    <Menu
                      label={`More actions for ${item.fields.display_name}`}
                      actions={menu}
                      iconOnly
                      variant="ghost"
                      className="icon-action icon-action-sm"
                    >
                      <MoreHorizontal size={16} aria-hidden />
                    </Menu>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {removing && (
          <ModalTask
            open
            className="alert-dialog"
            title={`Remove ${removing.fields.display_name}?`}
            description="Row-Bot forgets this endpoint and deletes its saved key. Models it served disappear from pickers. This can’t be undone."
            ariaLabel={`Remove ${removing.fields.display_name}`}
            onOpenChange={(open) => {
              if (!open) setRemoving(null);
            }}
          >
            <div className="button-row">
              <Button onClick={() => setRemoving(null)}>Cancel</Button>
              <Button
                variant="danger"
                disabled={locked}
                onClick={() => {
                  const target = removing;
                  setRemoving(null);
                  void performDirect('provider.endpoint.delete', {
                    endpoint_id: target.fields.endpoint_id,
                  });
                }}
              >
                Remove endpoint
              </Button>
            </div>
          </ModalTask>
        )}
        {page?.next_cursor && !state.editing && (
          <Button
            disabled={locked}
            onClick={() => void load(page.next_cursor!)}
          >
            Next endpoint page
          </Button>
        )}
        {!state.editing && !props.addFromGallery && (
          <button
            type="button"
            className="settings-add-endpoint"
            disabled={locked || !page}
            onClick={() =>
              session.update({
                fields: blank(),
                revision: page!.revision,
                existing: false,
                placeChosen: false,
                editing: true,
                operation: 'provider.endpoint.create',
                reviewed: null,
              })
            }
          >
            <Plus size={16} aria-hidden /> Add custom endpoint
          </button>
        )}
        {state.editing && (
          <ModalTask
            open
            title={
              state.existing ? 'Edit custom endpoint' : 'Add custom endpoint'
            }
            description="A model server you run, or an address your company gives you."
            ariaLabel={
              state.existing ? 'Edit custom endpoint' : 'Add custom endpoint'
            }
            dismissible={!locked}
            onOpenChange={(open) => {
              if (!open)
                session.update({
                  editing: false,
                  dirty: false,
                  reviewed: null,
                  ask: '',
                  fields: blank(),
                });
            }}
          >
            <div className="stack settings-provider-dialog-content">
              <Field label="Name">
                <Input
                  value={fields.display_name}
                  placeholder="Home GPU"
                  disabled={locked}
                  onChange={(event) => rename(event.target.value)}
                />
              </Field>
              <Field label="Server address" hint={movedNote}>
                <Input
                  value={fields.base_url}
                  placeholder="http://192.168.1.20:8000/v1"
                  inputMode="url"
                  autoCapitalize="none"
                  spellCheck={false}
                  disabled={locked}
                  onChange={(event) => field('base_url', event.target.value)}
                />
              </Field>
              {allowedNote}
              {ollamaHint}
              <label className="actions">
                <Toggle
                  label="API key required"
                  checked={fields.auth_required}
                  disabled={locked}
                  onChange={(event) =>
                    field('auth_required', event.target.checked)
                  }
                />{' '}
                API key required
              </label>
              {!state.existing && fields.auth_required && (
                <p className="settings-help">
                  Row-Bot asks for the key after you save.
                </p>
              )}
              {fields.auth_required && plainHttpElsewhere(fields.base_url) && (
                <PlainHttpWarning />
              )}
              <details open={showVision || undefined}>
                <summary>Advanced</summary>
                <div className="stack">
                  <label className="actions">
                    <Toggle
                      label="Enable endpoint"
                      checked={fields.enabled}
                      disabled={locked}
                      onChange={(event) =>
                        field('enabled', event.target.checked)
                      }
                    />{' '}
                    Enable endpoint
                  </label>
                  {keyHeader}
                  {state.existing && whereItRuns}
                  {!state.existing && (
                    <>
                      {apiFormat}
                      {!speaksAnthropic(fields) && serverType}
                      {whereItRuns}
                      <Field label="Endpoint id">
                        <Input
                          value={fields.endpoint_id}
                          disabled={locked}
                          autoCapitalize="none"
                          spellCheck={false}
                          onChange={(event) =>
                            field('endpoint_id', event.target.value)
                          }
                        />
                      </Field>
                      <p className="settings-help">
                        Made from the name: lowercase letters, numbers, - and _.
                      </p>
                    </>
                  )}
                  {modelNames}
                  {modes.map((key) => {
                    const vision = key === 'vision_mode';
                    return (
                      <div
                        key={key}
                        className="stack"
                        ref={vision && showVision ? intoView : undefined}
                      >
                        <Field
                          label={
                            {
                              vision_mode: 'Vision input',
                              tool_mode: 'Tool calling',
                              reasoning_mode: 'Reasoning mode',
                            }[key]
                          }
                        >
                          <Select
                            value={fields[key]}
                            disabled={locked}
                            aria-describedby={
                              vision
                                ? 'endpoint-vision-help'
                                : key === 'tool_mode'
                                  ? 'endpoint-tools-help'
                                  : undefined
                            }
                            data-initial-focus={
                              vision && showVision ? '' : undefined
                            }
                            onChange={(event) =>
                              field(
                                key,
                                event.target
                                  .value as ProviderEndpointFields[typeof key],
                              )
                            }
                          >
                            <option value="auto">Auto</option>
                            <option value="on">On</option>
                            <option value="off">Off</option>
                          </Select>
                        </Field>
                        {vision && (
                          <p
                            id="endpoint-vision-help"
                            className="settings-help"
                          >
                            Auto follows what the server says about each model.
                            If it says nothing, Row-Bot sends no pictures:
                            choose On if your models see images.
                          </p>
                        )}
                        {key === 'tool_mode' && (
                          <p id="endpoint-tools-help" className="settings-help">
                            Auto follows Row-Bot&apos;s check of the model. On
                            uses tools even if the check saw none; Off keeps it
                            to Chat only.
                          </p>
                        )}
                      </div>
                    );
                  })}
                  <Field label="Native context limit">
                    <Input
                      type="number"
                      min={1}
                      value={fields.context_window ?? ''}
                      disabled={locked}
                      onChange={(event) =>
                        field(
                          'context_window',
                          event.target.value
                            ? Number(event.target.value)
                            : null,
                        )
                      }
                    />
                  </Field>
                  {!speaksAnthropic(fields) && (
                    <>
                      <Field label="Thinking budget">
                        <Input
                          type="number"
                          min={1}
                          value={fields.thinking_budget ?? ''}
                          disabled={locked}
                          onChange={(event) =>
                            field(
                              'thinking_budget',
                              event.target.value
                                ? Number(event.target.value)
                                : null,
                            )
                          }
                        />
                      </Field>
                      <label>
                        <Toggle
                          label="Endpoint returns reasoning content"
                          checked={fields.supports_reasoning_content}
                          disabled={locked}
                          onChange={(event) =>
                            field(
                              'supports_reasoning_content',
                              event.target.checked,
                            )
                          }
                        />{' '}
                        Endpoint returns reasoning content
                      </label>
                      <label>
                        <Toggle
                          label="Send earlier reasoning back"
                          checked={fields.supports_reasoning_replay}
                          disabled={locked}
                          onChange={(event) =>
                            field(
                              'supports_reasoning_replay',
                              event.target.checked,
                            )
                          }
                        />{' '}
                        Send earlier reasoning back
                      </label>
                    </>
                  )}
                  <Field label="Extra request JSON">
                    <textarea
                      className="input"
                      value={fields.extra_body_json}
                      disabled={locked}
                      onChange={(event) =>
                        field('extra_body_json', event.target.value)
                      }
                    />
                  </Field>
                </div>
              </details>
              {state.error && (
                <p role="alert" className="settings-dialog-error">
                  {state.error}
                </p>
              )}
              {ask}
              <div className="actions" hidden={!!state.ask}>
                <Button
                  disabled={
                    locked ||
                    !fields.display_name.trim() ||
                    !fields.base_url.trim()
                  }
                  onClick={() =>
                    void performDirect(
                      state.existing
                        ? 'provider.endpoint.save'
                        : 'provider.endpoint.create',
                      sendable(fields),
                    )
                  }
                >
                  Save
                </Button>
                <Button
                  disabled={locked}
                  onClick={() =>
                    session.update({
                      editing: false,
                      dirty: false,
                      reviewed: null,
                      error: '',
                      ask: '',
                      fields: blank(),
                    })
                  }
                >
                  Cancel
                </Button>
                {pending && (
                  <Button
                    disabled={!!state.busy}
                    onClick={() => void receipt()}
                  >
                    Check again
                  </Button>
                )}
              </div>
            </div>
          </ModalTask>
        )}
        {pending && !state.editing && (
          <Button disabled={!!state.busy} onClick={() => void receipt()}>
            Check again
          </Button>
        )}
        {probeDetails && (
          <ModalTask
            open
            title={`${probeDetails.fields.display_name} probe`}
            description="Endpoint probe details"
            ariaLabel="Endpoint probe details"
            onOpenChange={(open) => {
              if (!open) setProbeDetails(null);
            }}
          >
            <div className="stack settings-provider-dialog-content">
              <p>{probeLabels[probeDetails.probe_state]}</p>
              <ul>
                {probeDetails.probe_components?.map((check, index) => (
                  <li key={`${check.name}:${index}`}>
                    {check.name}: {check.status.replaceAll('_', ' ')}
                  </li>
                ))}
              </ul>
              <Button onClick={() => setProbeDetails(null)}>Close</Button>
            </div>
          </ModalTask>
        )}
      </section>
    );
  return (
    <section
      className="stack capability-section settings-provider-configuration"
      aria-label="Provider configuration"
      aria-busy={!!state.busy}
    >
      <header className="settings-owner-heading">
        <div className="settings-provider-configuration-title">
          <Network size={18} aria-hidden />
          <div>
            <h3>Custom / Self-Hosted Endpoints</h3>
            <p>
              Saved local and compatible endpoints. Checks run only after an
              explicit reviewed action.
            </p>
          </div>
        </div>
        {page && (
          <span className="status-chip">
            {page.total} saved endpoint{page.total === 1 ? '' : 's'}
          </span>
        )}
      </header>
      <p className="settings-help">
        These settings are global. Saving does not start a model or change a
        conversation profile.
      </p>
      {state.error && <p role="alert">{state.error}</p>}
      {state.notice && <p role="status">{state.notice}</p>}
      {keyAction}
      {state.busy === 'load' && <Skeleton label="Loading saved endpoints" />}
      <div className="field-row settings-provider-endpoint-search">
        <Field label="Search saved endpoints">
          <Input
            value={state.query}
            maxLength={256}
            disabled={locked}
            onChange={(event) => session.update({ query: event.target.value })}
          />
        </Field>
        <Button disabled={locked} onClick={() => void load()}>
          <Search size={15} aria-hidden />
          Search
        </Button>
      </div>
      {page && (
        <>
          <ul className="settings-provider-endpoint-list">
            {page.items.map((item) => (
              <li key={item.provider_id}>
                <div className="settings-provider-endpoint-summary">
                  <Network size={18} aria-hidden />
                  <div className="settings-provider-copy">
                    <span className="settings-provider-title">
                      <span
                        className={`settings-provider-readiness-dot ${
                          !item.fields.enabled
                            ? 'is-disabled'
                            : item.probe_state === 'agent_ready'
                              ? 'is-enabled'
                              : item.probe_state === 'unavailable'
                                ? 'is-disabled'
                                : 'is-unknown'
                        }`}
                        aria-hidden
                      />
                      <strong>{item.fields.display_name}</strong>
                      <span>
                        {item.fields.enabled
                          ? probeLabels[item.probe_state]
                          : `Disabled · saved probe: ${probeLabels[item.probe_state].toLowerCase()}`}
                      </span>
                    </span>
                    <small>{item.fields.base_url || 'No base URL saved'}</small>
                  </div>
                  <div
                    className="settings-provider-endpoint-meta"
                    role="group"
                    aria-label={`${item.fields.display_name} saved configuration`}
                  >
                    <span
                      className={`status-chip ${item.fields.enabled ? 'success' : 'warning'}`}
                    >
                      {item.fields.enabled ? 'Enabled' : 'Disabled'}
                    </span>
                    <span className="status-chip">
                      {item.fields.execution_location}
                    </span>
                    <span className="status-chip">
                      {serverTypeName(page, item.fields)}
                    </span>
                    <span className="status-chip">
                      {item.model_count == null
                        ? 'models unknown'
                        : `${item.model_count} model${item.model_count === 1 ? '' : 's'}`}
                    </span>
                  </div>
                  <Button
                    disabled={locked || state.dirty}
                    onClick={() =>
                      session.update({
                        fields: structuredClone(item.fields),
                        revision: page.revision,
                        existing: true,
                        editing: true,
                        operation: 'provider.endpoint.save',
                        reviewed: null,
                      })
                    }
                  >
                    Edit {item.fields.display_name}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
          {!page.items.length && (
            <p className="settings-help">No saved endpoints match.</p>
          )}
          {page.next_cursor && (
            <Button
              disabled={locked}
              onClick={() => void load(page.next_cursor!)}
            >
              Next endpoint page
            </Button>
          )}
        </>
      )}
      <div className="actions settings-provider-endpoint-actions">
        <Button
          disabled={locked || state.dirty || !page}
          onClick={() =>
            session.update({
              fields: blank(),
              revision: page!.revision,
              existing: false,
              placeChosen: false,
              editing: true,
              operation: 'provider.endpoint.create',
              reviewed: null,
            })
          }
        >
          <Plus size={15} aria-hidden />
          New endpoint
        </Button>
        <Button onClick={() => props.onCredentials()}>
          Manage credentials
        </Button>
      </div>
      {state.editing && (
        <>
          <Field label="Configuration action">
            <Select
              disabled={locked}
              value={operation}
              onChange={(event) =>
                changed({ operation: event.target.value as Operation })
              }
            >
              <>
                <option
                  value={
                    state.existing
                      ? 'provider.endpoint.save'
                      : 'provider.endpoint.create'
                  }
                >
                  {state.existing ? 'Save endpoint' : 'Create endpoint'}
                </option>
                <option
                  value="provider.endpoint.delete"
                  disabled={!state.existing}
                >
                  Remove endpoint
                </option>
                <option
                  value="provider.endpoint.refresh"
                  disabled={!state.existing}
                >
                  Refresh endpoint models
                </option>
                <option
                  value="provider.endpoint.probe"
                  disabled={!state.existing}
                >
                  Probe endpoint readiness
                </option>
              </>
            </Select>
          </Field>
          <>
            <Field label="Endpoint ID">
              <Input
                value={fields.endpoint_id}
                disabled={locked || state.existing}
                maxLength={64}
                onChange={(event) => field('endpoint_id', event.target.value)}
              />
            </Field>
            <Field label="Display name">
              <Input
                value={fields.display_name}
                disabled={
                  locked ||
                  (operation !== 'provider.endpoint.save' &&
                    operation !== 'provider.endpoint.create')
                }
                maxLength={160}
                onChange={(event) => field('display_name', event.target.value)}
              />
            </Field>
            <Field label="Base URL" hint={movedNote}>
              <Input
                value={fields.base_url}
                disabled={
                  locked ||
                  (operation !== 'provider.endpoint.save' &&
                    operation !== 'provider.endpoint.create')
                }
                maxLength={2048}
                onChange={(event) => field('base_url', event.target.value)}
              />
            </Field>
            {(operation === 'provider.endpoint.save' ||
              operation === 'provider.endpoint.create') && (
              <>
                {allowedNote}
                <div className="field-row">
                  {apiFormat}
                  {!speaksAnthropic(fields) && serverType}
                  <Field label="Execution location">
                    <Select
                      disabled={locked}
                      value={fields.execution_location}
                      onChange={(event) =>
                        field(
                          'execution_location',
                          event.target
                            .value as ProviderEndpointFields['execution_location'],
                        )
                      }
                    >
                      <option value="local">Local/private</option>
                      <option value="remote">Remote/proxy</option>
                    </Select>
                  </Field>
                </div>
                {ollamaHint}
                <label className="actions">
                  <Toggle
                    label="Enable this endpoint"
                    checked={fields.enabled}
                    disabled={locked}
                    onChange={(event) => field('enabled', event.target.checked)}
                  />
                  Enable this endpoint
                </label>
                <label className="actions">
                  <Toggle
                    label="Require an existing saved credential"
                    checked={fields.auth_required}
                    disabled={locked}
                    onChange={(event) =>
                      field('auth_required', event.target.checked)
                    }
                  />
                  Require an existing saved credential
                </label>
                {keyHeader}
                <p>
                  Credential bytes are managed separately. This form never
                  replaces or deletes them.
                </p>
                <details>
                  <summary>Advanced capabilities and reasoning</summary>
                  <div className="stack">
                    {modelNames}
                    {modes.map((key) => (
                      <Field
                        key={key}
                        label={
                          {
                            vision_mode: 'Vision input',
                            tool_mode: 'Tool calling',
                            reasoning_mode: 'Reasoning mode',
                          }[key]
                        }
                      >
                        <Select
                          disabled={locked}
                          value={fields[key]}
                          onChange={(event) =>
                            field(
                              key,
                              event.target
                                .value as ProviderEndpointFields[typeof key],
                            )
                          }
                        >
                          {['auto', 'on', 'off'].map((mode) => (
                            <option key={mode}>{mode}</option>
                          ))}
                        </Select>
                      </Field>
                    ))}
                    {(speaksAnthropic(fields)
                      ? (['context_window'] as const)
                      : (['context_window', 'thinking_budget'] as const)
                    ).map((key) => (
                      <Field
                        key={key}
                        label={
                          key === 'context_window'
                            ? 'Native context limit'
                            : 'Thinking budget'
                        }
                      >
                        <Input
                          type="number"
                          min={1}
                          max={10000000}
                          disabled={locked}
                          value={fields[key] ?? ''}
                          onChange={(event) =>
                            field(
                              key,
                              event.target.value === ''
                                ? null
                                : Number(event.target.value),
                            )
                          }
                        />
                      </Field>
                    ))}
                    {!speaksAnthropic(fields) &&
                      (
                        [
                          'supports_reasoning_content',
                          'supports_reasoning_replay',
                        ] as const
                      ).map((key) => (
                        <label className="actions" key={key}>
                          <Toggle
                            label={
                              key === 'supports_reasoning_content'
                                ? 'Endpoint returns reasoning content'
                                : 'Send earlier reasoning back'
                            }
                            checked={fields[key]}
                            disabled={locked}
                            onChange={(event) =>
                              field(key, event.target.checked)
                            }
                          />
                          {key === 'supports_reasoning_content'
                            ? 'Endpoint returns reasoning content'
                            : 'Send earlier reasoning back'}
                        </label>
                      ))}
                    <Field label="Credential-free extra request JSON">
                      <textarea
                        className="input"
                        value={fields.extra_body_json}
                        maxLength={16384}
                        disabled={locked}
                        onChange={(event) =>
                          field('extra_body_json', event.target.value)
                        }
                      />
                    </Field>
                  </div>
                </details>
              </>
            )}
            {operation === 'provider.endpoint.delete' && (
              <p>
                Row-Bot forgets this endpoint and deletes its saved key. This
                can’t be undone. A model of it that you use somewhere needs a
                new choice there.
              </p>
            )}
            {networkAction && (
              <p>
                This explicit action contacts the saved endpoint and may consume
                provider quota. It sends synthetic probe content, never
                conversation history. Changing this form does not probe
                automatically.
              </p>
            )}
          </>
          {operation === 'provider.endpoint.delete' && state.reviewed && (
            <p role="status">
              Confirm removal of this endpoint and its models from the model
              lists.
            </p>
          )}
          {ask}
          <div className="actions" hidden={!!state.ask}>
            <Button
              disabled={locked}
              onClick={() =>
                operation === 'provider.endpoint.delete'
                  ? void review()
                  : void performDirect(operation, payload())
              }
            >
              {operation === 'provider.endpoint.delete'
                ? 'Remove endpoint'
                : operation === 'provider.endpoint.probe'
                  ? 'Check endpoint'
                  : operation === 'provider.endpoint.refresh'
                    ? 'Refresh models'
                    : state.existing
                      ? 'Save endpoint'
                      : 'Create endpoint'}
            </Button>
            {operation === 'provider.endpoint.delete' && state.reviewed && (
              <Button
                variant="danger"
                disabled={locked}
                onClick={() => void confirm()}
              >
                Confirm removal
              </Button>
            )}
            <Button
              disabled={locked}
              onClick={() =>
                session.update({
                  editing: false,
                  dirty: false,
                  reviewed: null,
                  fields: blank(),
                })
              }
            >
              Discard unsent changes
            </Button>
          </div>
        </>
      )}
      {pending && (
        <Button disabled={!!state.busy} onClick={() => void receipt()}>
          Check configuration
        </Button>
      )}
      <Button disabled={locked || state.dirty} onClick={() => void load()}>
        Reload saved configuration
      </Button>
    </section>
  );
}
