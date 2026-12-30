import { useEffect, useState, useSyncExternalStore } from 'react';
import { Folder, Laptop, MoreHorizontal, X } from 'lucide-react';
import { usePhone } from '../../ui/on-your-computer';
import type { ClientController } from '../../api';
import { clientError } from '../../api/errors';
import type { ClientPlatform } from '../../platform';
import { pickSettingsFolder } from '../settings/settings-folder';
import type {
  WikiCopies,
  WikiKeptNote,
  WikiKeptNotes,
  WikiOlderCopies,
  WikiSettingsSnapshot,
  WikiTidySummary,
} from '../../api/types';
import {
  Button,
  Disclosure,
  Field,
  IconButton,
  Input,
  Menu,
  Toggle,
} from '../../ui/primitives';
import { useOptionalOverlay } from '../../ui/overlays';
import { AppLink } from '../../ui/app-link';
import { SettingsGroup, SettingsItem, StatusLine } from '../settings/anatomy';
import { plural } from './memory-import-io';

export type WikiAction =
  | 'wiki.configure'
  | 'wiki.publish'
  | 'wiki.rebuild'
  | 'wiki.import'
  | 'wiki.sync';
export interface WikiStatus {
  schema_version: number;
  revision: string;
  enabled: boolean;
  availability: 'available' | 'scope_required' | 'unavailable';
  /** The folder chosen in this window; null when only the saved one was checked. */
  scope_id: string | null;
  articles: number | null;
  edited: number | null;
  conflicts: number | null;
}
export interface WikiArticle {
  article_id: string;
  entity_id: string | null;
  title: string;
  status:
    | 'unchanged'
    | 'edited'
    | 'conflict'
    | 'legacy_review'
    | 'missing'
    | 'unmanaged';
  vault_hash: string | null;
  db_revision: string | null;
}
export interface WikiPage {
  schema_version: number;
  revision: string;
  scope_id: string;
  items: WikiArticle[];
  total: number;
  next_cursor: string | null;
}
export interface WikiArticleReview {
  article_id: string;
  entity_id: string | null;
  title: string;
  vault_text: string;
  vault_hash: string;
  database_text: string | null;
  db_revision: string | null;
}
export interface WikiReview {
  schema_version: number;
  action: WikiAction;
  scope_id: string;
  revision: string;
  source_revision: string | null;
  vault_revision: string | null;
  articles: WikiArticleReview[];
  enabled: boolean | null;
  action_digest: string;
  review_id: string;
  entity_id?: string | null;
  entity_revision?: string | null;
}

/** Settings acts only in a folder the person chose in this window, a few minutes ago at most. */
const needsFolder = (error: unknown) =>
  ['folder_selection_required', 'capability_revoked'].includes(
    (error as { code?: string } | null)?.code ?? '',
  );

/** Keep the authorized folder grant inside the authenticated owner, never presentation state. */
export function createWikiSettingsSession(
  controller: ClientController,
  platform: () => ClientPlatform,
) {
  let folderGrant: string | undefined;
  const requireGrant = () => {
    if (!folderGrant) throw { code: 'folder_selection_required' };
    return folderGrant;
  };
  return new WikiSettingsSession({
    status: async (signal) => {
      if (folderGrant)
        try {
          return await controller.wikiStatus(folderGrant, signal);
        } catch (error) {
          if (!needsFolder(error)) throw error;
          // A choice lasts minutes; the saved folder can still be checked.
          folderGrant = undefined;
        }
      return controller.wikiStatus(undefined, signal);
    },
    copies: (signal) => controller.wikiCopies(signal),
    articles: (cursor, signal) =>
      controller.wikiArticles(requireGrant(), cursor, signal),
    article: (article, signal) =>
      controller.wikiArticle(requireGrant(), article, signal),
    review: (action, payload, signal) =>
      controller.reviewWiki(action, requireGrant(), payload, signal),
    execute: (action, payload, review, commandId) =>
      controller.executeWiki({
        command_id: commandId,
        type: action,
        payload: {
          ...payload,
          review_id: review.review_id,
          folder_grant: requireGrant(),
        },
      }),
    receipt: async (commandId, signal) => {
      try {
        return await controller.wikiReceipt(requireGrant(), commandId, signal);
      } catch (error) {
        if ((error as { code?: string }).code === 'not_found') return null;
        throw error;
      }
    },
    // Picked in the desktop window: the server can't show a picker (B280).
    chooseVault: async () => {
      const result = await pickSettingsFolder(platform(), controller);
      if (result.status === 'selected' && result.grant_id) {
        folderGrant = result.grant_id;
        return result.name ?? 'Authorized folder';
      }
      return undefined;
    },
    inBrowser: async () => {
      const found = await platform().discover();
      return found.status === 'ok' && found.value.kind === 'browser';
    },
    openFolder: (signal) => controller.openWikiFolder(signal),
    deleteNotes: (id) => controller.deleteWikiKeptNote(id),
  });
}
type LeftReason =
  | 'unreadable'
  | 'title'
  | 'details'
  | 'connection'
  | 'both_changed'
  | 'changed_meanwhile'
  | 'forgotten'
  | 'failed';
