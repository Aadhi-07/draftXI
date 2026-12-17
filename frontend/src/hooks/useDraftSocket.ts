import { useCallback, useEffect, useRef, useState } from "react";
import { DraftChatItem, DraftState, getDraftWsUrl } from "../api/client";

export type SocketStatus = "connecting" | "connected" | "reconnecting";

export interface SoldBanner {
  player_name: string;
  team_name: string;
  price: number;
}

interface UseDraftSocketResult {
  draftState: DraftState | null;
  socketStatus: SocketStatus;
  serverOffsetMs: number;
  auctionCall: string | null;
  soldBanner: SoldBanner | null;
  activityFeed: string[];
  error: string | null;
  send: (payload: Record<string, unknown>) => void;
  clearError: () => void;
}

export function useDraftSocket(leagueId: string, token: string): UseDraftSocketResult {
  const [draftState, setDraftState] = useState<DraftState | null>(null);
  const [socketStatus, setSocketStatus] = useState<SocketStatus>("connecting");
  const [serverOffsetMs, setServerOffsetMs] = useState(0);
  const [auctionCall, setAuctionCall] = useState<string | null>(null);
  const [soldBanner, setSoldBanner] = useState<SoldBanner | null>(null);
  const [activityFeed, setActivityFeed] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let cancelled = false;
    let attempt = 0;
    let reconnectTimer: number | undefined;

    function pushActivity(text: string) {
      setActivityFeed((prev) => [text, ...prev].slice(0, 30));
    }

    function connect() {
      const ws = new WebSocket(getDraftWsUrl(leagueId, token));
      wsRef.current = ws;

      ws.onopen = () => {
        if (cancelled) return;
        attempt = 0;
        setSocketStatus("connected");
        setError(null);
      };

      ws.onmessage = (evt) => {
        if (cancelled) return;
        const msg = JSON.parse(evt.data);
        if (msg.server_time) {
          setServerOffsetMs(Date.parse(msg.server_time) - Date.now());
        }

        if (msg.type === "draft_state") {
          const nextState = msg as DraftState;
          setDraftState(nextState);
          setAuctionCall(null);
          if (nextState.auction?.nominated_player) {
            setSoldBanner(null);
          }
        } else if (msg.type === "chat_message") {
          setDraftState((prev) =>
            prev
              ? { ...prev, chat: [...prev.chat, msg.message as DraftChatItem] }
              : prev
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
        } else if (msg.type === "auto_fill_completed") {
          pushActivity(`Auto-filled ${msg.picks?.length ?? 0} remaining squad slots at base price`);
        } else if (msg.type === "error") {
          setError(msg.detail || "Draft action rejected");
        }
      };

      ws.onclose = () => {
        if (cancelled) return;
        setSocketStatus("reconnecting");
        const delay = Math.min(10000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = window.setTimeout(connect, delay);
      };
    }

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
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
    draftState,
    socketStatus,
    serverOffsetMs,
    auctionCall,
    soldBanner,
    activityFeed,
    error,
    send,
    clearError,
  };
}
