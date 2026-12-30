import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  createDocumentUploadsSession,
  DocumentUploads,
  type DocumentUploadTransport,
  type DocumentUploadReceipt,
} from './DocumentUploads';

const commandId = '11111111-1111-4111-8111-111111111111';
const source = () => new File(['example'], 'example.txt');
function fixture() {
  const transport: DocumentUploadTransport = {
    review: vi.fn<DocumentUploadTransport['review']>(async (files) => ({
      review_id: 'review',
      action: 'document.upload',
      files,
      file_count: files.length,
      total_bytes: files.reduce((total, file) => total + file.size_bytes, 0),
      intent_digest: 'digest',
      processing: 'paused',
      provider_work: false,
    })),
    upload: vi.fn<DocumentUploadTransport['upload']>(async (command) => ({
      command_id: command.command_id,
      status: 'completed',
      batch_id: `client_${command.command_id.replaceAll('-', '')}`,
      processing: 'paused',
      files: command.payload.files.map((file, index) => ({
        ...file,
        id: `upload_${index.toString().padStart(32, '0')}`,
        status: 'queued',
      })),
    })),
    receipt: vi.fn<DocumentUploadTransport['receipt']>(async (command_id) => ({
      command_id,
      status: 'partial',
      code: 'document_upload_uncertain',
    })),
  };
  const guard = vi.fn();
  return {
    transport,
    guard,
    session: createDocumentUploadsSession(transport, guard, () => commandId),
  };
}