export interface WikiResult {
  command_id: string;
  status: 'completed' | 'partial';
  action: WikiAction;
  count: number;
  conflicts: number;
  /** The articles a sync left as they are, and why. */
  left?: { title: string; reason: LeftReason }[];
  code: string | null;
}
type Payload = {
  revision: string;
  enabled?: boolean;
  entity_id?: string;
  article_ids?: string[];
};
export interface WikiSettingsIO {
  status(signal: AbortSignal): Promise<WikiStatus>;
  copies?(signal: AbortSignal): Promise<WikiCopies>;
  articles(cursor: string | undefined, signal: AbortSignal): Promise<WikiPage>;
  article(id: string, signal: AbortSignal): Promise<WikiArticleReview>;
  review(
    action: WikiAction,
    payload: Payload,
    signal: AbortSignal,
  ): Promise<WikiReview>;
  execute(
    action: WikiAction,
    payload: Payload,
    review: WikiReview,
    commandId: string,
  ): Promise<WikiResult>;
  receipt(commandId: string, signal: AbortSignal): Promise<WikiResult | null>;
  chooseVault?(): Promise<string | undefined>;
  openFolder?(
    signal: AbortSignal,
  ): Promise<{ status: 'opened' | 'unavailable' | 'not_found' | 'denied' }>;
  deleteNotes?(id: string): Promise<unknown>;
  /** Row-Bot is open in a browser, which can't choose a folder. */
  inBrowser?(): Promise<boolean>;
}
interface State {
  status: WikiStatus | null;
  page: WikiPage | null;
  article: WikiArticleReview | null;
  enabled: boolean;
  entityId: string;
  selected: string[];
  trimmed: boolean;
  review: { value: WikiReview; payload: Payload } | null;
  pending: {
    action: WikiAction;
    payload: Payload;
    review: WikiReview;
    commandId: string;
  } | null;
  result: WikiResult | null;
  busy: boolean;
  error: string | null;
  /** The person pressed something that needs the folder chosen first. */
  folderAsked: boolean;
  authorizedFolder: string;
  openStatus: string;
  /** When Check vault sync last read the vault, so a check always shows. */
  checkedAt: string;
  copies: WikiCopies | null;
  inBrowser: boolean;
}
const initial = (): State => ({
  status: null,
  page: null,
  article: null,
  enabled: false,
  entityId: '',
  selected: [],
  trimmed: false,
  review: null,
  pending: null,
  result: null,
  busy: false,
  error: null,
  folderAsked: false,
  authorizedFolder: '',
  openStatus: '',
  checkedAt: '',
  copies: null,
  inBrowser: false,
});
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

