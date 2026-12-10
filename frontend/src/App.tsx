import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { api } from "./lib/api";
import type { Me } from "./lib/types";
import { CommandCentre } from "./screens/CommandCentre";
import { Discovery } from "./screens/Discovery";
import { Investigations } from "./screens/Investigations";
import { SimulationLab } from "./screens/SimulationLab";
import { EntityGraph } from "./screens/EntityGraph";
import { GlobalMap } from "./screens/GlobalMap";
import { DataOps } from "./screens/DataOps";
import { Login } from "./screens/Login";
import { Observatory } from "./screens/Observatory";
import { Planned } from "./screens/Planned";
import { useAuth } from "./stores/auth";

export function App() {
  const { token, me, setMe } = useAuth();
  useEffect(() => { if (token && !me) api<Me>("/auth/me").then(setMe).catch(() => undefined); }, [token, me, setMe]);

  if (!token) return <Login />;
  if (!me) return <div className="h-full grid place-items-center text-fg-faint">Restoring session…</div>;
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<CommandCentre />} />
          <Route path="map" element={<GlobalMap />} />
          <Route path="graph" element={<EntityGraph />} />
          <Route path="investigations" element={<Investigations />} />
          <Route path="search" element={<Planned id="search" />} />
          <Route path="discovery" element={<Discovery />} />
          <Route path="simulation" element={<SimulationLab />} />
          <Route path="data" element={<DataOps />} />
          <Route path="observatory" element={<Observatory />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
