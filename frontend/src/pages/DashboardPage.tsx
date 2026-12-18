import { FormEvent, useEffect, useState } from "react";
import { api, League, MatchFormat } from "../api/client";

interface DashboardPageProps {
  token: string;
  onSelectLeague: (leagueId: string) => void;
}

export function DashboardPage({ token, onSelectLeague }: DashboardPageProps) {
  const [leagues, setLeagues] = useState<League[]>([]);
  const [availableFormats, setAvailableFormats] = useState<MatchFormat[]>(["T20", "ODI", "TEST"]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create league form
  const [leagueName, setLeagueName] = useState("");
  const [createTeamName, setCreateTeamName] = useState("");
  const [format, setFormat] = useState<MatchFormat>("T20");
  const [draftType, setDraftType] = useState<"snake" | "auction">("snake");
  const [maxTeams, setMaxTeams] = useState(8);

  // Join league form
  const [inviteCode, setInviteCode] = useState("");
  const [joinTeamName, setJoinTeamName] = useState("");

  async function loadLeagues() {
    try {
      const [data, fmtRes] = await Promise.all([
        api.listLeagues(token),
        api.listAvailableFormats(token),
      ]);
      setLeagues(data);
      setAvailableFormats(fmtRes.available_formats);
      if (
        fmtRes.available_formats.length > 0 &&
        !fmtRes.available_formats.includes(format)
      ) {
        setFormat(fmtRes.available_formats[0]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load leagues");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadLeagues();
  }, [token]);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const created = await api.createLeague(token, {
        name: leagueName,
        team_name: createTeamName,
        format,
        max_teams: maxTeams,
        rules: {
          squad_size: 12,
          min_squad: 11,
          max_squad: 12,
          role_minimums: { opener: 2, middle_order: 4, wk: 2, all_rounder: 2, pace: 3, spin: 2 },
          pick_timer_seconds: 60,
          draft_type: draftType,
          purse: 150,
          auction_budget: 150,
        },
      });
      onSelectLeague(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create league");
    }
  }

  async function handleJoin(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const joined = await api.joinLeague(token, inviteCode, joinTeamName);
      onSelectLeague(joined.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to join league");
    }
  }

  return (
    <div className="space-y-8">
      {error && (
        <div className="text-sm text-rose-400 bg-rose-950/50 border border-rose-900 rounded-lg px-4 py-3">
          {error}
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-6">
        <form
          onSubmit={handleCreate}
          className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4"
        >
          <h2 className="text-base font-semibold text-white">Create a League</h2>
          <div>
            <label className="block text-xs text-slate-400 mb-1">League Name</label>
            <input
              type="text"
              required
              minLength={3}
              value={leagueName}
              onChange={(e) => setLeagueName(e.target.value)}
              placeholder="Sunday Night T20"
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="block text-xs text-slate-400 mb-1">Your Team Name</label>
            <input
              type="text"
              required
              minLength={2}
              value={createTeamName}
              onChange={(e) => setCreateTeamName(e.target.value)}
              placeholder="Royal Strikers"
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
            />
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="block text-xs text-slate-400 mb-1">Format</label>
              {availableFormats.length === 0 ? (
                <div className="px-3 py-2 rounded-lg bg-amber-950/50 border border-amber-800 text-xs text-amber-300">
                  Ratings not built yet
                </div>
              ) : (
                <select
                  value={format}
                  onChange={(e) => setFormat(e.target.value as MatchFormat)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
                >
                  {availableFormats.map((f) => (
                    <option key={f} value={f}>
                      {f === "TEST" ? "Test" : f}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Draft Type</label>
              <select
                value={draftType}
                onChange={(e) => setDraftType(e.target.value as "snake" | "auction")}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
              >
                <option value="snake">Snake</option>
                <option value="auction">Auction</option>
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Max Teams</label>
              <input
                type="number"
                min={4}
                max={10}
                value={maxTeams}
                onChange={(e) => setMaxTeams(Number(e.target.value))}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
              />
            </div>
          </div>
          <button
            type="submit"
            className="w-full py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-sm font-medium transition"
          >
            Create League
          </button>
        </form>

        <form
          onSubmit={handleJoin}
          className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4 flex flex-col justify-between"
        >
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-white">Join with Invite Code</h2>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Invite Code</label>
              <input
                type="text"
                required
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
                placeholder="ABCD2345"
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm uppercase tracking-widest focus:border-emerald-500 focus:outline-none"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Your Team Name</label>
              <input
                type="text"
                required
                minLength={2}
                value={joinTeamName}
                onChange={(e) => setJoinTeamName(e.target.value)}
                placeholder="Coastal XI"
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm focus:border-emerald-500 focus:outline-none"
              />
            </div>
          </div>
          <button
            type="submit"
            className="w-full py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-sm font-medium transition"
          >
            Join League
          </button>
        </form>
      </div>

      <section className="space-y-3">
        <h2 className="text-base font-semibold text-white">Your Leagues</h2>
        {loading ? (
          <p className="text-sm text-slate-400">Loading leagues...</p>
        ) : leagues.length === 0 ? (
          <p className="text-sm text-slate-400 bg-slate-900/50 border border-slate-800 rounded-xl p-6">
            You haven&apos;t joined any leagues yet. Create one or enter an invite code above.
          </p>
        ) : (
          <div className="grid sm:grid-cols-2 gap-4">
            {leagues.map((league) => (
              <button
                key={league.id}
                onClick={() => onSelectLeague(league.id)}
                className="text-left bg-slate-900 hover:bg-slate-800/80 border border-slate-800 rounded-xl p-4 transition"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-white">{league.name}</span>
                  <span className="text-xs px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800">
                    {league.format}
                  </span>
                </div>
                <div className="mt-2 text-xs text-slate-400 flex items-center justify-between">
                  <span>
                    {league.team_count} / {league.max_teams} teams
                  </span>
                  <span className="uppercase">{league.status}</span>
                </div>
              </button>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
