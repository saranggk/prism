"use client";

import { useEffect, useState } from "react";

import { getDemoSettings, type DemoSettings } from "@/lib/api";

let shared: Promise<DemoSettings> | null = null;

/** One request per page load, shared by every component; null until it answers. */
export function useDemoSettings(): DemoSettings | null {
  const [settings, setSettings] = useState<DemoSettings | null>(null);
  useEffect(() => {
    let active = true;
    shared ??= getDemoSettings();
    void shared.then((value) => { if (active) setSettings(value); });
    return () => { active = false; };
  }, []);
  return settings;
}
