"use client";

import Link from "next/link";

import { useDemoSettings } from "@/lib/use-demo-settings";

export const REPOSITORY_URL = "https://github.com/saranggk/prism";

export function DemoBanner() {
  const settings = useDemoSettings();
  if (!settings?.demo_mode) return null;
  const videos = settings.ready_videos === 1 ? "1 sample video" : `${settings.ready_videos} sample videos`;
  return (
    <section className="demo-banner" aria-label="Demo notice">
      <p>
        Demo: {videos}. Uploads are off, and anything you save resets nightly.
        {settings.daily_research_runs !== null && <> The research agent is limited to {settings.daily_research_runs} runs a day.</>}
      </p>
      <nav aria-label="Demo links">
        <Link href="/credits">Credits</Link>
        <span aria-hidden="true">·</span>
        <a href={REPOSITORY_URL}>GitHub</a>
      </nav>
    </section>
  );
}

export function EnvironmentBadge() {
  const settings = useDemoSettings();
  if (settings === null) return <span className="environment" aria-hidden="true" />;
  return (
    <span className="environment">
      <span aria-hidden="true" /> {settings.demo_mode ? "Hosted demo" : "Local workspace"}
    </span>
  );
}
