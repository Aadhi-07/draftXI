import { FormEvent, useEffect, useMemo, useState } from "react";
import { api, MatchFormat, PlayerRating, User } from "../api/client";
import { LeagueStoreState } from "../hooks/useLeagueSocket";

interface DraftRoomPageProps {
  token: string;
  leagueId: string;
  currentUser: User;
  leagueStore: LeagueStoreState;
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
  currentUser,
  leagueStore,
  onBack,
}: DraftRoomPageProps) {
  const {
    draftState,
    socketStatus,
    serverOffsetMs,
    auctionCall,
    soldBanner,
    activityFeed,
    error: wsError,
    send,
  } = leagueStore;

  const [players, setPlayers] = useState<PlayerRating[]>([]);
  const [availableFormats, setAvailableFormats] = useState<MatchFormat[]>(["T20", "ODI", "TEST"]);
  const [viewFormat, setViewFormat] = useState<MatchFormat | null>(null);
  const [roleFilter, setRoleFilter] = useState("");
  const [sortBy, setSortBy] = useState("primary_overall");
  const [search, setSearch] = useState("");
  const [selectedCard, setSelectedCard] = useState<PlayerRating | null>(null);
  const [customBid, setCustomBid] = useState("");
  const [chatInput, setChatInput] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [secondsLeft, setSecondsLeft] = useState<number>(0);

  useEffect(() => {
    if (!draftState?.format) return;
    const draftType = draftState.draft_type ?? draftState.rules.draft_type;
    if (draftType === "auction") return; // Never fetch or expose player pool during auction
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
        if (active) setLoadError(err instanceof Error ? err.message : "Failed to load players");
      });
    return () => {
      active = false;
    };
  }, [token, draftState?.format, viewFormat, sortBy]);

  useEffect(() => {
    if (!draftState) return;
    const { status, pick_deadline, paused_remaining_seconds } = draftState.session;
    const breakUntil = draftState.auction?.set_break?.break_until;

    if (status === "PAUSED") {
      setSecondsLeft(paused_remaining_seconds ?? 0);
      return;
    }
    const targetDeadline = breakUntil || pick_deadline;
    if (status !== "ACTIVE" || !targetDeadline) {
      setSecondsLeft(0);
      return;
    }

    const update = () => {
      const serverNow = Date.now() + serverOffsetMs;
      const diff = Math.max(0, Math.ceil((new Date(targetDeadline).getTime() - serverNow) / 1000));
      setSecondsLeft(diff);
    };
    update();
    const id = window.setInterval(update, 250);
    return () => window.clearInterval(id);
  }, [draftState, serverOffsetMs]);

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

  const error = wsError || loadError;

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
  const isCommissioner = draftState.commissioner_id === currentUser.id;

  const myPicks = draftState.picks.filter((p) => p.team_id === myTeam?.id);
  const roleCounts = myPicks.reduce<Record<string, number>>((acc, p) => {
    acc[p.primary_role] = (acc[p.primary_role] || 0) + 1;
    return acc;
  }, {});

  // Auction eligibility
  const nominatedFull = auc?.nominated_player ?? undefined;
  const minNextBid = auc
    ? auc.next_min_bid ??
      (auc.highest_bidder_team_id
        ? auc.current_bid + (auc.min_increment ?? 1)
        : auc.current_bid)
    : 2;
  const myMaxBid = myTeam && auc ? auc.max_bids[myTeam.id] ?? 0 : 0;
  const myBudget = myTeam && auc ? auc.team_budgets[myTeam.id] ?? 0 : 0;
  const canBidRole = myTeam && auc ? auc.can_bid_roles?.[myTeam.id] ?? true : false;
  const isLeading = Boolean(myTeam && auc && auc.highest_bidder_team_id === myTeam.id);
  const passedTeamIds = new Set(auc?.passed_team_ids ?? []);
  const ineligibleTeamIds = new Set(auc?.ineligible_team_ids ?? []);
  const hasPassed = Boolean(myTeam && passedTeamIds.has(myTeam.id));
  const isIneligible = Boolean(myTeam && ineligibleTeamIds.has(myTeam.id));
  const canBidMin =
    isAuction &&
    draftState.session.status === "ACTIVE" &&
    Boolean(auc?.nominated_player) &&
    !isLeading &&
    !hasPassed &&
    !isIneligible &&
    canBidRole &&
    myMaxBid >= minNextBid;
  const canPass =
    isAuction &&
    draftState.session.status === "ACTIVE" &&
    Boolean(auc?.nominated_player) &&
    !isLeading &&
    !hasPassed &&
    !isIneligible;

  function handleChatSubmit(e: FormEvent) {
    e.preventDefault();
    if (!chatInput.trim()) return;
    send({ type: "chat", message: chatInput });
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
            socketStatus === "connected"
              ? "bg-emerald-950/60 text-emerald-300 border-emerald-800"
              : "bg-amber-950/60 text-amber-300 border-amber-800 animate-pulse"
          }`}
        >
          {socketStatus === "connected"
            ? "Live Connected"
            : socketStatus === "reconnecting"
              ? "Reconnecting..."
              : "Connecting..."}
        </span>
      </div>

      {/* Top Draft Banner */}
      <div
        className={`rounded-xl p-5 border flex flex-wrap items-center justify-between gap-4 ${
          isMyTurn && !isAuction
            ? "bg-emerald-950/40 border-emerald-600"
            : "bg-slate-900 border-slate-800"
        }`}
      >
        <div>
          <div className="text-xs uppercase tracking-wider text-slate-400">
            {draftState.league_name} &middot; {draftState.format}{" "}
            {isAuction ? "Live Auction" : "Snake Draft"}
          </div>
          {draftState.session.status === "COMPLETED" ? (
            <h1 className="text-xl font-bold text-emerald-400 mt-1">
              Draft Completed! ({draftState.picks.length} picks made)
            </h1>
          ) : isAuction ? (
            <h1 className="text-xl font-bold text-white mt-1">
              {auc?.nominated_player
                ? `On the Block: ${auc.nominated_player.name}${
                    auc.nominated_player.country ? ` (${auc.nominated_player.country})` : ""
                  } · ${auc.nominated_player.primary_role}, OVR ${auc.nominated_player.primary_overall}`
                : "Server nominating next player..."}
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

        <div className="flex items-center gap-3">
          {auctionCall && (
            <span className="px-3 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-bold animate-bounce">
              {auctionCall}
            </span>
          )}
          {draftState.session.status !== "COMPLETED" && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg px-4 py-2 text-center min-w-[96px]">
              <div className="text-[10px] uppercase text-slate-400">
                {draftState.session.status === "PAUSED" ? "Paused" : "Timer"}
              </div>
              <div
                className={`text-2xl font-mono font-bold ${
                  secondsLeft <= 5 && draftState.session.status === "ACTIVE"
                    ? "text-rose-400"
                    : "text-white"
                }`}
              >
                {secondsLeft}s
              </div>
              {(() => {
                const maxSec =
                  isAuction && auc?.phase === "SET_BREAK"
                    ? 10
                    : (auc?.bid_timer_seconds ?? draftState.session.pick_timer_seconds);
                const pct = Math.min(100, Math.max(0, (secondsLeft / Math.max(1, maxSec)) * 100));
                return (
                  <div className="w-full h-1 bg-slate-800 rounded-full overflow-hidden mt-1">
                    <div
                      className={`h-full transition-all duration-200 ${
                        secondsLeft <= 5 ? "bg-rose-500" : "bg-emerald-500"
                      }`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                );
              })()}
            </div>
          )}

          {isCommissioner && draftState.session.status !== "COMPLETED" && (
            <>
              <button
                onClick={() =>
                  send({
                    type:
                      draftState.session.status === "ACTIVE"
                        ? "pause_draft"
                        : "resume_draft",
                  })
                }
                className="px-3 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-medium text-white transition"
              >
                {draftState.session.status === "ACTIVE" ? "Pause" : "Resume"}
              </button>
              {isAuction && auc?.nominated_player && (
                <button
                  onClick={() => send({ type: "skip_player" })}
                  className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 transition"
                >
                  Skip Player
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {error && (
        <div className="text-sm text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-4 py-2.5">
          {error}
        </div>
      )}

      {soldBanner && (
        <div className="rounded-xl bg-emerald-950/70 border border-emerald-500 px-5 py-3.5 flex flex-wrap items-center justify-between gap-2 animate-pulse">
          <div className="text-sm font-bold text-emerald-300">
            SOLD! {soldBanner.player_name} &rarr; {soldBanner.team_name} for {soldBanner.price}
          </div>
          <span className="text-xs text-emerald-400">Next lot coming up...</span>
        </div>
      )}

      {/* Server-Driven Auction Block */}
      {isAuction && auc && draftState.session.status !== "COMPLETED" && (
        <div className="bg-slate-900 border border-amber-700/70 rounded-xl p-5 space-y-4">
          {/* 6-Set Progress Bar */}
          {auc.set_order_list && auc.set_order_list.length > 0 && (
            <div className="space-y-2 pb-3 border-b border-slate-800">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-semibold text-amber-300">
                  {auc.current_set?.in_unsold_round
                    ? "Unsold Re-Auction Round"
                    : `Set ${(auc.current_set?.set_index ?? 0) + 1} of ${auc.current_set?.total_sets ?? auc.set_order_list.length}: ${auc.current_set?.label ?? ""}`}
                </span>
                {auc.current_set && auc.current_set.set_total > 0 && (
                  <span className="text-slate-400">
                    Player {auc.current_set.player_position} of {auc.current_set.set_total}
                  </span>
                )}
              </div>
              <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5">
                {auc.set_order_list.map((roleKey, idx) => {
                  const curIdx = auc.current_set?.set_index ?? 0;
                  const isActive = !auc.current_set?.in_unsold_round && idx === curIdx;
                  const isDone = auc.current_set?.in_unsold_round || idx < curIdx;
                  return (
                    <div
                      key={roleKey}
                      className={`text-[10px] font-medium px-2 py-1 rounded text-center border truncate ${
                        isActive
                          ? "bg-amber-600/30 border-amber-400 text-amber-200"
                          : isDone
                            ? "bg-emerald-950/50 border-emerald-800 text-emerald-300"
                            : "bg-slate-950 border-slate-800 text-slate-500"
                      }`}
                    >
                      {roleKey.replace("_", " ")}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* SET_BREAK Screen */}
          {auc.phase === "SET_BREAK" && auc.set_break ? (
            <div className="bg-slate-950 border border-sky-700/70 rounded-xl p-5 flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="text-xs uppercase tracking-wider text-sky-400 font-semibold">
                  Set Break
                </div>
                <h3 className="text-lg font-bold text-white mt-1">
                  Up Next: Set {auc.set_break.set_index + 1} of {auc.set_break.total_sets} &mdash;{" "}
                  {auc.set_break.label} ({auc.set_break.player_count} players)
                </h3>
                <p className="text-xs text-slate-400 mt-1">
                  First player nominates automatically in {secondsLeft}s.
                </p>
              </div>
              {isCommissioner && (
                <button
                  type="button"
                  onClick={() => send({ type: "skip_set_break" })}
                  className="px-4 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-semibold text-white transition"
                >
                  Skip Break
                </button>
              )}
            </div>
          ) : (
            <>
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="text-xs text-slate-400">
                Current Bid:{" "}
                <span className="text-2xl font-bold text-emerald-400 ml-1">
                  {auc.current_bid}
                </span>
                <span className="ml-3 text-slate-400">
                  Leader:{" "}
                  <strong className="text-sky-400">
                    {draftState.teams.find((t) => t.id === auc.highest_bidder_team_id)
                      ?.team_name ?? "No bids yet"}
                  </strong>
                </span>
              </div>
              <div className="text-xs text-slate-400">
                Purse: <strong className="text-slate-200">{auc.purse ?? 150}</strong> &middot; Your
                Budget: <strong className="text-white">{myBudget}</strong> &middot; Max Safe Bid:{" "}
                <strong className="text-emerald-400">{myMaxBid}</strong>
                {!canBidRole && auc.nominated_player && (
                  <span className="ml-2 text-rose-400">
                    (Cannot bid: role cap reached or minimums require other positions)
                  </span>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                disabled={!canBidMin}
                onClick={() => send({ type: "bid", amount: minNextBid })}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-semibold"
              >
                Bid {minNextBid}
              </button>
              <button
                disabled={!canBidMin || myMaxBid < minNextBid + 4}
                onClick={() => send({ type: "bid", amount: minNextBid + 4 })}
                className="px-4 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-semibold"
              >
                Bid {minNextBid + 4}
              </button>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const val = Number(customBid);
                  if (!Number.isFinite(val) || val < minNextBid) return;
                  send({ type: "bid", amount: val });
                  setCustomBid("");
                }}
                className="flex gap-1.5"
              >
                <input
                  type="number"
                  min={minNextBid}
                  max={myMaxBid}
                  value={customBid}
                  onChange={(e) => setCustomBid(e.target.value)}
                  placeholder={`${minNextBid}+`}
                  className="w-20 px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs"
                />
                <button
                  type="submit"
                  disabled={!canBidMin || !customBid || Number(customBid) > myMaxBid}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-xs font-medium"
                >
                  Custom
                </button>
              </form>
              <button
                type="button"
                disabled={!canPass}
                onClick={() => send({ type: "pass" })}
                className="px-3.5 py-2 rounded-lg bg-rose-700/80 hover:bg-rose-600 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-semibold transition"
              >
                {hasPassed ? "Passed" : "Pass"}
              </button>
            </div>
          </div>

          {hasPassed && (
            <div className="text-xs font-medium text-amber-300 bg-amber-950/50 border border-amber-800/70 rounded-lg px-3 py-1.5">
              You passed on this lot. Bidding is locked until the next player.
            </div>
          )}

          {nominatedFull && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs grid sm:grid-cols-4 gap-2 text-slate-300">
              <div>
                PWR <strong>{nominatedFull.bat_power}</strong> &middot; TMP{" "}
                <strong>{nominatedFull.bat_tempo}</strong>
              </div>
              <div>
                CON <strong>{nominatedFull.bat_consistency}</strong> &middot; ANC{" "}
                <strong>{nominatedFull.bat_anchor}</strong>
              </div>
              <div>
                vPC <strong>{nominatedFull.bat_vs_pace}</strong> &middot; vSP{" "}
                <strong>{nominatedFull.bat_vs_spin}</strong> &middot; CLT{" "}
                <strong>{nominatedFull.bat_clutch}</strong>
              </div>
              <div>
                WKT <strong>{nominatedFull.bowl_wicket_taking}</strong> &middot; CTL{" "}
                <strong>{nominatedFull.bowl_control}</strong> &middot; FLD{" "}
                <strong>{nominatedFull.fielding}</strong>
              </div>
            </div>
          )}
            </>
          )}
        </div>
      )}

      {/* Main layout: hide Available Players completely during auction */}
      <div className="grid lg:grid-cols-12 gap-5">
        {!isAuction && (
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
                {(availableFormats.length > 0 ? availableFormats : [draftState.format]).map(
                  (f) => (
                    <option key={f} value={f}>
                      {f === "TEST" ? "Test" : f}
                    </option>
                  )
                )}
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
                  <strong>{selectedCard.bat_clutch}</strong> (
                  {selectedCard.raw_stats?.clutch_sr ?? 0} SR)
                </div>
                <div>
                  vs Pace <strong>{selectedCard.bat_vs_pace}</strong> (
                  {selectedCard.raw_stats?.vs_pace_sr ?? 0} SR) &middot; vs Spin{" "}
                  <strong>{selectedCard.bat_vs_spin}</strong> (
                  {selectedCard.raw_stats?.vs_spin_sr ?? 0} SR)
                </div>
                <div>
                  Wicket-taking <strong>{selectedCard.bowl_wicket_taking}</strong> (SR{" "}
                  {selectedCard.raw_stats?.bowling_sr ?? 0}) &middot; Control{" "}
                  <strong>{selectedCard.bowl_control}</strong> (
                  {selectedCard.raw_stats?.economy ?? 0} econ)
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
                    OVR {p.primary_overall} &middot; PWR {p.bat_power} / TMP {p.bat_tempo} / CON{" "}
                    {p.bat_consistency} / ANC {p.bat_anchor} &middot; WKT {p.bowl_wicket_taking} /
                    CTL {p.bowl_control} / FLD {p.fielding}
                  </div>
                </button>
                {!isAuction && (
                  <button
                    disabled={!isMyTurn}
                    onClick={() => send({ type: "pick_player", player_id: p.player_id })}
                    className="px-3 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-medium transition shrink-0"
                  >
                    Draft
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
        )}

        {/* Right Column (5 cols in snake, full 12 cols in 2-col grid during auction) */}
        <div className={`${isAuction ? "lg:col-span-12 grid md:grid-cols-2 gap-5 items-start" : "lg:col-span-5 space-y-5"}`}>
          {/* My Squad */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-white">
                My Squad ({myPicks.length}/{auc?.max_squad ?? draftState.rules.max_squad ?? draftState.rules.squad_size}
                {isAuction ? ` (min ${auc?.min_squad ?? draftState.rules.min_squad ?? 15})` : ""})
              </h2>
              <div className="flex items-center gap-2">
                {isAuction && auc && myTeam && draftState.session.status === "ACTIVE" && (
                  <button
                    type="button"
                    disabled={!auc.can_mark_done?.[myTeam.id] && !(auc.done_team_ids ?? []).includes(myTeam.id)}
                    onClick={() => send({ type: "toggle_done" })}
                    className={`px-2.5 py-1 rounded text-[11px] font-semibold transition ${
                      (auc.done_team_ids ?? []).includes(myTeam.id)
                        ? "bg-amber-600 hover:bg-amber-500 text-white"
                        : "bg-sky-700 hover:bg-sky-600 disabled:bg-slate-800 disabled:text-slate-500 text-white"
                    }`}
                  >
                    {(auc.done_team_ids ?? []).includes(myTeam.id) ? "Undo Done" : "I'm done"}
                  </button>
                )}
                <span className="text-xs text-slate-400">{myTeam?.team_name}</span>
              </div>
            </div>
            <div className="flex flex-wrap gap-2 text-[11px]">
              {Object.entries(draftState.rules.role_minimums).map(([role, min]) => {
                const req = min ?? 0;
                const count = roleCounts[role] || 0;
                const met = count >= req;
                const remainingSlots = draftState.rules.squad_size - myPicks.length;
                const unmetTotal = Object.entries(draftState.rules.role_minimums).reduce(
                  (sum, [r, m]) => sum + Math.max(0, (m ?? 0) - (roleCounts[r] || 0)),
                  0
                );
                const atRisk = !met && remainingSlots <= unmetTotal + 1;
                return (
                  <span
                    key={role}
                    className={`px-2 py-0.5 rounded border ${
                      met
                        ? "bg-emerald-950/60 text-emerald-300 border-emerald-800"
                        : atRisk
                          ? "bg-rose-950/60 text-rose-300 border-rose-700"
                          : "bg-slate-950 text-slate-300 border-slate-800"
                    }`}
                  >
                    {role}: {count}/{req}
                    {atRisk ? " !" : ""}
                  </span>
                );
              })}
            </div>
            {(() => {
              const remainingSlots = draftState.rules.squad_size - myPicks.length;
              const unmetTotal = Object.entries(draftState.rules.role_minimums).reduce(
                (sum, [r, m]) => sum + Math.max(0, (m ?? 0) - (roleCounts[r] || 0)),
                0
              );
              if (unmetTotal > 0 && remainingSlots <= unmetTotal + 1) {
                return (
                  <div className="text-[11px] text-amber-300 bg-amber-950/40 border border-amber-800/70 rounded px-2.5 py-1">
                    Role minimums at risk: {unmetTotal} mandatory role slots needed in{" "}
                    {remainingSlots} remaining picks.
                  </div>
                );
              }
              return null;
            })()}
            <ul className="max-h-32 overflow-y-auto text-xs divide-y divide-slate-800/60">
              {myPicks.map((pk) => (
                <li key={pk.pick_number} className="py-1.5 flex justify-between">
                  <span className="text-slate-200">
                    #{pk.pick_number} {pk.player_name}
                  </span>
                  <span className="text-slate-400">
                    {pk.primary_role} ({pk.primary_overall})
                    {pk.price ? ` · ${pk.price}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </div>

          {/* All Teams Budgets / Rosters */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
            <h2 className="text-sm font-semibold text-white">League Teams</h2>
            <ul className="text-xs divide-y divide-slate-800/60">
              {draftState.teams.map((t) => {
                const count = draftState.picks.filter((p) => p.team_id === t.id).length;
                const isTeamLeader = isAuction && auc?.highest_bidder_team_id === t.id;
                const isTeamPassed = isAuction && passedTeamIds.has(t.id);
                const isTeamIneligible = isAuction && ineligibleTeamIds.has(t.id);
                return (
                  <li key={t.id} className="py-1.5 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-slate-200 font-medium">{t.team_name}</span>
                      {isTeamLeader && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800">
                          Leader
                        </span>
                      )}
                      {isTeamPassed && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-800">
                          Passed
                        </span>
                      )}
                      {!isTeamPassed && isTeamIneligible && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                          Can&apos;t bid
                        </span>
                      )}
                    </div>
                    <span className="text-slate-400">
                      {count}/{draftState.rules.squad_size}
                      {isAuction && auc ? ` · Budget ${auc.team_budgets[t.id] ?? 0}` : ""}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>

          {/* Activity & Pick Board */}
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
            <h2 className="text-sm font-semibold text-white">Live Feed & Picks</h2>
            {activityFeed.length > 0 && (
              <ul className="max-h-24 overflow-y-auto text-[11px] text-amber-300 space-y-0.5 pb-1 border-b border-slate-800">
                {activityFeed.slice(0, 6).map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            )}
            <ul className="max-h-32 overflow-y-auto text-xs divide-y divide-slate-800/60">
              {[...draftState.picks].reverse().map((pk) => {
                const team = draftState.teams.find((t) => t.id === pk.team_id);
                return (
                  <li key={pk.pick_number} className="py-1.5 flex justify-between gap-2">
                    <span className="text-slate-300 truncate">
                      <strong className="text-emerald-400">#{pk.pick_number}</strong>{" "}
                      {team?.team_name}: <strong className="text-white">{pk.player_name}</strong>
                      {pk.price ? ` (${pk.price})` : pk.is_auto_pick ? " (auto)" : ""}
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
            <div className="h-28 overflow-y-auto space-y-1 text-xs bg-slate-950 rounded-lg p-2.5 border border-slate-800">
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
