import { useEffect, useEffectEvent, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { clientError, rejectedBeforeRunning } from '../../api/errors';
import type { CommandReceipt } from '../../api/types';
import { useClientSelector, useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { commandReceipts, ReceiptStorageError } from './command-receipts';
import { leftChats } from './left-chats';
import {
  homeDraft,
  leaveHome,
  neverUsed,
  openHomeDraft,
  setHomeDraft,
  startVoiceOnOpen,
  takeHomeDraft,
  unusedChat,
  type HomeVoice,
} from './new-chat';
import {
  catchTyping,
  handPress,
  takeEarlyPress,
  typedAhead,
  typedAheadFor,
} from './typed-ahead';
import {
  GOES_BY_ITSELF_MS,
  sendKept,
  stillGoes,
  useOnceBack,
} from './unanswered';
import { pointChatAt } from '../knowledge/ChatDocuments';
import { primeVoicePlayback } from '../voice/voice-audio';

type NewChatOptions = {
  send?: boolean;
  incognito?: boolean;
  voice?: HomeVoice;
  project?: string;
  coordinator?: boolean;
  documents?: string[];
  home?: boolean;
};
type Press = [
  firstMessage?: string,
  profile?: { id: string; display_name: string },
  options?: NewChatOptions,
];

/**
 * Where the person is. The address changes with their tap; the router's
 * location only once the next page is drawn, which a slow phone takes a while
 * for: a new chat that came meanwhile opened over the page they had chosen.
 */
const place = () => `${window.location.pathname}${window.location.search}`;

const GOES_WORDS =
  'It goes by itself once Row-Bot can be reached again, unless you change it.';

/** Mount once in the persistent shell. Every New chat entry shares this owner. */
export default function useNewChat() {
  const handshake = useClientSelector((value) => value.handshake);
  const ready = useClientSelector((value) => value.status === 'ready');
  const { controller } = useRuntime();
  const { notify } = useOverlay();
  const navigate = useNavigate();
  const instance = handshake?.instance_id ?? '';
  const key = instance ? commandReceipts.scope(instance) : '';
  const [creatingChat, setCreatingChat] = useState(false);
  /** The chat being made is an empty one: it gets what is typed meanwhile, and a press with it. */
  const [takesTyped, setTakesTyped] = useState(false);
  /** Whether what is typed in the open chat now moves to the one being made. */
  const moves = useRef<(() => boolean) | null>(null);
  const [error, setError] = useState('');
  const [focusConversationId, setFocusConversationId] = useState<string | null>(
    null,
  );
  const [firstPrompt, setFirstPrompt] = useState<{
    conversationId: string;
    text: string;
    at: number;
  } | null>(null);
  const operation = useRef(false);
  /** When the message that goes by itself now was asked. */
  const goesSince = useRef<number | null>(null);
  /**
   * What was typed for an incognito chat that couldn't be made: only here, never in Home's box or in storage,
   * where it could go out in an ordinary chat. The next incognito chat gets it.
   */
  const typedPrivately = useRef('');
  const lastInstance = useRef(instance);
  /** What the press whose answer never came asked for: the same again goes under its id. */
  const asked = useRef<{ commandId: string; payload: string } | null>(null);
  const lastPress = useRef<Press>([]);
  const alive = useRef(true);
  /** A message asked from Home that found no line: it goes once Row-Bot is back, unless it changed since. */
  const [waiting, setWaiting] = useState<{
    message: string;
    place: string;
    at: number;
  } | null>(null);
  // The chats New chat made here; one never used opens again (one server).
  const started = useRef(new Set<string>());
  // The new chats made here whose message isn't in them yet, by their command.
  const held = useRef(new Set<string>());
  useEffect(() => {
    const closing = (closed: boolean) =>
      held.current.forEach((id) =>
        leftChats.closing(lastInstance.current, id, closed),
      );
    const leave = () => closing(true);
    const back = () => closing(false);
    window.addEventListener('pagehide', leave);
    window.addEventListener('pageshow', back);
    return () => {
      window.removeEventListener('pagehide', leave);
      window.removeEventListener('pageshow', back);
    };
  }, []);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    openHomeDraft(instance);
    // A line that dropped isn't another Row-Bot: what it stopped is still said, with Try again.
    if (instance && instance !== lastInstance.current) {
      lastInstance.current = instance;
      typedPrivately.current = '';
      setError('');
      setWaiting(null);
    }
    setFocusConversationId(null);
    setFirstPrompt(null);
    started.current = new Set();
  }, [instance]);
  // The new chat's message field takes the focus once the chat has opened. Not from someone who already
  // pressed something else: their sheet would close onto the field, and a phone would bring up its keyboard.
  useEffect(() => {
    if (!focusConversationId) return;
    const elsewhere = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key !== 'Tab') return;
      setFocusConversationId(null);
    };
    document.addEventListener('pointerdown', elsewhere, true);
    document.addEventListener('keydown', elsewhere, true);
    return () => {
      document.removeEventListener('pointerdown', elsewhere, true);
      document.removeEventListener('keydown', elsewhere, true);
    };
  }, [focusConversationId]);

  /**
   * Whether nobody has used this chat, as Row-Bot has it now. A phone's own
   * list can be behind: a chat at work, or one written in on another device,
   * still looked new there and took the next message from Home.
   */
  async function stillUnused(id: string, project: string): Promise<boolean> {
    if (controller.getDraft(id).text.trim()) return false;
    try {
      const { conversation, history, draft } =
        await controller.readConversation(id);
      return (
        neverUsed(conversation) &&
        !conversation.incognito &&
        (conversation.project_id ?? '') === project &&
        !history.rows.length &&
        !draft.text.trim() &&
        !draft.attachments.length
      );
    } catch {
      return false;
    }
  }

  /**
   * An earlier press whose answer never came: the chat it made, if it made
   * one, and the command to use now. One Row-Bot never got runs under its own
   * id, so however late it still arrives, it can't make a second chat. Only
   * another kind of chat than it asked for needs an id of its own.
   */
  async function settle(
    saved: string,
    payload: string,
  ): Promise<{ commandId: string; made: string | null }> {
    let receipt: CommandReceipt;
    try {
      receipt = await controller.receipt(saved);
      // Row-Bot has it and makes it now.
      for (let look = 0; receipt.status === 'admitting' && look < 5; look++) {
        await new Promise((resolve) => setTimeout(resolve, 400));
        receipt = await controller.receipt(saved);
      }
    } catch (cause) {
      if (clientError(cause).code !== 'not_found') throw cause;
      if (
        !asked.current ||
        asked.current.commandId !== saved ||
        asked.current.payload === payload
      )
        return { commandId: saved, made: null };
      commandReceipts.clear(key, saved);
      return { commandId: crypto.randomUUID(), made: null };
    }
    if (receipt.command_id !== saved) throw { code: 'operation_uncertain' };
    commandReceipts.clear(key, saved);
    return {
      commandId: crypto.randomUUID(),
      made:
        receipt.status === 'completed'
          ? (receipt.conversation_id ?? null)
          : null,
    };
  }

  function hold(commandId: string, project: string) {
    held.current.add(commandId);
    leftChats.hold(instance, commandId, project);
  }
  /** Their message is in one of them, or there is no chat. */
  function letGo() {
    held.current.forEach((id) => leftChats.forget(instance, id));
    held.current.clear();
  }

  /** The empty chat of a page that closed before its message was in it (U38). */
  async function leftEmpty(project: string): Promise<string | null> {
    for (const commandId of leftChats.of(instance, project)) {
      const receipt = await controller
        .receipt(commandId)
        .catch((cause) =>
          clientError(cause).code === 'not_found' ? null : undefined,
        );
      // No answer now, or it is still being made: the next new chat looks again.
      if (receipt === undefined || receipt?.status === 'admitting') continue;
      const id = receipt?.conversation_id;
      if (receipt?.status === 'completed' && id) {
        hold(commandId, project);
        if (await stillUnused(id, project)) return id;
        held.current.delete(commandId);
      }
      leftChats.forget(instance, commandId);
    }
    return null;
  }

  /** Sends a first message to its new chat while the person is elsewhere; what can't go there waits in it. */
  async function sendFromAfar(
    id: string,
    text: string,
  ): Promise<'sent' | 'waits' | 'unsure'> {
    const chat = await controller.readConversation(id).catch(() => null);
    const model = chat?.workspace.controls.model_selection;
    if (
      !chat ||
      !model ||
      // A command, or a folder to choose, is for the chat's own composer.
      text.startsWith('/') ||
      chat.workspace.resources.length ||
      !chat.workspace.actions.find((action) => action.action === 'send')?.ready
    )
      return 'waits';
    const scope = commandReceipts.scope(instance, id, 'submit');
    const claim = {
      commandId: crypto.randomUUID(),
      steeringId: crypto.randomUUID(),
    };
    try {
      commandReceipts.reserve(scope, claim);
      const send = () =>
        controller.intent(
          id,
          'conversation.submit',
          {
            submission_id: claim.steeringId,
            text,
            attachment_refs: [],
            model_selection: model,
            write_targets: [],
          },
          chat.conversation.revision,
          claim.commandId,
        );
      const receipt = await sendKept(
        claim.commandId,
        send,
        () => controller.getDraft(id).text === text,
      );
      if (receipt.status !== 'accepted' && receipt.status !== 'completed')
        throw { code: receipt.code };
    } catch (cause) {
      if (cause instanceof ReceiptStorageError) return 'waits';
      // The chat itself says whether it arrived.
      if (!rejectedBeforeRunning(clientError(cause))) return 'unsure';
      commandReceipts.clear(scope, claim.commandId);
      return 'waits';
    }
    commandReceipts.clear(scope, claim.commandId);
    return 'sent';
  }

  /**
   * Starts a chat. `firstMessage` is sent once the chat is ready unless
   * `send` is false, when it only waits in the composer as a draft. It never
   * goes to a chat anyone has used, and one from Home's box (`home`) stays in
   * the box until its own chat has it.
   * `incognito` starts one that nothing is read from for memory (N11).
   * `voice` starts dictation or Talk in it once it opens (Home's mic and Talk, D3).
   * `project` starts it in that project (5.6); `coordinator` makes it the
   * project's coordinator, or opens the one it has (P9). `documents` points it
   * at those documents in Knowledge (H3).
   */
  async function newChat(...press: Press) {
    const [
      firstMessage = '',
      profile,
      {
        send = true,
        incognito = false,
        voice,
        project = '',
        coordinator = false,
        documents = [],
        home = false,
      } = {},
    ] = press;
    if (operation.current) return;
    lastPress.current = press;
    // By itself, it is still the press of then; otherwise it is one now.
    const at = goesSince.current ?? Date.now();
    goesSince.current = null;
    const message = firstMessage.trim();
    const pressedAt = place();
    const goesByItself = home && send && Boolean(message);
    const say = (problem: string, line = false) => {
      setError(
        [
          problem,
          home && message && 'Your message is kept on Home.',
          line && goesByItself && GOES_WORDS,
        ]
          .filter(Boolean)
          .join(' '),
      );
      setWaiting((now) =>
        !line || !goesByItself
          ? null
          : now?.message === message && now.place === pressedAt
            ? now
            : { message, place: pressedAt, at },
      );
    };
    if (!key || controller.getSnapshot().status !== 'ready')
      return say("Row-Bot isn't connected right now.", true);
    operation.current = true;
    const asks = Boolean(message) && send;
    // What is typed from this press on is for the new chat (U23). After a message sent from Home, Home's box
    // has the focus and keeps what is written next.
    const joinsHome = !asks && !voice && catchTyping(incognito);
    // Talk from Home: its playback starts in this tap (Safari and iPhone need one).
    if (voice === 'talk') primeVoicePlayback();
    setFirstPrompt(null);
    takeEarlyPress();
    setTakesTyped(!message);
    setCreatingChat(true);
    setError('');
    // Typed in the open chat while this one is on its way: it moves to the new
    // chat's composer, and the open chat keeps the draft it had (F17). Only
    // what was written here moves: a draft the open chat read back from the
    // server meanwhile (it was still loading after a page load) stays its own.
    const from = controller.getSnapshot().selectedConversationId;
    const before = from ? controller.getDraft(from) : null;
    const editsBefore = from ? controller.draftEdits(from) : 0;
    const connected = () =>
      alive.current &&
      controller.getSnapshot().handshake?.instance_id === instance;
    /** Whether to go on here. With the line down it stops, and is said; for another Row-Bot it is over. */
    const goesOn = () => {
      if (!alive.current) return false;
      const now = controller.getSnapshot().handshake;
      // Not one that waited so long on the way (a laptop that slept) either.
      if (!now || (message && !stillGoes(at)))
        throw { code: 'operation_uncertain' };
      return now.instance_id === instance;
    };
    const takePrivate = () => {
      const typed = incognito ? typedPrivately.current : '';
      if (typed) typedPrivately.current = '';
      return typed;
    };
    /** Still where New chat was pressed: the chat may open over it. */
    const here = () =>
      controller.getSnapshot().selectedConversationId === from &&
      place() === pressedAt;
    moves.current = message ? null : here;
    const payload = {
      ...(profile
        ? {
            title: `${profile.display_name} chat`,
            agent_profile_id: profile.id,
          }
        : incognito
          ? { incognito: true }
          : {}),
      ...(project ? { project_id: project } : {}),
      ...(coordinator ? { coordinator: true } : {}),
    };
    const kind = JSON.stringify(payload);
    const opened = (conversationId: string) => {
      setFocusConversationId(conversationId);
      if (voice) startVoiceOnOpen(conversationId, voice);
      // Typed on Home while the chat was on its way: it waits in the new chat's composer (M12). A message
      // asked from Home is that text, already on its way.
      if (!message) {
        const typed = takeHomeDraft();
        if (typed.trim())
          controller.setDraft(conversationId, { text: typed, attachments: [] });
      }
      if (from && before && from !== conversationId && !message) {
        const now = controller.getDraft(from);
        if (
          controller.draftEdits(from) !== editsBefore &&
          now.text !== before.text &&
          now.text.trim() &&
          !controller.getDraft(conversationId).text.trim()
        ) {
          controller.setDraft(conversationId, now);
          controller.setDraft(from, before);
        }
      }
      if (message) {
        controller.setDraft(conversationId, {
          text: send ? message : firstMessage,
          attachments: [],
        });
        if (send) setFirstPrompt({ conversationId, text: message, at });
        if (home) leaveHome(message);
      }
      // Enter or Send on what moved goes with it. On a text changed since, it is the person's again.
      const pressed = takeEarlyPress();
      if (
        pressed &&
        !message &&
        controller.getDraft(conversationId).text.startsWith(pressed.text)
      )
        handPress(conversationId, pressed);
      // It was on the draft from before, which stays where it is.
      else if (pressed && from) handPress(from, { ...pressed, at: 0 });
      const kept = takePrivate();
      if (kept)
        controller.setDraft(conversationId, { text: kept, attachments: [] });
      typedAheadFor(conversationId, (typed, press) => {
        const draft = controller.getDraft(conversationId);
        const apart = !message && !joinsHome && draft.text.trim() ? '\n' : '';
        const text = `${draft.text}${apart}${typed}`;
        controller.setDraft(conversationId, { ...draft, text });
        // Typed in two places: which of it the press meant is for the person to say.
        if (press)
          handPress(conversationId, draft.text ? { text, at: 0 } : press);
      });
      if (controller.getSnapshot().selectedConversationId !== conversationId)
        void controller.selectConversation(conversationId);
      navigate(`/conversations/${conversationId}`);
    };
    /** The person went elsewhere meanwhile: they stay there, and their message still goes. */
    const madeFromAfar = async (conversationId: string) => {
      const text = asks
        ? message
        : [takePrivate(), `${firstMessage}${typedAhead()}`]
            .filter(Boolean)
            .join('\n');
      if (!text.trim()) return;
      const outcome = asks ? await sendFromAfar(conversationId, text) : 'waits';
      // Not sent, or not confirmed: in its chat's composer, as after any send that didn't go through.
      if (outcome !== 'sent')
        controller.setDraft(conversationId, { text, attachments: [] });
      if (home) leaveHome(message);
      if (connected())
        notify(
          {
            sent: 'Row-Bot is answering in a new chat',
            waits: 'Your message is waiting in a new chat',
            unsure: "Row-Bot couldn't confirm your message arrived",
          }[outcome],
          outcome === 'sent' ? undefined : 'warning',
          {
            label: 'Open',
            onAction: () => navigate(`/conversations/${conversationId}`),
          },
        );
    };
    /** No chat has what was typed meanwhile: Home's box does, or for an incognito one this window. Says which. */
    const keepTyped = () => {
      const typed = typedAhead();
      const wrote = Boolean(typed.trim());
      if (!incognito) {
        if (wrote)
          setHomeDraft([homeDraft(), typed].filter(Boolean).join('\n'));
        return wrote ? ' What you typed is kept on Home.' : '';
      }
      const now = controller.getSnapshot().handshake;
      if (now && now.instance_id !== instance) return '';
      if (wrote)
        typedPrivately.current = [typedPrivately.current, typed]
          .filter(Boolean)
          .join('\n');
      return typedPrivately.current
        ? ' What you typed stays in this window only, and is in the new incognito chat once you try again.'
        : '';
    };
    let creating = false;
    try {
      const saved = commandReceipts.read(key)?.commandId;
      const { commandId, made } = saved
        ? await settle(saved, kind)
        : { commandId: crypto.randomUUID(), made: null };
      if (!goesOn()) return;
      const plain = !profile && !incognito && !coordinator;
      if (made) started.current.add(made);
      if (made && saved && plain) hold(saved, project);
      // A chat New chat made here and nobody used opens again instead of
      // another empty one. It is never reused as an incognito one, nor the
      // other way round, nor in another project than the one asked for (5.6).
      const snapshot = controller.getSnapshot();
      const shown = snapshot.projection?.rows.length ? from : null;
      const unused =
        profile || incognito || coordinator
          ? null
          : (made ??
            unusedChat(
              snapshot.conversations.filter(
                (row) =>
                  started.current.has(row.id) &&
                  row.id !== shown &&
                  !row.incognito &&
                  (row.project_id ?? '') === project,
              ),
              (id) => controller.getDraft(id),
            ));
      let conversationId =
        unused && (await stillUnused(unused, project)) ? unused : null;
      // The very chat this press made before its answer was lost: an agent's, an incognito one, a coordinator.
      if (
        made &&
        (profile || incognito || coordinator) &&
        asked.current?.commandId === saved &&
        asked.current?.payload === kind
      )
        conversationId = made;
      if (!conversationId && plain) {
        conversationId = await leftEmpty(project);
        if (!goesOn()) return;
        if (conversationId) started.current.add(conversationId);
      }
      if (!conversationId) {
        // A window that can only look is refused before anything runs, so it keeps nothing to check after
        // signing in (RM2).
        const mayAct = snapshot.handshake?.may_act !== false;
        if (mayAct && !commandReceipts.read(key))
          commandReceipts.reserve(key, { commandId, steeringId: null });
        if (!goesOn()) return;
        if (mayAct && plain) hold(commandId, project);
        creating = true;
        asked.current = { commandId, payload: kind };
        const result = await controller.intent(
          null,
          'conversation.create',
          payload,
          '0',
          commandId,
        );
        if (
          result.command_id !== commandId ||
          result.status !== 'completed' ||
          !result.conversation_id
        )
          throw { code: result.code ?? 'operation_uncertain' };
        creating = false;
        // The line dropped behind the answer: the next press opens this chat.
        if (!goesOn()) return;
        conversationId = result.conversation_id;
        // The chat is known from here on, wherever the person is by now: a
        // receipt left behind opened it again for a later message.
        commandReceipts.clear(key, commandId);
        // A coordinator is never reused as an unused new chat.
        if (plain) started.current.add(conversationId);
      }
      let problem = '';
      if (documents.length) {
        // It is no blank chat any more: the next New chat starts another.
        started.current.delete(conversationId);
        letGo();
        await pointChatAt(controller, conversationId, documents).catch(
          (cause) => {
            problem = clientError(cause).message;
          },
        );
      }
      if (!alive.current) return;
      setWaiting(null);
      if (here()) opened(conversationId);
      else await madeFromAfar(conversationId);
      letGo();
      if (problem) setError(problem);
    } catch (cause) {
      // Refused before anything ran: there is no chat to look for.
      if (creating && rejectedBeforeRunning(clientError(cause)))
        try {
          const claim = commandReceipts.read(key);
          if (claim) commandReceipts.clear(key, claim.commandId);
          letGo();
        } catch {
          // Storage refused the clear: the next press checks it.
        }
      const now = controller.getSnapshot().handshake;
      if (!alive.current || (now && now.instance_id !== instance)) return;
      const kept = keepTyped();
      const problem = clientError(cause);
      const known =
        cause instanceof ReceiptStorageError ||
        rejectedBeforeRunning(problem) ||
        problem.recovery === 'authenticate';
      say(
        `${
          cause instanceof ReceiptStorageError
            ? cause.message
            : known
              ? problem.message
              : "Row-Bot couldn't confirm the new chat was made."
        }${kept}`,
        !known,
      );
    } finally {
      keepTyped();
      // Its text stayed in the chat it was typed in, whose box says that it wasn't sent.
      const pressed = takeEarlyPress();
      if (pressed && from) handPress(from, { ...pressed, at: 0 });
      moves.current = null;
      operation.current = false;
      if (alive.current) setCreatingChat(false);
    }
  }
  /** Its press is too long ago: it stays on Home for the person, and nothing is promised any more. */
  const giveUp = () => {
    setWaiting(null);
    setError((now) => now.replace(` ${GOES_WORDS}`, ''));
  };
  const lapse = useEffectEvent(giveUp);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(
      lapse,
      waiting.at + GOES_BY_ITSELF_MS - Date.now(),
    );
    return () => clearTimeout(timer);
  }, [waiting]);
  useOnceBack(
    ready,
    waiting ? `${waiting.place} ${waiting.message}` : '',
    () => {
      if (!waiting || operation.current) return;
      // Changed, cleared or left since: it is the person's again.
      if (place() !== waiting.place || homeDraft().trim() !== waiting.message)
        return setWaiting(null);
      // The clock, not the timer: a laptop that slept can wake with the line back first.
      if (!stillGoes(waiting.at)) return giveUp();
      goesSince.current = waiting.at;
      void newChat(...lastPress.current);
    },
  );
  return {
    newChat,
    creatingChat,
    takesTyped: creatingChat && takesTyped,
    movesTyped: () => Boolean(moves.current?.()),
    error,
    /** The last press again, with what Home's box says now; it never makes a second chat for the same one. */
    tryAgain: () => {
      const [text, profile, options] = lastPress.current;
      return newChat(
        (options?.home && homeDraft().trim()) || text,
        profile,
        options,
      );
    },
    focusConversationId,
    firstPrompt,
    onFirstPromptConsumed: (conversationId: string) =>
      setFirstPrompt((value) =>
        value?.conversationId === conversationId ? null : value,
      ),
    onComposerFocused: () => setFocusConversationId(null),
  };
}
