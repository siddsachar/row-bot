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

/** Whether something can be sent now; a page that is reconnecting would only lose the answer. */
export const lineUp = ({
  handshake,
  status,
}: Pick<ClientState, 'handshake'> & Partial<Pick<ClientState, 'status'>>) =>
  handshake !== null && status !== 'reconnecting' && status !== 'disconnected';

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
 * Follows who is behind the page. The line going down changes nothing.
 * `signedOut` runs once the sign-in this page had is over: as Row-Bot refuses
 * it, or at the latest when the page is back under another sign-in. On the
 * next connection `again` runs for the same person, `other` for anyone else.
 */
export function followPerson(
  read: () => Connection,
  {
    again,
    other,
    signedOut,
  }: { again: () => void; other: () => void; signedOut?: () => void },
): () => void {
  let connection = connectionOf(read());
  let person = personBehind(read());
  let signIn = lastKnown(read())?.client_session_id;
  return () => {
    const state = read();
    const over = signIn;
    signIn = lastKnown(state)?.client_session_id;
    if (over && over !== signIn) signedOut?.();
    const now = connectionOf(state);
    if (now === connection) return;
    connection = now;
    if (!now) return;
    const before = person;
    person = personBehind(state);
    if (!before || before === person) again();
    else other();
  };
}

/**
 * Said for a change whose answer was lost with the sign-in it was made under:
 * Row-Bot tells what became of it only to that sign-in, so it is never sent
 * again by itself.
 */
export const MAY_BE_SAVED =
  'This may already be saved: you signed in again before Row-Bot could confirm it. Look at what is here before you do it again.';

const watching = new Set<() => void>();
/** Runs when this page's sign-in is over, for a form that holds a typed secret itself. */
export function onSignedOut(forget: () => void): () => void {
  watching.add(forget);
  return () => {
    watching.delete(forget);
  };
}
/** The app root's part of `onSignedOut`: returns what stops it. */
export function watchSignIn(controller: {
  getSnapshot: () => Connection;
  subscribe: (listener: () => void) => () => void;
}): () => void {
  return controller.subscribe(
    followPerson(controller.getSnapshot, {
      again: () => {},
      other: () => {},
      signedOut: () => [...watching].forEach((forget) => forget()),
    }),
  );
}
