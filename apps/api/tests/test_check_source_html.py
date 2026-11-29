"""The source_html_v1 pack-build check (scripts/check_source_html.py) and its stamp."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
import yaml

from app.core.source_html import check_source_stamp
from scripts import check_source_html as checker

API_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = API_ROOT / "fixtures/source_html_v1/q3-regional-dashboard.html"
FIXTURES = API_ROOT / "tests/fixtures/source_check"
STAMP = "source_checked_sha256"


def _material(directory: Path, source: Path, *, stamp: str | None = None) -> Path:
    target = directory / source.name
    shutil.copyfile(source, target)
    lines = ["# Authored note kept by the stamp edit.", f"id: {source.stem}", f"path: sources/{source.name}",
             "content_mode: source_html_v1", "artifact_type: html", *([f"{STAMP}: {stamp}"] if stamp else []),
             "deliverable: null"]
    (directory / f"{source.name}.metadata.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def _metadata(content: Path) -> tuple[str, dict]:
    text = content.with_name(content.name + ".metadata.yaml").read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def test_static_refusal_skips_the_browser_and_removes_a_stale_stamp(tmp_path):
    webrtc = _material(tmp_path, FIXTURES / "webrtc.html", stamp="0" * 64)
    (tmp_path / "notes.md").write_text("Not a source.")
    (tmp_path / "notes.md.metadata.yaml").write_text("id: notes\npath: notes.md\nartifact_type: md\n")

    def no_browser(sources):
        raise AssertionError(f"a static refusal must not load in the browser: {sources}")

    [result] = checker.check_sources([tmp_path], browser=no_browser)
    assert (result["path"], result["rule"], result["passed"]) == (str(webrtc), "source_webrtc", False)
    text, metadata = _metadata(webrtc)
    assert STAMP not in metadata and text.startswith("# Authored note") and "deliverable: null" in text


def test_browser_findings_refuse_and_only_a_clean_source_is_stamped(tmp_path):
    clean = _material(tmp_path, DASHBOARD)
    network = _material(tmp_path, FIXTURES / "network.html")
    throws = _material(tmp_path, FIXTURES / "throws.html", stamp="0" * 64)
    findings = {network: ["blocked connect-src https://telemetry.example/collect"], throws: []}
    errors = {throws: ["Uncaught TypeError"]}

    def browser(sources):
        return [{"path": str(path), "network": findings.get(path, []), "errors": errors.get(path, [])}
                for path, _ in sources]

    results = {Path(result["path"]): result for result in checker.check_sources([tmp_path], browser=browser)}
    assert {path: result["rule"] for path, result in results.items()} == {
        clean: None, network: "source_network", throws: "source_script_error"}
    assert results[network]["detail"] == findings[network]
    text, metadata = _metadata(clean)
    check_source_stamp(clean.read_text(encoding="utf-8"), metadata)
    assert text.count(STAMP) == 1 and text.startswith("# Authored note")
    assert STAMP not in _metadata(throws)[1] and STAMP not in _metadata(network)[1]


def test_the_stamp_belongs_to_the_bytes_the_browser_checked(tmp_path):
    clean = _material(tmp_path, DASHBOARD)
    edited = _material(tmp_path, FIXTURES / "network.html", stamp="0" * 64)
    seen = {}

    def browser(sources):
        for path, content in sources:
            seen[path] = content
        edited.write_text(edited.read_text() + "<!-- edited during the check -->")
        return [{"path": str(path), "network": [], "errors": []} for path, _ in sources]

    results = {Path(result["path"]): result for result in checker.check_sources([tmp_path], browser=browser)}
    assert seen == {clean: DASHBOARD.read_text(), edited: (FIXTURES / "network.html").read_text()}
    assert results[clean]["passed"] and not results[edited]["passed"]
    assert results[edited]["detail"] == ["the file changed during the check; run the check again"]
    assert STAMP not in _metadata(edited)[1]


def test_a_source_without_a_script_is_stamped_statically_and_one_onclick_needs_the_browser(tmp_path):
    from app.content.source_html_rules import SourceHTMLValidationError

    email = API_ROOT / "fixtures/source_html_v1/fwd-q3-west-from-dana.html"
    # One event handler; the data block lets it pass the static checks.
    onclick_body = email.read_text().replace("<h1>", '<h1 onclick="void 0">', 1).replace(
        "</body>", '<script type="application/json" data-source-data="none">{}</script></body>', 1)
    (tmp_path / "scripted").mkdir()
    (tmp_path / "scripted" / "onclick.html").write_text(onclick_body)
    scriptless, onclick = _material(tmp_path, email), _material(tmp_path, tmp_path / "scripted" / "onclick.html")
    loaded = []

    def browser(sources):
        loaded.extend(path for path, _ in sources)
        return [{"path": str(path), "network": [], "errors": []} for path, _ in sources]

    results = checker.check_sources([scriptless, onclick], browser=browser)
    assert loaded == [onclick] and all(result["passed"] for result in results)
    check_source_stamp(scriptless.read_text(), _metadata(scriptless)[1])
    # API pack validation needs no stored stamp for the scriptless source, and refuses the onclick one without it.
    check_source_stamp(scriptless.read_text(), {})
    with pytest.raises(SourceHTMLValidationError) as refused:
        check_source_stamp(onclick_body, {})
    assert refused.value.rule == "source_unchecked"


def test_an_aborted_browser_run_leaves_every_source_unstamped(tmp_path):
    static = _material(tmp_path, FIXTURES / "webrtc.html", stamp="0" * 64)
    unchecked = _material(tmp_path, DASHBOARD)
    checker.write_stamp(unchecked.with_name(unchecked.name + ".metadata.yaml"), "ab" * 32)

    def crashed(sources):
        raise RuntimeError("headless check failed (exit 1): browser closed")

    with pytest.raises(RuntimeError, match="browser closed"):
        checker.check_sources([tmp_path], browser=crashed)
    assert STAMP not in _metadata(static)[1] and STAMP not in _metadata(unchecked)[1]


def test_a_failed_stamp_write_leaves_the_metadata_whole(tmp_path, monkeypatch):
    metadata = tmp_path / "source.html.metadata.yaml"
    metadata.write_text("{id: source, content_mode: source_html_v1}\n")
    with pytest.raises(ValueError, match="top-level"):
        checker.write_stamp(metadata, "a" * 64)
    block = tmp_path / "block.html.metadata.yaml"
    block.write_text("id: block\ncontent_mode: source_html_v1\n")

    def interrupted(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(checker.os, "replace", interrupted)
    with pytest.raises(OSError, match="disk full"):
        checker.write_stamp(block, "a" * 64)
    assert metadata.read_text() == "{id: source, content_mode: source_html_v1}\n"
    assert block.read_text() == "id: block\ncontent_mode: source_html_v1\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == [block.name, metadata.name]


BROWSER_READY = shutil.which("node") is not None and (checker.APP_ROOT / "node_modules/@playwright/test").is_dir()


@pytest.mark.skipif(not BROWSER_READY, reason="headless check needs node and apps/app npm dependencies")
@pytest.mark.parametrize("profile", ["document", "email"])
def test_headless_check_accepts_profiled_sources(tmp_path, profile):
    if profile == "email":
        content = (API_ROOT / "fixtures/source_html_v1/schedule-email.html").read_text(encoding="utf-8")
    else:
        content = ('<!DOCTYPE html><html lang="en" data-profile="document"><head><meta charset="utf-8">'
                   '<title>Document</title></head><body><main><h1>Title</h1><p>Body.</p></main></body></html>')
    # Scriptless sources normally skip the browser; exercise both profile branches directly.
    path = tmp_path / f"{profile}.html"
    assert checker.run_browser([(path, content)]) == [{"path": str(path), "network": [], "errors": []}]


@pytest.mark.skipif(not BROWSER_READY, reason="headless check needs node and apps/app npm dependencies")
def test_headless_check_refuses_network_navigation_and_uncaught_errors(tmp_path):
    names = ("network", "relative", "navigation", "throws", "light-init", "dark-init", "webrtc")
    sources = {name: _material(tmp_path, FIXTURES / f"{name}.html") for name in names}
    sources["dashboard"] = _material(tmp_path, DASHBOARD)
    results = {Path(result["path"]): result for result in checker.check_sources([tmp_path])}
    assert {name: results[path]["rule"] for name, path in sources.items()} == {
        "network": "source_network", "relative": "source_network", "navigation": "source_network",
        "throws": "source_script_error", "light-init": "source_script_error", "dark-init": "source_script_error",
        "webrtc": "source_webrtc", "dashboard": None}
    assert results[sources["network"]]["detail"] == ["blocked connect-src https://telemetry.example/collect?r=1.42"]
    # A relative URL resolves against the app-like parent, as in the app.
    assert results[sources["relative"]]["detail"] == [
        "blocked connect-src https://app.source-check.invalid/collect?r=1.42"]
    assert "request https://example.com/next" in results[sources["navigation"]]["detail"]
    # Each initial theme loads once; a failure in one names it.
    for theme in ("light", "dark"):
        [error] = results[sources[f"{theme}-init"]]["detail"]
        assert error.startswith(f"{theme}: Uncaught TypeError")
    check_source_stamp(DASHBOARD.read_text(encoding="utf-8"), _metadata(sources["dashboard"])[1])
