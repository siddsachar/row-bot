import { useEffect, useState, useSyncExternalStore } from 'react';
import {
  ChevronDown,
  CircleCheck,
  CircleX,
  Hash,
  MessageCircle,
  MessageSquare,
  MessagesSquare,
  MoreHorizontal,
  Send,
  TriangleAlert,
  type LucideIcon,
} from 'lucide-react';
import {
  Button,
  Field,
  Input,
  Menu,
  Select,
  Toggle,
  type MenuAction,
} from '../../ui/primitives';
import { MAY_BE_SAVED } from '../../api/behind-page';
import { cutShort } from '../../api/errors';
import { ModalTask } from '../../ui/overlays';
import { QrCode } from '../../ui/QrCode';
import { AppLink } from '../../ui/app-link';
import { humanizeToken } from '../../ui/format';
import {
  SettingsGroup,
  SettingsItem,
  SettingsSummary,
  SummaryChip,
} from './anatomy';
import { KEY_NOT_REMOVED, RemoveKeyQuestion } from './RemoveKeyQuestion';
import { ConnectSheet, CopyValue, type ConnectStep } from './ConnectSheet';
import {
  CHANNEL_GUIDES,
  PAIRING_STEPS,
  START_NOTES,
  slackAppLink,
} from './connect-guides';

export type ChannelFieldStatus = {
  key: string;
  label: string;
  field_type: 'text' | 'password' | 'number' | 'slider' | 'toggle';
  storage: 'env' | 'config';
  help_text: string;
  configured: boolean | null;
  source: string;
  fingerprint: string;
  /** What the service said a saved secret reaches ("@row_bot in Acme"), when it was saved (S1). */
  checked_as?: string | null;
  checked_link?: string | null;
  /** What a checked secret offers this field to pick from (SMS1: the Twilio account's numbers). */
  choices?: string[] | null;
  externally_managed: boolean;
  writable: boolean;
  /** A switch's current value (toggle fields only). */
  value?: boolean | null;
};
export type PairedChannelIdentity = {
  identity_id: string;
  display_name: string;
  hint: string;
};
export type ChannelStatus = {
  schema_version: 1;
  channel_id: string;
  display_name: string;
  source: { kind: string; label: string };
  revision: string;
  configured: boolean | null;
  running: boolean | null;
  activity:
    'recent' | 'within_hour' | 'within_day' | 'older' | 'none' | 'unknown';
  activity_history: Array<{
    kind: 'last_inbound';
    recency: ChannelStatus['activity'];
  }>;
  fields: ChannelFieldStatus[];
  paired_identities: PairedChannelIdentity[];
  capabilities: string[];
  /** A channel linked by scanning a code (WhatsApp), while it runs. */
  link_state?: 'starting' | 'scan' | 'linked' | null;
  /** Where a service reaches a channel that needs a public address (SMS). */
  public_address?: string | null;
  reachability_problem?: string | null;
  /** A test message to the person's own account is possible. */
  can_test?: boolean;
  availability: {
    configuration: 'available' | 'limited';
    lifecycle: 'available' | 'configuration_required';
    pairing: 'available' | 'unsupported' | 'unavailable';
    monitor: 'available' | 'unavailable';
  };
};
export type ChannelPage = {
  schema_version: 1;
  total: number;
  items: ChannelStatus[];
  truncated: boolean;
};
export type ChannelOperation =
  'configure' | 'start' | 'stop' | 'pair' | 'revoke' | 'test' | 'reset';
export type ChannelLink = {
  state: 'starting' | 'scan' | 'linked' | null;
  code?: string | null;
};
export type ChannelCommandPayload = {
  channel_id: string;
  revision: string;
  operation: ChannelOperation;
  field_key: string | null;
  value: string | number | boolean | null;
  identity_id: string | null;
};
export type ChannelCommand = {
  command_id: string;
  type: 'channel.control';
  payload: ChannelCommandPayload;
};
export type ChannelReview = {
  channel_id: string;
  revision: string;
  operation: ChannelOperation;
  field_key: string | null;
  identity_id: string | null;
  action_digest: string;
  review_id: string;
};
export type ChannelReceipt = {
  command_id: string;
  status: string;
  operation?: ChannelOperation | null;
  code?: string | null;
  /** Why the service refused a secret being saved (S1). */
  detail?: string | null;
  pairing_code?: string | null;
  channel?: ChannelStatus | null;
};
type Attempt = { command: ChannelCommand; review: ChannelReview };
type State = {
  page: ChannelPage | null;
  query: string;
  drafts: Record<string, string>;
  reviewed: Attempt | null;
  pending: Attempt | null;
  busy: '' | 'read' | 'review' | 'execute';
  message: string;
  /** What the service said about a value just saved, under its field (S1). */
  notes: Record<string, FieldNote>;
  pairingCode: string;
  refresh: number;
  active: boolean;
};

