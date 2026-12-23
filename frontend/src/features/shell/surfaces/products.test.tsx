import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../../api/controller';
import type { ProductView, TranscriptRow } from '../../../api/types';
import { RuntimeContext } from '../../../runtime';
import { OverlayProvider } from '../../../ui/overlays';
import { registerPromptSender, setPromptReady } from '../composer-bridge';
import { TranscriptBlocks } from '../TranscriptBlocks';

type Block = TranscriptRow['blocks'][number];

const TEAPOT: ProductView = {
  id: 'prod-0123456789',
  url: 'https://shop.example/teapot',
  name: 'Stoneware Teapot',
  brand: 'Kiln & Co',
  price: '34.50',
  currency: 'GBP',
  was_price: '45.00',
  availability: 'in stock',
  rating: '4.6',
  rating_count: 212,
  retailer: 'Pottery Lane',
  checked: '8 Dec 09:05',
  images: 3,
};
const KETTLE: ProductView = {
  ...TEAPOT,
  id: 'prod-abcdef0123',
  url: 'https://kettles.example/glass',
  name: 'Glass Kettle',
  brand: '',
  price: '34.50',
  was_price: '',
  availability: 'out of stock',
  rating: '',
  rating_count: 0,
  retailer: 'Kettle Corner',
  images: 0,
};

let unregister: (() => void) | undefined;
let sent: ReturnType<typeof vi.fn<(text: string, tapped?: unknown) => boolean>>;
beforeEach(() => {
  sent = vi.fn((_text: string, _tapped?: unknown) => true);
  unregister = registerPromptSender(`chat-${made + 1}`, sent);
  setPromptReady(`chat-${made + 1}`, true);
  URL.createObjectURL = vi.fn(() => 'blob:photo');
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => unregister?.());

let made = 0;
const NEVER_READ = 'prod-0193227799';

function show(components: object[], known: ProductView[] = [TEAPOT, KETTLE]) {
  const conversation = `chat-${++made}`;
  const block: Block = {
    id: `block:surface-${made}`,
    type: 'surface',
    surface_id: 'pots',
    title: 'Teapots',
    surface_json: JSON.stringify({
      surfaceId: 'pots',
      title: 'Teapots',
      catalogId: 'https://row-bot.ai/a2ui/catalogs/rowbot/v1',
      components: [
        {
          id: 'root',
          component: 'Column',
          children: components.map((_, n) => `c${n}`),
        },
        ...components.map((component, n) => ({ id: `c${n}`, ...component })),
      ],
    }),
    text: 'Teapots',
    state_key: `state-${made}`,
  };
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({ earlier: [], projection: null }),
    product: vi.fn(async (_chat: string, id: string) => {
      // As the server answers an id this chat never read (F2b).
      if (id === NEVER_READ)
        throw Object.assign(new Error('nf'), { code: 'not_found' });
      return known.find((item) => item.id === id) ?? null;
    }),
    productImage: vi.fn(async () => new Blob(['png'], { type: 'image/png' })),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider value={{ controller } as never}>
      <OverlayProvider>
        <TranscriptBlocks
          blocks={[block]}
          conversationId={conversation}
          messageId="reply-1"
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return controller;
}

it('a card shows the facts Row-Bot read, and its buttons answer the chat as the person', async () => {
  show([
    {
      component: 'Product',
      product: TEAPOT.id,
      facts: ['Holds 1.2 litres'],
      sizes: ['Small', 'Large'],
    },
  ]);

  const card = await screen.findByRole('article', { name: 'Stoneware Teapot' });
  expect(within(card).getByText('£34.50')).toBeTruthy();
  expect(within(card).getByText('£45.00').tagName).toBe('S'); // was, as the store marks it
  expect(within(card).getByText('in stock')).toBeTruthy();
  expect(within(card).getByText('Holds 1.2 litres')).toBeTruthy();
  expect(
    within(card).getByText('Checked 8 Dec 09:05 at Pottery Lane'),
  ).toBeTruthy();

  fireEvent.click(within(card).getByRole('button', { name: 'More like this' }));
  expect(sent).toHaveBeenLastCalledWith(
    'Show me more like the Stoneware Teapot.',
    undefined,
  );
  const buy = within(card).getByRole('button', {
    name: 'Buy (choose a size first)',
  });
  expect((buy as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(within(card).getByRole('button', { name: 'Large' }));
  fireEvent.click(within(card).getByRole('button', { name: 'Buy' }));
  // Marked as a Buy press (J7): Row-Bot fills the basket and stops before paying.
  expect(sent).toHaveBeenLastCalledWith(
    'Buy the Stoneware Teapot, size Large.',
    { buy: true },
  );
});

it('while Row-Bot answers, a card keeps its buttons but they wait (R30)', async () => {
  show([{ component: 'Product', product: KETTLE.id }]);
  const card = await screen.findByRole('article', { name: 'Glass Kettle' });
  act(() => setPromptReady(`chat-${made}`, false));
  const compare = within(card).getByRole('button', { name: 'Compare' });
  // Held, not disabled, so it can still be hovered or focused to say why it waits.
  expect(compare).toHaveAttribute('aria-disabled', 'true');
  expect(within(card).getByRole('button', { name: 'Buy' })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  fireEvent.click(compare);
  expect(sent).not.toHaveBeenCalled();
  fireEvent.focus(compare);
  expect(
    await screen.findAllByText('Row-Bot is answering — wait a moment'),
  ).not.toHaveLength(0);
  // Opening the shop's page never sends anything, so it stays.
  expect(
    within(card).getByRole('button', { name: 'Open at Kettle Corner' }),
  ).not.toHaveAttribute('aria-disabled');

  act(() => setPromptReady(`chat-${made}`, true));
  expect(compare).not.toHaveAttribute('aria-disabled');
  fireEvent.click(compare);
  expect(sent).toHaveBeenLastCalledWith(
    'Compare the Glass Kettle with the others.',
    undefined,
  );
});

it('the photos open as a gallery that steps between them', async () => {
  show([{ component: 'Product', product: TEAPOT.id }]);

  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Show the photos of Stoneware Teapot',
    }),
  );
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText('1 of 3')).toBeTruthy();
  fireEvent.click(
    within(dialog).getByRole('button', { name: 'Previous photo' }),
  );
  expect(within(dialog).getByText('3 of 3')).toBeTruthy();
  fireEvent.keyDown(within(dialog).getByText('3 of 3'), { key: 'ArrowRight' });
  expect(within(dialog).getByText('1 of 3')).toBeTruthy();
});

