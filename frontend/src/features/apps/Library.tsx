import {
  useEffect,
  useEffectEvent,
  useId,
  useState,
  type ReactNode,
} from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { LayoutGrid, MoreHorizontal, Plus, Search } from 'lucide-react';
import { useRuntime } from '../../runtime';
import { clientError } from '../../api/errors';
import type {
  IntegrationEntry,
  IntegrationEntryPage,
  IntegrationSearchRequest,
} from '../../api/types';
import {
  Button,
  EmptyState,
  ErrorState,
  IconButton,
  Input,
  Menu,
  Segmented,
  Skeleton,
} from '../../ui/primitives';
import { usePhone } from '../../ui/on-your-computer';
import { useLargeText } from '../../ui/text-size';
import { PhonePlaceActions } from '../shell/PhonePlace';
import AddFromLink, { type LinkedAddress } from './AddFromLink';
import { installAddress, installKind } from './install-link';
import SkillDrafts from '../skills/SkillDrafts';
import { SettingsAdvanced } from '../settings/anatomy';
import {
  activeFilters,
  FilterBar,
  FiltersOn,
  filterQuery,
  rememberBacked,
  rememberedBacked,
  SearchResults,
  type Filters,
} from './SearchResults';
import {
  attentionOrder,
  categories,
  categoryIcons,
  CHAT_APPS,
  fromApp,
  ItemCard,
  starting,
  useAppCatalog,
  yourItems,
} from './parts';

const NOUN = {
  app: ['an app', 'apps', 'Your apps'],
  skill: ['a skill', 'skills', 'Your skills'],
} as const;

const PLACEHOLDER = {
  app: {
    phone: 'Find an app or a job',
    wide: 'Find an app or a job, like “send email”',
  },
  skill: { phone: 'Find a skill', wide: 'Find a skill, like “pdf”' },
} as const;

/**
 * Asking beyond the copies kept here, and what leaves when you do. It goes by what is searched, not by the page:
 * the Apps page can search skills, and only a skill catalog is sent the words (the others are whole lists).
 */
const ONLINE = {
  app: {
    action: 'Refresh catalogs',
    help: 'Gets the latest Hermes and Row-Bot lists and searches again. What you typed isn’t sent. Update the MCP Registry in Advanced › Catalogs.',
    done: 'Searched again, using the latest lists Row-Bot could get.',
    hint: 'refresh catalogs',
  },
  skill: {
    action: 'Search online catalogs',
    help: 'Also searches ClawHub and GitHub, which may get what you typed.',
    done: 'Includes online catalogs.',
    hint: 'search online catalogs',
  },
} as const;

/**
 * What each page is for, in one line, and where the other one is. Plain text:
 * both pages sit side by side in Settings, and a link inside a sentence is too
 * small a target on a phone.
 */
const ABOUT = {
  app: 'Apps let Row-Bot use a service for you, like GitHub or Gmail. To teach it how to do a task, add a skill in Skills.',
  skill:
    'Skills teach Row-Bot how to do a task. Some work with an app, like GitHub, which you connect in Apps.',
} as const;

/** One card per app: the ways you set up for one app (an account and a key, say) share its card. */
function byApp(items: IntegrationEntry[]) {
  const groups = new Map<string, IntegrationEntry[]>();
  for (const entry of items) {
    const key = entry.app ? `app:${entry.app.id}` : entry.id;
    groups.set(key, [...(groups.get(key) ?? []), entry]);
  }
  return [...groups.values()];
}

function Cards({
  groups,
  revision,
}: {
  groups: IntegrationEntry[][];
  revision?: string;
}) {
  const catalog = useAppCatalog();
  return (
    <ul className="app-grid">
      {groups.map(([entry, ...others]) => (
        <ItemCard
          key={entry.id}
          entry={entry}
          ways={[entry, ...others]}
          revision={revision}
          app={entry.app ? catalog.get(entry.app.id) : undefined}
        />
      ))}
    </ul>
  );
}

const single = (items: IntegrationEntry[]) => items.map((entry) => [entry]);

