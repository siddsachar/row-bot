import { useEffect, useId, useMemo, useState } from 'react';
import {
  Ban,
  Check,
  Copy,
  CreditCard,
  Globe,
  LogOut,
  Pause,
  Play,
  Plus,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import type {
  PaymentsAllowanceView,
  PaymentsAllowanceWrite,
  PaymentsLinkSignIn,
  PaymentsRecordView,
  PaymentsSettingsChange,
  PaymentsView,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useOptionalRuntime } from '../../runtime';
import { ModalTask, useNotify } from '../../ui/overlays';
import {
  Button,
  EmptyState,
  ErrorState,
  Field,
  IconButton,
  Input,
  Select,
  Skeleton,
  Toggle,
  useCopyFeedback,
} from '../../ui/primitives';
import { copyText } from '../../platform/clipboard';
import { absoluteTime, dateFormat } from '../../ui/format';
import { PHONE_LAYOUT, useMedia } from '../../ui/use-media';
import { When } from '../../ui/When';
import { SettingsGroup, SettingsItem, StatusLine } from './anatomy';
import './payments.css';

/** What the page reads and does; the app's controller by default. */
export type PaymentsIO = {
  read(signal?: AbortSignal): Promise<PaymentsView>;
  change(change: PaymentsSettingsChange): Promise<PaymentsView>;
  pause(paused: boolean): Promise<PaymentsView>;
  addAllowance(allowance: PaymentsAllowanceWrite): Promise<PaymentsView>;
  pauseAllowance(id: string, paused: boolean): Promise<PaymentsView>;
  deleteAllowance(id: string): Promise<PaymentsView>;
  linkSignIn(): Promise<PaymentsLinkSignIn>;
  linkSignOut(): Promise<PaymentsView>;
  /** Opens Link's own sign-in page in the person's browser. */
  open(url: string): Promise<unknown>;
};

/** Currencies the monthly limit can be in; the person's own first. */
const CURRENCIES = ['GBP', 'EUR', 'USD', 'CAD', 'AUD', 'NZD', 'INR', 'JPY'];

/** How long an allowance lasts (a year at most). */
const DURATIONS = [
  { days: 30, label: '1 month' },
  { days: 91, label: '3 months' },
  { days: 182, label: '6 months' },
  { days: 365, label: '12 months' },
];

/** Each way a payment ends, in plain words; the record's reason says why. */
const STATUS: Record<
  PaymentsRecordView['status'],
  { label: string; tone: 'success' | 'warning' | 'danger' | 'neutral' }
> = {
  quoted: { label: 'Waiting for you', tone: 'neutral' },
  approved: { label: 'Approved', tone: 'neutral' },
  credential_requested: { label: 'Paying', tone: 'neutral' },
  submitting: { label: 'Paying', tone: 'neutral' },
  paid: { label: 'Paid', tone: 'success' },
  unsure: { label: 'Not sure it went through', tone: 'warning' },
  failed: { label: 'Didn’t go through', tone: 'danger' },
  blocked: { label: 'Not paid', tone: 'danger' },
  cancelled: { label: 'Not paid', tone: 'neutral' },
};

function useDefaultIO(): PaymentsIO | null {
  const runtime = useOptionalRuntime();
  return useMemo(() => {
    if (!runtime) return null;
    const { controller, platform } = runtime;
    return {
      read: (signal) => controller.payments(signal),
      change: (change) => controller.changePaymentsSettings(change),
      pause: (paused) => controller.pausePayments(paused),
      addAllowance: (allowance) => controller.addPaymentsAllowance(allowance),
      pauseAllowance: (id, paused) =>
        controller.pausePaymentsAllowance(id, paused),
      deleteAllowance: (id) => controller.deletePaymentsAllowance(id),
      linkSignIn: () => controller.startPaymentsLinkSignIn(),
      linkSignOut: () => controller.signOutPaymentsLink(),
      open: (url) => platform.openExternal(url),
    };
  }, [runtime]);
}

/**
 * Settings › Payments (preview): on or off, a way to pay, one monthly limit,
 * Pause, and under them the allowances and the latest payments. Only the
 * person changes these, here; Row-Bot never sees a card number.
 */
export default function PaymentsSettings({ io: given }: { io?: PaymentsIO }) {
  const fallback = useDefaultIO();
  const io = given ?? fallback;
  const notify = useNotify();
  const [view, setView] = useState<PaymentsView | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [limit, setLimit] = useState('');
  const [currency, setCurrency] = useState('GBP');
  const [signIn, setSignIn] = useState<PaymentsLinkSignIn | null>(null);
  const [adding, setAdding] = useState(false);
  const [turningOn, setTurningOn] = useState(false);
  const [never, setNever] = useState('');

  useEffect(() => {
    if (!io) return;
    const request = new AbortController();
    io.read(request.signal)
      .then((value) => {
        setView(value);
        setLimit(value.monthly_limit);
        if (value.currency) setCurrency(value.currency);
      })
      .catch((reason: unknown) => {
        if (!request.signal.aborted) setError(clientError(reason).message);
      });
    return () => request.abort();
  }, [io]);

  if (!io) return null;
  if (error)
    return <ErrorState title="Payments didn’t load">{error}</ErrorState>;
  if (!view) return <Skeleton label="Loading payments" />;
  if (!view.available)
    return (
      <EmptyState title="Payments aren’t in this version">
        Payments are a preview, in builds that include it.
      </EmptyState>
    );

  const run = async (
    name: string,
    action: () => Promise<PaymentsView>,
    done?: string,
  ): Promise<boolean> => {
    setBusy(name);
    try {
      const value = await action();
      setView(value);
      setLimit(value.monthly_limit);
      if (done) notify(done);
      return true;
    } catch (reason) {
      notify(clientError(reason).message, 'danger');
      return false;
    } finally {
      setBusy('');
    }
  };

  const hasLimit = Boolean(view.monthly_limit && view.currency);
  const limitChanged =
    limit.trim() !== view.monthly_limit || currency !== view.currency;
  // Counted against the limit, as it may have gone through; said so (PAY4).
  const unconfirmed = view.unconfirmed_this_month
    ? `, including ${view.unconfirmed_this_month} not confirmed`
    : '';
  const validLimit = /^\d{1,9}(\.\d{1,2})?$/.test(limit.trim());

  return (
    <div className="payments-settings">
      {view.paused && (
        <div className="payments-paused" role="status">
          <Pause size={16} aria-hidden />
          <span>Payments are paused. Nothing pays until you resume.</span>
          <Button
            variant="primary"
            disabled={busy === 'pause'}
            onClick={() => void run('pause', () => io.pause(false))}
          >
            Resume payments
          </Button>
        </div>
      )}

      <SettingsGroup label="Payments">
        <SettingsItem
          label="Payments"
          help="Row-Bot pays only with your OK, within your monthly limit. It never sees or keeps your card or bank numbers."
          status={
            !hasLimit ? (
              <StatusLine>
                Off · Turning it on asks for a monthly limit
              </StatusLine>
            ) : view.enabled ? (
              <StatusLine tone="success">
                On · {view.spent_this_month} of{' '}
                {money(view.monthly_limit, view.currency)} this month
                {unconfirmed}
              </StatusLine>
            ) : (
              <StatusLine>Off</StatusLine>
            )
          }
          layout="inline"
          control={
            <Toggle
              label="Payments"
              checked={view.enabled}
              disabled={busy === 'enabled'}
              onChange={(event) => {
                // With no limit yet, turning on asks for one first (audit:
                // one step, not Save a limit and then the switch).
                if (event.target.checked && !hasLimit) {
                  setTurningOn(true);
                  return;
                }
                void run('enabled', () =>
                  io.change({ enabled: event.target.checked }),
                );
              }}
            />
          }
        />
        {view.enabled && !view.paused && (
          <SettingsItem
            icon={<Pause size={16} aria-hidden />}
            tone="neutral"
            label="Pause payments"
            help="Stops every payment not yet sent, and Link’s open requests, at once. Only you can resume, here."
            layout="inline"
            bind={false}
            control={
              <Button
                variant="danger"
                disabled={busy === 'pause'}
                onClick={() => void run('pause', () => io.pause(true))}
              >
                Pause
              </Button>
            }
          />
        )}
      </SettingsGroup>

      <SettingsGroup
        title="A way to pay"
        note="One is enough. You approve every payment."
      >
        <SettingsItem
          icon={<Globe size={16} aria-hidden />}
          tone="2"
          label="Pay on the website"
          help="Row-Bot fills in the order; you pick or enter your card on the shop’s own page. Nothing to connect."
          status={
            <StatusLine tone="success">Ready · Works everywhere</StatusLine>
          }
        />
        <LinkRow
          view={view}
          busy={busy}
          onUse={(on) => void run('link', () => io.change({ link: on }))}
          onSignIn={async () => {
            setBusy('sign-in');
            try {
              const started = await io.linkSignIn();
              setSignIn(started);
              if (started.url) await io.open(started.url);
            } catch (reason) {
              notify(clientError(reason).message, 'danger');
            } finally {
              setBusy('');
            }
          }}
          onSignOut={() => void run('sign-out', () => io.linkSignOut())}
          onRefresh={() => void run('refresh', () => io.read())}
          signIn={signIn}
        />
      </SettingsGroup>

      <SettingsGroup title="Monthly limit">
        <SettingsItem
          label="Most Row-Bot pays in a month"
          help="Even with your OK, Row-Bot never pays more than this in a calendar month unless you raise it."
          bind={false}
          status={
            hasLimit ? (
              <StatusLine>
                Spent this month: {view.spent_this_month}
                {unconfirmed}
              </StatusLine>
            ) : (
              <StatusLine>Not set</StatusLine>
            )
          }
          control={
            <div className="payments-limit">
              <Input
                aria-label="Monthly limit"
                inputMode="decimal"
                value={limit}
                placeholder="Amount"
                onChange={(event) => setLimit(event.target.value)}
              />
              <Select
                aria-label="Currency"
                value={currency}
                onChange={(event) => setCurrency(event.target.value)}
              >
                {CURRENCIES.map((code) => (
                  <option key={code} value={code}>
                    {code}
                  </option>
                ))}
              </Select>
              <Button
                disabled={!limitChanged || !validLimit || busy === 'limit'}
                onClick={() =>
                  void run('limit', () =>
                    io.change({ monthly_limit: limit.trim(), currency }),
                  )
                }
              >
                Save
              </Button>
            </div>
          }
        />
      </SettingsGroup>

      <SettingsGroup
        title="Allowances"
        note="Shops Row-Bot may pay without asking, within amounts you choose."
        meta={
          <IconButton
            label="Add an allowance"
            disabled={!hasLimit}
            onClick={() => setAdding(true)}
          >
            <Plus size={16} aria-hidden />
          </IconButton>
        }
      >
        {view.allowances.length ? (
          view.allowances.map((allowance) => (
            <AllowanceRow
              key={allowance.allowance_id}
              allowance={allowance}
              busy={busy === allowance.allowance_id}
              onPause={(paused) =>
                void run(allowance.allowance_id, () =>
                  io.pauseAllowance(allowance.allowance_id, paused),
                )
              }
              onDelete={() =>
                void run(
                  allowance.allowance_id,
                  () => io.deleteAllowance(allowance.allowance_id),
                  `Allowance for ${allowance.payee_host} removed`,
                )
              }
            />
          ))
        ) : (
          <p className="payments-empty">
            No allowances. Row-Bot asks you before every payment.
          </p>
        )}
      </SettingsGroup>

      <SettingsGroup title="Latest payments">
        {view.recent.length ? (
          <ul className="payments-recent" aria-label="Latest payments">
            {view.recent.map((payment) => (
              <RecordRow key={payment.payment_id} payment={payment} />
            ))}
          </ul>
        ) : (
          <p className="payments-empty">No payments yet.</p>
        )}
      </SettingsGroup>

      <SettingsGroup
        title="Never pay"
        note="Row-Bot refuses any payment to these sites, even with your OK."
      >
        {view.never_pay.map((host) => (
          <SettingsItem
            key={host}
            icon={<Ban size={16} aria-hidden />}
            tone="neutral"
            label={host}
            trailing={
              <IconButton
                label={`Remove ${host}`}
                onClick={() =>
                  void run('never', () =>
                    io.change({
                      never_pay: view.never_pay.filter((item) => item !== host),
                    }),
                  )
                }
              >
                <Trash2 size={16} aria-hidden />
              </IconButton>
            }
          />
        ))}
        <form
          className="payments-never"
          onSubmit={(event) => {
            event.preventDefault();
            const host = never.trim();
            if (!host) return;
            void run('never', () =>
              io.change({ never_pay: [...view.never_pay, host] }),
            ).then(() => setNever(''));
          }}
        >
          <Input
            aria-label="A site Row-Bot never pays"
            placeholder="e.g. casino.example"
            value={never}
            onChange={(event) => setNever(event.target.value)}
          />
          <Button type="submit" disabled={!never.trim() || busy === 'never'}>
            Add
          </Button>
        </form>
      </SettingsGroup>

      {turningOn && (
        <TurnOnSheet
          currency={currency}
          onClose={() => setTurningOn(false)}
          onTurnOn={async (amount, code) => {
            setCurrency(code);
            const done = await run(
              'enabled',
              () =>
                io.change({
                  monthly_limit: amount,
                  currency: code,
                  enabled: true,
                }),
              'Payments are on',
            );
            if (done) setTurningOn(false);
          }}
        />
      )}
      {adding && (
        <AllowanceSheet
          currency={view.currency}
          limit={view.monthly_limit}
          onClose={() => setAdding(false)}
          onSave={async (allowance) => {
            await run('allowance', () => io.addAllowance(allowance));
            setAdding(false);
          }}
        />
      )}
    </div>
  );
}

/** A saved time (seconds) as the ISO string `When` reads. */
function iso(seconds: number) {
  return new Date(seconds * 1000).toISOString();
}

/** The day an allowance ends ("Mar 28, 2027"): "until in 3 months" isn't a time. */
function UntilDate({ seconds }: { seconds: number }) {
  const at = new Date(seconds * 1000);
  return (
    <time dateTime={at.toISOString()} title={absoluteTime(at)}>
      {dateFormat({ dateStyle: 'medium' }).format(at)}
    </time>
  );
}

function money(amount: string, currency: string) {
  if (!amount) return '';
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency,
    }).format(Number(amount));
  } catch {
    return `${amount} ${currency}`;
  }
}

