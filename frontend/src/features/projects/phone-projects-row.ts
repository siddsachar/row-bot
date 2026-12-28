import { useCallback, useEffect, useRef, useState } from 'react';
import { hadProjects, useProjects } from './projects-store';

/** How long the chats wait for the first word on whether there are projects, in ms. */
export const PROJECTS_WAIT_MS = 1000;
/** How long nothing was touched, and the chats have shown, before they may move, in ms. */
export const CALM_MS = 1000;

/** Above the phone's chats: the projects, their place while they are read, or nothing. */
export type ProjectsRow = 'projects' | 'kept' | 'none';

/**
 * What stands above the chats on a phone, so that no chat moves under a finger.
 * A phone that had projects keeps their place while it reads them. One that
 * can't know yet lets the chats wait (`wait`), a moment at most. Once the chats
 * show below it (`onListed`), what would move them comes at a calm moment.
 */
export function usePhoneProjectsRow(): {
  row: ProjectsRow;
  wait: boolean;
  onListed: () => void;
} {
  const projects = useProjects();
  const [had] = useState(hadProjects);
  const [late, setLate] = useState(false);
  const [listed, setListed] = useState(false);
  const [settled, setSettled] = useState<ProjectsRow>('none');
  const fingers = useRef(0);
  const touched = useRef(0);

  const wanted: ProjectsRow =
    projects.projects.length || projects.archived.length
      ? 'projects'
      : projects.loaded || !had
        ? 'none'
        : 'kept';
  const moves = listed && (wanted === 'none') !== (settled === 'none');
  const row = moves ? settled : wanted;

  useEffect(() => {
    const timer = window.setTimeout(() => setLate(true), PROJECTS_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    const touch = (event: TouchEvent) => {
      fingers.current = event.touches.length;
      touched.current = Date.now();
    };
    const types = ['touchstart', 'touchend', 'touchcancel'] as const;
    const options = { capture: true, passive: true };
    for (const type of types) window.addEventListener(type, touch, options);
    return () => {
      for (const type of types)
        window.removeEventListener(type, touch, options);
    };
  }, []);

  useEffect(() => {
    if (!moves) {
      setSettled(wanted);
      return;
    }
    let timer = 0;
    const settle = () => {
      const left = fingers.current
        ? CALM_MS
        : touched.current + CALM_MS - Date.now();
      if (left > 0) timer = window.setTimeout(settle, left);
      else setSettled(wanted);
    };
    settle();
    return () => window.clearTimeout(timer);
  }, [moves, wanted]);

  // The chats showing counts as a touch: the person is only now reaching for one.
  const onListed = useCallback(() => {
    touched.current = Date.now();
    setListed(true);
  }, []);

  return {
    row,
    wait: had === null && !projects.loaded && !late,
    onListed,
  };
}
