import type {
  ArtifactSetupOptions,
  CommandReceipt,
  ResourceChoice,
} from '../../api/types';
import { isCommandReceipt } from '../../api/types';
import { clientError } from '../../api/errors';

export type SetupDraft = {
  kind: 'artifact' | 'workspace';
  mode: 'create' | 'existing';
  artifactMode: NonNullable<ArtifactSetupOptions['mode']>;
  workspaceMode:
    'draft_folder' | 'existing_folder' | 'empty_folder' | 'clone_repository';
  selected: ResourceChoice | null;
  template: string;
  canvas: string;
  name: string;
  brief: string;
  generate: boolean;
  commandId: string | null;
  receipt: CommandReceipt | null;
  generationId: string | null;
  generationReceipt: CommandReceipt | null;
};
const initial = (): SetupDraft => ({
  kind: 'artifact',
  mode: 'create',
  artifactMode: 'deck',
  workspaceMode: 'draft_folder',
  selected: null,
  template: 'blank_deck',
  canvas: '16:9',
  name: '',
  brief: '',
  // A brief means "draft it now" unless the person switches it off.
  generate: true,
  commandId: null,
  receipt: null,
  generationId: null,
  generationReceipt: null,
});
const prefix = 'row-bot:setup:v1:';
const maximum = 120000;
const identifier = (value: unknown): value is string =>
  typeof value === 'string' && value.length > 0 && value.length <= 128;
function parse(raw: string | null): SetupDraft {
  if (!raw || raw.length > maximum) return initial();
  try {
    const value = JSON.parse(raw) as SetupDraft;
    // Existing Deck drafts/receipt identities keep their original meaning.
    if (value && value.artifactMode === undefined) value.artifactMode = 'deck';
    if (value && value.workspaceMode === undefined)
      value.workspaceMode = 'existing_folder';
    if (
      !value ||
      !['artifact', 'workspace'].includes(value.kind) ||
      !['create', 'existing'].includes(value.mode) ||
      ![
        'draft_folder',
        'existing_folder',
        'empty_folder',
        'clone_repository',
      ].includes(value.workspaceMode) ||
      !['deck', 'document', 'landing', 'app_mockup', 'storyboard'].includes(
        value.artifactMode,
      ) ||
      typeof value.name !== 'string' ||
      value.name.length > 120 ||
      typeof value.brief !== 'string' ||
      value.brief.length > 16000 ||
      typeof value.template !== 'string' ||
      value.template.length > 128 ||
      typeof value.canvas !== 'string' ||
      value.canvas.length > 32 ||
      typeof value.generate !== 'boolean' ||
      (value.commandId !== null && !identifier(value.commandId)) ||
      (value.generationId !== null && !identifier(value.generationId))
    )
      throw new Error();
    if (
      value.selected &&
      (!identifier(value.selected.resource_id) ||
        typeof value.selected.name !== 'string' ||
        value.selected.name.length > 256 ||
        typeof value.selected.revision !== 'string' ||
        value.selected.revision.length > 128 ||
        !['artifact', 'workspace'].includes(value.selected.kind))
    )
      throw new Error();
    // Receipts are display hints until an authenticated receipt read confirms them.
    // Discard corrupt display hints while preserving the reserved operation IDs.
    if (!isCommandReceipt(value.receipt)) value.receipt = null;
    if (!isCommandReceipt(value.generationReceipt))
      value.generationReceipt = null;
    return Object.fromEntries(
      Object.keys(initial()).map((key) => [
        key,
        value[key as keyof SetupDraft],
      ]),
    ) as SetupDraft;
  } catch {
    return initial();
  }
}

