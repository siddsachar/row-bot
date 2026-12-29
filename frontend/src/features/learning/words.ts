/**
 * Learning's words and numbers, one name per thing (designs/learning-ux.md, "Words").
 * Never shown: self-improvement, RSI, candidate, adapter, LoRA, eval, audit, cron.
 */
import type {
  LearningChangeView,
  LearningCommand,
  LearningHardware,
  LearningKindState,
  LearningOvernight,
  LearningSnapshot,
  LearningTradeOff,
} from '../../api/types';

export type TeachCategory = NonNullable<LearningCommand['category']>;

export const TEACH_CATEGORIES: { value: TeachCategory; label: string }[] = [
  { value: 'wrong_answer', label: 'Wrong answer' },
  { value: 'wrong_tool_or_step', label: 'Wrong tool or step' },
  { value: 'ignored_instructions', label: 'Ignored my instructions' },
  { value: 'other', label: 'Other' },
];

/** 2,000,000 → "2M", 240,000 → "240K", 1,100,000 → "1.1M". */
export function tokenWords(count: number): string {
  const value = Math.max(0, Math.round(count));
  const short = (amount: number, unit: string) =>
    `${Number.isInteger(amount) ? amount : amount.toFixed(1).replace(/\.0$/, '')}${unit}`;
  if (value >= 1_000_000) return short(Math.round(value / 100_000) / 10, 'M');
  if (value >= 1_000) return short(Math.round(value / 1_000), 'K');
  return String(value);
}

/** 4,570,000,000 → "4.6 GB", 43,700,000 → "44 MB" (number and unit kept together). */
export function sizeWords(bytes: number): string {
  const value = Math.max(0, bytes);
  if (value >= 1_000_000_000) {
    const amount = value / 1_000_000_000;
    return `${amount >= 100 ? Math.round(amount) : amount.toFixed(1).replace(/\.0$/, '')}\u00a0GB`;
  }
  if (value >= 1_000_000)
    return `${Math.max(1, Math.round(value / 1_000_000))}\u00a0MB`;
  if (value >= 1_000)
    return `${Math.max(1, Math.round(value / 1_000))}\u00a0KB`;
  return value === 1 ? '1\u00a0byte' : `${value}\u00a0bytes`;
}

/** Of the learning data's size: the pictures kept from browser and computer use, and their limit. */
export function pictureWords(data: LearningSnapshot['data']): string {
  if (data.picture_bytes <= 0) return '';
  return `, including ${sizeWords(data.picture_bytes)} of browser and computer pictures (up to ${sizeWords(data.picture_cap_bytes)}; the oldest go first)`;
}

/** The monthly limit's fixed choices; beside them a custom amount, no limit (null) and no model calls (0). */
export const LIMIT_CHOICES = [
  500_000, 1_000_000, 2_000_000, 5_000_000, 10_000_000, 20_000_000, 50_000_000,
];

/** A custom amount, in millions of tokens (Row-Bot saves up to 1,000M). */
export const CUSTOM_LIMIT_MILLIONS = { min: 0.1, max: 1_000 };

/** The limit's menu value: a choice, "0", "none" (no limit) or "custom" (any other saved amount). */
export function limitChoice(limit: number | null): string {
  if (limit === null) return 'none';
  return limit === 0 || LIMIT_CHOICES.includes(limit)
    ? String(limit)
    : 'custom';
}

export function limitOptions() {
  return [
    ...LIMIT_CHOICES.map((value) => ({
      value: String(value),
      label: `${tokenWords(value)} tokens`,
    })),
    { value: 'custom', label: 'Custom amount…' },
    { value: 'none', label: 'No limit' },
    { value: '0', label: 'No model calls' },
  ];
}

/** 75,000,000 → "75", 2,500,000 → "2.5": an amount as the custom field shows it, in millions. */
export function millionsText(tokens: number): string {
  return String(Math.round(tokens / 100_000) / 10);
}

/** "75" → 75,000,000 tokens, "2.5" → 2,500,000 (to the nearest 0.1M); null when it isn't an amount in bounds. */
export function customLimit(text: string): number | null {
  const typed = text.trim().replace(/m$/i, '').trim();
  const millions = Math.round(Number(typed) * 10) / 10;
  if (!typed || !Number.isFinite(millions)) return null;
  if (
    millions < CUSTOM_LIMIT_MILLIONS.min ||
    millions > CUSTOM_LIMIT_MILLIONS.max
  )
    return null;
  return Math.round(millions * 10) * 100_000;
}

