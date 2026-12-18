import { useEffect, useMemo, useState } from "react";
import { api, FixtureItem, LineupContext, SquadPlayer } from "../api/client";

interface LineupEditorProps {
  token: string;
  leagueId: string;
  fixture: FixtureItem;
  onSaved: () => void;
  onClose: () => void;
}

const ROLE_ORDER = ["opener", "middle_order", "wk", "all_rounder", "pace", "spin"];

export function LineupEditor({
  token,
  leagueId,
  fixture,
  onSaved,
  onClose,
}: LineupEditorProps) {
  const [ctx, setCtx] = useState<LineupContext | null>(null);
  const [xi, setXi] = useState<string[]>([]);
  const [bowlerPids, setBowlerPids] = useState<string[]>([]);
  const [captainId, setCaptainId] = useState<string>("");
  const [vcId, setVcId] = useState<string>("");
  const [openingBowlers, setOpeningBowlers] = useState<string[]>([]);
  const [deathBowlers, setDeathBowlers] = useState<string[]>([]);
  const [lockCountdown, setLockCountdown] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getMatchLineup(token, leagueId, fixture.id)
      .then((data) => {
        if (!active) return;
        setCtx(data);
        const l = data.lineup;
        if (l) {
          setXi(l.playing_xi);
          setBowlerPids(l.bowler_indices.map((i) => l.playing_xi[i]).filter(Boolean));
          setCaptainId(l.captain_id ?? l.playing_xi[0] ?? "");
          setVcId(l.vice_captain_id ?? l.playing_xi[1] ?? "");
          setOpeningBowlers(l.bowling_plan?.opening_bowlers ?? []);
          setDeathBowlers(l.bowling_plan?.death_bowlers ?? []);
        } else {
          setXi([]);
          setBowlerPids([]);
          setCaptainId("");
          setVcId("");
          setOpeningBowlers([]);
          setDeathBowlers([]);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load lineup");
      });
    return () => {
      active = false;
    };
  }, [token, leagueId, fixture.id]);

  useEffect(() => {
    if (!ctx?.lineup_lock_at) return;
    const update = () => {
      const diffSec = Math.max(
        0,
        Math.floor((new Date(ctx.lineup_lock_at!).getTime() - Date.now()) / 1000)
      );
      if (diffSec <= 0) {
        setLockCountdown("Locked");
        return;
      }
      const m = Math.floor(diffSec / 60);
      const s = diffSec % 60;
      setLockCountdown(`${m}m ${s.toString().padStart(2, "0")}s`);
    };
    update();
    const id = window.setInterval(update, 1000);
    return () => window.clearInterval(id);
  }, [ctx?.lineup_lock_at]);

  const squadMap = useMemo(() => {
    const m = new Map<string, SquadPlayer>();
    for (const s of ctx?.squad ?? []) m.set(s.player_id, s);
    return m;
  }, [ctx]);

  const groupedSquad = useMemo(() => {
    const groups: Record<string, SquadPlayer[]> = {};
    for (const r of ROLE_ORDER) groups[r] = [];
    for (const p of ctx?.squad ?? []) {
      const key = ROLE_ORDER.includes(p.primary_role) ? p.primary_role : "middle_order";
      groups[key].push(p);
    }
    return groups;
  }, [ctx]);

  const isLocked = Boolean(ctx?.is_locked || ctx?.lineup?.is_locked);
  const reqBowlers = ctx?.format === "TEST" ? 4 : 5;
  const minBwlRating = ctx?.min_bowling_rating ?? 35;

  const isBowlerEligible = (p: SquadPlayer) =>
    (p.primary_role === "pace" ||
      p.primary_role === "spin" ||
      p.primary_role === "all_rounder" ||
      p.bowling_type !== "none") &&
    Math.max(p.bowl_wicket_taking ?? 50, p.bowl_control ?? 50) >= minBwlRating;

  const validationHints = useMemo(() => {
    const hints: string[] = [];
    if (xi.length !== 11) hints.push(`Need 11 players (selected ${xi.length})`);
    const xiPlayers = xi.map((id) => squadMap.get(id)).filter((p): p is SquadPlayer => Boolean(p));
    const hasWk = xiPlayers.some((p) => p.primary_role === "wk" || (p.keeping ?? 0) >= 40);
    if (xi.length === 11 && !hasWk) hints.push("Need a wicketkeeper");
    const activeBowlers = bowlerPids.filter((id) => xi.includes(id));
    if (activeBowlers.length < reqBowlers) {
      hints.push(`Only ${activeBowlers.length} bowlers: need ${reqBowlers}`);
    }
    if (!captainId || !xi.includes(captainId)) hints.push("Select a Captain from the XI");
    if (!vcId || !xi.includes(vcId) || vcId === captainId) {
      hints.push("Select a distinct Vice-Captain from the XI");
    }
    return hints;
  }, [xi, bowlerPids, captainId, vcId, squadMap, reqBowlers]);

  function toggleInXi(pid: string) {
    if (isLocked) return;
    setSavedMsg(null);
    if (xi.includes(pid)) {
      setXi((prev) => prev.filter((id) => id !== pid));
      setBowlerPids((prev) => prev.filter((id) => id !== pid));
      setOpeningBowlers((prev) => prev.filter((id) => id !== pid));
      setDeathBowlers((prev) => prev.filter((id) => id !== pid));
      if (captainId === pid) setCaptainId("");
      if (vcId === pid) setVcId("");
    } else if (xi.length < 11) {
      setXi((prev) => [...prev, pid]);
      const p = squadMap.get(pid);
      if (p && isBowlerEligible(p)) {
        setBowlerPids((prev) => [...prev, pid]);
      }
    }
  }

  function moveXi(idx: number, dir: -1 | 1) {
    if (isLocked) return;
    const target = idx + dir;
    if (target < 0 || target >= xi.length) return;
    setSavedMsg(null);
    setXi((prev) => {
      const next = [...prev];
      [next[idx], next[target]] = [next[target], next[idx]];
      return next;
    });
  }

  function toggleBowler(pid: string) {
    if (isLocked) return;
    setSavedMsg(null);
    setBowlerPids((prev) =>
      prev.includes(pid) ? prev.filter((id) => id !== pid) : [...prev, pid]
    );
  }

  function applyPreset(preset: {
    playing_xi: string[];
    bowler_indices: number[];
    captain_id: string | null;
    vice_captain_id: string | null;
    bowling_plan?: { opening_bowlers?: string[]; death_bowlers?: string[] };
  }) {
    if (isLocked) return;
    setSavedMsg(null);
    setXi(preset.playing_xi);
    setBowlerPids(preset.bowler_indices.map((i) => preset.playing_xi[i]).filter(Boolean));
    setCaptainId(preset.captain_id ?? preset.playing_xi[0] ?? "");
    setVcId(preset.vice_captain_id ?? preset.playing_xi[1] ?? "");
    setOpeningBowlers(preset.bowling_plan?.opening_bowlers ?? []);
    setDeathBowlers(preset.bowling_plan?.death_bowlers ?? []);
  }

  async function handleSave() {
    if (!ctx || isLocked) return;
    setError(null);
    setSavedMsg(null);
    setSaving(true);
    try {
      const bowlerIndices = bowlerPids
        .map((pid) => xi.indexOf(pid))
        .filter((i) => i >= 0);
      await api.saveMatchLineup(token, leagueId, fixture.id, {
        playing_xi: xi,
        captain_id: captainId,
        vice_captain_id: vcId,
        bowler_indices: bowlerIndices,
        bowling_plan: {
          opening_bowlers: openingBowlers.filter((p) => xi.includes(p)).slice(0, 2),
          death_bowlers: deathBowlers.filter((p) => xi.includes(p)).slice(0, 2),
          over_assignments: {},
        },
      });
      setCtx((prev) => (prev ? { ...prev, is_saved: true } : prev));
      setSavedMsg("Lineup saved!");
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save lineup");
    } finally {
      setSaving(false);
    }
  }

  if (!ctx) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 text-sm text-slate-400">
        Loading lineup...
      </div>
    );
  }

  return (
    <div className="bg-slate-900 border border-emerald-700/70 rounded-xl p-4 sm:p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-white flex items-center gap-2">
            {isLocked && <span aria-label="Locked">&#128274;</span>}
            Lineup: {fixture.home_team_name} vs {fixture.away_team_name}
          </h3>
          <div className="text-xs text-slate-400 mt-0.5">
            {ctx.format} &middot; Status:{" "}
            <strong className="text-emerald-400">{ctx.lineup?.status ?? "MISSING"}</strong>
            {ctx.lineup_lock_at && (
              <span className="ml-2">
                &middot; Lock:{" "}
                <strong className={isLocked ? "text-rose-400" : "text-amber-300"}>
                  {isLocked ? "Locked" : lockCountdown}
                </strong>
              </span>
            )}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="text-xs text-slate-400 hover:text-white px-2 py-1"
        >
          Close
        </button>
      </div>

      {error && (
        <div className="text-xs text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-3 py-2">
          {error}
        </div>
      )}
      {savedMsg && (
        <div className="text-xs text-emerald-300 bg-emerald-950/60 border border-emerald-800 rounded-lg px-3 py-2">
          {savedMsg}
        </div>
      )}

      {!ctx.is_saved && !isLocked && (
        <div className="text-xs font-medium text-rose-200 bg-rose-950/60 border border-rose-700/80 rounded-lg px-3 py-2">
          Lineup missing &mdash; you must select 11 players and click Save Lineup before the lock deadline, or your team will forfeit.
        </div>
      )}

      {!isLocked && (
        <div className="flex flex-wrap gap-2">
          {ctx.last_lineup && (
            <button
              type="button"
              onClick={() => applyPreset(ctx.last_lineup!)}
              className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200"
            >
              Copy last match lineup (must still Save)
            </button>
          )}
        </div>
      )}

      {!isLocked && validationHints.length > 0 && (
        <div className="text-xs text-amber-300 bg-amber-950/50 border border-amber-800 rounded-lg px-3 py-2 space-y-0.5">
          {validationHints.map((h) => (
            <div key={h}>&bull; {h}</div>
          ))}
        </div>
      )}

      <div className="grid lg:grid-cols-12 gap-4">
        {/* Squad grouped by role (only shown/editable before lock, or compact when locked) */}
        {!isLocked && (
          <div className="lg:col-span-6 space-y-3 max-h-[420px] overflow-y-auto pr-1">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Your Squad ({xi.length}/11 selected)
            </h4>
            {ROLE_ORDER.map((roleKey) => {
              const list = groupedSquad[roleKey] ?? [];
              if (list.length === 0) return null;
              return (
                <div key={roleKey} className="space-y-1">
                  <div className="text-[11px] uppercase font-semibold text-slate-400">
                    {roleKey.replace("_", " ")}
                  </div>
                  <div className="space-y-1">
                    {list.map((p) => {
                      const inXi = xi.includes(p.player_id);
                      return (
                        <button
                          key={p.player_id}
                          type="button"
                          onClick={() => toggleInXi(p.player_id)}
                          className={`w-full text-left px-2.5 py-2 rounded-lg border text-xs flex items-center justify-between gap-2 transition ${
                            inXi
                              ? "bg-emerald-950/50 border-emerald-600 text-white"
                              : "bg-slate-950 border-slate-800 text-slate-300 hover:border-slate-700"
                          }`}
                        >
                          <div>
                            <div className="font-medium">{p.name}</div>
                            <div className="text-[10px] text-slate-400">
                              OVR {p.primary_overall} &middot; PWR {p.bat_power ?? "-"} &middot; WKT{" "}
                              {p.bowl_wicket_taking ?? "-"} &middot; CTL {p.bowl_control ?? "-"}
                            </div>
                          </div>
                          <span className="text-[11px] font-semibold text-emerald-400">
                            {inXi ? "In XI" : "+ Add"}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Batting Order 1-11 + C / VC + Bowling Plan */}
        <div className={`${isLocked ? "lg:col-span-6" : "lg:col-span-6"} space-y-3`}>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Playing XI (Batting Order)
          </h4>
          <div className="space-y-1.5">
            {xi.map((pid, idx) => {
              const p = squadMap.get(pid);
              if (!p) return null;
              const isBowler = bowlerPids.includes(pid);
              const eligibleBowler = isBowlerEligible(p);
              return (
                <div
                  key={pid}
                  className="px-2.5 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs flex flex-wrap items-center justify-between gap-2"
                >
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500 font-mono w-5">{idx + 1}.</span>
                    <div>
                      <span className="text-white font-medium">{p.name}</span>{" "}
                      <span className="text-[10px] uppercase text-slate-400">
                        {p.primary_role} ({p.primary_overall})
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={isLocked}
                      onClick={() => setCaptainId(pid)}
                      className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                        captainId === pid
                          ? "bg-amber-600 border-amber-400 text-white"
                          : "bg-slate-900 border-slate-700 text-slate-400"
                      }`}
                    >
                      C
                    </button>
                    <button
                      type="button"
                      disabled={isLocked}
                      onClick={() => setVcId(pid)}
                      className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                        vcId === pid
                          ? "bg-sky-600 border-sky-400 text-white"
                          : "bg-slate-900 border-slate-700 text-slate-400"
                      }`}
                    >
                      VC
                    </button>
                    {eligibleBowler && (
                      <button
                        type="button"
                        disabled={isLocked}
                        onClick={() => toggleBowler(pid)}
                        className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                          isBowler
                            ? "bg-emerald-700 border-emerald-500 text-white"
                            : "bg-slate-900 border-slate-700 text-slate-400"
                        }`}
                      >
                        BWL
                      </button>
                    )}
                    {!isLocked && (
                      <>
                        <button
                          type="button"
                          onClick={() => moveXi(idx, -1)}
                          disabled={idx === 0}
                          className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 disabled:opacity-30"
                        >
                          &uarr;
                        </button>
                        <button
                          type="button"
                          onClick={() => moveXi(idx, 1)}
                          disabled={idx === xi.length - 1}
                          className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 disabled:opacity-30"
                        >
                          &darr;
                        </button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Bowling Plan */}
          {!isLocked && bowlerPids.length > 0 && (
            <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 space-y-2 text-xs">
              <div className="font-semibold text-slate-300">Bowling Plan</div>
              <div className="flex flex-wrap gap-1.5">
                {bowlerPids
                  .filter((id) => xi.includes(id))
                  .map((pid) => {
                    const p = squadMap.get(pid);
                    if (!p) return null;
                    const isOpen = openingBowlers.includes(pid);
                    const isDeath = deathBowlers.includes(pid);
                    return (
                      <div key={pid} className="flex items-center gap-1 bg-slate-900 px-2 py-1 rounded border border-slate-800">
                        <span className="text-slate-200">{p.name}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setOpeningBowlers((prev) =>
                              prev.includes(pid) ? prev.filter((x) => x !== pid) : [...prev, pid].slice(-2)
                            )
                          }
                          className={`px-1 rounded text-[10px] ${
                            isOpen ? "bg-sky-600 text-white" : "bg-slate-800 text-slate-400"
                          }`}
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setDeathBowlers((prev) =>
                              prev.includes(pid) ? prev.filter((x) => x !== pid) : [...prev, pid].slice(-2)
                            )
                          }
                          className={`px-1 rounded text-[10px] ${
                            isDeath ? "bg-rose-600 text-white" : "bg-slate-800 text-slate-400"
                          }`}
                        >
                          Death
                        </button>
                      </div>
                    );
                  })}
              </div>
            </div>
          )}
        </div>

        {/* Opponent's Revealed Lineup (after lock) */}
        {isLocked && ctx.opponent_lineup && (
          <div className="lg:col-span-6 space-y-2">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-sky-400">
              Opponent Lineup ({ctx.opponent_lineup.status})
            </h4>
            <div className="space-y-1.5">
              {(ctx.opponent_lineup.players ?? []).map((op, idx) => (
                <div
                  key={op.player_id}
                  className="px-2.5 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs flex items-center justify-between"
                >
                  <div>
                    <span className="text-slate-500 font-mono mr-2">{idx + 1}.</span>
                    <span className="text-slate-200 font-medium">{op.name}</span>
                  </div>
                  <div className="flex items-center gap-1.5 text-[10px]">
                    {ctx.opponent_lineup?.captain_id === op.player_id && (
                      <span className="px-1.5 py-0.5 rounded bg-amber-600 text-white font-bold">C</span>
                    )}
                    {ctx.opponent_lineup?.vice_captain_id === op.player_id && (
                      <span className="px-1.5 py-0.5 rounded bg-sky-600 text-white font-bold">VC</span>
                    )}
                    <span className="text-slate-400 uppercase">
                      {op.primary_role} ({op.primary_overall})
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {!isLocked && (
        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            disabled={saving || validationHints.length > 0}
            onClick={() => void handleSave()}
            className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-semibold text-white transition"
          >
            {saving ? "Saving..." : "Save Lineup"}
          </button>
        </div>
      )}
    </div>
  );
}
