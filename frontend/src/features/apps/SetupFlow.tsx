import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import {
  AlertCircle,
  Ban,
  Check,
  Circle,
  CircleDot,
  LoaderCircle,
  ShieldCheck,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { useRuntime } from '../../runtime';
import { onSignedOut } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { usePlace, type PlaceWords } from '../../api/place';
import type {
  InstallPlan,
  PlanContinueRequest,
  PlanPermission,
  PlanStep,
} from '../../api/types';
import {
  Button,
  Disclosure,
  Field,
  Input,
  Select,
  Toggle,
} from '../../ui/primitives';
import { ModalTask } from '../../ui/overlays';
import { StatusLine } from '../settings/anatomy';
import { PlainHttpWarning } from '../settings/PlainHttpWarning';
import AccessSheet from './AccessSheet';
import { idPath, placedName } from './parts';
import SignInWait from './SignInWait';

const VERBS: Record<string, string> = {
  connect: 'Connect',
  add: 'Add',
  turn_on: 'Turn on',
  update: 'Update',
  turn_off: 'Turn off',
  remove: 'Remove',
  access: 'Save',
  settings: 'Save',
  sign_in: 'Sign in',
  switch: 'Switch',
};

/** Whether the person can stop it now: it waits for something, or the step under way can be stopped. */
export const canStop = (plan: InstallPlan | null) =>
  plan?.state === 'paused' ||
  (plan?.state === 'running' &&
    Boolean(
      plan.steps.find((item) => item.id === plan.current_step)?.can_stop,
    ));

type Target = { itemId: string; revision: string; name: string };

/** One plan at a time: review, consent, then the server runs it while this polls. */
export function usePlan(
  target: Target,
  onChanged: (plan: InstallPlan) => void,
  /** A finished plan the person closed (Close after it failed, say). */
  onClosed?: (plan: InstallPlan) => void,
) {
  const { controller } = useRuntime();
  const [plan, setPlan] = useState<InstallPlan | null>(null);
  const [consent, setConsent] = useState<InstallPlan | null>(null);
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  // Asked before signing in: look things up only (the default), or make changes too.
  const [readOnly, setReadOnly] = useState(true);
  // With looking things up only: the permissions that use credits ticked as well.
  const [spends, setSpends] = useState<string[]>([]);
  // Whether that was asked: the access step then shows what was chosen rather than asking again.
  const [chose, setChose] = useState(false);
  // Retry checked this plan's last change and still couldn't tell how it ended.
  const [stuck, setStuck] = useState('');
  const signingIn = useRef(false);
  // This page watched the plan run, and the step it carried on from by itself (G25).
  const watched = useRef(false);
  const carried = useRef('');
  const failures = useRef(0);
  // A setup found again on coming back: its sign-in page opened when it began, so the person opens it here.
  const foundAgain = useRef(false);
  const [missed, setMissed] = useState(0);
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  };
  const review = (intent: string, action = '', cleanup = false) =>
    run(async () => {
      setNotice('');
      const value = await controller.reviewInstallPlan({
        item_id: target.itemId,
        revision: target.revision,
        intent: intent as InstallPlan['intent'],
        cleanup,
      });
      if (action) setLabel(action);
      if (value.plan_id) {
        foundAgain.current = true;
        setPlan(value);
        // Asked for one change while another is still under way: say so, never a press that does nothing (U71).
        if (
          ['turn_off', 'update', 'remove'].includes(intent) &&
          value.intent !== intent
        )
          setError(
            `${target.name} has a change that isn't finished yet. Finish or stop it, then try again.`,
          );
      } else {
        // Looking things up only, except that signing in again starts from what they chose before, and Switch from
        // what the current connection may do, so allowing changes isn't lost unnoticed. An app whose reviewed way
        // says making things is its main job can use credits too, as each ticked box says; nothing that changes the
        // account, unless the person picks that.
        const before = value.consent.signed_before;
        setReadOnly(
          before
            ? before.reads_only
            : !value.consent.replaces ||
                value.consent.access_preset === 'read_only',
        );
        setSpends(
          before
            ? before.spends
            : value.consent.makes
              ? (value.consent.permissions ?? [])
                  .filter((item) => item.kind === 'spends')
                  .map((item) => item.name)
              : [],
        );
        setConsent(value);
      }
    });
  const confirm = () =>
    run(async () => {
      if (!consent) return;
      const started = await controller.startInstallPlan({
        plan_id: crypto.randomUUID(),
        item_id: target.itemId,
        revision: target.revision,
        intent: consent.intent,
        digest: consent.digest,
        consent_token: consent.consent_token ?? '',
        cleanup: consent.consent.cleanup,
        ...(asksAccess(consent)
          ? {
              preset: readOnly ? 'read_only' : 'ask',
              ...(readOnly && spends.length ? { spends } : {}),
            }
          : {}),
      });
      foundAgain.current = false;
      setChose(asksAccess(consent));
      setConsent(null);
      setPlan(started);
    });
  /** The access sheet and the settings form are their own consent: review and start in one step. */
  const apply = (intent: string, choice: PlanContinueRequest) =>
    run(async () => {
      const value = await controller.reviewInstallPlan({
        item_id: target.itemId,
        revision: target.revision,
        intent: intent as InstallPlan['intent'],
      });
      foundAgain.current = Boolean(value.plan_id);
      setPlan(
        value.plan_id
          ? value
          : await controller.startInstallPlan({
              plan_id: crypto.randomUUID(),
              item_id: target.itemId,
              revision: target.revision,
              intent: value.intent,
              digest: value.digest,
              consent_token: value.consent_token ?? '',
              // The settings form sends no access choice; an undefined field fails the request's check.
              ...(choice.preset ? { preset: choice.preset } : {}),
              ...(choice.tools_digest !== undefined
                ? { tools_digest: choice.tools_digest }
                : {}),
              overrides: choice.overrides ?? {},
              inputs: choice.inputs ?? {},
            }),
      );
    });
  const resume = (body: PlanContinueRequest = {}) =>
    run(async () => {
      if (!plan?.plan_id) return;
      const again = plan.state === 'uncertain' ? plan.plan_id : '';
      foundAgain.current = false;
      try {
        setPlan(await controller.continueInstallPlan(plan.plan_id, body));
      } finally {
        setStuck(again);
      }
    });
  /** Waiting doesn't settle a change that never confirmed itself; a setup that works does (its plan ends first). */
  const setUpAgain = async () => {
    await run(async () => {
      if (plan?.plan_id) await controller.cancelInstallPlan(plan.plan_id);
      setPlan(null);
      await review('', 'Set up again');
    });
  };
  const cancel = () =>
    run(async () => {
      if (plan?.plan_id)
        setPlan(await controller.cancelInstallPlan(plan.plan_id));
    });
  /** The address another device's browser ended on; a refusal is thrown for the form to word. */
  const finishSignIn = async (address: string) => {
    if (!plan?.plan_id) return;
    setPlan(
      await controller.finishInstallPlanSignIn(plan.plan_id, { address }),
    );
  };
  const planId = plan?.plan_id;
  const state = plan?.state;
  const pause = plan?.pause;
  useEffect(() => {
    if (!planId) return;
    if (pause === 'sign_in') signingIn.current = true;
    if (state === 'running') watched.current = true;
    if (state === 'running' || (state === 'paused' && pause === 'sign_in')) {
      const timer = setTimeout(
        () => {
          controller.installPlan(planId).then(
            (value) => {
              failures.current = 0;
              setError('');
              setPlan(value);
            },
            (cause) => {
              // A missed look is not the end of the plan: say so and look again a little later.
              failures.current += 1;
              setError(clientError(cause).message);
              setMissed((count) => count + 1);
            },
          );
        },
        failures.current ? 3000 : 750,
      );
      return () => clearTimeout(timer);
    }
    if (state === 'paused' && pause === 'resume' && signingIn.current) {
      // The browser sign-in finished; the rest of the agreed plan carries on.
      signingIn.current = false;
      void resume();
    } else if (state === 'paused' && pause === 'resume' && watched.current) {
      // What a step started (setting up Node.js, say) finished while this page watched: the agreed plan
      // carries on, with no Continue to press for nothing asked. Once a step: one that stops again waits for
      // the person, and a desktop app to open always does.
      const step = plan!.steps.find((item) => item.id === plan!.current_step);
      const key = `${planId}:${plan!.current_step}`;
      watched.current = false;
      if (!step?.local_app && carried.current !== key) {
        carried.current = key;
        void resume();
      }
    }
    if (state === 'completed') {
      // Done: say so once and give the page back its next action.
      setNotice(plan!.message);
      setPlan(null);
      changed.current(plan!);
    } else if (state && !['running', 'paused', 'uncertain'].includes(state))
      changed.current(plan!);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planId, state, pause, plan, controller, missed]);
  return {
    plan,
    foundAgain,
    consent,
    label,
    busy,
    error,
    review,
    confirm,
    apply,
    resume,
    cancel,
    setUpAgain,
    stuck: Boolean(planId) && stuck === planId,
    finishSignIn,
    notice,
    readOnly,
    setReadOnly,
    spends,
    setSpends,
    chose,
    dismissConsent: () => setConsent(null),
    clear: () => {
      setPlan(null);
      if (plan) onClosed?.(plan);
    },
  };
}

