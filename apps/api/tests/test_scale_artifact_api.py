"""The synthetic two-profile fixture saves through the actual revisions route."""
from scale_artifact_fixture import output_session_fixture
from scripts import scale_workload


def test_prepare_saves_both_profiles_through_real_revisions_route(client):
    row = vars(output_session_fixture())
    saves = []

    class RecordedClient:
        def request(self, method, url, **kwargs):
            response = client.request(method, url, **kwargs)
            if method == "POST" and url.endswith("/revisions"):
                saves.append((response.status_code, response.json().get("artifact", {}).get("profile")))
            return response

    scale_workload.prepare(RecordedClient(), row)
    assert saves == [(201, "document"), (201, "email")]
