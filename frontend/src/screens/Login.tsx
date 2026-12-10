import { useState, type FormEvent } from "react";
import { api, ApiError, login } from "../lib/api";
import type { Me } from "../lib/types";
import { useAuth } from "../stores/auth";

export function Login() {
  const setSession = useAuth((s) => s.setSession);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const token = await login(username, password);
      useAuth.setState({ token });          // so the next call is authenticated
      const me = await api<Me>("/auth/me");
      setSession(token, me);
    } catch (err) {
      useAuth.setState({ token: null });
      setError(err instanceof ApiError ? err.message : "Sign-in failed");
    } finally { setBusy(false); }
  }

  return (
    <div className="h-full grid place-items-center grid-bg">
      <form onSubmit={submit} className="panel w-[340px] p-6 space-y-4 animate-fadeIn" aria-label="Sign in">
        <div>
          <h1 className="text-[22px] tracking-[0.34em] font-medium">ATLAS</h1>
          <p className="text-fg-faint text-[11px] mt-1">Autonomous Temporal &amp; Linked Analysis System</p>
        </div>
        <label className="block"><span className="text-[10.5px] uppercase tracking-[0.14em] text-fg-dim">Username</span>
          <input className="input mt-1" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required maxLength={64} /></label>
        <label className="block"><span className="text-[10.5px] uppercase tracking-[0.14em] text-fg-dim">Password</span>
          <input className="input mt-1" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></label>
        {error && <p role="alert" className="text-anomaly text-[12px]">{error}</p>}
        <button className="btn btn-primary w-full justify-center" disabled={busy}>{busy ? "Authenticating…" : "Authenticate"}</button>
        <p className="text-[10.5px] text-fg-faint leading-snug">Authorised use only. All sessions and actions are recorded in a tamper-evident audit log.</p>
      </form>
    </div>
  );
}
