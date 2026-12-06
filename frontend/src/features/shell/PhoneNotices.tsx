import * as Popover from '@radix-ui/react-popover';
import { Eye, FlaskConical } from 'lucide-react';
import { useClientSelector } from '../../runtime';
import { IconButton } from '../../ui/primitives';
import { SANDBOX_DETAIL, SANDBOX_TITLE } from './SandboxNotice';
import { VIEW_ONLY_DETAIL, VIEW_ONLY_TITLE } from './ViewOnlyNotice';

type Notice = {
  key: string;
  icon: typeof Eye;
  tone: 'warning' | 'info';
  title: string;
  detail: string;
};

/** One status icon the size of Search; a tap shows what it means, as a phone has no hover. */
function NoticeButton({ notices }: { notices: Notice[] }) {
  const [first] = notices;
  const Icon = first.icon;
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <IconButton
          size="sm"
          label={notices.map((notice) => notice.title).join(' · ')}
          className="phone-notice"
          data-tone={first.tone}
        >
          <Icon size={18} aria-hidden />
        </IconButton>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="popover phone-notice-popover"
          aria-label={notices.map((notice) => notice.title).join(' · ')}
          align="end"
          sideOffset={6}
          collisionPadding={12}
        >
          {notices.map(({ key, icon: NoticeIcon, tone, title, detail }) => (
            <p key={key} className="phone-notice-line" data-tone={tone}>
              <NoticeIcon size={16} aria-hidden />
              <span>
                <strong>{title}</strong> {detail}
              </span>
            </p>
          ))}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/**
 * A phone has no sidebar (5.4.1 R7): a sandbox or a view-only tab says so in
 * its header, an icon for each. `combined`, for a chat's narrow header, is one
 * icon whose tap shows both.
 */
export default function PhoneNotices({
  combined = false,
}: {
  combined?: boolean;
}) {
  const sandbox = useClientSelector(
    (state) => state.handshake?.sandbox === true,
  );
  const viewOnly = useClientSelector(
    (state) => state.handshake?.may_act === false,
  );
  const notices: Notice[] = [
    ...(sandbox
      ? [
          {
            key: 'sandbox',
            icon: FlaskConical,
            tone: 'warning' as const,
            title: SANDBOX_TITLE,
            detail: SANDBOX_DETAIL,
          },
        ]
      : []),
    ...(viewOnly
      ? [
          {
            key: 'view-only',
            icon: Eye,
            tone: 'info' as const,
            title: VIEW_ONLY_TITLE,
            detail: VIEW_ONLY_DETAIL,
          },
        ]
      : []),
  ];
  if (notices.length === 0) return null;
  return (
    <span className="phone-header-notices">
      {combined ? (
        <NoticeButton notices={notices} />
      ) : (
        notices.map((notice) => (
          <NoticeButton key={notice.key} notices={[notice]} />
        ))
      )}
    </span>
  );
}
