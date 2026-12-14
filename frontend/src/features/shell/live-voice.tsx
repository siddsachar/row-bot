/**
 * Live voice in a chat: the mode menu's rows, and the one-time disclosure
 * said before a provider's first use.
 */
import { X } from 'lucide-react';
import type { LiveVoiceProvider } from '../../api/types';
import { Button, IconButton, type MenuAction } from '../../ui/primitives';

export type LiveId = LiveVoiceProvider['id'];
const ACK_KEY = 'row-bot.live-voice.disclosed.';

export function liveVoiceDisclosed(id: LiveId): boolean {
  try {
    return globalThis.localStorage?.getItem(ACK_KEY + id) === '1';
  } catch {
    return false;
  }
}

function remember(id: LiveId) {
  try {
    globalThis.localStorage?.setItem(ACK_KEY + id, '1');
  } catch {
    /* the disclosure shows again next time */
  }
}

function capital(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "a, b and c". */
function listed(items: string[]) {
  return items.length > 1
    ? `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
    : items.join('');
}

/** Everything that goes to the provider, and what it costs, said before Live voice is first used. */
export function liveVoiceDisclosure(
  provider: LiveVoiceProvider,
  incognito = false,
): string {
  // An incognito chat sends no memories (the host builds the context without them).
  const sent = [
    'Your voice',
    'this chat’s recent messages',
    'the agent profile’s name',
    ...(incognito ? [] : ['a few related memories']),
    // A front that sees images is shown the camera or screen while it is shared.
    ...(provider.shares ? ['what you share on camera or screen'] : []),
  ];
  const what = `${listed(sent)} go`;
  return `${what} to ${provider.company} while you talk. ${capital(provider.price)}, from ${provider.company}’s published prices (${provider.price_checked}), billed to your ${provider.company} key.`;
}

/**
 * The Talk menu's Live voice rows: one short line per voice that can start
 * (its price; the disclosure says the rest before first use), and the voices
 * still waiting for a key folded into one "Add a Live voice" row (R28).
 */
export function liveVoiceActions(
  providers: LiveVoiceProvider[],
  choose: (provider: LiveVoiceProvider) => void,
  addKey: () => void,
  disabled: boolean,
): MenuAction[] {
  const ready = providers.filter((provider) => provider.available);
  const keyless = providers.filter((provider) => !provider.available);
  const rows: MenuAction[] = ready.map((provider) => ({
    label: provider.label,
    description: `Live voice · ${provider.price}`,
    disabled,
    onSelect: () => choose(provider),
  }));
  if (keyless.length)
    rows.push({
      label: 'Add a Live voice',
      description:
        keyless.length === 1
          ? `${keyless[0].label} needs your ${keyless[0].company} API key`
          : `${listed(keyless.map((provider) => provider.label))} need an API key`,
      onSelect: addKey,
    });
  return rows.map((row, index) => ({ ...row, separatorBefore: index === 0 }));
}

/** The panel shown before a provider's first use. */
export function LiveVoiceDisclosure(props: {
  provider: LiveVoiceProvider;
  incognito?: boolean;
  disabled?: boolean;
  onStart(): void;
  onClose(): void;
}) {
  const provider = props.provider;
  return (
    <section
      aria-label="Live voice"
      className="surface conversation-voice-surface voice-live-disclosure"
    >
      <div className="voice-live-disclosure-head">
        <strong>Live voice · {provider.label}</strong>
        <IconButton size="sm" label="Close" onClick={props.onClose}>
          <X size={16} aria-hidden />
        </IconButton>
      </div>
      <p role="note">{liveVoiceDisclosure(provider, props.incognito)}</p>
      <Button
        variant="primary"
        disabled={props.disabled}
        onClick={() => {
          remember(provider.id);
          props.onStart();
        }}
      >
        Start {provider.label}
      </Button>
    </section>
  );
}
