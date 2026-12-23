import { useEffect, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import type {
  SubscriptionAccountsSnapshot,
  SubscriptionActionReview,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { Button, StatusDot } from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { StatusLine } from './anatomy';

/**
 * ChatGPT's two ways in (C1): the Codex sign-in first (every plan, chat and
 * pictures), then OpenAI's official "Sign in with ChatGPT" programme (chat;
 * Go, Plus, Pro, Business). Only the official way carries OpenAI's branding,
 * its plan notice and its usage line.
 */
export type ChatGptRoute = 'codex' | 'chatgpt_siwc';
export const CHATGPT_ROUTES: readonly ChatGptRoute[] = [
  'codex',
  'chatgpt_siwc',
];
export function isChatGptRoute(providerId: string): providerId is ChatGptRoute {
  return (CHATGPT_ROUTES as readonly string[]).includes(providerId);
}
export const CHATGPT_ROUTE_TITLES: Record<ChatGptRoute, string> = {
  codex: 'ChatGPT (Codex)',
  chatgpt_siwc: 'ChatGPT (official)',
};
export const CHATGPT_ROUTE_LINES: Record<ChatGptRoute, string> = {
  codex: 'Works on every plan, including Free · chat and pictures',
  chatgpt_siwc: "OpenAI's official programme · chat · Go, Plus, Pro, Business",
};
/** OpenAI's own words for the official sign-in's button. */
export const CONTINUE_WITH_CHATGPT = 'Continue with ChatGPT';
/** What the official sign-in sends OpenAI besides the sign-in itself. */
export const HOST_ID_LINE =
  "Signing in sends OpenAI a random ID for this Row-Bot install, as their programme requires. It isn't your email and isn't Row-Bot telemetry.";
export const CHATGPT_USAGE_URL = 'https://chatgpt.com/settings/usage';

type Account = SubscriptionAccountsSnapshot['accounts'][number];
export type OfficialNotice = NonNullable<Account['notice']>;

/** What the plan notice and the official row read and send: the controller's own methods. */
export type ChatGptAccountsIO = {
  subscriptionAccounts: (
    signal?: AbortSignal,
  ) => Promise<SubscriptionAccountsSnapshot>;
  reviewSubscriptionAction: (
    body: unknown,
    signal?: AbortSignal,
  ) => Promise<SubscriptionActionReview>;
  applySubscriptionAction: (
    intent: unknown,
    review: SubscriptionActionReview,
    commandId: string,
  ) => Promise<{ command_id: string; accounts: SubscriptionAccountsSnapshot }>;
};

export function officialNotice(
  accounts: SubscriptionAccountsSnapshot | null | undefined,
): Account['notice'] {
  return (
    accounts?.accounts.find((item) => item.provider_id === 'chatgpt_siwc')
      ?.notice ?? null
  );
}

/** The accounts, read once while `on`; nothing is read otherwise. */
export function useChatGptAccounts(
  io: ChatGptAccountsIO | undefined,
  on: boolean,
) {
  const [accounts, setAccounts] = useState<SubscriptionAccountsSnapshot | null>(
    null,
  );
  useEffect(() => {
    if (!on || typeof io?.subscriptionAccounts !== 'function') return;
    const abort = new AbortController();
    io.subscriptionAccounts(abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setAccounts(value);
      },
      // Only notices hang on this: without them the sign-in still works.
      () => undefined,
    );
    return () => abort.abort();
  }, [io, on]);
  return [accounts, setAccounts] as const;
}

export function ManageUsageLink() {
  return (
    <a
      className="settings-link chatgpt-manage-usage"
      href={CHATGPT_USAGE_URL}
      target="_blank"
      rel="noopener noreferrer"
    >
      Manage usage <ExternalLink size={12} aria-hidden />
    </a>
  );
}

/** The official row's one line about what needs the person (never the plan notice). */
export function OfficialRouteNotice({ notice }: { notice: Account['notice'] }) {
  if (notice === 'usage_limited')
    return (
      <StatusLine tone="warning" action={<ManageUsageLink />}>
        Usage limit reached
      </StatusLine>
    );
  if (notice === 'not_eligible')
    return (
      <StatusLine tone="warning">
        OpenAI says this account can't use its plan in other apps. The ChatGPT
        (Codex) sign-in above works on every plan.
      </StatusLine>
    );
  if (notice === 'plan_usage_off')
    return (
      <StatusLine tone="warning">
        Sign in again and allow ChatGPT plan use
      </StatusLine>
    );
  if (notice === 'sign_out_unconfirmed')
    return (
      <StatusLine tone="info">
        Signed out here. OpenAI didn't confirm the sign-out; you can also
        disconnect Row-Bot in ChatGPT Settings
      </StatusLine>
    );
  return null;
}

/**
 * The official sign-in's one-time notice (OpenAI's programme asks for it):
 * Got it tells Row-Bot it was read, and it never shows again.
 */
export function ChatGptPlanNotice({
  accounts,
  io,
  onAccounts,
}: {
  accounts: SubscriptionAccountsSnapshot | null;
  io: ChatGptAccountsIO | undefined;
  onAccounts: (accounts: SubscriptionAccountsSnapshot) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // Closed without Got it: hidden here, and shown again next time.
  const [closed, setClosed] = useState(false);
  if (!io || closed || officialNotice(accounts) !== 'plan_notice') return null;
  async function acknowledge() {
    if (!io || !accounts || busy) return;
    const intent = {
      provider_id: 'chatgpt_siwc',
      provider_revision: accounts.revision,
      operation: 'acknowledge',
    };
    setBusy(true);
    setError('');
    try {
      const review = await io.reviewSubscriptionAction(intent);
      const commandId = crypto.randomUUID();
      const result = await io.applySubscriptionAction(
        intent,
        review,
        commandId,
      );
      if (result.command_id !== commandId)
        throw { code: 'operation_uncertain' };
      onAccounts(result.accounts);
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <ModalTask
      open
      title="You're using your ChatGPT plan"
      description="Eligible chats in Row-Bot now use your ChatGPT plan's usage. You can see and manage it in ChatGPT settings."
      className="chatgpt-plan-notice"
      onOpenChange={(open) => {
        if (!open) setClosed(true);
      }}
    >
      <div className="stack">
        {error && <p role="alert">{error}</p>}
        <div className="actions chatgpt-plan-notice-actions">
          <ManageUsageLink />
          <Button
            variant="primary"
            data-initial-focus
            disabled={busy}
            onClick={() => void acknowledge()}
          >
            Got it
          </Button>
        </div>
      </div>
    </ModalTask>
  );
}

/**
 * The composer's quiet line while the chat runs on the official sign-in
 * (OpenAI's programme asks for it), with the plan notice if it is still
 * unread (a first run's sign-in goes straight to a chat).
 */
export function ChatGptPlanLine({ io }: { io?: ChatGptAccountsIO }) {
  const [accounts, setAccounts] = useChatGptAccounts(io, true);
  return (
    <>
      <p className="chatgpt-plan-line">
        <span>Using ChatGPT plan</span>
        <span aria-hidden>·</span>
        <ManageUsageLink />
      </p>
      <ChatGptPlanNotice accounts={accounts} io={io} onAccounts={setAccounts} />
    </>
  );
}

/**
 * The two ways in, as a choice (a first run): the Codex sign-in first. The
 * chosen one's sign-in shows below it.
 */
export function ChatGptRoutePicker({
  value,
  onChange,
  connected,
}: {
  value: ChatGptRoute;
  onChange: (route: ChatGptRoute) => void;
  connected: ReadonlySet<string>;
}) {
  return (
    <ul
      className="first-run-other-list chatgpt-route-picker"
      aria-label="Ways to sign in to ChatGPT"
    >
      {CHATGPT_ROUTES.map((route) => (
        <li key={route}>
          <button
            type="button"
            className="first-run-other-choice"
            aria-pressed={value === route}
            onClick={() => onChange(route)}
          >
            <span>
              <strong>{CHATGPT_ROUTE_TITLES[route]}</strong>
              <small>{CHATGPT_ROUTE_LINES[route]}</small>
            </span>
            {connected.has(route) && (
              <StatusDot tone="success" label="Connected" showLabel />
            )}
          </button>
        </li>
      ))}
    </ul>
  );
}
