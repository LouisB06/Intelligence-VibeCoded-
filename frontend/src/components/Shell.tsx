import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../stores/auth";
import { useSystem } from "../stores/system";
import { usePolling } from "../lib/usePolling";
import { StatusDot } from "./Badges";

export const NAV = [
  { to: "/", label: "Command Centre", n: "01", phase: 0 },
  { to: "/map", label: "Global Map", n: "02", phase: 0 },
  { to: "/graph", label: "Entity Graph", n: "03", phase: 0 },
  { to: "/investigations", label: "Investigations", n: "04", phase: 0 },
  { to: "/search", label: "Intelligence Search", n: "05", phase: 2 },
  { to: "/discovery", label: "Discovery Centre", n: "06", phase: 0 },
  { to: "/simulation", label: "Simulation Lab", n: "07", phase: 0 },
  { to: "/data", label: "Data Operations", n: "08", phase: 2 },
  { to: "/observatory", label: "System Observatory", n: "09", phase: 0 },
] as const;

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(t); }, []);
  return <span className="font-mono text-fg-dim tabular-nums">{now.toISOString().slice(0, 19).replace("T", " ")}Z</span>;
}

export function Shell() {
  const { me, logout } = useAuth();
  const { refresh, apiReachable } = useSystem();
  usePolling(refresh, 5000);

  return (
    <div className="h-full flex">
      <aside className="w-56 shrink-0 bg-ink-900 border-r border-line flex flex-col">
        <div className="px-4 pt-4 pb-3 border-b border-line">
          <div className="flex items-center gap-2">
            <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden><circle cx="16" cy="16" r="13" fill="none" stroke="#2dd4ee" strokeWidth="2" /><ellipse cx="16" cy="16" rx="13" ry="5" fill="none" stroke="#4c8dff" strokeWidth="1" opacity=".7" /><circle cx="16" cy="16" r="3" fill="#2dd4ee" /></svg>
            <span className="text-[17px] tracking-[0.32em] font-medium text-fg">ATLAS</span>
          </div>
          <p className="mt-1.5 text-[10px] leading-tight text-fg-faint">Understand the connections others miss.</p>
        </div>
        <nav className="flex-1 overflow-y-auto py-2" aria-label="Primary">
          {NAV.map((i) => (
            <NavLink key={i.to} to={i.to} end={i.to === "/"} className={({ isActive }) =>
              `flex items-center gap-2.5 px-4 h-8 text-[12.5px] border-l-2 transition-colors ${isActive ? "border-cyan-atlas bg-cyan-atlas/5 text-fg" : "border-transparent text-fg-dim hover:text-fg hover:bg-ink-700"}`}>
              <span className="font-mono text-[10px] text-fg-faint">{i.n}</span>
              <span className="flex-1">{i.label}</span>
              {i.phase > 0 && <span className="text-[9px] font-mono text-fg-faint border border-line px-1 rounded-sm" title={`Not implemented — scheduled for Phase ${i.phase}`}>P{i.phase}</span>}
            </NavLink>
          ))}
        </nav>
        <div className="px-4 py-3 border-t border-line text-[10.5px] text-fg-faint space-y-1">
          <div className="flex gap-2 items-center"><StatusDot status={apiReachable === null ? "UNKNOWN" : apiReachable ? "UP" : "DOWN"} pulse /> API {apiReachable === null ? "connecting" : apiReachable ? "connected" : "unreachable"}</div>
          <div>P# = module not yet implemented</div>
        </div>
      </aside>
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-10 shrink-0 border-b border-line bg-ink-900 flex items-center justify-between px-4 text-[11.5px]">
          <span className="text-fg-faint tracking-wide">Autonomous Temporal &amp; Linked Analysis System</span>
          <div className="flex items-center gap-4"><Clock />
            <span className="text-fg-dim">{me?.username} <span className="text-cyan-atlas/80 uppercase text-[10px] tracking-wider ml-1">{me?.role}</span></span>
            <button className="btn h-6" onClick={logout}>Sign out</button>
          </div>
        </header>
        <main className="flex-1 min-h-0 overflow-auto grid-bg p-4"><Outlet /></main>
      </div>
    </div>
  );
}
