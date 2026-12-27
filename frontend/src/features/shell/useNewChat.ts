import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { clientError, rejectedBeforeRunning } from '../../api/errors';
import type { CommandReceipt } from '../../api/types';
import { useClientSelector, useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { commandReceipts, ReceiptStorageError } from './command-receipts';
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
import { catchTyping, typedAhead, typedAheadFor } from './typed-ahead';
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

/** Mount once in the persistent shell. Every New chat entry shares this owner. */
export default function useNewChat() {
  const handshake = useClientSelector((value) => value.handshake);
  const { controller } = useRuntime();
  const { notify } = useOverlay();
  const navigate = useNavigate();
  const instance = handshake?.instance_id ?? '';
  const key = instance ? commandReceipts.scope(instance) : '';
  const [creatingChat, setCreatingChat] = useState(false);
  const [error, setError] = useState('');
  const [focusConversationId, setFocusConversationId] = useState<string | null>(
    null,
  );
  const [firstPrompt, setFirstPrompt] = useState<{
    conversationId: string;
    text: string;
  } | null>(null);
  const operation = useRef(false);
  const lastPress = useRef<Press>([]);
  const alive = useRef(true);
  // The chats New chat made here; one never used opens again (one server).
  const started = useRef(new Set<string>());
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    openHomeDraft(instance);
    setError('');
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
   * id, so however late it still arrives, it can't make a second chat.
   */
  async function settle(
    saved: string,
  ): Promise<{ commandId: string; made: string | null }> {
    let receipt: CommandReceipt;
    try {
      receipt = await controller.receipt(saved);
    } catch (cause) {
      if (clientError(cause).code !== 'not_found') throw cause;
      return { commandId: saved, made: null };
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
      const receipt = await controller.intent(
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
    const message = firstMessage.trim();
    const say = (problem: string) =>
      setError(
        home && message ? `${problem} Your message is kept on Home.` : problem,
      );
    if (!key || controller.getSnapshot().status !== 'ready')
      return say("Row-Bot isn't connected right now.");
    operation.current = true;
    const asks = Boolean(message) && send;
    // What is typed from this press on is for the new chat (U23). After a message sent from Home, Home's box
    // has the focus and keeps what is written next.
    const goesOn = !asks && !voice && catchTyping();
    // Talk from Home: its playback starts in this tap (Safari and iPhone need one).
    if (voice === 'talk') primeVoicePlayback();
    setFirstPrompt(null);
    setCreatingChat(true);
    setError('');
    // Typed in the open chat while this one is on its way: it moves to the new
    // chat's composer, and the open chat keeps the draft it had (F17). Only
    // what was written here moves: a draft the open chat read back from the
    // server meanwhile (it was still loading after a page load) stays its own.
    const from = controller.getSnapshot().selectedConversationId;
    const before = from ? controller.getDraft(from) : null;
    const editsBefore = from ? controller.draftEdits(from) : 0;
    const pressedAt = place();
    const connected = () =>
      alive.current &&
      controller.getSnapshot().handshake?.instance_id === instance;
    /** Still where New chat was pressed: the chat may open over it. */
    const here = () =>
      controller.getSnapshot().selectedConversationId === from &&
      place() === pressedAt;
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
        if (send) setFirstPrompt({ conversationId, text: message });
        if (home) leaveHome(message);
      }
      typedAheadFor(conversationId, (typed) => {
        const draft = controller.getDraft(conversationId);
        const apart = !message && !goesOn && draft.text.trim() ? '\n' : '';
        controller.setDraft(conversationId, {
          ...draft,
          text: `${draft.text}${apart}${typed}`,
        });
      });
      if (controller.getSnapshot().selectedConversationId !== conversationId)
        void controller.selectConversation(conversationId);
      navigate(`/conversations/${conversationId}`);
    };
    /** The person went elsewhere meanwhile: they stay there, and their message still goes. */
    const madeFromAfar = async (conversationId: string) => {
      const text = asks ? message : `${firstMessage}${typedAhead()}`;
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
    /** No chat has what was typed meanwhile: Home's box does. */
    const keepOnHome = () => {
      const typed = typedAhead();
      if (typed.trim())
        setHomeDraft([homeDraft(), typed].filter(Boolean).join('\n'));
      return Boolean(typed.trim());
    };
    let creating = false;
    try {
      const saved = commandReceipts.read(key)?.commandId;
      const { commandId, made } = saved
        ? await settle(saved)
        : { commandId: crypto.randomUUID(), made: null };
      if (!connected()) return;
      if (made) started.current.add(made);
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
      if (!conversationId) {
        // A window that can only look is refused before anything runs, so it keeps nothing to check after
        // signing in (RM2).
        const mayAct = snapshot.handshake?.may_act !== false;
        if (mayAct && !commandReceipts.read(key))
          commandReceipts.reserve(key, { commandId, steeringId: null });
        creating = true;
        const result = await controller.intent(
          null,
          'conversation.create',
          {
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
          },
          '0',
          commandId,
        );
        if (
          result.command_id !== commandId ||
          result.status !== 'completed' ||
          !result.conversation_id
        )
          throw { code: result.code ?? 'operation_uncertain' };
        conversationId = result.conversation_id;
        // The chat is known from here on, wherever the person is by now: a
        // receipt left behind opened it again for a later message.
        commandReceipts.clear(key, commandId);
        creating = false;
        // A coordinator is never reused as an unused new chat.
        if (!profile && !incognito && !coordinator)
          started.current.add(conversationId);
      }
      let problem = '';
      if (documents.length) {
        // It is no blank chat any more: the next New chat starts another.
        started.current.delete(conversationId);
        await pointChatAt(controller, conversationId, documents).catch(
          (cause) => {
            problem = clientError(cause).message;
          },
        );
      }
      if (!connected()) return;
      if (here()) opened(conversationId);
      else await madeFromAfar(conversationId);
      if (problem) setError(problem);
    } catch (cause) {
      // Refused before anything ran: there is no chat to look for.
      if (creating && rejectedBeforeRunning(clientError(cause)))
        try {
          const claim = commandReceipts.read(key);
          if (claim) commandReceipts.clear(key, claim.commandId);
        } catch {
          // Storage refused the clear: the next press checks it.
        }
      if (!connected()) return;
      const kept = keepOnHome();
      const problem = clientError(cause);
      say(
        `${
          cause instanceof ReceiptStorageError
            ? cause.message
            : rejectedBeforeRunning(problem) ||
                problem.recovery === 'authenticate'
              ? problem.message
              : "Row-Bot couldn't confirm the new chat was made."
        }${kept ? ' What you typed is kept on Home.' : ''}`,
      );
    } finally {
      keepOnHome();
      operation.current = false;
      if (alive.current) setCreatingChat(false);
    }
  }
  return {
    newChat,
    creatingChat,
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