it('a gallery photo keeps its square until it is drawn, and going back to one reuses it until the gallery closes (S9)', async () => {
  let n = 0;
  URL.createObjectURL = vi.fn(() => `blob:photo-${++n}`);
  const controller = show([{ component: 'Product', product: TEAPOT.id }]);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Show the photos of Stoneware Teapot',
    }),
  );
  const dialog = await screen.findByRole('dialog');
  const frame = () =>
    dialog.querySelector('.genui-gallery .genui-product-photo') as HTMLElement;
  const photo = async (number: number) => {
    const image = await within(dialog).findByRole('img', {
      name: `Stoneware Teapot, photo ${number} of 3`,
    });
    // Fetched but not yet decoded: the frame is still the square, not a line with no height.
    expect(frame()).toHaveAttribute('data-state', 'decoding');
    fireEvent.load(image);
    expect(frame()).not.toHaveAttribute('data-state');
    return image.getAttribute('src');
  };
  const first = await photo(1);
  vi.mocked(controller.productImage).mockClear(); // the card's and the gallery's first fetches
  fireEvent.click(within(dialog).getByRole('button', { name: 'Next photo' }));
  expect(await photo(2)).not.toBe(first);
  fireEvent.click(
    within(dialog).getByRole('button', { name: 'Previous photo' }),
  );
  expect(await photo(1)).toBe(first); // the object URL it already had
  expect(
    vi.mocked(controller.productImage).mock.calls.map((call) => call[2]),
  ).toEqual([2]);

  expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(URL.revokeObjectURL).toHaveBeenCalledWith(first);
});

it('a gallery photo on its way says so, and one that never comes shows as missing', async () => {
  const controller = show([{ component: 'Product', product: TEAPOT.id }]);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Show the photos of Stoneware Teapot',
    }),
  );
  const dialog = await screen.findByRole('dialog');
  // Photo 2's request never answers.
  (controller as unknown as { productImage: unknown }).productImage = vi.fn(
    (_chat: string, _id: string, number: number) =>
      number === 2
        ? new Promise(() => {})
        : Promise.resolve(new Blob(['png'], { type: 'image/png' })),
  );
  vi.useFakeTimers();
  try {
    fireEvent.click(within(dialog).getByRole('button', { name: 'Next photo' }));
    expect(
      within(dialog).getByRole('img', { name: 'Loading picture 2 of 3' }),
    ).toHaveAttribute('aria-busy', 'true');
    act(() => vi.advanceTimersByTime(20_000));
    expect(
      within(dialog).getByRole('img', {
        name: 'Picture 2 of 3 couldn’t be loaded',
      }),
    ).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it('a gallery photo the browser can’t draw shows as missing, not as a square left waiting', async () => {
  show([{ component: 'Product', product: TEAPOT.id }]);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Show the photos of Stoneware Teapot',
    }),
  );
  const dialog = await screen.findByRole('dialog');
  fireEvent.error(
    await within(dialog).findByRole('img', {
      name: 'Stoneware Teapot, photo 1 of 3',
    }),
  );
  expect(
    within(dialog).getByRole('img', {
      name: 'Picture 1 of 3 couldn’t be loaded',
    }),
  ).toHaveAttribute('data-state', 'missing');
});

