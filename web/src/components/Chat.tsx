import { ArrowDownRight, ArrowRight, ArrowUp, Check, Plus } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { ToolCalls } from './ToolCalls';
import { Typing } from './Typing';
import { MenuRow } from './MenuRow';
import { rupees, STARTERS } from '../data';
import type { Cart, ChatEntry, ChatReply, Preview, Profile, Suggestion } from '../types';
import { VoiceInput } from './Voice';

type GenieReplyProps = Readonly<{
  reply: ChatReply;
}>;

// Hold potential menu lines until their price or ETA arrives.
function conversationText(raw: string, streaming = false) {
  const lines = raw.split(/\r?\n/);
  if (streaming && /^\s*(?:\d|[-*•]|Open-|.*\bfrom R\d)/i.test(lines.at(-1) ?? '')) lines.pop();
  return lines
    .map((line) =>
      line
        .replace(/\*\*/g, '')
        .replace(/Open-Meteo reports .*?(?:city centre\.|$)/gi, '')
        .trim(),
    )
    .filter(
      (line) =>
        !(/^(?:\d+[.)]|[-*•])\s*/.test(line) && /₹|\bETA\b|\bR\d{3,}\b|\bmins?\b/i.test(line)) &&
        !/\bfrom R\d{3,}\b.*(?:₹|ETA)|₹.*\(\s*ETA\b/i.test(line),
    )
    .join('\n')
    .trim();
}

