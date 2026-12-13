import type { Metadata } from "next";
import "./globals.css";

import { AppShell } from "@/components/app-shell";
import { HealthProvider } from "@/components/health-provider";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";

export const metadata: Metadata = {
  title: { default: "DocuMind", template: "%s · DocuMind" },
  description: "DocuMind: local PDF document intelligence with hybrid search.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">
        <TooltipProvider>
          <HealthProvider>
            <AppShell>{children}</AppShell>
          </HealthProvider>
        </TooltipProvider>
        <Toaster position="bottom-right" />
      </body>
    </html>
  );
}
