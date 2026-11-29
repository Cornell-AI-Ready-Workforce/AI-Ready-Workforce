import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

import pytest

from scripts.prompt_lab import report


FIXTURE = Path(__file__).parent / "fixtures" / "prompt_lab" / "report_run"
CASE_IDS = ["assistant-02", "assistant-03", "assistant-01"]
DETAIL = "detail must be an object of code names on a run with a failure code"
@pytest.fixture
def run_dir(tmp_path):
    return shutil.copytree(FIXTURE, tmp_path / "report_run")


def _payload(page: str) -> dict:
    return json.loads(re.search(r'<script type="application/json" id="lab-data">(.*?)</script>', page, re.S)[1])


def _row(page: str, case_id: str) -> str:
    return re.search(rf'<article class="case" data-case="{re.escape(case_id)}">.*?</article>', page, re.S)[0]


def _rewrite(path: Path, change) -> None:
    value = json.loads(path.read_text())
    change(value)
    path.write_text(json.dumps(value))


@pytest.fixture
def temp_files(monkeypatch):
    """Each (fd, path) pair the writer's mkstemp returns."""
    opened = []
    mkstemp = tempfile.mkstemp

    def spy(*args, **kwargs):
        opened.append(mkstemp(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(tempfile, "mkstemp", spy)
    return opened


def _closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


def test_render_writes_a_private_page_with_every_case(run_dir):
    path = report.render(run_dir)

    assert path == run_dir / "review.html"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    page = path.read_text(encoding="utf-8")
    assert [case["id"] for case in _payload(page)["cases"]] == CASE_IDS
    assert all(f'data-case="{case_id}"' in page for case_id in CASE_IDS)
    assert '<span class="badge hand">hand-written</span>' in _row(page, "assistant-03")
    assert all("turn replay on recorded history" in _row(page, case_id) for case_id in CASE_IDS)


def test_page_escapes_text_and_the_payload_cannot_close_its_script(run_dir):
    page = report.render(run_dir).read_text(encoding="utf-8")

    assert page.count("<script") == 2 and page.count("</script>") == 2
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in _row(page, "assistant-02")
    assert "Edit: the second message asks for &lt;b&gt;totals&lt;/b&gt;." in page
    assert _payload(page)["judgments"]["assistant-02"]["note"] == "Shorter. </script><script>alert(2)</script>"


def test_the_settings_line_and_the_long_text_preview_are_escaped(run_dir):
    _rewrite(
        run_dir / "results/assistant-02/production-1.json",
        lambda value: value["calls"][0]["settings"].update(reasoning_effort="<script>alert(4)</script>"),
    )
    _rewrite(
        run_dir / "results/assistant-01/production-1.json",
        lambda value: value["output"].update(rationale="<script>alert(5)</script>" + " x" * 120),
    )

    page = report.render(run_dir).read_text(encoding="utf-8")

    assert page.count("<script") == 2
    assert "reasoning_effort &quot;&lt;script&gt;alert(4)&lt;/script&gt;&quot; · " in _row(page, "assistant-02")
    assert '<details class="long"><summary>&quot;&lt;script&gt;alert(5)&lt;/script&gt; x x' in _row(
        page, "assistant-01"
    )


def test_dry_run_call_labels_are_escaped(run_dir):
    markup = {"model_served": "<b>served</b>", "wire_model": "<script>alert(3)</script>"}
    _rewrite(run_dir / "results/assistant-01/production-1.json", lambda value: value["calls"][0].update(markup))

    page = report.render(run_dir).read_text(encoding="utf-8")

    assert page.count("<script") == 2 and "<b>served" not in page
    label = "(served &lt;b&gt;served&lt;/b&gt;) (wire &lt;script&gt;alert(3)&lt;/script&gt;)"
    assert f"<li><code>assistant_turn</code> · dry run {label} · 0 ms" in _row(page, "assistant-01")


@pytest.mark.parametrize(
    ("name", "change", "message"),
    [
        ("results/assistant-02/proposed-1.json", lambda value: value.update(detail={"module": "app"}), DETAIL),
        ("results/assistant-03/proposed-1.json", lambda value: value.update(detail=["module"]), DETAIL),
        ("results/assistant-03/proposed-1.json", lambda value: value.update(detail={"module": "two words"}), DETAIL),
        ("results/assistant-03/proposed-1.json", lambda value: value.update(detail={"bad key": "app"}), DETAIL),
        ("results/assistant-03/proposed-1.json", lambda value: value.update(detail={"attempts": 2}), DETAIL),
    ],
)
def test_render_rejects_a_run_folder_off_the_contract(run_dir, name, change, message):
    _rewrite(run_dir / name, change)

    with pytest.raises(ValueError, match=re.escape(f"{name}: {message}")):
        report.render(run_dir)


def test_import_judgments_writes_a_private_copy_that_prefills_the_page(run_dir, tmp_path):
    value = {
        "run_id": "report_run",
        "judgments": {
            "assistant-02": {"verdict": "worse", "label": "bad", "note": "Lost the line."},
            "assistant-03": {"verdict": "unsure", "label": None, "note": ""},
            "assistant-01": {"verdict": None, "label": "good", "note": "Reads the sheet."},
        },
    }
    source = tmp_path / "download.json"
    source.write_text(json.dumps(value))

    target = report.import_judgments(run_dir, source)

    assert target == run_dir / "judgments.json"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text()) == value
    assert _payload(report.render(run_dir).read_text(encoding="utf-8"))["judgments"] == value["judgments"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('{"run_id": "other_run", "judgments": {}}', "run_id: run_id_mismatch"),
        (
            '{"run_id": "report_run", "judgments": {"assistant-09": {"verdict": "same", "label": null, "note": ""}}}',
            "judgments: unknown_case_id",
        ),
        (
            '{"run_id": "report_run", "judgments": {"assistant-02": {"verdict": "fine", "label": null, "note": ""}}}',
            "judgments.assistant-02.verdict: unknown_verdict",
        ),
        ('{"run_id": "report_run", "judgments": ', "not valid JSON"),
    ],
)
def test_import_judgments_rejects_an_invalid_file_and_keeps_the_old_one(run_dir, tmp_path, body, message):
    source = tmp_path / "download.json"
    source.write_text(body)

    with pytest.raises(ValueError, match=re.escape(f"download.json: {message}")) as error:
        report.import_judgments(run_dir, source)
    assert not any(value in str(error.value) for value in ("other_run", "assistant-09", "fine"))
    assert (run_dir / "judgments.json").read_text() == (FIXTURE / "judgments.json").read_text()