/** "240K of 2M tokens this month"; with no limit "3M tokens this month (no limit)": what was used always shows. */
export function spendingWords(
  spending: Pick<LearningSnapshot['spending'], 'used_tokens' | 'limit_tokens'>,
  when = 'this month',
): string {
  const used = tokenWords(spending.used_tokens);
  if (spending.limit_tokens === 0) return `${used} tokens ${when}`;
  return spending.limit_tokens === null
    ? `${used} tokens ${when} (no limit)`
    : `${used} of ${tokenWords(spending.limit_tokens)} tokens ${when}`;
}

/**
 * "About 2 tests of a change": a change's test takes about 1M tokens (about 32 runs at
 * 32K, `spending.RUN_TOKENS`; a test sizes itself to what the month has left, FL1). With
 * experimental learning on, a fifth is kept for comparing methods (O178, O195).
 */
function limitMeaning(limit: number | null, comparing = false): string {
  if (limit === null)
    return `No monthly cap: nothing limits Learning's spending${comparing ? ', comparing methods included' : ''}. What it spends still shows each month. Local models don't count.`;
  if (limit <= 0)
    return 'Learning calls no cloud models, Ollama’s included. Models on your own computers still work.';
  const tests = Math.floor((comparing ? limit * 0.8 : limit) / 1_000_000);
  const buys =
    tests < 1
      ? 'Enough for a small test of a change.'
      : `About ${tests} ${tests === 1 ? 'test' : 'tests'} of a change.`;
  return `${buys}${comparing ? ' A fifth of it is kept for comparing methods.' : ''} Local models don't count.`;
}

/** What Learning calls and what a limit buys, in one hint: Settings › Learning and the setup sheet both say this. */
export function limitHint(
  spending: Pick<LearningSnapshot['spending'], 'model_name' | 'model_local'>,
  limit: number | null,
  comparing = false,
): string {
  const meaning = limitMeaning(limit, comparing);
  // At 0 a default model that counts isn't used at all.
  if (limit !== null && limit <= 0 && !spending.model_local) return meaning;
  const model = spending.model_name
    ? `${spending.model_name} (your default model)`
    : 'your default model';
  return `Learning uses ${model} to find and test improvements. ${meaning}`;
}

/**
 * O112: when the card's free memory can't hold its own tier's model, why Row-Bot recommends a
 * smaller one ("Your graphics card has about 12 GB free now…, so Row-Bot recommends Qwen3.5 9B"),
 * or '' when it recommends the card's own.
 */
export function roomWords(hardware: LearningHardware): string {
  const recommended = hardware.recommended;
  const tier = hardware.tier;
  if (!recommended || !tier || recommended.id === tier.id) return '';
  const model = hardware.starting_models[0]?.name ?? 'a smaller model';
  const free = hardware.card_free_gb ?? 0;
  const larger = tier.card_need_gb
    ? ` Larger models need about ${Math.ceil(tier.card_need_gb)} GB free on it.`
    : '';
  return `Your graphics card has about ${Math.floor(free)} GB free now (your display and other apps use the rest), so Row-Bot recommends ${model}.${larger}`;
}

/** "1:00 AM" (the reader's own clock), as Dream Cycle's hours show. */
export function hourWords(hour: number): string {
  return new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(2000, 0, 1, hour));
}

export function quietHoursWords(start: number, end: number): string {
  return `${hourWords(start)}–${hourWords(end)}`;
}

/** "1 Nov" for a local ISO date. */
export function dayWords(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  if (!year || !month || !day) return isoDate;
  return new Intl.DateTimeFormat(undefined, {
    day: 'numeric',
    month: 'short',
  }).format(new Date(year, month - 1, day));
}

export function plural(count: number, one: string, many = `${one}s`) {
  return `${count.toLocaleString()} ${count === 1 ? one : many}`;
}

/** "about 40 min left", "about 1 h 40 min left", "less than a minute left". */
export function timeLeftWords(seconds: number): string {
  const minutes = Math.round(Math.max(0, seconds) / 60);
  if (minutes < 1) return 'less than a minute left';
  if (minutes < 60) return `about ${minutes} min left`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `about ${hours} h ${rest} min left` : `about ${hours} h left`;
}

