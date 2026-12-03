import { useEffect, useRef, useState } from 'react';
import { clientError } from '../../api/errors';
import type {
  LearningPersonalModel,
  LearningSnapshot,
  LearningTraining,
} from '../../api/types';
import { useNotify, useOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import type { LearningAction, LearningIO } from './learning-state';
import { HuggingFaceQuoteSheet } from './HuggingFace';
import {
  durationWords,
  examplesWords,
  HF_FAILURES,
  HF_STAGES,
  moneyWords,
  plural,
  quietHoursWords,
  stepWords,
  timeLeftWords,
  TRAINING_FAILURES,
} from './words';

type Action = {
  label: string;
  action: LearningAction;
  primary?: boolean;
  confirm?: boolean;
};

/** "Hugging Face · $1.20 so far" for a run that has billed time. */
function spentWords(training: LearningTraining) {
  const remote = training.remote;
  return remote && remote.cost_usd > 0
    ? `${moneyWords(remote.cost_usd)} so far`
    : '';
}

/**
 * A run on Hugging Face (C1, designs/learning-ux.md §5, §9): its stage, its steps, what it has cost so far,
 * Cancel; "Checking whether Hugging Face is still training…" when there is no answer (never "Failed" while
 * unknown); the first run waits for its quote's Start (O132).
 */
function remoteView(
  training: LearningTraining,
  snapshot: Pick<LearningSnapshot, 'quiet_hours'> & {
    personal_model?: Pick<LearningPersonalModel, 'hugging_face'>;
  },
): TrainingView | null {
  const run = name(training);
  const Run = capital(run);
  const remote = training.remote;
  const cancel: Action = {
    label: 'Cancel',
    action: 'hf_cancel',
    confirm: true,
  };
  const spent = spentWords(training);
  const progress =
    training.steps_total && training.steps_total > 0
      ? { value: training.step, max: training.steps_total }
      : null;
  const hugging = snapshot.personal_model?.hugging_face;
  switch (training.state) {
    case 'planned':
    case 'waiting': {
      const reason = training.runner.reason;
      const quote = hugging?.quote;
      const price = quote ? `, about ${moneyWords(quote.cost_usd)}` : '';
      if (reason === 'hf_first_run' || !hugging?.runs_confirmed)
        return {
          title: `${Run} on Hugging Face is ready to price.`,
          detail:
            'Your first run asks before it starts: you’ll see the GPU, the time and the price.',
          actions: [
            { label: 'Review and start…', action: 'hf_start', primary: true },
          ],
          announce: `${Run} is ready to price.`,
        };
      if (reason === 'hf_over_cap')
        return {
          title: `${Run} waits: this month’s Hugging Face spending (${moneyWords(hugging?.month_spent_usd)} of ${moneyWords(hugging?.cap_usd)}) leaves too little for it${price}.`,
          detail: 'Raise the monthly cap, or it runs next month.',
          actions: [{ label: 'Start now…', action: 'hf_start' }, cancel],
          announce: `${Run} waits for the monthly cap.`,
        };
      if (reason === 'hf_signed_out')
        return {
          title: `${Run} waits until you sign in to Hugging Face again.`,
          actions: [],
          announce: `${Run} waits for sign-in.`,
        };
      const hours = quietHoursWords(
        snapshot.quiet_hours.window_start,
        snapshot.quiet_hours.window_end,
      );
      return {
        title: `${Run} runs on Hugging Face tonight in quiet hours (${hours})${price}.`,
        detail: 'Within your monthly cap. Or start it now.',
        actions: [{ label: 'Start now…', action: 'hf_start' }],
        announce: `${Run} is planned on Hugging Face.`,
      };
    }
    case 'preparing':
      return {
        title: `Uploading your examples to Hugging Face for ${run}…`,
        detail:
          'To a private dataset in your account. It’s deleted once your model is back here.',
        progress: null,
        actions: [cancel],
        announce: `Starting ${run} on Hugging Face.`,
      };
    case 'unknown_remote':
      return {
        title: 'Checking whether Hugging Face is still training…',
        detail: `Row-Bot hasn’t heard from Hugging Face since its last check. It keeps checking and never starts the run twice.${spent ? ` ${spent}.` : ''}`,
        actions: [
          { label: 'Check now', action: 'hf_check_now', primary: true },
          { label: 'Cancel the job', action: 'hf_cancel', confirm: true },
        ],
        announce: 'Checking whether Hugging Face is still training.',
      };
    case 'running': {
      if (remote?.phase === 'downloading' || remote?.phase === 'downloaded')
        return {
          title: `Downloading ${run}’s results from Hugging Face…`,
          detail: 'Row-Bot checks every file when it arrives.',
          progress: null,
          actions: [],
          announce: `Downloading ${run}.`,
        };
      if (remote?.waiting_for_gpu)
        return {
          title: `Hugging Face is waiting for a free ${remote.gpu_label || 'graphics card'}. No charge while it waits.`,
          detail: `${Run} starts as soon as one is free; cancelling now costs nothing.`,
          progress: null,
          actions: [cancel],
          announce: `Hugging Face is waiting for a free ${remote.gpu_label || 'graphics card'}.`,
        };
      const stage = remote?.stage ?? 'setting_up';
      if (stage === 'training') {
        const share = progress
          ? Math.floor((progress.value / progress.max) * 10) * 10
          : 0;
        return {
          title: `${Run} on Hugging Face · ${stepWords(training.step, training.steps_total)}`,
          detail: [spent, 'Using Row-Bot doesn’t pause it.']
            .filter(Boolean)
            .join(' · '),
          progress,
          actions: [cancel],
          announce: `${Run}: ${share}% done.`,
        };
      }
      return {
        title: HF_STAGES[stage] ?? HF_STAGES.setting_up,
        detail:
          [spent, run === 'training' ? '' : Run].filter(Boolean).join(' · ') ||
          undefined,
        progress: null,
        actions: [cancel],
        announce: HF_STAGES[stage] ?? HF_STAGES.setting_up,
      };
    }
    case 'failed': {
      const failure =
        HF_FAILURES[training.failure ?? 'remote_error'] ??
        HF_FAILURES.remote_error;
      const billed =
        remote && remote.cost_usd > 0
          ? ` It ran for ${durationWords(remote.minutes * 60).replace('about ', '')}: ${moneyWords(remote.cost_usd)}.`
          : '';
      return {
        title: `${failure.text}${billed}`,
        actions: [
          { label: failure.action, action: 'use_recommended', primary: true },
        ],
        announce: `${failure.text.split('. ')[0]}.`,
      };
    }
    default:
      return null;
  }
}

/** What the person sees about the training run: words, progress and the way on. */
export type TrainingView = {
  title: string;
  detail?: string;
  /** Steps done of the plan; `null` while starting (no number yet). */
  progress?: { value: number; max: number } | null;
  actions: Action[];
  /** For the status region: changes only at milestones, never every step. */
  announce: string;
};

const WAITING_FOR: Record<string, string> = {
  chat: 'A chat is running.',
  workflow: 'A workflow is running.',
  indexing: 'Row-Bot is reading documents.',
  dream: 'Dream Cycle is running.',
  in_use: 'You’re using Row-Bot.',
  gpu_busy:
    'Another app is using the graphics card’s memory, such as a local model that’s still loaded.',
  memory_busy:
    'Other apps are using this computer’s memory (RAM and virtual memory). Closing some frees it.',
};

function name(training: LearningTraining) {
  return training.version ? `training v${training.version}` : 'training';
}

function capital(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * The training run in words (designs/learning-ux.md §5, §9): "Training v1 · step 340 of
 * 1,000 · about 40 min left · pauses when you use Row-Bot", "Pausing after this step…",
 * "Training stopped when Row-Bot closed. It can continue from step 600." Never a raw state.
 */
export function trainingView(
  training: LearningTraining,
  snapshot: Pick<LearningSnapshot, 'quiet_hours'> & {
    personal_model?: Pick<LearningPersonalModel, 'examples' | 'version'> &
      Partial<Pick<LearningPersonalModel, 'hugging_face'>>;
  },
): TrainingView | null {
  if (training.where === 'hugging_face') {
    const remote = remoteView(training, snapshot);
    if (remote || training.state !== 'evaluating') return remote;
  }
  const examples = snapshot.personal_model?.examples ?? null;
  const uses = examples?.examples
    ? ` · uses ${plural(examples.examples, 'example')}`
    : '';
  const run = name(training);
  const Run = capital(run);
  const steps = stepWords(training.step, training.steps_total);
  const progress =
    training.steps_total && training.steps_total > 0
      ? { value: training.step, max: training.steps_total }
      : null;
  const hours = quietHoursWords(
    snapshot.quiet_hours.window_start,
    snapshot.quiet_hours.window_end,
  );
  const from = training.checkpoint_step
    ? `It can continue from step ${training.checkpoint_step.toLocaleString()}.`
    : 'It starts again from the beginning.';
  const stop: Action = { label: 'Stop', action: 'stop_training' };
  const trainNow: Action[] = training.can_train_now
    ? [{ label: 'Train now', action: 'train_now', primary: true }]
    : [];
  const recovered =
    training.recovered === 'previous_checkpoint'
      ? 'Its newest saved step couldn’t be read, so it went back to the one before.'
      : training.recovered === 'start_over'
        ? 'No saved step could be read, so it started again from the beginning.'
        : '';
  switch (training.state) {
    case 'preparing':
      return {
        title: `Starting ${run}…`,
        detail: 'It pauses when you use Row-Bot.',
        progress: null,
        actions: [stop],
        announce: `Starting ${run}.`,
      };
    case 'running': {
      const parts = [`${Run}`, steps];
      if (training.seconds_left !== null && training.seconds_left !== undefined)
        parts.push(timeLeftWords(training.seconds_left));
      parts.push('pauses when you use Row-Bot');
      const share = progress
        ? Math.floor((progress.value / progress.max) * 10) * 10
        : 0;
      return {
        title: parts.join(' · '),
        detail: recovered || undefined,
        progress,
        actions: [stop],
        announce: `${Run}: ${share}% done.`,
      };
    }
    case 'pausing':
      return {
        title: 'Pausing after this step…',
        detail: `${Run} · ${steps}`,
        progress,
        actions: [stop],
        announce: 'Pausing training after this step.',
      };
    case 'waiting': {
      const card = training.runner.reason === 'gpu_busy';
      const memory = training.runner.reason === 'memory_busy';
      const title = card
        ? `${Run} starts when the graphics card is free.`
        : memory
          ? `${Run} starts when this computer has the memory free.`
          : `${Run} starts when Row-Bot is free.`;
      return {
        title,
        detail:
          WAITING_FOR[training.runner.reason ?? 'in_use'] ?? WAITING_FOR.in_use,
        actions: [{ label: 'Cancel', action: 'stop_training' }],
        announce: title,
      };
    }
    case 'paused': {
      const ask: Action[] = [
        { label: 'Continue', action: 'continue_training', primary: true },
        { label: 'Discard', action: 'discard_training', confirm: true },
      ];
      if (training.pause_reason === 'app_closed')
        return {
          title: `Training stopped when Row-Bot closed. ${from}`,
          detail: recovered || undefined,
          actions: ask,
          announce: 'Training stopped when Row-Bot closed.',
        };
      if (training.pause_reason === 'worker_stopped')
        return {
          title: `Training stopped unexpectedly. ${from}`,
          detail: recovered || undefined,
          actions: ask,
          announce: 'Training stopped unexpectedly.',
        };
      if (training.pause_reason === 'you')
        return {
          title: `You stopped ${run}. ${from}`,
          detail: recovered || undefined,
          actions: ask,
          announce: `You stopped ${run}.`,
        };
      // L-2: the runner says what it waits for now. Once you're done, that may be the graphics card.
      const room =
        training.runner.state === 'waiting' &&
        (training.runner.reason === 'gpu_busy' ||
          training.runner.reason === 'memory_busy')
          ? training.runner.reason
          : null;
      if (room)
        return {
          title:
            room === 'gpu_busy'
              ? `${Run} paused at ${steps}. It continues when the graphics card is free.`
              : `${Run} paused at ${steps}. It continues when this computer has the memory free.`,
          detail: [WAITING_FOR[room], recovered].filter(Boolean).join(' '),
          progress,
          actions: trainNow,
          announce: `${Run} paused.`,
        };
      const when =
        training.pause_reason === 'learning_paused' ||
        training.pause_reason === 'learning_off'
          ? 'It continues when you resume Learning.'
          : training.resumes === 'when_free'
            ? 'It continues when you’re done.'
            : `It continues tonight in quiet hours (${hours}).`;
      const title =
        training.pause_reason === 'local_gpu'
          ? `${Run} stopped at once so your chat could use the graphics card. It continues from step ${(training.checkpoint_step ?? 0).toLocaleString()}.`
          : training.pause_reason === 'learning_paused'
            ? `${Run} paused at ${steps} because Learning is paused.`
            : `${Run} paused at ${steps} while you use Row-Bot.`;
      return {
        title,
        detail: [when, recovered].filter(Boolean).join(' '),
        progress,
        actions: trainNow,
        announce: `${Run} paused.`,
      };
    }
    case 'failed': {
      const failure =
        TRAINING_FAILURES[training.failure ?? 'engine_error'] ??
        TRAINING_FAILURES.engine_error;
      return {
        title: failure.text,
        actions: [
          { label: failure.action, action: 'use_recommended', primary: true },
        ],
        announce: `${failure.text.split('. ')[0]}.`,
      };
    }
    case 'evaluating':
      // L-7: its version couldn't start, and the next one waits for you (never trained by itself).
      if (training.runner.reason === 'couldnt_start') {
        const name = training.version
          ? `v${training.version}`
          : 'the newest version';
        return {
          title: `The next version waits for you: ${name} couldn’t start.`,
          detail: `Trained the same way, a new version would likely stop at the same check, so Row-Bot doesn’t train one by itself. Try ${name} again, or train a new version now.`,
          actions: training.can_train_now
            ? [{ label: 'Train a new version', action: 'train_now' }]
            : [],
          announce: 'The next version waits for you.',
        };
      }
      // The version's own card says how it is being prepared and made ready.
      if (
        training.version &&
        snapshot.personal_model?.version?.version === training.version
      )
        return null;
      return {
        title: `Trained ${training.version ? `v${training.version}` : 'a new version'} · ${(training.steps_total ?? training.step).toLocaleString()} steps.`,
        detail:
          'Row-Bot prepares it to run next, and asks you before using it.',
        actions: [],
        announce: `Finished ${run}.`,
      };
    case 'planned': {
      const reason = training.runner.reason;
      const title =
        reason === 'train_off'
          ? `${Run} runs only when you choose Train now: Train during quiet hours is off.`
          : reason === 'after_dream'
            ? `${Run} runs tonight in quiet hours, after Dream Cycle${uses}.`
            : reason === 'now'
              ? `${Run} starts in a moment${uses}.`
              : reason === 'gpu_busy'
                ? `${Run} starts when the graphics card is free${uses}.`
                : reason === 'memory_busy'
                  ? `${Run} starts when this computer has the memory free${uses}.`
                  : `${Run} runs tonight in quiet hours (${hours})${uses}.`;
      return {
        title,
        detail:
          reason === 'gpu_busy' || reason === 'memory_busy'
            ? `${WAITING_FOR[reason]} It pauses when you use Row-Bot.`
            : 'It pauses when you use Row-Bot.',
        actions: trainNow,
        announce: `${Run} is planned.`,
      };
    }
    case 'none': {
      const reason = training.runner.reason;
      // L-4: the count is made in the background, never while the view waits for it.
      if (reason === 'counting')
        return {
          title: 'Counting your examples…',
          detail:
            'On a large profile this takes a minute or two. The count shows here when it’s done.',
          actions: [],
          announce: '',
        };
      if (reason === 'no_data' && examples)
        return {
          title: `Needs more examples · ${examplesWords(examples.examples, examples.needed)}`,
          detail: examples.waiting_for_tools
            ? `${plural(examples.waiting_for_tools, 'reply', 'replies')} from your past chats count once you have one chat here that uses a tool, such as a search or a calculation.`
            : `Training starts once Row-Bot has ${plural(examples.needed, 'example')} of your work it can learn from. Keep using Row-Bot; Teach on a reply that went wrong helps too.`,
          actions: [],
          announce: '',
        };
      if (reason === 'no_data')
        return {
          title:
            'Nothing to train yet. Training starts once Row-Bot has enough examples from your work.',
          actions: [],
          announce: '',
        };
      // FL13: trained mostly on one kind of work, a personal model does everything that way.
      if (reason === 'narrow_data')
        return {
          title: examples?.same_start
            ? `Needs more varied examples · ${examples.same_start.toLocaleString()} of ${examples.examples.toLocaleString()} start the same way`
            : 'Needs more varied examples',
          detail:
            'Trained mostly on one kind of work, a personal model learns to do everything that way. Training starts once your examples cover more kinds of work, so keep using Row-Bot for different things.',
          actions: [],
          announce: '',
        };
      // L-5: the examples pass; Train now plans them at once instead of at the runner's next pass.
      if (reason === 'planning')
        return {
          title: examples?.examples
            ? `Getting ${plural(examples.examples, 'example')} ready to train…`
            : 'Getting your examples ready to train…',
          detail:
            'Then it trains tonight in quiet hours, or sooner with Train now.',
          actions: trainNow,
          announce: '',
        };
      if (reason === 'up_to_date') {
        const latest = snapshot.personal_model?.version;
        return {
          title: latest
            ? `v${latest.version} has learned from everything so far.`
            : 'Your personal model has learned from everything so far.',
          detail: `The next version trains once there are enough new examples${examples ? ` (${examples.new_examples.toLocaleString()} so far)` : ''}.`,
          actions: [],
          announce: '',
        };
      }
      return null;
    }
    default:
      return null;
  }
}

/** The training run on the Personal model view, with Stop, Continue, Discard and Train now. */
export function TrainingProgress({
  io,
  snapshot,
}: {
  io: LearningIO;
  snapshot: LearningSnapshot;
}) {
  const notify = useNotify();
  const overlay = useOverlay();
  const [busy, setBusy] = useState(false);
  const [quoteOpen, setQuoteOpen] = useState(false);
  const training = snapshot.training;
  const view = trainingView(training, snapshot);
  // The status region speaks only when the run changes after the view opened (a new state, or
  // another tenth of the way), never on every step and not for what is already on screen.
  const [said, setSaid] = useState('');
  const announced = useRef<string | null>(null);
  const announce = view?.announce ?? '';
  useEffect(() => {
    if (announced.current === null) {
      announced.current = announce;
      return;
    }
    if (announce && announce !== announced.current) {
      announced.current = announce;
      setSaid(announce);
    }
  }, [announce]);
  if (!view) return null;

  async function run(action: LearningAction) {
    setBusy(true);
    try {
      const receipt = await io.run(action, { job_id: training.job_id ?? '' });
      notify(receipt.summary);
    } catch (cause) {
      notify(clientError(cause).message, 'danger');
    } finally {
      setBusy(false);
    }
  }

  function choose(item: Action, opener: HTMLElement | null) {
    if (item.action === 'hf_start') {
      setQuoteOpen(true); // every paid run shows its price first, on this device (D28)
      return;
    }
    if (!item.confirm) {
      void run(item.action);
      return;
    }
    if (item.action === 'hf_cancel') {
      const spent = training.remote?.cost_usd ?? 0;
      overlay.open({
        kind: 'alert',
        title: 'Cancel this run on Hugging Face?',
        description: `Billing stops now${spent > 0 ? ` (${moneyWords(spent)} so far)` : ''}. What it trained so far is lost, and the uploaded examples are deleted from Hugging Face. Earlier versions are kept.`,
        confirmLabel: 'Cancel the run',
        cancelLabel: 'Keep running',
        returnFocusTo: opener,
        onConfirm: () => void run(item.action),
      });
      return;
    }
    overlay.open({
      kind: 'alert',
      title: 'Discard this training run?',
      description: `What it trained so far (${stepWords(training.checkpoint_step ?? training.step, training.steps_total)}) is deleted. Your learning data and earlier versions are kept.`,
      confirmLabel: 'Discard',
      returnFocusTo: opener,
      onConfirm: () => void run(item.action),
    });
  }

  return (
    <section className="monitor-section" aria-label="Training">
      <header className="monitor-section-head">
        <h3>Training</h3>
      </header>
      <div className="learning-training" data-state={training.state}>
        <div className="learning-training-head">
          <div className="learning-training-words">
            <p className="learning-training-title">{view.title}</p>
            {view.detail && <p className="learning-muted">{view.detail}</p>}
          </div>
          {view.actions.length > 0 && (
            <div className="learning-actions-inline">
              {view.actions.map((item) => (
                <Button
                  key={item.action}
                  variant={item.primary ? 'primary' : undefined}
                  className="small"
                  disabled={busy}
                  onClick={(event) => choose(item, event.currentTarget)}
                >
                  {item.label}
                </Button>
              ))}
            </div>
          )}
        </div>
        {view.progress !== undefined && (
          <progress
            aria-label="Training progress"
            max={view.progress?.max}
            value={view.progress?.value}
          />
        )}
      </div>
      <p className="visually-hidden" role="status" aria-live="polite">
        {said}
      </p>
      {training.where === 'hugging_face' && (
        <HuggingFaceQuoteSheet
          open={quoteOpen}
          onOpenChange={setQuoteOpen}
          io={io}
          jobId={training.job_id ?? ''}
          version={training.version ?? null}
        />
      )}
    </section>
  );
}
