import { useEffect, useLayoutEffect, useRef } from 'react';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type { CommandReceipt } from '../../api/types';
import { commandReceipts } from './command-receipts';

/**
 * Commands this page sent and has no answer to, by their id. One the line
 * lost on its way is sent again under the same id and with the same content:
 * Row-Bot runs an id once and answers the second one as it did the first, so
 * nothing is ever made or sent twice (U37). Only in memory: after a reload
 * nobody is waiting for them any more.
 */
const sent = new Map<
  string,
  { at: number; again: () => Promise<CommandReceipt> }
>();
// Its answer came, or the person gave it up.
commandReceipts.onClear((_key, commandId) => sent.delete(commandId));

/**
 * How long after its press something still goes by itself. Later (a laptop
 * that slept) the person has long taken it for not sent.
 */
export const GOES_BY_ITSELF_MS = 10 * 60_000;
export const stillGoes = (pressedAt: number): boolean =>
  Date.now() - pressedAt <= GOES_BY_ITSELF_MS;

/** It never reached Row-Bot, and its press is too long ago to send it now. */
export class NeverSentError extends Error {
  constructor() {
    super(
      'The connection was lost before this reached Row-Bot, so nothing was sent. Send it again if you still want to.',
    );
  }
}

/** Sends a command that can be sent again; what it answers, or fails with. */
export async function sendKept(
  commandId: string,
  send: () => Promise<CommandReceipt>,
  /** Whether it may still go by the time it goes again: the person can have changed what it said. */
  still: () => boolean = () => true,
): Promise<CommandReceipt> {
  sent.set(commandId, {
    at: Date.now(),
    again: () => (still() ? send() : Promise.reject({ code: 'not_found' })),
  });
  return answered(commandId, send());
}
async function answered(commandId: string, answer: Promise<CommandReceipt>) {
  const receipt = await answer;
  sent.delete(commandId);
  return receipt;
}

/** Whether this page can send it again. */
export const isKept = (commandId: string): boolean => sent.has(commandId);

/**
 * What became of a command: Row-Bot's record of it, else it goes again while
 * its press is recent (`NeverSentError` once it isn't). Refused with
 * `not_found` when it can't.
 */
export async function settleKept(
  controller: Pick<ClientController, 'receipt'>,
  commandId: string,
): Promise<CommandReceipt> {
  try {
    return await controller.receipt(commandId);
  } catch (cause) {
    const kept = sent.get(commandId);
    if (clientError(cause).code !== 'not_found' || !kept) throw cause;
    if (!stillGoes(kept.at)) throw new NeverSentError();
    return answered(commandId, kept.again());
  }
}

/** A line that comes back can drop again: a few tries, then the person's own press. */
const TRIES_MS = [1_000, 4_000, 15_000];

/** While something waits (`key`), does it once Row-Bot can be reached again (`ready`). */
export function useOnceBack(
  ready: boolean,
  key: string,
  act: () => void,
): void {
  const latest = useRef(act);
  useLayoutEffect(() => {
    latest.current = act;
  });
  useEffect(() => {
    if (!key || !ready) return;
    let tried = 0;
    let timer: ReturnType<typeof setTimeout>;
    const next = () => {
      if (tried < TRIES_MS.length)
        timer = setTimeout(() => {
          latest.current();
          next();
        }, TRIES_MS[tried++]);
    };
    next();
    return () => clearTimeout(timer);
  }, [key, ready]);
}