type PlanControl = ReturnType<typeof usePlan>;

const stepIcons = {
  done: Check,
  running: LoaderCircle,
  waiting: CircleDot,
  failed: AlertCircle,
  unsupported: Ban,
  pending: Circle,
  skipped: Circle,
};

/** Every step type renders the same way: title, state and message. */
function Stepper({
  steps,
  app,
  said = '',
}: {
  steps: PlanStep[];
  /** The app's name as the steps say it: they show it as its page does ("Files on your server"). */
  app: string;
  /** The plan's own message, shown below the steps: a step saying the same is not repeated. */
  said?: string;
}) {
  const place = usePlace();
  const shown = placedName(app, place);
  return (
    <ol className="plan-steps" aria-label="Setup steps">
      {steps
        .filter((step) => step.type !== 'consent')
        .map((step) => {
          const Icon = stepIcons[step.state] ?? Circle;
          return (
            <li key={step.id} data-state={step.state}>
              <Icon size={16} aria-hidden />
              <span>
                <strong>{step.title.replace(app, () => shown)}</strong>
                <span className="visually-hidden">: {step.state}</span>
                {step.message && step.message !== said && (
                  // A count that moves every second isn't read out each time.
                  <small aria-live={step.can_stop ? 'off' : undefined}>
                    {step.message}
                  </small>
                )}
                {step.log && step.log.length > 0 && (
                  <Disclosure summary="What it wrote">
                    <pre className="plan-log">{step.log.join('\n')}</pre>
                  </Disclosure>
                )}
              </span>
            </li>
          );
        })}
    </ol>
  );
}

