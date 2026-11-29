// Open product decisions marked `?` in the WS23 portal (round-3 mock, Flow 3).
// Each screen shows the default named after "Shown:" until the owner decides.
// Tips used on one screen stay inline there; these are shared.
export const DECISION = {
  afNoScore:
    "Open: the AI Fluency Scorer gives no Adaptive Flexibility score. It gives the change since Task 1.",
  drafts: "Open: whether Draft scenarios appear in the picker. Shown: listed, not selectable.",
  change:
    "Open: Task 2 is a different task, so the change mixes skill change with task difficulty. It is not a feedback effect.",
  mixed: "Open: whether scores from different scenarios can be combined. Shown: scores need one scenario.",
  t1pop: "Open: Task 1 average over everyone who finished Task 1 (shown) or only people with both tasks.",
  small:
    "Open: which numbers hide below 5 people. Shown: each task hides under 5 people with that task; the change hides under 5 with both tasks; counts and the daily chart stay visible.",
  staffRoles: "Open: which roles exist and what Staff can do that Org admin cannot.",
  setupLinkLifetime: "Open: setup link lifetime (7 days shown).",
} as const