/** "step 340 of 1,000" (or "step 340" while the plan isn't known). */
export function stepWords(step: number, total: number | null | undefined) {
  return total
    ? `step ${step.toLocaleString()} of ${total.toLocaleString()}`
    : `step ${step.toLocaleString()}`;
}

/** Why training stopped, and the way out (designs/learning-ux.md §9). */
export const TRAINING_FAILURES: Record<
  string,
  { text: string; action: string }
> = {
  out_of_gpu_memory: {
    text: 'Training stopped: not enough GPU memory. A smaller starting model or shorter tasks fit. Earlier versions are kept.',
    action: 'Use recommended settings',
  },
  out_of_disk: {
    text: 'Training stopped: there isn’t enough free disk space to save its progress. Free some space, then try again.',
    action: 'Try again',
  },
  data_unreadable: {
    text: 'Training stopped: Row-Bot couldn’t read the examples it prepared. Trying again prepares them afresh.',
    action: 'Try again',
  },
  cannot_resume: {
    text: 'Training stopped: it couldn’t continue from its saved steps. Trying again starts it afresh.',
    action: 'Try again',
  },
  engine_error: {
    text: 'Training stopped: something went wrong in the training engine. Earlier versions are kept.',
    action: 'Try again',
  },
};

/** Where the personal model's download comes from, and what is switched off (E14, AGENTS.md). */
export const ENGINE_SOURCES =
  'From PyPI, PyTorch, Hugging Face and GitHub (llama.cpp).';
export const ENGINE_TELEMETRY =
  'The training engine’s own usage reporting is switched off.';

/** "3.1 of 6.8 GB": both in the total's unit, so the two numbers compare at a glance. */
export function progressWords(done: number, total: number): string {
  const whole = Math.max(0, total);
  const part = Math.min(Math.max(0, done), whole);
  const unit = whole >= 1_000_000_000 ? 1_000_000_000 : 1_000_000;
  const name = unit === 1_000_000_000 ? 'GB' : 'MB';
  const show = (value: number) =>
    unit === 1_000_000_000
      ? (value / unit).toFixed(1).replace(/\.0$/, '')
      : String(Math.round(value / unit));
  return `${show(part)} of ${show(whole)}\u00a0${name}`;
}

/** "45%": whole percent, never 100% before the last byte. */
export function percentWords(done: number, total: number): string {
  if (!total) return '0%';
  const share = Math.floor((Math.max(0, done) / total) * 100);
  return `${Math.min(done >= total ? 100 : 99, share)}%`;
}

/** Where a personal model runs ("Runs in", designs/learning-ux.md §5). */
export const RUNTIME_NAMES: Record<string, string> = {
  row_bot: 'Row-Bot',
  ollama: 'Ollama',
  lmstudio: 'LM Studio',
  llama_cpp: 'llama.cpp server',
  vllm: 'vLLM',
};

export function runtimeName(runtime: string | null | undefined) {
  return RUNTIME_NAMES[runtime ?? 'ollama'] ?? 'Ollama';
}

/** Preparing a version to run: what each of its three steps does. */
export const EXPORT_STEPS: Record<string, { number: number; text: string }> = {
  merge: {
    number: 1,
    text: 'Combining what it learned with its starting model',
  },
  convert: { number: 2, text: 'Building a ready-to-run file' },
  quantize: { number: 3, text: 'Making the file smaller to run' },
};

/** Why a version couldn't be prepared or couldn't start (designs/learning-ux.md §9). */
export const VERSION_FAILURES: Record<string, string> = {
  download_failed:
    'Its file couldn’t be downloaded from Hugging Face. It stays there until it’s downloaded, so trying again carries on.',
  not_enough_disk: 'There isn’t enough free disk space to prepare it.',
  adapter_missing:
    'The files its training made are missing, so it can’t be prepared.',
  engine_missing: 'The training engine or starting model is missing.',
  tools_missing:
    'The training engine needs an update before it can prepare it.',
  export_failed: 'Something went wrong while preparing it.',
  not_installed: 'Ollama isn’t installed on this computer.',
  not_running: 'Ollama isn’t running. Start it, then try again.',
  not_local: 'Ollama is set up on another computer; personal models stay here.',
  create_failed: 'Ollama couldn’t load its file.',
  not_loaded: 'It isn’t loaded there yet.',
  probe_failed: 'It loaded, but didn’t pass Row-Bot’s check.',
  tool_turn_failed:
    'It started, but couldn’t finish a short task that uses a tool.',
  server_missing:
    'Row-Bot needs one more part of the training engine to run it.',
  server_unavailable:
    'Row-Bot can run it only on a computer with an NVIDIA graphics card.',
  server_failed: 'Row-Bot’s runner stopped while starting it.',
  load_failed:
    'It didn’t load. The graphics card may not have enough free memory.',
};

