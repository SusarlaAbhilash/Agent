from __future__ import annotations

import pytest

from app.data_pipeline.importer import inspect_historical_file


def test_inspection_rejects_git_lfs_pointer_instead_of_treating_it_as_csv(tmp_path):
    pointer = tmp_path / "large_options.csv"
    pointer.write_text(
        "version https://git-lfs.github.com/spec/v1\n"
        "oid sha256:0123456789abcdef\n"
        "size 586218742\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Git LFS pointer"):
        inspect_historical_file(pointer)


def test_import_filter_keeps_only_nifty_50_options():
    from app.data_pipeline.importer import _is_excluded_instrument
    from app.config import UNDERLYING_KEY

    assert _is_excluded_instrument(UNDERLYING_KEY, "NIFTY 50", None) is False
    assert _is_excluded_instrument("NSE_FO|123", "NIFTY 25800 CE 30 DEC 26", "CE") is False
    assert _is_excluded_instrument("NSE_FO|456", "BANKNIFTY 58000 CE 30 DEC 26", "CE") is True
    assert _is_excluded_instrument("NSE_FO|789", "NIFTY BANK 58000 PE", "PE") is True
    assert _is_excluded_instrument("NSE_FO|111", "RELIANCE 1500 CE", "CE") is True


def test_upload_classifier_keeps_candles_and_separates_manifest_mapping_and_report(tmp_path):
    from app.main import _classify_historical_uploads

    names = [
        "NIFTY_spot_1m.csv",
        "NIFTY_options_ATM10_1m.csv",
        "contract_manifest 1 min.csv",
        "daily_atm_mapping 1 min.csv",
        "run_summary 1 min.json",
        "NIFTY_fut_1m.csv",
    ]
    paths = [tmp_path / name for name in names]
    candles, manifest, mapping, ignored = _classify_historical_uploads(paths)

    assert {p.name for p in candles} == {"NIFTY_spot_1m.csv", "NIFTY_options_ATM10_1m.csv"}
    assert manifest is not None and manifest.name == "contract_manifest 1 min.csv"
    assert mapping is not None and mapping.name == "daily_atm_mapping 1 min.csv"
    assert set(ignored) == {"run_summary 1 min.json", "NIFTY_fut_1m.csv"}


def test_repository_report_maps_the_full_year_options_dataset():
    from app.main import _repository_historical_dataset

    dataset = _repository_historical_dataset()
    report = dataset["report_summary"]

    assert report is not None
    assert report["requested_period"] == {"start": "2025-11-26", "end": "2026-11-25"}
    assert report["options_coverage"]["trading_days_with_option_contracts"] == 247
    assert report["options_coverage"]["uncovered_trading_days"] == []
    assert report["candles"]["spot"] == 92320
    assert report["candles"]["options"] == 4080650
    assert report["contracts"]["planned"] == 3210
    assert report["contracts"]["with_candles"] == 3210
    assert report["failures"] == 0
