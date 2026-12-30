import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { Check, ChevronRight, MoreHorizontal } from 'lucide-react';
import type { ProactiveMomentView } from '../../api/types';
import { parseTimestamp, relativeTime } from '../../ui/format';
import { SafeInlineMarkdown } from '../shell/chat-parity-markdown';
import {
  IconButton,
  Menu,
  Skeleton,
  type MenuAction,
} from '../../ui/primitives';
import { useNotify } from '../../ui/overlays';
import { actionProblem, useMomentActions } from './moment-actions';
import { introduced, ProactiveIntro } from './ProactiveIntro';
import { useMinute, useProactive, type ProactiveIO } from './proactive-state';
import {
  KIND_TILES,
  actionIcon,
  briefLines,
  currentBrief,
  dayTitle,
  daysAhead,
  groupMoments,
  preparedWords,
} from './words';
import './proactive.css';

/**
 * "in 8 minutes" to the meeting, "in 3 days" to the birthday, or how long the
 * moment has waited. Never when the moment itself was due: that is Row-Bot's
 * own timing, and Not now moves it (U98).
 */
function timeWords(moment: ProactiveMomentView, now: Date): string {
  const starts = parseTimestamp(moment.starts_at);
  if (starts && moment.kind === 'date')
    return new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' }).format(
      daysAhead(starts, now),
      'day',
    );
  if (starts && starts.getTime() > now.getTime())
    return relativeTime(starts, now);
  const at = moment.shown_at || moment.created_at;
  return at ? relativeTime(at, now) : '';
}

/**
 * One moment as a Home row: its kind's tile, the line, what was prepared
 * and the time. The row does the primary action (or explains itself); the
 * actions and "…" (Not now, Less like this, Why this?, Done) sit beside it.
 * On a narrow Home the time and what was prepared go under the title, and
 * the actions under them, so the title keeps the row's width.
 */
export function MomentRow({
  moment,
  now,
  onAction,
  onWhy,
  menu,
}: {
  moment: ProactiveMomentView;
  now: Date;
  onAction(action: ProactiveMomentView['actions'][number]): void;
  onWhy(): void;
  menu: MenuAction[];
}) {
  const tile = KIND_TILES[moment.kind];
  const [first] = moment.actions;
  const prepared = preparedWords(moment);
  const time = timeWords(moment, now);
  return (
    <li
      className="overview-row proactive-moment"
      data-urgency={moment.urgency}
      data-moment={moment.moment_id}
    >
      <button
        type="button"
        className="overview-row-button"
        aria-label={[
          moment.title,
          time,
          prepared,
          first ? first.label : 'Why this?',
        ]
          .filter(Boolean)
          .join('. ')}
        onClick={() => (first ? onAction(first) : onWhy())}
      >
        <span className="overview-tile" data-tone={tile.tone} aria-hidden>
          {tile.icon}
        </span>
        <span className="overview-row-text">
          <span className="overview-row-title">{moment.title}</span>
          {(prepared || time) && (
            <span className="overview-row-meta">
              {prepared}
              {time && (
                <span className="proactive-moment-when" aria-hidden>
                  {prepared ? ' · ' : ''}
                  {time}
                </span>
              )}
            </span>
          )}
        </span>
        <span className="overview-row-time" aria-hidden>
          {time}
        </span>
        <ChevronRight className="overview-row-chevron" size={15} aria-hidden />
      </button>
      <div className="overview-row-actions proactive-row-actions">
        {moment.actions.slice(0, 2).map((action) => (
          <IconButton
            key={action.id}
            size="sm"
            label={action.label}
            onClick={() => onAction(action)}
          >
            {actionIcon(action.id, 15)}
          </IconButton>
        ))}
        <Menu
          label={`More for ${moment.title}`}
          hint="More"
          iconOnly
          variant="ghost"
          className="icon-action icon-action-sm"
          actions={menu}
        >
          <MoreHorizontal size={15} aria-hidden />
        </Menu>
      </div>
    </li>
  );
}

/**
 * Home › For you, in place of Today while Proactive is on: the morning brief
 * first, expanded, then Now / Later today / Ready when you are, ending with
 * "That's everything for today." Today's fact rows (an agent at work, the
 * next workflow) join Later today, or their own day's heading ("Tomorrow")
 * when they happen on a later day; its memories line is the footer. Expired
 * moments leave quietly; with nothing at all, it doesn't render.
 *
 * On a phone (`waitingOnly`) it is only what waits: the brief and the moments
 * in one list, with Drafts beside the heading; no introduction, fact rows or
 * closing line, and nothing at all while nothing waits.
 *
 * Its sheets (Why this?, Drafts) stay open when the list leaves Home: opening
 * the last moment's draft settles it.
 */
