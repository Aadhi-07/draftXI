import { useEffect, useState } from "react";
import { api, MatchFormat, User } from "../api/client";
import { LeagueStoreState } from "../hooks/useLeagueSocket";

interface LeagueLobbyPageProps {
  token: string;
  leagueId: string;
  currentUser: User;
  leagueStore: LeagueStoreState;
  onBack: () => void;
  onEnterDraft: () => void;
  onEnterSeason: () => void;
}

export function LeagueLobbyPage({
  token,
  leagueId,
  currentUser,
  leagueStore,
  onBack,
  onEnterDraft,
  onEnterSeason,
}: LeagueLobbyPageProps) {
  const { league, onlineUserIds, readyUserIds, socketStatus, send, setLeagueLocal } = leagueStore;
  const [availableFormats, setAvailableFormats] = useState<MatchFormat[]>(["T20", "ODI", "TEST"]);
  const [editingRules, setEditingRules] = useState(false);
  const [editTimer, setEditTimer] = useState(60);
  const [editFormat, setEditFormat] = useState<MatchFormat>("T20");
  const [editMaxTeams, setEditMaxTeams] = useState(8);
  const [editPurse, setEditPurse] = useState(150);
  const [editLockMins, setEditLockMins] = useState(30);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listAvailableFormats(token)
      .then((fmtRes) => setAvailableFormats(fmtRes.available_formats))
      .catch(() => {});
  }, [token]);

  async function handleKick(teamId: string) {
    try {
      const updated = await api.kickTeam(token, leagueId, teamId);
      setLeagueLocal(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to kick team");
    }
  }

  async function handleStartDraft() {
    try {
      await api.startDraft(token, leagueId);
      onEnterDraft();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start draft");
    }
  }

  if (error) {
    return (
      <div className="space-y-4">
        <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
          &larr; Back to dashboard
        </button>
        <div className="text-sm text-rose-400 bg-rose-950/50 border border-rose-900 rounded-lg px-4 py-3">
          {error}
        </div>
      </div>
    );
  }

  if (!league) {
    return <p className="text-sm text-slate-400">Loading league lobby...</p>;
  }

  const isCommissioner = league.commissioner_id === currentUser.id;

  return (
    <div className="space-y-6">
      <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
        &larr; Back to dashboard
      </button>

      <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-white">{league.name}</h1>
            <span className="text-xs px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800">
              {league.format}
            </span>
            <span className="text-xs px-2 py-0.5 rounded bg-slate-800 text-slate-300">
              {league.status}
            </span>
          </div>
          <p className="text-sm text-slate-400 mt-1">
            {league.team_count} of {league.max_teams} teams joined &middot; Squad{" "}
            {league.rules.min_squad ?? 11}&ndash;{league.rules.max_squad ?? league.rules.squad_size}
            {league.rules.draft_type === "auction" && (
              <>
                {" "}
                &middot; Purse{" "}
                <strong className="text-emerald-400">
                  {league.rules.purse ?? league.rules.auction_budget ?? 150}
                </strong>
                {league.status !== "LOBBY" && (
                  <span className="ml-1.5" title="Purse locked after start">
                    &#128274;
                  </span>
                )}
              </>
            )}{" "}
            &middot; {league.rules.pick_timer_seconds}s timer &middot; Lineup lock{" "}
            {league.rules.lineup_lock_minutes ?? 30}m before sim
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="bg-slate-950 border border-slate-800 rounded-lg px-4 py-2 text-center">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">Invite Code</div>
            <div className="text-lg font-mono font-bold tracking-widest text-emerald-400">
              {league.invite_code}
            </div>
          </div>
          {league.status === "DRAFTING" && (
            <button
              onClick={onEnterDraft}
              className="px-4 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-sm font-semibold text-white transition"
            >
              Enter Draft Room
            </button>
          )}
          {(league.status === "IN_SEASON" || league.status === "COMPLETED") && (
            <button
              onClick={async () => {
                try {
                  if (isCommissioner) {
                    await api.startSeason(token, leagueId).catch(() => {});
                  }
                  onEnterSeason();
                } catch {
                  onEnterSeason();
                }
              }}
              className="px-4 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-sm font-semibold text-white transition"
            >
              Open Season Hub
            </button>
          )}
          {isCommissioner && league.status === "LOBBY" && (
            <>
              <button
                onClick={() => {
                  setEditTimer(league.rules.pick_timer_seconds);
                  setEditFormat(league.format);
                  setEditMaxTeams(league.max_teams);
                  setEditPurse(league.rules.purse ?? league.rules.auction_budget ?? 150);
                  setEditingRules((v) => !v);
                }}
                className="px-3 py-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 transition"
              >
                Edit Rules
              </button>
              <button
                onClick={handleStartDraft}
                disabled={league.team_count < 4}
                title={league.team_count < 4 ? "Need at least 4 teams to start" : "Start Draft"}
                className="px-4 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-sm font-semibold text-white transition"
              >
                Start Draft
              </button>
            </>
          )}
        </div>
      </div>

      {editingRules && isCommissioner && league.status === "LOBBY" && (
        <div className="bg-slate-900 border border-slate-700 rounded-xl p-4 flex flex-wrap items-end gap-4 text-xs">
          <div>
            <label className="block text-slate-400 mb-1">Format</label>
            <select
              value={editFormat}
              onChange={(e) => setEditFormat(e.target.value as MatchFormat)}
              className="px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-slate-200"
            >
              {(availableFormats.length > 0 ? availableFormats : ["T20", "ODI", "TEST"] as MatchFormat[]).map((f) => (
                <option key={f} value={f}>
                  {f === "TEST" ? "Test" : f}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Max Teams</label>
            <input
              type="number"
              min={Math.max(4, league.team_count)}
              max={10}
              value={editMaxTeams}
              onChange={(e) => setEditMaxTeams(Number(e.target.value))}
              className="w-20 px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-slate-200"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Pick Timer (s)</label>
            <input
              type="number"
              min={15}
              max={300}
              value={editTimer}
              onChange={(e) => setEditTimer(Number(e.target.value))}
              className="w-24 px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-slate-200"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Purse (50&ndash;1000)</label>
            <div className="flex flex-wrap items-center gap-1.5">
              {[100, 150, 200, 250].map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => setEditPurse(preset)}
                  className={`px-2.5 py-1.5 rounded border ${
                    editPurse === preset
                      ? "bg-emerald-600 border-emerald-500 text-white font-semibold"
                      : "bg-slate-950 border-slate-800 text-slate-300"
                  }`}
                >
                  {preset}
                </button>
              ))}
              <input
                type="number"
                min={50}
                max={1000}
                value={editPurse}
                onChange={(e) => setEditPurse(Number(e.target.value))}
                className="w-20 px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-slate-200"
              />
              <div>
                <label className="block text-slate-400 mb-1">Lineup Lock (min)</label>
                <input
                  type="number"
                  min={1}
                  max={240}
                  value={editLockMins}
                  onChange={(e) => setEditLockMins(Number(e.target.value))}
                  className="w-20 px-2.5 py-1.5 rounded bg-slate-950 border border-slate-800 text-slate-200"
                />
              </div>
            </div>
          </div>
          <button
            onClick={async () => {
              try {
                const updated = await api.updateLeagueRules(token, leagueId, {
                  format: editFormat,
                  max_teams: editMaxTeams,
                  rules: {
                    ...league.rules,
                    pick_timer_seconds: editTimer,
                    purse: editPurse,
                    auction_budget: editPurse,
                    lineup_lock_minutes: editLockMins,
                  },
                });
                setLeagueLocal(updated);
                setEditingRules(false);
              } catch (err) {
                setError(err instanceof Error ? err.message : "Failed to update rules");
              }
            }}
            className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
          >
            Save Rules
          </button>
        </div>
      )}

      <div className="grid md:grid-cols-3 gap-6">
        <div className="md:col-span-2 bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">Teams in Lobby</h2>
            <div className="flex items-center gap-2">
              <span
                className={`text-[11px] px-2 py-0.5 rounded-full border ${
                  socketStatus === "connected"
                    ? "bg-emerald-950/60 text-emerald-300 border-emerald-800"
                    : "bg-amber-950/60 text-amber-300 border-amber-800"
                }`}
              >
                {socketStatus === "connected" ? "Live" : "Reconnecting..."}
              </span>
              {league.status === "LOBBY" && (
                <button
                  type="button"
                  onClick={() => send({ type: "toggle_ready" })}
                  className={`text-xs px-3 py-1 rounded-lg font-medium transition ${
                    readyUserIds.includes(currentUser.id)
                      ? "bg-emerald-600 text-white"
                      : "bg-slate-800 hover:bg-slate-700 text-slate-200"
                  }`}
                >
                  {readyUserIds.includes(currentUser.id) ? "Ready ✓" : "Ready Up"}
                </button>
              )}
            </div>
          </div>
          <ul className="divide-y divide-slate-800">
            {league.teams.map((team) => {
              const isOnline = onlineUserIds.includes(team.user_id);
              const isReady = readyUserIds.includes(team.user_id);
              return (
                <li key={team.id} className="py-3 flex items-center justify-between">
                  <div>
                    <div className="font-medium text-white flex items-center gap-2">
                      <span
                        title={isOnline ? "Online" : "Offline"}
                        className={`inline-block w-2 h-2 rounded-full ${
                          isOnline ? "bg-emerald-400" : "bg-slate-600"
                        }`}
                      />
                      {team.team_name}
                      {team.user_id === league.commissioner_id && (
                        <span className="text-[11px] px-2 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-800">
                          Commissioner
                        </span>
                      )}
                      {isReady && (
                        <span className="text-[11px] px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800">
                          Ready
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-slate-400 ml-4">Manager: {team.username}</div>
                  </div>
                  {isCommissioner && team.user_id !== currentUser.id && league.status === "LOBBY" && (
                    <button
                      onClick={() => handleKick(team.id)}
                      className="text-xs px-2.5 py-1 rounded bg-rose-950 hover:bg-rose-900 text-rose-300 border border-rose-800"
                    >
                      Kick
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-white">Squad Role Slots (Max {league.rules.max_squad ?? 12})</h2>
          <dl className="text-sm space-y-2 text-slate-300">
            <div className="flex justify-between">
              <dt className="text-slate-400">Openers</dt>
              <dd>{league.rules.role_minimums.opener}</dd>
            </div>
            {league.rules.role_minimums.middle_order !== undefined && (
              <div className="flex justify-between">
                <dt className="text-slate-400">Middle Order</dt>
                <dd>{league.rules.role_minimums.middle_order}</dd>
              </div>
            )}
            <div className="flex justify-between">
              <dt className="text-slate-400">Wicketkeepers</dt>
              <dd>{league.rules.role_minimums.wk}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-400">All-rounders</dt>
              <dd>{league.rules.role_minimums.all_rounder}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-400">Pace bowlers</dt>
              <dd>{league.rules.role_minimums.pace}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-400">Spin bowlers</dt>
              <dd>{league.rules.role_minimums.spin}</dd>
            </div>
          </dl>
        </div>
      </div>
    </div>
  );
}
