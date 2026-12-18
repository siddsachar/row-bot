import {
  Component,
  lazy,
  useState,
  type ComponentType,
  type ReactNode,
} from 'react';
import { Button, ErrorState } from '../../ui/primitives';

class PageLoadError extends Error {}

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

async function answers() {
  try {
    return (await fetch('/app-v2/', { cache: 'no-store' })).ok;
  } catch {
    return false;
  }
}

/**
 * A page whose code loads when it's opened. When that fails (this device is
 * offline), the error stands in the page's place and the sidebar stays.
 *
 * A browser may remember a failed module and fail it again without asking, so
 * a second try that fails while Row-Bot answers opens the page afresh.
 */
export function loadedPage<Props extends object = object>(
  load: () => Promise<{ default: ComponentType<Props> }>,
  title = 'This page couldn’t load.',
  reload: () => void = () => window.location.reload(),
): ComponentType<Props> {
  let failed = false;
  const part = (again: boolean) => {
    failed = false;
    return lazy(async () => {
      try {
        return await load();
      } catch (cause) {
        if (again && (await answers())) reload();
        failed = true;
        throw new PageLoadError('page_load_failed', { cause });
      }
    });
  };
  let Page = part(false);
  return function LoadedPage(props: Props) {
    const [attempt, setAttempt] = useState(0);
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
  };
}