export default function ForYou({
  io,
  now: fixedNow,
  order = 3,
  today = [],
  ahead = [],
  footer,
  introWaits = false,
  waitingOnly = false,
  settled = true,
}: {
  io?: ProactiveIO | null;
  now?: Date;
  /** Its place in Overview's entrance. */
  order?: number;
  /** Today's plain fact rows, shown under Later today. */
  today?: ReactNode[];
  /** Fact rows on a later day (the next workflow runs tomorrow), under that day's heading. */
  ahead?: { at: Date; row: ReactNode }[];
  /** One quiet line under the closing line ("12 memories saved this week"). */
  footer?: string;
  /** Another first-run note is on Home: the introduction waits until it is closed. */
  introWaits?: boolean;
  /** A phone's short Home: only what waits. */
  waitingOnly?: boolean;
  /** What stands above it on Home is read: scrolled to now, it stays in view. */
  settled?: boolean;
}) {
  const { store, view } = useProactive(io);
  const now = useMinute(fixedNow);
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const [dismissedIntro, setDismissedIntro] = useState(false);
  const notify = useNotify();
  const section = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const actions = useMomentActions(store, {
    navigate: (to) => navigate(to),
  });
  useEffect(() => store?.watchDrafts(), [store]);
  // A draft or a moment's Why this, opened from Buddy's bubble, the strip or
  // the desktop pet, lands here (`?draft=`, `?why=`).
  const draftParam = search.get('draft');
  const whyParam = search.get('why');
  const openDrafts = actions.drafts;
  const openWhy = actions.why;
  useEffect(() => {
    if ((!draftParam && !whyParam) || !store) return;
    if (draftParam === 'all') openDrafts(null);
    // From a moment's own action: the moment is settled once the draft shows.
    else if (draftParam) openDrafts(draftParam, true);
    if (whyParam) {
      const listed = store
        .getView()
        .moments?.find((moment) => moment.moment_id === whyParam);
      if (listed) openWhy(listed);
      else
        void store.io
          .moment(whyParam)
          .then((detail) => openWhy(detail.moment))
          .catch((cause) => notify(actionProblem(cause), 'warning'));
    }
    const next = new URLSearchParams(search);
    next.delete('draft');
    next.delete('why');
    setSearch(next, { replace: true });
    // Only a new ?draft= or ?why= opens a sheet.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftParam, whyParam, store]);
  // "Open For you" (`#for-you`): read what waits now, then bring the list into view,
  // or say that nothing waits any more.
  const { hash, key: arrival } = useLocation();
  const [fresh, setFresh] = useState('');
  const asked = hash === '#for-you' && Boolean(store);
  const moves = useRef(false);
  useEffect(() => {
    if (!asked || !store) return;
    let left = false;
    void store.reload().then(() => {
      if (!left) setFresh(arrival);
    });
    return () => {
      left = true;
    };
  }, [asked, arrival, store]);
  useEffect(() => {
    if (!asked || fresh !== arrival) return;
    if (section.current) {
      section.current.scrollIntoView?.({ block: 'start' });
      moves.current = !settled;
      heading.current?.focus({ preventScroll: true });
    } else
      notify(
        store?.getView().error
          ? 'Couldn’t read For you just now.'
          : 'Nothing is waiting for you now.',
      );
    // Used up: the same link brings it into view again.
    setSearch(search, { replace: true, preventScrollReset: true });
    // Only a new arrival moves the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked, fresh, arrival]);
  useEffect(() => {
    // Just opened, and Needs you came in above the list: bring it back into view.
    if (!settled || !moves.current) return;
    moves.current = false;
    section.current?.scrollIntoView?.({ block: 'start' });
  }, [settled]);
  const serverIntroduced = view.settings?.introduced;
  useEffect(() => {
    // Answered on this device before the server kept it: tell the server once.
    if (store && serverIntroduced === false && introduced())
      void store
        .settingsChanged(() => store.io.changeSettings({ introduced: true }))
        .catch(() => undefined);
  }, [store, serverIntroduced]);
  const style = { '--overview-order': order } as CSSProperties;
  // One place for the sheets whatever the list shows, so one that is open stays.
  const page = (list: ReactNode) => (
    <>
      {list}
      {actions.sheets}
    </>
  );
  if (!store || view.unavailable) return page(null);
  if (!view.settings || !view.moments) {
    if (waitingOnly) return page(null);
    return page(
      view.error ? (
        <section className="overview-section overview-cell" style={style}>
          <p className="overview-error" role="status">
            Couldn’t read For you just now. Monitor may say more.
          </p>
        </section>
      ) : (
        <section
          className="overview-section overview-cell"
          style={style}
          aria-labelledby="overview-for-you"
          aria-busy="true"
        >
          <header className="overview-section-title">
            <h3 id="overview-for-you">For you</h3>
          </header>
          <Skeleton label="Reading For you" />
        </section>
      ),
    );
  }
  const settings = view.settings;
  // Once per person: the server keeps whether it was answered (any device).
  const intro =
    !waitingOnly &&
    !introWaits &&
    !dismissedIntro &&
    !settings.introduced &&
    !introduced();
  if (settings.level === 'off' && !intro) return page(null);
  const brief = currentBrief(view.moments, now);
  const groups = groupMoments(view.moments, now).map((group) => ({
    ...group,
    // Moments carried in the brief show there, unless they are Now.
    moments:
      brief && group.id !== 'now'
        ? group.moments.filter((moment) => moment.surface !== 'brief')
        : group.moments,
  }));
  const facts = waitingOnly ? [] : today;
  const later = groups.find((group) => group.id === 'later');
  const shown = groups.filter(
    (group) => group.moments.length || (group.id === 'later' && facts.length),
  );
  if (!later && facts.length)
    shown.push({ id: 'later', title: 'Later today', moments: [] });
  // A later day's fact rows under that day's own heading, soonest first.
  const days: { id: string; title: string; rows: ReactNode[] }[] = [];
  for (const { at, row } of [...(waitingOnly ? [] : ahead)].sort(
    (left, right) => left.at.getTime() - right.at.getTime(),
  )) {
    const id = `day-${daysAhead(at, now)}`;
    const day = days.find((item) => item.id === id);
    if (day) day.rows.push(row);
    else days.push({ id, title: dayTitle(at, now), rows: [row] });
  }
  const drafts = view.drafts?.length ?? 0;
  const empty = !brief && !shown.length && !days.length;
  if (empty && !intro) return page(null);
  const lines = brief ? briefLines(brief.body) : [];
  const ordered = [
    ...['now', 'later']
      .map((id) => shown.find((group) => group.id === id))
      .filter((group): group is (typeof shown)[number] => Boolean(group)),
    ...days.map((day) => ({
      id: day.id,
      title: day.title,
      moments: [],
      rows: day.rows,
    })),
    ...shown.filter((group) => group.id === 'ready'),
  ];
  const rows = (moments: readonly ProactiveMomentView[]) =>
    moments.map((moment) => (
      <MomentRow
        key={moment.moment_id}
        moment={moment}
        now={now}
        onAction={(action) => actions.perform(moment, action)}
        onWhy={() => actions.why(moment)}
        menu={actions.menu(moment)}
      />
    ));
  const waiting = ordered.flatMap((group) => group.moments);
  return page(
    <section
      ref={section}
      id="for-you"
      className="overview-section overview-cell proactive-for-you"
      style={style}
      aria-labelledby="overview-for-you"
    >
      <header className="overview-section-title">
        <h3 id="overview-for-you" ref={heading} tabIndex={-1}>
          For you
        </h3>
        {drafts > 0 && (
          <button
            type="button"
            className="overview-section-link"
            onClick={() => openDrafts(null)}
          >
            Drafts <span className="proactive-count">{drafts}</span>
            <ChevronRight size={13} aria-hidden />
          </button>
        )}
      </header>
      {intro && (
        <ProactiveIntro
          store={store}
          settings={settings}
          onDone={() => setDismissedIntro(true)}
        />
      )}
      {brief && (
        <div
          className="proactive-brief"
          role="region"
          aria-labelledby={`brief-${brief.moment_id}`}
        >
          <div className="proactive-brief-head">
            <span className="overview-tile" data-tone="accent" aria-hidden>
              {KIND_TILES.brief.icon}
            </span>
            <h4 id={`brief-${brief.moment_id}`}>{brief.title}</h4>
            <Menu
              label={`More for ${brief.title}`}
              hint="More"
              iconOnly
              variant="ghost"
              className="icon-action icon-action-sm"
              actions={actions.menu(brief)}
            >
              <MoreHorizontal size={15} aria-hidden />
            </Menu>
          </div>
          {lines.length > 0 ? (
            <ul className="proactive-brief-lines">
              {lines.map((line, index) => (
                <li key={index}>
                  <SafeInlineMarkdown text={line} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="proactive-brief-lines">Nothing needs you today.</p>
          )}
        </div>
      )}
      {waitingOnly && waiting.length > 0 && (
        <ul className="overview-rows" aria-labelledby="overview-for-you">
          {rows(waiting)}
        </ul>
      )}
      {!waitingOnly &&
        ordered.map((group) => (
          <div
            key={group.id}
            className="proactive-group"
            data-group={group.id}
            role="group"
            aria-labelledby={`for-you-${group.id}`}
          >
            <h4 id={`for-you-${group.id}`} className="proactive-group-title">
              {group.title}
            </h4>
            <ul className="overview-rows">
              {rows(group.moments)}
              {group.id === 'later' && facts}
              {'rows' in group && group.rows}
            </ul>
          </div>
        ))}
      {!empty && !waitingOnly && (
        <p className="proactive-closing">
          <Check size={14} aria-hidden /> That’s everything for today.
        </p>
      )}
      {footer && !waitingOnly && <p className="proactive-footer">{footer}</p>}
      {view.error && (
        <p className="overview-error" role="status">
          Couldn’t read For you just now. Monitor may say more.
        </p>
      )}
    </section>,
  );
}
