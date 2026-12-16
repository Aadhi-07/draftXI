import { useEffect, useState } from "react";
import { api, TokenResponse, User } from "./api/client";
import { Layout } from "./components/Layout";
import { AuthPage } from "./pages/AuthPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DraftRoomPage } from "./pages/DraftRoomPage";
import { LeagueLobbyPage } from "./pages/LeagueLobbyPage";
import { SeasonPage } from "./pages/SeasonPage";

const TOKEN_KEY = "draftxi_token";

export function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));
  const [user, setUser] = useState<User | null>(null);
  const [selectedLeagueId, setSelectedLeagueId] = useState<string | null>(null);
  const [view, setView] = useState<"lobby" | "draft" | "season">("lobby");
  const [checkingAuth, setCheckingAuth] = useState(Boolean(token));

  useEffect(() => {
    if (!token) {
      setUser(null);
      setCheckingAuth(false);
      return;
    }
    api
      .me(token)
      .then((u) => setUser(u))
      .catch(() => {
        localStorage.removeItem(TOKEN_KEY);
        setToken(null);
        setUser(null);
      })
      .finally(() => setCheckingAuth(false));
  }, [token]);

  function handleAuth(res: TokenResponse) {
    localStorage.setItem(TOKEN_KEY, res.access_token);
    setToken(res.access_token);
    setUser(res.user);
  }

  function handleLogout() {
    localStorage.removeItem(TOKEN_KEY);
    setToken(null);
    setUser(null);
    setSelectedLeagueId(null);
    setView("lobby");
  }

  return (
    <Layout
      user={user}
      onLogout={handleLogout}
      onGoHome={() => {
        setSelectedLeagueId(null);
        setView("lobby");
      }}
    >
      {checkingAuth ? (
        <p className="text-sm text-slate-400">Loading...</p>
      ) : !token || !user ? (
        <AuthPage onAuth={handleAuth} />
      ) : selectedLeagueId && view === "draft" ? (
        <DraftRoomPage
          token={token}
          leagueId={selectedLeagueId}
          currentUser={user}
          onBack={() => setView("lobby")}
        />
      ) : selectedLeagueId && view === "season" ? (
        <SeasonPage
          token={token}
          leagueId={selectedLeagueId}
          currentUser={user}
          onBack={() => setView("lobby")}
        />
      ) : selectedLeagueId ? (
        <LeagueLobbyPage
          token={token}
          leagueId={selectedLeagueId}
          currentUser={user}
          onBack={() => setSelectedLeagueId(null)}
          onEnterDraft={() => setView("draft")}
          onEnterSeason={() => setView("season")}
        />
      ) : (
        <DashboardPage
          token={token}
          onSelectLeague={(id) => {
            setSelectedLeagueId(id);
            setView("lobby");
          }}
        />
      )}
    </Layout>
  );
}

export default App;
