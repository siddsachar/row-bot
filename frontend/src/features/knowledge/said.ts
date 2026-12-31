import { useCallback, useEffect, useRef, useState } from 'react';

type Said = { text: string; undo?: string };

/**
 * What the last press did to a memory, said under it. It goes once the memory
 * changes in another way: "Taken out again" isn't about a later edit. One with
 * an Undo stays, as the Undo still works. `revision` is undefined while the
 * memory is read; `ours` says its next change is the press's own.
 */
export function useSaid<T extends Said>(revision: string | number | undefined) {
  const [said, setSaid] = useState<T | null>(null);
  const known = useRef(revision);
  const own = useRef(false);
  useEffect(() => {
    if (revision === undefined || revision === known.current) return;
    known.current = revision;
    if (own.current) own.current = false;
    else setSaid((current) => (current?.undo ? current : null));
  }, [revision]);
  const ours = useCallback(() => {
    own.current = true;
  }, []);
  return { said, setSaid, ours };
}