/** Inject once per authenticated settings lifetime; disposing purges private text. */
export class WikiSettingsSession {
  private state = initial();
  private listeners = new Set<() => void>();
  private disposed = false;
  private reader: AbortController | null = null;
  constructor(private io: WikiSettingsIO) {}
  getSnapshot = () => this.state;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private set(patch: Partial<State>) {
    if (this.disposed) return;
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((fn) => fn());
  }
  /** The notes older copies hold: slow in an old vault, so nothing waits for it. */
  loadCopies = async (signal: AbortSignal) => {
    try {
      const copies = await this.io.copies?.(signal);
      if (copies && !signal.aborted) this.set({ copies });
    } catch {
      // Told the next time the page is opened.
    }
  };
  /** So the page says where a folder is chosen before the person tries (U83). */
  lookWhere = async () => {
    try {
      this.set({ inBrowser: (await this.io.inBrowser?.()) ?? false });
    } catch {
      // Pressing Change… says it.
    }
  };
  /** Delete one file of kept notes; what went wrong, or an empty text. */
  deleteNotes = async (id: string) => {
    if (!this.io.deleteNotes || this.disposed) return '';
    try {
      await this.io.deleteNotes(id);
    } catch (cause) {
      return clientError(cause).message;
    }
    const { copies } = this.state;
    if (copies?.notes) {
      const items = copies.notes.items.filter((note) => note.id !== id);
      const count = copies.notes.count - 1;
      this.set({
        copies: { ...copies, notes: count ? { count, items } : null },
      });
    }
    return '';
  };
  hasRetained = () =>
    !this.disposed &&
    Boolean(
      this.state.pending ||
      this.state.review ||
      this.state.busy ||
      this.state.entityId ||
      (this.state.status && this.state.enabled !== this.state.status.enabled),
    );
  dispose = () => {
    this.reader?.abort();
    this.state = initial();
    this.disposed = true;
    this.listeners.forEach((fn) => fn());
  };
  private async read(work: (signal: AbortSignal) => Promise<void>) {
    if (this.disposed || this.state.busy) return;
    const controller = new AbortController();
    this.reader = controller;
    this.set({ busy: true, error: null, folderAsked: false });
    try {
      await work(controller.signal);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (needsFolder(cause))
        this.set({
          folderAsked: true,
          enabled: this.state.status?.enabled ?? this.state.enabled,
        });
      else
        this.set({
          error:
            'Wiki state could not be loaded. Reload and review the current versions.',
        });
    } finally {
      if (this.reader === controller) {
        this.reader = null;
        this.set({ busy: false });
      }
    }
  }
  load = async () => {
    if (this.state.pending) return;
    await this.read(async (signal) => {
      const status = await this.io.status(signal);
      const page =
        status.scope_id !== null && status.articles !== null
          ? await this.io.articles(undefined, signal)
          : null;
      if (signal.aborted) return;
      this.set({
        status,
        page,
        ...(status.scope_id === null ? { authorizedFolder: '' } : {}),
        enabled: status.enabled,
        selected: [],
        review: null,
        article: null,
        trimmed: false,
      });
    });
  };
  /** Check vault sync: read it again and say when, even if nothing changed. */
  check = async () => {
    if (this.state.pending || this.state.busy) return;
    this.set({ checkedAt: '' });
    await this.load();
    if (!this.state.error) this.set({ checkedAt: new Date().toISOString() });
  };
  more = async () => {
    const page = this.state.page;
    if (!page?.next_cursor || this.state.pending) return;
    await this.read(async (signal) => {
      const next = await this.io.articles(page.next_cursor!, signal);
      if (signal.aborted) return;
      if (next.revision !== page.revision || next.scope_id !== page.scope_id)
        throw new Error('stale');
      const items = [...page.items, ...next.items];
      this.set({
        page: { ...next, items: items.slice(-200) },
        trimmed: this.state.trimmed || items.length > 200,
      });
    });
  };
  enabled = async (enabled: boolean) => {
    if (!this.state.busy && !this.state.pending) {
      this.set({ enabled, review: null });
      await this.start('wiki.configure');
    }
  };
  entityId = (entityId: string) => {
    if (!this.state.busy && !this.state.pending)
      this.set({ entityId, review: null });
  };
  select = (id: string, selected: boolean) => {
    if (this.state.busy || this.state.pending) return;
    const ids = this.state.selected.filter((value) => value !== id);
    if (selected && ids.length < 50) ids.push(id);
    this.set({ selected: ids, review: null });
  };
  open = async (id: string) => {
    await this.read(async (signal) => {
      const article = await this.io.article(id, signal);
      if (!signal.aborted) this.set({ article });
    });
  };
  closeArticle = () => {
    if (!this.state.busy) this.set({ article: null });
  };
  chooseVault = async () => {
    if (!this.io.chooseVault || this.state.pending || this.state.busy) return;
    this.set({ busy: true, error: null, folderAsked: false });
    let authorizedFolder: string | undefined;
    try {
      authorizedFolder = await this.io.chooseVault();
    } catch (cause) {
      // Say why no folder opened (the desktop app, reconnecting) (B280).
      this.set({ busy: false, error: clientError(cause).message });
      return;
    }
    this.set({
      busy: false,
      ...(authorizedFolder ? { authorizedFolder } : {}),
    });
    if (authorizedFolder) await this.load();
  };
  canChooseVault = () => Boolean(this.io.chooseVault);
  canOpenFolder = () => Boolean(this.io.openFolder);
  openFolder = async () => {
    if (!this.io.openFolder || this.state.pending || this.state.busy) return;
    await this.read(async (signal) => {
      const result = await this.io.openFolder!(signal);
      if (!signal.aborted)
        this.set({
          openStatus:
            result.status === 'opened'
              ? 'Vault folder opened.'
              : result.status === 'not_found'
                ? 'The configured vault folder was not found.'
                : 'Opening the vault folder is unavailable on this platform.',
        });
    });
  };
  review = async (action: WikiAction, articleId?: string) => {
    const status = this.state.status;
    if (!status || this.state.pending) return;
    this.set({ review: null });
    const payload: Payload = { revision: status.revision };
    if (action === 'wiki.configure') payload.enabled = this.state.enabled;
    if (action === 'wiki.publish') payload.entity_id = this.state.entityId;
    if (action === 'wiki.import') payload.article_ids = [articleId!];
    if (action === 'wiki.sync') payload.article_ids = [...this.state.selected];
    await this.read(async (signal) => {
      const value = await this.io.review(action, clone(payload), signal);
      if (signal.aborted) return;
      if (
        value.action !== action ||
        value.revision !== payload.revision ||
        (status.scope_id && value.scope_id !== status.scope_id)
      )
        throw new Error('Wrong review');
      this.set({
        review: { value: clone(value), payload: clone(payload) },
        result: null,
      });
    });
  };
  start = async (action: WikiAction, articleId?: string) => {
    await this.review(action, articleId);
    const current = this.state.review;
    if (!current || current.value.action !== action) return;
    const needsConflictConfirmation =
      action === 'wiki.import' &&
      this.state.page?.items.some(
        (item) =>
          item.article_id === articleId &&
          ['conflict', 'legacy_review'].includes(item.status),
      );
    if (!needsConflictConfirmation) await this.apply();
  };
  cancelReview = () => {
    if (!this.state.busy && !this.state.pending) this.set({ review: null });
  };
  apply = async () => {
    const captured = this.state.review;
    if (this.disposed || this.state.busy || this.state.pending || !captured)
      return;
    const pending = {
      action: captured.value.action,
      payload: clone(captured.payload),
      review: clone(captured.value),
      commandId: crypto.randomUUID(),
    };
    this.set({ pending, busy: true, error: null, review: null, result: null });
    try {
      this.accept(
        await this.io.execute(
          pending.action,
          clone(pending.payload),
          clone(pending.review),
          pending.commandId,
        ),
      );
    } catch {
      this.set({
        error:
          "Row-Bot couldn't confirm that change. Check again before another change.",
      });
    } finally {
      this.set({ busy: false });
    }
    await this.reloadAfterCompletion();
  };
  // A completed command changes the saved revision; read it again so the next
  // action is reviewed against current state instead of failing as stale.
  private async reloadAfterCompletion() {
    if (this.state.result?.status === 'completed' && !this.state.pending)
      await this.load();
  }
  private accept(result: WikiResult) {
    const pending = this.state.pending;
    if (
      !pending ||
      result.command_id !== pending.commandId ||
      result.action !== pending.action
    )
      throw new Error('Wrong receipt');
    this.set({
      result: clone(result),
      pending: result.status === 'completed' ? null : pending,
      status:
        result.status === 'completed' &&
        pending.action === 'wiki.configure' &&
        this.state.status &&
        pending.payload.enabled !== undefined
          ? { ...this.state.status, enabled: pending.payload.enabled }
          : this.state.status,
      error:
        result.status === 'partial'
          ? 'Some effects may have completed. The original command will not be sent again.'
          : null,
    });
  }
  checkReceipt = async () => {
    const pending = this.state.pending;
    if (!pending) return;
    await this.read(async (signal) => {
      const value = await this.io.receipt(pending.commandId, signal);
      if (signal.aborted) return;
      if (value) this.accept(value);
      else
        this.set({
          error:
            'The original outcome is still unconfirmed. No action was repeated.',
        });
    });
    await this.reloadAfterCompletion();
  };
}

