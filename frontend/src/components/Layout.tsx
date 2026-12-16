import { ReactNode } from "react";
import { User } from "../api/client";

interface LayoutProps {
  user: User | null;
  onLogout: () => void;
  onGoHome: () => void;
  children: ReactNode;
}

export function Layout({ user, onLogout, onGoHome, children }: LayoutProps) {
  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/70 backdrop-blur">
        <div className="max-w-5xl mx-auto px-4 h-14 flex items-center justify-between">
          <button
            onClick={onGoHome}
            className="text-lg font-bold tracking-tight text-emerald-400 hover:text-emerald-300"
          >
            DraftXI
          </button>
          {user && (
            <div className="flex items-center gap-4 text-sm">
              <span className="text-slate-300">
                Signed in as <strong className="text-white">{user.username}</strong>
              </span>
              <button
                onClick={onLogout}
                className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 transition"
              >
                Log out
              </button>
            </div>
          )}
        </div>
      </header>

      <main className="flex-1 max-w-5xl w-full mx-auto px-4 py-8">{children}</main>

      <footer className="border-t border-slate-800/80 py-4 text-center text-xs text-slate-500">
        DraftXI is an independent cricket simulation game and is not affiliated with, endorsed by,
        or connected to the ICC, BCCI, IPL, or any cricket board or franchise. Match data derived
        from Cricsheet (ODC-By).
      </footer>
    </div>
  );
}
