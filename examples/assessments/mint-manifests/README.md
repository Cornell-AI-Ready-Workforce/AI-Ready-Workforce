# Assessment manifests

## Public samples

`generator-smoke/` contains a synthetic customer-support assessment. Its authored variants require no model call to create. The reviewer key is demonstration data; candidate source packs still enforce the candidate/reviewer visibility boundary.

`deck-smoke/` contains a synthetic workforce deck and decision email, with a source brief and a reviewer-only key.
Its editable deck uses the HTML deck profile.

`html-formats-demo/` contains a synthetic Q3 regional sales review in the HTML formats: two `source_html_v1` sources (an email and a dashboard with a data block), a CSV export, and `output_html_v1` drafts of a memo, a reply email, and an optional deck. `seed_qa_session.py --format output_html_v1` seeds a QA session from it.

`ai-fluency-recovery-day-v3/` contains Recovery Day, the worked example: a two-task assessment on planning an all-day staff event. Each task has six sources (a request email, three workbooks, a workplace policy and a catering guide), two outputs (a working-session plan and an update email) and reviewer-only files (a facilitator key and a source artifact rubric). Its `scoring/` unit (`recovery_day_v3`) holds the Draft 15 rubric with six Discernment items, the `study1` binding and a facts sheet with the answer key for each task. Its organizations, people and data are fictional ([source record](ai-fluency-recovery-day-v3/SOURCE.md)). The QA stack, seeded QA sessions and the e2e journeys use it by default.

## Import and publish

Set `AIW_OPERATOR_TOKEN` to a platform operator token. Set `AIW_API_BASE_URL` for a remote API. The default is `http://127.0.0.1:8881`. Create the library once on a new stack.

```bash
make create-scenario-library
make import-authored-assessment MANIFEST=examples/assessments/mint-manifests/generator-smoke/manifest.yaml AVAILABLE_TO=all
```

Import registers a draft with the folder name as its slug. Set `SLUG` to override it. For a private scenario, replace `all` with the organization slug. Review the draft, its scoring unit and its publication template. Use the returned scenario ID to publish the same bundle.

```bash
make publish-authored-assessment FAMILY=<scenario-id> MANIFEST=examples/assessments/mint-manifests/generator-smoke/manifest.yaml
```

`seed_demo.py` imports this sample into the scenario library and assigns it to the demo organization, which creates its run. See the [quick start](../../../README.md#sample-assessment).

## Custom assessment

Copy the sample to a private location and pass its manifest path explicitly. Replace the source materials, task variants, rubric, and publication review.

| Field | Contract |
| --- | --- |
| `generation_mode` | Library imports require `authored` and supplied variants. |
| `authored_content` | One entry for every attempt key and a family-level rubric; allowed only in authored mode. |
| `variant_intent.variant_count` | 1–20 per authored attempt. |
| `flow_config.attempts` | Ordered attempt keys, each with its own material directory. |
| `materials_hints` | Real material basenames with extensions, present in every attempt. |
| `materials_dir` | Material directory relative to the manifest. |
| `publish_template` | Publication review relative to the manifest. |
| `flow_config.material_formats` | Use `html_v1` for converted HTML files or `as_authored` to keep supported formats such as Markdown. |

Include a `scoring/unit.yaml` and its referenced files. The manifest binding must match the unit.

Every material has an adjacent `<filename>.metadata.yaml` defining its path, visibility, artifact type, and optional deliverable. Reviewer keys use `candidate_visible: false`.

The library stores the supplied files. Convert old `document_v1` documents and `deck_html_v1` decks before import. Remove retired presentation metadata. The conversion command writes a separate copy.

```bash
uv run python apps/api/scripts/convert_materials.py <materials-directory> <output-directory>
```

Editable documents, emails and decks use HTML with the matching document, email or deck profile. Existing sessions retain their saved formats.
Sources use `artifact_type: html` and `content_mode: source_html_v1`. Outputs use `content_mode: output_html_v1`; each output material's `data-profile` sets the profile of its slot, and the source-pack write stores canonical HTML.
Validation refuses a source with a script or an SVG animation without a `source_checked_sha256` stamp that matches its content; any other source needs no stamp. After each source edit, run the source check, which writes the stamp into the source's metadata file:

```bash
uv run python apps/api/scripts/check_source_html.py <materials-directory>
```

The check loads each source that has a script or an SVG animation in headless Chromium. It needs `npm ci` and `npx playwright install chromium` in `apps/app`.

The older `mint-variant`, `curate-sync` and `publish-family` commands target tenant families outside the scenario library. They do not install the library scoring unit.
