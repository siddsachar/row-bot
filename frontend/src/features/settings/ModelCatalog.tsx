import { useEffect, useRef, useState, type ComponentType } from 'react';
import {
  AudioLines,
  Check,
  ChevronLeft,
  Clapperboard,
  Eye,
  Image,
  MessageSquare,
  Search,
  Star,
} from 'lucide-react';
import type { ClientController } from '../../api/controller';
import type {
  CachedModelPage,
  ModelCatalogSummary,
  ModelVisibilityState,
} from '../../api/types';
import { clientError } from '../../api/errors';
import {
  Button,
  IconButton,
  Input,
  Select,
  Skeleton,
} from '../../ui/primitives';
import { humanizeToken } from '../../ui/format';
import { LocalModelSettingsButton } from '../local-runtime/LocalModelSheet';

type Surface = 'chat' | 'vision' | 'image' | 'video' | 'voice';
type Icon = ComponentType<{ size?: number; 'aria-hidden'?: boolean }>;
const surfaces: { id: Surface; label: string; icon: Icon }[] = [
  { id: 'chat', label: 'Chat', icon: MessageSquare },
  { id: 'vision', label: 'Vision', icon: Eye },
  { id: 'image', label: 'Image', icon: Image },
  { id: 'video', label: 'Video', icon: Clapperboard },
  { id: 'voice', label: 'Voice', icon: AudioLines },
];
const capability: Record<string, Icon> = {
  chat: MessageSquare,
  vision: Eye,
  image: Image,
  video: Clapperboard,
  voice: AudioLines,
};

/** "272K" for a context window of 272,000 tokens. */
function reads(tokens: number) {
  return tokens >= 1_000_000
    ? `${Math.round(tokens / 100_000) / 10}M`
    : `${Math.round(tokens / 1000)}K`;
}

type Row = CachedModelPage['items'][number];

/** Whether a model is in your models, in the words On this computer uses. */
function listing(model: Row) {
  return model.favourite_rank != null ? 'In your models' : '';
}

/** What a server's model's own check says, until the model can be used. */
const checkWords = {
  waiting: 'Not checked yet',
  running: 'Checking…',
  failed: "Didn't pass Row-Bot's check",
};

/** A row with the star saved stars give it. */
function marked(model: Row, state: ModelVisibilityState): Row {
  const rank = state.favourites.indexOf(model.selection_ref) + 1;
  return { ...model, favourite_rank: rank || null };
}

/**
 * Settings › Models › Catalog (B229): search, the job as filter chips, then
 * the providers; a provider (or a search) lists its models with the same
 * star as On this computer (a starred model is in your models, so every
 * picker lists it) and "use for this job". Rows load only once a provider is
 * opened or a search runs, and then page by page. In a provider's sheet
 * (`provider`) it lists that provider's models only.
 */
