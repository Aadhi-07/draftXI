import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  DraftChatItem,
  DraftState,
  getLeagueWsUrl,
  LeagueDetail,
} from "../api/client";
import { SocketStatus, SoldBanner } from "./useDraftSocket";

export interface LeagueStoreState {
  league: LeagueDetail | null;
  draftState: DraftState | null;
  onlineUserIds: string[];
  readyUserIds: string[];
  socketStatus: SocketStatus;
  isFallbackPolling: boolean;
  serverOffsetMs: number;
  auctionCall: string | null;
  soldBanner: SoldBanner | null;
  activityFeed: string[];
  seasonNotice: string | null;
  seasonEventTick: number;
  error: string | null;
  send: (payload: Record<string, unknown>) => void;
  clearError: () => void;
  setLeagueLocal: (league: LeagueDetail) => void;
}

export function useLeagueSocket(
  leagueId: string | null,
  token: string | null,
  onAuctionStarted?: () => void
): LeagueStoreState {
  const [league, setLeague] = useState<LeagueDetail | null>(null);
  const [draftState, setDraftState] = useState<DraftState | null>(null);
  const [onlineUserIds, setOnlineUserIds] = useState<string[]>([]);
  const [readyUserIds, setReadyUserIds] = useState<string[]>([]);
  const [socketStatus, setSocketStatus] = useState<SocketStatus>("connecting");
  const [isFallbackPolling, setIsFallbackPolling] = useState(false);
  const [serverOffsetMs, setServerOffsetMs] = useState(0);
  const [auctionCall, setAuctionCall] = useState<string | null>(null);
  const [soldBanner, setSoldBanner] = useState<SoldBanner | null>(null);
  const [activityFeed, setActivityFeed] = useState<string[]>([]);
  const [seasonNotice, setSeasonNotice] = useState<string | null>(null);
  const [seasonEventTick, setSeasonEventTick] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const onAuctionStartedRef = useRef(onAuctionStarted);
  onAuctionStartedRef.current = onAuctionStarted;

  useEffect(() => {
    if (!leagueId || !token) {
      setLeague(null);
      setDraftState(null);
      setOnlineUserIds([]);
      setReadyUserIds([]);
      return;
    }

    let cancelled = false;
    let attempt = 0;
    let reconnectTimer: number | undefined;
    let pollTimer: number | undefined;

    function pushActivity(text: string) {
      setActivityFeed((prev) => [text, ...prev].slice(0, 30));
    }

    function stopPolling() {
      if (pollTimer !== undefined) {
        window.clearInterval(pollTimer);
        pollTimer = undefined;
      }
      setIsFallbackPolling(false);
    }

    function startFallbackPolling() {
      if (pollTimer !== undefined || !leagueId || !token) return;
      setIsFallbackPolling(true);
      const pollOnce = async () => {
        if (cancelled) return;
        try {
          const lg = await api.getLeague(token, leagueId);
          if (cancelled) return;
          setLeague(lg);
          if (lg.status === "DRAFTING") {
            onAuctionStartedRef.current?.();
          }
        } catch {
          // ignore transient poll errors
        }
      };
      void pollOnce();
      pollTimer = window.setInterval(() => void pollOnce(), 3000);
    }

    function connect() {
      if (cancelled || !leagueId || !token) return;
      if (
        wsRef.current &&
        (wsRef.current.readyState === WebSocket.OPEN ||
          wsRef.current.readyState === WebSocket.CONNECTING)
      ) {
        return;
      }
      const ws = new WebSocket(getLeagueWsUrl(leagueId, token));
      wsRef.current = ws;

      ws.onopen = () => {
        if (cancelled) return;
        attempt = 0;
        setSocketStatus("connected");
        setError(null);
        stopPolling();
      };

      ws.onmessage = (evt) => {
        if (cancelled) return;
        const msg = JSON.parse(evt.data);
        if (msg.server_time) {
          setServerOffsetMs(Date.parse(msg.server_time) - Date.now());
        }

        if (msg.type === "league_snapshot") {
          setLeague(msg.league as LeagueDetail);
          setOnlineUserIds(msg.online_user_ids ?? []);
          setReadyUserIds(msg.ready_user_ids ?? []);
          if (msg.draft) {
            setDraftState(msg.draft as DraftState);
          }
          if (msg.league?.status === "DRAFTING") {
            onAuctionStartedRef.current?.();
          }
        } else if (
          msg.type === "MEMBER_JOINED" ||
          msg.type === "MEMBER_LEFT" ||
          msg.type === "SETTINGS_CHANGED"
        ) {
          if (msg.league) setLeague(msg.league as LeagueDetail);
        } else if (msg.type === "PRESENCE_ONLINE" || msg.type === "PRESENCE_OFFLINE") {
          if (Array.isArray(msg.online_user_ids)) {
            setOnlineUserIds(msg.online_user_ids);
          }
        } else if (msg.type === "READY_CHANGED") {
          if (Array.isArray(msg.ready_user_ids)) {
            setReadyUserIds(msg.ready_user_ids);
          }
        } else if (msg.type === "AUCTION_STARTING") {
          pushActivity("Auction starting...");
        } else if (msg.type === "AUCTION_STARTED") {
          if (msg.draft) {
            setDraftState(msg.draft as DraftState);
          }
          setLeague((prev) => (prev ? { ...prev, status: "DRAFTING" } : prev));
          onAuctionStartedRef.current?.();
        } else if (msg.type === "draft_state") {
          const nextState = msg as DraftState;
          setDraftState(nextState);
          setAuctionCall(null);
          if (nextState.auction?.nominated_player) {
            setSoldBanner(null);
          }
        } else if (msg.type === "chat_message") {
          setDraftState((prev) =>
            prev ? { ...prev, chat: [...prev.chat, msg.message as DraftChatItem] } : prev
          );
        } else if (msg.type === "bid_placed") {
          setAuctionCall(null);
          pushActivity(`${msg.team_name} bid ${msg.amount}`);
        } else if (msg.type === "user_passed") {
          pushActivity(`${msg.team_name || msg.username} passed`);
        } else if (msg.type === "auction_call") {
          setAuctionCall(msg.call === "going_once" ? "GOING ONCE!" : "GOING TWICE!");
        } else if (msg.type === "lot_sold") {
          setAuctionCall(null);
          setSoldBanner({
            player_name: msg.player_name,
            team_name: msg.team_name,
            price: msg.price,
          });
          pushActivity(`SOLD: ${msg.player_name} to ${msg.team_name} for ${msg.price}`);
        } else if (msg.type === "lot_unsold") {
          setAuctionCall(null);
          setSoldBanner(null);
          pushActivity(`UNSOLD: ${msg.player_name}`);
        } else if (msg.type === "set_break") {
          setAuctionCall(null);
          pushActivity(
            `Set Break: ${msg.set_label ?? msg.set_role} (${msg.player_count ?? 0} players)`
          );
        } else if (msg.type === "unsold_claimed") {
          pushActivity(`${msg.team_name} claimed ${msg.player_name} at base price (${msg.price})`);
        } else if (msg.type === "lineup_reminder") {
          setSeasonNotice(
            `Lineup reminder: ${msg.minutes_remaining}m left before lock! Save your Playing XI to avoid forfeit.`
          );
          setSeasonEventTick((t) => t + 1);
        } else if (msg.type === "lineup_lock_extended") {
          setSeasonNotice("Commissioner extended the lineup lock deadline.");
          setSeasonEventTick((t) => t + 1);
        } else if (msg.type === "lineups_locked") {
          setSeasonNotice("Lineups locked for upcoming match!");
          setSeasonEventTick((t) => t + 1);
        } else if (msg.type === "fixture_completed") {
          setSeasonNotice(`Match completed: ${msg.result_summary}`);
          setSeasonEventTick((t) => t + 1);
        } else if (msg.type === "error") {
          setError(msg.detail || "Action rejected");
        }
      };

      ws.onclose = () => {
        if (cancelled) return;
        setSocketStatus("reconnecting");
        startFallbackPolling();
        const delay = Math.min(10000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = window.setTimeout(connect, delay);
      };
    }

    const handleReconnectTrigger = () => {
      if (cancelled) return;
      if (document.visibilityState === "hidden") return;
      if (!wsRef.current || wsRef.current.readyState === WebSocket.CLOSED) {
        if (reconnectTimer !== undefined) {
          window.clearTimeout(reconnectTimer);
          reconnectTimer = undefined;
        }
        connect();
      }
    };

    connect();
    document.addEventListener("visibilitychange", handleReconnectTrigger);
    window.addEventListener("online", handleReconnectTrigger);

    return () => {
      cancelled = true;
      if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
      stopPolling();
      document.removeEventListener("visibilitychange", handleReconnectTrigger);
      window.removeEventListener("online", handleReconnectTrigger);
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [leagueId, token]);

  const send = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      setError(null);
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return {
    league,
    draftState,
    onlineUserIds,
    readyUserIds,
    socketStatus,
    isFallbackPolling,
    serverOffsetMs,
    auctionCall,
    soldBanner,
    activityFeed,
    seasonNotice,
    seasonEventTick,
    error,
    send,
    clearError,
    setLeagueLocal: setLeague,
  };
}