describe('document upload retained staging', () => {
  it('adds and processes from one list and one action (F26)', async () => {
    const { session } = fixture();
    const onAddAndProcess = vi.fn();
    const onView = vi.fn();
    render(
      <DocumentUploads
        session={session}
        modelControl={<span>Read documents with qwen</span>}
        onAddAndProcess={onAddAndProcess}
        onView={onView}
      />,
    );
    fireEvent.change(screen.getByLabelText('Choose documents'), {
      target: { files: [source(), new File(['second'], 'second.txt')] },
    });
    // The model that reads them sits beside the actions; a chosen file can be taken out.
    expect(screen.getByText('Read documents with qwen')).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: "Don't add second.txt" }),
    );
    expect(
      screen.getByRole('list', { name: 'Selected documents' }),
    ).not.toHaveTextContent('second.txt');
    expect(screen.getByRole('button', { name: 'Add only' })).toBeVisible();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add and read' }));
    });
    expect(onAddAndProcess).toHaveBeenCalledWith(
      `client_${commandId.replaceAll('-', '')}`,
    );
    // The chosen list turns into one line, with no second list of staged rows.
    expect(
      screen.queryByRole('list', { name: 'Selected documents' }),
    ).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(
      '1 document added. Reading starts below, unless a cloud model needs your OK or memory is off.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show in the list' }));
    expect(onView).toHaveBeenCalledOnce();
  });

  it('adds to make searchable, names no reader and promises no reading while memory is off', async () => {
    const { session } = fixture();
    const onAddAndProcess = vi.fn();
    render(
      <DocumentUploads
        session={session}
        memoryOff
        modelControl={<p>Read documents with qwen</p>}
        onAddAndProcess={onAddAndProcess}
      />,
    );
    fireEvent.change(screen.getByLabelText('Choose documents'), {
      target: { files: [source()] },
    });
    expect(screen.queryByText(/Read documents with/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add and read' })).toBeNull();
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: 'Add and make searchable' }),
      );
    });
    expect(onAddAndProcess).toHaveBeenCalledOnce();
    expect(screen.getByRole('status')).toHaveTextContent(
      '1 document added. Memory is off, so Row-Bot only makes it searchable, below.',
    );
  });

  it('is one line to tap when compact, still saying what it reads and how big', () => {
    const { session } = fixture();
    render(<DocumentUploads session={session} compact />);
    expect(screen.getByLabelText('Choose documents')).toBeEnabled();
    expect(screen.getByText('PDF, Word, EPUB… up to 256 MB')).toBeVisible();
    expect(screen.queryByText('Choose files…')).toBeNull();
  });

  it('turns an old Word file away with what to do, and offers only the types it reads', () => {
    const { transport, session } = fixture();
    render(<DocumentUploads session={session} />);
    const input = screen.getByLabelText('Choose documents');
    expect(input).toHaveAttribute(
      'accept',
      '.pdf,.docx,.txt,.md,.html,.htm,.epub',
    );
    expect(screen.getByText(/Spreadsheets go in a chat/)).toBeVisible();
    fireEvent.change(input, {
      target: { files: [new File(['old'], 'minutes.doc')] },
    });
    expect(
      screen.getByText(/save it as \.docx \(Word Document\)/),
    ).toBeVisible();
    expect(
      screen.queryByRole('list', { name: 'Selected documents' }),
    ).toBeNull();
    expect(transport.review).not.toHaveBeenCalled();
  });

  it('mounts passively and requires selection and review before upload', async () => {
    const { transport, session } = fixture();
    render(<DocumentUploads session={session} />);
    expect(transport.review).not.toHaveBeenCalled();
    expect(transport.upload).not.toHaveBeenCalled();
    // Nothing to upload yet, so no Upload button (B258).
    expect(screen.queryByRole('button', { name: 'Add documents' })).toBeNull();
    fireEvent.change(screen.getByLabelText('Choose documents'), {
      target: { files: [source()] },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add documents' }));
    });
    expect(screen.getByRole('status')).toHaveTextContent(
      '1 document added. It waits until you start reading it.',
    );
  });

  it('accepts files dropped on the drop zone like chosen files', async () => {
    const { transport, session } = fixture();
    render(<DocumentUploads session={session} />);
    const zone = screen
      .getByText('Drop files here')
      .closest('.document-dropzone')!;
    const dataTransfer = { types: ['Files'], files: [source()] };
    fireEvent.dragEnter(zone, { dataTransfer });
    expect(zone).toHaveAttribute('data-dragging', 'true');
    fireEvent.drop(zone, { dataTransfer });
    expect(zone).not.toHaveAttribute('data-dragging');
    // B328: sizes read as attachments do, not raw bytes.
    expect(screen.getByText('example.txt · 7 B')).toBeVisible();
    // Dropping stages nothing by itself; upload is still one explicit click.
    expect(transport.review).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add documents' }));
    });
    expect(transport.upload).toHaveBeenCalledOnce();
  });

  it('passes the original files without reading or buffering their contents', async () => {
    const { transport, session } = fixture();
    const file = source();
    Object.defineProperty(file, 'arrayBuffer', {
      value: vi.fn(() => {
        throw new Error('unexpected buffer');
      }),
    });
    session.select([file]);
    await session.review();
    await session.confirm();
    expect(vi.mocked(transport.upload).mock.calls[0][1][0]).toBe(file);
    expect(session.getSnapshot().files[0]).toBe(file);
  });

  it('retains an unknown original upload across remount and only reads its receipt', async () => {
    const { transport, session } = fixture();
    vi.mocked(transport.upload).mockRejectedValue(
      new Error('lost acknowledgement'),
    );
    const file = source();
    session.select([file]);
    await session.review();
    await expect(session.confirm()).rejects.toThrow('lost acknowledgement');
    const first = render(<DocumentUploads session={session} />);
    first.unmount();
    render(<DocumentUploads session={session} />);
    expect(session.getSnapshot().files[0]).toBe(file);
    expect(screen.getByLabelText('Choose documents')).toBeDisabled();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    });
    expect(transport.receipt).toHaveBeenCalledWith(commandId);
    expect(transport.upload).toHaveBeenCalledTimes(1);
    expect(session.getSnapshot().review?.review_id).toBe('review');
  });

  it('blocks selection and duplicate submission while an upload request remains active', async () => {
    const { transport, session } = fixture();
    let finish!: (value: DocumentUploadReceipt) => void;
    vi.mocked(transport.upload).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    session.select([source()]);
    await session.review();
    const pending = session.confirm();
    await Promise.resolve();
    expect(() => session.select([source()])).toThrow('document_upload_pending');
    await expect(session.confirm()).rejects.toThrow('document_upload_pending');
    finish({ command_id: commandId, status: 'partial' });
    await pending;
    expect(transport.upload).toHaveBeenCalledTimes(1);
    expect(session.isPending()).toBe(true);
  });

  it('rejects a changed review file set and does not upload', async () => {
    const { transport, session } = fixture();
    const original = transport.review;
    vi.mocked(transport.review).mockImplementationOnce(async (files) => ({
      ...(await original(files)),
      files: [{ name: 'other.txt', size_bytes: 7 }],
    }));
    session.select([source()]);
    await expect(session.review()).rejects.toThrow(
      'document_upload_review_mismatch',
    );
    expect(transport.upload).not.toHaveBeenCalled();
  });

  it('rejects a receipt for another batch and retains recovery state', async () => {
    const { transport, session } = fixture();
    vi.mocked(transport.upload).mockResolvedValue({
      command_id: commandId,
      status: 'completed',
      batch_id: 'another-batch',
      processing: 'paused',
      files: [],
    });
    session.select([source()]);
    await session.review();
    await expect(session.confirm()).rejects.toThrow(
      'document_upload_receipt_mismatch',
    );
    expect(session.getSnapshot().pending).toBe(true);
  });

  it('purges files and ignores late successful responses after auth loss', async () => {
    const { transport, session } = fixture();
    let finish!: (value: DocumentUploadReceipt) => void;
    vi.mocked(transport.upload).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    session.select([source()]);
    await session.review();
    const pending = session.confirm();
    await Promise.resolve();
    session.purge();
    finish({ command_id: commandId, status: 'partial' });
    await expect(pending).rejects.toThrow('authentication_required');
    expect(session.getSnapshot().files).toEqual([]);
    expect(session.getSnapshot().receipt).toBeNull();
    await expect(session.refresh()).rejects.toThrow('authentication_required');
  });

  it.each([
    new File([], 'empty.txt'),
    new File(['x'], 'unsupported.exe'),
    new File(['x'], 'C:\\private\\file.txt'),
  ])('refuses invalid file selection and preserves prior files', (invalid) => {
    const { session } = fixture();
    const file = source();
    session.select([file]);
    expect(() => session.select([invalid])).toThrow('invalid_document_upload');
    expect(session.getSnapshot().files[0]).toBe(file);
  });

  it('reports duplicate retention from the saved receipt', async () => {
    const { transport, session } = fixture();
    vi.mocked(transport.upload).mockResolvedValue({
      command_id: commandId,
      status: 'completed',
      batch_id: `client_${commandId.replaceAll('-', '')}`,
      processing: 'paused',
      files: [
        {
          id: `upload_${'a'.repeat(32)}`,
          name: 'example.txt',
          size_bytes: 7,
          status: 'skipped_duplicate',
        },
      ],
    });
    session.select([source()]);
    await session.review();
    await session.confirm();
    render(<DocumentUploads session={session} />);
    expect(screen.getByRole('status')).toHaveTextContent(
      'Nothing new to add (1 already in your documents).',
    );
  });
});
