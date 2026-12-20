import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Download, ExternalLink, Plug, Server, Settings2 } from 'lucide-react';
import { usePlace } from '../../api/place';
import { Button, Disclosure } from '../../ui/primitives';
import { DOCKER_COMPUTER, useInDocker } from './useInDocker';

/** One way to run models on this computer, as an equal row. */
type Way = {
  id: 'ollama' | 'lmstudio' | 'vllm' | 'llama_cpp' | 'row_bot';
  name: string;
  line: string;
  /** Where to get it (opens in the browser). */
  site?: string;
};

export const LOCAL_WAYS: readonly Way[] = [
  {
    id: 'ollama',
    name: 'Ollama',
    line: 'An app that downloads and runs models; Row-Bot uses the ones you pull.',
    site: 'https://ollama.com/download',
  },
  {
    id: 'lmstudio',
    name: 'LM Studio',
    line: 'A desktop app to find and run models, with a built-in server.',
    site: 'https://lmstudio.ai',
  },
  {
    id: 'vllm',
    name: 'vLLM',
    line: 'A fast server for larger models on NVIDIA cards, usually on Linux.',
    site: 'https://docs.vllm.ai',
  },
  {
    id: 'llama_cpp',
    name: 'llama.cpp server (your own)',
    line: 'Run llama-server yourself and connect Row-Bot to it.',
    site: 'https://github.com/ggml-org/llama.cpp',
  },
  {
    id: 'row_bot',
    name: 'Download with Row-Bot (llama.cpp)',
    line: 'Row-Bot downloads llama.cpp and a model that fits, and runs it only while a chat needs it.',
  },
];

/**
 * Every way to run models on this computer: Ollama, LM Studio, vLLM, a
 * llama.cpp server of your own, and Row-Bot's own download. With equal weight,
 * except that setup leads with Row-Bot's download, open and recommended, when
 * nothing runs here yet (launch P1-3), and folds the others under it. A row's Set up opens its details below
 * it (Ollama's steps, Row-Bot's download) or the server form with that runtime
 * picked.
 */
export default function LocalWays({
  ollama,
  ollamaStatus,
  download,
  downloadStatus,
  from,
  open,
  onOpen,
  lead = false,
  othersOpen = false,
  leaveOut = [],
  running = {},
}: {
  /** Ollama's own steps (install, start, pull), shown under its row. */
  ollama?: ReactNode;
  ollamaStatus?: string;
  /** Row-Bot's download, shown under its row. */
  download: ReactNode;
  downloadStatus?: string;
  /** Where the server form returns to ("setup"). */
  from?: string;
  /** The row whose details show (controlled), and its change. */
  open?: Way['id'] | null;
  onOpen?: (id: Way['id'] | null) => void;
  /** Nothing runs here yet: Row-Bot's download comes first, open (P1-3). */
  lead?: boolean;
  /** With `lead`, the other ways show at once: one is already installed. */
  othersOpen?: boolean;
  /** Ways already connected here, so not offered again (S7). */
  leaveOut?: readonly Way['id'][];
  /** Servers answering now but not connected yet: their row says so and connects them. */
  running?: Partial<
    Record<Way['id'], { status: string; busy: boolean; connect: () => void }>
  >;
}) {
  // Row-Bot in its own Docker container can't run a model itself.
  const inDocker = useInDocker();
  const place = usePlace();
  const leading = lead && !inDocker;
  const [own, setOwn] = useState<Way['id'] | null>(null);
  // Opened once, when setup learns nothing runs here.
  useEffect(() => {
    if (leading) setOwn((was) => was ?? 'row_bot');
  }, [leading]);
  const shown = open === undefined ? own : open;
  const toggle = (id: Way['id']) => {
    const next = shown === id ? null : id;
    if (onOpen) onOpen(next);
    else setOwn(next);
  };
  const back = from ? `&from=${from}` : '';
  const formLink = (profile: string) =>
    `/settings/models?add=custom-endpoint&type=${profile}${back}`;
  const offered = LOCAL_WAYS.filter((way) => !leaveOut.includes(way.id));
  const row = (way: Way) => {
    const answering = running[way.id];
    const status =
      way.id === 'ollama'
        ? ollamaStatus
        : way.id === 'row_bot'
          ? downloadStatus
          : answering?.status;
    // In Docker, Row-Bot's download has nothing to set up: the row says so
    // and offers a model server by its address instead.
    const notHere = inDocker && way.id === 'row_bot';
    const details =
      way.id === 'ollama'
        ? ollama
        : way.id === 'row_bot' && !notHere
          ? download
          : null;
    const expanded = shown === way.id && details != null;
    const first = leading && way.id === 'row_bot';
    return (
      <li
        key={way.id}
        className="local-way"
        data-way={way.id}
        data-lead={first ? 'true' : undefined}
      >
        <div className="local-way-row">
          <span className="local-way-text">
            <strong>
              {way.name}
              {first && <em className="local-way-tag">Recommended</em>}
            </strong>
            <span>
              {notHere
                ? 'Not in Docker: Row-Bot can’t run a model inside its container. Connect a model server by its address instead.'
                : way.line}
            </span>
            {/* Open, the download's own fact line says the same (#1432 review). */}
            {status && !notHere && !(expanded && way.id === 'row_bot') && (
              <small>{status}</small>
            )}
          </span>
          <span className="local-way-actions">
            {way.site && !answering && (
              <a
                className="button ghost small"
                href={way.site}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Get ${way.name}`}
              >
                <ExternalLink size={14} aria-hidden /> Get it
              </a>
            )}
            {/* Open as setup's lead, its Download is the action: no Set up beside it. */}
            {answering ? (
              <Button
                className="small"
                disabled={answering.busy}
                aria-label={`Connect ${way.name}`}
                onClick={answering.connect}
              >
                <Plug size={14} aria-hidden /> Connect
              </Button>
            ) : notHere ? (
              <Link
                className="button secondary small"
                to={`/settings/models?add=custom-endpoint${back}`}
              >
                <Server size={14} aria-hidden /> Add a model server
              </Link>
            ) : first && expanded ? null : details != null ? (
              <Button
                className="small"
                aria-expanded={expanded}
                aria-label={`Set up ${way.name}`}
                onClick={() => toggle(way.id)}
              >
                {way.id === 'row_bot' ? (
                  <Download size={14} aria-hidden />
                ) : (
                  <Settings2 size={14} aria-hidden />
                )}{' '}
                Set up
              </Button>
            ) : (
              <Link
                className="button secondary small"
                to={formLink(way.id)}
                aria-label={`Set up ${way.name}`}
              >
                <Settings2 size={14} aria-hidden /> Set up
              </Link>
            )}
          </span>
        </div>
        {expanded && <div className="local-way-details">{details}</div>}
      </li>
    );
  };
  const label = `Ways to run models ${inDocker ? `on ${DOCKER_COMPUTER}` : place.on}`;
  if (!leading)
    return (
      <ul className="local-ways" aria-label={label}>
        {offered.map(row)}
      </ul>
    );
  const others = offered.filter((way) => way.id !== 'row_bot');
  return (
    <>
      <ul className="local-ways" aria-label={label}>
        {offered.filter((way) => way.id === 'row_bot').map(row)}
      </ul>
      <Disclosure
        className="local-ways-others"
        summary="Other ways to run models"
        meta="Ollama, LM Studio, vLLM, llama.cpp"
        defaultOpen={othersOpen}
      >
        <ul
          className="local-ways"
          aria-label={`Other ways to run models ${place.on}`}
        >
          {others.map(row)}
        </ul>
      </Disclosure>
    </>
  );
}
