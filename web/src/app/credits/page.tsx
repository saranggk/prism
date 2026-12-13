import type { Metadata } from "next";
import Link from "next/link";

import { CREDITS } from "@/content/credits";

export const metadata: Metadata = {
  title: "Credits — Prism",
  description: "Sources and licenses of the videos in Prism's demo library.",
};

export default function CreditsPage() {
  return (
    <main className="workspace">
      <header className="masthead">
        <Link className="brand" href="/" aria-label="Prism home">
          <span className="brand-mark" aria-hidden="true">◭</span>
          prism<span className="brand-dot">.</span>
        </Link>
        <Link className="credits-back" href="/">← Back to Prism</Link>
      </header>

      <section className="intro credits-intro" aria-labelledby="credits-title">
        <p className="eyebrow">DEMO LIBRARY</p>
        <h1 id="credits-title">Credits</h1>
        <p className="intro-copy">
          The demo searches these openly licensed videos. Each was adapted only as listed and stays
          under its original license.
        </p>
      </section>

      <section className="credits-list" aria-label="Video sources">
        {CREDITS.map((credit) => (
          <article className="credit" key={credit.libraryName}>
            <h2>{credit.title}</h2>
            <p className="credit-library">In the library as <code>{credit.libraryName}</code></p>
            <dl>
              <dt>By</dt><dd>{credit.attribution}</dd>
              <dt>License</dt><dd><a href={credit.licenseUrl}>{credit.license}</a></dd>
              <dt>Changes</dt><dd>{credit.changes}</dd>
            </dl>
            <a className="credit-source" href={credit.sourceUrl}>Source</a>
          </article>
        ))}
      </section>

      <p className="credits-note">These licenses cover the videos only, not Prism&apos;s source code.</p>
      <footer className="page-footer"><span>PRISM / CREDITS</span><span>Openly licensed sample media</span></footer>
    </main>
  );
}
