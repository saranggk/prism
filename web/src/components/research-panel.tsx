"use client";
/* eslint-disable @next/next/no-img-element -- Source frames are pre-generated JPEGs with unknown dimensions. */

import { useEffect, useState } from "react";

import {
  cancelResearch, getResearch, mediaUrl, saveResearchDraft, startResearch,
  type DraftItem, type ResearchRun, type Video,
} from "@/lib/api";
import { editTime, parseTime } from "@/components/collection-workspace";
import { EvidenceInspector } from "@/components/evidence-inspector";
import { formatTime, VideoPlayer } from "@/components/video-player";

const STORAGE_KEY = "prism:research-run";
const ACTIVE = new Set(["queued", "running"]);

type EditableItem = { key: string; source: DraftItem; start: string; end: string; note: string };

function editable(run: ResearchRun): EditableItem[] {
  return run.items.map((item, index) => ({
    key: `${run.id}:${index}`, source: item,
    start: editTime(item.start_seconds), end: editTime(item.end_seconds), note: item.reason,
  }));
}

function usageText(run: ResearchRun): string {
  const usage = run.usage;
  const parts = [
    `${usage.model_turns ?? 0} model turns`, `${usage.searches ?? 0} searches`, `${usage.inspections ?? 0} inspections`,
  ];
  if (usage.duration_seconds != null) parts.push(`${Math.round(usage.duration_seconds)} s`);
  if (usage.estimated_cost_usd != null && (usage.model_turns ?? 0) > 0) parts.push(`about $${usage.estimated_cost_usd.toFixed(3)}`);
  return parts.join(" · ");
}

