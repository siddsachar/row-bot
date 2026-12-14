/**
 * Talk to Buddy where it is (WP7): the desktop pet's Talk button asks Row-Bot's
 * main window to start Row-Bot Voice in the chat Buddy follows. The main window
 * keeps the only microphone, with Talk's own checks, disclosures and voice bar;
 * the pet shows that it listens (its ears, its mouth) as it does for any voice.
 * A same-origin channel carries the chat's id and one word back, nothing else.
 */
const CHANNEL = 'row-bot-buddy-talk';
/** How long the pet waits for a main window to answer before it opens one. */
export const ANSWER_MS = 1500;

type Channel = Pick<BroadcastChannel, 'postMessage' | 'close'> & {
  onmessage: ((event: MessageEvent) => void) | null;
};
type ChannelClass = new (name: string) => Channel;

/** started: voice is on in that chat; elsewhere: the window shows another chat; none: no window answered. */
export type TalkAnswer = 'started' | 'ended' | 'elsewhere' | 'none';
type Request = { kind: 'talk' | 'end'; id: string; conversationId: string };
type Reply = { kind: 'answer'; id: string; answer: TalkAnswer };

/** The pet: ask the main window to start (or end) voice in *conversationId*. */
export function askToTalk(
  conversationId: string,
  kind: 'talk' | 'end' = 'talk',
  Channel: ChannelClass | undefined = globalThis.BroadcastChannel,
): Promise<TalkAnswer> {
  if (typeof Channel !== 'function') return Promise.resolve('none');
  const channel = new Channel(CHANNEL);
  const id = crypto.randomUUID();
  return new Promise<TalkAnswer>((resolve) => {
    const done = (answer: TalkAnswer) => {
      window.clearTimeout(timer);
      channel.close();
      resolve(answer);
    };
    const timer = window.setTimeout(() => done('none'), ANSWER_MS);
    channel.onmessage = (event) => {
      const reply = event.data as Partial<Reply> | null;
      if (reply?.kind === 'answer' && reply.id === id && reply.answer)
        done(reply.answer);
    };
    channel.postMessage({ kind, id, conversationId } satisfies Request);
  });
}

/**
 * The main window: answer the pet. `open` is the chat this window shows (or
 * null), with its own start and end of Row-Bot Voice.
 */
export function answerBuddyTalk(
  open: () => {
    conversationId: string;
    start(): Promise<unknown>;
    end(): void;
  } | null,
  Channel: ChannelClass | undefined = globalThis.BroadcastChannel,
): () => void {
  if (typeof Channel !== 'function') return () => undefined;
  const channel = new Channel(CHANNEL);
  channel.onmessage = (event) => {
    const request = event.data as Partial<Request> | null;
    if (
      (request?.kind !== 'talk' && request?.kind !== 'end') ||
      typeof request.id !== 'string' ||
      typeof request.conversationId !== 'string'
    )
      return;
    const chat = open();
    let answer: TalkAnswer;
    if (!chat || chat.conversationId !== request.conversationId)
      answer = 'elsewhere';
    else if (request.kind === 'end') {
      chat.end();
      answer = 'ended';
    } else {
      void chat.start();
      answer = 'started';
    }
    channel.postMessage({
      kind: 'answer',
      id: request.id,
      answer,
    } satisfies Reply);
  };
  return () => channel.close();
}
