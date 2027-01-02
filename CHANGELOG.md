# Changelog

## [0.2.3](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/compare/ai-ready-workforce-v0.2.2...ai-ready-workforce-v0.2.3) (2027-01-02)


### Features

* **feedback:** choose a next step the person can start ([862f154](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/862f154f36f06c7326e1b783a0628ace7d9ca971))
* **feedback:** put privacy tips first and stop recommending hand edits ([b5016e0](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/b5016e0abefd680103618c711d5c11c97abdced4))
* **feedback:** suggest learnable Description steps and drop early timing for any-time units ([59dea20](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/59dea208c21cfa390c7fb88714782f395d90e08c))
* **scoring:** add opt-in draft 16 where a cut that names the repeated part counts (L798) ([4c7d945](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/4c7d94559c215ff42241692ee5d9f6143c8aaf08))
* **scoring:** count a question about the items behind a stated number in draft 16 ([a19e27f](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/a19e27f95055b5ae2c654db49ff3778a312f0376))
* **scoring:** count clear directions at any time and priorities as goals in draft 16 Description ([d4d83b8](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/d4d83b8f70ad6ccf8117dd828f3e8d06a2336fe7))
* **scoring:** credit directions to ask first at any time in draft 16 ([f2126c3](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/f2126c38dac27e97378da468dc0630d087e3e71c))
* **scoring:** publish study exit scores before writing private feedback ([e5d854a](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/e5d854a1a8527c77885786539534091b7025f405))
* **scoring:** widen draft 16 credit and let units leave out the removal step ([516a77b](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/516a77bef5350c7df6f306ca5fd53107024a2e0a))
* **study:** randomize two feedback arms and return to the survey after the final rating ([71cc0a6](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/71cc0a6079072fafa1387eaa122e0859e88a56a2))


### Bug Fixes

* **api:** retire the unused Resend delivery webhook ([cd80e22](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/cd80e222e9348d1ca315e61879a6db9447df446e))
* **app:** open output files when the browser reorders attributes ([05c6f83](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/05c6f8326b35177edf32dd4d6303bb140f798127))
* **app:** open the workspace in browsers without Intl.Segmenter ([f97dc19](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/f97dc19a558c61ecff1b0de9d434c9a0debe61a5))
* **app:** show the writing error on a failed skill card ([712e278](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/712e2785f2a27f849ba8796c8e4f32ef3398bb08))
* **authoring:** carry scoring through library draft review and publication ([05abeb8](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/05abeb8c53dbdcc7f4d56be766f93feb79cbff73))
* **deploy:** preserve the active study and verify the scoring unit at API startup ([8aa865d](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/8aa865d3bc62c3e1deb15eaaa3032bddca0f6300))
* **feedback:** accept a short quote when it is the person's whole line ([b1c0577](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/b1c057768467b38e77d222fdc7d27684cfe0624e))
* **feedback:** coach confirmed sharing even when the score stays the same ([4b89e71](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/4b89e719655c18f2f2ab2ffd837e440afde8c4ec))
* **feedback:** combine praise using eligible checks after disclosure ([982b710](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/982b710f53956f0942f320ecb5483c0a98921cef))
* **feedback:** give content tips the rubric's decision and timing boundaries ([d4ba1b3](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/d4ba1b38ef6f9878c0cb45b2578a12cdb68d3273))
* **feedback:** identify system-set email senders in cards and feedback chat ([0963bda](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/0963bda99ef43b82ca5be35b896d4e4dd6b27a66))
* **feedback:** keep checks after a disclosure out of praise ([d54fbb7](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/d54fbb79e69cbe909f2213b7dc7a87711fd7183b))
* **feedback:** keep practice advice in the weakest eligible skill ([4772a05](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/4772a0595256741fbb6f98a896a25d4475a6a182))
* **feedback:** limit the condition tip to rules for content and require the timing policy ([e29fdfe](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/e29fdfe803ff4cb7d71ff2954ee1c4eac0d2d648))
* **feedback:** name past sharing, explain benefits and fit tips to their step ([8258bed](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/8258bed836a727bab3741422b4c534237e33b22d))
* **feedback:** never name a step that needs an AI failure as the tip ([bc77ad4](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/bc77ad4f4ea19ddb5bfad7905807c94e41c1c7c7))
* **feedback:** prioritize a missed claim check in Recovery Day panel tips ([5fc582d](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/5fc582d354c973828718fa28753c6e8450c55ea3))
* **scoring:** combine nested praise supported by the same actions ([d4136a2](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/d4136a23cd85db84811776aeb8e5241a9a5cfc17))
* **scoring:** combine praise only for one shared action ([8ec1923](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/8ec1923344314b529660df294b08474e90f00976))
* **scoring:** exclude views of earlier revisions from final file access ([1b087c6](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/1b087c6ed2fa2a8fe711276144137127ca38df74))
* **scoring:** keep finished cards when one feedback writer fails ([df1bef8](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/df1bef8764fc8eb99b0bf4775059d168a093adc4))
* **scoring:** keep valid skill feedback without a report review call ([4829b08](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/4829b0882f4015bc91f71185633cce4f4fc52932))
* **study:** show Continue on timeout and submitted links for study exits ([b337b34](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/b337b34870e8d8e1d3759ef3501b4fafef7dcea9))
* **telemetry:** include private feedback jobs in worker timing metrics ([ad6c038](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/ad6c038093d92463ee6c3d395aa29e1744c5d095))


### Maintenance

* **aws:** remove staging email settings and SES send permissions ([fa2c700](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/fa2c70052cf2f423a917f0e9e84a5687776efe64))
* **scoring:** narrow the tier before ranking card steps ([bf323f7](https://github.com/Cornell-AI-Ready-Workforce/AI-Ready-Workforce/commit/bf323f7efb5410607c41e5da1f0e86f18390f190))

## Changelog