@pytest.mark.parametrize(
    ("failure", "error"), [("encode", UnicodeEncodeError), ("fsync", OSError), ("replace", OSError)]
)
def test_a_failed_write_keeps_the_old_judgments(run_dir, tmp_path, monkeypatch, temp_files, failure, error):
    # The download holds a lone surrogate as a JSON escape; the writer cannot encode it as UTF-8.
    note = "\ud800" if failure == "encode" else ""
    source = tmp_path / "download.json"
    judgment = {"verdict": "same", "label": None, "note": note}
    source.write_text(json.dumps({"run_id": "report_run", "judgments": {"assistant-03": judgment}}))
    names = sorted(path.name for path in run_dir.iterdir())

    def fail(*args):
        raise OSError("disk full")

    if failure != "encode":
        monkeypatch.setattr(os, failure, fail)
    with pytest.raises(error):
        report.import_judgments(run_dir, source)

    assert [_closed(fd) for fd, _ in temp_files] == [True]
    assert (run_dir / "judgments.json").read_text() == (FIXTURE / "judgments.json").read_text()
    assert sorted(path.name for path in run_dir.iterdir()) == names


def test_the_writer_replaces_the_target_with_a_closed_0600_file_from_the_same_folder(run_dir, monkeypatch, temp_files):
    seen = []
    replace = os.replace

    def spy(source, target):
        seen.append((Path(source).parent, stat.S_IMODE(os.stat(source).st_mode), _closed(temp_files[-1][0])))
        replace(source, target)

    monkeypatch.setattr(os, "replace", spy)
    report.render(run_dir)

    assert seen == [(run_dir, 0o600, True)]
