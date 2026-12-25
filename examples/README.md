# Assessment examples

[Customer-support assessment](assessments/mint-manifests/generator-smoke/) is the public synthetic example used by demo seeding. It includes one attempt, source records, an editable memo, a rubric, and a demonstration reviewer key.

The customer-support and deck samples use `flow_config.material_formats: as_authored` to keep their Markdown sources. Both use `output_html_v1` for editable drafts. Convert legacy `document_v1` documents and `deck_html_v1` decks before import. Published assessments keep their formats.

[Import and publish commands](assessments/mint-manifests/README.md).

Git holds four packs here. `generator-smoke`, `deck-smoke` and `html-formats-demo` are synthetic examples. [Recovery Day](assessments/mint-manifests/ai-fluency-recovery-day-v3/) is the worked example: two tasks with their sources, outputs and reviewer keys, and a scoring unit whose facts sheets hold its answer keys. Its organizations, people and data are fictional. The QA stack, seeded QA sessions and the e2e journeys use it by default. The scoring package also carries the Recovery Day rubric, binding and facts sheets as package data. The runtime images carry `generator-smoke` only. All other scenario packs, the other pilot packs included, and internal previews are private local material: they are excluded from Git and runtime images.
