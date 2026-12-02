"""Reproduce a failing CI test scenario by injecting an idempotency regression in a temp copy."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    with tempfile.TemporaryDirectory() as tmpdir:
        copy_dir = Path(tmpdir) / "day-7-digital-wallet-ci"
        shutil.copytree(
            PROJECT_DIR,
            copy_dir,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache"),
        )

        ledger_path = copy_dir / "wallet" / "ledger.py"
        original = ledger_path.read_text(encoding="utf-8")
        broken_target = "existing = self._payments.get(clean_key)"
        if broken_target not in original:
            print("Expected idempotency check not found in wallet/ledger.py", file=sys.stderr)
            return 2

        # Simulate a buggy PR that disables idempotency replay lookup in pay()
        broken = original.replace(broken_target, "existing = None  # SIMULATED BUG: skip replay")
        ledger_path.write_text(broken, encoding="utf-8")

        print("=== Running pytest against broken idempotency implementation ===")
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "tests", "-v"],
            cwd=copy_dir,
            text=True,
        )
        print(f"=== pytest exited with code {result.returncode} (non-zero blocks PR merge) ===")
        return 0 if result.returncode != 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
