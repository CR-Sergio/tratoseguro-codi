"""CDK entry point. `pnpm synth` runs it through the CDK CLI; it needs no AWS credentials."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from aws_cdk import App

from stack import TratoSeguroStack

app = App()
TratoSeguroStack(app, "TratoSeguro", demo_hour_ms=int(os.environ.get("DEMO_HOUR_MS", "3600000")))
app.synth()
