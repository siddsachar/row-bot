/**
 * New chats on their way whose message isn't in them yet, noted in this
 * browser. A page that closes just then leaves an empty "New conversation"
 * nobody asked for (U38): the next new chat opens that one instead of making
 * another. Only the command's id is kept, never a message.
 */
type LeftChat = {
  commandId: string;
  project: string;
  at: number;
  closed: boolean;
};

const PREFIX = 'row-bot:left-chats:v1:';
const MOST = 8;
/** A page that said nothing for this long is gone: a phone ends one without a word. */
const GONE_MS = 60_000;

const isLeft = (value: unknown): value is LeftChat => {
  const note = value as LeftChat | null;
  return (
    typeof note?.commandId === 'string' &&
    typeof note.project === 'string' &&
    typeof note.at === 'number' &&
    typeof note.closed === 'boolean'
  );
};

/** Without storage nothing is noted, and a new chat is made as ever. */
function read(instance: string): LeftChat[] {
  try {
    const kept: unknown = JSON.parse(
      localStorage.getItem(PREFIX + instance) ?? '[]',
    );
    return Array.isArray(kept) ? kept.filter(isLeft) : [];
  } catch {
    return [];
  }
}
function keep(instance: string, notes: LeftChat[]): void {
  try {
    if (notes.length)
      localStorage.setItem(
        PREFIX + instance,
        JSON.stringify(notes.slice(-MOST)),
      );
    else localStorage.removeItem(PREFIX + instance);
  } catch {
    // Nothing is noted.
  }
}

export const leftChats = {
  /** This page makes it, or takes it over from one that is gone. */
  hold(instance: string, commandId: string, project: string): void {
    keep(instance, [
      ...read(instance).filter((note) => note.commandId !== commandId),
      { commandId, project, at: Date.now(), closed: false },
    ]);
  },
  /** It has its message, or there is no chat. */
  forget(instance: string, commandId: string): void {
    keep(
      instance,
      read(instance).filter((note) => note.commandId !== commandId),
    );
  },
  /** The page that holds it closes, or is shown again after all. */
  closing(instance: string, commandId: string, closed: boolean): void {
    keep(
      instance,
      read(instance).map((note) =>
        note.commandId === commandId ? { ...note, closed } : note,
      ),
    );
  },
  /** The ones no open page is making, newest first. */
  of(instance: string, project: string): string[] {
    return read(instance)
      .filter(
        (note) =>
          note.project === project &&
          (note.closed || Date.now() - note.at > GONE_MS),
      )
      .map((note) => note.commandId)
      .reverse();
  },
};
