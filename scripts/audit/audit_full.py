"""默认用清洗主表复核。显式指定本地教师原表时，在临时目录单独复验首轮结果。"""

import argparse
import shutil
import tempfile
from pathlib import Path

from backend.domain.clean_specs import rebuild
from backend.domain.teacher_schema import BASE_DIR
from backend.verification.full_report import REPORT, report
from backend.verification.history_audit import archive_export, audit, crosswalk
from scripts.paths import RECHECKS, add_report_dir

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_report_dir(parser)
    parser.add_argument(
        "--original",
        type=Path,
        help="可选，仅用于首次核验的原始 CSV，需匹配原始文件摘要",
    )
    args = parser.parse_args()
    ref = args.original
    out = RECHECKS / ("reproduction" if ref else "full")
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp)
        audit(BASE_DIR, local, reference=ref)
        facts = crosswalk(local)
        archive_export(local)
        meta = rebuild(local)
        report(local, local / REPORT)
        shutil.copytree(local, out, dirs_exist_ok=True)
        if args.report_dir:
            args.report_dir.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(local / REPORT, args.report_dir / REPORT)
        print(facts["coverage"], meta["rows"], meta["sha256"], out)
