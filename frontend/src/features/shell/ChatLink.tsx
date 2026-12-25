import { MessageSquare } from 'lucide-react';
import { AppLink } from '../../ui/app-link';
import { Hint } from '../../ui/primitives';
import { useLinkedChat } from './chat-links';

/**
 * Another chat Row-Bot linked: a chip with that chat's name as it is now, which
 * opens it and does nothing else. A deleted chat says so. One that isn't here,
 * or that this chat may not see, is only the words it was written with.
 */
export function ChatLink({ id, label }: { id: string; label: string }) {
  const chat = useLinkedChat(id);
  if (chat?.state === 'deleted') return <>{label} (deleted)</>;
  if (chat?.state !== 'present') return <>{label}</>;
  return (
    <Hint label="Open this chat">
      <AppLink
        className="settings-link-chip"
        to={`/conversations/${encodeURIComponent(id)}`}
      >
        <MessageSquare size={12} aria-hidden />
        <span>{chat.name}</span>
      </AppLink>
    </Hint>
  );
}