/** "Needs more examples · 46 of 100 so far". */
export function examplesWords(count: number, needed: number) {
  return `${count.toLocaleString()} of ${needed.toLocaleString()} so far`;
}

/** Kinds of work (learning/kinds.py): the four the personal model can be used for. */
export const KINDS_OF_WORK: { value: KindOfWork; label: string }[] = [
  { value: 'document_lookups', label: 'Document lookups' },
  { value: 'structured_transforms', label: 'Structured transforms' },
  { value: 'small_coding', label: 'Small coding tasks' },
  { value: 'tool_workflows', label: 'Tool workflows' },
];
export type KindOfWork = NonNullable<LearningCommand['kind']>;

export function kindLabel(kind: string | null | undefined) {
  if (kind === 'own_work') return 'Your own work';
  return KINDS_OF_WORK.find((item) => item.value === kind)?.label ?? 'Other';
}

/** "document lookups", inside a sentence. */
export function kindPhrase(kind: string | null | undefined) {
  const label = kindLabel(kind);
  return label.charAt(0).toLowerCase() + label.slice(1);
}

/** A row of the versions table: the new version against its baseline. */
export const VERDICT_WORDS: Record<string, string> = {
  better: 'Better',
  same: 'No clear difference',
  worse: 'Worse',
  too_few: 'Too few tasks to tell',
};

/** "3 s" / "1 min 5 s": time per task. */
export function secondsWords(seconds: number | null | undefined) {
  if (seconds == null) return '–';
  const value = Math.max(0, seconds);
  if (value < 10) return `${value.toFixed(1).replace(/\.0$/, '')}\u00a0s`;
  if (value < 60) return `${Math.round(value)}\u00a0s`;
  const minutes = Math.floor(value / 60);
  const rest = Math.round(value % 60);
  return rest ? `${minutes}\u00a0min ${rest}\u00a0s` : `${minutes}\u00a0min`;
}

/** Why the main model wasn't in a comparison. */
export const MAIN_UNAVAILABLE: Record<string, string> = {
  no_main_model:
    'Your main model wasn’t compared: choose a default model in Settings › Models.',
  sign_in_unsupported:
    'Your main model wasn’t compared: Row-Bot can’t use its sign-in for tests yet.',
  main_failed:
    'Your main model wasn’t compared: it couldn’t run the test tasks here. Check it works in a chat, then Compare again.',
  limit:
    'Your main model wasn’t compared: what is left of this month’s Learning limit couldn’t cover its runs. The new version was compared with its starting model, on this computer.',
};

/** 26 s against 7.7 s → "about 3×"; 12 s against 7.5 s → "about 1.6×". */
function speedWords(slower: number, faster: number) {
  const ratio = slower / faster;
  return `about ${ratio >= 2 ? Math.round(ratio) : ratio.toFixed(1)}×`;
}

/**
 * L-10: an offer where the main model did better says so, with both scores and what the version
 * gives in return (only what the comparison measured): "Your main model passed 24 of 24
 * document lookups; v1 passed 15. v1 is about 3× faster."
 */
export function tradeOffWords(trade: LearningTradeOff, version: number) {
  const name = `v${version}`;
  const of =
    trade.new_counted === trade.main_counted ? '' : ` of ${trade.new_counted}`;
  const scores = `Your main model passed ${trade.main_passed} of ${trade.main_counted} ${kindPhrase(trade.kind)}; ${name} passed ${trade.new_passed}${of}.`;
  const gains: string[] = [];
  if (
    trade.gains.includes('faster') &&
    trade.main_seconds_per_task &&
    trade.new_seconds_per_task
  )
    gains.push(
      `is ${speedWords(trade.main_seconds_per_task, trade.new_seconds_per_task)} faster`,
    );
  if (trade.gains.includes('on_this_computer'))
    gains.push('runs on this computer');
  return gains.length ? `${scores} ${name} ${gains.join(' and ')}.` : scores;
}

