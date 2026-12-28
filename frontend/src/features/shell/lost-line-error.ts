import { useEffect, useEffectEvent } from 'react';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import { networkFailure } from '../../api/network-failure';

const DISCONNECTED = clientError(networkFailure()).message;
/** Long enough to read it, also when the line was gone only for a moment. */
const READ_MS = 4_000;

/** "Disconnected" beside something pressed goes once Row-Bot can be reached again (U59). */
export function useClearsOnceBack(
  controller: Pick<ClientController, 'getSnapshot'>,
  message: string | undefined,
  clear: () => void,
): void {
  const back = useEffectEvent(() => {
    if (controller.getSnapshot().status === 'ready') clear();
  });
  useEffect(() => {
    if (message !== DISCONNECTED) return;
    const timer = setInterval(() => back(), READ_MS);
    return () => clearInterval(timer);
  }, [message]);
}