/** Why a sync left an edited article as it is, and what to do about it. */
const leftReasons: Record<LeftReason, string> = {
  connection:
    'a line in Connections was changed, added or removed. Row-Bot can’t save connections from the vault: undo that line, or write it below the list under a heading of its own.',
  title:
    'its title line no longer matches the name in “subject”. Change both to rename the memory.',
  details:
    'one of Row-Bot’s own properties was changed, and it can’t save that. Undo it, or add a property of your own.',
  unreadable:
    'Row-Bot couldn’t read it. Check the title line and the properties at the top: a lost quote or colon is enough.',
  both_changed:
    'the memory changed in Row-Bot too. Use Resolve versions to choose one.',
  changed_meanwhile: 'it changed while Row-Bot was reading it. Sync it again.',
  forgotten:
    'its memory was deleted, and a sync never brings one back. Delete the file if you don’t need it.',
  failed: 'something went wrong. Try again; the log has the details.',
};

const labels: Record<WikiAction, string> = {
  'wiki.configure': 'Save wiki configuration',
  'wiki.publish': 'Publish this entity',
  'wiki.rebuild': 'Rebuild vault files',
  'wiki.import': 'Accept vault version',
  'wiki.sync': 'Sync vault edits',
};
/**
 * How the saved vault folder stands when none was chosen in this window. Row-Bot writes there itself, so it asks
 * for nothing until the person changes something here.
 */
function savedFolderLine(
  status: WikiStatus,
  snapshot: WikiSettingsSnapshot,
  inBrowser: boolean,
): { words: string; tone: 'success' | 'warning' | 'neutral' } {
  if (snapshot.availability === 'unavailable')
    return { words: 'Wiki status is unavailable.', tone: 'neutral' };
  if (!status.enabled)
    return { words: 'Off. Row-Bot writes nothing here.', tone: 'neutral' };
  if (status.availability === 'available')
    return {
      words: waitingEdits(status, inBrowser),
      tone: status.conflicts ? 'warning' : 'success',
    };
  if (snapshot.path_state === 'missing')
    return {
      words:
        'Row-Bot can’t find this folder, so it writes nothing there. If it’s on a drive, connect it. If it moved, choose it ' +
        (inBrowser ? 'in the Row-Bot desktop app.' : 'with Change….'),
      tone: 'warning',
    };
  if (status.availability === 'scope_required')
    return {
      words: 'Row-Bot checks this folder on the computer it runs on.',
      tone: 'neutral',
    };
  return {
    words: 'Row-Bot couldn’t check this folder for edits.',
    tone: 'neutral',
  };
}
/** What waits for the person; how many articles there are is in the row above. */
function waitingEdits({ edited, conflicts }: WikiStatus, inBrowser: boolean) {
  const edits = edited ?? 0;
  const reviews = conflicts ?? 0;
  if (!edits && !reviews) return 'No edits waiting.';
  const waiting = [
    edits && plural(edits, 'edit'),
    reviews && plural(reviews, 'needs review', 'need review'),
  ].filter(Boolean);
  return `${waiting.join(', ')}. To go through ${edits + reviews === 1 ? 'it' : 'them'}, ${inBrowser ? 'use the Row-Bot desktop app' : 'choose this folder again with Change…'}.`;
}
const savedCounts = (status: WikiStatus) =>
  `${plural(status.articles ?? 0, 'saved article')}; ${plural(status.edited ?? 0, 'edit')}; ${plural(status.conflicts ?? 0, 'needs review', 'need review')}.`;

