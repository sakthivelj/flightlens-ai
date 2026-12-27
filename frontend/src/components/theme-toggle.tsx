"use client";

import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useDark } from "@/lib/store";

export function ThemeToggle() {
  const dark = useDark();
  const label = dark ? "Use light theme" : "Use dark theme";
  return (
    <Button
      variant="ghost" size="icon" aria-label={label} title={label}
      onClick={() => {
        document.documentElement.classList.toggle("dark", !dark);
        try {
          localStorage.setItem("theme", dark ? "light" : "dark");
        } catch {
          // storage blocked: the theme lasts for this page only
        }
      }}
    >
      {dark ? <Sun /> : <Moon />}
    </Button>
  );
}
