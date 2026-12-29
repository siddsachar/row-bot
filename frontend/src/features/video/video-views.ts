import type { VideoProjectView } from '../../api/types';

/**
 * The Video panel tells the video's card in the chat what it just read (U74):
 * made, changed or renamed in the panel, no step of the chat says so, and the
 * card still read "Storyboard" beside the finished video. They are drawn in
 * different trees, so this is a small module-level channel, as for opening.
 */
type Listener = (view: VideoProjectView) => void;

const listeners = new Set<Listener>();

export function tellVideoView(view: VideoProjectView): void {
  for (const listener of listeners) listener(view);
}

export function onVideoView(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
