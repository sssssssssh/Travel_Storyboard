// API response types (mirror backend/app/schemas.py).

export interface ProjectStats {
  asset_count: number
  asset_succeeded: number
  asset_failed: number
  segment_count: number
  total_duration_sec: number
  total_size_bytes: number
}

export interface ProjectDetail {
  id: string
  name: string
  source_roots: string[]
  output_dir: string
  settings: Record<string, unknown>
  created_at: string
  updated_at: string
  stats: ProjectStats
  /** Where derived artifacts actually land (output_dir/<id> or data/projects/<id>). */
  cache_dir: string
}

export interface AssetListItem {
  id: string
  display_name: string
  source_path: string
  file_size_bytes: number
  duration_sec: number
  width: number
  height: number
  scan_status: string
  error_code: string
  segment_count: number
}

export interface AssetListOut {
  items: AssetListItem[]
  total: number
  offset: number
  limit: number
}

export interface SegmentListItem {
  status?: string
  note?: string
  id: string
  asset_id: string
  start_sec: number
  end_sec: number
  detected_start_sec: number
  detected_end_sec: number
  is_trimmed: boolean
  duration_sec: number
  boundary_reason: string
  user_rating: string
  story_role: string
  quality_metrics: Record<string, unknown>
  content_tags: Record<string, unknown>
  thumbnail: string | null
  asset_display_name: string
}

export interface SegmentListOut {
  items: SegmentListItem[]
  total: number
  offset: number
  limit: number
}

export interface JobFailureItem {
  kind: string
  ref: string
  message: string
}

/** How much of the library the vision model actually saw (audit P1-06). */
export interface DirectAnalysisCoverage {
  library_assets?: number
  candidate_segments?: number
  candidate_assets?: number
  segments_considered?: number
  segments_covered_by_images?: number
  assets_covered_by_images?: number
  images_sent?: number
  segments_not_covered?: number
  complete?: boolean
}

export interface DirectAnalysisStory {
  title: string
  logline: string
  segment_ids: string[]
  unknown_segment_ids: string[]
}

export interface DirectAnalysisResult {
  configured: boolean
  report?: string
  stories?: DirectAnalysisStory[]
  review_requests?: {
    asset_id: string
    segment_id: string
    start_sec: number
    end_sec: number
    priority: string
    reason: string
  }[]
  coverage?: DirectAnalysisCoverage
  problems?: string[]
  retried?: boolean
  created?: number
  message?: string
}

/** Live state of a job's fallback successor (TSB-354).
 *
 *  `analysed` is true ONLY once the successor actually succeeded. It is
 *  deliberately separate from `state`: a successor that is merely queued must
 *  never be rendered as "已分析", which is the misreading this field exists to
 *  prevent. The backend resolves it on every read. */
export interface JobFallbackOut {
  state: string
  job_id: string
  job_type: string
  status: string
  analysed: boolean
  result_count?: number
  error_code?: string
}

