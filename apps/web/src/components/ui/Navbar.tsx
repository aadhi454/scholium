"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { BookOpenCheck, LogOut } from "lucide-react";
import { clearAuthSession, getStoredUser } from "@/lib/api";
import { useEffect, useState } from "react";
import type { UserProfile } from "@/lib/types";

export function Navbar({
  breadcrumb,
  actions,
}: {
  breadcrumb?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  const router = useRouter();
  const [user, setUser] = useState<UserProfile | null>(null);

  useEffect(() => {
    setUser(getStoredUser());
  }, []);

  const handleLogout = () => {
    clearAuthSession();
    router.push("/");
  };

  return (
    <header className="sticky top-0 z-30 border-b border-gray-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-[1600px] items-center justify-between px-4 sm:px-6">
        <div className="flex items-center gap-3 min-w-0">
          <Link
            href="/courses"
            className="flex items-center gap-2 font-semibold tracking-tight text-ink-primary hover:text-oxford transition-colors"
          >
            <span className="flex h-7 w-7 items-center justify-center rounded-md bg-oxford text-white">
              <BookOpenCheck className="h-4 w-4" />
            </span>
            <span className="text-base">Scholium</span>
          </Link>
          {breadcrumb && (
            <div className="hidden sm:flex items-center gap-2 text-sm text-ink-muted truncate">
              <span>/</span>
              {breadcrumb}
            </div>
          )}
        </div>

        <div className="flex items-center gap-3">
          {actions}
          {user && (
            <div className="flex items-center gap-2.5 border-l border-gray-200 pl-3">
              <div className="hidden md:block text-right">
                <div className="text-xs font-medium text-ink-primary">{user.full_name}</div>
                <div className="text-[11px] uppercase tracking-wider text-ink-muted font-mono">
                  {user.default_role}
                </div>
              </div>
              <button
                onClick={handleLogout}
                title="Sign out"
                className="inline-flex items-center gap-1.5 rounded-md border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:bg-stone hover:text-ink-primary transition-colors"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Sign out</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
