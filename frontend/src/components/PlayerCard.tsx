import { useState } from "react";
import type { CompetitionStats, PlayerRawStats } from "../api/client";

export const ROLE_LABELS: Record<string, string> = {
  opener: "Opening Batter",
  middle_order: "Middle Order Batter",
  wk: "Wicketkeeper Batter",
  all_rounder: "All-Rounder",
  pace: "Fast Bowler",
  spin: "Spin Bowler",
};

const ROLE_COLORS: Record<string, string> = {
  opener: "bg-sky-500/20 text-sky-300 border-sky-500/40",
  middle_order: "bg-indigo-500/20 text-indigo-300 border-indigo-500/40",
  wk: "bg-amber-500/20 text-amber-300 border-amber-500/40",
  all_rounder: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  pace: "bg-rose-500/20 text-rose-300 border-rose-500/40",
  spin: "bg-purple-500/20 text-purple-300 border-purple-500/40",
};

const CATEGORY_COLORS: Record<string, string> = {
  Marquee: "bg-amber-500/20 text-amber-300 border-amber-400/50",
  "IPL Legend": "bg-yellow-500/20 text-yellow-200 border-yellow-400/50",
  "Capped Indian": "bg-blue-500/20 text-blue-300 border-blue-400/40",
  "Capped Overseas": "bg-teal-500/20 text-teal-300 border-teal-400/40",
  Uncapped: "bg-slate-700/50 text-slate-300 border-slate-600/50",
};

export interface PlayerCardData {
  player_id: string;
  name: string;
  country?: string | null;
  primary_role: string;
  batting_hand?: string | null;
  bowling_style?: string | null;
  bowling_type?: string | null;
  image_url?: string | null;
  player_category?: string | null;
  primary_overall: number;
  bat_power?: number;
  bat_tempo?: number;
  bat_consistency?: number;
  bat_anchor?: number;
  bat_vs_pace?: number;
  bat_vs_spin?: number;
  bat_clutch?: number;
  bowl_wicket_taking?: number;
  bowl_control?: number;
  bowl_powerplay?: number;
  bowl_death?: number;
  fielding?: number;
  keeping?: number;
  raw_stats?: PlayerRawStats | null;
}

export function PlayerAvatar({
  name,
  imageUrl,
  size = "md",
}: {
  name: string;
  imageUrl?: string | null;
  size?: "sm" | "md" | "lg";
}) {
  const [failed, setFailed] = useState(false);
  const dims =
    size === "lg"
      ? "w-24 h-24 sm:w-28 sm:h-28"
      : size === "md"
      ? "w-14 h-14"
      : "w-9 h-9";

  const initials = name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? "")
    .join("");

  if (!imageUrl || failed) {
    return (
      <div
        className={`${dims} rounded-xl bg-gradient-to-br from-slate-800 via-slate-900 to-slate-950 border border-slate-700/80 flex flex-col items-center justify-center shrink-0 overflow-hidden select-none`}
        title={name}
      >
        <svg
          viewBox="0 0 64 64"
          className={size === "sm" ? "w-5 h-5 text-slate-500" : "w-9 h-9 text-slate-500"}
          fill="currentColor"
          aria-hidden="true"
        >
          <circle cx="32" cy="22" r="11" />
          <path d="M12 56c0-11 9-18 20-18s20 7 20 18H12z" />
        </svg>
        {size !== "sm" && (
          <span className="text-[10px] font-bold tracking-wider text-slate-400 -mt-1">
            {initials || "XI"}
          </span>
        )}
      </div>
    );
  }

  return (
    <div
      className={`${dims} rounded-xl bg-slate-900 border border-amber-500/30 shrink-0 overflow-hidden shadow-inner`}
    >
      <img
        src={imageUrl}
        alt={name}
        loading="lazy"
        onError={() => setFailed(true)}
        className="w-full h-full object-cover object-top"
      />
    </div>
  );
}

