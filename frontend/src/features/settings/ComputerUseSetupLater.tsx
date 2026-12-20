import { Suspense } from 'react';
import { Skeleton } from '../../ui/primitives';
import { loadedPage } from '../shell/loaded-page';

const Card = loadedPage<{ onDone?: () => void; conversationId?: string }>(
  () =>
    import('./ComputerUseSetupCard').then((part) => ({
      default: part.ComputerUseSetupCard,
    })),
  'Computer use setup couldn’t load.',
);

/** The setup card, whose code (Settings' own) comes after the first screen. */
export function ComputerUseSetupCard(props: {
  onDone?: () => void;
  conversationId?: string;
}) {
  return (
    <Suspense fallback={<Skeleton label="Loading computer use" />}>
      <Card {...props} />
    </Suspense>
  );
}