it('a product no longer kept says so instead of showing anything made up', async () => {
  show([{ component: 'Product', product: 'prod-9999999999' }]);

  expect(
    await screen.findByText(
      'This product’s details aren’t here any more. Ask again to see it.',
    ),
  ).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Buy' })).toBeNull();
});

const BOOTS: ProductView = {
  ...TEAPOT,
  id: 'prod-0a1b2c3d4e',
  url: 'https://boots.example/trail',
  name: 'Trail Boots',
  price: '129.00',
  currency: 'USD',
  was_price: '',
};

it('a card priced in another currency than the budget says so, never comparing or converting (Fx)', async () => {
  show(
    [
      {
        component: 'Product',
        product: BOOTS.id,
        budget: { amount: '150', currency: 'GBP' },
      },
      {
        component: 'Product',
        product: TEAPOT.id,
        budget: { amount: '150', currency: 'GBP' },
      },
    ],
    [TEAPOT, BOOTS],
  );

  const boots = await screen.findByRole('article', { name: 'Trail Boots' });
  expect(within(boots).getByText(/129\.00/)).toBeTruthy(); // the shop's own price, as written
  // The one line says it: no "Priced in USD" marker beside the price as well.
  expect(within(boots).queryByText('Priced in USD')).toBeNull();
  expect(
    within(boots).getByText(
      'Not compared with your £150 budget: priced in USD',
    ),
  ).toBeTruthy();
  // The same currency as the budget: nothing extra.
  const teapot = await screen.findByRole('article', {
    name: 'Stoneware Teapot',
  });
  expect(within(teapot).queryByText(/Priced in|Not compared/)).toBeNull();
});

it('a card without a budget, or with one Row-Bot can’t read, shows the price alone (Fx)', async () => {
  show(
    [
      { component: 'Product', product: BOOTS.id },
      {
        component: 'Product',
        product: BOOTS.id,
        budget: { amount: '150', currency: 'XQZ' },
      },
    ],
    [BOOTS],
  );

  const cards = await screen.findAllByRole('article', { name: 'Trail Boots' });
  expect(cards).toHaveLength(2);
  for (const card of cards) {
    expect(within(card).getByText(/129\.00/)).toBeTruthy();
    expect(within(card).queryByText(/Priced in|Not compared/)).toBeNull();
  }
});

it('a comparison marks the price in another currency and says it isn’t compared with the budget (Fx)', async () => {
  show(
    [
      {
        component: 'Compare',
        products: [TEAPOT.id, BOOTS.id],
        budget: { amount: '149.50', currency: 'GBP' },
      },
    ],
    [TEAPOT, BOOTS],
  );

  const table = await screen.findByRole('table', {
    name: 'Stoneware Teapot compared with Trail Boots',
  });
  const price = within(table).getByRole('row', { name: /^Price/ });
  expect(within(price).getAllByText('Priced in USD')).toHaveLength(1);
  expect(
    screen.getByText('Not compared with your £149.50 budget: priced in USD'),
  ).toBeTruthy();
});

it('a product this chat never read says Row-Bot couldn’t find it, not that it was let go (F2b)', async () => {
  show([
    { component: 'Product', product: NEVER_READ },
    { component: 'Compare', products: [TEAPOT.id, NEVER_READ] },
  ]);

  expect(
    await screen.findByText('Row-Bot couldn’t find this product.'),
  ).toBeTruthy();
  expect(
    await screen.findByText('Row-Bot couldn’t find these products.'),
  ).toBeTruthy();
  expect(screen.queryByText(/aren’t here any more/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Buy' })).toBeNull();
});

it('a comparison lines the products up and marks the rows that differ', async () => {
  show([{ component: 'Compare', products: [TEAPOT.id, KETTLE.id] }]);

  const table = await screen.findByRole('table', {
    name: 'Stoneware Teapot compared with Glass Kettle',
  });
  const row = (label: string) =>
    within(table).getByRole('row', { name: new RegExp(`^${label}`) });
  expect(row('Price').hasAttribute('data-differs')).toBe(false); // the same price
  expect(row('Availability').hasAttribute('data-differs')).toBe(true);
  expect(within(row('Availability')).getByText('out of stock')).toBeTruthy();
  fireEvent.click(
    within(table).getByRole('button', { name: 'Select the Glass Kettle' }),
  );
  expect(sent).toHaveBeenLastCalledWith(
    "I'll go with the Glass Kettle.",
    undefined,
  );
});
