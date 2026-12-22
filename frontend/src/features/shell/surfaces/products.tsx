import {
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  Columns3,
  ExternalLink,
  ImageOff,
  LoaderCircle,
  ShoppingCart,
  Sparkles,
  Star,
} from 'lucide-react';
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import { clientError } from '../../../api/errors';
import type { ProductView } from '../../../api/types';
import { useOptionalRuntime } from '../../../runtime';
import { useOverlay } from '../../../ui/overlays';
import { IconButton } from '../../../ui/primitives';
import type { SurfaceComponent } from './a2ui';
import { weighted, type Context } from './context';

/**
 * Products Row-Bot read in this chat (J2/J8/J9): a card and a comparison drawn
 * from the page's own facts by the product's id, so the price shown is the one
 * read, never one the reply wrote. The photos come one by one through Row-Bot.
 * The card's buttons answer the chat as the person's own words.
 */

type Props = { component: SurfaceComponent; context: Context };
// undefined while loading, null when it was let go, 'unknown' when this chat never read it (a made-up id).
type Loaded = ProductView | null | 'unknown' | undefined;

const read = new Map<string, Promise<ProductView | null | 'unknown'>>();

function useProduct(conversationId: string, productId: string): Loaded {
  const controller = useOptionalRuntime()?.controller;
  const [product, setProduct] = useState<Loaded>(undefined);
  useEffect(() => {
    if (!controller || !conversationId) {
      setProduct(null);
      return;
    }
    const key = `${conversationId}/${productId}`;
    let request = read.get(key);
    if (!request) {
      request = controller
        .product(conversationId, productId)
        .then((found) => found ?? null)
        .catch((error: unknown) => {
          if (clientError(error).code === 'not_found') return 'unknown';
          read.delete(key);
          return null;
        });
      read.set(key, request);
    }
    let live = true;
    void request.then((found) => live && setProduct(found));
    return () => {
      live = false;
    };
  }, [controller, conversationId, productId]);
  return product;
}

/** A photo that hasn't come in this long is given up on, so its slot never waits for ever. */
const PHOTO_WAIT_MS = 20_000;

/**
 * The photos a gallery has fetched, by number, kept while it's open: going back to one shows it at once
 * instead of fetching and decoding it again (S9). The gallery revokes them when it closes.
 */
type KeptPhotos = Map<number, string>;

/** Photo n of a product as an object URL; '' while loading, null when it can't be shown. */
function useProductImage(
  conversationId: string,
  productId: string,
  number: number,
  kept?: KeptPhotos,
): string | null {
  const controller = useOptionalRuntime()?.controller;
  const [url, setUrl] = useState<string | null>(() => kept?.get(number) ?? '');
  useEffect(() => {
    if (!controller || !conversationId || number < 1) {
      setUrl(null);
      return;
    }
    const known = kept?.get(number);
    if (known) {
      setUrl(known);
      return;
    }
    const abort = new AbortController();
    let made = '';
    setUrl('');
    const giveUp = window.setTimeout(() => {
      abort.abort();
      setUrl(null);
    }, PHOTO_WAIT_MS);
    controller
      .productImage(conversationId, productId, number, abort.signal)
      .then((blob) => {
        window.clearTimeout(giveUp);
        if (abort.signal.aborted) return;
        if (!blob) return setUrl(null);
        made = URL.createObjectURL(blob);
        kept?.set(number, made);
        setUrl(made);
      })
      .catch(() => !abort.signal.aborted && setUrl(null));
    return () => {
      window.clearTimeout(giveUp);
      abort.abort();
      if (made && !kept) URL.revokeObjectURL(made);
    };
  }, [controller, conversationId, productId, number, kept]);
  return url;
}

export function money(amount: string, currency: string): string {
  const value = Number(amount);
  if (!amount || !Number.isFinite(value)) return '';
  try {
    return currency
      ? new Intl.NumberFormat(undefined, {
          style: 'currency',
          currency,
        }).format(value)
      : value.toFixed(2);
  } catch {
    return `${value.toFixed(2)} ${currency}`;
  }
}