function Versions({ article }: { article: WikiArticleReview }) {
  return (
    <div className="stack">
      <h3>{article.title}</h3>
      {article.database_text !== null && (
        <Field label="Database version">
          <textarea
            className="input"
            aria-label={`Database version: ${article.title}`}
            readOnly
            rows={8}
            value={article.database_text}
          />
        </Field>
      )}
      <Field label="Vault version">
        <textarea
          className="input"
          aria-label={`Vault version: ${article.title}`}
          readOnly
          rows={8}
          value={article.vault_text}
        />
      </Field>
    </div>
  );
}
export default function WikiSettings({
  session,
  snapshot,
  compact = false,
}: {
  session: WikiSettingsSession;
  snapshot?: WikiSettingsSnapshot;
  compact?: boolean;
}) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  // The vault is a folder on the computer, chosen there with Browse (C3).
  const phone = usePhone();
  useEffect(() => {
    if (!session.getSnapshot().status && !session.getSnapshot().busy)
      void session.load();
    void session.lookWhere();
  }, [session]);
  // Read again after a sync: it may have put notes back.
  useEffect(() => {
    const reader = new AbortController();
    void session.loadCopies(reader.signal);
    return () => reader.abort();
  }, [session, snapshot?.vault_path, state.result]);
  const locked = state.busy || Boolean(state.pending);
  const keptNotes = state.copies?.notes && (
    <WikiKeptNotesNotice
      notes={state.copies.notes}
      onDelete={session.deleteNotes}
    />
  );
  // No folder chosen in this window: the saved one's own line.
  const saved =
    compact &&
    state.status &&
    state.status.scope_id === null &&
    snapshot?.vault_path
      ? savedFolderLine(state.status, snapshot, state.inBrowser)
      : null;
  const syncWords = state.busy
    ? 'Working…'
    : state.pending
      ? 'Original command awaiting confirmation'
      : state.result
        ? `${state.result.status === 'completed' ? 'Finished' : 'Partial outcome'}: ${state.result.count} completed, ${state.result.conflicts} need review.`
        : saved
          ? saved.words
          : state.status?.availability === 'available' &&
              state.status.articles === null
            ? 'Folder chosen. Use it as the wiki vault when ready.'
            : state.status?.availability === 'available'
              ? savedCounts(state.status)
              : state.status?.availability === 'scope_required'
                ? session.canChooseVault()
                  ? compact && phone
                    ? 'Choose the folder in Row-Bot on your computer.'
                    : compact
                      ? 'Choose a folder with Choose….'
                      : 'Choose the vault folder with Browse first.'
                  : 'Checking the vault needs the Row-Bot desktop app, where you choose its folder.'
                : 'Wiki status is unavailable.';
  // Memory's card shows it as the folder row's status line, with its dot.
  const syncTone =
    state.busy || state.pending
      ? 'info'
      : state.result
        ? state.result.status === 'completed' && !state.result.conflicts
          ? 'success'
          : 'warning'
        : saved
          ? saved.tone
          : state.status?.availability === 'available'
            ? state.status.conflicts
              ? 'warning'
              : 'success'
            : state.status?.availability === 'scope_required'
              ? 'warning'
              : 'neutral';
  const syncLine = (
    <StatusLine tone={syncTone} pulse={state.busy}>
      <span role="status">{syncWords}</span>
    </StatusLine>
  );
  const statusLines = (
    <>
      {state.openStatus && <p role="status">{state.openStatus}</p>}
      {state.folderAsked && (
        <p role="status">
          {phone
            ? 'To change this, use Row-Bot on your computer: it asks you to choose the folder first.'
            : state.inBrowser
              ? 'To change this, use the Row-Bot desktop app: it asks you to choose the folder first.'
              : 'To change this, choose the folder with Change… first. That way Row-Bot writes only where you say.'}
        </p>
      )}
      {state.error && <p role="alert">{state.error}</p>}
      {!compact && <p role="status">Sync status: {syncWords}</p>}
      {!state.busy && Boolean(state.result?.left?.length) && (
        <div role="group" aria-label="Articles left as they are">
          <p>Left exactly as you wrote them, and not synced:</p>
          <ul>
            {state.result?.left?.map((article, index) => (
              <li key={index}>
                <strong>{article.title}</strong>: {leftReasons[article.reason]}
              </li>
            ))}
          </ul>
        </div>
      )}
      {state.checkedAt && !state.busy && (
        <p className="settings-help" aria-live="polite">
          Checked at{' '}
          <time dateTime={state.checkedAt}>
            {new Date(state.checkedAt).toLocaleTimeString()}
          </time>
          .
        </p>
      )}
      {state.pending && (
        <Button
          disabled={state.busy}
          onClick={() => void session.checkReceipt()}
        >
          Check again
        </Button>
      )}
    </>
  );
  const vaultWork = (
    <>
      {state.status?.scope_id && state.status.enabled && (
        <>
          <Field label="Saved entity ID">
            <Input
              aria-label="Saved entity ID"
              value={state.entityId}
              maxLength={128}
              disabled={locked}
              onChange={(event) => session.entityId(event.target.value)}
            />
          </Field>
          <div className="actions">
            <Button
              disabled={locked || !state.entityId.trim()}
              onClick={() => void session.start('wiki.publish')}
            >
              Publish entity
            </Button>
            <Button
              disabled={locked || state.selected.length === 0}
              onClick={() => void session.start('wiki.sync')}
            >
              Sync {state.selected.length} selected edits
            </Button>
          </div>
          <p>
            Rebuild preserves user-authored and externally edited files.
            Conflicting versions require individual review.
          </p>
        </>
      )}
      {state.page && (
        <div className="stack" role="group" aria-label="Saved wiki articles">
          {state.page.items.length === 0 && <p>No saved wiki articles.</p>}
          {state.trimmed && (
            <p>
              Showing the latest 200 loaded articles. Reload returns to the
              beginning.
            </p>
          )}
          {state.page.items.map((article) => (
            <div className="panel-section stack" key={article.article_id}>
              <strong>{article.title}</strong>
              <span>{article.status.replaceAll('_', ' ')}</span>
              <div className="actions">
                {article.status === 'edited' && (
                  <label>
                    <input
                      type="checkbox"
                      aria-label={`Select edit: ${article.title}`}
                      disabled={
                        locked ||
                        (!state.selected.includes(article.article_id) &&
                          state.selected.length >= 50)
                      }
                      checked={state.selected.includes(article.article_id)}
                      onChange={(event) =>
                        session.select(article.article_id, event.target.checked)
                      }
                    />{' '}
                    Select edit
                  </label>
                )}
                <Button
                  disabled={state.busy || article.status === 'missing'}
                  onClick={() => void session.open(article.article_id)}
                >
                  Open {article.title}
                </Button>
                {['edited', 'conflict', 'legacy_review'].includes(
                  article.status,
                ) && (
                  <Button
                    disabled={locked}
                    onClick={() =>
                      void session.start('wiki.import', article.article_id)
                    }
                  >
                    {article.status === 'edited'
                      ? 'Import edit'
                      : 'Resolve versions'}
                    : {article.title}
                  </Button>
                )}
              </div>
            </div>
          ))}
          {state.page.next_cursor && (
            <Button disabled={locked} onClick={() => void session.more()}>
              Load more articles
            </Button>
          )}
        </div>
      )}
      {state.article && (
        <div className="panel-section stack">
          <Versions article={state.article} />
          <Button disabled={state.busy} onClick={session.closeArticle}>
            Close article
          </Button>
        </div>
      )}
      {state.review?.value.action === 'wiki.import' && (
        <div
          className="panel-section stack"
          role="region"
          aria-label="Confirm vault version"
        >
          <h3>{labels[state.review.value.action]}</h3>
          <p>
            Only this vault and the shown versions will be changed. Retained
            recovery copies and unrelated files remain available.
          </p>
          {state.review.value.articles.map((article) => (
            <Versions key={article.article_id} article={article} />
          ))}
          <div className="actions">
            <Button disabled={locked} onClick={session.cancelReview}>
              Keep saved version
            </Button>
            <Button
              variant="primary"
              disabled={locked}
              onClick={() => void session.apply()}
            >
              {labels[state.review.value.action]}
            </Button>
          </div>
        </div>
      )}
    </>
  );
  if (compact) {
    // Settings › Memory & documents: one card, a switch, then the folder with Change…,
    // Open and a menu for Check sync and Rebuild (audit, Memory).
    const folder = state.authorizedFolder || snapshot?.vault_path || '';
    // Why Rebuild can't be chosen now, in its own row (U83).
    const cantRebuild = !state.enabled
      ? 'Turn on Keep a Markdown copy first.'
      : snapshot?.path_state === 'missing' && !state.authorizedFolder
        ? 'Row-Bot can’t find the vault folder.'
        : state.inBrowser || phone
          ? 'Rebuild in the Row-Bot desktop app, on the computer it runs on.'
          : state.status?.availability !== 'available'
            ? 'Choose the vault folder with Change… first.'
            : null;
    const vaultMenu = (
      <Menu
        label="More vault actions"
        iconOnly
        variant="ghost"
        className="icon-action icon-action-sm"
        disabled={state.busy}
        actions={[
          // Opening the folder needs this computer's file manager.
          ...(phone
            ? []
            : [
                {
                  label: 'Open vault folder',
                  description: 'Shows it in your file manager.',
                  onSelect: () => void session.openFolder(),
                  disabled: locked || !session.canOpenFolder(),
                },
              ]),
          {
            label: 'Check vault sync',
            description: 'Reads the vault; changes nothing.',
            onSelect: () => void session.check(),
            disabled: locked,
          },
          {
            label: 'Rebuild vault files',
            description:
              cantRebuild ?? 'Writes Row-Bot’s files again; keeps your edits.',
            onSelect: () => void session.start('wiki.rebuild'),
            disabled: locked || cantRebuild !== null,
          },
        ]}
      >
        <MoreHorizontal size={16} aria-hidden />
      </Menu>
    );
    return (
      <SettingsGroup
        title="Markdown copy (Obsidian)"
        note="Your wiki vault: a folder of linked Markdown files that Row-Bot keeps up to date with your memories."
        anchor="wiki-vault"
        surface={false}
        className="settings-knowledge-wiki-panel"
      >
        {snapshot?.tidy && <WikiTidyNotice tidy={snapshot.tidy} />}
        {state.copies?.older && (
          <WikiOlderCopiesNotice copies={state.copies.older} />
        )}
        {keptNotes}
        <div className="settings-group-surface">
          {snapshot && state.status && (
            <SettingsItem
              label="Keep a Markdown copy"
              help={`${plural(snapshot.articles, 'article')} · ${plural(snapshot.conversations, 'conversation')}`}
              layout="inline"
              bind={false}
              control={
                <Toggle
                  label="Keep a Markdown copy"
                  checked={state.enabled}
                  disabled={locked}
                  onChange={(event) =>
                    void session.enabled(event.target.checked)
                  }
                />
              }
            />
          )}
          {phone ? (
            <SettingsItem
              icon={<Laptop size={16} aria-hidden />}
              tone="neutral"
              label="Vault folder"
              help={`The vault is a folder on your computer${snapshot?.vault_path ? ` (${folderName(snapshot.vault_path)})` : ''}.`}
              status={syncLine}
              layout="inline"
              bind={false}
              control={vaultMenu}
            />
          ) : (
            // As Workspace folder shows its folder: the name only, never the path.
            <SettingsItem
              label="Vault folder"
              help={
                state.authorizedFolder
                  ? 'Chosen just now. Use it as the wiki vault when ready.'
                  : state.inBrowser
                    ? 'Where Row-Bot writes the articles. You choose it in the Row-Bot desktop app.'
                    : 'Where Row-Bot writes the articles.'
              }
              status={syncLine}
              layout="inline"
              bind={false}
              control={
                <span className="settings-wiki-folder-actions">
                  <span className="settings-folder-chip">
                    <Folder size={14} aria-hidden />
                    <span>
                      {folder ? folderName(folder) : 'No folder chosen'}
                    </span>
                  </span>
                  {session.canChooseVault() && !state.inBrowser && (
                    <Button
                      disabled={locked}
                      onClick={() => void session.chooseVault()}
                    >
                      {folder ? 'Change…' : 'Choose…'}
                    </Button>
                  )}
                  {state.authorizedFolder && (
                    <Button
                      variant="primary"
                      disabled={
                        locked || state.status?.availability !== 'available'
                      }
                      onClick={() => void session.start('wiki.configure')}
                    >
                      Use selected vault
                    </Button>
                  )}
                  {vaultMenu}
                </span>
              }
            />
          )}
        </div>
        {statusLines}
        {vaultWork}
      </SettingsGroup>
    );
  }
  // The Knowledge page's own view of the vault.
  return (
    <section className="stack capability-page" aria-label="Wiki vault">
      <header className="capability-header">
        <div>
          <p className="eyebrow">Knowledge publishing</p>
          <h2>Wiki vault</h2>
          <p>
            Publishes your memories as linked Markdown files. Checking sync and
            opening articles only read: they change nothing and use no model.
          </p>
        </div>
      </header>
      {snapshot?.tidy && <WikiTidyNotice tidy={snapshot.tidy} />}
      {state.copies?.older && (
        <WikiOlderCopiesNotice copies={state.copies.older} />
      )}
      {keptNotes}
      {snapshot && <WikiSnapshotSummary snapshot={snapshot} />}
      <div className="actions settings-wiki-actions">
        <Button disabled={locked} onClick={() => void session.check()}>
          Check vault sync
        </Button>
        {session.canChooseVault() && (
          <Button disabled={locked} onClick={() => void session.chooseVault()}>
            Browse
          </Button>
        )}
        <Button
          disabled={
            locked ||
            state.status?.availability !== 'available' ||
            !state.enabled
          }
          onClick={() => void session.start('wiki.rebuild')}
        >
          Rebuild vault files
        </Button>
        {!phone && (
          <Button
            disabled={locked || !session.canOpenFolder()}
            onClick={() => void session.openFolder()}
          >
            Open vault folder
          </Button>
        )}
        <AppLink className="button secondary" to="/?tab=knowledge">
          Browse or create knowledge
        </AppLink>
      </div>
      {statusLines}
      {state.status && (
        <>
          <label>
            <Toggle
              label="Keep a Markdown copy"
              checked={state.enabled}
              disabled={locked}
              onChange={(event) => void session.enabled(event.target.checked)}
            />{' '}
            Keep a Markdown copy
          </label>
          <Button
            disabled={locked || state.status.availability !== 'available'}
            onClick={() => void session.start('wiki.configure')}
          >
            Use selected vault
          </Button>
        </>
      )}
      {vaultWork}
    </section>
  );
}

