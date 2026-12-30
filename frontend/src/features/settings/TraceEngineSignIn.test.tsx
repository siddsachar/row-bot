import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import TraceEngineSignIn from './TraceEngineSignIn';

const runtime = vi.hoisted(() => ({
  controller: {
    startTraceEngineSignIn: vi.fn(),
    traceEngineSignIn: vi.fn(),
    cancelTraceEngineSignIn: vi.fn(),
  },
}));
vi.mock('../../runtime', () => ({ useRuntime: () => runtime }));

const { controller } = runtime;
const flow = (phase: string, more = {}) => ({
  schema_version: 1,
  flow_id: 'trace-flow',
  phase,
  user_code: null,
  message: '',
  model_count: null,
  execution_location: null,
  ...more,
});
const connect = () =>
  act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Connect Trace Engine' }),
    );
  });
const nextRead = () => act(() => vi.advanceTimersByTimeAsync(1000));

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetAllMocks();
  controller.startTraceEngineSignIn.mockResolvedValue(flow('starting'));
  controller.cancelTraceEngineSignIn.mockResolvedValue(flow('cancelled'));
});
afterEach(() => vi.useRealTimers());

it('shows the code to approve, then says it is connected', async () => {
  const onConnected = vi.fn();
  render(<TraceEngineSignIn onConnected={onConnected} onClose={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(
    flow('waiting', { user_code: 'TULIP-42' }),
  );
  await nextRead();
  // Said to a screen reader with the step it belongs to.
  expect(screen.getByRole('status')).toHaveTextContent(
    'Approve this code in Trace Engine:TULIP-42',
  );
  controller.traceEngineSignIn.mockResolvedValue(
    flow('done', { model_count: 2, execution_location: 'remote' }),
  );
  await nextRead();
  expect(onConnected).toHaveBeenCalledOnce();
  expect(screen.getByRole('status')).toHaveTextContent(
    'Trace Engine is connected, with 2 models to choose from.',
  );
  expect(
    screen.getByText(/treats it as a server over the internet/),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Done' })).toHaveFocus();
});

it('cancels before there is a code, and a late answer changes nothing', async () => {
  const onConnected = vi.fn();
  render(<TraceEngineSignIn onConnected={onConnected} onClose={vi.fn()} />);
  await connect();
  let answer: (value: unknown) => void = () => {};
  controller.traceEngineSignIn.mockReturnValue(
    new Promise((resolve) => {
      answer = resolve;
    }),
  );
  await nextRead();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  });
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledWith('trace-flow');
  await act(async () => answer(flow('done')));
  expect(onConnected).not.toHaveBeenCalled();
  expect(
    screen.getByRole('button', { name: 'Connect Trace Engine' }),
  ).toBeEnabled();
});

it('cancels when it is closed, even before the start has answered', async () => {
  const waiting = render(
    <TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />,
  );
  await connect();
  waiting.unmount();
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledTimes(1);

  let started: (value: unknown) => void = () => {};
  controller.startTraceEngineSignIn.mockReturnValue(
    new Promise((resolve) => {
      started = resolve;
    }),
  );
  const starting = render(
    <TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />,
  );
  await connect();
  starting.unmount();
  await act(async () => started(flow('starting')));
  expect(controller.cancelTraceEngineSignIn).toHaveBeenCalledTimes(2);
});

it('says why it did not connect and offers to try again', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(
    flow('missing', { message: 'Trace Engine isn’t open on this computer.' }),
  );
  await nextRead();
  expect(screen.getByRole('alert')).toHaveTextContent('isn’t open');
  expect(
    screen.getByRole('button', { name: 'Connect Trace Engine' }),
  ).toBeEnabled();
  expect(
    screen.getByRole('link', { name: 'Get Trace Engine' }),
  ).toHaveAttribute('href', 'https://www.yourtraceapp.com/engine/');
});

it('says where messages may go before anything starts', () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  expect(
    screen.getByRole('dialog', { name: 'Trace Engine' }),
  ).toHaveTextContent('Your messages go wherever the model runs.');
  expect(controller.startTraceEngineSignIn).not.toHaveBeenCalled();
});

it('moves focus to the next step, so a keyboard is never left behind', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  await connect();
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  });
  expect(
    screen.getByRole('button', { name: 'Connect Trace Engine' }),
  ).toHaveFocus();
});

it('says so when it is connected and lists no models', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(
    flow('done', {
      model_count: 0,
      execution_location: 'remote',
      message: 'Trace Engine is connected, but it listed no models.',
    }),
  );
  await nextRead();
  expect(screen.getByRole('status')).toHaveTextContent('listed no models');
  // One thing to do at a time: where it runs can wait until there is a model.
  expect(screen.queryByText(/over the internet/)).toBeNull();
});

it('carries on after a read that failed, and says when Row-Bot started again', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockRejectedValueOnce(new TypeError('offline'));
  await nextRead();
  expect(screen.queryByRole('alert')).toBeNull();
  controller.traceEngineSignIn.mockRejectedValue({ code: 'not_found' });
  await nextRead();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Row-Bot restarted before this was done. Connect again.',
  );
});

it('gives up with a way on when Row-Bot stays away', async () => {
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={vi.fn()} />);
  await connect();
  controller.traceEngineSignIn.mockRejectedValue(new TypeError('offline'));
  for (let read = 0; read < 9; read += 1) await nextRead();
  expect(screen.getByRole('alert')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Connect Trace Engine' }),
  ).toBeEnabled();
});

it('cannot be closed or cancelled for the moment it saves', async () => {
  const onClose = vi.fn();
  render(<TraceEngineSignIn onConnected={vi.fn()} onClose={onClose} />);
  await connect();
  controller.traceEngineSignIn.mockResolvedValue(flow('saving'));
  await nextRead();
  expect(screen.getByRole('button', { name: 'Close dialog' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
});
