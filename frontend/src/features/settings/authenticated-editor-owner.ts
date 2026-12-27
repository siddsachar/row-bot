import { followPerson, lastKnown } from '../../api/behind-page';
import type { ClientController } from '../../api/controller';

/**
 * Retain one private editor across routes. A new connection starts it afresh,
 * unless it holds something unsaved: that goes only when another person or
 * another Row-Bot is behind the page.
 */
export function createAuthenticatedEditorOwner<
  T extends { dispose(): void; hasRetained(): boolean },
>(
  controller: Pick<ClientController, 'getSnapshot' | 'subscribe'>,
  create: () => T,
) {
  let current = create(),
    disposed = false;
  const replace = () => {
    current.dispose();
    current = create();
  };
  const follow = followPerson(controller.getSnapshot, {
    again: () => {
      if (!current.hasRetained()) replace();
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
      return !disposed && current.hasRetained();
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      unsubscribe();
      current.dispose();
    },
  };
}