/** Why the personal model's download stopped (designs/learning-ux.md §9). */
export const DOWNLOAD_FAILURES: Record<string, string> = {
  network:
    'The download stopped: Row-Bot couldn’t reach the download server. Check the internet connection, then try again.',
  mismatch:
    'The download stopped: a file didn’t match the one Row-Bot expects, so it wasn’t used. Try again.',
  refused:
    'The download stopped: the download server refused it. Try again later.',
  install_failed: 'The training engine couldn’t be installed. Try again.',
  check_failed:
    'The training engine was installed but didn’t start. Try again; if it happens again, remove it in Learning settings and download it afresh.',
  no_cuda:
    'The training engine couldn’t use the graphics card. Update your NVIDIA driver, then try again.',
};

/** What a tier's training needs of the computer's memory, measured (O105). */
export function memoryNeedWords(gb: number | null | undefined): string {
  return gb
    ? `Training needs about ${gb} GB of this computer’s memory free (RAM and virtual memory).`
    : '';
}

/** How to give training more memory on this system (O105): never "close Row-Bot". */
export function memoryAdvice(system: string | null | undefined): string {
  if (system === 'windows')
    return 'Raise Windows’ virtual memory (Advanced system settings › Performance › Virtual memory), then check again.';
  if (system === 'linux') return 'Add swap space or RAM, then check again.';
  return 'Add RAM, then check again.';
}

/** "once", "twice", "3 times". */
export function timesWords(count: number): string {
  if (count === 1) return 'once';
  if (count === 2) return 'twice';
  return `${count.toLocaleString()} times`;
}

/**
 * "Next look tonight at 1:00 AM" within the next day, else "Next look Fri 1:00 AM"
 * (designs/learning-ux.md §3); quiet hours in the day say "today" or "tomorrow" (FL10).
 * "Tonight" is only the coming night: once tonight's look has run, tomorrow evening's is
 * "tomorrow at 9:00 PM". Never a time already past: then it looks once Row-Bot is free.
 */
export function nextLookWords(iso: string, now: Date = new Date()): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return '';
  if (when.getTime() <= now.getTime() + 60_000)
    return 'Looks for things to improve once Row-Bot is free';
  const time = new Intl.DateTimeFormat(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(when);
  if (when.getTime() - now.getTime() <= 24 * 3_600_000) {
    const hour = when.getHours();
    const today = when.toDateString() === now.toDateString();
    const nextDay = new Date(now);
    nextDay.setDate(nextDay.getDate() + 1);
    const tonight =
      (hour >= 18 && today) ||
      (hour < 6 &&
        (today ||
          (when.toDateString() === nextDay.toDateString() &&
            now.getHours() >= 6)));
    if (tonight) return `Next look tonight at ${time}`;
    return `Next look ${today ? 'today' : 'tomorrow'} at ${time}`;
  }
  const day = new Intl.DateTimeFormat(undefined, { weekday: 'short' }).format(
    when,
  );
  return `Next look ${day} ${time}`;
}

export type OvernightLine = { text: string; tone?: 'warning' };