/** The budget the person named, as the card was drawn with it: an amount and an ISO 4217 code. */
export type Budget = { amount: string; currency: string };

const CURRENCIES: ReadonlySet<string> | null = (() => {
  try {
    return new Set(Intl.supportedValuesOf('currency'));
  } catch {
    return null;
  }
})();

/** The card's budget, or null when it has none Row-Bot can read (the card is drawn as without one). */
export function budgetOf(value: unknown): Budget | null {
  if (!value || typeof value !== 'object') return null;
  const { amount, currency } = value as Record<string, unknown>;
  const code = typeof currency === 'string' ? currency : '';
  if (!/^[A-Z]{3}$/.test(code) || (CURRENCIES && !CURRENCIES.has(code)))
    return null;
  const number = Number(amount);
  if (!Number.isFinite(number) || number <= 0) return null;
  return { amount: String(amount), currency: code };
}

/** "£150": the budget as the person would say it. */
function budgetWords(budget: Budget): string {
  const value = Number(budget.amount);
  const digits = Number.isInteger(value) ? 0 : 2;
  return new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency: budget.currency,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

/** The currency a product is priced in when it isn't the budget's (never converted), else ''. */
function pricedApart(product: ProductView, budget: Budget | null): string {
  return budget && product.currency && product.currency !== budget.currency
    ? product.currency
    : '';
}

/** Why a budget can't judge these prices: "Not compared with your £150 budget: priced in USD". */
function notCompared(budget: Budget, currencies: string[]): string {
  const named = [...new Set(currencies)];
  const list =
    named.length > 1
      ? `${named.slice(0, -1).join(', ')} and ${named.at(-1)}`
      : named[0];
  return `Not compared with your ${budgetWords(budget)} budget: priced in ${list}`;
}

function Photo({
  conversationId,
  product,
  number,
  name,
  place,
  kept,
  onOpen,
}: {
  conversationId: string;
  product: string;
  number: number;
  name: string;
  /** Where this photo sits in a gallery ("2 of 8"), said while it loads or when it can't be shown. */
  place?: string;
  kept?: KeptPhotos;
  onOpen?: () => void;
}) {
  const fetched = useProductImage(conversationId, product, number, kept);
  // A photo whose bytes the browser can't draw shows as missing, not as a square left waiting for good.
  const [broken, setBroken] = useState('');
  const url = fetched && fetched === broken ? null : fetched;
  // The photo this frame has drawn. Until it has, the frame keeps its square: a lazy, async image has no
  // height before it decodes, and the gallery's own-shape frame would fold to nothing (S9). One the
  // browser already has (a photo gone back to) is drawn before the frame is painted.
  const [drawn, setDrawn] = useState('');
  const image = useRef<HTMLImageElement>(null);
  useLayoutEffect(() => {
    const shown = image.current;
    if (url && shown?.complete && shown.naturalWidth > 0) setDrawn(url);
  }, [url]);
  if (!url)
    return (
      <span
        className="genui-product-photo"
        data-state={url === '' ? 'loading' : 'missing'}
        role="img"
        aria-busy={url === ''}
        aria-label={
          url === ''
            ? place
              ? `Loading picture ${place}`
              : `Loading the picture of ${name}`
            : place
              ? `Picture ${place} couldn’t be loaded`
              : `No picture of ${name}`
        }
      >
        {url === '' ? (
          <LoaderCircle size={20} aria-hidden />
        ) : (
          <ImageOff size={20} aria-hidden />
        )}
      </span>
    );
  const photo = (
    // Its own element per photo, so the last one is never left showing under this one's number.
    <img
      key={url}
      ref={image}
      src={url}
      alt={name}
      loading="lazy"
      decoding="async"
      onLoad={() => setDrawn(url)}
      onError={() => setBroken(url)}
    />
  );
  const state = drawn === url ? undefined : 'decoding';
  return onOpen ? (
    <button
      type="button"
      className="genui-product-photo"
      data-state={state}
      aria-label={`Show the photos of ${name}`}
      onClick={onOpen}
    >
      {photo}
    </button>
  ) : (
    <span className="genui-product-photo" data-state={state}>
      {photo}
    </span>
  );
}

function Gallery({
  conversationId,
  product,
}: {
  conversationId: string;
  product: ProductView;
}) {
  const [shown, setShown] = useState(1);
  const [kept] = useState<KeptPhotos>(() => new Map());
  useEffect(
    () => () => {
      kept.forEach((url) => URL.revokeObjectURL(url));
      kept.clear();
    },
    [kept],
  );
  const step = (by: number) =>
    setShown((at) => ((at - 1 + by + product.images) % product.images) + 1);
  const keys = (event: KeyboardEvent) => {
    if (event.key === 'ArrowLeft') step(-1);
    if (event.key === 'ArrowRight') step(1);
  };
  return (
    // Arrow keys move between photos; the overlay closes on Esc.
    <div className="genui-gallery" onKeyDown={keys}>
      <Photo
        conversationId={conversationId}
        product={product.id}
        number={shown}
        name={`${product.name}, photo ${shown} of ${product.images}`}
        place={`${shown} of ${product.images}`}
        kept={kept}
      />
      {product.images > 1 && (
        <div className="genui-gallery-nav">
          <IconButton label="Previous photo" onClick={() => step(-1)}>
            <ChevronLeft size={16} aria-hidden />
          </IconButton>
          <span aria-live="polite">
            {shown} of {product.images}
          </span>
          <IconButton label="Next photo" onClick={() => step(1)}>
            <ChevronRight size={16} aria-hidden />
          </IconButton>
        </div>
      )}
    </div>
  );
}

function Checked({ product }: { product: ProductView }) {
  return (
    <span className="genui-product-checked">
      Checked {product.checked} at {product.retailer}
    </span>
  );
}

const ANSWERING = 'Row-Bot is answering — wait a moment';

/**
 * A card button while Row-Bot answers: a press would be refused (R30), so it
 * waits, dimmed, and its tooltip says why. It stays hoverable and focusable
 * (aria-disabled, not disabled) so that the tooltip can show.
 */
function held(waiting: boolean, act: () => void) {
  return waiting
    ? { 'aria-disabled': true as const, hint: ANSWERING }
    : { onClick: act };
}

export function ProductCard({ component, context }: Props) {
  const id = String(component.product ?? '');
  const product = useProduct(context.conversationId, id);
  const overlay = useOverlay();
  const facts = Array.isArray(component.facts)
    ? component.facts.map(String).slice(0, 2)
    : [];
  const sizes = Array.isArray(component.sizes)
    ? component.sizes.map(String).slice(0, 12)
    : [];
  const [size, setSize] = useState('');
  const budget = budgetOf(component.budget);
  if (product === undefined)
    return (
      <div
        className="genui-product"
        data-state="loading"
        style={weighted(component)}
        aria-busy
      />
    );
  if (product === null || product === 'unknown')
    return (
      <div
        className="genui-product"
        data-state="missing"
        style={weighted(component)}
      >
        <p>
          {product === 'unknown'
            ? 'Row-Bot couldn’t find this product.'
            : 'This product’s details aren’t here any more. Ask again to see it.'}
        </p>
      </div>
    );
  const say = context.say;
  const waiting = !context.ready;
  const apart = pricedApart(product, budget);
  const openGallery = () =>
    overlay.open({
      title: product.name,
      description: '',
      className: 'media-lightbox',
      content: (
        <Gallery conversationId={context.conversationId} product={product} />
      ),
    });
  return (
    <article
      className="genui-product"
      style={weighted(component)}
      aria-label={product.name}
    >
      <Photo
        conversationId={context.conversationId}
        product={product.id}
        number={product.images ? 1 : 0}
        name={product.name}
        onOpen={product.images ? openGallery : undefined}
      />
      <div className="genui-product-body">
        <strong className="genui-product-name">{product.name}</strong>
        <span className="genui-product-price">
          {money(product.price, product.currency) && (
            <strong>{money(product.price, product.currency)}</strong>
          )}
          {product.was_price && (
            <s aria-label={`was ${money(product.was_price, product.currency)}`}>
              {money(product.was_price, product.currency)}
            </s>
          )}
          {product.availability && (
            <span
              className="genui-product-stock"
              data-tone={
                /out|sold|discontinued/.test(product.availability)
                  ? 'bad'
                  : 'good'
              }
            >
              {product.availability}
            </span>
          )}
        </span>
        {budget && apart && (
          <span className="genui-product-uncompared">
            {notCompared(budget, [apart])}
          </span>
        )}
        {product.rating && (
          <span className="genui-product-rating">
            <Star size={12} aria-hidden /> {product.rating}
            {product.rating_count > 0 &&
              ` (${product.rating_count.toLocaleString()})`}
          </span>
        )}
        {facts.length > 0 && (
          <ul className="genui-product-facts">
            {facts.map((fact) => (
              <li key={fact}>{fact}</li>
            ))}
          </ul>
        )}
        <Checked product={product} />
        {sizes.length > 0 && say && (
          <div className="genui-product-sizes" role="group" aria-label="Size">
            {sizes.map((choice) => (
              <button
                key={choice}
                type="button"
                className="genui-chip"
                aria-pressed={size === choice}
                onClick={() => setSize(size === choice ? '' : choice)}
              >
                {choice}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="genui-product-actions">
        <IconButton
          size="sm"
          variant="ghost"
          label={`Open at ${product.retailer}`}
          onClick={() =>
            window.open(product.url, '_blank', 'noopener,noreferrer')
          }
        >
          <ExternalLink size={14} aria-hidden />
        </IconButton>
        {say && (
          <>
            <IconButton
              size="sm"
              variant="ghost"
              label="Select"
              {...held(waiting, () => say(`I'll go with the ${product.name}.`))}
            >
              <CircleCheck size={14} aria-hidden />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              label="More like this"
              {...held(waiting, () =>
                say(`Show me more like the ${product.name}.`),
              )}
            >
              <Sparkles size={14} aria-hidden />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              label="Compare"
              {...held(waiting, () =>
                say(`Compare the ${product.name} with the others.`),
              )}
            >
              <Columns3 size={14} aria-hidden />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              label={
                sizes.length && !size ? 'Buy (choose a size first)' : 'Buy'
              }
              disabled={!waiting && sizes.length > 0 && !size}
              {...held(waiting, () =>
                say(`Buy the ${product.name}${size ? `, size ${size}` : ''}.`, {
                  buy: true,
                }),
              )}
            >
              <ShoppingCart size={14} aria-hidden />
            </IconButton>
          </>
        )}
      </div>
    </article>
  );
}

const ROWS: [string, (product: ProductView) => string][] = [
  ['Price', (product) => money(product.price, product.currency)],
  ['Was', (product) => money(product.was_price, product.currency)],
  ['Availability', (product) => product.availability],
  [
    'Rating',
    (product) =>
      product.rating
        ? `${product.rating}${product.rating_count ? ` (${product.rating_count.toLocaleString()})` : ''}`
        : '',
  ],
  ['Retailer', (product) => product.retailer],
  ['Checked', (product) => product.checked],
];

function CompareColumn({
  context,
  id,
  onLoad,
}: {
  context: Context;
  id: string;
  onLoad: (id: string, product: Loaded) => void;
}) {
  const product = useProduct(context.conversationId, id);
  useEffect(() => onLoad(id, product), [id, product, onLoad]);
  return null;
}

export function Compare({ component, context }: Props) {
  const ids = Array.isArray(component.products)
    ? component.products.map(String).slice(0, 4)
    : [];
  const [loaded, setLoaded] = useState<Record<string, Loaded>>({});
  const [onLoad] = useState(
    () => (id: string, product: Loaded) =>
      setLoaded((now) =>
        now[id] === product ? now : { ...now, [id]: product },
      ),
  );
  const products = ids
    .map((id) => loaded[id])
    .filter(
      (product): product is ProductView => !!product && product !== 'unknown',
    );
  const say = context.say;
  const waiting = !context.ready;
  const budget = budgetOf(component.budget);
  const apart = products.map((product) => pricedApart(product, budget));
  const rows = ROWS.map(([label, value]) => {
    const values = products.map(value);
    return { label, values, differs: new Set(values).size > 1 };
  }).filter((row) => row.values.some(Boolean));
  // On a narrow screen the columns scroll: the edge fades while more is to the right, and a hint says so.
  const scroller = useRef<HTMLDivElement>(null);
  const [scroll, setScroll] = useState({ overflow: false, more: false });
  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    const measure = () => {
      const overflow = box.scrollWidth > box.clientWidth + 1;
      // The row names stay in view as the columns scroll; a column snaps in
      // beside them, not under them.
      const names = box.querySelector('tbody th');
      box.style.scrollPaddingInlineStart =
        overflow && names instanceof HTMLElement
          ? `${names.offsetWidth}px`
          : '';
      const more =
        overflow && box.scrollLeft + box.clientWidth < box.scrollWidth - 1;
      setScroll((now) =>
        now.overflow === overflow && now.more === more
          ? now
          : { overflow, more },
      );
    };
    measure();
    box.addEventListener('scroll', measure, { passive: true });
    const observer =
      typeof ResizeObserver === 'undefined'
        ? undefined
        : new ResizeObserver(measure);
    observer?.observe(box);
    return () => {
      box.removeEventListener('scroll', measure);
      observer?.disconnect();
    };
  }, [products.length]);
  return (
    <div className="genui-compare-wrap" style={weighted(component)}>
      <div
        ref={scroller}
        className="genui-compare"
        data-more={scroll.more || undefined}
        data-sideways={scroll.overflow || undefined}
      >
        {ids.map((id) => (
          <CompareColumn key={id} context={context} id={id} onLoad={onLoad} />
        ))}
        {products.length < 2 ? (
          <p className="genui-compare-wait">
            {ids.some((id) => loaded[id] === undefined)
              ? 'Loading the products…'
              : ids.some((id) => loaded[id] === 'unknown')
                ? 'Row-Bot couldn’t find these products.'
                : 'These products’ details aren’t here any more. Ask again to compare them.'}
          </p>
        ) : (
          <table>
            <caption className="sr-only">
              {products.map((product) => product.name).join(' compared with ')}
            </caption>
            <thead>
              <tr>
                <td />
                {products.map((product) => (
                  <th key={product.id} scope="col">
                    <Photo
                      conversationId={context.conversationId}
                      product={product.id}
                      number={product.images ? 1 : 0}
                      name={product.name}
                    />
                    <span>{product.name}</span>
                    {say && (
                      <IconButton
                        size="sm"
                        variant="ghost"
                        label={`Select the ${product.name}`}
                        {...held(waiting, () =>
                          say(`I'll go with the ${product.name}.`),
                        )}
                      >
                        <CircleCheck size={14} aria-hidden />
                      </IconButton>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.label} data-differs={row.differs || undefined}>
                  <th scope="row">
                    {row.label}
                    {row.differs && <span className="sr-only"> (differs)</span>}
                  </th>
                  {row.values.map((value, index) => (
                    <td key={products[index].id}>
                      {value || '—'}
                      {row.label === 'Price' && apart[index] && (
                        <span className="genui-product-apart">
                          Priced in {apart[index]}
                        </span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {budget && products.length >= 2 && apart.some(Boolean) && (
        <p className="genui-product-uncompared">
          {notCompared(budget, apart.filter(Boolean))}
        </p>
      )}
      {scroll.overflow && (
        <p className="genui-compare-hint">
          Swipe to see all {products.length}
          <ChevronRight size={14} aria-hidden />
        </p>
      )}
    </div>
  );
}