export function createChannelSettingsSession() {
  let state: State = {
    page: null,
    query: '',
    drafts: {},
    notes: {},
    reviewed: null,
    pending: null,
    busy: '',
    message: '',
    pairingCode: '',
    refresh: 0,
    active: true,
  };
  const listeners = new Set<() => void>();
  const aborters = new Set<AbortController>();
  const update = (patch: Partial<State>) => {
    if (!state.active) return;
    state = { ...state, ...patch };
    listeners.forEach((listener) => listener());
  };
  return {
    getSnapshot: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    update,
    setDraft: (key: string, value: string) => {
      // Editing a value the service refused clears what it said.
      const notes = { ...state.notes };
      delete notes[key];
      update({
        drafts: { ...state.drafts, [key]: value },
        notes,
        reviewed: null,
      });
    },
    beginRead: () => {
      const abort = new AbortController();
      if (!state.active) abort.abort();
      else aborters.add(abort);
      return abort;
    },
    endRead: (abort: AbortController) => aborters.delete(abort),
    refresh: () => update({ refresh: state.refresh + 1 }),
    hasRetained: () =>
      Boolean(
        state.active &&
        (state.reviewed ||
          state.pending ||
          Object.values(state.drafts).some(Boolean)),
      ),
    signedOut: () => {
      aborters.forEach((abort) => abort.abort());
      aborters.clear();
      // Only a field known to hold no secret keeps what was typed.
      const open = new Set(
        state.page?.items.flatMap((channel) =>
          channel.fields
            .filter((field) => field.field_type !== 'password')
            .map((field) => `${channel.channel_id}:${field.key}`),
        ),
      );
      update({
        page: null,
        drafts: Object.fromEntries(
          Object.entries(state.drafts).filter(([key]) => open.has(key)),
        ),
        reviewed: null,
        pending: null,
        pairingCode: '',
        busy: '',
        message: state.pending ? MAY_BE_SAVED : '',
        refresh: state.refresh + 1,
      });
    },
    dispose: () => {
      aborters.forEach((abort) => abort.abort());
      aborters.clear();
      state = {
        page: null,
        query: '',
        drafts: {},
        notes: {},
        reviewed: null,
        pending: null,
        busy: '',
        message: 'Sign in again to manage channels.',
        pairingCode: '',
        refresh: 0,
        active: false,
      };
      listeners.forEach((listener) => listener());
    },
  };
}
export type ChannelSettingsSession = ReturnType<
  typeof createChannelSettingsSession
>;
export type ChannelSettingsProps = {
  session: ChannelSettingsSession;
  load: (query: string, signal: AbortSignal) => Promise<ChannelPage>;
  review: (
    payload: ChannelCommandPayload,
    signal: AbortSignal,
  ) => Promise<ChannelReview>;
  execute: (
    command: ChannelCommand,
    review: ChannelReview,
  ) => Promise<ChannelReceipt>;
  /** The link code of a channel linked by scanning, on any signed-in device. */
  loadLink?: (channelId: string, signal: AbortSignal) => Promise<ChannelLink>;
  /** One channel only, open, as its app's settings (Apps › Telegram › Settings). */
  only?: string;
  /**
   * Whether a voice can speak answers (Kokoro installed, or a cloud voice
   * with its key). False shows the voice-note reply off until one can.
   */
  voiceSpeaks?: boolean;
};

const activityLabels: Record<ChannelStatus['activity'], string> = {
  recent: 'Last message in: just now',
  within_hour: 'Last message in: within the last hour',
  within_day: 'Last message in: today',
  older: 'Last message in: earlier',
  none: 'No messages in since Row-Bot started',
  unknown: 'Row-Bot can’t tell when the last message came in',
};

const ownerChannelOrder = new Map(
  ['telegram', 'slack', 'sms', 'discord', 'whatsapp'].map((id, index) => [
    id,
    index,
  ]),
);

const ownerChannelIcons: Record<string, LucideIcon> = {
  telegram: Send,
  slack: Hash,
  sms: MessageSquare,
  discord: MessagesSquare,
  whatsapp: MessageCircle,
};

function ownerOrderedChannels(channels: ChannelStatus[]): ChannelStatus[] {
  return [...channels].sort((left, right) => {
    const leftIndex = ownerChannelOrder.get(left.channel_id);
    const rightIndex = ownerChannelOrder.get(right.channel_id);
    if (leftIndex != null || rightIndex != null)
      return (
        (leftIndex ?? Number.MAX_SAFE_INTEGER) -
        (rightIndex ?? Number.MAX_SAFE_INTEGER)
      );
    return 0;
  });
}

function validPage(value: ChannelPage): boolean {
  return (
    value.schema_version === 1 &&
    Number.isInteger(value.total) &&
    value.total >= 0 &&
    Array.isArray(value.items) &&
    value.items.length <= 50 &&
    value.items.every(
      (item) =>
        item.schema_version === 1 &&
        /^[a-z0-9][a-z0-9_.-]{0,127}$/.test(item.channel_id) &&
        /^[0-9a-f]{64}$/.test(item.revision) &&
        item.fields.length <= 64 &&
        item.paired_identities.length <= 100 &&
        item.activity_history.length <= 1,
    )
  );
}

function isPassiveCatalogChannel(channel: ChannelStatus): boolean {
  return (
    channel.availability.lifecycle === 'configuration_required' &&
    channel.availability.monitor === 'unavailable' &&
    channel.fields.every((field) => !field.writable)
  );
}

function configuredLabel(channel: ChannelStatus): string {
  if (channel.configured === true) return 'Configured';
  if (channel.configured === false) return 'Not configured';
  return 'Saved state unavailable';
}

/** "Saved via …" in words; an environment value says so (parity row 44). */
/** A field's or a save's status in the card's small text, with its icon (S1). */
type FieldNote = { text: string; tone: 'success' | 'warning' | 'danger' | '' };
const NOTE_ICONS: Record<FieldNote['tone'], LucideIcon | null> = {
  success: CircleCheck,
  warning: TriangleAlert,
  danger: CircleX,
  '': null,
};
function FieldStatus({ note }: { note: FieldNote }) {
  const Icon = NOTE_ICONS[note.tone];
  return (
    <p role="status" className="settings-field-status" data-tone={note.tone}>
      {Icon && <Icon size={14} aria-hidden />}
      <span>{note.text}</span>
    </p>
  );
}

function savedLine(field: ChannelFieldStatus): FieldNote | null {
  // An empty field already says nothing is saved.
  if (field.configured === false) return null;
  if (field.configured !== true)
    return { text: 'Saved state unavailable.', tone: 'warning' };
  if (field.source === 'environment')
    return {
      text: 'Supplied by the environment. Saving a value here overrides it.',
      tone: '',
    };
  if (field.source === 'legacy api_keys')
    return {
      text: 'Saved in the older key store; Row-Bot moves it to your keychain at start.',
      tone: '',
    };
  const where =
    !field.source || field.source === 'channel keyring'
      ? 'your keychain'
      : field.source;
  // What the service said it reaches when it was saved (S1).
  return {
    text: `Saved in ${where}${field.checked_as ? ` · it’s ${field.checked_as}` : ''}`,
    tone: 'success',
  };
}

