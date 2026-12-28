import { useEffect, useSyncExternalStore } from 'react';
import type { ProjectView } from '../../api/types';
import type { ClientController } from '../../api/controller';
import { useLiveUpdate } from '../../live';
import { useRuntime } from '../../runtime';

export type ProjectsSnapshot = {
  /** Open projects, most recently used first. */
  projects: ProjectView[];
  archived: ProjectView[];
  loaded: boolean;
  failed: boolean;
};

/** Whether this device's last read had projects, so a page keeps their place while it reads. */
const HAD_KEY = 'row-bot.had-projects.v1';

/** Null when no read here has said yet. */
export function hadProjects(): boolean | null {
  try {
    const had = localStorage.getItem(HAD_KEY);
    return had === null ? null : had === 'yes';
  } catch {
    return null;
  }
}

function rememberProjects(any: boolean) {
  try {
    localStorage.setItem(HAD_KEY, any ? 'yes' : 'no');
  } catch {
    /* The next page waits for its read. */
  }
}

const EMPTY: ProjectsSnapshot = {
  projects: [],
  archived: [],
  loaded: false,
  failed: false,
};

/**
 * One list of projects for the whole window: the sidebar, a project's page,
 * Move to project and a chat's header read the same one, so they never
 * disagree. It reads again on the `projects` live update and after a change.
 */
class ProjectsStore {
  private snapshot = EMPTY;
  private listeners = new Set<() => void>();
  private reading: Promise<void> | null = null;
  private again = false;
  private moves: Promise<unknown> = Promise.resolve();

  constructor(private readonly controller: ClientController) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  get = () => this.snapshot;

  /** Moves go one after another: the last one made is where a chat ends up. */
  inTurn = <T>(move: () => Promise<T>): Promise<T> => {
    const run = this.moves.then(move);
    this.moves = run.catch(() => undefined);
    return run;
  };

  refresh = (): Promise<void> => {
    if (this.reading) {
      this.again = true;
      return this.reading;
    }
    this.reading = Promise.resolve()
      .then(() => this.controller.projects(true))
      .then(
        (page) => {
          const items = page?.items ?? [];
          rememberProjects(items.length > 0);
          this.set({
            projects: items.filter((project) => !project.archived),
            archived: items.filter((project) => project.archived),
            loaded: true,
            failed: false,
          });
        },
        () => this.set({ ...this.snapshot, loaded: true, failed: true }),
      )
      .finally(() => {
        this.reading = null;
        if (this.again) {
          this.again = false;
          void this.refresh();
        }
      });
    return this.reading;
  };

  private set(next: ProjectsSnapshot) {
    this.snapshot = next;
    this.listeners.forEach((listener) => listener());
  }
}

const stores = new WeakMap<ClientController, ProjectsStore>();

export function projectsStore(controller: ClientController): ProjectsStore {
  let store = stores.get(controller);
  if (!store) {
    store = new ProjectsStore(controller);
    stores.set(controller, store);
  }
  return store;
}

/**
 * The window's projects, read once and kept current. `load` false waits:
 * what only decorates the first screen (the sidebar, a chat's header) reads
 * once that screen has settled.
 */
export function useProjects(load = true): ProjectsSnapshot & {
  refresh: () => Promise<void>;
  byId: (id: string | null | undefined) => ProjectView | undefined;
} {
  const { controller } = useRuntime();
  const store = projectsStore(controller);
  const snapshot = useSyncExternalStore(store.subscribe, store.get);
  useEffect(() => {
    if (load && !snapshot.loaded) void store.refresh();
  }, [store, load, snapshot.loaded]);
  useLiveUpdate(['projects'], store.refresh);
  return {
    ...snapshot,
    refresh: store.refresh,
    byId: (id) =>
      id
        ? (snapshot.projects.find((project) => project.id === id) ??
          snapshot.archived.find((project) => project.id === id))
        : undefined,
  };
}
