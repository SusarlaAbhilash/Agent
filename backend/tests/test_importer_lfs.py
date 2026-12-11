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
