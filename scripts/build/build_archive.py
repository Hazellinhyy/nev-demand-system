"""可选重建步骤。使用公开 GitHub 历史分支 ZIP 和临时本地索引，重做教师表历史交叉检查。"""

import argparse
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from scripts.paths import RECHECKS
from backend.teacher_schema import archive_directory, compact_archive
from backend.vault_reader import VAULT_REF, create_index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=RECHECKS / "archive")
    opts = parser.parse_args()
    with zipfile.ZipFile(opts.archive) as z:
        if z.comment.decode("ascii") != VAULT_REF:
            raise ValueError("请使用指定版本的 GitHub ZIP")
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "index.db"
        create_index(opts.archive, db)
        c = sqlite3.connect(db)
        try:
            compact_archive(c, opts.output)
            archive_directory(c, opts.output)
        finally:
            c.close()


if __name__ == "__main__":
    main()