function StatBlock({
  label,
  stats,
  isBowler,
}: {
  label: string;
  stats: CompetitionStats | null | undefined;
  isBowler: boolean;
}) {
  if (!stats || stats.matches === 0) {
    return (
      <div className="text-[11px] text-slate-500 py-2 text-center bg-slate-950/60 rounded-lg border border-slate-800/70">
        No {label} appearances recorded
      </div>
    );
  }

  const span =
    stats.first_season && stats.last_season
      ? stats.first_season === stats.last_season
        ? `${stats.first_season}`
        : `${stats.first_season}–${stats.last_season}`
      : null;

  return (
    <div className="bg-slate-950/70 border border-slate-800/80 rounded-lg p-2.5 space-y-2">
      <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-slate-400">
        <span className="font-semibold text-amber-300">{label}</span>
        {span && <span>Seasons {span}</span>}
      </div>
      <div className="grid grid-cols-4 gap-1.5 text-center">
        <div className="bg-slate-900/80 rounded px-1.5 py-1">
          <div className="text-[10px] text-slate-400">MAT</div>
          <div className="text-xs font-bold text-white">{stats.matches}</div>
        </div>
        {isBowler ? (
          <>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">WKTS</div>
              <div className="text-xs font-bold text-emerald-400">{stats.wickets}</div>
            </div>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">ECON</div>
              <div className="text-xs font-bold text-white">{stats.economy.toFixed(2)}</div>
            </div>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">B.AVG</div>
              <div className="text-xs font-bold text-slate-200">
                {stats.wickets > 0 ? stats.bowling_avg.toFixed(1) : "—"}
              </div>
            </div>
          </>
        ) : (
          <>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">RUNS</div>
              <div className="text-xs font-bold text-emerald-400">{stats.runs.toLocaleString()}</div>
            </div>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">AVG</div>
              <div className="text-xs font-bold text-white">{stats.average.toFixed(1)}</div>
            </div>
            <div className="bg-slate-900/80 rounded px-1.5 py-1">
              <div className="text-[10px] text-slate-400">SR</div>
              <div className="text-xs font-bold text-amber-300">{stats.strike_rate.toFixed(1)}</div>
            </div>
          </>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400 pt-0.5">
        {isBowler ? (
          <span>
            Runs: <strong className="text-slate-200">{stats.runs}</strong> &middot; SR:{" "}
            <strong className="text-slate-200">{stats.strike_rate.toFixed(1)}</strong>
          </span>
        ) : (
          <span>
            HS: <strong className="text-slate-200">{stats.highest_score}</strong> &middot; 50s/100s:{" "}
            <strong className="text-slate-200">
              {stats.fifties}/{stats.hundreds}
            </strong>
          </span>
        )}
        {!isBowler && stats.wickets > 0 && (
          <span>
            Wkts: <strong className="text-slate-200">{stats.wickets}</strong> (Econ{" "}
            {stats.economy.toFixed(2)})
          </span>
        )}
      </div>
    </div>
  );
}

export function PlayerCard({
  player,
  variant = "grid",
  actionLabel,
  actionDisabled,
  onAction,
  onInspect,
}: {
  player: PlayerCardData;
  variant?: "showcase" | "grid";
  actionLabel?: string;
  actionDisabled?: boolean;
  onAction?: () => void;
  onInspect?: () => void;
}) {
  const [statTab, setStatTab] = useState<"ipl" | "t20i" | "t20_overall">("ipl");
  const roleLabel = ROLE_LABELS[player.primary_role] ?? player.primary_role.toUpperCase();
  const roleBadge = ROLE_COLORS[player.primary_role] ?? "bg-slate-800 text-slate-200 border-slate-700";
  const catLabel = player.player_category || (player.country === "India" ? "Capped Indian" : "Capped");
  const catBadge = CATEGORY_COLORS[catLabel] ?? "bg-slate-800 text-slate-300 border-slate-700";
  const isBowler = player.primary_role === "pace" || player.primary_role === "spin";

  const raw = player.raw_stats;
  const activeStats =
    statTab === "ipl"
      ? raw?.ipl
      : statTab === "t20i"
      ? raw?.t20i
      : raw?.t20_overall;

  const hasSeparatedStats = Boolean(raw?.ipl || raw?.t20i || raw?.t20_overall);

  return (
    <div
      className={`rounded-2xl border bg-gradient-to-br from-slate-900 via-slate-900 to-slate-950 shadow-lg overflow-hidden transition ${
        variant === "showcase"
          ? "border-amber-500/40 p-4 sm:p-5 space-y-4"
          : "border-slate-800 hover:border-emerald-500/50 p-3.5 space-y-3 flex flex-col justify-between"
      }`}
    >
      {/* Top Header: Photo + Identity + OVR */}
      <div className="flex items-start gap-3.5">
        <PlayerAvatar
          name={player.name}
          imageUrl={player.image_url}
          size={variant === "showcase" ? "lg" : "md"}
        />

        <div className="flex-1 min-w-0">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h3
                className={`font-bold text-white truncate ${
                  variant === "showcase" ? "text-lg sm:text-xl" : "text-sm sm:text-base"
                }`}
              >
                {player.name}
              </h3>
              <div className="flex flex-wrap items-center gap-1.5 mt-1">
                <span className={`text-[10px] font-semibold px-2 py-0.5 rounded-full border ${roleBadge}`}>
                  {roleLabel}
                </span>
                <span className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${catBadge}`}>
                  {catLabel}
                </span>
              </div>
            </div>

            <div className="shrink-0 text-center bg-gradient-to-b from-amber-500/20 to-emerald-500/10 border border-amber-400/40 rounded-xl px-2.5 py-1.5">
              <div className="text-[9px] font-bold uppercase tracking-wider text-amber-300">OVR</div>
              <div className="text-lg font-extrabold text-white leading-none">
                {player.primary_overall}
              </div>
            </div>
          </div>

          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-300">
            <span>
              <strong className="text-slate-400 font-medium">Country:</strong>{" "}
              {player.country || "International"}
            </span>
            <span>
              <strong className="text-slate-400 font-medium">Bat:</strong>{" "}
              {player.batting_hand || "Right-hand bat"}
            </span>
            <span>
              <strong className="text-slate-400 font-medium">Bowl:</strong>{" "}
              {player.bowling_style && player.bowling_style !== "None"
                ? player.bowling_style
                : "Occasional / None"}
            </span>
          </div>
        </div>
      </div>

      {/* Separated Competition Stats (IPL / T20I / Overall T20) */}
      {hasSeparatedStats ? (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex gap-1 bg-slate-950 p-0.5 rounded-lg border border-slate-800">
              {(
                [
                  { key: "ipl", label: "IPL" },
                  { key: "t20i", label: "T20I" },
                  { key: "t20_overall", label: "Overall T20" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setStatTab(tab.key)}
                  className={`px-2 py-0.5 rounded text-[10px] font-semibold transition ${
                    statTab === tab.key
                      ? "bg-amber-500 text-slate-950"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            {raw?.stats_season_label && (
              <span className="text-[9px] text-slate-500 hidden sm:inline">
                {String(raw.stats_season_label)}
              </span>
            )}
          </div>
          <StatBlock
            label={statTab === "ipl" ? "IPL Career" : statTab === "t20i" ? "T20I Career" : "Overall T20"}
            stats={activeStats}
            isBowler={isBowler}
          />
        </div>
      ) : (
        raw && (
          <div className="grid grid-cols-4 gap-1.5 text-center bg-slate-950/60 border border-slate-800/80 rounded-lg p-2 text-[11px]">
            <div>
              <div className="text-[9px] text-slate-400">RUNS</div>
              <div className="font-bold text-white">{String(raw.career_runs ?? 0)}</div>
            </div>
            <div>
              <div className="text-[9px] text-slate-400">AVG</div>
              <div className="font-bold text-white">{String(raw.batting_avg ?? 0)}</div>
            </div>
            <div>
              <div className="text-[9px] text-slate-400">SR</div>
              <div className="font-bold text-amber-300">{String(raw.strike_rate ?? 0)}</div>
            </div>
            <div>
              <div className="text-[9px] text-slate-400">WKTS</div>
              <div className="font-bold text-emerald-400">{String(raw.career_wickets ?? 0)}</div>
            </div>
          </div>
        )
      )}

      {/* Attribute Points Bar */}
      <div className="grid grid-cols-3 sm:grid-cols-5 gap-1.5 text-center text-[10px]">
        <div className="bg-slate-950/80 border border-slate-800/80 rounded px-1.5 py-1">
          <span className="text-slate-400">PWR </span>
          <strong className="text-white">{player.bat_power ?? 50}</strong>
        </div>
        <div className="bg-slate-950/80 border border-slate-800/80 rounded px-1.5 py-1">
          <span className="text-slate-400">TMP </span>
          <strong className="text-white">{player.bat_tempo ?? 50}</strong>
        </div>
        <div className="bg-slate-950/80 border border-slate-800/80 rounded px-1.5 py-1">
          <span className="text-slate-400">CON </span>
          <strong className="text-white">{player.bat_consistency ?? 50}</strong>
        </div>
        <div className="bg-slate-950/80 border border-slate-800/80 rounded px-1.5 py-1">
          <span className="text-slate-400">WKT </span>
          <strong className="text-emerald-300">{player.bowl_wicket_taking ?? 50}</strong>
        </div>
        <div className="bg-slate-950/80 border border-slate-800/80 rounded px-1.5 py-1 col-span-2 sm:col-span-1">
          <span className="text-slate-400">CTL </span>
          <strong className="text-sky-300">{player.bowl_control ?? 50}</strong>
        </div>
      </div>

      {/* Optional Footer Actions (for Snake Draft Grid) */}
      {(onAction || onInspect) && (
        <div className="flex items-center gap-2 pt-1">
          {onInspect && (
            <button
              type="button"
              onClick={onInspect}
              className="flex-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium text-slate-200 transition"
            >
              Details
            </button>
          )}
          {onAction && actionLabel && (
            <button
              type="button"
              disabled={actionDisabled}
              onClick={onAction}
              className="flex-1 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 text-xs font-semibold text-white transition"
            >
              {actionLabel}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
