# Assessment manifests

## Public samples

`generator-smoke/` contains a synthetic customer-support assessment. Its authored variants require no model call to create. The reviewer key is demonstration data; candidate source packs still enforce the candidate/reviewer visibility boundary.

`deck-smoke/` contains a synthetic workforce deck and decision email, with a source brief and a reviewer-only key.
Its manifest supports the same import, publication, and synchronization commands.

`html-formats-demo/` contains a synthetic Q3 regional sales review in the HTML formats: two `source_html_v1` sources (an email and a dashboard with a data block), a CSV export, and `output_html_v1` drafts of a memo, a reply email, and an optional deck. `seed_qa_session.py --format output_html_v1` seeds a QA session from it.

`ai-fluency-recovery-day-v3/` contains Recovery Day, the worked example: a two-task assessment on planning an all-day staff event. Each task has six sources (a request email, three workbooks, a workplace policy and a catering guide), two outputs (a working-session plan and an update email) and reviewer-only files (a facilitator key and a source artifact rubric). Its `scoring/` unit (`recovery_day_v3`) holds the Draft 15 rubric with six Discernment items, the `study1` binding and a facts sheet with the answer key for each task. Its organizations, people and data are fictional ([source record](ai-fluency-recovery-day-v3/SOURCE.md)). The QA stack, seeded QA sessions and the e2e journeys use it by default.

`generator-smoke/` and `deck-smoke/` set `flow_config.material_formats: as_authored`: they keep their `document_v1` and `deck_html_v1` materials for the demo, QA and e2e journeys.

With the local stack running, import the draft and curate its materials:

```bash
make import-authored-assessment \
  MANIFEST=examples/assessments/mint-manifests/generator-smoke/manifest.yaml
```

Import prints the family id and validator result. It does not publish. To publish the synthetic sample with its development review template:

```bash
make publish-family \
  FAMILY=<task-family-id> \
  MANIFEST=examples/assessments/mint-manifests/generator-smoke/manifest.yaml
```

`seed_demo.py` imports this sample into the scenario library and assigns it to the demo organization, which creates its run. See the [quick start](../../../README.md#sample-assessment).

## Custom assessment

Copy the sample to a private location and pass its manifest path explicitly. Replace the source materials, task variants, rubric, and publication review.

| Field | Contract |
| --- | --- |
| `generation_mode` | `authored` uses supplied variants and rubric; `model` uses generation. |
| `authored_content` | One entry for every attempt key and a family-level rubric; allowed only in authored mode. |
| `variant_intent.variant_count` | 1–20 per authored attempt; 5–20 in model mode. |
| `flow_config.attempts` | Ordered attempt keys, each with its own material directory. |
| `materials_hints` | Real material basenames with extensions, present in every attempt. |
| `materials_dir` | Material directory relative to the manifest. |
| `publish_template` | Publication review relative to the manifest. |
| `flow_config.material_formats` | Optional. Omitted, a new family stores its materials in the HTML formats; `as_authored` keeps them as written. |

Every material has an adjacent `<filename>.metadata.yaml` defining its path, visibility, artifact type, and optional deliverable. Reviewer keys use `candidate_visible: false`.

A new family converts its candidate-visible Markdown and `document_v1` materials: deliverables and AI drafts become `output_html_v1` (email or document profile), `deck_html_v1` decks become the deck profile, and other materials become `source_html_v1` sources. Data files, reviewer-only materials and the AI-use policy keep their bytes, and every material keeps its path. A converted source has no script, so the converter stamps it and the import needs no browser. To review the converted files, write a copy:

```bash
uv run python apps/api/scripts/convert_materials.py <materials-directory> <output-directory>
```

With `as_authored`, editable documents use `content_mode: document_v1`; their body contains the versioned document JSON.
Decks use `artifact_type: html` and `content_mode: deck_html_v1`; each body is one HTML file under the deck contract.
The loader stamps missing slide and text IDs, preserves authored IDs, validates the deck, and stores canonical HTML.
Deck writes remain canonical. The workspace exposes full content and direct editing; text consumers use the Markdown projection.
Sources use `artifact_type: html` and `content_mode: source_html_v1`. Outputs use `content_mode: output_html_v1`; each output material's `data-profile` sets the profile of its slot, and the source-pack write stores canonical HTML.
Validation refuses a source with a script or an SVG animation without a `source_checked_sha256` stamp that matches its content; any other source needs no stamp. After each source edit, run the source check, which writes the stamp into the source's metadata file:

```bash
uv run python apps/api/scripts/check_source_html.py <materials-directory>
```

The check loads each source that has a script or an SVG animation in headless Chromium. It needs `npm ci` and `npx playwright install chromium` in `apps/app`.

The importer validates the manifest, mints a draft, synchronizes all attempt materials, and requires the resulting data pack to pass validation. Curation cannot rewrite an approved or published family. Publication requires the governance policy and every referenced material to resolve.

For staged generation and curation:

```bash
make mint-variant MANIFEST=<private-manifest.yaml>
make curate-sync FAMILY=<task-family-id> DIR=<private-materials-directory>
make publish-family FAMILY=<task-family-id> MANIFEST=<private-manifest.yaml>
```

A mint's idempotency key derives from the manifest bytes. After a permanent generation failure, an intentional fresh submission requires a new suffix:

```bash
make mint-variant MANIFEST=<manifest.yaml> IDEMPOTENCY_SUFFIX=retry-1
```

Reusing the same suffix remains idempotent. Review the reported validation failure before submitting another job.
