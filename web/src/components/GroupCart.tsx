import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Check, ChevronDown, Plus } from 'lucide-react';
import { api, errorMessage } from '../api';
import { rupees } from '../data';
import type { Cart, Suggestion, ToolTrace } from '../types';
import { MenuRow } from './MenuRow';
import { ToolCalls } from './ToolCalls';
import { Typing } from './Typing';
import { VoiceInput } from './Voice';

type Shared = { city: string; dishes: Suggestion[]; cart: Cart };
type Reply = {
  trace?: ToolTrace[];
  message: string;
  dishes: Suggestion[];
  cart: Cart;
  query: string;
  page: number;
};

export function GroupCart({ share }: { share: string }) {
  const [group, setGroup] = useState<Shared>();
  const [draft, setDraft] = useState('');
  const [query, setQuery] = useState('');
  const [searched, setSearched] = useState('');
  const [menu, setMenu] = useState<Suggestion[]>([]);
  const [more, setMore] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [history, setHistory] = useState<
    { question: string; answer: string; trace?: ToolTrace[] }[]
  >([]);
  const [reply, setReply] = useState<Reply>();
  const [asking, setAsking] = useState(false);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [done, setDone] = useState(false);
  const [finishId] = useState(() => crypto.randomUUID());
  const pending = useRef<{ dish_id: string; request_id: string } | null>(null);
  const pendingChat = useRef<{ question: string; request_id: string } | null>(null);
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let current = true;
    api<Shared>('/group-cart?menu=false', { share })
      .then((value) => {
        if (current) setGroup(value);
      })
      .catch((problem) => {
        if (current) setError(errorMessage(problem));
      });
    return () => {
      current = false;
    };
  }, [share]);
  useEffect(() => {
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [history]);

  async function run(action: () => Promise<void>) {
    if (working) return;
    setWorking(true);
    setError('');
    setStatus('');
    try {
      await action();
    } catch (problem) {
      setError(errorMessage(problem));
    } finally {
      setWorking(false);
      setAsking(false);
    }
  }

  function ask(question: string) {
    if (!question.trim()) return;
    void run(async () => {
      setAsking(true);
      const attempt =
        pendingChat.current?.question === question
          ? pendingChat.current
          : { question, request_id: crypto.randomUUID() };
      pendingChat.current = attempt;
      const result = await api<Reply>('/group-cart/chat', {
        share,
        method: 'POST',
        body: {
          message: question.trim(),
          previous: reply?.query,
          page: reply?.page,
          request_id: attempt.request_id,
          suggestions: reply?.dishes.map((dish) => dish.id),
        },
      });
      pendingChat.current = null;
      setHistory((items) => [...items, { question, answer: result.message, trace: result.trace }]);
      setReply(result);
      setGroup((previous) => previous && { ...previous, cart: result.cart });
      setDraft('');
      setExpanded(false);
    });
  }

  function browse(term: string, append = false) {
    void run(async () => {
      const result = await api<Shared>(
        '/group-cart?q=' + encodeURIComponent(term) + '&offset=' + (append ? menu.length : 0),
        { share },
      );
      setGroup(result);
      setMenu(append ? [...menu, ...result.dishes] : result.dishes);
      setSearched(term);
      setMore(result.dishes.length === 16);
      setExpanded(true);
    });
  }

  function add(dish: Suggestion) {
    void run(async () => {
      const payload =
        pending.current?.dish_id === dish.id
          ? pending.current
          : { dish_id: dish.id, request_id: crypto.randomUUID() };
      pending.current = payload;
      const cart = await api<Cart>('/group-cart/items', { share, method: 'POST', body: payload });
      pending.current = null;
      setGroup((previous) => previous && { ...previous, cart });
      setStatus('Added one ' + dish.name + '.');
    });
  }

  function finish() {
    void run(async () => {
      await api('/group-cart/done', { share, method: 'POST', body: { request_id: finishId } });
      setDone(true);
    });
  }

  const dishes = expanded ? menu : (reply?.dishes ?? []);
  return (
    <main className="page-width group-page">
      <a href="#" className="group-return">
        ← Return to Twiggy
      </a>
      <span className="eyebrow">A SHARED TABLE{group && ' · ' + group.city.toUpperCase()}</span>
      <h1>
        {done ? (
          <>
            You’re <em>all set.</em>
          </>
        ) : (
          <>
            Good company.
            <br />
            <em>Great choices.</em>
          </>
        )}
      </h1>
      {error && <p role="alert">{error}</p>}
      {!group && !error && <p role="status">Opening your table…</p>}
      {group &&
        (done ? (
          <p role="status">
            Your host has been notified. They’ll review and place the group order.
          </p>
        ) : (
          <div className="guest-layout">
            <section aria-label="Ask Genie">
              <h2>Ask Genie</h2>
              <p>
                Tell me what you’re craving, your budget or foods to avoid. Ask me to add a dish
                when you’re ready.
              </p>
              <div role="log" ref={log} className="guest-history">
                {history.map(({ question, answer, trace }, index) => (
                  <div key={index}>
                    <p>{question}</p>
                    <strong>Genie</strong>
                    <p>{answer}</p>
                    <ToolCalls trace={trace} />
                  </div>
                ))}
              </div>
              {asking && <Typing />}
              <form
                className="guest-input"
                onSubmit={(event) => {
                  event.preventDefault();
                  ask(draft);
                }}
              >
                <input
                  aria-label="Message Genie"
                  placeholder="Try spicy veg under ₹300"
                  maxLength={500}
                  value={draft}
                  disabled={working}
                  onChange={(event) => setDraft(event.target.value)}
                />
                <button
                  className="button accent-button"
                  aria-label="Send message"
                  disabled={working || !draft.trim()}
                >
                  <ArrowUpRight size={20} />
                </button>
              </form>
              <VoiceInput disabled={working} setDraft={setDraft} />
              <button
                className="menu-toggle"
                aria-expanded={expanded}
                disabled={working}
                onClick={() => (expanded ? setExpanded(false) : browse(query))}
              >
                {expanded ? 'Hide menu' : 'Show menu'}
                <ChevronDown size={18} />
              </button>
              {expanded && (
                <form
                  className="guest-input"
                  onSubmit={(event) => {
                    event.preventDefault();
                    browse(query);
                  }}
                >
                  <input
                    aria-label="Search dishes"
                    placeholder="Search dishes"
                    value={query}
                    maxLength={80}
                    onChange={(event) => setQuery(event.target.value)}
                  />
                  <button className="button accent-button" disabled={working}>
                    Search
                  </button>
                </form>
              )}
              {expanded && !menu.length && <p>No dishes match. Try another name.</p>}
              <p role="status">{status}</p>
              <ul className="suggestions" aria-label={expanded ? 'Menu' : 'Genie suggestions'}>
                {dishes.map((dish) => (
                  <MenuRow key={dish.id} dish={dish}>
                    <button
                      className="button add-button"
                      disabled={working}
                      aria-label={'Add one ' + dish.name}
                      onClick={() => add(dish)}
                    >
                      <Plus size={15} />
                      Add
                    </button>
                  </MenuRow>
                ))}
              </ul>
              {expanded && more && (
                <button
                  className="button"
                  disabled={working}
                  onClick={() => browse(searched, true)}
                >
                  Show more dishes
                </button>
              )}
            </section>
            <aside className="guest-cart" id="shared-selection">
              <h2>Shared cart</h2>
              <p>The host reviews and places the order.</p>
              {!group.cart.items.length && <p>No dishes yet.</p>}
              <ul className="cart-items">
                {group.cart.items.map((item) => (
                  <li key={item.dish_id}>
                    {item.name} × {item.quantity}
                    <strong>{rupees(item.line_total)}</strong>
                  </li>
                ))}
              </ul>
              <p className="group-total">
                Total <strong>{rupees(group.cart.total)}</strong>
              </p>
              <div className="guest-finish">
                <button
                  className="guest-jump"
                  onClick={() => document.getElementById('shared-selection')?.scrollIntoView()}
                >
                  Shared cart · {rupees(group.cart.total)}
                </button>
                <button className="button accent-button" disabled={working} onClick={finish}>
                  <Check size={16} />
                  Done
                </button>
              </div>
            </aside>
          </div>
        ))}
    </main>
  );
}
