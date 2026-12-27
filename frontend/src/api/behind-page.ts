import type { ClientState } from './types';

type Connection = Pick<ClientState, 'handshake'> &
  Partial<Pick<ClientState, 'lastHandshake'>>;

/**
 * The connection this page last had. It stays while the line is down, so
 * nothing the person wrote depends on the line; it is gone once Row-Bot
 * refuses this page, and nothing private shows until it signs in again.
 */
export const lastKnown = (state: Connection): ClientState['handshake'] =>
  state.handshake ?? state.lastHandshake ?? null;

/** Whose text this page holds: every sign-in to one Row-Bot is the same person's, a window that may only look is nobody's. */
export function personBehind(state: Connection): string {
  const known = lastKnown(state);
  return known
    ? JSON.stringify([
        known.instance_id,
        known.authentication_kind,
        known.may_act !== false,
      ])
    : '';
}

/** Whether someone other than `person` is behind the page now; while Row-Bot refuses it, nobody is. */
export function someoneElse(state: Connection, person: string): boolean {
  const now = personBehind(state);
  return now !== '' && now !== person;
}

/** This very connection; '' while there is none. */
export function connectionOf({ handshake }: Connection): string {
  return handshake
    ? JSON.stringify([
        handshake.instance_id,
        handshake.server_epoch,
        handshake.client_session_id,
      ])
    : '';
}

/**
 * Follows who is behind the page. The line going down changes nothing. On the
 * next connection `again` runs for the same person, `other` for anyone else.
 * The function returned looks; its answer is whether something changed.
 */
export function followPerson(
  read: () => Connection,
  { again, other }: { again: () => void; other: () => void },
): () => boolean {
  let connection = connectionOf(read());
  let person = personBehind(read());
  return () => {
    const state = read();
    const now = connectionOf(state);
    if (now === connection) return false;
    connection = now;
    if (!now) return false;
    const before = person;
    person = personBehind(state);
    if (!before || before === person) again();
    else other();
    return true;
  };
}
