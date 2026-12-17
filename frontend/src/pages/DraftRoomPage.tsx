import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  DraftChatItem,
  DraftState,
  getDraftWsUrl,
  MatchFormat,
  PlayerRating,
  User,
} from "../api/client";

interface DraftRoomPageProps {
  token: string;
  leagueId: string;
  currentUser: User;
  onBack: () => void;
}

const ROLE_FILTERS = [
  { key: "", label: "All Roles" },
  { key: "opener", label: "Opener" },
  { key: "middle_order", label: "Middle" },
  { key: "wk", label: "WK" },
  { key: "all_rounder", label: "All-Rounder" },
  { key: "pace", label: "Pace" },
  { key: "spin", label: "Spin" },
];

const SORT_OPTIONS = [
  { key: "primary_overall", label: "Overall" },
  { key: "bat_power", label: "Bat: Power" },
  { key: "bat_tempo", label: "Bat: Tempo" },
  { key: "bat_consistency", label: "Bat: Consistency" },
  { key: "bat_anchor", label: "Bat: Anchor" },
  { key: "bat_vs_pace", label: "Bat: vs Pace" },
  { key: "bat_vs_spin", label: "Bat: vs Spin" },
  { key: "bat_clutch", label: "Bat: Clutch" },
  { key: "bowl_wicket_taking", label: "Bowl: Wickets" },
  { key: "bowl_control", label: "Bowl: Control" },
  { key: "bowl_powerplay", label: "Bowl: Powerplay" },
  { key: "bowl_death", label: "Bowl: Death" },
  { key: "bowl_stamina", label: "Bowl: Stamina" },
  { key: "fielding", label: "Fielding" },
  { key: "form", label: "Form" },
];

