import { Suspense, lazy } from "react";
import { Navigate, NavLink, Outlet, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth.jsx";
import { Loading } from "./components/ui.jsx";

const Alerts = lazy(() => import("./pages/Alerts.jsx"));
const Assistant = lazy(() => import("./pages/Assistant.jsx"));
const Beds = lazy(() => import("./pages/Beds.jsx"));
const Documents = lazy(() => import("./pages/Documents.jsx"));
const Login = lazy(() => import("./pages/Login.jsx"));
const Overview = lazy(() => import("./pages/Overview.jsx"));
const PatientDetail = lazy(() => import("./pages/PatientDetail.jsx"));
const Patients = lazy(() => import("./pages/Patients.jsx"));
const Queue = lazy(() => import("./pages/Queue.jsx"));

// Which roles see which page. The API enforces the real rules; this only hides dead ends.
const NAV = [
  { to: "/", label: "Overview", roles: ["ADMIN", "DOCTOR", "STAFF"], end: true },
  { to: "/queue", label: "Queues", roles: ["ADMIN", "DOCTOR", "STAFF"] },
  { to: "/beds", label: "Beds", roles: ["ADMIN", "DOCTOR", "STAFF"] },
  { to: "/patients", label: "Patients", roles: ["ADMIN", "DOCTOR", "STAFF"] },
  { to: "/alerts", label: "Alerts", roles: ["ADMIN", "STAFF"] },
  { to: "/assistant", label: "Assistant", roles: ["ADMIN"] },
  { to: "/documents", label: "Policies", roles: ["ADMIN", "DOCTOR", "STAFF"] },
];

function Shell() {
  const { user, signOut } = useAuth();
  return (
    <div className="shell">
      <aside className="rail">
        <div className="brand">Care<span>Flow</span></div>
        <nav aria-label="Main">
          {NAV.filter((n) => n.roles.includes(user.role)).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end}>{n.label}</NavLink>
          ))}
        </nav>
        <div className="who">
          {user.name}
          <div>{user.role.charAt(0) + user.role.slice(1).toLowerCase()}</div>
          <button className="quiet" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <main id="main"><Suspense fallback={<Loading />}><Outlet /></Suspense></main>
    </div>
  );
}

function RequireAuth() {
  const { user, ready } = useAuth();
  if (!ready) return <main><Loading what="your session" /></main>;
  return user ? <Shell /> : <Navigate to="/login" replace />;
}

export default function App() {
  const { user } = useAuth();
  return (
    <Suspense fallback={<Loading />}>
    <Routes>
      <Route path="/login" element={user ? <Navigate to="/" replace /> : <Login />} />
      <Route element={<RequireAuth />}>
        <Route index element={<Overview />} />
        <Route path="queue" element={<Queue />} />
        <Route path="beds" element={<Beds />} />
        <Route path="patients" element={<Patients />} />
        <Route path="patients/:id" element={<PatientDetail />} />
        <Route path="alerts" element={<Alerts />} />
        <Route path="assistant" element={<Assistant />} />
        <Route path="documents" element={<Documents />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </Suspense>
  );
}
