import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { AnchorHTMLAttributes } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// A tiny stand-in for the App Router: next/link pushes onto a fake history and
// usePathname reads from it, so the shell re-renders exactly as it would after
// a client-side navigation (and after back/forward via popstate).
const router = vi.hoisted(() => ({ pathname: "/", listeners: new Set<() => void>() }));

function setPath(path: string) {
  router.pathname = path;
  router.listeners.forEach((fn) => fn());
}

vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    usePathname: () =>
      useSyncExternalStore(
        (fn) => {
          router.listeners.add(fn);
          return () => router.listeners.delete(fn);
        },
        () => router.pathname,
      ),
  };
});

vi.mock("next/link", () => ({
  default: ({ href, onClick, children, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a
      href={href}
      {...rest}
      onClick={(e) => {
        onClick?.(e);
        e.preventDefault();
        window.history.pushState(null, "", href);
        setPath(href);
      }}
    >
      {children}
    </a>
  ),
}));

vi.mock("@/components/health-provider", () => ({
  useHealth: () => ({ health: null, error: null, loading: true }),
}));

import { AppShell } from "./app-shell";

const DESTINATIONS = [
  ["Overview", "/"],
  ["Upload Documents", "/upload"],
  ["Document Library", "/documents"],
  ["Search", "/search"],
] as const;

function mainNav() {
  // Desktop sidebar nav (the mobile drawer is not rendered until opened).
  return screen.getAllByRole("navigation", { name: "Main" })[0];
}

function activeLabel() {
  const current = within(mainNav()).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page");
  return current.map((a) => a.textContent);
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
  router.pathname = "/";
});

describe("AppShell sidebar navigation", () => {
  it("links to all four destinations", () => {
    render(<AppShell>content</AppShell>);
    for (const [label, href] of DESTINATIONS) {
      expect(within(mainNav()).getByRole("link", { name: label })).toHaveAttribute("href", href);
    }
  });

  it("navigates between internal pages and moves the active highlight", async () => {
    const user = userEvent.setup();
    render(<AppShell>content</AppShell>);
    expect(activeLabel()).toEqual(["Overview"]);

    for (const [label, href] of [...DESTINATIONS.slice(1), DESTINATIONS[0], DESTINATIONS[3]]) {
      await user.click(within(mainNav()).getByRole("link", { name: label }));
      expect(window.location.pathname).toBe(href);
      expect(activeLabel()).toEqual([label]);
    }
  });

  it("highlights the section for nested paths but never Overview", () => {
    router.pathname = "/documents/42";
    render(<AppShell>content</AppShell>);
    expect(activeLabel()).toEqual(["Document Library"]);
  });

  it("follows browser back and forward", async () => {
    const user = userEvent.setup();
    render(<AppShell>content</AppShell>);
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    try {
      await user.click(within(mainNav()).getByRole("link", { name: "Upload Documents" }));
      await user.click(within(mainNav()).getByRole("link", { name: "Search" }));

      const popTo = async (dir: "back" | "forward") => {
        const popped = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
        window.history[dir]();
        await popped;
      };
      await popTo("back");
      expect(window.location.pathname).toBe("/upload");
      expect(activeLabel()).toEqual(["Upload Documents"]);
      await popTo("forward");
      expect(window.location.pathname).toBe("/search");
      expect(activeLabel()).toEqual(["Search"]);
    } finally {
      window.removeEventListener("popstate", onPop);
    }
  });

  it("closes the mobile drawer after choosing a destination", async () => {
    const user = userEvent.setup();
    render(<AppShell>content</AppShell>);
    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    const drawer = screen.getByRole("dialog", { name: "Navigation" });
    await user.click(within(drawer).getByRole("link", { name: "Document Library" }));
    expect(window.location.pathname).toBe("/documents");
    expect(screen.queryByRole("dialog", { name: "Navigation" })).not.toBeInTheDocument();
  });
});
