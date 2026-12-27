import { LogOut, MapPin, ShoppingBag, UserRound } from 'lucide-react';
import { AuthDialog, ProfileDialog } from './components/AccountDialog';
import { Chat } from './components/Chat';
import { OrderPanel } from './components/OrderPanel';
import { useTwiggy } from './hooks/useTwiggy';
import { useEffect, useState } from 'react';
import { ConciergeHero } from './components/ConciergeHero';
import { ConciergeNotification } from './components/ConciergeNotification';
import { MotionConfig } from 'motion/react';
import { GroupCart } from './components/GroupCart';

import { GroupOrder, RefreshCart, useGroupOrder } from './components/GroupOrder';

export function App() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const update = () => setHash(window.location.hash);
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  const share = /^#group=([A-Za-z0-9_-]{43})$/.exec(hash)?.[1];
  return share ? (
    <div className="concierge-app">
      <GroupCart key={share} share={share} />
    </div>
  ) : (
    <Shop />
  );
}

function Shop() {
  const {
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
    newOrder,
    send,
  } = useTwiggy();

  const group = useGroupOrder(token, cart, working || restoring, applySharedCart);
  const [typing, setTyping] = useState(false);

  return (
    <MotionConfig reducedMotion="user">
      <div
        className={typing && !working ? 'concierge-app is-typing' : 'concierge-app'}
        onFocusCapture={(event) => {
          if (
            event.target instanceof HTMLInputElement ||
            event.target instanceof HTMLTextAreaElement
          )
            setTyping(true);
        }}
        onBlurCapture={() => setTyping(false)}
      >
        <a className="skip-link" href="#genie">
          Skip to Genie chat
        </a>
        <header className="masthead page-width">
          <a className="wordmark" href="#top" aria-label="Twiggy home">
            <span className="brand-name">
              twiggy<span className="brand-stop">.</span>
            </span>
            <span className="brand-divider" />
            <span className="brand-descriptor">
              GENIE
              <br />
              DINING CONCIERGE
            </span>
          </a>
          <nav className="section-nav" aria-label="On this page">
            <a href="#genie">The menu</a>
            <a
              href="#your-cart"
              onClick={() => document.dispatchEvent(new Event('twiggy:open-order'))}
            >
              <ShoppingBag size={15} aria-hidden="true" /> Your order
            </a>
          </nav>
          {profile && <GroupOrder group={group} />}
          <nav aria-label="Account" className="account-nav">
            {profile ? (
              <>
                <button
                  className="button nav-button"
                  aria-label={profile.city ? `Profile, ${profile.city}` : 'Set profile'}
                  onClick={() => setDialog('profile')}
                  disabled={working}
                >
                  {profile.city ? <MapPin size={17} /> : <UserRound size={17} />}
                  <span>{profile.city || 'Set profile'}</span>
                </button>
                <button
                  className="icon-button logout-button"
                  aria-label="Sign out"
                  disabled={working}
                  onClick={signOut}
                >
                  <LogOut size={19} />
                </button>
              </>
            ) : (
              <button
                className="button nav-button"
                onClick={() => setDialog('login')}
                disabled={restoring}
              >
                <UserRound size={17} />
                Sign in
              </button>
            )}
          </nav>
        </header>

        <main className="page-width" id="top">
          <ConciergeHero
            draft={draft}
            setDraft={setDraft}
            send={send}
            working={working}
            restoring={restoring}
            error={error}
            profile={profile}
            order={order}
            typing={typing}
          />
          <div className="workspace">
            <Chat
              profile={profile}
              entries={entries}
              liveText={liveText}
              suggestions={suggestions}
              cart={cart}
              preview={preview}
              draft={draft}
              setDraft={setDraft}
              send={send}
              working={working}
              restoring={restoring}
              error={error}
              typing={typing}
            />
            <div className="order-column">
              <OrderPanel
                refreshControl={profile && <RefreshCart group={group} />}
                stale={group.stale}
                cart={cart}
                hasSuggestions={suggestions.length > 0}
                newOrder={newOrder}
                typing={typing}
                preview={preview}
                order={order}
                working={working || restoring}
                send={send}
              />
            </div>
          </div>
        </main>

        {(dialog === 'login' || dialog === 'signup') && (
          <AuthDialog
            key={dialog}
            mode={dialog}
            close={() => setDialog(null)}
            switchMode={() => setDialog(dialog === 'login' ? 'signup' : 'login')}
            submit={authenticate}
          />
        )}
        {dialog === 'profile' && profile && (
          <ProfileDialog profile={profile} close={() => setDialog(null)} submit={saveProfile} />
        )}
        <footer className="site-footer page-width">
          <span>twiggy. / Genie</span>
          <p>A considered meal, from first thought to last bite.</p>
        </footer>
        <ConciergeNotification order={order} error={error} typing={typing} />
      </div>
    </MotionConfig>
  );
}
