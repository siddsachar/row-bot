/**
 * Why Talk or Dictate can't start, said plainly with what to do next. A tap
 * on a Talk that can't start shows these, so they are words for the person,
 * never the server's codes.
 */
export const voiceReasons = {
  /** Voice was not read yet: it is read once the first screen is up. */
  checking: 'Voice is getting ready. Try again in a moment.',
  /** Reading what voice can do failed. */
  unread: 'Row-Bot couldn’t check voice. Restart Row-Bot to try again.',
  /** This Row-Bot has no Talk. */
  talkOff:
    'Talk isn’t available in this Row-Bot. Restart Row-Bot to try again.',
  /** This Row-Bot has no dictation. */
  dictateOff:
    'Dictation isn’t available in this Row-Bot. Restart Row-Bot to try again.',
} as const;