export default function ModelCatalog({
  controller,
  initialProvider = '',
  provider: fixed = '',
  defaults,
  onDefault,
  onChanged,
  refreshSignal = 0,
}: {
  controller: ClientController;
  initialProvider?: string;
  /** Keeps the catalog to one provider. */
  provider?: string;
  defaults: Partial<Record<Surface, string>>;
  onDefault: (surface: Surface, model: Row) => Promise<void>;
  onChanged: () => Promise<void>;
  refreshSignal?: number;
}) {
  const [surface, setSurface] = useState<Surface>('chat');
  const [provider, setProvider] = useState(fixed || initialProvider);
  const [searchDraft, setSearchDraft] = useState('');
  const [query, setQuery] = useState('');
  const [summary, setSummary] = useState<ModelCatalogSummary | null>(null);
  const [page, setPage] = useState<CachedModelPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  // The list on screen is being read again: its rows and cursor are old.
  const [rereading, setRereading] = useState(false);
  const [busyRef, setBusyRef] = useState('');
  const [error, setError] = useState('');
  const [cursorExpired, setCursorExpired] = useState(false);
  const [reload, setReload] = useState(0);
  const [summaryReload, setSummaryReload] = useState(0);
  const ticket = useRef(0);
  const more = useRef<AbortController | null>(null);
  // The list on screen, and the model whose check was asked for here.
  const listed = useRef('');
  const shown = useRef(0);
  const checking = useRef<Row | null>(null);
  const browseRows = !!provider || !!query;
  const surfaceLabel =
    surfaces.find((item) => item.id === surface)?.label ?? surface;

  useEffect(() => {
    const abort = new AbortController();
    setSummary(null);
    void controller.modelCatalogSummary(surface, abort.signal).then(
      (result) => {
        if (!abort.signal.aborted) setSummary(result);
      },
      (cause) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller, surface, reload, summaryReload, refreshSignal]);

  useEffect(() => {
    shown.current = page?.items.length ?? 0;
  }, [page]);

  useEffect(() => {
    const abort = new AbortController();
    const current = ++ticket.current;
    more.current?.abort();
    more.current = null;
    setLoadingMore(false);
    // The same list read again stays on screen until its new rows are here.
    const list = JSON.stringify([surface, provider, query]);
    const again = listed.current === list;
    listed.current = list;
    const keep = again ? shown.current : 0;
    if (!again) {
      setPage(null);
      setCursorExpired(false);
    }
    setRereading(false);
    if (!browseRows) return () => abort.abort();
    setLoading(!again);
    setRereading(again);
    setError('');
    const read = (cursor?: string) =>
      controller.modelCatalogPage(
        surface,
        provider || undefined,
        query,
        cursor,
        abort.signal,
      );
    /** The first page, and as many more as were on screen. */
    async function readAgain() {
      let result = await read();
      while (result.next_cursor && result.items.length < keep) {
        let next: CachedModelPage;
        try {
          next = await read(result.next_cursor);
        } catch {
          break; // The rows read so far still show.
        }
        if (next.revision !== result.revision) break;
        result = { ...next, items: [...result.items, ...next.items] };
      }
      return result;
    }
    void readAgain().then(
      (result) => {
        if (!abort.signal.aborted && current === ticket.current) {
          setPage(result);
          setLoading(false);
          setRereading(false);
          setCursorExpired(false);
          const asked = checking.current;
          const now = result.items.find(
            (item) => item.selection_ref === asked?.selection_ref,
          );
          if (asked && now?.check !== 'running') {
            checking.current = null;
            if (now?.check === 'waiting')
              setError(
                `Row-Bot couldn't check ${asked.display_name}: its server didn't answer in time. Try again.`,
              );
          }
        }
      },
      (cause) => {
        if (!abort.signal.aborted && current === ticket.current) {
          setError(clientError(cause).message);
          setLoading(false);
          setRereading(false);
        }
      },
    );
    return () => abort.abort();
  }, [controller, surface, provider, query, reload, browseRows, refreshSignal]);

  async function showMore() {
    if (!page?.next_cursor || more.current || cursorExpired || rereading)
      return;
    const abort = new AbortController();
    more.current = abort;
    const current = ticket.current;
    setLoadingMore(true);
    try {
      const next = await controller.modelCatalogPage(
        surface,
        provider || undefined,
        query,
        page.next_cursor,
        abort.signal,
      );
      if (abort.signal.aborted || current !== ticket.current) return;
      if (next.revision !== page.revision) throw { code: 'cursor_expired' };
      setPage({ ...next, items: [...page.items, ...next.items] });
    } catch (cause) {
      if (!abort.signal.aborted) {
        const failure = clientError(cause);
        setError(failure.message);
        if (failure.code === 'cursor_expired') setCursorExpired(true);
      }
    } finally {
      if (more.current === abort) more.current = null;
      if (!abort.signal.aborted) setLoadingMore(false);
    }
  }

  async function act(kind: 'default' | 'favourite' | 'check', model: Row) {
    if (busyRef) return;
    setBusyRef(model.selection_ref);
    setError('');
    try {
      // Keep the loaded rows (and the reader's place): refetching would reset
      // to the first page and drop a row reached through "Show more models".
      let update: (item: Row) => Row = (item) => item;
      const checked = (item: Row): Row =>
        item.selection_ref === model.selection_ref
          ? { ...item, check: 'running' }
          : item;
      if (kind === 'check') {
        checking.current = model;
        await controller.checkModel(model.selection_ref);
        setPage((current) =>
          current ? { ...current, items: current.items.map(checked) } : current,
        );
        return;
      }
      if (kind === 'default') {
        await onDefault(surface, model);
        // Row-Bot checks a model once it is the main one.
        if (model.check === 'waiting') {
          checking.current = model;
          update = checked;
        }
      } else {
        const saved = await controller.updateModelVisibility({
          action: model.favourite_rank != null ? 'unfavourite' : 'favourite',
          model_ref: model.selection_ref,
        });
        update = (item) => marked(item, saved);
      }
      await onChanged();
      setSummaryReload((value) => value + 1);
      setPage((current) =>
        current ? { ...current, items: current.items.map(update) } : current,
      );
    } catch (cause) {
      checking.current = null;
      setError(clientError(cause).message);
    } finally {
      setBusyRef('');
    }
  }

  const providerName = (id: string) =>
    summary?.providers.find((item) => item.provider_id === id)?.display_name ??
    humanizeToken(id);
  return (
    <div className="settings-model-catalog">
      <form
        className="settings-divided settings-catalog-head"
        role="search"
        aria-label="Search the model catalog"
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(searchDraft.trim());
        }}
      >
        <label className="settings-inline-search">
          <span className="visually-hidden">Search models</span>
          <Search size={14} aria-hidden />
          <Input
            type="search"
            maxLength={256}
            placeholder="Search models"
            value={searchDraft}
            onChange={(event) => setSearchDraft(event.target.value)}
          />
        </label>
        {!fixed && (
          <Select
            className="settings-picker-select"
            aria-label="Provider"
            value={provider}
            onChange={(event) => setProvider(event.target.value)}
          >
            <option value="">All providers</option>
            {summary?.providers.map((item) => (
              <option key={item.provider_id} value={item.provider_id}>
                {item.display_name}
              </option>
            ))}
          </Select>
        )}
      </form>
      <div
        className="settings-catalog-chips"
        role="group"
        aria-label="Model category"
      >
        {surfaces.map(({ id, label, icon: Glyph }) => (
          <button
            key={id}
            type="button"
            className="settings-chip"
            aria-pressed={surface === id}
            onClick={() => {
              setSurface(id);
              setProvider(fixed);
              setQuery('');
              setSearchDraft('');
            }}
          >
            <Glyph size={12} aria-hidden />
            {label}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="settings-divided settings-catalog-note">
          {error}
        </p>
      )}
      {cursorExpired && (
        <div className="settings-divided settings-catalog-note">
          <Button
            disabled={rereading}
            onClick={() => {
              setError('');
              setReload((value) => value + 1);
            }}
          >
            Reload catalog results
          </Button>
        </div>
      )}
      {!browseRows && !summary && !error && (
        <div className="settings-divided settings-catalog-note">
          <Skeleton label="Loading the catalog" />
        </div>
      )}
      {!browseRows && summary && (
        <ul className="settings-model-provider-summaries">
          {summary.providers.length ? (
            summary.providers.map((item) => (
              <li className="settings-divided" key={item.provider_id}>
                <div className="settings-catalog-row-text">
                  <strong>{item.display_name}</strong>
                  <small>
                    {item.ready} of {item.total} {surfaceLabel.toLowerCase()}{' '}
                    model{item.total === 1 ? '' : 's'} ready
                    {item.pinned > 0 ? ` · ${item.pinned} starred` : ''}
                  </small>
                </div>
                <Button
                  variant="secondary"
                  aria-label={`Open ${item.display_name}`}
                  onClick={() => setProvider(item.provider_id)}
                >
                  Open
                </Button>
              </li>
            ))
          ) : (
            <li className="settings-divided settings-catalog-note">
              No {surfaceLabel.toLowerCase()} models saved yet. Refresh after
              connecting a provider.
            </li>
          )}
        </ul>
      )}
      {loading && (
        <div className="settings-divided settings-catalog-note">
          <Skeleton label="Loading model rows" />
        </div>
      )}
      {page && (
        <section
          className="settings-model-provider-results"
          aria-label={provider ? providerName(provider) : 'Search results'}
        >
          <div className="settings-divided settings-catalog-results-head">
            {!fixed && (
              <>
                <IconButton
                  size="sm"
                  label="All providers"
                  onClick={() => {
                    setProvider('');
                    setQuery('');
                    setSearchDraft('');
                  }}
                >
                  <ChevronLeft size={15} aria-hidden />
                </IconButton>
                <strong>
                  {provider ? providerName(provider) : 'Search results'}
                </strong>
              </>
            )}
            <span role="status">
              Showing {page.items.length} of {page.total} models
            </span>
          </div>
          {!page.items.length && (
            <p className="settings-divided settings-catalog-note">
              {/* In one provider's sheet: an empty chat list hasn't been
                  loaded yet; another job may simply have none there. */}
              {fixed && !query
                ? surface === 'chat'
                  ? 'No models listed yet. Refresh the list to load them.'
                  : `${providerName(fixed)} lists no ${surfaceLabel.toLowerCase()} models.`
                : 'No matching models. Try another provider or search.'}
            </p>
          )}
          <ul className="settings-model-row-list">
            {page.items.map((model) => {
              const usable =
                model.configured &&
                model.runtime_ready &&
                model.installed === true;
              // A server's model Row-Bot has not checked yet is a choice too:
              // it is checked once it is the main model or gets a message.
              const unchecked =
                model.check === 'waiting' || model.check === 'running';
              const favourite = model.favourite_rank != null;
              const isDefault = defaults[surface] === model.selection_ref;
              const meta = [
                listing(model),
                model.provider_display_name || humanizeToken(model.provider_id),
                model.context_window
                  ? `reads ${reads(model.context_window)}`
                  : '',
                usable && model.runtime_mode === 'agent' ? 'Agent-ready' : '',
                usable && model.runtime_mode === 'chat_only' ? 'Chat only' : '',
              ].filter(Boolean);
              return (
                <li className="settings-divided" key={model.selection_ref}>
                  <div className="settings-catalog-row-text">
                    <strong title={model.model_id}>
                      {model.display_name}
                      {isDefault && (
                        <span className="settings-catalog-default">
                          {surface === 'chat' ? 'Main model' : 'Default'}
                        </span>
                      )}
                    </strong>
                    <small>
                      {model.check && (
                        <span
                          className={
                            model.check === 'failed'
                              ? 'settings-catalog-warning'
                              : undefined
                          }
                        >
                          {checkWords[model.check]}
                          {' · '}
                        </span>
                      )}
                      {meta.join(' · ')}
                      {!model.configured && (
                        <span className="settings-catalog-warning">
                          {' · '}Connect first
                        </span>
                      )}
                      {model.configured &&
                        !model.runtime_ready &&
                        !model.check && (
                          <span className="settings-catalog-warning">
                            {' · '}Unavailable
                          </span>
                        )}
                    </small>
                  </div>
                  <span
                    className="settings-catalog-caps"
                    title={model.categories.map(humanizeToken).join(', ')}
                  >
                    {model.categories.map((category) => {
                      const Glyph = capability[category];
                      return Glyph ? (
                        <Glyph key={category} size={14} aria-hidden />
                      ) : null;
                    })}
                    <span className="visually-hidden">
                      {model.categories.map(humanizeToken).join(', ')}
                    </span>
                  </span>
                  <div className="settings-model-row-actions">
                    {model.check && (
                      <Button
                        className="settings-model-check"
                        aria-label={`Check ${model.display_name}`}
                        disabled={model.check === 'running' || !!busyRef}
                        onClick={() => void act('check', model)}
                      >
                        Check
                      </Button>
                    )}
                    {model.local_settings && (
                      <LocalModelSettingsButton
                        controller={controller}
                        modelRef={model.selection_ref}
                        name={model.display_name}
                        size="sm"
                      />
                    )}
                    <IconButton
                      size="sm"
                      label={
                        favourite
                          ? `Remove ${model.display_name} from your models`
                          : `Add ${model.display_name} to your models`
                      }
                      pressed={favourite}
                      className="settings-model-favourite"
                      disabled={
                        (!usable && !unchecked && !favourite) || !!busyRef
                      }
                      onClick={() => void act('favourite', model)}
                    >
                      <Star
                        size={14}
                        fill={favourite ? 'currentColor' : 'none'}
                        aria-hidden
                      />
                    </IconButton>
                    {surface !== 'voice' && (
                      <IconButton
                        size="sm"
                        // Says what it does: chat's is the main model (F11).
                        label={`Make ${model.display_name} the ${surface === 'chat' ? 'main' : surface} model`}
                        disabled={
                          !(usable || (unchecked && surface === 'chat')) ||
                          isDefault ||
                          !!busyRef
                        }
                        onClick={() => void act('default', model)}
                      >
                        <Check size={14} aria-hidden />
                      </IconButton>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {page.next_cursor && (
            <div className="settings-divided settings-catalog-more">
              <Button
                variant="ghost"
                disabled={loadingMore || cursorExpired || rereading}
                onClick={() => void showMore()}
              >
                {loadingMore ? 'Loading more models…' : 'Show more models'}
              </Button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
