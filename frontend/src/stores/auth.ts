import { create } from "zustand";
import type { Me } from "../lib/types";

const KEY = "atlas.token";

interface AuthState {
  token: string | null;
  me: Me | null;
  setSession: (token: string, me: Me) => void;
  setMe: (me: Me) => void;
  logout: () => void;
  can: (permission: string) => boolean;
}

export const useAuth = create<AuthState>((set, get) => ({
  token: sessionStorage.getItem(KEY),
  me: null,
  setSession: (token, me) => { sessionStorage.setItem(KEY, token); set({ token, me }); },
  setMe: (me) => set({ me }),
  logout: () => { sessionStorage.removeItem(KEY); set({ token: null, me: null }); },
  can: (p) => get().me?.permissions.includes(p) ?? false,
}));
