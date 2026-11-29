"""Operator score-version import: non-finite numbers and the model_route storage limit."""

import json

import pytest

from test_score_version_import import (  # noqa: F401
    TENANT,
    bundle,
    entry,
    post,
    registered_tenant,
    runs,
    served_session,
)

PATH = f"/v1/operator/organizations/{TENANT}/score-versions/import"


@pytest.mark.parametrize("literal", ["1e400", "NaN"])
def test_a_non_finite_number_in_a_stripped_field_is_an_invalid_entry(client, operator_headers, literal):
    session_id, family_id = served_session()
    good = entry(session_id)
    first = good["dimensions"]["delegation"]
    marked = {
        **good,
        "dimensions": {
            **good["dimensions"],
            "delegation": {**first, "cannot_assess": [{**first["cannot_assess"][0], "note": "NON_FINITE"}]},
        },
    }
    body = json.dumps(bundle([marked], [family_id])).replace('"NON_FINITE"', literal).encode()
    headers = {**operator_headers, "Content-Type": "application/json"}

    dry = client.post(f"{PATH}?dry_run=true", content=body, headers=headers)
    real = client.post(f"{PATH}?dry_run=false", content=body, headers=headers)

    assert dry.status_code == 200, dry.text
    assert dry.json()["sessions"] == [
        {"session_id": session_id, "outcome": "refused", "code": "score_version_entry_invalid"}
    ]
    assert real.status_code == 409, real.text
    assert real.json()["sessions"][0]["code"] == "score_version_entry_invalid"
    assert len(runs(session_id)) == 1


def test_model_route_holds_at_most_128_characters(client, operator_headers):
    session_id, family_id = served_session()
    chunk = bundle([entry(session_id)], [family_id])

    def with_route(route):
        return {**chunk, "pins": {**chunk["pins"], "model_route": route}}

    too_long = post(client, operator_headers, with_route("r" * 129), dry_run=True)
    assert too_long.status_code == 422, too_long.text
    assert len(runs(session_id)) == 1

    longest = post(client, operator_headers, with_route("r" * 128))
    assert longest.status_code == 200, longest.text
    assert runs(session_id)[1].model_id_served == "r" * 128