export function InputsForm({
  step,
  busy,
  onSubmit,
  submitLabel = 'Continue',
  secondary,
}: {
  step: Pick<PlanStep, 'inputs' | 'plain_http'>;
  busy: boolean;
  onSubmit: (values: Record<string, string>) => void;
  submitLabel?: string;
  /** Stop or Cancel, beside the primary button. */
  secondary?: ReactNode;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const place = usePlace();
  const inputs = step.inputs ?? [];
  const forgetSecrets = useEffectEvent(() =>
    setValues((typed) =>
      Object.fromEntries(
        inputs
          .filter((input) => !input.secret && input.key in typed)
          .map((input) => [input.key, typed[input.key]]),
      ),
    ),
  );
  useEffect(() => onSignedOut(() => forgetSecrets()), []);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit(
      Object.fromEntries(
        inputs.map((input) => [input.key, values[input.key] ?? input.default]),
      ),
    );
    setValues({});
  };
  const secret = inputs.some((input) => input.secret);
  const plain = inputs.some((input) => !input.secret);
  return (
    <form className="plan-wait stack" onSubmit={submit}>
      {inputs.map((input, index) => {
        const value = values[input.key] ?? input.default;
        const change = (next: string) =>
          setValues({ ...values, [input.key]: next });
        const choices =
          input.format === 'boolean' && !input.choices.length
            ? ['true', 'false']
            : input.choices;
        return (
          <Field
            key={input.key}
            label={
              input.required && !input.saved
                ? input.label
                : `${input.label} (optional)`
            }
            hint={
              input.saved
                ? 'Saved in your system keychain. Leave it blank to keep it.'
                : input.description || undefined
            }
          >
            {choices.length ? (
              <Select
                data-initial-focus={index === 0 ? true : undefined}
                required={input.required}
                value={value}
                onChange={(event) => change(event.target.value)}
              >
                {/* A required choice with nothing chosen yet shows that, never a first option it won't send. */}
                {(!input.required || !choices.includes(value)) && (
                  <option value="" disabled={input.required}>
                    {input.required ? 'Choose…' : 'Not set'}
                  </option>
                )}
                {choices.map((choice, at) => (
                  <option key={choice} value={choice}>
                    {input.format === 'boolean'
                      ? choice === 'true'
                        ? 'Yes'
                        : 'No'
                      : (input.choice_labels?.[at] ?? choice)}
                  </option>
                ))}
              </Select>
            ) : (
              <Input
                type={input.secret ? 'password' : 'text'}
                inputMode={input.format === 'number' ? 'decimal' : undefined}
                autoComplete="off"
                spellCheck={false}
                placeholder={input.saved ? '••••••••' : undefined}
                data-initial-focus={index === 0 ? true : undefined}
                required={input.required && !input.saved}
                value={value}
                onChange={(event) => change(event.target.value)}
              />
            )}
            {input.help_url && (
              <a href={input.help_url} target="_blank" rel="noreferrer">
                Where do I get this?
              </a>
            )}
          </Field>
        );
      })}
      {secret && step.plain_http && <PlainHttpWarning />}
      <p className="settings-help">
        {secret && plain
          ? `Keys are saved only ${keptSecret(place)}; other settings stay with this app.`
          : secret
            ? `Saved only ${keptSecret(place)}.`
            : `Saved with this app ${place.on}.`}
      </p>
      <div className="app-dialog-actions">
        {secondary}
        <Button type="submit" variant="primary" disabled={busy}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}

/** What a step found that nobody could know earlier (exact packages and checksums), before it acts. */
function ReviewPanel({
  review,
  busy,
  onContinue,
  secondary,
}: {
  review: NonNullable<PlanStep['review']>;
  busy: boolean;
  onContinue: (digest: string) => void;
  secondary?: ReactNode;
}) {
  const total = review.total ?? review.items.length;
  const left = total - review.items.length;
  return (
    <div className="plan-wait stack">
      <p>
        <strong>{review.summary}</strong>
      </p>
      <ul className="app-facts">
        {review.lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {review.items.length > 0 && (
        <Disclosure
          summary="Exactly what will be installed"
          meta={total.toLocaleString('en')}
        >
          <ul className="plan-review-items">
            {review.items.map((item) => (
              <li key={`${item.name}@${item.version}`}>
                <span>
                  {item.name} {item.version}
                </span>
                <code>{item.integrity}</code>
              </li>
            ))}
            {left > 0 && (
              <li>
                <span>
                  And {left.toLocaleString('en')} more, checked the same way
                </span>
              </li>
            )}
          </ul>
        </Disclosure>
      )}
      <div className="app-dialog-actions">
        {secondary}
        <Button
          variant="primary"
          disabled={busy}
          onClick={() => onContinue(review.digest)}
        >
          {review.items.length ? 'Install' : 'Continue'}
        </Button>
      </div>
    </div>
  );
}

/** A change whose end Row-Bot can't tell. Once Retry didn't settle it, setting the app up again does. */
export function UnconfirmedBanner({
  name,
  still,
  busy,
  onRetry,
  onSetUpAgain,
}: {
  name: string;
  still: boolean;
  busy: boolean;
  onRetry: () => void;
  onSetUpAgain?: () => void;
}) {
  const offer = still && onSetUpAgain;
  return (
    <div className="app-banner" role="status">
      <span>
        {offer
          ? `Row-Bot still can't confirm it. Set ${name} up again to clear this.`
          : still
            ? "Row-Bot still can't confirm your last change. Try again in a minute."
            : "Row-Bot couldn't confirm your last change."}
      </span>
      <Button disabled={busy} onClick={onRetry}>
        Retry
      </Button>
      {offer && (
        <Button variant="primary" disabled={busy} onClick={onSetUpAgain}>
          Set up again
        </Button>
      )}
    </div>
  );
}

/** The plan's progress and the one thing it is waiting for, if anything. */
export function PlanProgress({
  control,
  name,
}: {
  control: PlanControl;
  name: string;
}) {
  const { platform } = useRuntime();
  const { plan, busy } = control;
  const opened = useRef('');
  const step = plan?.steps.find((item) => item.id === plan.current_step);
  // Only this computer's own browser opens by itself; on another device the
  // person opens the page from the steps, which also say what comes after.
  const url =
    plan?.pause === 'sign_in' &&
    (step?.sign_in?.delivery ?? 'this_computer') === 'this_computer'
      ? step?.sign_in?.authorization_url
      : '';
  const { foundAgain } = control;
  useEffect(() => {
    if (url && opened.current !== url && !foundAgain.current) {
      opened.current = url;
      void platform.openExternal(url);
    }
  }, [url, platform, foundAgain]);
  if (!plan) return null;
  if (plan.state === 'uncertain')
    return (
      <UnconfirmedBanner
        name={name}
        still={control.stuck}
        busy={busy}
        onRetry={() => void control.resume()}
        onSetUpAgain={
          plan.kind === 'mcp' &&
          !['turn_off', 'remove', 'update'].includes(plan.intent)
            ? () => void control.setUpAgain()
            : undefined
        }
      />
    );
  const done = ['completed', 'failed', 'cancelled', 'expired'].includes(
    plan.state,
  );
  // Stop sits beside whatever the plan waits for, never apart from it.
  const stop = canStop(plan) ? (
    <Button disabled={busy} onClick={() => void control.cancel()}>
      {busy && plan.state === 'running' ? 'Stopping…' : 'Stop'}
    </Button>
  ) : null;
  const waits =
    (plan.pause === 'inputs' && step) ||
    plan.pause === 'sign_in' ||
    plan.pause === 'resume' ||
    plan.pause === 'digest_changed';
  // Saving access isn't a setup: no steps, just that it is saving; the page
  // reads the item again when it is done (B346).
  const saving = plan.intent === 'access';
  return (
    <section
      className="plan-progress"
      aria-live="polite"
      aria-busy={plan.state === 'running'}
    >
      {!saving ? (
        <Stepper steps={plan.steps} app={plan.name} said={plan.message} />
      ) : plan.state === 'running' ? (
        <div className="app-banner" role="status">
          <LoaderCircle size={16} aria-hidden />
          <span>Saving…</span>
        </div>
      ) : null}
      {plan.message && (
        <p role={plan.state === 'failed' ? 'alert' : 'status'}>
          {plan.message}
        </p>
      )}
      {plan.pause === 'inputs' && step && (
        <InputsForm
          step={step}
          busy={busy}
          secondary={stop}
          onSubmit={(inputs) => void control.resume({ inputs })}
        />
      )}
      {plan.pause === 'sign_in' && (
        <SignInWait
          key={`${plan.plan_id}:${step?.id}`}
          name={name}
          signIn={step?.sign_in}
          busy={busy}
          stop={stop}
          onFinish={control.finishSignIn}
        />
      )}
      {plan.pause === 'resume' && step?.local_app ? (
        <div className="plan-wait button-row">
          {step.local_app.help_url && (
            <a href={step.local_app.help_url} target="_blank" rel="noreferrer">
              How to set up {step.local_app.label}
            </a>
          )}
          <div className="app-dialog-actions">
            {stop}
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => void control.resume()}
            >
              Check again
            </Button>
          </div>
        </div>
      ) : plan.pause === 'resume' ? (
        <div className="app-dialog-actions">
          {stop}
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => void control.resume()}
          >
            Continue
          </Button>
        </div>
      ) : null}
      {plan.pause === 'digest_changed' && step?.review ? (
        <ReviewPanel
          review={step.review}
          busy={busy}
          secondary={stop}
          onContinue={(digest) =>
            void control.resume({ review_digest: digest })
          }
        />
      ) : plan.pause === 'digest_changed' ? (
        <div className="app-dialog-actions">
          {stop}
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => void control.review(plan.intent)}
          >
            Review again
          </Button>
        </div>
      ) : null}
      <div className="app-dialog-actions">
        {!waits && stop}
        {done && (
          <Button onClick={control.clear}>
            {plan.state === 'completed' ? 'Done' : 'Close'}
          </Button>
        )}
        {plan.blocked_by && (
          <Link
            className="button secondary"
            to={idPath('app', plan.blocked_by.item_id)}
          >
            Go to {plan.blocked_by.name}
          </Link>
        )}
        {(plan.state === 'failed' || plan.state === 'expired') && (
          <Button
            variant="primary"
            onClick={() => void control.review(plan.intent)}
          >
            Try again
          </Button>
        )}
      </div>
      <AccessSheet
        open={plan.pause === 'access' && Boolean(step?.access)}
        name={name}
        access={step?.access ?? null}
        change={plan.intent === 'access'}
        chosen={control.chose}
        busy={busy}
        onCancel={() => void control.cancel()}
        onAllow={(choice) => void control.resume(choice)}
      />
    </section>
  );
}