/** One bounded presentation owner. No tokens, grants or automatic mutation replay. */
export class SetupSessions {
  private entries = new Map<
    string,
    { value: SetupDraft; listeners: Set<() => void> }
  >();
  constructor(private readonly storage: () => Storage) {}
  scope(instance: string, conversation: string | null): string {
    return (
      prefix +
      encodeURIComponent(instance) +
      ':' +
      encodeURIComponent(conversation ?? 'global')
    );
  }
  private entry(key: string) {
    let entry = this.entries.get(key);
    if (!entry) {
      if (this.entries.size >= 16) {
        const unused = [...this.entries].find(
          ([, item]) => item.listeners.size === 0,
        );
        if (unused) this.entries.delete(unused[0]);
        else throw new Error('setup_capacity');
      }
      let raw: string | null = null;
      try {
        raw = this.storage().getItem(key);
      } catch {
        /* Mutation admission requires a durable write below. */
      }
      entry = { value: parse(raw), listeners: new Set() };
      this.entries.set(key, entry);
    }
    return entry;
  }
  read = (key: string): SetupDraft => this.entry(key).value;
  subscribe(key: string, listener: () => void): () => void {
    const entry = this.entry(key);
    entry.listeners.add(listener);
    return () => entry.listeners.delete(listener);
  }
  update(key: string, patch: Partial<SetupDraft>): SetupDraft {
    const entry = this.entry(key),
      value = { ...entry.value, ...patch };
    const raw = JSON.stringify(value);
    if (raw.length > maximum) throw new Error('setup_capacity');
    const storage = this.storage();
    if (storage.getItem(key) === null) {
      let count = 0;
      for (let index = 0; index < storage.length; index++)
        if (storage.key(index)?.startsWith(prefix)) count++;
      if (count >= 16) throw new Error('setup_capacity');
    }
    storage.setItem(key, raw); // Commit recovery identity before the caller dispatches.
    entry.value = value;
    entry.listeners.forEach((listener) => listener());
    return value;
  }
  reserve(key: string, command: string, generation = false): void {
    const current = this.read(key);
    if (generation ? current.generationId : current.commandId)
      throw new Error('setup_pending');
    this.update(
      key,
      generation ? { generationId: command } : { commandId: command },
    );
  }
  confirm(
    key: string,
    command: string,
    receipt: CommandReceipt,
    generation = false,
  ): void {
    const current = this.read(key);
    if (
      (generation ? current.generationId : current.commandId) !== command ||
      receipt.command_id !== command
    )
      return;
    const previous = generation ? current.generationReceipt : current.receipt;
    if (
      previous?.command_id === command &&
      previous.status !== 'admitting' &&
      receipt.status === 'admitting'
    )
      return;
    if (
      previous?.command_id === command &&
      ['completed', 'accepted', 'rejected'].includes(previous.status) &&
      !['completed', 'accepted', 'rejected'].includes(receipt.status)
    )
      return;
    this.update(key, generation ? { generationReceipt: receipt } : { receipt });
  }
  /** Row-Bot has no record of this one: nothing was made, and what was filled in can go again. */
  release(key: string, command: string, generation = false): void {
    const current = this.read(key);
    if ((generation ? current.generationId : current.commandId) !== command)
      return;
    this.update(
      key,
      generation
        ? { generationId: null, generationReceipt: null }
        : { commandId: null, receipt: null },
    );
  }
  reset(key: string): void {
    const current = this.read(key);
    if (
      (current.commandId &&
        current.receipt?.status !== 'completed' &&
        current.receipt?.status !== 'rejected') ||
      (current.generationId &&
        (!current.generationReceipt ||
          !['accepted', 'completed', 'rejected'].includes(
            current.generationReceipt.status,
          )))
    )
      throw new Error('setup_pending');
    this.storage().removeItem(key);
    const entry = this.entry(key);
    entry.value = initial();
    entry.listeners.forEach((listener) => listener());
  }
}
export const setupSessions = new SetupSessions(() => window.sessionStorage);

type AskedSetup = {
  commandId: string;
  submissionId: string;
  content: string;
  lost: boolean;
};
const asked = new Map<string, AskedSetup>();
/** On their way now: having no record of one of these says nothing yet. */
export const setupsOut = new Set<string>();

/** The ids for a setup. One lost on its way goes again under the same ones, so it can't be made twice. */
export function askSetup(
  scope: string,
  content: string,
  generation = false,
): AskedSetup {
  const place = `${scope} ${generation}`;
  const before = asked.get(place);
  const now =
    before?.lost && before.content === content
      ? { ...before, lost: false }
      : {
          commandId: crypto.randomUUID(),
          submissionId: crypto.randomUUID(),
          content,
          lost: false,
        };
  asked.set(place, now);
  return now;
}

/** Lets go of a setup Row-Bot never got; whether it did. */
export function letGo(
  scope: string,
  command: string,
  cause: unknown,
  generation = false,
): boolean {
  if (clientError(cause).code !== 'not_found' || setupsOut.has(command))
    return false;
  try {
    setupSessions.release(scope, command, generation);
  } catch {
    return false;
  }
  const mine = asked.get(`${scope} ${generation}`);
  if (mine?.commandId === command) mine.lost = true;
  return true;
}