/**
 * WhatsApp's live link code (B139): the QR the bridge shows, refreshed while
 * it waits for a scan. Any signed-in device shows it; scan it from another.
 */
function ChannelLinkCode({
  channel,
  loadLink,
}: {
  channel: ChannelStatus;
  loadLink?: ChannelSettingsProps['loadLink'];
}) {
  const [code, setCode] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const waiting =
    channel.link_state === 'starting' || channel.link_state === 'scan';
  useEffect(() => {
    if (!waiting || !loadLink) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      try {
        const link = await loadLink(channel.channel_id, abort.signal);
        if (abort.signal.aborted) return;
        setCode(link.state === 'scan' ? (link.code ?? null) : null);
        setUnavailable(false);
      } catch {
        if (!abort.signal.aborted) setUnavailable(true);
        return;
      }
      if (!abort.signal.aborted) timer = setTimeout(() => void read(), 2000);
    };
    void read();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [channel.channel_id, loadLink, waiting]);
  if (channel.link_state === 'linked')
    return <p role="status">Linked to your phone.</p>;
  if (!waiting) return null;
  if (!loadLink || unavailable)
    return (
      <p className="settings-help">
        Row-Bot couldn’t read the code. Reset the session to try again.
      </p>
    );
  return code ? (
    <div className="stack connect-link-code">
      <QrCode
        value={code}
        label={`${channel.display_name} link code`}
        size={200}
      />
      <small>
        On your phone: WhatsApp › Settings › Linked devices › Link a device,
        then scan this code. It refreshes by itself.
      </small>
    </div>
  ) : (
    <p role="status">Waiting for the code…</p>
  );
}

