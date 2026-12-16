import { useSyncExternalStore } from 'react';
import type { ClientController } from '../../api/controller';
import { useOptionalController } from './useLocalModelRuntime';

/** Docker's name, inside a container, for the computer that runs Docker. */
export const DOCKER_HOST = 'host.docker.internal';
/** That computer in a sentence: where the person's model servers run. */
export const DOCKER_COMPUTER = 'the computer that runs Docker';

const unsubscribe = () => {};
const nothing = () => unsubscribe;

/**
 * Whether Row-Bot runs in its own Docker container (the handshake's
 * "docker"). It can't download and run a model there, and the person's model
 * servers run on the computer around it, which Row-Bot asks instead.
 */
export function useInDocker(given?: ClientController): boolean {
  const fromRuntime = useOptionalController();
  const controller = given ?? fromRuntime;
  return useSyncExternalStore(controller?.subscribe ?? nothing, () =>
    Boolean(
      // A page's test controller may stand in without the client state.
      controller
        ?.getSnapshot?.()
        ?.handshake?.application_capabilities?.includes('docker'),
    ),
  );
}
