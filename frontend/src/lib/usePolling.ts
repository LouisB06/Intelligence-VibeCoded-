import { useEffect } from "react";

/** Calls fn immediately and every `ms` while the tab is visible. */
export function usePolling(fn: () => void | Promise<void>, ms: number): void {
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    const tick = () => { if (document.visibilityState === "visible") void fn(); };
    tick();
    timer = setInterval(tick, ms);
    document.addEventListener("visibilitychange", tick);
    return () => { if (timer) clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
  }, [fn, ms]);
}