export default function ChannelSettings({
  session,
  load,
  review,
  execute,
  loadLink,
  only,
  voiceSpeaks,
}: ChannelSettingsProps) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  // Slack's app follows a thread without a mention only when the person ticks it (S1).
  const [removing, setRemoving] = useState<{
    channel: ChannelStatus;
    field: ChannelFieldStatus;
  } | null>(null);
  const [slackThreads, setSlackThreads] = useState(false);
  // Outward or unlinking actions ask first: a test message to the person's
  // own account, and WhatsApp's Reset session.
  const [confirm, setConfirm] = useState<{
    channel: ChannelStatus;
    operation: 'test' | 'reset';
  } | null>(null);

  useEffect(() => {
    if (!session.getSnapshot().active) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let remaining = 30;
    const read = async () => {
      const current = session.getSnapshot();
      if (
        disposed ||
        current.busy === 'read' ||
        document.visibilityState === 'hidden' ||
        remaining <= 0
      )
        return;
      remaining--;
      const abort = session.beginRead();
      session.update({ busy: 'read' });
      let observe = false;
      try {
        const page = await load(current.query, abort.signal);
        if (abort.signal.aborted || disposed) return;
        if (!validPage(page)) throw Error('invalid channel page');
        session.update({ page, busy: '' });
        observe = Boolean(
          session.getSnapshot().pending ||
          page.items.some((item) => item.running),
        );
      } catch {
        if (!abort.signal.aborted && !disposed)
          session.update({
            busy: '',
            message: 'Channel status is unavailable. Refresh to try again.',
          });
      } finally {
        session.endRead(abort);
        if (observe && !disposed && remaining > 0)
          timer = setTimeout(() => void read(), 5000);
      }
    };
    const visible = () => {
      clearTimeout(timer);
      if (document.visibilityState !== 'hidden') void read();
    };
    document.addEventListener('visibilitychange', visible);
    void read();
    return () => {
      disposed = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [load, session, state.refresh, state.active]);

  // An account with one number to choose (SMS1's Twilio numbers): it is picked for the person, and the list
  // still shows it to change (F7).
  useEffect(() => {
    for (const channel of state.page?.items ?? [])
      for (const field of channel.fields) {
        const key = `${channel.channel_id}:${field.key}`;
        if (
          field.choices?.length === 1 &&
          field.configured !== true &&
          state.drafts[key] === undefined
        )
          session.setDraft(key, field.choices[0]);
      }
  }, [state.page, state.drafts, session]);

  const requestReview = async (
    channel: ChannelStatus,
    operation: ChannelOperation,
    field: ChannelFieldStatus | null = null,
    identityId: string | null = null,
    switchTo: boolean | null = null,
  ): Promise<boolean> => {
    const current = session.getSnapshot();
    // A page read in flight doesn't stop an action (Connect's next step).
    if (
      !current.active ||
      (current.busy && current.busy !== 'read') ||
      current.pending
    )
      return false;
    let value: string | number | boolean | null = null;
    if (field?.field_type === 'toggle') {
      value = switchTo;
    } else if (field) {
      const raw = current.drafts[`${channel.channel_id}:${field.key}`] ?? '';
      if (raw.length > 16384) {
        session.update({ message: 'The channel value is too large.' });
        return false;
      }
      if (field.field_type === 'number' || field.field_type === 'slider') {
        const parsed = Number(raw);
        if (!raw || !Number.isFinite(parsed)) {
          session.update({ message: 'Enter a valid number.' });
          return false;
        }
        value = parsed;
      } else {
        value = raw || null;
      }
    }
    const payload: ChannelCommandPayload = {
      channel_id: channel.channel_id,
      revision: channel.revision,
      operation,
      field_key: field?.key ?? null,
      value,
      identity_id: identityId,
    };
    const command: ChannelCommand = {
      command_id: crypto.randomUUID(),
      type: 'channel.control',
      payload,
    };
    const abort = session.beginRead();
    session.update({
      busy: 'review',
      reviewed: null,
      message: '',
      pairingCode: '',
    });
    try {
      const reviewed = await review(payload, abort.signal);
      if (abort.signal.aborted) return false;
      if (
        reviewed.channel_id !== payload.channel_id ||
        reviewed.revision !== payload.revision ||
        reviewed.operation !== payload.operation ||
        reviewed.field_key !== payload.field_key ||
        reviewed.identity_id !== payload.identity_id
      )
        throw Error('review mismatch');
      const attempt = { command, review: reviewed };
      session.update({ reviewed: attempt, busy: '' });
      return await submit(attempt);
    } catch {
      if (!abort.signal.aborted)
        session.update({
          busy: '',
          message:
            'The channel action could not be validated. Refresh and try again.',
        });
      return false;
    } finally {
      session.endRead(abort);
    }
  };

  const drafted = (channel: ChannelStatus) =>
    channel.fields.filter(
      (field) =>
        field.field_type !== 'toggle' &&
        Boolean(state.drafts[`${channel.channel_id}:${field.key}`]),
    );

  /**
   * Saves each value typed in (only those of `keys`, when given), one reviewed
   * change at a time on the channel's latest revision: the channel as it is
   * then, or null at the first change that doesn't go through.
   */
  const saveDrafts = async (
    channel: ChannelStatus,
    keys?: string[],
  ): Promise<ChannelStatus | null> => {
    let current = channel;
    for (const field of drafted(channel)) {
      if (keys && !keys.includes(field.key)) continue;
      const saved = current.fields.find((item) => item.key === field.key);
      if (!saved || !(await requestReview(current, 'configure', saved)))
        return null;
      // The next change goes on the revision this one made.
      const abort = session.beginRead();
      try {
        const page = await load(session.getSnapshot().query, abort.signal);
        if (abort.signal.aborted || !validPage(page)) return null;
        session.update({ page });
        current =
          page.items.find((item) => item.channel_id === channel.channel_id) ??
          current;
      } catch {
        return null;
      } finally {
        session.endRead(abort);
      }
    }
    return current;
  };

  /**
   * Connect (audit #3): saves each value typed in, then starts the channel if
   * it isn't running. It stops at the first change that doesn't go through.
   */
  const connect = async (channel: ChannelStatus) => {
    const current = await saveDrafts(channel);
    if (!current) return;
    if (
      current.running !== true &&
      current.availability.lifecycle === 'available'
    )
      await requestReview(current, 'start');
  };

  const clearField = (channel: ChannelStatus, field: ChannelFieldStatus) => {
    session.setDraft(`${channel.channel_id}:${field.key}`, '');
    void requestReview(channel, 'configure', field);
  };

  const submit = async (attempt: Attempt | null): Promise<boolean> => {
    const current = session.getSnapshot();
    if (
      !attempt ||
      !current.active ||
      (current.busy && current.busy !== 'read')
    )
      return false;
    if (current.reviewed !== attempt && current.pending !== attempt)
      return false;
    session.update({
      reviewed: null,
      pending: attempt,
      busy: 'execute',
      message: '',
      pairingCode: '',
    });
    try {
      const receipt = await execute(attempt.command, attempt.review);
      if (!session.getSnapshot().active) return false;
      if (receipt.command_id !== attempt.command.command_id) throw Error();
      if (receipt.status === 'completed') {
        // A secret the service refused isn't saved: it stays in its field to fix (S1).
        const refused = receipt.code === 'channel_secret_rejected';
        const kept = receipt.code === 'channel_secret_not_removed';
        const fieldKey = attempt.command.payload.field_key;
        const draftKey = `${attempt.command.payload.channel_id}:${fieldKey}`;
        const drafts = { ...session.getSnapshot().drafts };
        const notes = { ...session.getSnapshot().notes };
        if (fieldKey && !refused) delete drafts[draftKey];
        if (fieldKey) delete notes[draftKey];
        if (fieldKey && refused)
          notes[draftKey] = {
            text: receipt.detail ?? 'That wasn’t accepted. Copy it again.',
            tone: 'danger',
          };
        // A start the service refused says why under Connect (S2).
        const startKey = `${attempt.command.payload.channel_id}:start`;
        delete notes[startKey];
        if (kept) notes[startKey] = { text: KEY_NOT_REMOVED, tone: 'danger' };
        if (receipt.code === 'channel_start_failed' && receipt.detail)
          notes[startKey] = { text: receipt.detail, tone: 'danger' };
        if (fieldKey && receipt.code === 'channel_secret_unchecked')
          notes[draftKey] = {
            text: 'Saved in your keychain · Row-Bot couldn’t reach the service to check it',
            tone: 'warning',
          };
        session.update({
          pending: null,
          busy: '',
          drafts,
          notes,
          pairingCode: receipt.pairing_code ?? '',
          message:
            refused || kept
              ? ''
              : receipt.code === 'channel_start_failed'
                ? receipt.detail
                  ? ''
                  : 'The adapter reported that it did not start. Review its configuration.'
                : receipt.code === 'channel_secret_unchecked'
                  ? ''
                  : attempt.command.payload.operation === 'test'
                    ? 'Test message sent. Check the channel on your phone.'
                    : 'Channel action completed.',
        });
        return !refused && !kept && receipt.code !== 'channel_start_failed';
      } else if (receipt.status === 'rejected') {
        session.update({
          pending: null,
          busy: '',
          message: 'The channel action was rejected. Refresh and try again.',
        });
      } else {
        session.update({
          busy: '',
          message:
            'The outcome is uncertain. Check the original action; it will not be repeated.',
        });
      }
      return false;
    } catch (cause) {
      const ended = cutShort(cause);
      if (session.getSnapshot().pending === attempt)
        session.update({
          busy: '',
          ...(ended ? { pending: null } : {}),
          message:
            ended ||
            'The outcome is uncertain. Check the original action before making another change.',
        });
      return false;
    } finally {
      session.refresh();
    }
  };

  const locked = !state.active || Boolean(state.busy) || Boolean(state.pending);

  /** An on/off setting (a voice-note reply, say): saved the moment it's switched. */
  const switchRow = (channel: ChannelStatus, field: ChannelFieldStatus) => {
    const id = `channel-${channel.channel_id}-${field.key}`;
    const silent = field.key === 'voice_replies' && voiceSpeaks === false;
    return (
      <SettingsItem
        key={field.key}
        label={field.label}
        layout="inline"
        bind={false}
        help={
          silent ? (
            <>
              No voice can speak yet, so answers stay text.{' '}
              <AppLink to="/settings/voice">Install a voice</AppLink>
            </>
          ) : (
            field.help_text || undefined
          )
        }
        control={
          <Toggle
            id={id}
            label={field.label}
            checked={!silent && field.value === true}
            disabled={silent || locked || !field.writable}
            onChange={(event) =>
              void requestReview(
                channel,
                'configure',
                field,
                null,
                event.currentTarget.checked,
              )
            }
          />
        }
      />
    );
  };

  /** One saved field: a write-only input; Connect saves it, ⋯ clears it. */
  const fieldEditor = (channel: ChannelStatus, field: ChannelFieldStatus) => {
    if (field.field_type === 'toggle') return switchRow(channel, field);
    const draftKey = `${channel.channel_id}:${field.key}`;
    // What the service just said about this value, else how it is saved.
    const note = state.notes[draftKey] ?? savedLine(field);
    // A refusal says what to do; the hint above it would say it twice.
    const refused = state.notes[draftKey]?.tone === 'danger';
    return (
      <div className="stack" key={field.key}>
        <Field
          label={field.label}
          // How to type a value says nothing when it's picked from a list.
          hint={
            (!refused && !field.choices?.length && field.help_text) || undefined
          }
        >
          {field.choices?.length ? (
            // What the service offers (the Twilio account's numbers): picked, not typed.
            <Select
              value={state.drafts[draftKey] ?? ''}
              disabled={locked || !field.writable}
              onChange={(event) =>
                session.setDraft(draftKey, event.target.value)
              }
            >
              <option value="">
                {field.configured
                  ? 'Saved; choose another to replace it'
                  : 'Choose one'}
              </option>
              {field.choices.map((choice) => (
                <option key={choice} value={choice}>
                  {choice}
                </option>
              ))}
            </Select>
          ) : (
            <Input
              placeholder={
                field.configured
                  ? 'Saved; paste another to replace it'
                  : undefined
              }
              type={
                field.field_type === 'password'
                  ? 'password'
                  : field.field_type === 'number' ||
                      field.field_type === 'slider'
                    ? 'number'
                    : 'text'
              }
              autoComplete="off"
              value={state.drafts[draftKey] ?? ''}
              maxLength={16384}
              disabled={locked || !field.writable}
              onChange={(event) =>
                session.setDraft(draftKey, event.target.value)
              }
            />
          )}
        </Field>
        {note && <FieldStatus note={note} />}
        {field.externally_managed && <p>Managed by the server operator.</p>}
      </div>
    );
  };

  /** Get a pairing code: only once the channel runs, since a code goes to its bot (F5). */
  const pairButton = (channel: ChannelStatus) => (
    <div className="stack">
      <div className="actions">
        <Button
          disabled={locked || channel.running !== true}
          onClick={() => void requestReview(channel, 'pair')}
        >
          Get pairing code for {channel.display_name}
        </Button>
      </div>
      {channel.running !== true && (
        <p className="settings-help">Connect {channel.display_name} first.</p>
      )}
    </div>
  );

  /** Fields no guide step fills (a channel without a guide has none). */
  const extraFields = (channel: ChannelStatus) => {
    const guide = CHANNEL_GUIDES[channel.channel_id];
    if (!guide) return [];
    const guided = new Set(guide.map((step) => step.field));
    // Folded under the pairing step when it shows; otherwise here, so it's never out of reach.
    if (channel.availability.pairing === 'available')
      guided.add(PAIRING_STEPS[channel.channel_id]?.known.field);
    return channel.fields.filter(
      (field) => !guided.has(field.key) && field.field_type !== 'toggle',
    );
  };
  /** A core channel's switches, shown with it rather than under More settings. */
  const switches = (channel: ChannelStatus) =>
    CHANNEL_GUIDES[channel.channel_id]
      ? channel.fields.filter((field) => field.field_type === 'toggle')
      : [];

  /**
   * The channel's connect sheet (parity rows 42–44, B139): its own steps
   * with links and fields in place, Start, a way to pair, WhatsApp's code
   * and Reset session, and "Send a test message to me".
   */
  const channelSteps = (channel: ChannelStatus): ConnectStep[] => {
    const fields = new Map(channel.fields.map((field) => [field.key, field]));
    const linking =
      channel.link_state === 'starting' || channel.link_state === 'scan';
    const guide = CHANNEL_GUIDES[channel.channel_id];
    const steps: ConnectStep[] = (guide ?? []).map((step, index) => {
      const field = step.field ? fields.get(step.field) : undefined;
      if (step.slackApp)
        return {
          id: `guide-${index}`,
          text: step.text,
          link: {
            href: slackAppLink(slackThreads),
            label: 'Create the Slack app',
          },
          done: fields.get('bot_token')?.configured === true,
          children: (
            <label className="connect-check">
              <input
                type="checkbox"
                checked={slackThreads}
                onChange={(event) => setSlackThreads(event.target.checked)}
              />
              <span>
                Also answer replies in a thread without a mention. Slack then
                lets the app read messages in the channels you add it to.
              </span>
            </label>
          ),
        };
      if (step.linkFrom) {
        // Built by Row-Bot from the saved value (Discord's invite, S2).
        const href = fields.get(step.linkFrom)?.checked_link;
        return {
          id: `guide-${index}`,
          text: step.text,
          link: href ? { href, label: 'Invite the bot' } : undefined,
          children: href ? undefined : (
            <p className="settings-help">
              Save the token first, and the link appears here.
            </p>
          ),
        };
      }
      // Values to pick from wait on others being saved: a button saves those first (SMS1).
      const finder = step.choicesFrom;
      const findable =
        finder !== undefined &&
        !field?.choices?.length &&
        finder.fields.some((key) =>
          Boolean(state.drafts[`${channel.channel_id}:${key}`]),
        );
      return {
        id: `guide-${index}`,
        text: step.text,
        link: step.link,
        done: field ? field.configured === true : undefined,
        children: field ? (
          <div className="stack">
            {findable && (
              <div className="actions">
                <Button
                  variant="primary"
                  disabled={locked}
                  onClick={() => void saveDrafts(channel, finder.fields)}
                >
                  {finder.label}
                </Button>
              </div>
            )}
            {fieldEditor(channel, field)}
            {step.pairInstead &&
              channel.availability.pairing === 'available' && (
                <details className="settings-plugin-details">
                  <summary>{step.pairInstead.summary}</summary>
                  <div className="stack">
                    <p className="settings-help">{step.pairInstead.text}</p>
                    {pairButton(channel)}
                  </div>
                </details>
              )}
          </div>
        ) : undefined,
      };
    });
    if (!guide && channel.fields.length)
      // A plugin channel: its settings in one step.
      steps.push({
        id: 'settings',
        text: 'Fill in its settings.',
        done: channel.fields.every(
          (field) => field.field_type === 'toggle' || field.configured === true,
        ),
        children: (
          <div className="stack">
            {channel.fields.map((field) => fieldEditor(channel, field))}
          </div>
        ),
      });
    const changes = drafted(channel).length > 0;
    // A value the service refused stays in its field to fix: Connect waits
    // until it is changed (S1, S2, T1).
    const refused = channel.fields.some(
      (field) =>
        state.notes[`${channel.channel_id}:${field.key}`]?.tone === 'danger',
    );
    const running = channel.running === true || linking;
    // A number still to choose (SMS1): Find leads, and Connect waits beside it (F9).
    const choosing = (guide ?? []).some(
      (step) =>
        step.choicesFrom !== undefined &&
        step.field !== undefined &&
        fields.get(step.field)?.configured !== true &&
        !state.drafts[`${channel.channel_id}:${step.field}`],
    );
    const more: MenuAction[] = [
      ...(running
        ? [
            {
              label: `Stop ${channel.display_name}`,
              onSelect: () => void requestReview(channel, 'stop'),
            },
          ]
        : []),
      // A value from the environment can't be cleared from here.
      ...channel.fields
        .filter(
          (field) =>
            field.field_type !== 'toggle' &&
            field.configured === true &&
            field.writable &&
            field.source !== 'environment',
        )
        .map((field, index) => ({
          label: `${field.storage === 'env' ? 'Remove' : 'Clear'} ${field.label}`,
          separatorBefore: running && index === 0,
          onSelect: () => {
            // A key goes for good: it asks first. Another value is only typed again.
            if (field.storage === 'env') setRemoving({ channel, field });
            else clearField(channel, field);
          },
        })),
    ];
    steps.push({
      id: 'start',
      text:
        START_NOTES[channel.channel_id] ??
        `Connect ${channel.display_name}: Row-Bot saves what you entered and starts it. It starts again with Row-Bot until you stop it.`,
      done: running && !changes,
      children: (
        <div className="stack">
          <div
            className="actions"
            role="group"
            aria-label={`${channel.display_name} lifecycle`}
          >
            {(!running || changes) && (
              <Button
                variant={choosing ? 'secondary' : 'primary'}
                // A channel not set up yet can't start until its fields are
                // saved, so what was entered is enough to connect it.
                disabled={
                  locked ||
                  refused ||
                  (!changes &&
                    (running ||
                      channel.availability.lifecycle !== 'available' ||
                      channel.configured !== true))
                }
                onClick={() => void connect(channel)}
              >
                {running ? 'Save changes' : `Connect ${channel.display_name}`}
              </Button>
            )}
            {more.length > 0 && (
              <Menu
                label={`More for ${channel.display_name}`}
                actions={more}
                disabled={locked}
                iconOnly
                variant="ghost"
                className="icon-action icon-action-sm"
              >
                <MoreHorizontal size={16} aria-hidden />
              </Menu>
            )}
          </div>
          {state.notes[`${channel.channel_id}:start`] && (
            <FieldStatus note={state.notes[`${channel.channel_id}:start`]} />
          )}
        </div>
      ),
    });
    if (channel.link_state !== undefined && channel.link_state !== null)
      steps.push({
        id: 'link',
        text: 'Scan the code with your phone to link it.',
        done: channel.link_state === 'linked',
        children: (
          <div className="stack">
            <ChannelLinkCode channel={channel} loadLink={loadLink} />
            <div className="actions">
              <Button
                disabled={locked}
                onClick={() => setConfirm({ channel, operation: 'reset' })}
              >
                Reset session
              </Button>
            </div>
          </div>
        ),
      });
    const pairing = PAIRING_STEPS[channel.channel_id];
    const known = pairing ? fields.get(pairing.known.field) : undefined;
    // Folded under the step that says who the person is (SMS), it isn't a step of its own.
    const pairedInStep = (guide ?? []).some((step) => step.pairInstead);
    const paired = channel.paired_identities;
    const knownKey = known ? `${channel.channel_id}:${known.key}` : '';
    if (channel.availability.pairing === 'available' && !pairedInStep)
      steps.push({
        id: 'pair',
        text:
          pairing?.text ??
          'Or approve your account from the chat app: get a code and send it to the bot.',
        // It worked once someone is paired (F6).
        done: paired.length > 0,
        children: (
          <div className="stack">
            {paired.length > 0 && (
              <FieldStatus
                note={{
                  text: `Paired: ${paired.map((identity) => identity.display_name || 'your account').join(', ')}`,
                  tone: 'success',
                }}
              />
            )}
            {pairButton(channel)}
            {pairing && known && (
              <details
                className="settings-plugin-details"
                open={known.configured === true || undefined}
              >
                <summary>{pairing.known.summary}</summary>
                <div className="stack">
                  {fieldEditor(channel, known)}
                  {/* Saved right here, not by a button above the fold (F4). */}
                  <div className="actions">
                    <Button
                      disabled={locked || !state.drafts[knownKey]}
                      onClick={() => void saveDrafts(channel, [known.key])}
                    >
                      Save
                    </Button>
                  </div>
                </div>
              </details>
            )}
          </div>
        ),
      });
    else if (channel.availability.pairing === 'unavailable')
      steps.push({
        id: 'pair',
        text: 'Pairing is not available for this channel; it approves people its own way.',
      });
    steps.push({
      id: 'test',
      text: channel.can_test
        ? 'Send yourself a test message to check it works.'
        : channel.running === true
          ? 'Add your user ID or pair your account, then send yourself a test message.'
          : 'Once it runs, send yourself a test message to check it works.',
      children: (
        <div className="actions">
          <Button
            disabled={locked || !channel.can_test}
            onClick={() => setConfirm({ channel, operation: 'test' })}
          >
            Send a test message to me
          </Button>
        </div>
      ),
    });
    return steps;
  };
  const channels = ownerOrderedChannels(state.page?.items ?? []).filter(
    (channel) => !only || channel.channel_id === only,
  );
  const passiveChannels = channels.filter(isPassiveCatalogChannel);
  const managedChannels = channels.filter(
    (channel) => !isPassiveCatalogChannel(channel),
  );
  const runtimeKnown = channels.every((channel) => channel.running !== null);
  return (
    <section aria-label="Channels" className="stack settings-channel-page">
      {state.page && !only && (
        <>
          <SettingsSummary>
            <span
              className="settings-summary-group"
              role="group"
              aria-label="Channel totals"
              aria-live="polite"
            >
              <SummaryChip>
                {
                  channels.filter((channel) => channel.configured === true)
                    .length
                }{' '}
                configured
              </SummaryChip>
              <SummaryChip
                tone={
                  channels.some((channel) => channel.running === true)
                    ? 'success'
                    : undefined
                }
              >
                {runtimeKnown
                  ? `${channels.filter((channel) => channel.running === true).length} running`
                  : 'Runtime status not loaded'}
              </SummaryChip>
            </span>
          </SettingsSummary>
          <p className="settings-help">
            Messages only go out through channels you start. A channel that
            needs a public address opens your tunnel by itself;{' '}
            <AppLink
              className="settings-inline-action"
              to="/settings/access#tunnel"
            >
              its setup is in Devices &amp; remote access
            </AppLink>
            .
          </p>
        </>
      )}
      {passiveChannels.length > 0 && (
        <div role="group" aria-label="Bundled channel summaries">
          {passiveChannels.map((channel) => (
            <details
              className="settings-account-panel"
              open={only ? true : undefined}
              key={channel.channel_id}
            >
              <summary>
                {(() => {
                  const ChannelIcon =
                    ownerChannelIcons[channel.channel_id] ?? MessageSquare;
                  return <ChannelIcon size={20} aria-hidden />;
                })()}
                <strong>{channel.display_name}</strong>
                <span
                  className={`status-chip ${
                    channel.configured === false ? 'warning' : ''
                  }`}
                >
                  {channel.configured === true
                    ? 'Stopped'
                    : configuredLabel(channel)}
                </span>
                <ChevronDown
                  className="settings-disclosure-chevron"
                  size={17}
                  aria-hidden
                />
              </summary>
              <div className="settings-account-content stack">
                <p>
                  Row-Bot hasn’t started this channel, so it can’t show yet
                  whether it’s running or when a message last came in.
                </p>
                {channel.capabilities.length > 0 && (
                  <p>{capabilityWords(channel.capabilities)}</p>
                )}
                <ul
                  className="settings-compact-list"
                  aria-label={`${channel.display_name} saved fields`}
                >
                  {channel.fields.map((field) => (
                    <li key={field.key}>
                      <strong>{field.label}</strong>
                      <span>
                        {savedLine(field)?.text ?? 'Not saved'}
                        {field.externally_managed
                          ? ' · Managed by the server operator'
                          : ''}
                      </span>
                    </li>
                  ))}
                </ul>
                <p className="settings-help">
                  You can set it up here once Row-Bot has started it.
                </p>
              </div>
            </details>
          ))}
        </div>
      )}
      {managedChannels.map((channel) => (
        <details
          className="settings-account-panel"
          open={only ? true : undefined}
          aria-label={`${channel.display_name} channel`}
          data-setting-anchor={channel.channel_id}
          key={channel.channel_id}
        >
          <summary>
            {(() => {
              const ChannelIcon =
                ownerChannelIcons[channel.channel_id] ?? MessageSquare;
              return <ChannelIcon size={20} aria-hidden />;
            })()}
            <strong>{channel.display_name}</strong>
            <span
              className={`status-chip ${
                channel.configured === false || channel.reachability_problem
                  ? 'warning'
                  : ''
              }`}
            >
              {channel.running === true
                ? channel.reachability_problem
                  ? 'Running · not reachable'
                  : 'Running'
                : channel.link_state === 'starting' ||
                    channel.link_state === 'scan'
                  ? 'Waiting for a scan'
                  : channel.configured === true
                    ? 'Stopped'
                    : channel.configured === false
                      ? 'Not configured'
                      : 'Status unavailable'}
            </span>
            <ChevronDown
              className="settings-disclosure-chevron"
              size={17}
              aria-hidden
            />
          </summary>
          {/* Card rows, as on every other Settings page (audit #8): the
              steps in one card, the switches and paired accounts in their
              own. */}
          <div className="settings-account-content stack">
            <SettingsGroup
              title={`Connect ${channel.display_name}`}
              note={
                channel.capabilities.length > 0
                  ? capabilityWords(channel.capabilities)
                  : undefined
              }
              className="settings-channel-connect"
            >
              {(channel.configured === true ||
                channel.source.kind === 'plugin') && (
                <p className="settings-divided settings-channel-line">
                  {channel.configured === true
                    ? activityLabels[channel.activity]
                    : ''}
                  {channel.configured === true &&
                  channel.source.kind === 'plugin'
                    ? ' · '
                    : ''}
                  {channel.source.kind === 'plugin' ? 'Plugin channel' : ''}
                </p>
              )}
              {channel.public_address && (
                // A channel that needs a public address opened the tunnel
                // itself (parity row 41); no per-channel switch.
                <p className="settings-divided settings-channel-line connect-reachable">
                  Reachable at{' '}
                  <CopyValue
                    value={channel.public_address}
                    label={`${channel.display_name} address`}
                  />
                </p>
              )}
              {channel.reachability_problem && (
                <p
                  role="status"
                  className="settings-divided settings-channel-line settings-help"
                >
                  {channel.reachability_problem}
                </p>
              )}
              <ConnectSheet
                title={`Steps to connect ${channel.display_name}`}
                titleHidden
                steps={channelSteps(channel)}
              />
            </SettingsGroup>
            {switches(channel).length > 0 && (
              <SettingsGroup title="Replies">
                {switches(channel).map((field) => switchRow(channel, field))}
              </SettingsGroup>
            )}
            {extraFields(channel).length > 0 && (
              <details className="settings-plugin-details">
                <summary>More settings</summary>
                <div className="stack">
                  {extraFields(channel).map((field) =>
                    fieldEditor(channel, field),
                  )}
                </div>
              </details>
            )}
            {channel.paired_identities.length > 0 && (
              <SettingsGroup title="Paired accounts">
                {channel.paired_identities.map((identity) => (
                  <SettingsItem
                    key={identity.identity_id}
                    label={identity.display_name || 'Paired account'}
                    help={identity.hint}
                    layout="inline"
                    bind={false}
                    control={
                      <Button
                        disabled={locked}
                        onClick={() =>
                          void requestReview(
                            channel,
                            'revoke',
                            null,
                            identity.identity_id,
                          )
                        }
                      >
                        Revoke {identity.display_name || identity.hint}
                      </Button>
                    }
                  />
                ))}
              </SettingsGroup>
            )}
          </div>
        </details>
      ))}
      {confirm && (
        <ModalTask
          open
          onOpenChange={(open) => {
            if (!open) setConfirm(null);
          }}
          title={
            confirm.operation === 'test'
              ? `Send a test message to you on ${confirm.channel.display_name}?`
              : `Reset the ${confirm.channel.display_name} session?`
          }
          description={
            confirm.operation === 'test'
              ? 'Row-Bot sends one short message to your own account on this channel, to check it works.'
              : 'This unlinks Row-Bot from your phone and shows a new code to scan. Your phone lists the old link until you remove it there.'
          }
          ariaLabel={
            confirm.operation === 'test'
              ? `Send a test message on ${confirm.channel.display_name}`
              : `Reset ${confirm.channel.display_name} session`
          }
        >
          <div className="button-row">
            <Button onClick={() => setConfirm(null)}>Cancel</Button>
            <Button
              variant={confirm.operation === 'reset' ? 'danger' : 'primary'}
              onClick={() => {
                const current = confirm;
                setConfirm(null);
                void requestReview(current.channel, current.operation);
              }}
            >
              {confirm.operation === 'test'
                ? 'Send test message'
                : 'Reset session'}
            </Button>
          </div>
        </ModalTask>
      )}
      {state.pending && (
        <Button
          disabled={Boolean(state.busy) || !state.active}
          onClick={() => void submit(state.pending)}
        >
          Check original channel action
        </Button>
      )}
      {state.pairingCode && (
        <p role="status">
          Pairing code: <strong>{state.pairingCode}</strong>. Send it to the bot
          from the account you want to approve; it expires after one hour.
        </p>
      )}
      {state.message && <p role="status">{state.message}</p>}
      <RemoveKeyQuestion
        open={removing !== null}
        name={`${removing?.channel.display_name}’s ${removing?.field.label}`}
        effect={
          removing?.channel.running
            ? `${removing.channel.display_name} stops too.`
            : undefined
        }
        onClose={() => setRemoving(null)}
        onRemove={() =>
          removing && clearField(removing.channel, removing.field)
        }
      />
    </section>
  );
}

// What a channel can carry, in words (U59): never "photo_in, voice_in".
// One short line: what goes both ways, then what goes one way, then extras.
const MEDIA: ReadonlyArray<readonly [string, string]> = [
  ['photo', 'photos'],
  ['voice', 'voice notes'],
  ['document', 'files'],
  ['video', 'videos'],
];
const EXTRAS: Record<string, string> = {
  buttons: 'buttons',
  reactions: 'reactions',
  slash_commands: 'slash commands',
};
// How a reply is drawn, not what the channel carries: never listed.
const UNSAID = new Set(['text_in', 'text_out', 'streaming', 'typing']);

function listWords(words: string[]) {
  return words.length > 1
    ? `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
    : words[0];
}

function capitalised(text: string) {
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`;
}

function capabilityWords(capabilities: readonly string[]) {
  const has = new Set(capabilities);
  const both: string[] = [];
  const received: string[] = [];
  const sent: string[] = [];
  for (const [kind, noun] of MEDIA) {
    const inbound = has.has(`${kind}_in`);
    const outbound = has.has(`${kind}_out`);
    if (inbound && outbound) both.push(noun);
    else if (inbound) received.push(noun);
    else if (outbound) sent.push(noun);
  }
  const known = new Set([
    ...MEDIA.flatMap(([kind]) => [`${kind}_in`, `${kind}_out`]),
    ...UNSAID,
  ]);
  const extras = capabilities
    .filter((item) => !known.has(item))
    .map((item) => EXTRAS[item] ?? humanizeToken(item).toLowerCase());
  const parts = [
    both.length && `${listWords(both)} both ways`,
    received.length && `receives ${listWords(received)}`,
    sent.length && `sends ${listWords(sent)}`,
  ].filter(Boolean) as string[];
  const media = parts.length
    ? `Messages, plus ${parts.join('; ')}.`
    : 'Text messages only.';
  return extras.length
    ? `${media} ${capitalised(listWords(extras))} too.`
    : media;
}
