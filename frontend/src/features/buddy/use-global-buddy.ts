import { useEffect, useState } from 'react';
import type { ClientController } from '../../api/controller';
import type { BuddyPack, BuddySnapshot } from '../shell/BuddyControls';

/** The global Buddy and its pack, for the desktop windows (the pet, the stage's pill). */
export function useGlobalBuddy(controller: ClientController) {
  const [snapshot, setSnapshot] = useState<BuddySnapshot | null>(null);
  const [pack, setPack] = useState<BuddyPack | null>(null);
  useEffect(() => {
    const request = new AbortController();
    let timer = 0;
    const load = async () => {
      try {
        const next = await controller.globalBuddy(request.signal);
        const selected = await controller.globalBuddyPack(
          next.preferences.pack_id,
          request.signal,
        );
        if (request.signal.aborted) return;
        setSnapshot(next);
        setPack(selected);
        timer = window.setTimeout(load, 30000);
      } catch {
        if (!request.signal.aborted) timer = window.setTimeout(load, 15000);
      }
    };
    // Buddy reads wait for the authenticated handshake, like the shell's.
    const start = () => {
      if (!controller.getSnapshot().handshake) return false;
      void load();
      return true;
    };
    let unsubscribe = () => {};
    if (!start())
      unsubscribe = controller.subscribe(() => {
        if (start()) unsubscribe();
      });
    return () => {
      unsubscribe();
      request.abort();
      window.clearTimeout(timer);
    };
  }, [controller]);
  return { snapshot, pack };
}