export interface JobOut {
  id: string
  project_id: string
  job_type: string
  status: string
  stats: { total?: number; done?: number; failed?: number; skipped?: number;
    phase?: string; current_file?: string; signature_mode?: string; bytes_read?: number;
    total_bytes?: number; processed_files?: number; total_files?: number; strict_extra_bytes?: number;
    forced_reprobe?: number; skipped_unchanged?: number; hash_passes?: number; hash_restarts?: number; needs_review?: number; source_changed?: number; files_generated?: number; bytes?: number;
    skipped_budget?: number; requested_duration_sec?: number; output_duration_sec?: number;
    analyzed?: number; images_sent?: number; calls?: number;
    /** TSB-329: the mode the caller asked for and the one that actually ran.
     *  Both are rendered, because showing only one would let a fallback
     *  multi-frame reading look like a native-video result. */
    mode_requested?: string; mode_effective?: string; fallback_reason?: string;
    capability_state?: string; events?: number; clip_bytes?: number;
    /** TSB-354: identity of the job the fallback was handed to. Recorded at
     *  queue time and never updated -- read `job.fallback` for live status. */
    fallback_scheduled?: boolean; fallback_job_id?: string;
    fallback_job_type?: string; fallback_state?: string;
    fallback_schedule_error?: string;
    clip_seconds?: number; cached?: number;
    usage?: Record<string, number>;
    coverage?: CoverageOut;
    cleanup?: { ok: boolean; remediated?: boolean; had_failure?: boolean; error_code?: string; retryable?: boolean; removed_files?: number;
      removed_bytes?: number; residual_count?: number; residual_bytes?: number | null; residual_paths?: string[] } }
  failures?: { count?: number; items?: JobFailureItem[] }
  resume_token: Record<string, unknown>
  error: string
  /** Present on job reads; null/undefined when this job has no fallback. */
  fallback?: JobFallbackOut | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface HealthOut {
  status: string
  version: string
  ffmpeg: string | null
  ffprobe: string | null
  ffmpeg_available: boolean
}

export interface SystemConfigOut {
  bind_host: string
  bind_port: number
  data_dir_name: string
  max_concurrency: number
  thumb_width: number
  proxy_width: number
  model_name: string
  model_configured: boolean
}

export interface ReviewPackageOut {
  id: string
  project_id: string
  version: string
  package_dir: string
  status: string
  file_count: number
  total_size_bytes: number
  created_at: string
}

export interface ReviewSegmentContext {
  id: string
  asset_id: string
  display_name: string
  start_sec: number
  end_sec: number
  detected_start_sec: number
  detected_end_sec: number
  user_rating: string
  story_role: string
  note: string
  status: string
  change_reason: string
  thumbnail: string | null
}

export interface ReviewRequestOut {
  id: string
  project_id: string
  asset_id: string
  segment_id: string
  start_sec: number
  end_sec: number
  priority: string
  reason: string
  source: string
  status: string
  proxy_ref: string
  created_at: string
  supersedes_request_id?: string
  superseded_by_request_id?: string
  disposition_at?: string | null
  validation_error?: { error_code: string; message: string } | null
  segment_context?: ReviewSegmentContext | null
  current_segments?: ReviewSegmentContext[]
  plan_shot_ids?: string[]
}

export interface ImportResult {
  created: number
  errors: { index: number; request_index: number; segment_id: string; error_code: string; message: string }[]
  duplicates?: { index: number; request_id: string; message: string }[]
}

export interface EditPlanShotOut {
  id: string
  project_id: string
  /** TSB-366-R1 (P0-02): the shot's stable identity, preserved across edits. */
  shot_id?: string
  /** The section this shot belongs to, when the version assigns one. */
  section_id?: string | null
  order: number
  asset_id: string
  segment_id: string
  source_in_sec: number
  source_out_sec: number
  target_duration_sec: number
  timeline_start_sec: number
  story_role: string
  transition_hint: string
  music_cue: string
  audio_hint: string
  color_hint: string
  evidence: string
  confidence: number
  review_status: string
  source_name: string
}

export interface EditPlanOut {
  schema_version: string
  project_id: string
  generated_at: string
  total_duration_sec: number
  shots: EditPlanShotOut[]
  /** TSB-366: which storyboard version this document came from. */
  board_id?: string
  version_id?: string
  version_no?: number
}

export interface BuildPlanResult {
  created: number
  errors: { index: number; message: string }[]
  total_duration_sec?: number
  /** TSB-366: the version this save produced. */
  board_id?: string
  version_id?: string
  version_no?: number
  parent_version_id?: string | null
  validation_summary?: ValidationSummary
}

// --- TSB-366 storyboard versions -----------------------------------------

/** One issue the server found in a version's references. Never auto-fixed. */
export interface ValidationIssue {
  shot_id: string
  code: string
  message: string
}

export interface ValidationSummary {
  state: 'ok' | 'needs_review' | 'invalid'
  issues: ValidationIssue[]
}

/** A shot as stored in a version snapshot. */
export interface SnapshotShot {
  shot_id: string
  section_id: string | null
  asset_id: string
  segment_id: string
  source_in_sec: number
  source_out_sec: number
  target_duration_sec: number
  timeline_start_sec: number
  story_role: string
  transition_hint: string
  music_cue: string
  audio_hint: string
  color_hint: string
  evidence: string
  confidence: number
  review_status: string
  reason: string | null
  locked: boolean | null
  source_signature: string | null
}

/** The full read contract of §4.1. */
export interface StoryboardVersionOut {
  board_id: string
  project_id: string
  current_version_id: string | null
  version_id: string
  version_no: number
  parent_version_id: string | null
  schema_version: string
  created_at: string | null
  actor: string
  reason: string
  job_id: string | null
  restore_of_version_id: string | null
  brief: Record<string, unknown>
  sections: Record<string, unknown>[]
  shots: SnapshotShot[]
  constraints: Record<string, unknown>
  validation_summary: ValidationSummary
}

// --- M5 vision (TSB-304/305/306) -----------------------------------------

/** How much of the library a run actually looked at. Never a "total" claim. */
export interface CoverageOut {
  library_segments: number
  eligible: number
  excluded: number
  invalid: number
  considered: number
  planned?: number
  analyzed?: number
  cached_valid?: number
  not_covered: number
  images_sent: number
}

export interface VisionStatusOut {
  configured: boolean
  mode: string
  model_name: string
  prompt_version: string
  schema_version: string
  supports_images: boolean
  supports_multi_image: boolean
  supports_json_schema: boolean
  supports_native_video: boolean
  max_images: number
  max_calls_per_job: number
  allow_insecure_http: boolean
}

export interface VisionPreviewOut {
  model_name: string
  configured: boolean
  segments_to_analyze: number
  estimated_images: number
  estimated_requests: number
  coverage: CoverageOut
  sends_source_video: boolean
  strips_metadata: boolean
}

export interface VisionResultOut {
  id: string
  segment_id: string
  asset_id: string
  status: string
  model_provider: string
  model_id: string
  prompt_version: string
  schema_version: string
  source_signature: string
  visual: {
    scene_tags?: string[]
    subjects?: string[]
    visible_actions?: string[]
    lighting?: string
    composition?: string
    mood?: string[]
  }
  evidence: {
    state?: string
    observed_confidence?: number
    frame_ids?: string[]
  readings?: Record<string, unknown>
    limitations?: string[]
    warnings?: string[]
    review?: { needs_motion_review?: boolean; reasons?: string[] }
  }
  request_usage: Record<string, number>
  is_current: boolean
  error_code: string
  created_at: string
  updated_at: string
}

export interface VisionResultsPage {
  limit: number
  offset: number
  count: number
  items: VisionResultOut[]
}

/** One shot suggested for multi-frame review. `sources` names the origin so a
 *  rule-based hint is never mistaken for a model judgement. */
export interface MotionCandidateOut {
  segment_id: string
  asset_id: string
  start_sec: number
  end_sec: number
  frame_count: number
  sources: string[]
  reasons: string[]
  temporal_coverage_insufficient: boolean
  suggested_priority: string
}

/** A timestamped multi-frame motion reading (TSB-307).
 *
 *  `method` is "multiframe": stills at known timestamps, NOT continuous video.
 *  The UI must keep that distinction visible. */
export interface MotionReviewOut {
  id: string
  segment_id: string
  asset_id: string
  method: string
  status: string
  model_id: string
  prompt_version: string
  start_sec: number
  end_sec: number
  motion_type: string
  stability_risk: string
  action_summary: string
  analysis: Record<string, unknown>
  evidence: {
    method?: string
    frames?: { time_sec: number; frame_id?: string }[]
    evidence_timestamps_sec?: number[]
    limitations?: string[]
    needs_human_review?: boolean
    audio_analyzed?: boolean
    video_analyzed?: boolean
  }
  request_usage: Record<string, number>
  is_current: boolean
  /** A person's own verdict; a model re-run never clears it. */
  human_verdict: string
  human_note: string
  human_at: string | null
  input_signature: string
  human_state: 'confirmed_current' | 'needs_reconfirmation' | 'not_reviewed'
  human_verdict_id: string | null
  human_invalid_reason: string
  human_history: Array<{
    id: string
    motion_review_id: string
    input_signature: string
    verdict: string
    note: string
    created_at: string
    is_effective: boolean
  }>
  error_code: string
  created_at: string
  updated_at: string
}

/** One timestamped event candidate from a native-video reading (TSB-328/331).
 *
 *  `confidence` is the model's own number and `confidence_is_calibrated` is
 *  always false: the UI must not present it as an accuracy figure. Both relative
 *  (clip) and absolute (source) seconds are shown, because the two answer
 *  different questions and mixing them up misplaces an event. */
export interface VideoEventOut {
  event_type: string
  start_rel_sec: number
  end_rel_sec: number
  start_abs_sec: number | null
  end_abs_sec: number | null
  description: string
  confidence: number
  confidence_is_calibrated?: boolean
  evidence?: string[]
  limitations?: string[]
}

/** A native-video observation (TSB-328).
 *
 *  The honesty flags are required, not optional: a consumer must never have to
 *  infer "audio was not analysed" from a missing key. `method` distinguishes this
 *  family from the still-image and multi-frame readings, and the UI shows all
 *  three side by side so the input mode is never implied. */
export interface VideoObservationOut {
  id: string
  segment_id: string
  asset_id: string
  status: string
  method: string
  is_current: boolean
  model_id: string
  prompt_version: string
  schema_version: string
  protocol: string
  summary: string
  events: VideoEventOut[]
  limitations: string[]
  dropped: Array<{ index?: number; reason?: string; message?: string }>
  clip: {
    start_sec?: number
    end_sec?: number
    duration_sec?: number
    size_bytes?: number
    sha256?: string
  }
  segment_window: { start_sec?: number; end_sec?: number }
  audio_analyzed: boolean
  color_unverified: boolean
  observed_temporal_quality: string
  request_usage: Record<string, unknown>
  error_code: string
  error_message: string
  created_at: string
  updated_at: string
}

/** Coverage of the video channel, reported as a subset of the library. */
export interface VideoCoverageOut {
  library_segments: number
  segments_with_video_reading: number
  segments_not_covered: number
  failed_attempts: number
  event_candidates: number
  complete: boolean
  method: string
  audio_analyzed: boolean
}

/** Why a video request was refused before it could be enqueued (TSB-329).
 *
 *  Carries the capability state and an actionable remedy, so the UI can explain
 *  the situation instead of showing a generic failure. */
export interface VideoRefusalOut {
  error_code: string
  message: string
  capability_state: string
  verified: boolean
  requested_mode: string
  remedy?: string
}

// --- TSB-367 plan operations ----------------------------------------------

/** A diff field the server computes; never supplied by the client. */
export interface PlanOperationDiff {
  shots: {
    added: string[]
    removed: string[]
    reordered: { shot_id: string; from: number; to: number }[]
    trimmed: {
      shot_id: string
      before: { in: number; out: number; duration: number }
      after: { in: number; out: number; duration: number }
    }[]
    locked: { shot_id: string; before: string[]; after: string[] }[]
    replaced: {
      old_shot_id: string
      new_shot_id: string | null
      new_asset_id: string
      new_segment_id: string
    }[]
  }
  sections: { added: string[]; removed: string[]; reordered: boolean }
  constraints: { changed: boolean; before?: unknown; after?: unknown }
  totals?: {
    shots_before: number
    shots_after: number
    duration_before: number
    duration_after: number
  }
}

export type PlanOperationStatus =
  | 'proposed'
  | 'applied'
  | 'rejected'
  | 'stale'
  | 'failed'

/** The server's view of one operation (§7). */
export interface PlanOperationOut {
  operation_id: string
  project_id: string
  board_id: string
  base_version_id: string
  result_version_id: string | null
  status: PlanOperationStatus
  schema_version: number
  operations: Record<string, unknown>[]
  diff: PlanOperationDiff
  reason: string
  actor: string
  error_code: string
  error_detail: Record<string, unknown>
  created_at: string | null
  updated_at: string | null
  /** True while the proposal is still waiting for the user's confirmation. */
  requires_confirmation: boolean
}

/** The operation envelope the client submits (§4.1). */
export interface PlanOperationRequest {
  schema_version: 1
  base_version_id: string
  idempotency_key: string
  operations: Record<string, unknown>[]
  reason: string
}


// ---------------------------------------------------------------------------
// TSB-368-B — read-only director candidates
// ---------------------------------------------------------------------------

export type ObservationState =
  | 'current' | 'stale' | 'freshness_unverified' | 'not_analyzed' | 'failed'

export interface ObservationOut {
  state: ObservationState
  result_id: string | null
  method: string
  status: string
  source_version: string
  status_detail: Record<string, unknown>
  limitations: string[]
}

export interface DirectorCandidate {
  segment_id: string
  asset_id: string
  asset_display_name: string
  source_window: { start_sec: number; end_sec: number }
  detected_window: { start_sec: number; end_sec: number }
  duration_sec: number
  eligibility: 'eligible' | 'needs_review' | 'excluded'
  exclusion_reasons: string[]
  human: { rating: string; rating_source: string; story_role: string; note: string }
  technical: {
    quality_metrics: Record<string, unknown>
    duration_sec: number
    is_trimmed: boolean
    content_tags?: Record<string, unknown>
  }
  observations: {
    static: ObservationOut
    multiframe: ObservationOut
    video_native: ObservationOut
  }
  editorial_hints: {
    priority: 'preferred' | 'noted' | 'unrated' | 'excluded'
    reasons: string[]
  }
  evidence_refs: {
    type: string
    result_id: string
    segment_id: string
    method: string
    source_version: string
    state: string
  }[]
  limitations: string[]
  is_representative: boolean
  //: TSB-371: a human reviewer's conclusion about this shot's reading.
  //: "unreviewed" means nobody judged it — never that it was rejected.
  review_state?: 'trusted' | 'wrong' | 'unreviewed'
  review_reasons?: string[]
}

export interface DirectorCoverage {
  library_segments: number
  eligible_segments: number
  needs_review_segments: number
  excluded_segments: number
  static_valid: number
  multiframe_valid: number
  video_native_valid: number
  segments_with_any_valid_reading: number
  no_valid_model_reading: number
  coverage_complete: boolean
}

export interface DirectorCandidatesOut {
  project_id: string
  query_version: string
  total: number
  offset: number
  limit: number
  items: DirectorCandidate[]
  coverage: DirectorCoverage
  limitations: string[]
}


// ---------------------------------------------------------------------------
// TSB-369 — read-only draft plans
// ---------------------------------------------------------------------------

export type PlanClaimKind =
  | 'observed_signal' | 'human_supplied' | 'editorial_suggestion' | 'unknown'

export interface PlanEvidenceRef {
  channel: 'static' | 'multiframe' | 'video_native'
  result_id: string
  segment_id: string
  evidence_state: string
  event_start_sec: number | null
  event_end_sec: number | null
}

export interface PlanClaim {
  text: string
  kind: PlanClaimKind
  evidence_refs: PlanEvidenceRef[]
}

export interface PlanShot {
  shot_id: string
  segment_id: string
  asset_id: string
  section_id: string
  source_in_sec: number
  source_out_sec: number
  planned_duration_sec: number
  timeline_start_sec: number
  narrative_role: string
  selection_reason: string
  claims: PlanClaim[]
  evidence_refs: PlanEvidenceRef[]
  needs_review: string[]
  transition_hint: string
  pacing_hint: string
  audio_hint: string
}

export interface PlanSection {
  section_id: string
  kind: string
  title: string
  narrative_role: string
}

export interface PlanReviewItem {
  segment_id: string
  reason: string
}

export interface PlanVariant {
  variant_id: string
  title: string
  narrative_angle: string
  logline: string
  status: 'complete' | 'provisional' | 'insufficient_evidence'
  sections: PlanSection[]
  shots: PlanShot[]
  total_duration_sec: number
  target_duration_sec: number
  duration_gap_sec: number
  review_items: PlanReviewItem[]
  differences: string[]
}

export interface PlanDraft {
  schema_version: string
  project_id: string
  planning_mode: 'offline_rules' | 'model'
  generation_status: 'complete' | 'provisional' | 'insufficient_evidence'
  source_input_digest: string
  base_storyboard_version_id: string | null
  coverage: {
    library_segments: number
    segments_with_any_valid_reading: number
    no_valid_model_reading: number
    video_native_valid: number
  }
  limitations: string[]
  variants: PlanVariant[]
  withheld: Record<string, number>
  needs_more_analysis: boolean
  warnings: string[]
}

export interface PlanPreviewRequest {
  expected_input_digest?: string | null
  theme?: string
  target_duration_sec?: number
  style?: 'chronological' | 'highlights_first' | 'atmospheric'
  max_candidates?: number
  variant_count?: number
  planning_mode?: 'offline_rules' | 'model'
  upload_acknowledged?: boolean
}


/** Read-only "what would the planner see right now" snapshot (TSB-370-0). */
export interface PlanInputStatus {
  project_id: string
  input_digest: string
  max_candidates: number
  coverage: {
    library_segments: number
    segments_with_any_valid_reading: number
    no_valid_model_reading: number
    video_native_valid: number
  }
  withheld: Record<string, number>
  limitations: string[]
  base_storyboard_version_id: string | null
  storyboard_absent: boolean
  segment_count: number
  segments_with_any_valid_reading: number
  locked_segments: number
  evidence_channels: { static: number; multiframe: number; video_native: number }
}


// TSB-371 — human evaluation
export interface EvalSampleItem {
  item_id: string
  segment_id: string
  asset_id: string
  channel: 'static' | 'multiframe' | 'video_native'
  result_id: string | null
  evidence_state: string
  source_window: { start_abs_sec: number; end_abs_sec: number }
  source_available: boolean
  source_status: string
  eligibility: string
  eligible_for_planning: boolean
  model: { provider: string; id: string; prompt_version: string }
  //: Representative frames (a frame id, not a result id — the image route is keyed by frame).
  frame_ids?: string[]
  //: The model's own words, verbatim. Shown so the reviewer can judge a claim
  //: instead of a picture in isolation.
  readings?: Record<string, unknown>
}

export interface EvalControlItem {
  item_id: string
  segment_id: string
  asset_id: string
  channel: 'none'
  result_id: null
  evidence_state: string
  source_window: { start_abs_sec: number; end_abs_sec: number }
  source_available: boolean
  source_status: string
}

export interface EvaluationSamples {
  project_id: string
  sampling_seed: string
  sampling_rule_version: string
  limit: number
  items: EvalSampleItem[]
  controls: EvalControlItem[]
  summary: {
    library_segments: number
    analysed_segments: number
    distinct_segments: number
    distinct_assets: number
    channel_counts: Record<string, number>
    source_unavailable: number
    //: Names of the files behind unavailable sources (never full paths).
    missing_sources?: string[]
    freshness_unverified: number
    item_count: number
  }
  limitations: string[]
}

export interface EvalClipStatus {
  clip_id: string
  project_id: string
  segment_id: string
  asset_id: string
  status: 'ready' | 'stale' | 'pending' | 'generating'
  source_window: { start_abs_sec: number; end_abs_sec: number }
  clip_start_abs_sec: number
  duration_sec: number
  audio_included: boolean
  audio_note: string
  max_clip_seconds: number
  source_signature_changed: boolean
  segment_window_changed: boolean
  created_at: number
  expires_in_sec: number
  media_url: string
}


export interface EvalSessionItem {
  item_id: string
  segment_id: string
  asset_id: string
  channel: string
  result_id: string | null
  evidence_state: string
  source_window: { start_abs_sec: number; end_abs_sec: number }
  source_available: boolean
  review_status: 'PENDING' | 'RATED' | 'STALE_EVIDENCE' | 'SOURCE_UNAVAILABLE' | 'UNJUDGED'
  frame_ids?: string[]
  readings?: Record<string, unknown>
  version: number
  ratings: {
    scene: number | null
    subject: number | null
    action: number | null
    timing: number | null
    hallucination: string | null
    usability: string | null
    timing_error_sec: number | null
  }
  //: Per-sentence verdicts stored with this rating.
  claim_verdicts?: { key: string; verdict: 'right' | 'wrong' | 'unsure' }[]
}

export interface EvalSessionDetail {
  session_id: string
  project_id: string
  status: string
  sample_seed: string
  sampling_rule_version: string
  created_at: string | null
  sample_count: number
  rated_count: number
  items: EvalSessionItem[]
  context: Record<string, unknown>
}

export interface AbRatingDimension {
  dimension: string
  label: string
  // null for legacy v1 sets, which predate the weighting scheme.
  weight: number | null
  // 0-weight dimensions (e.g. film_structure) are still required.
  required: boolean
}

export interface AbRating {
  dimension_set: string
  dimensions: AbRatingDimension[]
  scale: string
}

export interface AbBlindView {
  session_id: string
  project_id: string
  status: string
  schema: string
  A: AbSide
  B: AbSide
  target_duration_sec: number
  // GATE-02-C: served by the server so the client never hard-codes a scale.
  rating?: AbRating
  revealed: false
}

export interface AbSide {
  side: 'A' | 'B'
  title?: string
  logline?: string
  sections: { section_id: string; kind: string; title: string }[]
  shots: {
    order: number
    segment_id: string
    section_id?: string | null
    source_in_sec: number
    source_out_sec: number
    planned_duration_sec: number
    timeline_start_sec: number
    narrative_role: string
    selection_reason: string
    claims: string[]
    needs_review: string[]
    transition_hint: string
    pacing_hint: string
  }[]
  total_duration_sec: number
  target_duration_sec: number
  duration_gap_sec: number
  storyline: Record<string, number[]>
}

export interface AbRevealedView {
  session_id: string
  project_id: string
  status: string
  revealed: true
  mapping: Record<'A' | 'B', 'model' | 'offline_rules'>
  // GATE-02-C: which scale the submission was scored on.
  rating?: AbRating
  submission: {
    preference: string
    scores: Record<string, Record<string, number>>
    note: string
    dimension_set?: string
  }
  winner_mode: string | null
  reviewers: number
  interpretation: string
  A: AbSide
  B: AbSide
}
