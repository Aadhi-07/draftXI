import { useEffect, useState } from "react";
import {
  api,
  FixtureItem,
  getSeasonWsUrl,
  MatchDetail,
  SeasonData,
  SquadPlayer,
  User,
} from "../api/client";

interface SeasonPageProps {
  token: string;
  leagueId: string;
  currentUser: User;
  onBack: () => void;
}

export function SeasonPage({ token, leagueId, currentUser, onBack }: SeasonPageProps) {
  const [seasonData, setSeasonData] = useState<SeasonData | null>(null);
  const [squad, setSquad] = useState<SquadPlayer[]>([]);
  const [myTeamId, setMyTeamId] = useState<string | null>(null);
  const [selectedMatch, setSelectedMatch] = useState<MatchDetail | null>(null);
  const [lineupFixture, setLineupFixture] = useState<FixtureItem | null>(null);
  const [selectedXi, setSelectedXi] = useState<string[]>([]);
  const [selectedBowlers, setSelectedBowlers] = useState<number[]>([]);
  const [freeAgents, setFreeAgents] = useState<
    { player_id: string; name: string; primary_role: string; primary_overall: number }[]
  >([]);
  const [dropPlayerId, setDropPlayerId] = useState<string>("");
  const [trades, setTrades] = useState<
    {
      id: string;
      proposer_team_id: string;
      proposer_team_name: string;
      receiver_team_id: string;
      receiver_team_name: string;
      status: string;
    }[]
  >([]);
  const [rosters, setRosters] = useState<
    {
      team_id: string;
      team_name: string;
      players: { player_id: string; name: string; primary_role: string; primary_overall: number }[];
    }[]
  >([]);
  const [tradeTargetTeamId, setTradeTargetTeamId] = useState("");
  const [tradeOfferPid, setTradeOfferPid] = useState("");
  const [tradeRequestPid, setTradeRequestPid] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function loadAll() {
    try {
      const [sData, sq, league, fa, tr, ros] = await Promise.all([
        api.getSeason(token, leagueId),
        api.getMySquad(token, leagueId),
        api.getLeague(token, leagueId),
        api.listFreeAgents(token, leagueId),
        api.listTrades(token, leagueId),
        api.listLeagueRosters(token, leagueId),
      ]);
      setSeasonData(sData);
      setSquad(sq);
      if (sq.length > 0 && !dropPlayerId) setDropPlayerId(sq[sq.length - 1].player_id);
      if (sq.length > 0 && !tradeOfferPid) setTradeOfferPid(sq[0].player_id);
      setFreeAgents(fa);
      setTrades(tr);
      setRosters(ros);
      const mine = league.teams.find((t) => t.user_id === currentUser.id);
      setMyTeamId(mine?.id ?? null);
      const otherTeam = ros.find((r) => r.team_id !== mine?.id);
      if (otherTeam && !tradeTargetTeamId) {
        setTradeTargetTeamId(otherTeam.team_id);
        if (otherTeam.players.length > 0) setTradeRequestPid(otherTeam.players[0].player_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load season");
    }
  }

  useEffect(() => {
    void loadAll();
  }, [token, leagueId]);

  useEffect(() => {
    let cancelled = false;
    let ws: WebSocket | null = null;
    let reconnectTimer: number | undefined;

    function connect() {
      ws = new WebSocket(getSeasonWsUrl(leagueId, token));
      ws.onmessage = (evt) => {
        if (cancelled) return;
        const msg = JSON.parse(evt.data);
        if (msg.type === "fixture_completed") {
          setNotice(`Match completed: ${msg.result_summary}`);
          void loadAll();
        }
      };
      ws.onclose = () => {
        if (!cancelled) {
          reconnectTimer = window.setTimeout(connect, 3000);
        }
      };
    }

    connect();
    const pollId = window.setInterval(() => void loadAll(), 15000);
    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      window.clearInterval(pollId);
      ws?.close();
    };
  }, [leagueId, token]);

  function openLineupEditor(fx: FixtureItem) {
    const initial = squad.slice(0, 11).map((p) => p.player_id);
    const bowlers = squad
      .slice(0, 11)
      .map((p, idx) => (p.bowling_type !== "none" || p.primary_role === "all_rounder" ? idx : -1))
      .filter((i) => i >= 0);
    setSelectedXi(initial);
    setSelectedBowlers(bowlers.length >= 5 ? bowlers : [6, 7, 8, 9, 10]);
    setLineupFixture(fx);
  }

  async function handleSaveLineup() {
    if (!lineupFixture) return;
    setError(null);
    try {
      await api.setLineup(token, lineupFixture.id, selectedXi, selectedBowlers);
      setNotice("Lineup saved!");
      setLineupFixture(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save lineup");
    }
  }

  async function handleSimulateNow(fixtureId: string) {
    setError(null);
    try {
      const res = await api.simulateFixture(token, fixtureId);
      setNotice(res.result_summary);
      await loadAll();
      const detail = await api.getMatch(token, fixtureId);
      setSelectedMatch(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to simulate fixture");
    }
  }

  async function handleViewMatch(fixtureId: string) {
    try {
      const detail = await api.getMatch(token, fixtureId);
      setSelectedMatch(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load match");
    }
  }

  if (!seasonData) {
    return (
      <div className="space-y-4">
        <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
          &larr; Back to league
        </button>
        {error ? (
          <div className="text-sm text-rose-400 bg-rose-950/50 border border-rose-900 rounded-lg px-4 py-3">
            {error}
          </div>
        ) : (
          <p className="text-sm text-slate-400">Loading season...</p>
        )}
      </div>
    );
  }

  const isCommissioner = seasonData.season.commissioner_id === currentUser.id;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
          &larr; Back to league
        </button>
        <span className="text-xs px-2.5 py-1 rounded bg-slate-900 border border-slate-800 text-slate-300">
          Stage: {seasonData.season.status}
        </span>
      </div>

      {seasonData.season.champion_team_name && (
        <div className="bg-amber-950/40 border border-amber-600 rounded-xl p-4 text-center">
          <div className="text-xs uppercase tracking-wider text-amber-300">Season Champion</div>
          <div className="text-2xl font-bold text-white mt-1">
            {seasonData.season.champion_team_name}
          </div>
        </div>
      )}

      {error && (
        <div className="text-sm text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-4 py-2.5">
          {error}
        </div>
      )}
      {notice && (
        <div className="text-sm text-emerald-300 bg-emerald-950/60 border border-emerald-800 rounded-lg px-4 py-2.5">
          {notice}
        </div>
      )}

      {/* Standings */}
      <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
        <h2 className="text-base font-semibold text-white">Standings</h2>
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">#</th>
                <th className="py-2 pr-3">Team</th>
                <th className="py-2 px-2 text-right">P</th>
                <th className="py-2 px-2 text-right">W</th>
                <th className="py-2 px-2 text-right">L</th>
                <th className="py-2 px-2 text-right">T</th>
                <th className="py-2 px-2 text-right">Pts</th>
                <th className="py-2 pl-2 text-right">NRR</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {seasonData.standings.map((row, idx) => (
                <tr key={row.team_id} className={idx < 4 ? "bg-emerald-950/15" : ""}>
                  <td className="py-2 pr-3 text-slate-400">{idx + 1}</td>
                  <td className="py-2 pr-3 font-medium text-white">{row.team_name}</td>
                  <td className="py-2 px-2 text-right">{row.played}</td>
                  <td className="py-2 px-2 text-right">{row.won}</td>
                  <td className="py-2 px-2 text-right">{row.lost}</td>
                  <td className="py-2 px-2 text-right">{row.tied}</td>
                  <td className="py-2 px-2 text-right font-bold text-emerald-400">
                    {row.points}
                  </td>
                  <td className="py-2 pl-2 text-right font-mono text-xs">
                    {row.nrr >= 0 ? `+${row.nrr.toFixed(3)}` : row.nrr.toFixed(3)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Fixtures */}
      <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
        <h2 className="text-base font-semibold text-white">Fixtures</h2>
        <div className="divide-y divide-slate-800/80">
          {seasonData.fixtures.map((fx) => {
            const isMyMatch =
              myTeamId !== null && (fx.home_team_id === myTeamId || fx.away_team_id === myTeamId);
            return (
              <div
                key={fx.id}
                className="py-3 flex flex-wrap items-center justify-between gap-3 text-sm"
              >
                <div>
                  <div className="font-medium text-white">
                    <span className="text-xs text-slate-400 mr-2">
                      R{fx.round_number} ({fx.stage})
                    </span>
                    {fx.home_team_name} vs {fx.away_team_name}
                  </div>
                  <div className="text-xs text-slate-400 mt-0.5">
                    Pitch: {fx.pitch_type} &middot; Status: {fx.status}
                    {fx.result_summary ? ` — ${fx.result_summary}` : ""}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {fx.status === "SCHEDULED" && isMyMatch && (
                    <button
                      onClick={() => openLineupEditor(fx)}
                      className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-xs font-medium"
                    >
                      Set Lineup
                    </button>
                  )}
                  {fx.status === "SCHEDULED" && isCommissioner && (
                    <button
                      onClick={() => handleSimulateNow(fx.id)}
                      className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-medium"
                    >
                      Simulate Now
                    </button>
                  )}
                  {fx.status === "COMPLETED" && (
                    <button
                      onClick={() => handleViewMatch(fx.id)}
                      className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-xs font-medium"
                    >
                      Scorecard & Feed
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Lineup Modal */}
      {lineupFixture && (
        <div className="bg-slate-900 border border-sky-700 rounded-xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-semibold text-white">
              Set Playing XI ({lineupFixture.home_team_name} vs {lineupFixture.away_team_name})
            </h3>
            <button
              onClick={() => setLineupFixture(null)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>
          <p className="text-xs text-slate-400">
            Selected {selectedXi.length}/11 players &middot; Bowlers marked: {selectedBowlers.length}{" "}
            (min 5)
          </p>
          <div className="grid sm:grid-cols-2 gap-2 max-h-72 overflow-y-auto">
            {squad.map((p) => {
              const xiIdx = selectedXi.indexOf(p.player_id);
              const inXi = xiIdx >= 0;
              const isBowler = inXi && selectedBowlers.includes(xiIdx);
              return (
                <div
                  key={p.player_id}
                  className={`p-2.5 rounded-lg border text-xs flex items-center justify-between ${
                    inXi
                      ? "bg-emerald-950/30 border-emerald-700"
                      : "bg-slate-950 border-slate-800"
                  }`}
                >
                  <div>
                    <div className="font-medium text-white">
                      {inXi ? `#${xiIdx + 1} ` : ""}
                      {p.name}
                    </div>
                    <div className="text-slate-400">
                      {p.primary_role} &middot; OVR {p.primary_overall}
                    </div>
                  </div>
                  <div className="flex gap-1.5">
                    {inXi && (
                      <button
                        type="button"
                        onClick={() =>
                          setSelectedBowlers((prev) =>
                            prev.includes(xiIdx)
                              ? prev.filter((i) => i !== xiIdx)
                              : [...prev, xiIdx]
                          )
                        }
                        className={`px-2 py-1 rounded ${
                          isBowler ? "bg-amber-600 text-white" : "bg-slate-800 text-slate-300"
                        }`}
                      >
                        Bowl
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => {
                        if (inXi) {
                          setSelectedXi((prev) => prev.filter((id) => id !== p.player_id));
                        } else if (selectedXi.length < 11) {
                          setSelectedXi((prev) => [...prev, p.player_id]);
                        }
                      }}
                      className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200"
                    >
                      {inXi ? "Remove" : "Add"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
          <button
            onClick={handleSaveLineup}
            disabled={selectedXi.length !== 11 || selectedBowlers.length < 5}
            className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-sm font-medium"
          >
            Save Lineup
          </button>
        </div>
      )}

      {/* Waivers & Trades */}
      <section className="grid md:grid-cols-2 gap-6">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-white">Free Agents (Waivers)</h2>
          <div className="text-xs text-slate-400">
            Drop player:{" "}
            <select
              value={dropPlayerId}
              onChange={(e) => setDropPlayerId(e.target.value)}
              className="ml-1 px-2 py-1 rounded bg-slate-950 border border-slate-800 text-slate-200"
            >
              {squad.map((p) => (
                <option key={p.player_id} value={p.player_id}>
                  {p.name} ({p.primary_role})
                </option>
              ))}
            </select>
          </div>
          <div className="max-h-48 overflow-y-auto divide-y divide-slate-800/70 text-xs">
            {freeAgents.slice(0, 25).map((fa) => (
              <div key={fa.player_id} className="py-2 flex items-center justify-between">
                <span>
                  <strong className="text-white">{fa.name}</strong>{" "}
                  <span className="text-slate-400">
                    ({fa.primary_role}, OVR {fa.primary_overall})
                  </span>
                </span>
                <button
                  onClick={async () => {
                    if (!dropPlayerId) return;
                    setError(null);
                    try {
                      await api.claimFreeAgent(token, leagueId, fa.player_id, dropPlayerId);
                      setNotice(`Claimed ${fa.name}!`);
                      await loadAll();
                    } catch (err) {
                      setError(err instanceof Error ? err.message : "Waiver claim failed");
                    }
                  }}
                  className="px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white"
                >
                  Claim
                </button>
              </div>
            ))}
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-white">League Trades</h2>
          {rosters.filter((r) => r.team_id !== myTeamId).length > 0 && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2 text-xs">
              <div className="font-medium text-slate-300">Propose 1-for-1 Trade</div>
              <div className="grid grid-cols-1 gap-2">
                <select
                  value={tradeOfferPid}
                  onChange={(e) => setTradeOfferPid(e.target.value)}
                  className="px-2 py-1 rounded bg-slate-900 border border-slate-800 text-slate-200"
                >
                  {squad.map((p) => (
                    <option key={p.player_id} value={p.player_id}>
                      Offer: {p.name} ({p.primary_role})
                    </option>
                  ))}
                </select>
                <select
                  value={tradeTargetTeamId}
                  onChange={(e) => {
                    const tid = e.target.value;
                    setTradeTargetTeamId(tid);
                    const t = rosters.find((r) => r.team_id === tid);
                    if (t && t.players.length > 0) setTradeRequestPid(t.players[0].player_id);
                  }}
                  className="px-2 py-1 rounded bg-slate-900 border border-slate-800 text-slate-200"
                >
                  {rosters
                    .filter((r) => r.team_id !== myTeamId)
                    .map((r) => (
                      <option key={r.team_id} value={r.team_id}>
                        Partner: {r.team_name}
                      </option>
                    ))}
                </select>
                <select
                  value={tradeRequestPid}
                  onChange={(e) => setTradeRequestPid(e.target.value)}
                  className="px-2 py-1 rounded bg-slate-900 border border-slate-800 text-slate-200"
                >
                  {(rosters.find((r) => r.team_id === tradeTargetTeamId)?.players ?? []).map((p) => (
                    <option key={p.player_id} value={p.player_id}>
                      Request: {p.name} ({p.primary_role})
                    </option>
                  ))}
                </select>
                <button
                  onClick={async () => {
                    if (!tradeTargetTeamId || !tradeOfferPid || !tradeRequestPid) return;
                    setError(null);
                    try {
                      await api.proposeTrade(
                        token,
                        leagueId,
                        tradeTargetTeamId,
                        [tradeOfferPid],
                        [tradeRequestPid]
                      );
                      setNotice("Trade offer sent!");
                      await loadAll();
                    } catch (err) {
                      setError(err instanceof Error ? err.message : "Trade proposal failed");
                    }
                  }}
                  className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-medium"
                >
                  Send Trade Offer
                </button>
              </div>
            </div>
          )}
          {trades.length === 0 ? (
            <p className="text-xs text-slate-400">No trade offers yet.</p>
          ) : (
            <ul className="space-y-2 text-xs">
              {trades.map((tr) => (
                <li
                  key={tr.id}
                  className="p-2.5 rounded bg-slate-950 border border-slate-800 flex items-center justify-between gap-2"
                >
                  <span>
                    {tr.proposer_team_name} &harr; {tr.receiver_team_name}{" "}
                    <span className="text-slate-400">({tr.status})</span>
                  </span>
                  {tr.status === "PENDING" && tr.receiver_team_id === myTeamId && (
                    <div className="flex gap-1.5">
                      <button
                        onClick={async () => {
                          await api.respondTrade(token, tr.id, "accept");
                          await loadAll();
                        }}
                        className="px-2 py-1 rounded bg-emerald-600 text-white"
                      >
                        Accept
                      </button>
                      <button
                        onClick={async () => {
                          await api.respondTrade(token, tr.id, "reject");
                          await loadAll();
                        }}
                        className="px-2 py-1 rounded bg-rose-700 text-white"
                      >
                        Reject
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      {/* Scorecard & Ball-by-Ball Feed */}
      {selectedMatch && selectedMatch.scorecard && (
        <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-white">
                {selectedMatch.result_summary}
              </h2>
              <p className="text-xs text-slate-400">
                Pitch: {selectedMatch.pitch_type} &middot; Seed: {selectedMatch.seed}
              </p>
            </div>
            <button
              onClick={() => setSelectedMatch(null)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>

          <div className="grid md:grid-cols-2 gap-4">
            {selectedMatch.scorecard.innings.map((inn, i) => (
              <div key={i} className="bg-slate-950 border border-slate-800 rounded-lg p-4 space-y-3">
                <div className="flex justify-between font-semibold text-sm text-white">
                  <span>{inn.batting_team_name}</span>
                  <span>
                    {inn.runs}/{inn.wickets} ({inn.overs_str} ov)
                  </span>
                </div>
                <table className="w-full text-xs">
                  <thead className="text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-1 text-left">Batter</th>
                      <th className="py-1 text-right">R</th>
                      <th className="py-1 text-right">B</th>
                      <th className="py-1 text-right">4s</th>
                      <th className="py-1 text-right">6s</th>
                      <th className="py-1 text-right">SR</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {inn.batters
                      .filter((b) => b.balls > 0 || b.is_out)
                      .map((b, bi) => (
                        <tr key={bi}>
                          <td className="py-1 text-slate-200">{b.name}</td>
                          <td className="py-1 text-right font-semibold">{b.runs}</td>
                          <td className="py-1 text-right text-slate-400">{b.balls}</td>
                          <td className="py-1 text-right text-slate-400">{b.fours}</td>
                          <td className="py-1 text-right text-slate-400">{b.sixes}</td>
                          <td className="py-1 text-right text-slate-400">{b.strike_rate}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            ))}
          </div>

          <div>
            <h3 className="text-sm font-semibold text-white mb-2">Ball-by-Ball Commentary</h3>
            <div className="max-h-64 overflow-y-auto bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-1 text-xs font-mono">
              {selectedMatch.ball_events.map((ev) => (
                <div key={ev.seq} className="text-slate-300">
                  <span className="text-slate-500">
                    [Inn {ev.innings}] {ev.over}.{ev.ball_in_over}
                  </span>{" "}
                  {ev.bowler_name} to {ev.batter_name}:{" "}
                  <strong
                    className={
                      ev.is_wicket
                        ? "text-rose-400"
                        : ev.outcome === "4" || ev.outcome === "6"
                          ? "text-emerald-400"
                          : "text-white"
                    }
                  >
                    {ev.outcome}
                  </strong>{" "}
                  ({ev.total_score}/{ev.total_wickets})
                </div>
              ))}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
