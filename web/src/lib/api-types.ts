// Generated from FastAPI OpenAPI. Run: python -m prism.generate_api_types

export type Video = {
  id: string;
  title: string;
  duration_seconds: number;
  status: "queued" | "processing" | "ready" | "failed";
  current_step: string | null;
  error: string | null;
  transcript_state?: "present" | "none" | null;
  visual_state?: "pending" | "indexing" | "ready" | "failed";
  visual_error?: string | null;
  created_at: string;
  updated_at: string;
};

export type SearchResult = {
  video_id: string;
  video_title: string;
  start_seconds: number;
  end_seconds: number;
  excerpt: string | null;
  evidence: Array<"transcript" | "frame">;
  preview_time_seconds: number | null;
  preview_url: string | null;
  playback_url: string;
};

export type VideoResult = {
  video_id: string;
  video_title: string;
  playback_url: string;
  evidence?: string;
};

export type SearchResponse = {
  state: "results" | "no_searchable_videos" | "no_matches";
  results: Array<SearchResult>;
  video_results?: Array<VideoResult>;
  provisional?: boolean;
};

export type VisualQueryResult = {
  video_id: string;
  video_title: string;
  frame_time_seconds: number;
  frame_url: string;
  playback_url: string;
  query_time_seconds: number;
};

export type VisualQueryResponse = {
  state: "results" | "no_searchable_videos" | "no_matches";
  results: Array<VisualQueryResult>;
  skipped_videos: Array<string>;
};

export type CollectionItem = {
  id: string;
  video_id: string;
  video_title: string;
  start_seconds: number;
  end_seconds: number;
  note: string;
  position: number;
  playback_url: string;
};

export type Collection = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  items: Array<CollectionItem>;
};

export type EvidenceSegment = {
  ordinal: number;
  start_seconds: number;
  end_seconds: number;
  text: string;
  source: "captions" | "whisper";
};

export type EvidenceFrame = {
  ordinal: number;
  time_seconds: number;
  url: string;
  media_available: boolean;
};

export type EvidenceWindow = {
  video_id: string;
  video_title: string;
  duration_seconds: number;
  selected_time_seconds: number;
  window_start_seconds: number;
  window_end_seconds: number;
  transcript_state: "present" | "none" | null;
  visual_state: "pending" | "indexing" | "ready" | "failed" | null;
  media_available: boolean;
  playback_url: string;
  segments: Array<EvidenceSegment>;
  frames: Array<EvidenceFrame>;
};

export type RunStep = {
  kind: "search" | "inspect" | "check";
  label: string;
  detail: string;
};

export type DraftSource = {
  kind: "segment" | "frame";
  ordinal: number;
  start_seconds: number;
  end_seconds: number;
  text: string | null;
  frame_url: string | null;
};

export type DraftItem = {
  video_id: string;
  video_title: string;
  start_seconds: number;
  end_seconds: number;
  reason: string;
  evidence: Array<"frame" | "transcript">;
  sources: Array<DraftSource>;
  playback_url: string;
};

export type RunUsage = {
  model_turns?: number;
  searches?: number;
  inspections?: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_input_tokens?: number;
  cache_creation_input_tokens?: number;
  estimated_cost_usd?: number | null;
  rejected_items?: number;
  models?: Array<string>;
  duration_seconds?: number | null;
};

export type ResearchRun = {
  id: string;
  question: string;
  video_ids: Array<string>;
  status: "queued" | "running" | "completed" | "insufficient_evidence" | "failed" | "cancelled";
  model: string;
  steps: Array<RunStep>;
  summary: string | null;
  items: Array<DraftItem>;
  usage: RunUsage;
  error: string | null;
  collection_id: string | null;
  created_at: string;
  updated_at: string;
};

export type DemoSettings = {
  demo_mode: boolean;
  daily_research_runs: number | null;
  ready_videos: number;
};
