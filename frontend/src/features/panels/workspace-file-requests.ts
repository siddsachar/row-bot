/**
 * Something outside the inspector asks it to show one file (the details
 * card's project notes). The request waits until that folder's inspector is
 * open and has read its summary, then opens the file in the Files tab. It
 * stays until the file is there: an inspector that reads its folder again, or
 * is drawn anew, before then still opens it.
 */
export type WorkspaceFileRequest = { resourceId: string; path: string };

type Listener = (request: WorkspaceFileRequest) => void;

const pending = new Map<string, string>();
const listeners = new Set<Listener>();

export function requestWorkspaceFile(request: WorkspaceFileRequest) {
  pending.set(request.resourceId, request.path);
  for (const listener of listeners) listener(request);
}

/** The file asked for in this folder and not shown yet. */
export function requestedWorkspaceFile(resourceId: string): string | undefined {
  return pending.get(resourceId);
}

/** Nothing is asked for in this folder any more: it was answered or replaced. */
export function settleWorkspaceFile(resourceId: string) {
  pending.delete(resourceId);
}

export function onWorkspaceFileRequest(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
