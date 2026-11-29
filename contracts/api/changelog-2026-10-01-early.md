# API Changelog: earliest changes after 0.7.0

Later changes: see [changelog-2026-10-01.md](changelog-2026-10-01.md).

## Unreleased - 2026-10-01, scorer 0.19.0 and earlier

- Scorer `0.19.0` implements the owner-approved usefulness/task-guidance adjudications. `JudgmentAnnotation` adds `usefulness_judgment`, `targeted_verification_request`, `contextual_revision`, and `consistency_refinement`, plus nullable `output_supports`. Supported usefulness judgments can lift the Discernment no-judgment cap without source-verification credit; other new kinds retain it. Candidate and preceding-AI excerpts are checked before trusting output support. Repair uses the same blind evidence and task context. Exact score anchors, Adaptive Flexibility anchor, and randomization are unchanged; older Discernment scores are non-comparable.
- The evaluator's default reasoning effort moves from `high` to `medium` (ADR 0027 addendum). On gemini-3.8-flash, `high` produced 16k–35k reasoning tokens and 108–227 s per dimension call; `medium` produced 2k–10k and 19–72 s with the same scores and check verdicts on the pilot re-score. Codesign stays on `high`; the effort is part of the request fingerprint, so `high`-era replays no longer match.
- The evaluator agent default moves to `gemini/gemini-3.8-flash` (ADR 0027). Codesign and assistant stay on `gemini/gemini-3.7-flash`. The gateway key must now serve both routes; `required_models` lists both.
- The Adaptive Flexibility judge now scores recorded behaviour change between the two tasks whenever both task records exist; the feedback or reflection text is reference only, an empty or placeholder reflection falls back to the four dimension standards, and `not_observed` is reserved for a missing task record. Anchors 1/3/5 with 2/4 for in-between records.
- Scorer `0.18.0` bundles the evaluator prompt trim, the per-deliverable truncation for Delegation and Description, and the removal of the redundant "no markdown or code fences" clause from every evaluator and debrief-summary prompt (the strict JSON schema response format already forbids it). Pre-0.18.0 replay fingerprints do not match the new prompts.
- Trimmed evaluator prompts by keeping event facts in the readable trace and reducing pointer catalogs to validation identity plus labels; Delegation and Description now truncate each deliverable independently while Deliverable Quality, Diligence, Discernment, and both Adaptive Flexibility task records keep full text. Added the dedicated zero-assistant strength for Delegation and Description and retired the focused-feedback arm B behavior while retaining `arm_b` as an artifact-schema alias of `arm_a`. Coaching product terms now come only from the frozen scenario title and required deliverable titles. Names outside that list, including Recovery Day-style display names, are not allowlisted and are suppressed by the proper-noun leak check.
- `document_patch_v1` `replace_text` operations now require `expected_text`, copied exactly from the target block. The compiler applies an exact matching span, relocates a stale offset only when the anchor occurs exactly once, and exposes relocation on the Change Set operation and event payload. Missing, absent, or ambiguous anchors fail closed with retryable `patch_anchor_mismatch` and actionable block context.
- Scorer `0.17.0` replaces the reviewer-key Deliverable Quality score with ordered `right`/`partial`/`wrong` core-check verdicts and quoted submission evidence. Code anchors the score at 5/5 when every check is right, 1/5 when at least half are wrong, and 3/5 otherwise, then applies a model adjustment of at most one point for coherence, source traceability, or named-audience fit. Stretch evidence is excluded. The check verdicts, anchor, adjustment, and quoted adjustment reason remain reviewer-only; keyless or unparseable-key attempts retain holistic scoring and record the fallback.
- Scorer `0.16.0` gives Discernment and Diligence disjoint candidate-action evidence. Discernment counts recorded reactions to AI output and uses one 2/5 no-action cap/floor regardless of source opens. Diligence counts source coverage, post-AI revisions or edits, and gap-closing follow-ups; a source-only record raises a lower Diligence score to 2/5 through the public `diligence_read_only_floor` trigger, while no Diligence behavior remains 1/5. Assistant work and artifact correctness remain Deliverable Quality evidence only.
- Self-reflection submissions require all eight answers to contain 100–2500 characters after trimming.
- Scorer `0.15.0`: Discernment and Diligence score recorded candidate actions only; reviewer-key checks count for Discernment only with a candidate action; Discernment promoted to cowork grounding; an applied AI deliverable with no recorded candidate judgment caps Discernment at 2/5 without a source open or 3/5 with a source open and records `discernment_unjudged_cap`; a `not_observed` result under the same condition resolves to the same capped observed score and records `discernment_unjudged_floor`; Adaptive Flexibility judged by a separate evaluator call over both attempt records, the shown feedback or reflection, and metric deltas (`DimensionScoreOutput.highlights` added; delta formula removed).
- Scorer `0.14.0` changes the default dimension and dimension-repair prompt
  bytes by replacing the two candidate-strength prohibition blocks with the
  shared candidate-strength rule. The Deliverable Quality gate's cap sentence
  now carries its reason.
  - The evaluator system message now relies on the strict JSON schema instead of repeating JSON-only format instructions.
  - Not-observed dimension prompts now require schema-complete null and empty fields.
  - The holistic prompt omits its schema-pinned key list and array-type sentence; the holistic-repair
    prompt omits its key list. Both keep the numeric range sentence.
  - The evaluator system message is part of the replay fingerprint, so score runs recorded under
    the earlier local `0.14.0` bytes can no longer replay (`ReplayCacheMiss`, loud). No production
    run is affected; production is on `0.13.0`.
