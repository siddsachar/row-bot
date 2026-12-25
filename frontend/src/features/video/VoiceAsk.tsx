import { createPortal } from 'react-dom';
import { Button } from '../../ui/primitives';
import { useOverlay } from '../../ui/overlays';
import { useDialogFooter } from '../../ui/dialog-footer';
import type { VideoProjectView } from '../../api/types';

type VideoVoiceAsk = NonNullable<VideoProjectView['voice_ask']>;

/** What making a video would send to the person's cloud voice, in one sentence. */
export const voiceAskWords = (ask: VideoVoiceAsk) =>
  `${ask.voice}, your ${ask.company} voice, will say ${ask.scenes === 1 ? 'one scene' : `${ask.scenes} scenes`}. ${ask.characters.toLocaleString()} characters go to ${ask.company} and use your ${ask.company} credits.`;

/**
 * The person's yes before a video's lines go to their cloud voice (5.6), or
 * Row-Bot's own voice for the whole film instead. Closing it sends nothing:
 * the version is kept, not made.
 */
export function VoiceAsk({
  ask,
  onChoose,
}: {
  ask: VideoVoiceAsk;
  onChoose: (voice: 'cloud' | 'own') => void;
}) {
  const overlay = useOverlay();
  const footer = useDialogFooter(true);
  const choose = (voice: 'cloud' | 'own') => {
    overlay.close();
    onChoose(voice);
  };
  const actions = (
    <>
      <Button onClick={() => choose('own')}>Use Row-Bot’s voice</Button>
      <Button variant="primary" onClick={() => choose('cloud')}>
        Send and make
      </Button>
    </>
  );
  return (
    <div className="video-voice-ask">
      {ask.others && (
        <p>Characters in it keep their own voices, on this computer.</p>
      )}
      <p>
        Row-Bot’s voice is free and stays on this computer. Row-Bot asks again
        in this chat after about {ask.covers.toLocaleString()} characters.
      </p>
      {footer ? createPortal(actions, footer) : actions}
    </div>
  );
}
