"""Bayān Studio: transcribe and translate recorded Islamic lectures."""

import os
from pathlib import Path

ROOT = Path(os.environ.get("BAYAN_HOME") or Path(__file__).resolve().parents[1])
DATA = ROOT / "data"
MODELS = ROOT / "models"
DATASETS = Path(__file__).resolve().parents[1] / "datasets"