/** A folder's own name, the last part of its path; Settings never shows the whole path. */
function folderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

const TIDY_SEEN_KEY = 'row-bot.wiki-tidy-seen';

/** The vault's one-time tidy back to readable names, shown until dismissed. */
function WikiTidyNotice({ tidy }: { tidy: WikiTidySummary }) {
  const [seen, setSeen] = useState(() => {
    try {
      return localStorage.getItem(TIDY_SEEN_KEY) === tidy.date;
    } catch {
      return false;
    }
  });
  if (seen) return null;
  const dismiss = () => {
    try {
      localStorage.setItem(TIDY_SEEN_KEY, tidy.date);
    } catch {
      // Private windows may refuse storage; it then stays hidden for this page.
    }
    setSeen(true);
  };
  const review = tidy.review ?? [];
  return (
    <div className="settings-wiki-tidy">
      <Disclosure
        summary={
          <>
            Tidied {plural(tidy.tidied, 'article')} ·{' '}
            <span className="settings-wiki-tidy-toggle">Show moved files</span>
          </>
        }
      >
        <p>
          {tidy.moved.toLocaleString()} old copies moved to{' '}
          <code>{tidy.folder}</code> in the vault. Nothing was deleted.
        </p>
        {review.length > 0 && (
          <>
            <p>Kept as they were, for your review:</p>
            <ul>
              {review.map((path) => (
                <li key={path}>
                  <code>{path}</code>
                </li>
              ))}
            </ul>
          </>
        )}
      </Disclosure>
      <IconButton label="Dismiss" size="sm" onClick={dismiss}>
        <X size={14} aria-hidden />
      </IconButton>
    </div>
  );
}