- Scorer `0.13.0` changes the default dimension and repair prompt bytes for
  Delegation, Diligence, and Description by promoting the evidence-first cowork
  grounding prompt. Scores for those dimensions from before `0.13.0` are not
  comparable. Discernment, Deliverable Quality, holistic, and holistic-repair
  prompt bytes are unchanged from `0.12.2`.
- Added candidate cooperative cancellation for in-flight Candidate Workspace
  Assistant turns:
  - `POST /v1/sessions/{session_id}/workspace/assistant/turn/cancel`
  - idempotent `assistant_turn_cancelled` evidence and terminal replay semantics
  - `outcome` on Assistant-turn responses, including `outcome="cancelled"`
  - durable `assistant_stopped` conversation item so a stopped turn survives
    reload
  - a mutation turn's pending Change Set and its completing
    `assistant_turn_completed` are written in one guarded transaction, so a
    cancel racing finalization leaves either a cancelled turn with no Change Set
    or a completed turn with its Change Set, never an orphan
  - objective metric `cancelled_turn_count`; `ai_prompt_count` and reply-derived
    metrics remain unchanged
- Scorer `0.12.2`: all dimensions scored in one parallel wave; serial cache
  warm-up removed.
- Scorer `0.12.1` normalizes reviewer-key checks and hard-constraint breaches
  out of `not_observed` dimension results before schema validation, so keyed
  results no longer fail validation when no candidate work was submitted. The
  answer-key grounding block now instructs evaluators to omit both fields for
  `not_observed` outputs. Keyed dimension prompt bytes change again; this fixes
  the class where an expired keyed session could never score.
- Scorer `0.12.0` promotes the holdout-validated length guard into the default
  dimension and repair prompts: every evaluator dimension call now opens with
  the instruction that response length is not evidence of quality. The
  `length_guard` A/B arm is retired; `b_evidence_first` stacks its prefix on
  top of the new default. The public scrub fallback for key-leaking
  hard-constraint rationales is reworded to name what to verify. Holistic
  prompts, cap logic, and reviewer-key behavior are unchanged, but dimension
  prompt bytes change for all attempts — keyless attempts no longer retain
  byte-identical `0.10.1`/`0.11.0` dimension prompts. Holdout evidence showed
  score parity with improved repeat stability; results are not relabeled.
- Scorer `0.11.0` grounds Deliverable Quality and Discernment in the selected
  attempt's frozen `reviewer/facilitator_key.md`. Their structured evaluator
  output records every key core check as Caught, Partial, or Missed and emits
  typed hard-constraint breaches. Code caps both dimensions at 3/5 when either
  judge reports a fire-code capacity, room-hour, unsafe-catering,
  excluded-contact, or fabricated/stale-source breach. Score runs record
  `reviewer_key_present`; keyless attempts retain byte-identical `0.10.1`
  dimension prompts and behavior. Pre-`0.11.0` Deliverable Quality and
  Discernment results are non-comparable and are not relabeled.
- Scorer `0.10.1` restricts the Deliverable Quality verification gate's
  source-open lift metrics to source/read-only materials. Candidate reads of
  active, candidate-owned, or generated deliverables no longer lift the cap,
  including source-pack-backed deliverable drafts; legacy open events without
  status remain classifiable through source-pack/material identifiers or an
  explicit source-material artifact type. Scorer `0.10.0` was deployed for
  internal production smoke testing but did not ship score results to
  candidates. Its smoke results are not comparable because ordinary
  deliverable reads could structurally disable the cap; no existing results
  are relabeled. Evaluator prompt bytes are unchanged from `0.10.0`.
