"""A one-session synthetic Study 1 packet."""

from draft7_fixture import DIMS, empty

TEXT = """# Synthetic packet
## Brief
Deliverables: Flyer; Form.
## Trace
**M1** · 00:00 · Person message
```text
Draft a synthetic flyer.
```
**A1** · 00:01 · AI message
```text
Synthetic response.
```
**R1** · 00:02 · AI revision · Flyer · version 1 · `00000000-0000-4000-8000-000000000002`
```text
Synthetic flyer.
```
**M2** · 00:03 · Person message
```text
Check the synthetic date against the brief.
```
**A2** · 00:04 · AI message
```text
Synthetic date matches.
```
**M3** · 00:05 · Person message
```text
Keep that date.
```
**F1** · 00:06 · Person opened Flyer
**S** · 00:07 · Person submitted
## Final deliverables
### Flyer: Flyer, final revision R1 `00000000-0000-4000-8000-000000000002`
```text
Synthetic flyer.
```
### Form: Form, final revision R0 `00000000-0000-4000-8000-000000000003`
```text
Synthetic form.
```
"""


def answers():
    from draft7_fixture import choice, issue, named

    rows = {dim: empty(dim) for dim in DIMS}
    rows["description"].update(des_writes=dict(answer="yes", acts=["M1"]), des_goal=["M1"])
    rows["delegation"].update(del_choices=[choice(decided=["M1"])])
    rows["discernment"].update(dis_reasoned=[dict(act="M2")], dis_issues=[issue(closed="M3")])
    rows["diligence"].update(
        dil_named_checks=[named()], dil_general_checks=[dict(act="M2", basis="none")]
    )
    return rows