export function ResearchPanel({ videos, onSaved }: { videos: Video[]; onSaved: () => void }) {
  const [question, setQuestion] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [items, setItems] = useState<EditableItem[]>([]);
  const [title, setTitle] = useState("");
  const [playing, setPlaying] = useState<string | null>(null);
  const [inspecting, setInspecting] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const status = run?.status;

  function show(next: ResearchRun) {
    setRun(next);
    if (next.status === "completed") {
      setItems(editable(next));
      setTitle(next.question.slice(0, 100));
    }
  }

  useEffect(() => {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (!saved) return;
    void getResearch(saved).then(show).catch(() => window.localStorage.removeItem(STORAGE_KEY));
  }, []);

  useEffect(() => {
    if (!run || !ACTIVE.has(run.status)) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void getResearch(run.id, controller.signal).then(show).catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Lost track of the run.");
      });
    }, 1500);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [run]);

  function toggle(id: string) {
    setSelectedIds((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  }

  async function start(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text) { setError("Enter a research question."); return; }
    if (!selectedIds.length) { setError("Choose at least one ready video to research."); return; }
    setBusy(true);
    setError("");
    setNotice("");
    setItems([]);
    setPlaying(null);
    setInspecting(null);
    try {
      const created = await startResearch(text, selectedIds);
      window.localStorage.setItem(STORAGE_KEY, created.id);
      show(created);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start research.");
    } finally { setBusy(false); }
  }

  async function cancel() {
    if (!run) return;
    setBusy(true);
    try { show(await cancelResearch(run.id)); } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not cancel the run.");
    } finally { setBusy(false); }
  }

  function update(key: string, change: Partial<EditableItem>) {
    setItems((current) => current.map((item) => item.key === key ? { ...item, ...change } : item));
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!run) return;
    const ranges = [];
    for (const item of items) {
      const first = parseTime(item.start);
      const last = parseTime(item.end);
      if (first === null || last === null || first >= last) {
        setError(`Fix the range for ${item.source.video_title}: enter start and end as minutes:seconds.`);
        return;
      }
      ranges.push({ video_id: item.source.video_id, start_seconds: first, end_seconds: last, note: item.note });
    }
    if (!title.trim()) { setError("Name the collection."); return; }
    setBusy(true);
    setError("");
    try {
      const collection = await saveResearchDraft(run.id, title.trim(), ranges);
      setNotice(`Saved as “${collection.title}” with ${collection.items.length} ${collection.items.length === 1 ? "moment" : "moments"}. It is in Collections below.`);
      setRun({ ...run, collection_id: collection.id });
      onSaved();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save the collection.");
    } finally { setBusy(false); }
  }

  const playingItem = items.find((item) => item.key === playing);
  const inspectedItem = items.find((item) => item.key === inspecting);

  return <section className="research" aria-labelledby="research-title">
    <div className="search-heading">
      <p className="eyebrow">RESEARCH ASSISTANT</p>
      <h2 id="research-title">Ask across your videos</h2>
      <p>Prism searches the videos you choose, checks the original transcript and frames, and drafts up to five sourced moments for you to review. It sends your question, nearby transcript text, and a few sampled frames to Anthropic’s Claude.</p>
    </div>
    <form className="search-form" onSubmit={(event) => { void start(event); }}>
      <label htmlFor="research-question" className="sr-only">Research question</label>
      <input id="research-question" value={question} maxLength={500} placeholder="Where do they explain how CSS selectors target elements?"
        onChange={(event) => setQuestion(event.target.value)} />
      <button type="submit" disabled={busy || (status !== undefined && ACTIVE.has(status))}>Start research <span aria-hidden="true">↗</span></button>
    </form>
    <fieldset className="video-filters">
      <legend>Videos to research <span>{selectedIds.length ? `${selectedIds.length} selected` : "Choose at least one"}</span></legend>
      {videos.length === 0 ? <p>No ready videos yet.</p> : <div className="filter-options">
        {videos.map((video) => <label key={video.id} className={selectedIds.includes(video.id) ? "is-selected" : ""}>
          <input type="checkbox" checked={selectedIds.includes(video.id)} onChange={() => toggle(video.id)} />{video.title}
        </label>)}
      </div>}
    </fieldset>

    {run && <div className="research-run" aria-live="polite">
      <div className="research-run-heading">
        <div><p className="eyebrow">{ACTIVE.has(run.status) ? "RESEARCH IN PROGRESS" : "LATEST RUN"}</p><h3>{run.question}</h3></div>
        {ACTIVE.has(run.status) && <button type="button" disabled={busy} onClick={() => { void cancel(); }}>Cancel run</button>}
      </div>
      {run.status === "queued" && <p className="research-status">Waiting for the worker to start…</p>}
      {run.status === "running" && <p className="research-status">Searching and checking sources… (at most 4 searches and 8 inspections)</p>}
      {run.steps.length > 0 && <ol className="research-steps">{run.steps.map((step, index) =>
        <li key={index}><strong>{step.label}</strong>{step.detail && <span> · {step.detail}</span>}</li>)}</ol>}
      {run.status === "failed" && <p className="inline-error" role="alert">{run.error ?? "The run failed."} No collection was changed.</p>}
      {run.status === "cancelled" && <p className="research-status">Run cancelled. No collection was changed.</p>}
      {run.status === "insufficient_evidence" && <div className="research-empty">
        <h4>Not enough evidence</h4>
        <p>{run.summary}</p>
        <p>Prism did not find a moment it could support with the original transcript or frames, so it proposed none. Try rephrasing or choosing other videos.</p>
      </div>}
      {run.status === "completed" && <form className="research-draft" onSubmit={(event) => { void save(event); }}>
        {run.summary && <p className="research-summary">{run.summary}</p>}
        <p className="research-hint">This draft is not saved. Check each source, adjust ranges and notes, remove what you don’t need, then save it as a collection.</p>
        {items.length === 0 ? <p className="collection-placeholder">You removed every moment. Start a new run to get another draft.</p> :
          <ol className="collection-items">{items.map((item) => <li key={item.key} className="collection-item">
            <div className="collection-item-heading">
              <div><strong>{item.source.video_title}</strong><span>Proposed {formatTime(item.source.start_seconds)}–{formatTime(item.source.end_seconds)} · {item.source.evidence.map((kind) => kind === "frame" ? "Frame evidence" : "Transcript evidence").join(" · ")}</span></div>
              <div className="collection-actions">
                <button type="button" onClick={() => setPlaying(item.key)}>Play source</button>
                <button type="button" onClick={() => setInspecting(item.key)}>Inspect evidence</button>
                <button type="button" onClick={() => setItems((current) => current.filter((other) => other.key !== item.key))}>Remove</button>
              </div>
            </div>
            <ul className="research-sources">{item.source.sources.map((source) => <li key={`${source.kind}:${source.ordinal}`}>
              {source.kind === "frame" && source.frame_url ? <figure><img src={mediaUrl(source.frame_url)} alt={`Cited frame at ${formatTime(source.start_seconds)}`} /><figcaption>Frame · {formatTime(source.start_seconds)}</figcaption></figure> :
                <p><span>Transcript · {formatTime(source.start_seconds)}–{formatTime(source.end_seconds)}</span>“{source.text}”</p>}
            </li>)}</ul>
            <div className="collection-item-form">
              <label>Start (m:ss)<input value={item.start} onChange={(event) => update(item.key, { start: event.target.value })} /></label>
              <label>End (m:ss)<input value={item.end} onChange={(event) => update(item.key, { end: event.target.value })} /></label>
              <label className="collection-note">Note<input value={item.note} maxLength={500} onChange={(event) => update(item.key, { note: event.target.value })} /></label>
            </div>
          </li>)}</ol>}
        {items.length > 0 && <div className="collection-create">
          <label htmlFor="research-collection-title">Collection name</label>
          <input id="research-collection-title" value={title} maxLength={100} onChange={(event) => setTitle(event.target.value)} />
          <button type="submit" disabled={busy || run.collection_id !== null}>{run.collection_id ? "Saved" : "Save as collection"}</button>
        </div>}
      </form>}
      {!ACTIVE.has(run.status) && <p className="research-usage">{usageText(run)} · {run.model}</p>}
      {playingItem && <VideoPlayer key={`${playingItem.key}:${playingItem.source.start_seconds}`} result={playingItem.source} />}
      {inspectedItem && <EvidenceInspector key={inspectedItem.key} target={inspectedItem.source} onClose={() => setInspecting(null)} />}
    </div>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {notice && <p className="inline-success" role="status">{notice}</p>}
  </section>;
}
