import type { Metadata } from "next";
import Link from "next/link";
import { Drone, History, Upload } from "lucide-react";
import { ThemeToggle } from "@/components/theme-toggle";
import "./globals.css";

export const metadata: Metadata = {
  title: "FlightLens AI",
  description: "Upload an ArduPilot or PX4 flight log and see what was recorded, what looks wrong, and the evidence for it.",
};

const navLink = "inline-flex h-9 items-center gap-2 rounded-sm px-2 hover:bg-raised sm:px-3";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script src="/theme.js" />
      </head>
      <body className="flex min-h-dvh flex-col">
        <a href="#main" className="sr-only z-50 bg-card p-3 focus:not-sr-only focus:absolute">Skip to content</a>
        <header className="border-b bg-card">
          <nav aria-label="Main" className="flex h-13 items-center gap-1 px-3 sm:px-5">
            <Link href="/" className="mr-auto text-base font-bold">FlightLens AI</Link>
            <Link href="/upload" className={navLink}><Upload className="hidden size-4 sm:block" aria-hidden />Upload</Link>
            <Link href="/flights" className={navLink}><History className="hidden size-4 sm:block" aria-hidden />Flights</Link>
            <Link href="/drones" className={navLink}><Drone className="hidden size-4 sm:block" aria-hidden />Drones</Link>
            <ThemeToggle />
          </nav>
        </header>
        <main id="main" className="flex flex-1 flex-col">{children}</main>
      </body>
    </html>
  );
}