/**
 * Where a key is kept: the keychain of the computer the browser is on, or
 * encrypted on the server (a server keeps keys encrypted on its data volume,
 * or in the keychain of the computer Row-Bot runs on; U7).
 */
function keptSecret(place: PlaceWords) {
  return place.kind === 'this_computer'
    ? 'in your system keychain'
    : `encrypted ${place.on}`;
}

function safe(place: PlaceWords) {
  return [
    'Nothing runs or connects until you agree.',
    `Keys are kept ${keptSecret(place)}, never in settings files.`,
    'Deleting, sending, paying and unknown actions always need approval.',
    'You can turn it off or remove it at any time; your data stays unless you choose to delete it.',
  ];
}

/** Where an app's requests go, in words. Until a region or a company's own address is chosen it is the
 *  vendor's domain: "elevenlabs.io", or "datadoghq.com or datadoghq.eu" when it has more than one. */
export function hostOf(place: string) {
  const open = /^https?:\/\/(\*\..+)$/.exec(place);
  if (open) return open[1].replaceAll('*.', '');
  try {
    return new URL(place).host || place;
  } catch {
    return place;
  }
}

/** What an app that has its access already keeps, in the server's words; '' for one still to be asked about. */
function keepsAccess(plan: InstallPlan) {
  return plan.steps.find((step) => step.type === 'access')?.access?.keeps ?? '';
}