/** Last night's look for things to improve, as Overnight lines (designs §3, §9). */
export function overnightLines(night: LearningOvernight): OvernightLine[] {
  switch (night.state) {
    case 'claude_plan':
      return [
        {
          text: 'Learning’s improvement work needs a model other than your Claude plan. Choose another default model in Settings › Models.',
          tone: 'warning',
        },
      ];
    case 'no_model':
      return [
        {
          text: 'Choose a default model in Settings › Models so Learning can look for things to improve.',
          tone: 'warning',
        },
      ];
    case 'limit':
      return [
        {
          text: 'Didn’t look for things to improve: this month’s limit was reached.',
        },
      ];
    case 'unavailable':
      return [
        {
          text: 'Couldn’t look for things to improve: the model wasn’t available. Trying again tonight.',
        },
      ];
    case 'failed':
      return [
        {
          text: 'Couldn’t look for things to improve. Trying again tonight.',
        },
      ];
    case 'nothing':
      return [
        { text: 'Looked for things to improve: nothing new.' },
        ...practiceLines(night),
        ...methodLines(night),
      ];
    default:
      break;
  }
  const lines: OvernightLine[] = [];
  if (night.found === 0) {
    lines.push({ text: 'Looked for things to improve: nothing new.' });
  } else {
    lines.push({
      text: `Found ${plural(night.found, 'thing')} to improve · ${
        night.drafted
          ? `drafted ${night.drafted.toLocaleString()}`
          : 'nothing drafted'
      }`,
    });
  }
  if (night.needs_examples)
    lines.push({
      text: `${plural(night.needs_examples, 'kind of work')} ${
        night.needs_examples === 1 ? 'needs' : 'need'
      } more examples`,
    });
  if (night.looks_like_bug)
    lines.push({
      text:
        night.looks_like_bug === 1
          ? '1 of them looks like a bug in Row-Bot itself'
          : `${night.looks_like_bug} of them look like bugs in Row-Bot itself`,
    });
  if (night.left_out)
    lines.push({
      text: `Left out ${plural(night.left_out, 'idea')}: Learning needs your feedback first, and never adds addresses, links, passwords or permissions`,
    });
  lines.push(...practiceLines(night));
  if (night.tested)
    lines.push({
      text: `Tested ${plural(night.tested, 'idea')}: ${
        [
          night.ready ? `${night.ready.toLocaleString()} ready` : '',
          night.not_better
            ? `${night.not_better.toLocaleString()} not better`
            : '',
        ]
          .filter(Boolean)
          .join(', ') || 'none ready'
      }`,
    });
  if (night.tests_state === 'limit')
    lines.push({
      text: 'Testing stopped at this month’s limit; the rest wait for next month.',
    });
  else if (night.tests_state === 'failed')
    lines.push({ text: 'Couldn’t finish testing. Trying again tonight.' });
  if (night.state === 'stopped' || night.tests_state === 'stopped')
    lines.push({
      text: 'Stopped when you came back to Row-Bot; it carries on when you’re away.',
    });
  return [...lines, ...methodLines(night)];
}

/** What a practice task of each kind of work is called inside "Practised 12 … tasks it made up". */
const PRACTICE_NOUNS: Record<string, string> = {
  document_lookups: 'document',
  structured_transforms: 'data',
  small_coding: 'coding',
  tool_workflows: 'app',
};

/** The night's practice (designs §3, L4b): "Practised 40 document tasks it made up: 33 passed". */
function practiceLines(night: LearningOvernight): OvernightLine[] {
  const lines: OvernightLine[] = [];
  const ran = night.practised ?? 0;
  if (ran > 0) {
    const noun = night.practice_kind ? PRACTICE_NOUNS[night.practice_kind] : '';
    lines.push({
      text: `Practised ${plural(ran, noun ? `${noun} task` : 'task')} it made up: ${(
        night.practised_passed ?? 0
      ).toLocaleString()} passed`,
    });
  }
  if (night.practice_needs_container)
    lines.push({
      text: 'Coding practice needs Docker or Podman, so none was made.',
    });
  return lines;
}

/** The night's comparison of learning methods (designs §9): a switch is shown with its Undo apart. */
function methodLines(night: LearningOvernight): OvernightLine[] {
  if (night.method === 'kept' && night.method_version)
    return [
      {
        text: `Tried a new way of learning; it wasn’t better. Kept method v${night.method_version}.`,
      },
    ];
  return [];
}

export const CHANGE_NAMES: Record<LearningChangeView['change'], string> = {
  lesson: 'Lesson',
  way_of_working: 'Way of working',
  skill: 'Skill',
};

/** The issue's "Why" in plain words, counts only (designs §4): never anyone's words. */
export function whyWords(change: LearningChangeView): string {
  const { why } = change;
  const parts: string[] = [];
  const kept = why.held_back
    ? ` (${why.held_back.toLocaleString()} kept back to test the change)`
    : '';
  if (why.corrections)
    parts.push(`you corrected Row-Bot ${timesWords(why.corrections)}${kept}`);
  if (why.stops) parts.push(`you stopped it ${timesWords(why.stops)}`);
  if (why.retries)
    parts.push(`you asked it to try again ${timesWords(why.retries)}`);
  if (why.denials)
    parts.push(
      `you turned down an action it asked to take ${timesWords(why.denials)}`,
    );
  if (why.failures) parts.push(`a step failed ${timesWords(why.failures)}`);
  const what = parts.length
    ? parts.length === 1
      ? parts[0]
      : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
    : 'something went wrong';
  // What Learning saw when it drafted the change: later chats like them aren't in the counts, and it says so.
  const where =
    change.kind === 'other'
      ? `Drafted after ${plural(why.chats, 'chat')}`
      : `Drafted after ${plural(why.chats, 'chat')} about ${kindPhrase(change.kind)}`;
  const past = why.imported
    ? ` (${why.imported.toLocaleString()} from past chats Learning read)`
    : '';
  return `${where}: ${what}${past}.`;
}

