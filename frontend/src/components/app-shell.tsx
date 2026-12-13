"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { FileStack, LayoutDashboard, Library, Menu, Search, Upload, X } from "lucide-react";

import { useHealth } from "@/components/health-provider";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/upload", label: "Upload Documents", icon: Upload },
  { href: "/documents", label: "Document Library", icon: Library },
  { href: "/search", label: "Search", icon: Search },
] as const;

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function Brand() {
  return (
    <Link href="/" className="flex items-center gap-2.5 px-2">
      <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
        <FileStack className="size-4.5" aria-hidden />
      </span>
      <span className="flex flex-col leading-tight">
        <span className="text-[15px] font-semibold tracking-tight">DocuMind</span>
        <span className="text-xs text-muted-foreground">Intelligent Document Search</span>
      </span>
    </Link>
  );
}

function BackendStatus() {
  const { health, error, loading } = useHealth();
  let tone = "bg-muted-foreground/40";
  let label = "Checking backend…";
  if (!loading) {
    if (error || !health) {
      tone = "bg-destructive";
      label = "Backend unreachable";
    } else if (health.status === "ok") {
      tone = "bg-success";
      label = "Backend connected";
    } else {
      tone = "bg-warning";
      label = health.status === "degraded" ? "Degraded: keyword search only" : "Backend unavailable";
    }
  }
  return (
    <div className="rounded-lg border bg-background px-3 py-2.5 text-xs" role="status" aria-live="polite">
      <div className="flex items-center gap-2 font-medium">
        <span className={cn("size-2 rounded-full", tone)} aria-hidden />
        {label}
      </div>
      {health?.embedder?.model && !error ? (
        <p className="mt-1 truncate text-muted-foreground" title={health.embedder.model}>
          Model: {health.embedder.model}
        </p>
      ) : null}
    </div>
  );
}

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <nav className="flex flex-col gap-0.5" aria-label="Main">
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            onClick={onNavigate}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
              active
                ? "bg-sidebar-accent text-sidebar-accent-foreground"
                : "text-muted-foreground hover:bg-sidebar-accent/60 hover:text-foreground",
            )}
          >
            <Icon className="size-4" aria-hidden />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-h-screen">
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col gap-6 border-r bg-sidebar px-3 py-5 lg:flex">
        <Brand />
        <NavLinks />
        <div className="mt-auto">
          <BackendStatus />
        </div>
      </aside>

      {/* Mobile top bar + drawer */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b bg-background/95 px-4 backdrop-blur lg:hidden">
          <Brand />
          <Button variant="ghost" size="icon" aria-label="Open navigation" onClick={() => setOpen(true)}>
            <Menu />
          </Button>
        </header>
        {open ? (
          <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
            <button className="absolute inset-0 bg-black/30" aria-label="Close navigation" onClick={() => setOpen(false)} />
            <div className="absolute inset-y-0 left-0 flex w-72 flex-col gap-6 border-r bg-sidebar px-3 py-5 shadow-xl">
              <div className="flex items-center justify-between">
                <Brand />
                <Button variant="ghost" size="icon" aria-label="Close navigation" onClick={() => setOpen(false)}>
                  <X />
                </Button>
              </div>
              <NavLinks onNavigate={() => setOpen(false)} />
              <div className="mt-auto">
                <BackendStatus />
              </div>
            </div>
          </div>
        ) : null}

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-10 lg:py-10">{children}</main>
      </div>
    </div>
  );
}