/** Setting up an app that signs in: what it may do is asked first, so its sign-in asks for only that. */
function asksAccess(plan: InstallPlan) {
  return (
    !keepsAccess(plan) &&
    ['connect', 'turn_on', 'fix', 'switch'].includes(plan.intent) &&
    plan.steps.some(
      (step) =>
        step.type === 'sign_in' && ['pending', 'skipped'].includes(step.state),
    ) &&
    plan.steps.some(
      (step) => step.type === 'access' && step.state === 'pending',
    )
  );
}

const LIST = new Intl.ListFormat('en');

function facts(plan: InstallPlan, name: string, place: PlaceWords) {
  const types = new Map(plan.steps.map((step) => [step.id, step.state]));
  const consent = plan.consent;
  const lines: string[] = [];
  if (plan.intent === 'turn_off')
    lines.push('Row-Bot stops using it. Its settings and saved keys are kept.');
  if (plan.intent === 'remove' && consent.cleanup)
    lines.push('Its saved keys and data are deleted too.');
  if (plan.intent === 'update')
    lines.push(
      `Downloads the newest version from ${consent.downloads[0] ?? 'its source'} and checks it first.`,
    );
  if (plan.intent === 'sign_in')
    lines.push(
      `You sign in to ${name} in your browser, and choose what to allow.`,
      keepsAccess(plan) || 'What you chose for its tools stays as it is.',
    );
  if (['connect', 'add', 'fix', 'turn_on', 'switch'].includes(plan.intent)) {
    for (const destination of consent.destinations)
      lines.push(`What you ask goes to ${hostOf(destination)}.`);
    if (consent.runs_locally && plan.kind !== 'skill')
      lines.push(`Runs ${place.on}.`);
    if (consent.downloads.length && plan.intent !== 'turn_on')
      lines.push(`Downloads ${LIST.format(consent.downloads)}.`);
    if (types.get('sign_in') === 'pending')
      lines.push(`You sign in to ${name} in your browser.`);
    else if (types.get('sign_in') === 'skipped')
      lines.push(`If ${name} asks, you sign in to it in your browser.`);
    const asks = plan.steps.find((step) => step.type === 'inputs');
    if (asks?.state === 'pending')
      lines.push(
        asks.inputs?.every((input) => input.secret)
          ? asks.title === 'Add your settings' && asks.inputs.length === 1
            ? // An address that can hold a password (a database's) is kept as a key is.
              `You add its ${inside(asks.inputs[0].label)}. It is kept in your system keychain.`
            : 'You paste a key. It is kept in your system keychain.'
          : 'You add a few settings. Any key is kept in your system keychain.',
      );
    const signedIn = consent.signed_in;
    if (signedIn)
      lines.push(
        signedIn.limited
          ? 'You’re signed in already. It can only do what you allowed then; its Access can allow more later.'
          : 'You’re signed in already.',
      );
    if (types.get('access') === 'pending' && keepsAccess(plan))
      lines.push(keepsAccess(plan));
    else if (
      types.get('access') === 'pending' &&
      !asksAccess(plan) &&
      !signedIn?.limited
    )
      lines.push('Next, you choose what it can do. Changes need approval.');
    if (plan.kind === 'skill' && plan.intent === 'add')
      lines.push(
        'Adds the skill and turns it on. Scripts in it never run when you add it.',
      );
    if (consent.turns_on_mcp || consent.turns_on_chats)
      lines.push('This also turns on Use apps, so chats can use it.');
    if (consent.replaces)
      lines.push(
        `Your current ${consent.replaces} stays until the new one works. Then it is removed, with any saved key or sign-in.`,
      );
  }
  return lines;
}