/** Notes a sync before 5.6 left in a copy alone: where they are, so they can be put back. */
function WikiOlderCopiesNotice({ copies }: { copies: WikiOlderCopies }) {
  return (
    <div className="settings-wiki-tidy">
      <Disclosure
        summary={
          <>
            {copies.count.toLocaleString()} older{' '}
            {copies.count === 1 ? 'copy has' : 'copies have'} notes of yours
            that the article lost ·{' '}
            <span className="settings-wiki-tidy-toggle">Show where</span>
          </>
        }
      >
        <p>
          Before 5.6, a sync could drop text you wrote around a memory. These
          copies still have it, in <code>{copies.folder}</code> in the vault.
          Open one in a text editor and copy your notes back into the article.
          Row-Bot keeps these copies until your notes are back in it.
        </p>
        <ul>
          {copies.items.map((copy) => (
            <li key={copy.file}>
              <code>{copy.article}</code>: <code>{copy.file}</code>
            </li>
          ))}
        </ul>
        {copies.count > copies.items.length && (
          <p>The newest {copies.items.length} are listed.</p>
        )}
      </Disclosure>
    </div>
  );
}

/** Notes kept from articles whose memory was deleted: where each file is, and a way to delete it. */
function WikiKeptNotesNotice({
  notes,
  onDelete,
}: {
  notes: WikiKeptNotes;
  onDelete: (id: string) => Promise<string>;
}) {
  const overlay = useOptionalOverlay();
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');
  const { count, items } = notes;
  const confirm = (note: WikiKeptNote, opener: HTMLElement) =>
    overlay?.open({
      kind: 'alert',
      title: note.whole
        ? `Delete this copy of “${note.name}”?`
        : `Delete your notes from “${note.name}”?`,
      description: note.whole
        ? 'This deletes the file from your vault for good, with your notes in it. It can’t be undone.'
        : 'This deletes the file from your vault for good. It can’t be undone.',
      confirmLabel: note.whole ? 'Delete copy' : 'Delete notes',
      returnFocusTo: opener,
      onConfirm: () => {
        setBusy(note.id);
        setProblem('');
        void onDelete(note.id).then((message) => {
          setBusy('');
          setProblem(message);
        });
      },
    });
  return (
    <div className="settings-wiki-tidy">
      <Disclosure
        summary={
          <>
            {count === 1
              ? 'Notes of yours are kept from 1 deleted memory'
              : `${count.toLocaleString()} files keep notes of yours from deleted memories`}{' '}
            · <span className="settings-wiki-tidy-toggle">Show them</span>
          </>
        }
      >
        <p>
          You wrote these in the articles of memories that were deleted later.
          They stay in your vault until you delete them.
        </p>
        <ul aria-label="Kept notes" className="settings-wiki-notes">
          {items.map((note) => (
            <li key={note.id}>
              <span>
                <strong>{note.name}</strong>:{' '}
                <code>
                  {note.folder}/{note.file}
                </code>
                {note.whole &&
                  '. Row-Bot couldn’t tell your notes from the memory’s text, so this copy has both.'}
              </span>
              <Button
                variant="ghost"
                disabled={Boolean(busy)}
                aria-label={`Delete the notes from ${note.name}`}
                onClick={(event) => confirm(note, event.currentTarget)}
              >
                Delete
              </Button>
            </li>
          ))}
        </ul>
        {count > items.length && (
          <p>{items.length.toLocaleString()} are listed.</p>
        )}
        {problem && <p role="alert">{problem}</p>}
      </Disclosure>
    </div>
  );
}

