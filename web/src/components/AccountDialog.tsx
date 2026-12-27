import { ArrowUpRight, LocateFixed, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { errorMessage } from '../api';
import { ALLERGEN_LABELS, CITY_CENTRES } from '../data';
import type { Diet, Profile, ProfileInput } from '../types';

type ModalProps = Readonly<{
  title: string;
  busy: boolean;
  close: () => void;
  children: ReactNode;
}>;

function Modal({ title, busy, close, children }: ModalProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      className="modal"
      aria-labelledby="modal-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) close();
      }}
    >
      <div className="modal-heading">
        <h2 id="modal-title">{title}</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="Close dialog"
          onClick={close}
          disabled={busy}
        >
          <X size={20} />
        </button>
      </div>
      {children}
    </dialog>
  );
}

type AuthDialogProps = Readonly<{
  mode: 'login' | 'signup';
  close: () => void;
  switchMode: () => void;
  submit: (mode: 'login' | 'signup', email: string, password: string) => Promise<void>;
}>;

export function AuthDialog({ mode, close, switchMode, submit }: AuthDialogProps) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const signup = mode === 'signup';
  const action = signup ? 'Create account' : 'Sign in';

  async function authenticate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      await submit(mode, String(form.get('email')), String(form.get('password')));
    } catch (problem) {
      setError(errorMessage(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={action} busy={busy} close={close}>
      <form className="form-stack" onSubmit={authenticate}>
        <label htmlFor="email">Email</label>
        <input
          id="email"
          name="email"
          type="email"
          autoComplete="email"
          maxLength={254}
          required
          autoFocus
        />
        <label htmlFor="password">Password</label>
        <input
          id="password"
          name="password"
          type="password"
          autoComplete={signup ? 'new-password' : 'current-password'}
          minLength={signup ? 12 : 1}
          maxLength={128}
          required
        />
        {signup && <p className="field-note">Use at least 12 characters.</p>}
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="button accent-button form-submit" disabled={busy}>
          {busy ? 'Please wait…' : action}
          <ArrowUpRight size={17} />
        </button>
        <p className="field-note">
          {signup ? 'Already have an account?' : 'New to Twiggy?'}{' '}
          <button type="button" className="text-button" onClick={switchMode} disabled={busy}>
            {signup ? 'Sign in' : 'Create an account'}
          </button>
        </p>
      </form>
    </Modal>
  );
}

type ProfileDialogProps = Readonly<{
  profile: Profile;
  close: () => void;
  submit: (update: ProfileInput) => Promise<void>;
}>;

export function ProfileDialog({ profile, close, submit }: ProfileDialogProps) {
  const [city, setCity] = useState(profile.city ?? '');
  const [address, setAddress] = useState(profile.address ?? '');
  const [lat, setLat] = useState<string>(profile.lat?.toString() ?? '');
  const [lng, setLng] = useState<string>(profile.lng?.toString() ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  function useCityCentre() {
    const coordinates = CITY_CENTRES[city];
    if (!coordinates) return;
    setLat(String(coordinates[0]));
    setLng(String(coordinates[1]));
    setAddress(`${city} city centre (demo)`);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const budget = String(form.get('budget')).trim();
    setBusy(true);
    setError('');
    try {
      await submit({
        city: city || null,
        address: address.trim() || null,
        lat: lat ? Number(lat) : null,
        lng: lng ? Number(lng) : null,
        diet: form.get('diet') as Diet,
        allergens: form.getAll('allergen').map(String),
        default_budget: budget ? Number(budget) : null,
      });
    } catch (problem) {
      setError(errorMessage(problem));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title="Your profile" busy={busy} close={close}>
      <form className="form-stack" onSubmit={save}>
        <div className="form-columns">
          <div className="form-field">
            <label htmlFor="profile-city">City</label>
            <select
              id="profile-city"
              name="city"
              value={city}
              onChange={(event) => {
                setCity(event.target.value);
                setLat('');
                setLng('');
                if (address.endsWith(' city centre (demo)')) setAddress('');
              }}
              required
            >
              <option value="">Choose a city</option>
              {Object.keys(CITY_CENTRES).map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </div>
          <div className="form-field">
            <label htmlFor="profile-diet">Diet</label>
            <select id="profile-diet" name="diet" defaultValue={profile.diet}>
              <option value="nonveg">No restriction</option>
              <option value="veg">Vegetarian</option>
              <option value="eggetarian">Eggetarian</option>
              <option value="jain">Jain</option>
            </select>
          </div>
        </div>
        <label>
          Delivery address
          <input
            name="address"
            autoComplete="street-address"
            value={address}
            onChange={(event) => {
              setAddress(event.target.value);
              setLat('');
              setLng('');
            }}
            maxLength={500}
          />
        </label>
        <div className="form-columns">
          <label>
            Latitude
            <input
              name="lat"
              type="number"
              inputMode="decimal"
              step="any"
              min={-90}
              max={90}
              value={lat}
              onChange={(event) => setLat(event.target.value)}
            />
          </label>
          <label>
            Longitude
            <input
              name="lng"
              type="number"
              inputMode="decimal"
              step="any"
              min={-180}
              max={180}
              value={lng}
              onChange={(event) => setLng(event.target.value)}
            />
          </label>
        </div>
        <button
          type="button"
          className="text-button location-shortcut"
          disabled={!city}
          onClick={useCityCentre}
        >
          <LocateFixed size={16} /> Use city centre for demo
        </button>
        <p className="field-note">An address and coordinates are needed for an ETA and checkout.</p>
        <label>
          Default budget (₹)
          <input
            name="budget"
            type="number"
            min={1}
            max={2147483647}
            step={1}
            defaultValue={profile.default_budget ?? ''}
            placeholder="Optional"
          />
        </label>
        <fieldset className="allergens">
          <legend>Allergens to avoid</legend>
          <div>
            {Object.entries(ALLERGEN_LABELS).map(([key, name]) => (
              <label key={key}>
                <input
                  type="checkbox"
                  name="allergen"
                  value={key}
                  defaultChecked={profile.allergens.includes(key)}
                />
                {name}
              </label>
            ))}
          </div>
        </fieldset>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="button accent-button form-submit" disabled={busy}>
          {busy ? 'Saving…' : 'Save profile'}
          <ArrowUpRight size={17} />
        </button>
      </form>
    </Modal>
  );
}