/** "Make speech" inside a sentence, with a name kept as it is ("API keys"). */
function inside(label: string) {
  return /^.\p{Lu}/u.test(label)
    ? label
    : label.charAt(0).toLowerCase() + label.slice(1);
}

/** The first three labels as part of a sentence, and how it goes on when there are more. */
function some(items: PlanPermission[], word: 'and' | 'or', rest: string) {
  const labels = items.slice(0, 3).map((item) => inside(item.label));
  if (items.length > 3) return `${labels.join(', ')}, ${word} ${rest}`;
  return labels.length > 1
    ? `${labels.slice(0, -1).join(', ')} ${word} ${labels[labels.length - 1]}`
    : (labels[0] ?? '');
}

function sentence(text: string) {
  return text ? `${text.charAt(0).toUpperCase()}${text.slice(1)}.` : '';
}

/** Whether looking things up can ask for less. With no permission just for reading, and no use of credits ticked,
 * the sign-in asks for them all: staying signed in, or who you are, reads nothing. */
function splits(permissions: PlanPermission[], spends: string[]) {
  return permissions.some(
    (item) => item.kind === 'reads' || spends.includes(item.name),
  );
}

/** What the app will and won't do with each choice, from its reviewed way's permissions when it has them. */
function accessChoices(plan: InstallPlan, name: string, spends: string[]) {
  const { permissions = [], makes } = plan.consent;
  const reads = permissions.filter(
    (item) => item.kind === 'reads' || spends.includes(item.name),
  );
  const onlyReads = permissions.filter((item) => item.kind === 'reads');
  const paid = permissions.filter((item) => item.kind === 'spends');
  // What uses credits first: it is usually what the app is for.
  const changes = permissions.filter((item) => item.kind === 'changes');
  const more = [...paid, ...changes];
  const cannot = more.filter((item) => !spends.includes(item.name));
  const ticked = paid.filter((item) => spends.includes(item.name));
  return [
    [
      true,
      makes && ticked.length ? 'Make things' : 'Look things up',
      permissions.length
        ? [
            sentence(
              some(makes ? [...ticked, ...onlyReads] : reads, 'and', 'more'),
            ) || 'Reads and searches.',
            !splits(permissions, spends)
              ? `${name}’s sign-in can’t be for reading only, so Row-Bot keeps changes off.`
              : cannot.length
                ? `It can’t ${some(cannot, 'or', 'make other changes')}.`
                : '',
          ]
            .filter(Boolean)
            .join(' ')
        : `Reads and searches. Where ${name} offers it, Row-Bot asks it for read access only.`,
    ],
    [
      false,
      makes
        ? 'Make things and change your account'
        : 'Look things up and make changes',
      [
        makes && changes.length
          ? `Also ${some(changes, 'and', 'more')}.`
          : sentence(some(more, 'and', 'more')),
        'Changes need approval.',
        paid.length
          ? `Using your ${name} credits asks the first time in each chat.`
          : '',
      ]
        .filter(Boolean)
        .join(' '),
    ],
  ] as const;
}

