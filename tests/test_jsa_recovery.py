"""Exercise the one-off JSA recovery path without network or repository data writes."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests
from openpyxl import load_workbook

from ingest import jsa
from ingest import run as runmod
from ingest.common import sha256
from ingest.registry import Registry, load

FIX = Path(__file__).parent / "fixtures"
IVI_URL = (
    "https://www.jobsandskills.gov.au/sites/default/files/2026-12/"
    "internet_vacancies_anzsco4_occupations_states_and_territories_-_november_2026.xlsx"
)
EXPOSURE_URL = (
    "https://www.jobsandskills.gov.au/sites/default/files/2025-09/jsa_gen_ai_interactive_table_data_pack_20250903.xlsx"
)
IVI_FILE = FIX / "ivi_anzsco4_small.xlsx"
EXPOSURE_FILE = FIX / "jsa_exposure_small.xlsx"


@pytest.fixture
def recovery_env(tmp_path, monkeypatch):
    original = load()
    reg = Registry(
        original.sources,
        [e for e in original.series if e["series_id"] == jsa.ivi_series_id("0", "AUST")],
    )
    sess = Mock(spec=requests.Session)
    monkeypatch.setattr(runmod, "load", lambda: reg)
    monkeypatch.setattr(runmod, "DATA", tmp_path)
    monkeypatch.setattr(runmod, "utcnow", lambda: pd.Timestamp("2026-03-17T01:00:00Z").to_pydatetime())
    monkeypatch.setattr(runmod, "session", lambda: sess)
    return reg, runmod.Paths(tmp_path), sess


def cli(source, url, period, file=None):
    return [
        "--only",
        source,
        "--jsa-workbook-url",
        url,
        "--jsa-expected-period",
        period,
        *(["--jsa-workbook-file", str(file)] if file is not None else []),
    ]


def test_local_recovery_through_cli_and_archive(recovery_env):
    _, paths, sess = recovery_env
    assert runmod.main(cli("jsa_ivi", IVI_URL, "2026-02", IVI_FILE)) == 0
    sess.get.assert_not_called()
    result = json.loads(paths.status.read_text())["sources"]["jsa_ivi"]
    assert (result["status"], result["latest_period"]) == ("ok", "2026-02-28")
    rows = pd.read_parquet(paths.observations / "jsa_ivi.parquet")
    assert rows["period_end"].max() == pd.Timestamp("2026-02-28")
    assert rows["period_start"].max() == pd.Timestamp("2025-12-01")
    meta = next((paths.raw / "jsa_ivi").glob("*.source.json"))
    original = next((paths.raw / "jsa_ivi").glob("*.xlsx"))
    record = json.loads(meta.read_text())
    assert record["source_url"] == IVI_URL
    assert record["input_mode"] == "local_copy"
    assert record["expected_period"] == "2026-02"
    assert record["workbook_sha256"] == sha256(original.read_bytes()) == sha256(IVI_FILE.read_bytes())
    assert record["ingested_at"].endswith("+00:00")


def test_exposure_direct_override_never_fetches_landing_page(recovery_env):
    _, paths, sess = recovery_env
    sess.get.return_value = Mock(status_code=200, content=EXPOSURE_FILE.read_bytes())
    assert runmod.main(cli("jsa_exposure", EXPOSURE_URL, "2025-09-03")) == 0
    sess.get.assert_called_once_with(EXPOSURE_URL, timeout=(15, 90), allow_redirects=False)
    data = pd.read_parquet(paths.exposure)
    assert set(data["score_version"]) == {"jsa_genai_capacity_20250903"}
    assert set(data["published_at"]) == {pd.Timestamp("2025-09-03")}


@pytest.mark.parametrize("problem", ["bad-month", "html", "wrong-sheet", "blank-latest", "duplicate"])
def test_bad_override_keeps_last_good(tmp_path, recovery_env, problem):
    _, paths, _ = recovery_env
    assert runmod.main(cli("jsa_ivi", IVI_URL, "2026-02", IVI_FILE)) == 0
    current = paths.observations / "jsa_ivi.parquet"
    before = current.read_bytes()
    archives = sorted((paths.raw / "jsa_ivi").iterdir())
    wb = load_workbook(IVI_FILE)
    sheet = wb[jsa.IVI4_SHEET]
    if problem == "wrong-sheet":
        sheet.title = "Seasonally adjusted"
    elif problem in {"blank-latest", "duplicate"}:
        total = next(row for row in sheet.iter_rows() if str(row[0].value) in {"0", "0.0"} and row[2].value == "AUST")
        if problem == "blank-latest":
            total[-1].value = None
        else:
            sheet.append([c.value for c in total])
    bad = tmp_path / "bad.xlsx"
    if problem == "html":
        bad.write_bytes(b"<html>not a workbook</html>")
    else:
        wb.save(bad)
    target = "2026-11" if problem == "bad-month" else "2026-02"
    assert runmod.main(cli("jsa_ivi", IVI_URL, target, bad)) == 1
    result = json.loads(paths.status.read_text())["sources"]["jsa_ivi"]
    assert (result["status"], result["latest_period"]) == ("validation_failed", "2026-02-28")
    assert current.read_bytes() == before
    assert sorted((paths.raw / "jsa_ivi").iterdir()) == archives


@pytest.mark.parametrize("status", [302, 403])
def test_direct_override_rejects_redirect_or_http_failure(recovery_env, status):
    _, paths, sess = recovery_env
    response = Mock(status_code=status)
    if status == 403:
        response.raise_for_status.side_effect = requests.HTTPError("403 Forbidden")
    sess.get.return_value = response
    assert runmod.main(cli("jsa_ivi", IVI_URL, "2026-11")) == 1
    sess.get.assert_called_once_with(IVI_URL, timeout=(15, 90), allow_redirects=False)
    assert not paths.observations.exists()
    assert not paths.raw.exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--jsa-workbook-url", IVI_URL],
        cli("jsa_ivi", IVI_URL.replace("www.jobsandskills.gov.au", "example.org"), "2026-11"),
        cli("jsa_ivi", EXPOSURE_URL, "2026-11"),
        cli("jsa_exposure", EXPOSURE_URL, "2025-10-03"),
        cli("jsa_ivi", IVI_URL, "2026-13"),
    ],
)
def test_bad_override_arguments_fail_before_fetch(recovery_env, args):
    _, paths, sess = recovery_env
    with pytest.raises(SystemExit) as error:
        runmod.main(args)
    assert error.value.code == 2
    sess.get.assert_not_called()
    assert not paths.status.exists()


def test_discovery_still_default(recovery_env):
    reg, paths, sess = recovery_env
    sess.get.side_effect = [
        Mock(content=f'<a href="{IVI_URL}">IVI workbook</a>'.encode()),
        Mock(content=IVI_FILE.read_bytes()),
    ]
    result = runmod.run(["jsa_ivi"], paths=paths, reg=reg, today=date(2026, 3, 17))
    assert result["sources"]["jsa_ivi"]["latest_period"] == "2026-02-28"
    assert [c.args[0] for c in sess.get.call_args_list] == [jsa.IVI_LANDING, IVI_URL]
    assert not list((paths.raw / "jsa_ivi").glob("*.source.json"))