/** "What Row-Bot is learning" beside the personal model's rows (designs §3). */
export const KIND_STATE_WORDS: Record<LearningKindState['state'], string> = {
  testing_change: 'A change waits to be tested',
  needs_examples: 'Needs more examples',
  change_ready: 'A change is ready to review',
  change_in_use: 'Improved · a change in use',
};

/** Where a change stands, on its row (designs §7). */
export const CHANGE_STATE_WORDS: Record<
  'waiting_to_test' | 'testing' | 'edited' | 'ready' | 'in_use' | 'not_used',
  string
> = {
  waiting_to_test: 'Waiting to be tested',
  testing: 'Testing',
  edited: 'Edited: test again',
  ready: 'Ready',
  in_use: 'In use',
  not_used: 'Not used',
};

/**
 * A skill edit whose skill changed since (L-c): after its test, it waits to be tested again on what the
 * skill says now; once in use, Undo would remove the later changes too. Null for any other change.
 */
export function skillChangedWords(change: LearningChangeView): string | null {
  if (!change.skill_changed) return null;
  const skill = change.skill ? `The skill “${change.skill}”` : 'The skill';
  return change.state === 'in_use'
    ? `${skill} changed after this change went in, so Undo would remove those later changes too. Change the skill in Skills instead.`
    : `${skill} changed after this was tested. Test again to try the change on what it says now.`;
}

/** A lesson's state on its row (designs §7). */
export const LESSON_STATUS: Record<
  | 'not_tested'
  | 'testing'
  | 'tested_better'
  | 'tested_not_better'
  | 'in_use'
  | 'off'
  | 'removed',
  { tone: 'neutral' | 'success' | 'info'; label: string }
> = {
  not_tested: { tone: 'neutral', label: 'Not tested' },
  testing: { tone: 'neutral', label: 'Testing' },
  tested_better: { tone: 'info', label: 'Tested: helps' },
  tested_not_better: { tone: 'neutral', label: 'Tested: no help' },
  in_use: { tone: 'success', label: 'In use' },
  off: { tone: 'neutral', label: 'Off' },
  removed: { tone: 'neutral', label: 'Memory removed' },
};

/** Why a change isn't used. */
export const NOT_USED_WORDS: Record<
  NonNullable<LearningChangeView['not_used']>,
  string
> = {
  not_better: 'Not better',
  turned_down: 'Turned down',
  undone: 'Undone',
};

/** What a test found, when the change isn't better (designs §9). */
export const VERDICT_LINES: Record<
  NonNullable<LearningChangeView['test']>['verdict'],
  string
> = {
  better: 'Better on work it hadn’t seen.',
  no_difference: 'No clear difference. Not used.',
  worse: 'Worse on its own kind of work. Not used.',
  worse_elsewhere:
    'Better on its own kind of work but worse on other tasks. Not used.',
  too_few: 'Too small a test to tell. Not used yet.',
};

/**
 * The verdict line under a test's table. The table counts whole tasks, but the verdict reads every
 * try (most tasks run 3 times): when the counts tie, the line says the difference was in the tries.
 * A test of too few chats to tell any difference from chance says so instead (L-a): a gain on one
 * (``too_few``) isn't used yet and waits for more work like it; no gain on one is not used.
 */
export function verdictWords(
  test: NonNullable<LearningChangeView['test']>,
): string {
  const own = test.rows?.[0];
  if (own !== undefined && tooSmallToTell(test))
    return `Too small a test to tell: only ${plural(own.total, 'task')} like it that it hadn’t seen. ${
      test.verdict === 'too_few'
        ? 'Not used yet: it’s tested again as you do more work like it.'
        : 'Not used.'
    }`;
  const tie = own !== undefined && own.without === own.with_change;
  if (tie && test.verdict === 'worse')
    return 'Worse on its own kind of work: as many tasks passed, but they passed less often over repeated tries. Not used.';
  if (tie && test.verdict === 'better')
    return 'Better on work it hadn’t seen: as many tasks passed, but they passed more often over repeated tries.';
  return VERDICT_LINES[test.verdict];
}

