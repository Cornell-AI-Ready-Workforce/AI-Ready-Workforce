import pytest

from scripts import check_frontend_contract_sync


def test_frontend_contract_rejects_missing_session_mode(tmp_path, monkeypatch):
    types = tmp_path / "types.ts"
    types.write_text('export type SessionMode = "practice"\n')
    monkeypatch.setattr(check_frontend_contract_sync, "FRONTEND_TYPES_PATH", types)

    with pytest.raises(RuntimeError, match="frontend SessionMode missing `assessment`"):
        check_frontend_contract_sync.main()