function WikiSnapshotSummary({ snapshot }: { snapshot: WikiSettingsSnapshot }) {
  const pathLabels: Record<WikiSettingsSnapshot['path_state'], string> = {
    available: 'Available',
    missing: 'Folder not found',
    not_local: 'Not a local folder',
    unavailable: 'Unavailable',
  };
  const enabled = snapshot.enabled && snapshot.availability === 'available';

  return (
    <section
      className="settings-snapshot-section stack"
      aria-label="Saved wiki configuration"
    >
      <div className="settings-owner-heading">
        <div>
          <h3>Saved vault</h3>
          <p>Configured local vault and saved export counts.</p>
        </div>
        <span className={enabled ? 'status-chip success' : 'status-chip'}>
          {snapshot.availability === 'unavailable'
            ? 'Unavailable'
            : snapshot.enabled
              ? 'Enabled'
              : 'Disabled'}
        </span>
      </div>
      <dl className="settings-facts">
        <div className="settings-fact">
          <dt>Vault path</dt>
          <dd>{snapshot.vault_path || 'Not configured'}</dd>
        </div>
        <div className="settings-fact">
          <dt>Path state</dt>
          <dd>{pathLabels[snapshot.path_state]}</dd>
        </div>
        <div className="settings-fact">
          <dt>Articles</dt>
          <dd>{snapshot.articles.toLocaleString()}</dd>
        </div>
        <div className="settings-fact">
          <dt>Conversations</dt>
          <dd>{snapshot.conversations.toLocaleString()}</dd>
        </div>
      </dl>
    </section>
  );
}