const KINDS = {
  reads: '',
  changes: 'Makes changes',
  spends: 'Uses your credits',
  account: '',
} as const;

/** What the sign-in asks the service for, in its reviewed way's words. Looking things up leaves out what uses credits unless it is ticked. */
function SignInAsks({
  permissions,
  name,
  makes,
  readOnly,
  busy,
  spends,
  onSpends,
}: {
  permissions: PlanPermission[];
  name: string;
  makes: boolean;
  readOnly: boolean;
  busy: boolean;
  spends: string[];
  onSpends: (names: string[]) => void;
}) {
  if (!permissions.length) return null;
  const paid = permissions.filter((item) => item.kind === 'spends');
  const all = !readOnly || !splits(permissions, spends);
  const asked = permissions.filter(
    (item) =>
      all ||
      item.kind === 'reads' ||
      item.kind === 'account' ||
      spends.includes(item.name),
  );
  return (
    <>
      {readOnly && paid.length > 0 && (
        <fieldset className="access-presets">
          <legend>
            {makes ? 'Using your' : 'Also allow, using your'} {name} credits
          </legend>
          {paid.map((item) => (
            <label key={item.name} className="access-spend">
              <input
                type="checkbox"
                checked={spends.includes(item.name)}
                disabled={busy}
                onChange={(event) =>
                  onSpends(
                    event.target.checked
                      ? [...spends, item.name]
                      : spends.filter((other) => other !== item.name),
                  )
                }
              />
              {item.label}
            </label>
          ))}
        </fieldset>
      )}
      {readOnly && spends.length > 0 && (
        <p className="settings-help">
          Row-Bot asks you the first time it uses your credits in each chat, and
          every time if that also changes something or it can’t tell.
        </p>
      )}
      <Disclosure
        summary={`What Row-Bot asks ${name} for`}
        meta={String(asked.length)}
      >
        <ul className="access-tools">
          {asked.map((item) => (
            <li key={item.name}>
              <strong>{item.label}</strong>
              {KINDS[item.kind] && <small>{KINDS[item.kind]}</small>}
            </li>
          ))}
        </ul>
      </Disclosure>
    </>
  );
}

