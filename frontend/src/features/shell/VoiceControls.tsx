import { useEffect, useEffectEvent, useRef, useState } from 'react';
import type {
  DictationHandle,
  DictationResult,
  DictationSnapshot,
  ErrorAction,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { Button } from '../../ui/primitives';
import { Mic, RefreshCw, Square, X } from 'lucide-react';
import { takeVoiceOnOpen } from './new-chat';
import VoiceNote from './VoiceNote';
import { deviceChoice, openMicrophone } from '../voice/devices';

export type DictationScope = Readonly<{
  conversationId: string;
  clientSessionId: string;
  serverEpoch: string;
  selectionKey: string;
}>;

export type VoiceControlsProps = {
  scope: DictationScope;
  available: boolean;
  disabled?: boolean;
  /** The chat is still opening: disabled, with no tooltip saying what it would do. */
  opening?: boolean;
  compact?: boolean;
  unavailableReason?: string;
  start(requestId: string, signal: AbortSignal): Promise<DictationSnapshot>;
  transcribe(
    handle: DictationHandle,
    utteranceId: string,
    audio: Blob,
    signal: AbortSignal,
  ): Promise<DictationResult>;
  stop(
    handle: DictationHandle,
    signal?: AbortSignal,
  ): Promise<DictationSnapshot>;
  applyTranscript(
    scope: DictationScope,
    result: DictationResult,
  ): 'applied' | 'stale' | 'draft_full';
};

type Stage = 'idle' | 'requesting' | 'recording' | 'transcribing' | 'stopping';
type Attempt = {
  scope: DictationScope;
  abort: AbortController;
  cancelled: boolean;
  handle?: DictationHandle;
  stream?: MediaStream;
  recorder?: MediaRecorder;
  timer?: ReturnType<typeof setTimeout>;
  chunks: Blob[];
  bytes: number;
  maxBytes: number;
  mimeType?: string;
  stop: VoiceControlsProps['stop'];
};

function releaseCapture(attempt: Attempt) {
  clearTimeout(attempt.timer);
  attempt.timer = undefined;
  const stream = attempt.stream;
  attempt.stream = undefined;
  stream?.getTracks().forEach((track) => track.stop());
}

function discard(attempt: Attempt) {
  attempt.cancelled = true;
  attempt.abort.abort();
  releaseCapture(attempt);
  const recorder = attempt.recorder;
  attempt.recorder = undefined;
  if (recorder?.state === 'recording') recorder.stop();
  attempt.chunks = [];
}

export default function VoiceControls(props: VoiceControlsProps) {
  const [stage, setStage] = useState<Stage>('idle');
  const [error, setError] = useState<{ text: string; fix?: ErrorAction }>({
    text: '',
  });
  const [recovery, setRecovery] = useState('');
  const [checking, setChecking] = useState(false);
  const current = useRef<Attempt | null>(null);
  const callbacks = useRef(props);
  callbacks.current = props;

  useEffect(() => {
    setStage('idle');
    setError({ text: '' });
    setRecovery('');
    setChecking(false);
    return () => {
      const attempt = current.current;
      current.current = null;
      if (attempt) {
        discard(attempt);
        if (attempt.handle)
          void attempt.stop(attempt.handle).catch(() => undefined);
      }
    };
  }, [
    props.scope.conversationId,
    props.scope.clientSessionId,
    props.scope.serverEpoch,
    props.scope.selectionKey,
    props.available,
  ]);
  // Home's mic opened this chat (D3): dictation starts once it can.
  const beginNow = useEffectEvent(() => void begin());
  useEffect(() => {
    if (
      props.available &&
      !props.disabled &&
      !props.opening &&
      takeVoiceOnOpen(props.scope.conversationId, 'dictate')
    )
      beginNow();
  }, [
    props.available,
    props.disabled,
    props.opening,
    props.scope.conversationId,
  ]);

  async function confirmStopped(attempt: Attempt) {
    if (!attempt.handle) return;
    setChecking(true);
    try {
      const stopped = await attempt.stop(attempt.handle);
      if (current.current !== attempt) return;
      if (stopped.quiesced) {
        current.current = null;
        setStage('idle');
      } else setStage('stopping');
    } catch {
      if (current.current === attempt) {
        setStage('stopping');
        setError({
          text: 'Microphone stopped. Server cancellation could not be confirmed. Check voice status again.',
        });
      }
    } finally {
      if (current.current === attempt || current.current === null)
        setChecking(false);
    }
  }

  function cancel() {
    const attempt = current.current;
    if (!attempt) return;
    discard(attempt);
    if (attempt.handle) {
      setStage('stopping');
      void confirmStopped(attempt);
    } else {
      current.current = null;
      setStage('idle');
    }
  }

  function fail(attempt: Attempt, text: string, fix?: ErrorAction) {
    if (current.current !== attempt) return;
    setError({ text, fix });
    discard(attempt);
    if (attempt.handle) {
      setStage('stopping');
      void confirmStopped(attempt);
    } else {
      current.current = null;
      setStage('idle');
    }
  }

  /** What the server said, with the setting that fixes it when there is one. */
  function failed(attempt: Attempt, cause: unknown) {
    const { message, action } = clientError(cause);
    fail(
      attempt,
      message,
      action?.kind === 'open_setting' ? action : undefined,
    );
  }

  async function submit(attempt: Attempt) {
    releaseCapture(attempt);
    attempt.recorder = undefined;
    if (attempt.cancelled || current.current !== attempt || !attempt.handle)
      return;
    setStage('transcribing');
    const audio = new Blob(attempt.chunks, {
      type: attempt.mimeType || 'audio/webm',
    });
    attempt.chunks = [];
    if (!audio.size || audio.size > attempt.maxBytes) {
      fail(attempt, 'No usable recording was captured. Try dictation again.');
      return;
    }
    try {
      const utteranceId = crypto.randomUUID();
      const result = await callbacks.current.transcribe(
        attempt.handle,
        utteranceId,
        audio,
        attempt.abort.signal,
      );
      if (attempt.cancelled || current.current !== attempt) return;
      if (
        result.utterance_id !== utteranceId ||
        result.snapshot.handle.lease_id !== attempt.handle.lease_id ||
        result.snapshot.handle.voice_session_id !==
          attempt.handle.voice_session_id ||
        result.snapshot.handle.server_epoch !== attempt.handle.server_epoch ||
        result.snapshot.handle.conversation_id !== attempt.scope.conversationId
      ) {
        fail(
          attempt,
          'The dictation result no longer matches this conversation.',
        );
        return;
      }
      const applied =
        result.outcome === 'no_speech'
          ? 'applied'
          : callbacks.current.applyTranscript(attempt.scope, result);
      if (applied === 'draft_full') {
        setRecovery(result.text);
        setError({
          text: 'The draft is full. Your dictation is shown below and has not been added.',
        });
      } else if (result.outcome === 'no_speech')
        setError({ text: 'No speech was recognized. Try dictation again.' });
      current.current = null;
      setStage('idle');
    } catch (cause) {
      if (!attempt.cancelled && current.current === attempt)
        failed(attempt, cause);
    }
  }

  async function begin() {
    if (current.current || !props.available || props.disabled) return;
    setError({ text: '' });
    setRecovery('');
    if (
      !window.isSecureContext ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === 'undefined'
    ) {
      setError({
        text: 'Browser dictation requires a secure connection and microphone support.',
      });
      return;
    }
    const attempt: Attempt = {
      scope: { ...props.scope },
      abort: new AbortController(),
      cancelled: false,
      chunks: [],
      bytes: 0,
      maxBytes: 8 * 1024 * 1024,
      stop: props.stop,
    };
    current.current = attempt;
    setStage('requesting');
    try {
      const snapshot = await props.start(
        crypto.randomUUID(),
        attempt.abort.signal,
      );
      attempt.handle = snapshot.handle;
      if (current.current !== attempt || attempt.cancelled) {
        void attempt.stop(snapshot.handle).catch(() => undefined);
        return;
      }
      if (snapshot.state !== 'capturing') {
        fail(
          attempt,
          'This dictation session is no longer recording. Start dictation again.',
        );
        return;
      }
      if (
        snapshot.handle.conversation_id !== attempt.scope.conversationId ||
        snapshot.handle.server_epoch !== attempt.scope.serverEpoch
      ) {
        fail(
          attempt,
          'This dictation session no longer matches this conversation.',
        );
        return;
      }
      attempt.maxBytes = Math.min(
        snapshot.max_audio_bytes ?? 8 * 1024 * 1024,
        8 * 1024 * 1024,
      );
      const expires = performance.now() + snapshot.expires_in_ms;
      attempt.timer = setTimeout(
        () => fail(attempt, 'The dictation session expired. Try again.'),
        snapshot.expires_in_ms,
      );
      // The microphone chosen in this browser, or the default when it can't be opened.
      const { stream } = await openMicrophone({}, deviceChoice().input);
      if (current.current !== attempt || attempt.cancelled) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      clearTimeout(attempt.timer);
      attempt.stream = stream;
      const mimeType = [
        'audio/webm;codecs=opus',
        'audio/ogg;codecs=opus',
        'audio/mp4',
      ].find((mime) => MediaRecorder.isTypeSupported(mime));
      if (!mimeType) {
        fail(attempt, 'This browser has no supported recording format.');
        return;
      }
      const recorder = new MediaRecorder(stream, { mimeType });
      attempt.mimeType = mimeType;
      attempt.recorder = recorder;
      recorder.ondataavailable = (event) => {
        if (
          attempt.cancelled ||
          current.current !== attempt ||
          !event.data.size
        )
          return;
        if (attempt.bytes + event.data.size > attempt.maxBytes) {
          fail(attempt, 'The recording is too large. Try a shorter dictation.');
          return;
        }
        attempt.bytes += event.data.size;
        attempt.chunks.push(event.data);
      };
      recorder.onerror = () => {
        if (!attempt.cancelled)
          fail(attempt, 'Microphone recording failed. Try dictation again.');
      };
      recorder.onstop = () => {
        void submit(attempt);
      };
      recorder.start(250);
      attempt.timer = setTimeout(
        () => {
          if (
            current.current === attempt &&
            !attempt.cancelled &&
            recorder.state === 'recording'
          )
            recorder.stop();
        },
        Math.max(
          0,
          Math.min(
            snapshot.max_utterance_ms ?? 30000,
            300000,
            expires - performance.now(),
          ),
        ),
      );
      setStage('recording');
    } catch (cause) {
      if (current.current !== attempt || attempt.cancelled) return;
      if (cause instanceof DOMException && cause.name === 'NotAllowedError')
        fail(
          attempt,
          'Microphone permission was denied. Allow it in your browser to use dictation.',
        );
      else failed(attempt, cause);
    }
  }

  return (
    <div
      className={`dictation-controls${props.compact ? ' dictation-controls-compact' : ' stack'}`}
      aria-busy={stage !== 'idle'}
    >
      <div className="actions" role="group" aria-label="Dictation controls">
        {stage === 'idle' && (
          <Button
            iconOnly={props.compact}
            variant="ghost"
            aria-label="Dictate"
            title={
              props.opening
                ? undefined
                : props.available
                  ? // What it does, not its name again: a screen reader
                    // reads the title after the name.
                    'Dictate into the draft'
                  : props.unavailableReason || 'Dictation is unavailable'
            }
            disabled={!props.available || props.disabled || props.opening}
            onClick={() => void begin()}
          >
            {props.compact ? <Mic size={18} aria-hidden /> : 'Dictate'}
          </Button>
        )}
        {stage === 'recording' && (
          <Button
            iconOnly={props.compact}
            variant="ghost"
            aria-label="Finish dictation"
            title="Finish dictation"
            onClick={() => {
              const recorder = current.current?.recorder;
              if (recorder?.state === 'recording') {
                setStage('transcribing');
                recorder.stop();
              }
            }}
          >
            {props.compact ? (
              <Square size={16} aria-hidden />
            ) : (
              'Finish dictation'
            )}
          </Button>
        )}
        {['requesting', 'recording', 'transcribing'].includes(stage) && (
          <Button
            iconOnly={props.compact}
            variant="ghost"
            aria-label="Cancel dictation"
            title="Cancel dictation"
            onClick={cancel}
          >
            {props.compact ? <X size={18} aria-hidden /> : 'Cancel dictation'}
          </Button>
        )}
        {stage === 'stopping' && (
          <Button
            iconOnly={props.compact}
            variant="ghost"
            aria-label="Check voice status"
            title="Check voice status"
            disabled={checking}
            onClick={() => {
              if (current.current) void confirmStopped(current.current);
            }}
          >
            {props.compact ? (
              <RefreshCw size={18} aria-hidden />
            ) : (
              'Check voice status'
            )}
          </Button>
        )}
      </div>
      {stage !== 'idle' && !error.text && (
        <VoiceNote
          status
          text={
            stage === 'requesting'
              ? 'Preparing dictation and microphone permission…'
              : stage === 'recording'
                ? 'Listening. Finish dictation to add text to your draft.'
                : stage === 'transcribing'
                  ? 'Transcribing your dictation…'
                  : 'Microphone stopped. Waiting for server transcription to finish.'
          }
        />
      )}
      {stage === 'idle' && !props.available && !props.compact && (
        <small className="voice-state-reason">
          Dictation is unavailable in this session.
        </small>
      )}
      {error.text && (
        <VoiceNote
          text={error.text}
          fix={error.fix}
          // Words that were heard but not added stay until Dictate starts again.
          onAway={recovery ? undefined : () => setError({ text: '' })}
        >
          {recovery && (
            <div
              className="voice-recovery"
              role="status"
              aria-label="Unadded dictation"
            >
              {recovery}
            </div>
          )}
        </VoiceNote>
      )}
    </div>
  );
}