export function DraftRoomPage({
  token,
  leagueId,
  currentUser,
  onBack,
}: DraftRoomPageProps) {
  const [draftState, setDraftState] = useState<DraftState | null>(null);
  const [players, setPlayers] = useState<PlayerRating[]>([]);
  const [availableFormats, setAvailableFormats] = useState<MatchFormat[]>(["T20", "ODI", "TEST"]);
  const [viewFormat, setViewFormat] = useState<MatchFormat | null>(null);
  const [roleFilter, setRoleFilter] = useState("");
  const [sortBy, setSortBy] = useState("primary_overall");
  const [search, setSearch] = useState("");
  const [selectedCard, setSelectedCard] = useState<PlayerRating | null>(null);
  const [chatInput, setChatInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState<number>(0);

  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (!draftState?.format) return;
    const fmt = viewFormat ?? draftState.format;
    let active = true;
    Promise.all([
      api.listPlayers(token, fmt, undefined, undefined, sortBy),
      api.listAvailableFormats(token),
    ])
      .then(([list, fmtRes]) => {
        if (active) {
          setPlayers(list);
          setAvailableFormats(fmtRes.available_formats);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load players");
      });
    return () => {
      active = false;
    };
  }, [token, draftState?.format, viewFormat, sortBy]);

  useEffect(() => {
    let cancelled = false;
    let reconnectTimer: number | undefined;

    function connect() {
      const ws = new WebSocket(getDraftWsUrl(leagueId, token));
      wsRef.current = ws;

      ws.onopen = () => {
        if (!cancelled) {
          setConnected(true);
          setError(null);
        }
      };

      ws.onmessage = (evt) => {
        if (cancelled) return;
        const msg = JSON.parse(evt.data);
        if (msg.type === "draft_state") {
          setDraftState(msg as DraftState);
        } else if (msg.type === "chat_message") {
          setDraftState((prev) =>
            prev
              ? { ...prev, chat: [...prev.chat, msg.message as DraftChatItem] }
              : prev
          );
        } else if (msg.type === "error") {
          setError(msg.detail || "Draft action rejected");
        }
      };

      ws.onclose = () => {
        if (cancelled) return;
        setConnected(false);
        reconnectTimer = window.setTimeout(connect, 2000);
      };
    }

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, [leagueId, token]);

  useEffect(() => {
    if (!draftState) return;
    const { status, pick_deadline, paused_remaining_seconds } = draftState.session;

    if (status === "PAUSED") {
      setSecondsLeft(paused_remaining_seconds ?? 0);
      return;
    }
    if (status !== "ACTIVE" || !pick_deadline) {
      setSecondsLeft(0);
      return;
    }

    const update = () => {
      const diff = Math.max(
        0,
        Math.ceil((new Date(pick_deadline).getTime() - Date.now()) / 1000)
      );
      setSecondsLeft(diff);
    };
    update();
    const id = window.setInterval(update, 500);
    return () => window.clearInterval(id);
  }, [draftState]);

  const pickedIds = useMemo(
    () => new Set(draftState?.picks.map((p) => p.player_id) ?? []),
    [draftState]
  );

  const filteredPlayers = useMemo(() => {
    const q = search.trim().toLowerCase();
    return players.filter((p) => {
      if (pickedIds.has(p.player_id)) return false;
      if (roleFilter && p.primary_role !== roleFilter) return false;
      if (q && !p.name.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [players, pickedIds, roleFilter, search]);

  if (!draftState) {
    return (
      <div className="space-y-4">
        <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
          &larr; Back to lobby
        </button>
        <p className="text-sm text-slate-400">Connecting to live draft room...</p>
      </div>
    );
  }

  const myTeam = draftState.teams.find((t) => t.user_id === currentUser.id);
  const currentTeam = draftState.teams.find(
    (t) => t.id === draftState.session.current_team_id
  );
  const isAuction = (draftState.draft_type ?? draftState.rules.draft_type) === "auction";
  const auc = draftState.auction;
  const isMyTurn =
    draftState.session.status === "ACTIVE" &&
    myTeam !== undefined &&
    myTeam.id === draftState.session.current_team_id;
  const isMyNomination =
    isAuction &&
    draftState.session.status === "ACTIVE" &&
    myTeam !== undefined &&
    auc?.nominator_team_id === myTeam.id &&
    !auc?.nominated_player;
  const isCommissioner = draftState.commissioner_id === currentUser.id;

  const myPicks = draftState.picks.filter((p) => p.team_id === myTeam?.id);
  const roleCounts = myPicks.reduce<Record<string, number>>((acc, p) => {
    acc[p.primary_role] = (acc[p.primary_role] || 0) + 1;
    return acc;
  }, {});

  function sendWs(payload: Record<string, unknown>) {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      setError(null);
      wsRef.current.send(JSON.stringify(payload));
    }
  }

  function handleChatSubmit(e: FormEvent) {
    e.preventDefault();
    if (!chatInput.trim()) return;
    sendWs({ type: "chat", message: chatInput });
    setChatInput("");
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button onClick={onBack} className="text-sm text-emerald-400 hover:underline">
          &larr; Back to league
        </button>
        <span
          className={`text-xs px-2.5 py-1 rounded-full border ${
            connected
              ? "bg-emerald-950/60 text-emerald-300 border-emerald-800"
              : "bg-amber-950/60 text-amber-300 border-amber-800"
          }`}
        >
          {connected ? "Live Connected" : "Reconnecting..."}
        </span>
      </div>

      {/* Top Draft Banner */}
      <div
        className={`rounded-xl p-5 border flex flex-wrap items-center justify-between gap-4 ${
          isMyTurn
            ? "bg-emerald-950/40 border-emerald-600"
            : "bg-slate-900 border-slate-800"
        }`}
      >
        <div>
          <div className="text-xs uppercase tracking-wider text-slate-400">
            {draftState.league_name} &middot; {draftState.format}{" "}
            {isAuction ? "Auction Draft" : "Snake Draft"}
          </div>
          {draftState.session.status === "COMPLETED" ? (
            <h1 className="text-xl font-bold text-emerald-400 mt-1">
              Draft Completed! ({draftState.picks.length} picks made)
            </h1>
          ) : isAuction ? (
            <h1 className="text-xl font-bold text-white mt-1">
              {auc?.nominated_player
                ? `On the Block: ${auc.nominated_player.name} (${auc.nominated_player.primary_role}, OVR ${auc.nominated_player.primary_overall}) — Bid: ${auc.current_bid}`
                : isMyNomination
                  ? "YOUR TURN TO NOMINATE A PLAYER!"
                  : `Waiting for ${draftState.teams.find((t) => t.id === auc?.nominator_team_id)?.team_name ?? "..."} to nominate`}
            </h1>
          ) : (
            <h1 className="text-xl font-bold text-white mt-1">
              Pick #{draftState.session.current_pick_number} of{" "}
              {draftState.session.total_picks} (Round {draftState.session.current_round})
              {" — "}
              <span className={isMyTurn ? "text-emerald-400" : "text-sky-400"}>
                {isMyTurn ? "YOUR TURN!" : `${currentTeam?.team_name ?? "..."} on the clock`}
              </span>
            </h1>
          )}
        </div>

        <div className="flex items-center gap-4">
          {draftState.session.status !== "COMPLETED" && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg px-4 py-2 text-center min-w-[84px]">
              <div className="text-[10px] uppercase text-slate-400">
                {draftState.session.status === "PAUSED" ? "Paused" : "Timer"}
              </div>
              <div
                className={`text-2xl font-mono font-bold ${
                  secondsLeft <= 10 && draftState.session.status === "ACTIVE"
                    ? "text-rose-400"
                    : "text-white"
                }`}
              >
                {secondsLeft}s
              </div>
            </div>
          )}

          {isCommissioner && draftState.session.status !== "COMPLETED" && (
            <button
              onClick={() =>
                sendWs({
                  type:
                    draftState.session.status === "ACTIVE"
                      ? "pause_draft"
                      : "resume_draft",
                })
              }
              className="px-4 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-sm font-medium text-white transition"
            >
              {draftState.session.status === "ACTIVE" ? "Pause Draft" : "Resume Draft"}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="text-sm text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-4 py-2.5">
          {error}
        </div>
      )}

      {isAuction && auc && draftState.session.status === "ACTIVE" && (
        <div className="bg-slate-900 border border-amber-700/70 rounded-xl p-4 flex flex-wrap items-center justify-between gap-4">
          <div className="text-xs space-y-1">
            <div className="text-slate-400">
              Your Budget:{" "}
              <strong className="text-emerald-400">
                {myTeam ? auc.team_budgets[myTeam.id] ?? 0 : 0}
              </strong>{" "}
              (Max Bid:{" "}
              <strong className="text-white">
                {myTeam ? auc.max_bids[myTeam.id] ?? 0 : 0}
              </strong>
              )
            </div>
            {auc.nominated_player && (
              <div className="text-slate-300">
                Highest Bidder:{" "}
                <strong className="text-sky-400">
                  {draftState.teams.find((t) => t.id === auc.highest_bidder_team_id)?.team_name ??
                    "None"}
                </strong>
              </div>
            )}
          </div>
          {auc.nominated_player && myTeam && auc.highest_bidder_team_id !== myTeam.id && (
            <div className="flex items-center gap-2">
              <button
                onClick={() => sendWs({ type: "place_bid", amount: auc.current_bid + 1 })}
                className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold"
              >
                Bid {auc.current_bid + 1}
              </button>
              <button
                onClick={() => sendWs({ type: "place_bid", amount: auc.current_bid + 5 })}
                className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-xs font-semibold"
              >
                Bid {auc.current_bid + 5}
              </button>
              {isCommissioner && (
                <button
                  onClick={() => sendWs({ type: "close_lot" })}
                  className="px-3 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-xs font-semibold"
                >
                  Sold!
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {/* Main 3-column layout */}
      <div className="grid lg:grid-cols-12 gap-5">
        {/* Player Pool (7 cols) */}
        <div className="lg:col-span-7 bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-white">
              Available Players ({filteredPlayers.length})
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={viewFormat ?? draftState.format}
                onChange={(e) => setViewFormat(e.target.value as MatchFormat)}
                className="px-2 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs focus:border-emerald-500 focus:outline-none"
              >
                {(availableFormats.length > 0 ? availableFormats : [draftState.format]).map((f) => (
                  <option key={f} value={f}>
                    {f === "TEST" ? "Test" : f}
                  </option>
                ))}
              </select>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                className="px-2 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs focus:border-emerald-500 focus:outline-none"
              >
                {SORT_OPTIONS.map((opt) => (
                  <option key={opt.key} value={opt.key}>
                    Sort: {opt.label}
                  </option>
                ))}
              </select>
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search player..."
                className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs focus:border-emerald-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {ROLE_FILTERS.map((rf) => (
              <button
                key={rf.key}
                onClick={() => setRoleFilter(rf.key)}
                className={`px-2.5 py-1 rounded text-xs font-medium transition ${
                  roleFilter === rf.key
                    ? "bg-emerald-600 text-white"
                    : "bg-slate-950 text-slate-400 hover:text-slate-200"
                }`}
              >
                {rf.label}
              </button>
            ))}
          </div>

          {selectedCard && (
            <div className="bg-slate-950 border border-emerald-700 rounded-lg p-3.5 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <div className="font-semibold text-sm text-white">
                  {selectedCard.name}{" "}
                  <span className="text-emerald-400 ml-1">OVR {selectedCard.primary_overall}</span>
                  <span className="text-slate-400 ml-2 uppercase">{selectedCard.primary_role}</span>
                </div>
                <button
                  onClick={() => setSelectedCard(null)}
                  className="text-slate-400 hover:text-white"
                >
                  Close
                </button>
              </div>
              <div className="grid sm:grid-cols-2 gap-2 text-slate-300">
                <div>
                  Power <strong>{selectedCard.bat_power}</strong> —{" "}
                  {selectedCard.raw_stats?.boundary_rate_pct ?? 0}% boundary
                </div>
                <div>
                  Tempo <strong>{selectedCard.bat_tempo}</strong> —{" "}
                  {selectedCard.raw_stats?.strike_rate ?? 0} SR
                </div>
                <div>
                  Consistency <strong>{selectedCard.bat_consistency}</strong> —{" "}
                  {selectedCard.raw_stats?.batting_avg ?? 0} avg
                </div>
                <div>
                  Anchor <strong>{selectedCard.bat_anchor}</strong> &middot; Clutch{" "}
                  <strong>{selectedCard.bat_clutch}</strong> ({selectedCard.raw_stats?.clutch_sr ?? 0} SR)
                </div>
                <div>
                  vs Pace <strong>{selectedCard.bat_vs_pace}</strong> ({selectedCard.raw_stats?.vs_pace_sr ?? 0} SR) &middot; vs Spin{" "}
                  <strong>{selectedCard.bat_vs_spin}</strong> ({selectedCard.raw_stats?.vs_spin_sr ?? 0} SR)
                </div>
                <div>
                  Wicket-taking <strong>{selectedCard.bowl_wicket_taking}</strong> (SR{" "}
                  {selectedCard.raw_stats?.bowling_sr ?? 0}) &middot; Control{" "}
                  <strong>{selectedCard.bowl_control}</strong> ({selectedCard.raw_stats?.economy ?? 0} econ)
                </div>
                <div>
                  Powerplay <strong>{selectedCard.bowl_powerplay}</strong> ({selectedCard.raw_stats?.pp_economy ?? 0} econ) &middot; Death{" "}
                  <strong>{selectedCard.bowl_death}</strong> ({selectedCard.raw_stats?.death_economy ?? 0} econ)
                </div>
                <div>
                  Stamina <strong>{selectedCard.bowl_stamina}</strong> &middot; Fielding{" "}
                  <strong>{selectedCard.fielding}</strong> ({selectedCard.raw_stats?.catches ?? 0} catches) &middot; Form{" "}
                  <strong>{selectedCard.form}</strong>
                </div>
              </div>
            </div>
          )}

          <div className="max-h-[460px] overflow-y-auto divide-y divide-slate-800/70">
            {players.length === 0 && (
              <div className="py-6 text-center text-xs text-amber-300">
                Ratings not built for this format yet.
              </div>
            )}
            {filteredPlayers.slice(0, 100).map((p) => (
              <div
                key={p.player_id}
                className="py-2.5 flex items-center justify-between gap-3 text-sm"
              >
                <button
                  type="button"
                  onClick={() => setSelectedCard(p)}
                  className="text-left flex-1 hover:opacity-90"
                >
                  <div className="font-medium text-white">
                    {p.name}{" "}
                    <span className="ml-1.5 text-[11px] uppercase px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                      {p.primary_role}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5">
                    OVR {p.primary_overall} &middot; PWR {p.bat_power} / TMP {p.bat_tempo} /
                    CON {p.bat_consistency} / ANC {p.bat_anchor} &middot; WKT{" "}
                    {p.bowl_wicket_taking} / CTL {p.bowl_control} / FLD {p.fielding}
                  </div>
                </button>
                {isAuction ? (
                  <button
                    disabled={!isMyNomination}
                    onClick={() =>
                      sendWs({ type: "nominate", player_id: p.player_id })
                    }
                    className="px-3 py-1.5 rounded-md bg-amber-600 hover:bg-amber-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-medium transition shrink-0"
                  >
                    Nominate
                  </button>
                ) : (
                  <button
                    disabled={!isMyTurn}
                    onClick={() =>
                      sendWs({ type: "pick_player", player_id: p.player_id })
                    }
                    className="px-3 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-medium transition shrink-0"
                  >
                    Draft
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Right Column: My Squad + Pick Board + Chat (5 cols) */}
        <div className="lg:col-span-5 space-y-5">
          {/* My Squad & Minimums */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-white">
                My Squad ({myPicks.length}/{draftState.rules.squad_size})
              </h2>
              <span className="text-xs text-slate-400">{myTeam?.team_name}</span>
            </div>
            <div className="flex flex-wrap gap-2 text-[11px]">
              {Object.entries(draftState.rules.role_minimums).map(([role, min]) => {
                const count = roleCounts[role] || 0;
                const met = count >= min;
                return (
                  <span
                    key={role}
                    className={`px-2 py-0.5 rounded border ${
                      met
                        ? "bg-emerald-950/60 text-emerald-300 border-emerald-800"
                        : "bg-slate-950 text-slate-300 border-slate-800"
                    }`}
                  >
                    {role}: {count}/{min}
                  </span>
                );
              })}
            </div>
            <ul className="max-h-36 overflow-y-auto text-xs divide-y divide-slate-800/60">
              {myPicks.map((pk) => (
                <li key={pk.pick_number} className="py-1.5 flex justify-between">
                  <span className="text-slate-200">
                    #{pk.pick_number} {pk.player_name}
                  </span>
                  <span className="text-slate-400">
                    {pk.primary_role} ({pk.primary_overall})
                  </span>
                </li>
              ))}
            </ul>
          </div>

          {/* Live Pick Board */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
            <h2 className="text-sm font-semibold text-white">Recent Picks</h2>
            <ul className="max-h-40 overflow-y-auto text-xs divide-y divide-slate-800/60">
              {[...draftState.picks].reverse().map((pk) => {
                const team = draftState.teams.find((t) => t.id === pk.team_id);
                return (
                  <li key={pk.pick_number} className="py-1.5 flex justify-between gap-2">
                    <span className="text-slate-300 truncate">
                      <strong className="text-emerald-400">#{pk.pick_number}</strong>{" "}
                      {team?.team_name}: <strong className="text-white">{pk.player_name}</strong>
                      {pk.is_auto_pick ? " (auto)" : ""}
                    </span>
                    <span className="text-slate-400 shrink-0">{pk.primary_role}</span>
                  </li>
                );
              })}
              {draftState.picks.length === 0 && (
                <li className="py-2 text-slate-500">No picks made yet.</li>
              )}
            </ul>
          </div>

          {/* Draft Chat */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
            <h2 className="text-sm font-semibold text-white">Draft Chat</h2>
            <div className="h-32 overflow-y-auto space-y-1 text-xs bg-slate-950 rounded-lg p-2.5 border border-slate-800">
              {draftState.chat.map((c) => (
                <div key={c.id}>
                  <span className="font-semibold text-emerald-400">{c.username}: </span>
                  <span className="text-slate-200">{c.message}</span>
                </div>
              ))}
              {draftState.chat.length === 0 && (
                <div className="text-slate-500">Say hello to the league!</div>
              )}
            </div>
            <form onSubmit={handleChatSubmit} className="flex gap-2">
              <input
                type="text"
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Send a message..."
                className="flex-1 px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs focus:border-emerald-500 focus:outline-none"
              />
              <button
                type="submit"
                className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium"
              >
                Send
              </button>
            </form>
          </div>
        </div>
      </div>
    </div>
  );
}
