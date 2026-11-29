# Assessment examples

[Customer-support assessment](assessments/mint-manifests/generator-smoke/) is the public synthetic example used by demo seeding. It includes one attempt, source records, an editable memo, a rubric, and a demonstration reviewer key.

New assessments store their sources as `source_html_v1` and their editable drafts as `output_html_v1`; the import converts Markdown and `document_v1` materials. The customer-support and deck samples set `flow_config.material_formats: as_authored`, so they keep the `document_v1` and `deck_html_v1` files that the demo, QA and e2e journeys exercise. Published assessments keep their formats.

[Import and publish commands](assessments/mint-manifests/README.md).

Git holds four packs here. `generator-smoke`, `deck-smoke` and `html-formats-demo` are synthetic examples. [Recovery Day](assessments/mint-manifests/ai-fluency-recovery-day-v3/) is the worked example: two tasks with their sources, outputs and reviewer keys, and a scoring unit whose facts sheets hold its answer keys. Its organizations, people and data are fictional. The QA stack, seeded QA sessions and the e2e journeys use it by default. The scoring package also carries the Recovery Day rubric, binding and facts sheets as package data. The runtime images carry `generator-smoke` only. All other scenario packs, the other pilot packs included, and internal previews are private local material: they are excluded from Git and runtime images.