function LinkRow({
  view,
  busy,
  signIn,
  onUse,
  onSignIn,
  onSignOut,
  onRefresh,
}: {
  view: PaymentsView;
  busy: string;
  signIn: PaymentsLinkSignIn | null;
  onUse(on: boolean): void;
  onSignIn(): void;
  onSignOut(): void;
  onRefresh(): void;
}) {
  const link = view.link;
  if (!link) return null;
  const testMode = (
    <span className="payments-test-mode">
      <ShieldCheck size={13} aria-hidden /> {link.test_mode}
    </span>
  );
  return (
    <SettingsItem
      icon={<CreditCard size={16} aria-hidden />}
      tone="accent"
      label="Link by Stripe · US and Canada"
      help="A one-time card for each purchase, approved by you in the Link app. Used where a shop asks for a card and the total is in US or Canadian dollars."
      bind={false}
      status={
        link.state === 'signed_in' ? (
          <StatusLine tone="success">Connected to Link</StatusLine>
        ) : link.state === 'signed_out' ? (
          <StatusLine tone="warning">Not signed in</StatusLine>
        ) : (
          <StatusLine tone="warning">Not set up on this computer</StatusLine>
        )
      }
      layout="inline"
      control={
        link.state === 'signed_in' ? (
          <Toggle
            label="Pay with Link"
            checked={view.link_on}
            disabled={busy === 'link'}
            onChange={(event) => onUse(event.target.checked)}
          />
        ) : link.state === 'signed_out' ? (
          <Button disabled={busy === 'sign-in'} onClick={onSignIn}>
            Sign in to Link
          </Button>
        ) : undefined
      }
      trailing={
        link.state === 'signed_in' ? (
          <IconButton
            label="Sign out of Link"
            disabled={busy === 'sign-out'}
            onClick={onSignOut}
          >
            <LogOut size={16} aria-hidden />
          </IconButton>
        ) : undefined
      }
    >
      <div className="payments-link-detail">
        {testMode}
        {link.state === 'missing' && (
          <>
            <p>Install Stripe’s Link tool, then come back:</p>
            <div className="payments-command">
              <code>{link.install}</code>
              <CopyCommand command={link.install} />
            </div>
            <p>
              <Button variant="ghost" onClick={onRefresh}>
                Check again
              </Button>
            </p>
          </>
        )}
        {signIn?.problem && <p role="alert">{signIn.problem}</p>}
        {signIn?.url && link.state === 'signed_out' && (
          <p role="status">
            Link’s page opened in your browser. Check it shows{' '}
            <strong>{signIn.phrase}</strong>, approve there, then{' '}
            <Button variant="ghost" onClick={onRefresh}>
              check again
            </Button>
            .
          </p>
        )}
      </div>
    </SettingsItem>
  );
}

