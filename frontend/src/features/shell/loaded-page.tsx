import {
  Component,
  lazy,
  useState,
  type ComponentType,
  type ReactNode,
} from 'react';
import { rowBotAnswers } from '../../api/stale-build';
import { Button, ErrorState } from '../../ui/primitives';

class PageLoadError extends Error {}

/** How long a page that is being left may still stand here before the next one comes. */
const LEAVING_MS = 2_000;

const parts: (() => Promise<unknown>)[] = [];

/**
 * Loads, one after another, the code of every screen not opened yet, so that
 * each opens at once. Started when the first screen is up. One that can't load
 * now is asked for again when it's opened.
 */
export async function loadTheRest(): Promise<void> {
  for (const part of parts) await part().catch(() => undefined);
}

/** Only a page that couldn't load is said here; a page's own fault goes on up. */
class PageBoundary extends Component<
  {
    title: string;
    children: ReactNode;
    onRetry: () => void;
    onLeave: () => void;
  },
  { error: unknown }
> {
  state = { error: null as unknown };
  static getDerivedStateFromError(error: unknown) {
    return { error };
  }
  componentWillUnmount() {
    this.props.onLeave();
  }
  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (!(error instanceof PageLoadError)) throw error;
    return (
      <ErrorState
        title={this.props.title}
        action={<Button onClick={this.props.onRetry}>Try again</Button>}
      >
        Check your connection, then try again.
      </ErrorState>
    );
  }
}

/**
 * A page whose code loads when it's opened. When that fails (this device is
 * offline), the error stands in the page's place and the sidebar stays.
 *
 * Safari cuts off what still loads as soon as the page is left, and shows the
 * page until the next one comes. An iPhone doesn't say that it's being left. So
 * while Row-Bot answers, a failed page waits a moment before it says so.
 *
 * A browser may remember a failed module and fail it again without asking, so
 * a second try that fails while Row-Bot answers opens the page afresh.
 */
export function loadedPage<Props extends object = object>(
  load: () => Promise<{ default: ComponentType<Props> }>,
  title = 'This page couldn’t load.',
  reload: () => void = () => window.location.reload(),
): ComponentType<Props> & {
  load: () => Promise<unknown>;
  here: () => boolean;
} {
  let failed = false;
  let Loaded: ComponentType<Props> | null = null;
  const loadNow = async () => {
    const page = await load();
    Loaded = page.default;
    return page;
  };
  parts.push(loadNow);
  const part = (again: boolean) => {
    failed = false;
    return lazy(async () => {
      try {
        return await loadNow();
      } catch (cause) {
        const answers = await rowBotAnswers();
        if (answers)
          await new Promise((resolve) => setTimeout(resolve, LEAVING_MS));
        if (again && answers) reload();
        failed = true;
        throw new PageLoadError('page_load_failed', { cause });
      }
    });
  };
  let Page = part(false);
  function LoadedPage(props: Props) {
    const [attempt, setAttempt] = useState(0);
    // Already here when it opens: shown at once, with nothing to wait for.
    const [Here] = useState(() => Loaded);
    if (Here) return <Here {...props} />;
    return (
      <PageBoundary
        key={attempt}
        title={title}
        onRetry={() => {
          Page = part(true);
          setAttempt(attempt + 1);
        }}
        onLeave={() => {
          // Opened again later, it asks again rather than show the old error.
          if (failed) Page = part(true);
        }}
      >
        <Page {...props} />
      </PageBoundary>
    );
  }
  return Object.assign(LoadedPage, {
    load: loadNow,
    here: () => Loaded !== null,
  });
}
