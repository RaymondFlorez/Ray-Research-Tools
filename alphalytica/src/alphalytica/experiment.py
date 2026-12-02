"""Experiment manifests: what ran, on which bytes, with which code and configuration."""

from __future__ import annotations

import json
import platform
import subprocess
from datetime import datetime, timezone

from .paths import RESULTS, ROOT
from .provenance.store import load_manifest, sha256_file


def _git_rev() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return "unknown"


def _git_dirty() -> bool:
    try:
        return bool(subprocess.check_output(["git", "status", "--porcelain", "src"], cwd=ROOT, text=True).strip())
    except Exception:
        return True


def write_manifest(name: str, inputs: list[str], config: dict, outputs: list[str], seconds: float, **extra):
    import jax
    import numpy
    import numpyro
    import scipy

    raw = load_manifest()
    man = dict(
        experiment=name,
        finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        git_commit=_git_rev(), source_tree_dirty=_git_dirty(),
        python=platform.python_version(), platform=platform.platform(),
        packages=dict(numpy=numpy.__version__, scipy=scipy.__version__, jax=jax.__version__,
                      numpyro=numpyro.__version__),
        inputs={i: raw[i].sha256 if i in raw else "not in raw manifest" for i in inputs},
        config=config, seconds=round(seconds, 1),
        outputs={o: sha256_file(RESULTS / o) for o in outputs if (RESULTS / o).exists()},
        **extra,
    )
    (RESULTS / f"manifest_{name}.json").write_text(json.dumps(man, indent=2, default=str) + "\n")
    return man
