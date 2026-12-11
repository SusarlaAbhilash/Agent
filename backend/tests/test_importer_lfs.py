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