function GenieReply({ reply }: GenieReplyProps) {
  const message =
    conversationText(reply.message) ||
    (reply.suggestions.length
      ? 'You can choose from the menu below.'
      : 'Please check your order details.');

  return (
    <div className="chat-entry genie-entry">
      <div className="genie-avatar" aria-hidden="true">
        G
      </div>
      <div className="genie-message">
        <span className="message-name">Genie</span>
        <p>{message}</p>
        <ToolCalls trace={reply.trace} />
        {'speechSynthesis' in window && (
          <button
            type="button"
            className="button prompt-chip"
            onClick={() => {
              window.speechSynthesis.cancel();
              const utterance = new SpeechSynthesisUtterance(message);
              utterance.lang = 'en-IN';
              window.speechSynthesis.speak(utterance);
            }}
          >
            Read reply aloud
          </button>
        )}
        {(reply.orders ?? []).length > 0 && (
          <ul aria-label="Previous orders" className="cart-items">
            {reply.orders?.map((order) => (
              <li key={order.order_id}>
                <strong>
                  Order {order.order_id.slice(0, 8).toUpperCase()} · {rupees(order.cart.total)}
                </strong>
                <p>
                  {new Date(order.placed_at).toLocaleString()} ·{' '}
                  {order.status.toLowerCase().replaceAll('_', ' ')}
                </p>
                <p>
                  {order.cart.items.map((item) => `${item.name} × ${item.quantity}`).join(', ')}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

type DishOptionsProps = Readonly<{
  profile: Profile | null;
  suggestions: Suggestion[];
  cart: Cart;
  preview: Preview | null;
  disabled: boolean;
  send: (message: string, label?: string) => void;
  review: () => void;
}>;

function DishOptions({
  suggestions,
  cart,
  preview,
  disabled,
  send,
  review,
  profile,
}: DishOptionsProps) {
  const cartDishIds = new Set(cart.items.map((item) => item.dish_id));

  return (
    <section className="dish-options" aria-labelledby="dish-options-title">
      <div className="menu-section-heading">
        <div>
          <span className="eyebrow">THE SHORTLIST</span>
          <h3 id="dish-options-title">Selected for you.</h3>
        </div>
        <span>
          {suggestions.length} {suggestions.length === 1 ? 'dish' : 'dishes'}
        </span>
      </div>
      <ul className="suggestions" aria-label="Suggested dishes">
        {suggestions.map((dish) => {
          const inCart = cartDishIds.has(dish.id);
          const excluded = dish.allergens.filter((allergen) =>
            profile?.allergens.includes(allergen),
          );
          const dietConflict =
            profile &&
            ((profile.diet === 'eggetarian' && dish.veg_type === 'nonveg') ||
              (profile.diet === 'veg' && dish.veg_type !== 'veg') ||
              (profile.diet === 'jain' && (dish.veg_type !== 'veg' || !dish.jain_friendly)));
          const restriction =
            excluded.length > 0
              ? `Contains ${excluded.join(', ').replaceAll('_', ' ')} · excluded in your profile`
              : dietConflict
                ? `Conflicts with your ${profile?.diet} diet`
                : '';
          const label = restriction ? 'Restricted' : inCart ? 'In cart' : 'Add';
          return (
            <MenuRow key={dish.id} dish={dish} restriction={restriction}>
              <button
                type="button"
                className="button add-button"
                aria-label={
                  restriction
                    ? `${dish.name}: ${restriction}`
                    : inCart
                      ? `${dish.name} in cart`
                      : `Add ${dish.name}`
                }
                disabled={disabled || inCart || Boolean(restriction)}
                onClick={() => send(`add to cart ${dish.id}`, `Add ${dish.name}`)}
              >
                {!restriction && (inCart ? <Check size={14} /> : <Plus size={15} />)}
                {label}
              </button>
            </MenuRow>
          );
        })}
      </ul>
      <div className="option-actions">
        {cart.items.length > 0 && !preview && (
          <button
            type="button"
            className="button option-browse"
            disabled={disabled}
            onClick={() => send('add more dishes', 'Show more dishes')}
          >
            <Plus size={15} /> Add more dishes
          </button>
        )}
        {preview ? (
          <a className="review-link" href="#preview-title">
            Go to order preview <ArrowDownRight size={15} />
          </a>
        ) : (
          <button
            type="button"
            className="button accent-button option-review"
            disabled={disabled || cart.items.length === 0}
            onClick={review}
          >
            Review cart <ArrowDownRight size={17} />
          </button>
        )}
      </div>
    </section>
  );
}

type ChatProps = Readonly<{
  profile: Profile | null;
  entries: ChatEntry[];
  liveText: string;
  suggestions: Suggestion[];
  cart: Cart;
  preview: Preview | null;
  draft: string;
  setDraft: (text: string) => void;
  send: (text: string, label?: string) => void;
  working: boolean;
  restoring: boolean;
  error: string;
  typing: boolean;
}>;

export function Chat({
  profile,
  entries,
  liveText,
  suggestions,
  cart,
  preview,
  draft,
  setDraft,
  send,
  working,
  restoring,
  error,
  typing,
}: ChatProps) {
  const log = useRef<HTMLDivElement>(null);
  const reviewingFromOptions = useRef(false);
  const disabled = working || restoring;
  const streamed = conversationText(liveText, true);
  const [hovered, setHovered] = useState<string | null>(null);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const history = log.current;
    if (history) history.scrollTop = history.scrollHeight;
  }, [entries.length, working, error, liveText]);

  useEffect(() => {
    if (working || !reviewingFromOptions.current) return;
    reviewingFromOptions.current = false;
    if (preview) document.getElementById('preview-title')?.focus();
  }, [preview, working]);

  return (
    <section className="chat" aria-labelledby="chat-title" id="genie">
      <header className="chat-heading">
        <div>
          <span className="eyebrow">AT YOUR SERVICE</span>
          <h2 id="chat-title">{entries.length ? 'A note from Genie.' : 'Where shall we begin?'}</h2>
          <p>
            {entries.length
              ? 'Refine a preference. Find a favourite. Make it yours.'
              : 'A few starting points. Always tailored to you.'}
          </p>
        </div>
      </header>
      <div
        hidden={entries.length === 0 && !working}
        className={suggestions.length > 0 ? 'chat-history browsing-history' : 'chat-history'}
        ref={log}
        role="log"
        aria-label="Conversation with Genie"
        aria-live="polite"
      >
        {entries.map((entry) =>
          entry.role === 'genie' ? (
            <GenieReply key={entry.id} reply={entry.reply} />
          ) : entry.role === 'tracking' ? (
            <p className="chat-activity" key={entry.id}>
              {entry.text}
            </p>
          ) : (
            <div className="chat-entry customer-entry" key={entry.id}>
              <p>{entry.text}</p>
            </div>
          ),
        )}
        {working && !streamed && <Typing />}
        {working && streamed && (
          <div className="genie-message">
            <p>{streamed}</p>
          </div>
        )}
      </div>
      {suggestions.length > 0 ? (
        <DishOptions
          profile={profile}
          suggestions={suggestions}
          cart={cart}
          preview={preview}
          disabled={disabled}
          send={send}
          review={() => {
            reviewingFromOptions.current = true;
            send('checkout', 'Review my cart');
          }}
        />
      ) : (
        preview && (
          <a className="review-link chat-review-link" href="#preview-title">
            Go to order preview <ArrowDownRight size={15} />
          </a>
        )
      )}
      {entries.length === 0 && (
        <div className="prompt-chips" aria-label="Example requests">
          {STARTERS.map((starter) => (
            <button
              key={starter.label}
              type="button"
              className="button prompt-chip"
              disabled={disabled}
              onMouseEnter={() => setHovered(starter.label)}
              onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(starter.label)}
              onBlur={() => setHovered(null)}
              onClick={() => send(starter.message)}
            >
              {hovered === starter.label && (
                <motion.span
                  className="menu-row-highlight"
                  layoutId="menu-row-highlight"
                  transition={
                    reducedMotion || typing
                      ? { duration: 0 }
                      : { type: 'spring', stiffness: 420, damping: 36 }
                  }
                />
              )}
              <span className="starter-index">
                {String(STARTERS.indexOf(starter) + 1).padStart(2, '0')}
              </span>
              <span className="starter-name">{starter.label}</span>
              <ArrowRight size={17} />
            </button>
          ))}
        </div>
      )}
      {error && (
        <div className="chat-error" role="alert">
          {error}
        </div>
      )}
      <VoiceInput disabled={disabled} setDraft={setDraft} />
      <form
        hidden={entries.length === 0}
        className="chat-form"
        onSubmit={(event) => {
          event.preventDefault();
          send(draft);
        }}
      >
        <label className="sr-only" htmlFor="chat-message">
          Message Genie
        </label>
        <textarea
          id="chat-message"
          rows={1}
          maxLength={1000}
          placeholder="What sounds good today?"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!disabled) event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <button
          className="button accent-button send-button"
          type="submit"
          aria-label="Send message"
          disabled={disabled || !draft.trim()}
        >
          <ArrowUp size={20} strokeWidth={2} />
        </button>
      </form>
    </section>
  );
}
