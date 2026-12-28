import { followPerson, lastKnown } from '../../api/behind-page';
import type { ClientController } from '../../api/controller';

/**
 * Retain one private editor across routes. A new connection starts it afresh,
 * unless it holds something unsaved: that goes only when another person or
 * another Row-Bot is behind the page.
 *
 * Once the sign-in is over, an editor with a `signedOut` keeps what was typed,
 * drops its secrets and lets go of a change it can't ask about any more. One
 * without it holds nothing typed, so it goes and the saved state is read again.
 */
export function createAuthenticatedEditorOwner<
  T extends { dispose(): void; hasRetained(): boolean; signedOut?(): void },
>(
  controller: Pick<ClientController, 'getSnapshot' | 'subscribe'>,
  create: () => T,
) {
  let current: T | undefined = create(),
    kept = false,
    disposed = false;
  const replace = () => {
    current?.dispose();
    kept = false;
    current = create();
  };
  const follow = followPerson(controller.getSnapshot, {
    signedOut: () => {
      if (current?.signedOut && current.hasRetained()) {
        current.signedOut();
        kept = true;
      } else {
        current?.dispose();
        current = undefined;
      }
    },
    again: () => {
      if (!kept && !current?.hasRetained()) replace();
      kept = false;
    },
    other: replace,
  });
  const sync = () => {
    if (!disposed) follow();
  };
  const unsubscribe = controller.subscribe(sync);
  return {
    get() {
      sync();
      return !disposed && lastKnown(controller.getSnapshot())
        ? current
        : undefined;
    },
    hasRetained() {
      sync();
      return !disposed && !!current?.hasRetained();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      unsubscribe();
      current?.dispose();
    },
  };
}