function tooSmallToTell(
  test: NonNullable<LearningChangeView['test']>,
): boolean {
  return (
    Boolean(test.too_small) &&
    test.rows?.[0] !== undefined &&
    (test.verdict === 'no_difference' ||
      test.verdict === 'worse' ||
      test.verdict === 'too_few')
  );
}

/**
 * The note after the verdict line ("Testing used 1.6M tokens · Small test, so expect some variation.").
 * When the line already says the test was too small to tell, the note doesn’t say it again.
 */
export function testNoteWords(
  test: NonNullable<LearningChangeView['test']>,
): string {
  return tooSmallToTell(test)
    ? test.note.replace(' · Small test, so expect some variation', '')
    : test.note;
}

/** "Lesson for document lookups", "Way of working for tool workflows · How Row-Bot uses its tools". */
export function changeKindWords(change: LearningChangeView): string {
  const kind = change.kind === 'other' ? 'your work' : kindPhrase(change.kind);
  const name =
    change.change === 'skill'
      ? change.diff
        ? 'Skill edit'
        : 'New skill'
      : CHANGE_NAMES[change.change];
  return `${name} for ${kind}${change.setting ? ` · ${change.setting}` : ''}`;
}

/** Experiment details: the paired difference on its own kind of work, with its interval. */
export function testDetailWords(
  test: NonNullable<LearningChangeView['test']>,
): string {
  const parts = [verdictWords(test)];
  if (test.difference !== null && test.difference !== undefined) {
    const sign = test.difference > 0 ? '+' : '';
    const interval =
      test.low !== null &&
      test.low !== undefined &&
      test.high !== null &&
      test.high !== undefined
        ? ` (95% interval ${test.low} to ${test.high})`
        : '';
    parts.push(
      `On its own kind of work: ${sign}${test.difference} points${interval}, with and without it on the same tasks at the same budget, each task run 1 to 3 times.`,
    );
  }
  if (test.note) parts.push(test.note);
  return parts.join(' ');
}

// ── Training on Hugging Face (C1) ────────────────────────────────────────────

/** "$3.10" (always two decimals: what Hugging Face bills). */
export function moneyWords(dollars: number | null | undefined): string {
  return `$${(dollars ?? 0).toFixed(2)}`;
}

/** "about 1 h 40 min" / "about 25 min" (a quote's time). */
export function durationWords(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `about ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `about ${hours} h ${rest} min` : `about ${hours} h`;
}

export const HF_JOIN_URL = 'https://huggingface.co/join';
export const HF_BILLING_URL = 'https://huggingface.co/settings/billing';
export const HF_CONNECTED_APPS_URL =
  'https://huggingface.co/settings/connected-applications';

/** What Jobs needs, from Hugging Face's own pricing page (checked 26 Oct 2026). */
export const HF_NEEDS =
  'You need a Hugging Face account with credit for Jobs. Hugging Face bills by the minute while a run works. PRO ($9 a month) includes $2 of credit each month, and you can add more in Billing.';

/** What the sign-in lets Row-Bot do (its scopes, in words). */
export const HF_ACCESS =
  'Row-Bot can see your account’s name and whether it can pay for jobs, run training jobs, and make private repositories in your account for them. Nothing else. The sign-in stays in this computer’s keychain.';

/** A Hugging Face run's stage, while it runs. */
export const HF_STAGES: Record<string, string> = {
  setting_up: 'Setting up training on Hugging Face…',
  downloading: 'Hugging Face is downloading the starting model…',
  exporting: 'Building the model file on Hugging Face…',
  uploading: 'Saving the results on Hugging Face…',
  done: 'Finished on Hugging Face.',
};

/** Why a Hugging Face run stopped, and the way out. */
export const HF_FAILURES: Record<string, { text: string; action: string }> = {
  upload_failed: {
    text: 'Couldn’t upload your examples to Hugging Face, so nothing was charged.',
    action: 'Try again',
  },
  not_started: {
    text: 'Hugging Face didn’t start the run, so nothing was charged.',
    action: 'Try again',
  },
  no_credit: {
    text: 'Hugging Face needs credit to run training. Add credit in Billing, then try again.',
    action: 'Try again',
  },
  signed_out: {
    text: 'The Hugging Face sign-in has run out. Sign in again, then try again.',
    action: 'Try again',
  },
  remote_error: {
    text: 'Training on Hugging Face stopped with an error. Earlier versions are kept.',
    action: 'Try again',
  },
};
