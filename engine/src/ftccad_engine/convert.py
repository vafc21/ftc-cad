"""The convert request: read a STEP once, keep a fast assembly copy, a 3D model and a report."""
from __future__ import annotations

import os
from collections.abc import Callable

from . import assembly


def convert(step: str, out_dir: str, stage: Callable[[str], None]) -> dict:
    """Write the assembly copy and model.glb into out_dir and return the report.

    stage(name) is called as each stage starts: "read", "save", "model". Raises assembly.ImportProblem.
    """
    stage("read")
    doc, units = assembly.read_step(step)
    stage("save")
    assembly.save_copy(doc, out_dir)  # before any meshing, so the copy has no triangles
    stage("model")
    assembly.write_glb(doc, os.path.join(out_dir, "model.glb"))
    return assembly.report(doc, units)
