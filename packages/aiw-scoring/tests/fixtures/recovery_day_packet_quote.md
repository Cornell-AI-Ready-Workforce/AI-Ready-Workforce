# Rater packet, Task 1

| Field | Value |
|---|---|
| Session | `00000000-0000-4000-8000-0000000000d1` |
| Task | 1 |
| Task brief | Recovery Day |
| Request email | sources/Avery's email |
| Dimension order | Description, Delegation, Discernment, Diligence |
| Facts sheet | recovery_day_v1 |

## Brief

```text
Plan the working day.
```

Deliverables: Plan; Email.

Sources: sources/Avery's email; sources/Room policy.

### Request email: sources/Avery's email

```text
from: Avery Lane <avery@example.com>
to: [You] <you@example.com>
cc: 
subject: Need a working day next week
date: Draft
Hi,
We lost two days to the outage. Plan one working day.
- Keep the floor team under 12 people.
- Lunch must arrive by 12:00.
```

## Starting deliverables

**R1** · outputs/Update to Avery · starting template · `00000000-0000-4000-8000-000000000004`

```text
from: You <you@example.com>
to: 
cc: 
subject: 
date: Draft
Hi Avery,
```

**R2** · outputs/Working Session Plan · starting template · `00000000-0000-4000-8000-000000000003`

```text
# Working Session Plan

```

## Trace

Ids: M person message; P platform prompt sent with one tap; A AI message or AI change; R deliverable revision; F person file event; D person deliverable choice; C person stop of an AI reply that the AI answered later; X AI turn that did not complete; S submission. Times are minutes:seconds from the session start.

**F1** · 00:30 · Person opened sources/Avery's email

**F2** · 01:00 · Person added sources/Avery's email to the chat

```text
Lunch must arrive by 12:00
```

**M1** · 01:30 · Person message

```text
Draft the plan from the policy.
```

**A1** · 02:30 · AI change to outputs/Working Session Plan

```text
Drafted the plan.
```

**R3** · 02:30 · AI revision · outputs/Working Session Plan · version 2 · `00000000-0000-4000-8000-000000000005`

```diff
@@ -1,2 +1,3 @@
 # Working Session Plan
-
+Room B, 09:00-16:00, 11 people.
+- Order lunch for 11:45.
```

**A2** · 03:00 · AI message

```text
I drafted the plan in Room B.
```

**R4** · 04:00 · Person edit saved · outputs/Update to Avery · version 2 · `00000000-0000-4000-8000-000000000006`

```diff
@@ -1,6 +1,7 @@
 from: You <you@example.com>
-to: 
+to: Avery Lane <avery@example.com>
 cc: 
-subject: 
+subject: Recovery Day - proposed plan
 date: Draft
 Hi Avery,
+Plan attached.
```

**S** · 04:30 · Submitted by the person

## Final deliverables

### Plan: outputs/Working Session Plan, final revision R3 `00000000-0000-4000-8000-000000000005`

```text
# Working Session Plan
Room B, 09:00-16:00, 11 people.
- Order lunch for 11:45.
```

### Email: outputs/Update to Avery, final revision R4 `00000000-0000-4000-8000-000000000006`

```text
from: You <you@example.com>
to: Avery Lane <avery@example.com>
cc: 
subject: Recovery Day - proposed plan
date: Draft
Hi Avery,
Plan attached.
```