/** Apps home and the Skills library: yours first, then featured, then everything, all searched locally. */
export default function Library({
  kind,
  setting,
  settingPending = false,
}: {
  kind: 'app' | 'skill';
  setting?: ReactNode;
  settingPending?: boolean;
}) {
  const { controller } = useRuntime();
  const navigate = useNavigate();
  const phone = usePhone();
  const largeText = useLargeText();
  const [params, setParams] = useSearchParams();
  const query = params.get('q') ?? '';
  const category = params.get('category') ?? '';
  const [draft, setDraft] = useState(query);
  const [installed, setInstalled] = useState<IntegrationEntry[] | null>(null);
  const [page, setPage] = useState<IntegrationEntryPage | null>(null);
  const [online, setOnline] = useState(false);
  const [error, setError] = useState('');
  const [missing, setMissing] = useState('');
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [linked, setLinked] = useState<LinkedAddress | null>(null);
  const [retry, setRetry] = useState(0);
  const [look, setLook] = useState(0); // Only the catalog waits on "Preparing…".
  const [follow, setFollow] = useState(0); // Your apps, while one is still connecting.
  const [everything, setEverything] = useState(false);
  const [filters, setFilters] = useState<Filters>(() => ({
    kind,
    backed: rememberedBacked(),
    runs: 'anywhere',
    noSignIn: false,
  }));
  const headingId = useId();
  useEffect(() => {
    // An install link (EC-M1) opens Add from link or file, filled in; its address leaves the page's own.
    const add = params.get('add');
    const refused = params.get('add_refused') === '1';
    if (kind !== 'app' || (add === null && !refused)) return;
    const address = add === null ? null : installAddress(add);
    setLinked(
      address === null
        ? { refused: true }
        : { address, kind: installKind(params.get('kind')) },
    );
    setAdding(true);
    const next = new URLSearchParams(params);
    for (const name of ['add', 'kind', 'add_refused']) next.delete(name);
    setParams(next, { replace: true });
  }, [kind, params, setParams]);
  // The Skills page has its filters from the start: narrowed, it lists results as a search does.
  const filtering = kind === 'skill' && activeFilters(filters, kind) > 0;
  const searching = Boolean(query) || filtering;
  const [one, many, yours] = NOUN[kind];
  useEffect(() => {
    const at = window.location.href;
    const timer = setTimeout(() => {
      // A result opened meanwhile has moved the page on before this page is gone: writing the
      // search now would replace that page with this list again.
      if (draft.trim() === query || window.location.href !== at) return;
      const next = new URLSearchParams(params);
      if (draft.trim()) next.set('q', draft.trim());
      else next.delete('q');
      setParams(next, { replace: true });
    }, 200);
    return () => clearTimeout(timer);
  }, [draft, query, params, setParams]);
  useEffect(() => {
    const abort = new AbortController();
    // Every installed item, page by page, so attention items are never cut off.
    yourItems(controller, kind, abort.signal, setMissing).then(
      (items) => {
        // Items included in a package appear under it; skills from packages appear here too.
        const own = items.flatMap((item) =>
          kind === 'skill'
            ? [item, ...item.children].filter((row) => row.kind === 'skill')
            : [item],
        );
        setInstalled(own.sort((a, b) => attentionOrder(a) - attentionOrder(b)));
      },
      (cause) => {
        if (abort.signal.aborted) return;
        // Following an app that's connecting: one missed read keeps the list, and the next one is still due.
        if (follow) setInstalled((items) => items && [...items]);
        else setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [controller, kind, retry, follow]);
  // Row-Bot is still connecting to some (it just opened, say): their cards follow, without a reload.
  const connecting = installed?.some(starting) ?? false;
  useEffect(() => {
    if (!connecting) return;
    const timer = setTimeout(() => setFollow((n) => n + 1), 2000);
    return () => clearTimeout(timer);
  }, [connecting, installed]);
  const preparing = page?.sources.some((source) => source.status === 'pending');
  // The catalog Row-Bot ships didn't pass its check: say so, never "No apps here yet".
  const refused = page?.sources.find(
    (source) => source.status === 'unavailable',
  )?.message;
  useEffect(() => setFilters((current) => ({ ...current, kind })), [kind]);
  useEffect(() => {
    const abort = new AbortController();
    setOnline(false);
    controller
      .integrationItems(
        {
          scope: 'catalog',
          // Not narrowed, browsing shows everything of the page's own kind.
          ...(searching ? filterQuery(filters) : { kind }),
          query,
          ...(everything ? { all: 'true' as const } : {}),
        },
        abort.signal,
      )
      .then(
        (value) => {
          setPage(value);
          setError('');
        },
        (cause) =>
          !abort.signal.aborted && setError(clientError(cause).message),
      );
    return () => abort.abort();
  }, [controller, kind, query, retry, look, everything, filters, searching]);
  useEffect(() => setEverything(false), [query]);
  useEffect(() => {
    if (!preparing) return;
    // While the Registry index is being prepared, look again shortly.
    const timer = setTimeout(() => setLook((n) => n + 1), 2000);
    return () => clearTimeout(timer);
  }, [preparing, page]);
  const searchOnline = async () => {
    setBusy(true);
    try {
      setPage(
        await controller.searchIntegrationItems({
          query,
          kind: filters.kind,
          refresh: true,
          limit: 50,
          include_incompatible: everything,
          ...(filters.backed
            ? {
                labels: ['official', 'reviewed', 'built_in'] as NonNullable<
                  IntegrationSearchRequest['labels']
                >,
              }
            : {}),
          runs: filters.runs,
          no_sign_in: filters.noSignIn,
        }),
      );
      setOnline(true);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  };
  const more = async () => {
    if (!page?.next_cursor) return;
    setBusy(true);
    try {
      const next = await controller.integrationItems({
        scope: 'catalog',
        ...(searching ? filterQuery(filters) : { kind }),
        query,
        cursor: page.next_cursor,
        ...(everything ? { all: 'true' as const } : {}),
      });
      setPage({ ...next, items: [...page.items, ...next.items] });
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  };
  const lowered = query.toLowerCase();
  // Yours, one card per app in Apps: found by any of its ways' names or the app's.
  const mine = (kind === 'app' ? byApp : single)(installed ?? []).filter(
    (group) =>
      !query ||
      group.some((entry) =>
        `${entry.name} ${entry.app?.name ?? ''}`
          .toLowerCase()
          .includes(lowered),
      ),
  );
  // Skills: Row-Bot's own built-in skills, ready and needing nothing, fold
  // into one row after the person's own and Featured (audit, Skills). A
  // search lists them with the rest.
  const builtIns =
    kind === 'skill' && !query
      ? mine.filter(
          ([entry]) =>
            ['bundled', 'builtin'].includes(entry.source) &&
            attentionOrder(entry) >= 2,
        )
      : [];
  const ownMine = mine.filter((group) => !builtIns.includes(group));
  // An app already among yours is not listed again below: its page has its other ways to connect.
  const have = new Set(
    kind === 'app' ? mine.flat().map((entry) => entry.app?.id) : [],
  );
  const catalog = useAppCatalog();
  const shown = (page?.items ?? []).filter(
    (entry) =>
      (!category ||
        (category === CHAT_APPS
          ? Boolean(
              entry.app &&
              catalog.get(entry.app.id)?.variants.includes('channel'),
            )
          : entry.app?.category === category)) &&
      !(entry.app && have.has(entry.app.id)),
  );
  const isFeatured = (entry: IntegrationEntry) =>
    kind === 'skill'
      ? entry.source === 'featured_skills'
      : Boolean(entry.app?.featured_rank);
  const featured =
    searching || category ? [] : shown.filter(isFeatured).slice(0, 8);
  const rest = shown.filter((entry) => !featured.includes(entry));
  // A category with nothing on the pages read so far: the next pages (or the catalog still being
  // prepared) may hold it, so it reads on with a loading sign, not "No apps here yet" (G24).
  const filling =
    Boolean(category) &&
    Boolean(page) &&
    !shown.length &&
    Boolean(page?.next_cursor || preparing);
  const readOn = useEffectEvent(() => void more());
  useEffect(() => {
    if (filling && page?.next_cursor && !busy) readOn();
  }, [filling, page, busy]);
  // Apps from their vendors (or featured) first; everything else is the community's.
  const community =
    kind === 'app' ? rest.filter((entry) => !fromApp(entry)) : [];
  const leading = rest.filter((entry) => !community.includes(entry));
  // Found only in the community: one heading for them, not an empty one above.
  const onlyCommunity =
    Boolean(page) && !leading.length && community.length > 0;
  // Everything found is already among yours: no "nothing matches" below it.
  const onlyYours =
    Boolean(page) &&
    !rest.length &&
    !featured.length &&
    mine.length > 0 &&
    // Yours are listed whatever the filters say: that nothing else fits them is said.
    Boolean(query || !filtering);
  const nothing =
    Boolean(page) && !filling && !rest.length && !featured.length && !onlyYours;
  const about = ABOUT[kind];
  const sendsWords = filters.kind === 'skill';
  const beyond = ONLINE[sendsWords ? 'skill' : 'app'];
  const changeFilters = (next: Filters) => {
    if (next.backed !== filters.backed) rememberBacked(next.backed);
    setFilters(next);
  };
  const onlineHelp = (
    <p className="settings-help" id={`${headingId}-online`}>
      {beyond.help}
    </p>
  );
  const actions = (
    <div className="button-row">
      {query && (
        <Button
          disabled={busy}
          aria-describedby={`${headingId}-online`}
          onClick={() => void searchOnline()}
        >
          {beyond.action}
        </Button>
      )}
      <Button onClick={() => setAdding(true)}>Add from link or file</Button>
    </div>
  );
  const setCategory = (id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set('category', id);
    else next.delete('category');
    setParams(next, { replace: true });
  };
  const filterBar = (searching || kind === 'skill') && (
    <FilterBar
      filters={filters}
      pageKind={kind}
      total={page ? page.total : null}
      onChange={changeFilters}
    />
  );
  return (
    <div className="apps-library stack">
      <p className="settings-help">{about}</p>
      {phone && kind === 'app' && (
        <PhonePlaceActions>
          <Menu
            label="More for Apps"
            iconOnly
            variant="ghost"
            className="icon-action icon-action-sm"
            actions={[
              {
                label: 'Advanced',
                onSelect: () => navigate('?view=advanced'),
              },
              ...(query && !sendsWords
                ? [
                    {
                      label: beyond.action,
                      description:
                        'Gets the latest lists and searches again. What you typed isn’t sent.',
                      disabled: busy,
                      onSelect: () => void searchOnline(),
                    },
                  ]
                : []),
            ]}
          >
            <MoreHorizontal size={20} aria-hidden />
          </Menu>
        </PhonePlaceActions>
      )}
      {/* One field in both widths, so turning a phone sideways keeps the focus and the keyboard. */}
      <div className={phone ? 'phone-memory-toolbar' : 'apps-toolbar'}>
        <div className={phone ? 'phone-library-search' : 'apps-search-place'}>
          <label
            className={
              phone ? 'library-search phone-memory-search' : 'apps-search'
            }
            data-setting-anchor={kind === 'skill' ? 'skill-library' : undefined}
          >
            <Search size={phone ? 18 : 16} aria-hidden />
            <span className="visually-hidden">Search {many}</span>
            <Input
              type="search"
              value={draft}
              maxLength={256}
              placeholder={
                largeText
                  ? 'Search'
                  : PLACEHOLDER[kind][phone ? 'phone' : 'wide']
              }
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          {phone && filterBar}
        </div>
        {phone ? (
          kind === 'app' ? (
            <IconButton
              label="Add from link or file"
              variant="secondary"
              className="phone-memory-add"
              onClick={() => setAdding(true)}
            >
              <Plus size={20} aria-hidden />
            </IconButton>
          ) : (
            <Menu
              label="Add a skill"
              iconOnly
              variant="secondary"
              className="icon-action phone-memory-add"
              actions={[
                {
                  label: 'Create a skill',
                  onSelect: () => navigate('/settings/skills/new'),
                },
                {
                  label: 'Add from link or file',
                  onSelect: () => setAdding(true),
                },
              ]}
            >
              <Plus size={20} aria-hidden />
            </Menu>
          )
        ) : (
          <>
            {actions}
            {kind === 'app' ? (
              <Link className="button ghost" to="?view=advanced">
                Advanced
              </Link>
            ) : (
              <Link className="button ghost" to="/settings/skills/new">
                Create a skill
              </Link>
            )}
          </>
        )}
      </div>
      {phone && searching && (
        <FiltersOn filters={filters} pageKind={kind} onChange={changeFilters} />
      )}
      {query && !phone && onlineHelp}
      {preparing && (
        <p className="settings-help" role="status">
          Preparing the app catalog… More apps appear in a moment.
        </p>
      )}
      {refused && (
        <ErrorState title="Couldn't check the app catalog">
          {refused}
        </ErrorState>
      )}
      {error && (
        <ErrorState
          title={`Couldn't load ${many}`}
          action={<Button onClick={() => setRetry((n) => n + 1)}>Retry</Button>}
        >
          {error}
        </ErrorState>
      )}
      {missing && !error && (
        <ErrorState
          title={`Some of your ${many} are missing here`}
          action={<Button onClick={() => setRetry((n) => n + 1)}>Retry</Button>}
        >
          {missing}
        </ErrorState>
      )}
      {/* Skills drafted from chats wait here for the person's review (C1). */}
      {!query && setting}
      {kind === 'skill' && !query && <SkillDrafts held={settingPending} />}
      {ownMine.length > 0 && (
        <section aria-labelledby={`${headingId}-yours`}>
          <h3 id={`${headingId}-yours`}>{yours}</h3>
          <Cards groups={ownMine} />
        </section>
      )}
      {!phone && filterBar}
      {searching && online && (
        <p className="settings-help" role="status">
          {beyond.done}
        </p>
      )}
      {kind === 'app' && !query && phone && (
        <Segmented
          className="phone-chips"
          label="Categories"
          value={category}
          onChange={setCategory}
          options={[
            {
              value: '',
              label: 'All',
              icon: <LayoutGrid size={18} aria-hidden />,
            },
            ...categories.map(([value, label]) => {
              const Icon = categoryIcons[value];
              return {
                value: value as string,
                label,
                icon: <Icon size={18} aria-hidden />,
              };
            }),
          ]}
        />
      )}
      {kind === 'app' && !query && !phone && (
        <div className="apps-categories" role="group" aria-label="Categories">
          {categories.map(([id, label]) => (
            <Button
              key={id}
              className="app-chip-button"
              aria-pressed={category === id}
              onClick={() => setCategory(category === id ? '' : id)}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      {featured.length > 0 && (
        <section aria-labelledby={`${headingId}-featured`}>
          <h3 id={`${headingId}-featured`}>Featured</h3>
          <Cards groups={single(featured)} revision={page?.revision} />
        </section>
      )}
      {builtIns.length > 0 && (
        <SettingsAdvanced
          summary={`${builtIns.length} built-in skills`}
          meta="Part of Row-Bot, ready to use"
          anchor="built-in-skills"
        >
          <Cards groups={builtIns} />
        </SettingsAdvanced>
      )}
      {searching && page && shown.length > 0 && (
        <SearchResults
          page={page}
          items={shown}
          query={query}
          summaries={(entry) =>
            entry.kind !== 'skill' && entry.app
              ? catalog.get(entry.app.id)?.summary
              : undefined
          }
          busy={busy}
          everything={everything}
          onMore={() => void more()}
          onEverything={() => setEverything(true)}
        />
      )}
      {(!searching || !page || !shown.length) &&
        !onlyCommunity &&
        !onlyYours &&
        !(refused && !leading.length) && (
          <section
            aria-labelledby={`${headingId}-all`}
            aria-busy={!page || filling}
          >
            <h3 id={`${headingId}-all`}>
              {query
                ? `Results for “${query}”`
                : filtering
                  ? 'Results'
                  : `All ${many}`}
            </h3>
            {(!page || filling) && !error && (
              <Skeleton label={`Loading ${many}`} />
            )}
            {page && !filling && !rest.length && !featured.length && (
              <EmptyState
                title={
                  query
                    ? `No ${many} match “${query}”`
                    : filtering
                      ? 'Nothing matches these filters'
                      : `No ${many} here yet`
                }
                action={actions}
              >
                {query
                  ? `Try another word, ${beyond.hint}, or add ${one} from a link.`
                  : filtering
                    ? 'Clear a filter to see more.'
                    : `Add ${one} from a link or a file.`}
              </EmptyState>
            )}
            <Cards groups={single(leading)} revision={page?.revision} />
          </section>
        )}
      {!searching && community.length > 0 && (
        <section aria-labelledby={`${headingId}-community`}>
          <h3 id={`${headingId}-community`}>
            {onlyCommunity ? 'From the community' : 'More from the community'}
          </h3>
          <Cards groups={single(community)} revision={page?.revision} />
        </section>
      )}
      {!searching &&
        (page?.next_cursor || (Boolean(page?.hidden) && !everything)) && (
          <div className="button-row">
            {page?.next_cursor && (
              <Button disabled={busy} onClick={() => void more()}>
                Show more
              </Button>
            )}
            {Boolean(page?.hidden) && !everything && (
              <Button
                className="settings-link"
                onClick={() => setEverything(true)}
              >
                Show all results
              </Button>
            )}
          </div>
        )}
      {/* A phone's results come first. Asking further is under them where it may send what you typed, and says so;
          where it only gets newer lists, it's in the header's ⋯. With nothing found, the button is up there with
          "No apps match", and this line says what it does. */}
      {phone && query && (sendsWords || nothing) && (
        <div className="apps-beyond">
          {!nothing && (
            <Button
              className="settings-link"
              disabled={busy}
              aria-describedby={`${headingId}-online`}
              onClick={() => void searchOnline()}
            >
              {beyond.action}
            </Button>
          )}
          {onlineHelp}
        </div>
      )}
      <AddFromLink
        key={linked ? JSON.stringify(linked) : ''}
        open={adding}
        kind={kind}
        linked={linked}
        onClose={() => {
          setAdding(false);
          setLinked(null);
        }}
      />
    </div>
  );
}