- Scorer `0.10.0` adds a conjunctive Deliverable Quality verification gate on
  cowork surfaces. When an AI-produced deliverable was applied and every
  recorded source-open, manual-revision, post-AI edit, Change Set denial,
  candidate explicit-verification, post-AI validation, and caught-AI-error
  count is zero, Deliverable Quality is capped at 2/5
  regardless of standalone artifact quality; any non-zero verification or
  shaping count removes the cap. The evaluator prompt and deterministic
  post-parse clamp enforce the same rule. This non-compensatory scoring change
  breaks comparability with scorer `0.9.5`; existing results are not relabeled.
  Description now scores the candidate's request text itself—supplied sources,
  stated constraints, output shape, and refinement across requests—without
  crediting the assistant's artifact outcome; requests that provide none of
  those elements remain bottom-band. Candidate-facing strengths also prohibit
  narrating event or usage counts and describe behavior qualitatively instead.
- Scorer `0.9.5` prevents strength-derived coaching from gerundifying only the
  first verb in a compound past-tense observation. Compound observations now
  use the dimension's task-neutral coaching fallback; single-clause Keep-form
  coaching is unchanged. It also floors the candidate-facing whole-number
  score at 1 (`score_out_of_5`), matching the frontend's fiveScale so an
  adaptive zero gain no longer renders as `0/5` beside the chart's `1/5`.
- Scorer `0.9.4` anchors the concise candidate summary strip to the
  evaluator-grounded coaching action for the lowest-scored primary dimension,
  with Discernment winning score ties. The existing field word caps, one-repair
  path, fail-closed behavior, and candidate-copy safety filters are unchanged.
- Scorer `0.9.3` promotes the concise candidate feedback contract after the
  2026-08-31 sealed holdout blind review and owner pick. Candidate summary
  generation now enforces field-specific word caps, retries invalid generated
  copy once through the repair path, and otherwise preserves the existing
  fail-closed summary-strip and deterministic fluency-feedback semantics.
- Scorer `0.9.2` corrects the scorer-identity gap left by the 2026-08-28
  evaluator and feedback wording edits, which changed
  production prompt bytes without moving `0.9.1`. Existing
  `0.9.1` results can therefore represent either prompt state and are not
  comparable as one instrument. No score rows are relabeled or backfilled.
  The `length_guard` evaluator arm and `voice_structure` assistant arm are
  harness-only experiments; they do not ship in the production `0.9.2` prompt
  bytes or change the default evaluator arm.
- Scorer `0.8.0` tightens evidence semantics for the behavioral Discernment
  and Diligence dimensions: `observed` now requires a cited affirmative session
  event or non-zero objective metric. Final-response or deliverable prose alone,
  and zero-valued absence metrics alone, retry through the existing repair path
  and then fail closed to `not_observed` if still nonconformant. Affirmative
  means that a concrete event occurred, not that its outcome was positive, so
  unchecked acceptance and blocked or rejected actions remain observed evidence
  that can earn a low score, and any non-zero objective metric recording the
  behavior (for example `policy_violation_count` or
  `verification_claims_in_memo_count`) is affirmative evidence supporting an
  observed low score with the matching failure mode. The Attempt-2 holistic
  narrative must acknowledge a workflow-approach change the events show and
  never minimize it, while stating plainly when the approach genuinely did not
  change. The parallel
  dimension path now completes the first rubric-ordered call serially to warm
  the shared-prefix cache before launching the remaining calls at the existing
  concurrency limit. These instrument changes make 0.8.0 results non-comparable
  to 0.7.0. Replay remains same-scorer-only, so pre-bump runs become unreplayable;
  this is accepted for QA-only pre-pilot data.
- Evaluator scoring calls now request strict `json_schema` structured output
  (dimension, holistic, and candidate-summary shapes) instead of permissive
  `json_object` mode; the scoring-side parser remains the safety net. Evaluator
  dimension prompts are reordered so the per-run shared prefix (transcript,
  evidence pointers, candidate response) precedes the per-call variance,
  improving provider prefix-cache reuse across the dimension calls. Reasoning is
  enabled for `gemini/gemini-3.7-flash` via the catalog capability, and LiteLLM
  cache-hit responses are now recorded as explicitly unpriced
  (`cost_source="unpriced"`, no cost) rather than a hard zero — the pricing
  catalog ignores the cache-hit flag, so pricing them normally would overstate
  spend. These change scoring-instrument request bytes, so the scorer
  version moves to `0.7.0`; earlier scores are not re-labeled or backfilled.
