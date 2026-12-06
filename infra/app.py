"""CDK entry point. `pnpm synth` runs it through the CDK CLI; it needs no AWS credentials.
cdk.json starts it with plain `python3`; it re-execs itself under the repo's .venv."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "infra"), str(ROOT / "tools"), str(ROOT / "backend")]

from repo_venv import ensure_venv  # noqa: E402

ensure_venv()

from aws_cdk import App  # noqa: E402

from stack import TratoSeguroStack  # noqa: E402

app = App()
TratoSeguroStack(app, "TratoSeguro", demo_hour_ms=int(os.environ.get("DEMO_HOUR_MS", "3600000")))
app.synth()
