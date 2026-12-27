import { useEffect, useRef, useState } from 'react';
import { api, ApiError, errorMessage, streamEvents } from '../api';
import { EMPTY_CART, ORDER_LABELS, ORDER_STEPS } from '../data';
import type {
  AuthSession,
  Cart,
  ChatEntry,
  ChatReply,
  Order,
  Preview,
  Profile,
  ProfileInput,
  Suggestion,
} from '../types';

const TOKEN_KEY = 'twiggy.session';
const ORDER_KEY = 'twiggy.order';

function readSessionValue(key: string) {
  try {
    return sessionStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
}

function storeSessionValue(key: string, value: string) {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // Session storage is optional. The current page still holds the session.
  }
}

type Dialog = 'login' | 'signup' | 'profile' | null;

export function useTwiggy() {
  const [token, setToken] = useState(() => readSessionValue(TOKEN_KEY));
  const [restoring, setRestoring] = useState(Boolean(token));
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cart, setCart] = useState<Cart>(EMPTY_CART);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [entries, setEntries] = useState<ChatEntry[]>([]);
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [conversationId, setConversationId] = useState<string>();
  const [liveText, setLiveText] = useState('');
  const [draft, setDraft] = useState('');
  const [working, setWorking] = useState(false);
  const [error, setError] = useState('');
  const [dialog, setDialog] = useState<Dialog>(null);
  const nextId = useRef(0);
  const inFlight = useRef(false);

  function resetSession() {
    storeSessionValue(TOKEN_KEY, '');
    storeSessionValue(ORDER_KEY, '');
    setToken('');
    setProfile(null);
    setCart(EMPTY_CART);
    setPreview(null);
    setOrder(null);
    setEntries([]);
    setSuggestions([]);
    setConversationId(undefined);
  }

  useEffect(() => {
    if (!restoring) return;
    let active = true;
    const savedOrderId = readSessionValue(ORDER_KEY);
    const savedOrder = savedOrderId
      ? api<Order>(`/orders/${encodeURIComponent(savedOrderId)}`, { token }).catch((problem) => {
          if (active && problem instanceof ApiError && problem.status === 404) {
            storeSessionValue(ORDER_KEY, '');
          }
          return null;
        })
      : Promise.resolve(null);
    Promise.all([api<Profile>('/profile', { token }), api<Cart>('/cart', { token }), savedOrder])
      .then(([savedProfile, savedCart, restoredOrder]) => {
        if (!active) return;
        setProfile(savedProfile);
        setCart(savedCart);
        setOrder(restoredOrder);
      })
      .catch((problem: unknown) => {
        if (!active) return;
        resetSession();
        setError(
          problem instanceof ApiError && problem.status === 401
            ? 'Sign in again to continue.'
            : errorMessage(problem),
        );
      })
      .finally(() => {
        if (active) setRestoring(false);
      });
    return () => {
      active = false;
    };
  }, [restoring, token]);

  const orderId = order?.order_id;
  const tracking = order && order.status !== 'DELIVERED' && order.status !== 'CANCELLED';
  // The stream resumes from the persisted order after an instance or connection closes.
  const trackedStatus = useRef<Order['status'] | undefined>(undefined);
  useEffect(() => {
    trackedStatus.current = order?.status;
  }, [order]);
  useEffect(() => {
    if (!orderId || !token || !tracking) return;
    const controller = new AbortController();
    let timer: number;
    let retries = 0;
    async function connect() {
      try {
        await streamEvents(
          `/orders/${encodeURIComponent(orderId!)}/events`,
          { token },
          (event, data) => {
            if (event !== 'order' || controller.signal.aborted) return;
            const latest = data as Order;
            const previous = trackedStatus.current;
            if (
              previous === latest.status ||
              previous === 'CANCELLED' ||
              (previous &&
                latest.status !== 'CANCELLED' &&
                ORDER_STEPS.indexOf(latest.status) < ORDER_STEPS.indexOf(previous))
            )
              return;
            trackedStatus.current = latest.status;
            setOrder((current) => (current?.order_id === orderId ? latest : current));
            const id = ++nextId.current;
            setEntries((entries) => [
              ...entries,
              {
                id,
                role: 'tracking',
                text: `Order ${latest.order_id.slice(0, 8).toUpperCase()} · ${ORDER_LABELS[latest.status]}`,
              },
            ]);
          },
          controller.signal,
        );
        retries = 0;
      } catch (problem) {
        if (
          controller.signal.aborted ||
          (problem instanceof ApiError && [401, 404].includes(problem.status))
        )
          return;
        retries += 1;
      }
      if (!controller.signal.aborted)
        timer = window.setTimeout(connect, Math.min(1000 * 2 ** retries, 15000));
    }
    void connect();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [orderId, token, tracking]);

  function applySharedCart(updated: Cart) {
    setCart(updated);
    setPreview((existing) =>
      existing && JSON.stringify(existing.cart) === JSON.stringify(updated) ? existing : null,
    );
  }

  function handleProblem(problem: unknown) {
    if (problem instanceof ApiError && problem.status === 401) {
      resetSession();
      setDialog('login');
      setError('Your session ended. Sign in again to continue.');
    } else {
      setError(errorMessage(problem));
    }
  }

  async function authenticate(mode: 'login' | 'signup', email: string, password: string) {
    const session = await api<AuthSession>(`/auth/${mode}`, {
      method: 'POST',
      body: { email, password },
    });
    const savedCart = await api<Cart>('/cart', { token: session.access_token });
    storeSessionValue(TOKEN_KEY, session.access_token);
    setToken(session.access_token);
    setProfile(session.profile);
    setCart(savedCart);
    setError('');
    setDialog(session.profile.city ? null : 'profile');
  }

  async function saveProfile(payload: ProfileInput) {
    try {
      const updated = await api<Profile>('/profile', { token, method: 'PUT', body: payload });
      setProfile(updated);
      setPreview(null);
      setSuggestions([]);
      setDialog(null);
      setError('');
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 401) handleProblem(problem);
      else throw problem;
    }
  }

  async function signOut() {
    if (inFlight.current) return;
    inFlight.current = true;
    setWorking(true);
    setError('');
    try {
      await api('/auth/logout', { token, method: 'POST' });
      resetSession();
      setDialog(null);
      setDraft('');
    } catch (problem) {
      handleProblem(problem);
    } finally {
      inFlight.current = false;
      setWorking(false);
    }
  }

  async function send(message: string, display = message) {
    const text = message.trim();
    if (!text || inFlight.current || restoring) return;
    if (!token) {
      setDraft(display);
      setDialog('login');
      return;
    }

    inFlight.current = true;
    const id = ++nextId.current;
    setWorking(true);
    setError('');
    setDraft('');
    setLiveText('');
    setEntries((previous) => [...previous, { id, role: 'customer', text: display }]);
    try {
      let completed: ChatReply | undefined;
      await streamEvents(
        '/chat/stream',
        {
          token,
          method: 'POST',
          body: {
            message: text,
            conversation_id: conversationId,
            provider_request_limit:
              display !== message &&
              /^(add to cart D\d{4}|remove D\d{4}|make D\d{4} \d+|checkout)$/.test(text)
                ? 0
                : undefined,
          },
        },
        (event, data) => {
          if (event === 'reset_text') setLiveText('');
          if (event === 'text')
            setLiveText((previous) => previous + (data as { delta: string }).delta);
          if (event === 'done') completed = data as ChatReply;
        },
      );
      const reply = completed;
      if (!reply) {
        const saved = await api<Cart>('/cart', { token }).catch(() => null);
        if (saved) applySharedCart(saved);
        throw new Error(
          'The reply ended early. Check your cart and order history before retrying.',
        );
      }
      const replyId = ++nextId.current;
      setConversationId(reply.conversation_id);
      setCart(reply.cart);
      setPreview(reply.preview);
      if (reply.suggestions.length > 0) {
        setSuggestions(reply.suggestions);
      } else if (
        reply.trace.some((step) => step.tool === 'search_dishes') ||
        (reply.order && reply.order.order_id !== order?.order_id)
      ) {
        setSuggestions([]);
      }
      if (reply.order) {
        storeSessionValue(ORDER_KEY, reply.order.order_id);
        setOrder(reply.order);
      }
      setEntries((previous) => [...previous, { id: replyId, role: 'genie', reply }]);
    } catch (problem) {
      setEntries((previous) => previous.filter((entry) => entry.id !== id));
      setDraft((existing) => existing || display);
      handleProblem(problem);
    } finally {
      setLiveText('');
      inFlight.current = false;
      setWorking(false);
    }
  }

  function newOrder() {
    storeSessionValue(ORDER_KEY, '');
    setOrder(null);
    setPreview(null);
    setEntries([]);
    setSuggestions([]);
    setConversationId(undefined);
    setDraft('');
    setError('');
    document.getElementById('concierge-request')?.focus();
  }

  return {
    newOrder,
    profile,
    token,
    liveText,
    applySharedCart,
    cart,
    preview,
    order,
    entries,
    suggestions,
    draft,
    setDraft,
    working,
    restoring,
    error,
    dialog,
    setDialog,
    authenticate,
    saveProfile,
    signOut,
    send,
  };
}