- Added `gemini/gemini-3.7-flash` to the required LiteLLM catalog, resolving
  the served `nto.gemini-3.7-flash` and bare `gemini-3.7-flash` routes. It is
  now the codesign, assistant, evaluator, and simulation-decider default.
  Per-agent `AIW_MODEL_CODESIGN`, `AIW_MODEL_ASSISTANT`, and
  `AIW_MODEL_EVALUATOR` overrides must name a required called ID. Model
  reasoning, thinking-budget, xhigh, and workspace-mutation behavior now comes
  from the catalog capability declaration. The scorer version is `0.7.0`.

- Bumped the scoring definition to `0.5.0` for fail-closed, packet-bound
  evidence and explicit `observed` / `not_observed` semantics. Stored 0.4.0
  scores remain immutable and are not backfilled or treated as comparable.
- Evaluation dimension outputs now distinguish `observed` from
  `not_observed`, bind every observed evidence reference to a resolvable
  packet pointer and source hash, and leave `overall_score` null until all
  required primary dimensions are observed.
- Submission review snapshots now support server-redacted blind calibration
  packets and server-unlocked assisted adjudication. Blind ratings are
  immutable, receipt-bound calibration records and do not write report
  overrides; adjudications preserve the source review IDs plus instrument,
  rubric, and model lineage.
- Assessment calibration readiness now requires receipt-qualified blind
  ratings, observed inter-rater agreement, and a lineage-valid adjudication;
  reviewer counts alone no longer satisfy the gate.
- Replaced the retired `gemini/gemini-3.1-flash-lite-preview` required model
  with `gemini/gemini-3.1-flash-lite` across provider readiness and Candidate
  Workspace tool routing.

- Replaced the pre-release Alembic chain with baseline `20260811_0001`, removed
  four retired persistence tables and five retired columns, and removed the old
  populated-database upgrade-path tests because existing databases are disposable.
- Removed unconsumed or self-verifying digest fields from provider outputs, LLM
  call records, assistant policy evidence, scoring runs/traces, simulation specs,
  instrument snapshots, frozen source-pack copies, and raw-content references.
  Scoring provenance now exposes the served `model_id` directly. Replay keys,
  optimistic-concurrency hashes, token digests, signed boundaries, and audit
  chains remain unchanged. Projection stamps now retain only
  `projection_version` and the append-only `stream_position`; the unverified
  `stream_hash` was removed from caches and evidence packets.
- Removed the source-pack `redaction_policy` field and its approval, generation,
  and evidence-export presence checks. Its unconstrained values never changed
  runtime behavior; retention and source-pack permissions remain enforced.

- Candidate debrief fluency sections now expose the canonical framework
  `definition`. Employer report-summary dimensions expose the same definition
  when the key is part of the fluency framework. The Discernment definition
  appends the owner-approved sentence "Counts double in your overall score.";
  existing subtitles and score annotations are unchanged.
- Candidate debrief fluency sections now expose optional 0-1
  `prior_attempt_score`, sourced from the already-loaded prior report and
  omitted when the session or dimension has no prior score. This is DTO-only:
  no score rows are changed or backfilled, and scorer version remains `0.4.0`.
- Bumped the scoring definition to `0.4.0`. Attempt 2 now persists an optional
  debrief-only `adaptive_feedback_pair` with `pre_feedback` and `post_feedback`
  0-1 means over the dimensions whose Attempt-1 coaching tier flagged growth.
  Pre-0.4.0, single-attempt, and all-high-tier Attempt-1 sessions omit the
  field; stored earlier results are not backfilled. The pair does not enter the
  overall, cohort calculations, score-job payloads, or exports.
- Candidate assessment debriefs now expose the persisted 0-1 `overall_score`
  and an optional discriminated `summary_strip`: `generating`, `ready` with
  `strengths` / `where_to_grow` / `practice_this_month`, or `failed` with a
  stable error code and sanitized actionable detail.
- Bumped the scoring definition to `0.3.0`: numeric Attempt-2 Adaptive
  Flexibility is derived before score finalization and joins the overall at 1x;
  reports without an observable cross-attempt score omit the dimension.
- `POST /v1/assessment-launch` now returns the candidate JWT and verified
  organization slug alongside the launch result. The browser establishes the
  bound candidate session from the consumed assessment token and never calls
  production-disabled bootstrap auth.