function AllowanceRow({
  allowance,
  busy,
  onPause,
  onDelete,
}: {
  allowance: PaymentsAllowanceView;
  busy: boolean;
  onPause(paused: boolean): void;
  onDelete(): void;
}) {
  return (
    <SettingsItem
      icon={<ShieldCheck size={16} aria-hidden />}
      tone="3"
      label={allowance.payee_host}
      off={allowance.paused || allowance.ended}
      help={`Up to ${allowance.per_payment} a payment, ${allowance.per_month} a month`}
      status={
        <StatusLine
          tone={
            allowance.ended
              ? 'neutral'
              : allowance.paused
                ? 'warning'
                : 'success'
          }
          more={[
            <>
              {allowance.ended ? (
                <>
                  Ended <When value={iso(allowance.ends_at)} />
                </>
              ) : (
                <>
                  Until <UntilDate seconds={allowance.ends_at} />
                </>
              )}
            </>,
          ]}
        >
          {allowance.ended
            ? 'Ended'
            : allowance.paused
              ? 'Paused'
              : `${allowance.used_this_month} used this month`}
        </StatusLine>
      }
      bind={false}
      control={
        <span className="payments-row-actions">
          {!allowance.ended && (
            <IconButton
              label={
                allowance.paused
                  ? `Resume the allowance for ${allowance.payee_host}`
                  : `Pause the allowance for ${allowance.payee_host}`
              }
              disabled={busy}
              onClick={() => onPause(!allowance.paused)}
            >
              {allowance.paused ? (
                <Play size={16} aria-hidden />
              ) : (
                <Pause size={16} aria-hidden />
              )}
            </IconButton>
          )}
          <IconButton
            label={`Remove the allowance for ${allowance.payee_host}`}
            disabled={busy}
            onClick={onDelete}
          >
            <Trash2 size={16} aria-hidden />
          </IconButton>
        </span>
      }
    />
  );
}

