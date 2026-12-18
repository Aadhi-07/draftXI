const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

export type MatchFormat = "T20" | "ODI" | "TEST";
export type LeagueStatus = "LOBBY" | "DRAFTING" | "IN_SEASON" | "COMPLETED";

export interface User {
  id: string;
  email: string;
  username: string;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface RoleMinimums {
  opener: number;
  middle_order?: number;
  wk: number;
  all_rounder: number;
  pace: number;
  spin: number;
}

export interface LeagueRules {
  squad_size: number;
  min_squad?: number;
  max_squad?: number;
  role_minimums: RoleMinimums;
  pick_timer_seconds: number;
  draft_type: "snake" | "auction";
  purse?: number;
  auction_budget?: number;
  lineup_lock_minutes?: number;
}

export interface LeagueTeam {
  id: string;
  user_id: string;
  username: string;
  team_name: string;
  draft_position: number | null;
  joined_at: string;
}

export interface League {
  id: string;
  name: string;
  invite_code: string;
  commissioner_id: string;
  format: MatchFormat;
  status: LeagueStatus;
  max_teams: number;
  rules: LeagueRules;
  created_at: string;
  team_count: number;
}

export interface LeagueDetail extends League {
  teams: LeagueTeam[];
}

export interface CompetitionStats {
  matches: number;
  innings: number;
  runs: number;
  balls: number;
  average: number;
  strike_rate: number;
  hundreds: number;
  fifties: number;
  highest_score: number;
  fours: number;
  sixes: number;
  wickets: number;
  bowl_balls: number;
  bowl_runs: number;
  economy: number;
  bowling_avg: number;
  bowling_sr: number;
  first_season?: number | null;
  last_season?: number | null;
}

export interface PlayerRawStats {
  ipl?: CompetitionStats | null;
  t20i?: CompetitionStats | null;
  t20_overall?: CompetitionStats | null;
  stats_season_label?: string | null;
  [key: string]: unknown;
}

export interface PlayerRating {
  player_id: string;
  name: string;
  country?: string | null;
  primary_role: string;
  bowling_type: string;
  batting_hand: string | null;
  bowling_style?: string | null;
  image_url?: string | null;
  player_category?: string | null;
  primary_overall: number;
  bat_power: number;
  bat_tempo: number;
  bat_consistency: number;
  bat_anchor: number;
  bat_vs_pace: number;
  bat_vs_spin: number;
  bat_clutch: number;
  bowl_wicket_taking: number;
  bowl_control: number;
  bowl_powerplay: number;
  bowl_death: number;
  bowl_stamina: number;
  fielding: number;
  keeping: number;
  form: number;
  is_rookie: boolean;
  raw_stats: PlayerRawStats | null;
  sample_balls_bat: number;
  sample_balls_bowl: number;
}

export interface DraftPickItem {
  pick_number: number;
  round_number: number;
  team_id: string;
  player_id: string;
  player_name: string;
  primary_role: string;
  country?: string | null;
  batting_hand?: string | null;
  bowling_style?: string | null;
  image_url?: string | null;
  player_category?: string | null;
  primary_overall: number;
  price?: number | null;
  is_auto_pick: boolean;
}

export interface DraftChatItem {
  id: string;
  username: string;
  message: string;
  created_at: string;
}

export interface DraftState {
  type: "draft_state";
  league_id: string;
  league_name: string;
  commissioner_id: string;
  format: MatchFormat;
  draft_type?: "snake" | "auction";
  rules: LeagueRules;
  auction?: {
    phase: "NOMINATING" | "BIDDING" | "SET_BREAK" | "COMPLETED";
    nominator_team_id: string | null;
    nominated_player: {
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
    } | null;
    current_bid: number;
    next_min_bid?: number;
    next_increment?: number;
    base_price?: number;
    purse?: number;
    min_squad?: number;
    max_squad?: number;
    unmet_minimums?: Record<string, Record<string, number>>;
    bid_timer_seconds?: number;
    bid_reset_min_seconds?: number;
    min_increment: number;
    highest_bidder_team_id: string | null;
    team_budgets: Record<string, number>;
    max_bids: Record<string, number>;
    can_bid_roles: Record<string, boolean>;
    passed_user_ids?: string[];
    passed_team_ids?: string[];
    ineligible_team_ids?: string[];
    ineligible_user_ids?: string[];
    set_order_list?: string[];
    current_set?: {
      role: string;
      label: string;
      set_index: number;
      total_sets: number;
      player_position: number;
      set_total: number;
      in_unsold_round?: boolean;
    };
    set_break?: {
      role: string;
      label: string;
      player_count: number;
      set_index: number;
      total_sets: number;
      break_until: string;
    } | null;
    can_claim_unsold?: Record<string, boolean>;
    unsold_players?: {
      player_id: string;
      name: string;
      primary_role: string;
      primary_overall: number;
    }[];
  } | null;
  session: {
    id: string;
    status: "ACTIVE" | "PAUSED" | "COMPLETED";
    current_pick_number: number;
    current_round: number | null;
    total_picks: number;
    current_team_id: string | null;
    pick_timer_seconds: number;
    pick_deadline: string | null;
    paused_remaining_seconds: number | null;
  };
  teams: {
    id: string;
    user_id: string;
    username: string;
    team_name: string;
    draft_position: number | null;
  }[];
  picks: DraftPickItem[];
  chat: DraftChatItem[];
  server_time: string;
}

export function getLeagueWsUrl(leagueId: string, token: string): string {
  const base = API_URL.replace(/^http/, "ws");
  return `${base}/ws/leagues/${leagueId}?token=${encodeURIComponent(token)}`;
}

export function getDraftWsUrl(leagueId: string, token: string): string {
  const base = API_URL.replace(/^http/, "ws");
  return `${base}/ws/leagues/${leagueId}/draft?token=${encodeURIComponent(token)}`;
}

export function getSeasonWsUrl(leagueId: string, token: string): string {
  const base = API_URL.replace(/^http/, "ws");
  return `${base}/ws/leagues/${leagueId}/season?token=${encodeURIComponent(token)}`;
}

export interface StandingRow {
  team_id: string;
  team_name: string;
  played: number;
  won: number;
  lost: number;
  tied: number;
  points: number;
  nrr: number;
}

export interface FixtureItem {
  id: string;
  round_number: number;
  stage: "LEAGUE" | "SEMI_1" | "SEMI_2" | "FINAL";
  home_team_id: string;
  home_team_name: string;
  away_team_id: string;
  away_team_name: string;
  pitch_type: string;
  scheduled_at: string;
  lineup_lock_at?: string | null;
  status: "SCHEDULED" | "LIVE" | "COMPLETED";
  winner_team_id: string | null;
  result_summary: string | null;
  lineup_team_ids: string[];
  lineup_statuses?: Record<string, string>;
  is_lineup_locked?: boolean;
}

export interface SeasonData {
  season: {
    id: string;
    league_id: string;
    league_name: string;
    commissioner_id: string;
    status: "ROUND_ROBIN" | "PLAYOFFS" | "COMPLETED";
    champion_team_id: string | null;
    champion_team_name: string | null;
  };
  standings: StandingRow[];
  fixtures: FixtureItem[];
}

export interface SquadPlayer {
  player_id: string;
  name: string;
  primary_role: string;
  bowling_type: string;
  primary_overall: number;
  bat_power?: number;
  bat_tempo?: number;
  bat_consistency?: number;
  bowl_wicket_taking?: number;
  bowl_control?: number;
  fielding?: number;
  keeping?: number;
  form?: number;
}

export interface LineupData {
  id?: string;
  playing_xi: string[];
  bowler_indices: number[];
  captain_id: string | null;
  vice_captain_id: string | null;
  bowling_plan: {
    opening_bowlers?: string[];
    death_bowlers?: string[];
    over_assignments?: Record<string, number>;
  };
  status: "DRAFT" | "LOCKED" | "AUTO";
  is_locked: boolean;
  is_saved?: boolean;
  players?: { player_id: string; name: string; primary_role: string; primary_overall: number }[];
}

export interface LineupContext {
  fixture_id: string;
  league_id: string;
  format: MatchFormat;
  lineup_lock_at: string | null;
  scheduled_at: string;
  is_locked: boolean;
  is_saved: boolean;
  min_bowling_rating: number;
  lineup: LineupData | null;
  last_lineup: Omit<LineupData, "status" | "is_locked"> | null;
  opponent_lineup: LineupData | null;
  squad: SquadPlayer[];
}

export interface MatchDetail {
  fixture_id: string;
  status: string;
  pitch_type: string;
  seed: number;
  result_summary: string | null;
  scorecard: {
    innings: {
      batting_team_name: string;
      bowling_team_name: string;
      runs: number;
      wickets: number;
      overs_str: string;
      extras: number;
      batters: {
        name: string;
        runs: number;
        balls: number;
        fours: number;
        sixes: number;
        strike_rate: number;
        is_out: boolean;
        dismissal: string | null;
      }[];
      bowlers: {
        name: string;
        overs_str: string;
        runs_conceded: number;
        wickets: number;
        economy: number;
      }[];
    }[];
  } | null;
  ball_events: {
    seq: number;
    innings: number;
    over: number;
    ball_in_over: number;
    phase: string;
    batter_name: string;
    bowler_name: string;
    outcome: string;
    runs_batter: number;
    runs_extras: number;
    is_wicket: boolean;
    wicket_kind: string | null;
    total_score: number;
    total_wickets: number;
  }[];
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...options, headers });
  } catch (err) {
    throw new Error(
      err instanceof Error ? `${err.message} (${path})` : `Network error (${path})`
    );
  }
  if (!res.ok) {
    const rawText = await res.text().catch(() => "");
    let detailMsg = "";
    try {
      const parsed = rawText ? JSON.parse(rawText) : {};
      const d = parsed?.detail;
      if (typeof d === "string") {
        detailMsg = d;
      } else if (d && typeof d === "object" && "message" in d) {
        detailMsg = String(d.message);
      } else if (Array.isArray(d)) {
        detailMsg = d.map((item) => item?.msg || JSON.stringify(item)).join("; ");
      }
    } catch {
      detailMsg = rawText.slice(0, 200);
    }
    throw new Error(detailMsg || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  register: (email: string, username: string, password: string) =>
    request<TokenResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, username, password }),
    }),

  login: (identifier: string, password: string) =>
    request<TokenResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ identifier, password }),
    }),

  me: (token: string) => request<User>("/api/auth/me", {}, token),

  listLeagues: (token: string) => request<League[]>("/api/leagues", {}, token),

  createLeague: (
    token: string,
    payload: {
      name: string;
      team_name: string;
      format: MatchFormat;
      max_teams: number;
      rules?: Partial<LeagueRules>;
    }
  ) =>
    request<LeagueDetail>(
      "/api/leagues",
      { method: "POST", body: JSON.stringify(payload) },
      token
    ),

  updateLeagueRules: (
    token: string,
    leagueId: string,
    payload: { format?: MatchFormat; max_teams?: number; rules?: LeagueRules }
  ) =>
    request<LeagueDetail>(
      `/api/leagues/${leagueId}/rules`,
      { method: "PATCH", body: JSON.stringify(payload) },
      token
    ),

  joinLeague: (token: string, invite_code: string, team_name: string) =>
    request<LeagueDetail>(
      "/api/leagues/join",
      { method: "POST", body: JSON.stringify({ invite_code, team_name }) },
      token
    ),

  getLeague: (token: string, leagueId: string) =>
    request<LeagueDetail>(`/api/leagues/${leagueId}`, {}, token),

  kickTeam: (token: string, leagueId: string, teamId: string) =>
    request<LeagueDetail>(
      `/api/leagues/${leagueId}/kick/${teamId}`,
      { method: "POST" },
      token
    ),

  listAvailableFormats: (token: string) =>
    request<{ available_formats: MatchFormat[] }>("/api/players/formats", {}, token),

  listPlayers: (
    token: string,
    format: MatchFormat = "T20",
    role?: string,
    q?: string,
    sortBy: string = "primary_overall"
  ) => {
    const params = new URLSearchParams({ format, sort_by: sortBy, limit: "600" });
    if (role) params.set("role", role);
    if (q) params.set("q", q);
    return request<PlayerRating[]>(`/api/players?${params.toString()}`, {}, token);
  },

  startDraft: (token: string, leagueId: string) =>
    request<DraftState>(`/api/leagues/${leagueId}/draft/start`, { method: "POST" }, token),

  startSeason: (token: string, leagueId: string, force = false) =>
    request<SeasonData>(
      `/api/leagues/${leagueId}/season/start${force ? "?force=true" : ""}`,
      { method: "POST" },
      token
    ),

  claimUnsoldPlayer: (token: string, leagueId: string, player_id: string) =>
    request<DraftState>(
      `/api/leagues/${leagueId}/draft/claim-unsold`,
      { method: "POST", body: JSON.stringify({ player_id }) },
      token
    ),

  overrideLineupLock: (
    token: string,
    leagueId: string,
    fixtureId: string,
    payload: { extend_minutes?: number; reopen_team_id?: string }
  ) =>
    request<SeasonData>(
      `/api/leagues/${leagueId}/matches/${fixtureId}/lineup-lock-override`,
      { method: "POST", body: JSON.stringify(payload) },
      token
    ),

  getSeason: (token: string, leagueId: string) =>
    request<SeasonData>(`/api/leagues/${leagueId}/season`, {}, token),

  getMySquad: (token: string, leagueId: string) =>
    request<SquadPlayer[]>(`/api/leagues/${leagueId}/squad`, {}, token),

  getMatchLineup: (token: string, leagueId: string, matchId: string) =>
    request<LineupContext>(`/api/leagues/${leagueId}/matches/${matchId}/lineup`, {}, token),

  saveMatchLineup: (
    token: string,
    leagueId: string,
    matchId: string,
    payload: {
      playing_xi: string[];
      captain_id: string;
      vice_captain_id: string;
      bowler_indices: number[];
      bowling_plan: { opening_bowlers: string[]; death_bowlers: string[]; over_assignments: Record<string, number> };
    }
  ) =>
    request<LineupData>(
      `/api/leagues/${leagueId}/matches/${matchId}/lineup`,
      { method: "PUT", body: JSON.stringify(payload) },
      token
    ),

  setLineup: (
    token: string,
    fixtureId: string,
    player_ids: string[],
    bowler_indices: number[]
  ) =>
    request(
      `/api/fixtures/${fixtureId}/lineup`,
      { method: "PUT", body: JSON.stringify({ player_ids, bowler_indices }) },
      token
    ),

  simulateFixture: (token: string, fixtureId: string) =>
    request<{ fixture_id: string; result_summary: string }>(
      `/api/fixtures/${fixtureId}/simulate`,
      { method: "POST" },
      token
    ),

  getMatch: (token: string, fixtureId: string) =>
    request<MatchDetail>(`/api/fixtures/${fixtureId}/match`, {}, token),

  listFreeAgents: (token: string, leagueId: string) =>
    request<
      { player_id: string; name: string; primary_role: string; primary_overall: number }[]
    >(`/api/leagues/${leagueId}/free-agents`, {}, token),

  claimFreeAgent: (
    token: string,
    leagueId: string,
    add_player_id: string,
    drop_player_id: string
  ) =>
    request(
      `/api/leagues/${leagueId}/waivers/claim`,
      { method: "POST", body: JSON.stringify({ add_player_id, drop_player_id }) },
      token
    ),

  listTrades: (token: string, leagueId: string) =>
    request<
      {
        id: string;
        proposer_team_id: string;
        proposer_team_name: string;
        receiver_team_id: string;
        receiver_team_name: string;
        offered_player_ids: string[];
        requested_player_ids: string[];
        status: string;
      }[]
    >(`/api/leagues/${leagueId}/trades`, {}, token),

  listLeagueRosters: (token: string, leagueId: string) =>
    request<
      {
        team_id: string;
        team_name: string;
        players: {
          player_id: string;
          name: string;
          primary_role: string;
          primary_overall: number;
        }[];
      }[]
    >(`/api/leagues/${leagueId}/rosters`, {}, token),

  proposeTrade: (
    token: string,
    leagueId: string,
    receiver_team_id: string,
    offered_player_ids: string[],
    requested_player_ids: string[]
  ) =>
    request(
      `/api/leagues/${leagueId}/trades`,
      {
        method: "POST",
        body: JSON.stringify({ receiver_team_id, offered_player_ids, requested_player_ids }),
      },
      token
    ),

  respondTrade: (token: string, tradeId: string, action: "accept" | "reject" | "cancel") =>
    request(
      `/api/trades/${tradeId}/respond`,
      { method: "POST", body: JSON.stringify({ action }) },
      token
    ),
};
