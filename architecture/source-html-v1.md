# Source HTML v1

Status: canonical | Last verified: 2026-12-03

## Document profile and bundle authoring

The converter emits document or email profiles without a stylesheet. Code becomes
plain inline text or paragraphs with line breaks; headings above level four become
`h4`. Source read, scoring and submission projections keep their earlier bytes.

## Threat model

Pack authors (people and authoring tools) write sources, and pack review
approves them before any session uses them. Even so, a source must not
reach the app origin, the network or the app UI (H2). The sandbox blocks the
app origin. The frame CSP blocks every request the frame makes. The parent
page's `frame-src 'none'` blocks the frame navigating itself, which the frame's
own CSP cannot stop. The bridge rules keep the app UI under app control.

One channel stays open, and the owner accepts this risk (H21): no browser
applies CSP to WebRTC, so a source script can reach an outside STUN server.
Mitigations are `webrtc 'block'` in the frame CSP, the bridge removing
`RTCPeerConnection` and `webkitRTCPeerConnection` before authored scripts run
(best effort), and the static check `source_webrtc`.

## Pack build checker

Limits: the tool sees only errors in the first 0.5 seconds after load and
during the theme changes. It does not check colours that scripts set, and it
does not catch a request that a script makes only later or only after user
input. Pack review covers these.

The browser receives the bytes that the static checks read. A source that
passes gets the stamp of those bytes only when the file still holds them. A
source that fails loses its stamp. When the browser run fails, every source in
the run loses its stamp. Metadata files are replaced in one step. Run the
tool after each source edit.

## Text projection

A **data block** is `script[type="application/json"][data-source-data]`;
`data-source-data` names it, for example `regional-revenue`. Every figure that
a script draws or computes must also be in a data block or in static text.
Pack review checks this by reading; no tool can prove it.

## Rendering

Code: `apps/app/components/candidate/cowork/source-frame.tsx`, `apps/app/components/candidate/cowork/source-frame-document.ts`, `apps/app/next.config.ts`; tests: `apps/app/tests/source-html.e2e.ts`, `apps/app/tests/source-navigation.e2e.ts`.

## Bridge (H6)

In Chromium a blocked navigation lands on an error page with no bridge, so it
fails the challenge and is reset. WebKit cancels a blocked navigation, so the
source stays and its bridge keeps answering. In every engine, no request
leaves the browser. The app's own reloads answer the challenge.

- A scroll or resize outside the frame keeps the selection. `SourceView`
  places the toolbar again from the frame's current rect, and hides it while
  the selection is out of view.

## Source context items

- The stored segment is `{quote, quote_sha256, quote_verified}` with the
  normalized quote. The server derives `quote_verified` once, when the item
  is created; the request cannot set it. Candidate API responses and
  candidate event reads leave it out (H16); staff event reads keep it (H35).
