import type { Metadata } from "next";
import Link from "next/link";
import { Drone, History, Upload } from "lucide-react";
import { StorageWarning } from "@/components/storage-warning";
import { ThemeToggle } from "@/components/theme-toggle";
import "./globals.css";

export const metadata: Metadata = {
  title: "FlightLens AI",
  description: "Upload an ArduPilot or PX4 flight log and see what was recorded, what looks wrong, and the evidence for it.",
};

const navLink = "inline-flex h-9 items-center gap-2 rounded-sm px-1.5 hover:bg-raised sm:px-3";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script src="/theme.js" />
      </head>
      <body className="flex min-h-dvh flex-col">
        <a href="#main" className="sr-only z-50 bg-card p-3 focus:not-sr-only focus:absolute">Skip to content</a>
        <header className="panel border-b">
          <nav aria-label="Main" className="flex h-13 items-center gap-1 px-3 sm:px-5">
            <Link href="/" className="mr-auto flex items-center gap-2 text-sm font-bold whitespace-nowrap sm:text-base">
              <svg viewBox="0 0 24 24" className="hidden size-6 text-primary sm:block" aria-hidden><path d="M2 19 8 11l4 3 6-9 4 14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" /></svg>
              FlightLens AI
            </Link>
            <Link href="/upload" className={navLink}><Upload className="hidden size-4 sm:block" aria-hidden />Upload</Link>
            <Link href="/flights" className={navLink}><History className="hidden size-4 sm:block" aria-hidden />Flights</Link>
            <Link href="/drones" className={navLink}><Drone className="hidden size-4 sm:block" aria-hidden />Drones</Link>
            <ThemeToggle />
          </nav>
        </header>
        <main id="main" className="flex flex-1 flex-col"><StorageWarning />{children}</main>
      </body>
    </html>
  );
}