function RecordRow({ payment }: { payment: PaymentsRecordView }) {
  const status = STATUS[payment.status];
  const why =
    payment.status === 'paid'
      ? payment.reference
        ? `Order ${payment.reference}`
        : ''
      : payment.reason;
  return (
    <li className="payments-record">
      <span className="payments-record-main">
        <strong className="payments-amount">{payment.total}</strong> to{' '}
        {payment.payee_host}
      </span>
      <StatusLine tone={status.tone} more={why ? [why] : undefined}>
        {status.label}
      </StatusLine>
      <span className="payments-record-when">
        <When value={iso(payment.at)} />
      </span>
    </li>
  );
}

/** Turning Payments on with no limit yet: the limit, then on, in one save. */
function TurnOnSheet({
  currency: initialCurrency,
  onClose,
  onTurnOn,
}: {
  currency: string;
  onClose(): void;
  onTurnOn(limit: string, currency: string): Promise<void>;
}) {
  const [limit, setLimit] = useState('');
  const [currency, setCurrency] = useState(initialCurrency || 'GBP');
  const phone = useMedia(PHONE_LAYOUT);
  const [saving, setSaving] = useState(false);
  const ready = /^\d{1,9}(\.\d{1,2})?$/.test(limit.trim()) && Number(limit) > 0;
  return (
    <ModalTask
      open
      kind={phone ? 'sheet' : 'dialog'}
      title="Turn on Payments"
      description="Choose the most Row-Bot may pay in a calendar month. Even with your OK, it never pays more unless you raise it."
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <form
        className="payments-sheet"
        onSubmit={(event) => {
          event.preventDefault();
          if (!ready || saving) return;
          setSaving(true);
          void onTurnOn(limit.trim(), currency).finally(() => setSaving(false));
        }}
      >
        {/* Empty until the person types an amount: no suggested figure, and
            the currency beside it. */}
        <div className="payments-amount-row">
          <Field label="Monthly limit">
            <Input
              inputMode="decimal"
              placeholder="Amount"
              value={limit}
              onChange={(event) => setLimit(event.target.value)}
            />
          </Field>
          <Field label="Currency">
            <Select
              value={currency}
              onChange={(event) => setCurrency(event.target.value)}
            >
              {CURRENCIES.map((code) => (
                <option key={code} value={code}>
                  {code}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <div className="button-row">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={!ready || saving}>
            Turn on
          </Button>
        </div>
      </form>
    </ModalTask>
  );
}

/** An amount of money above nothing, as a person types it. */
const paysSomething = (value: string) =>
  /^\d{1,9}(\.\d{1,2})?$/.test(value.trim()) && Number(value) > 0;

function AllowanceSheet({
  currency,
  limit,
  onClose,
  onSave,
}: {
  currency: string;
  /** The monthly limit for every payment together: no allowance goes past it. */
  limit: string;
  onClose(): void;
  onSave(allowance: PaymentsAllowanceWrite): Promise<void>;
}) {
  const [host, setHost] = useState('');
  const [each, setEach] = useState('');
  const [month, setMonth] = useState('');
  const [days, setDays] = useState(91);
  const [saving, setSaving] = useState(false);
  const phone = useMedia(PHONE_LAYOUT);
  const noteId = useId();
  // A pasted address counts as its shop, as it does when it is saved.
  const shop = host
    .trim()
    .replace(/^https?:\/\//i, '')
    .split('/')[0];
  const missing = [
    !shop && 'the shop',
    !each.trim() && 'the most for a payment',
    !month.trim() && 'the most for a month',
  ].filter(Boolean);
  // Why it can't be saved yet: what is wrong before what is missing.
  const problem =
    shop && !/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(shop)
      ? 'Enter the shop’s whole web address, such as tesco.com.'
      : (each.trim() && !paysSomething(each)) ||
          (month.trim() && !paysSomething(month))
        ? 'Enter amounts as numbers above 0, such as 90 or 12.50.'
        : each.trim() && month.trim() && Number(month) < Number(each)
          ? `The amount for a month must cover one payment of ${money(each.trim(), currency)}.`
          : missing.length && missing.length < 3
            ? `Still to fill in: ${missing.join(' and ')}.`
            : '';
  const ready = !problem && !missing.length;
  const capped =
    ready && limit && Number(month) > Number(limit)
      ? `Your monthly limit is ${money(limit, currency)}, so Row-Bot won’t pay more than that in a month, even with this allowance.`
      : '';
  return (
    <ModalTask
      open
      kind={phone ? 'sheet' : 'dialog'}
      title="Let Row-Bot pay a shop without asking"
      description="Row-Bot still asks if the total is higher, the shop’s address changes, or you’ve reached your monthly limit."
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <form
        className="payments-sheet"
        onSubmit={(event) => {
          event.preventDefault();
          if (!ready || saving) return;
          setSaving(true);
          void onSave({
            payee_host: shop,
            per_payment: each.trim(),
            per_month: month.trim(),
            days,
          }).finally(() => setSaving(false));
        }}
      >
        <Field label="Shop">
          <Input
            placeholder="tesco.com"
            value={host}
            onChange={(event) => setHost(event.target.value)}
          />
        </Field>
        <Field label={`Up to a payment (${currency})`}>
          <Input
            inputMode="decimal"
            placeholder="90"
            value={each}
            onChange={(event) => setEach(event.target.value)}
          />
        </Field>
        <Field label={`At most a month (${currency})`}>
          <Input
            inputMode="decimal"
            placeholder="360"
            value={month}
            onChange={(event) => setMonth(event.target.value)}
          />
        </Field>
        <Field label="For">
          <Select
            value={String(days)}
            onChange={(event) => setDays(Number(event.target.value))}
          >
            {DURATIONS.map((duration) => (
              <option key={duration.days} value={duration.days}>
                {duration.label}
              </option>
            ))}
          </Select>
        </Field>
        <p id={noteId} className="payments-sheet-note" role="status">
          {problem || capped}
        </p>
        <div className="button-row">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant="primary"
            disabled={!ready || saving}
            aria-describedby={noteId}
          >
            Save allowance
          </Button>
        </div>
      </form>
    </ModalTask>
  );
}

/** A command to copy, with a copy button that says when it's done. */
function CopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useCopyFeedback();
  return (
    <IconButton
      label={copied ? 'Copied' : 'Copy command'}
      onClick={() =>
        void copyText(command).then((done) => {
          if (done) setCopied(true);
        })
      }
    >
      {copied ? (
        <Check size={16} aria-hidden />
      ) : (
        <Copy size={16} aria-hidden />
      )}
    </IconButton>
  );
}