/** One consent per intent: what will happen, then the safety promises once. */
export function ConsentSheet({
  control,
  name,
  cleanupOffered,
}: {
  control: PlanControl;
  name: string;
  cleanupOffered: boolean;
}) {
  const { consent, busy } = control;
  const place = usePlace();
  // No longer kept up: its button and title say what the person is choosing.
  const warning = consent?.consent.warning;
  const verb = !consent
    ? ''
    : warning
      ? 'Install anyway'
      : (VERBS[consent.intent] ?? (control.label || 'Continue'));
  const remove = consent?.intent === 'remove';
  const title = warning
    ? `Install ${name} anyway?`
    : consent
      ? VERBS[consent.intent]
        ? `${verb} ${consent.intent === 'sign_in' ? 'to ' : ''}${name}`
        : verb
      : '';
  return (
    <ModalTask
      open={Boolean(consent)}
      onOpenChange={(open) => {
        if (!open) control.dismissConsent();
      }}
      title={title}
      description={
        remove
          ? `Row-Bot stops using it and removes it from ${place.noun}.`
          : "Here's what happens next."
      }
    >
      {consent && (
        <div className="stack">
          {warning && <StatusLine tone="warning">{warning}</StatusLine>}
          {!consent.supported ? (
            <p role="alert">{consent.unsupported_reason}</p>
          ) : (
            <ul className="app-facts">
              {facts(consent, name, place).map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
          {consent.supported && asksAccess(consent) && (
            <fieldset className="access-presets">
              <legend>What can {name} do?</legend>
              {accessChoices(consent, name, control.spends).map(
                ([value, label, description]) => (
                  <label
                    key={label}
                    className="access-preset"
                    data-selected={control.readOnly === value}
                  >
                    <input
                      type="radio"
                      name="consent-access"
                      checked={control.readOnly === value}
                      disabled={busy}
                      onChange={() => control.setReadOnly(value)}
                    />
                    <span>
                      <strong>{label}</strong>
                      <small>{description}</small>
                    </span>
                  </label>
                ),
              )}
            </fieldset>
          )}
          {consent.supported && asksAccess(consent) && (
            <SignInAsks
              permissions={consent.consent.permissions ?? []}
              name={name}
              makes={Boolean(consent.consent.makes)}
              readOnly={control.readOnly}
              busy={busy}
              spends={control.spends}
              onSpends={control.setSpends}
            />
          )}
          {consent.supported &&
            Boolean(consent.consent.signed_in?.allowed.length) && (
              <Disclosure
                summary="Allowed when you signed in"
                meta={String(consent.consent.signed_in!.allowed.length)}
              >
                <ul className="access-tools">
                  {consent.consent.signed_in!.allowed.map((item) => (
                    <li key={item.name}>
                      <strong>{item.label}</strong>
                    </li>
                  ))}
                </ul>
              </Disclosure>
            )}
          {remove && cleanupOffered && (
            <Field label="Also delete saved keys and data" layout="row">
              <Toggle
                label="Also delete saved keys and data"
                checked={consent.consent.cleanup}
                disabled={busy}
                onChange={(event) =>
                  void control.review('remove', '', event.target.checked)
                }
              />
            </Field>
          )}
          {!remove && consent.supported && (
            <Disclosure summary="How Row-Bot keeps this safe">
              <ul className="app-facts">
                {safe(place).map((line) => (
                  <li key={line}>
                    <ShieldCheck size={14} aria-hidden /> {line}
                  </li>
                ))}
              </ul>
            </Disclosure>
          )}
          {control.error && <p role="alert">{control.error}</p>}
          <div className="app-dialog-actions">
            <Button
              data-initial-focus={remove || undefined}
              onClick={control.dismissConsent}
            >
              Cancel
            </Button>
            {consent.supported && (
              <Button
                data-initial-focus={!remove || undefined}
                variant={remove ? 'danger' : warning ? 'secondary' : 'primary'}
                disabled={busy}
                onClick={() => void control.confirm()}
              >
                {verb}
              </Button>
            )}
          </div>
        </div>
      )}
    </ModalTask>
  );
}
