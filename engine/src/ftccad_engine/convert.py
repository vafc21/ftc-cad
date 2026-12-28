"""The convert request: read a CAD file once, keep a fast assembly copy, a 3D model and a report."""
from __future__ import annotations

import os
from collections.abc import Callable

from . import assembly, meshes
from .kinds import MESHES
from .unpack import Source, open_source


def convert(file: str, out_dir: str, stage: Callable[[str], None]) -> dict:
    """Write the assembly copy and model.glb into out_dir and return the report.

    file: any file the user gave (kinds.NAMES, also in a zip); its content says what it is. stage(name) is called as
    each stage starts: "read", "save", "model". Raises assembly.ImportProblem.
    """
    stage("read")
    source = open_source(file, out_dir)
    if source.kind in MESHES:
        return {**_convert_mesh(source, out_dir, stage), "beside": source.beside}
    doc, units, units_from = assembly.read_solids(source.kind, source.path, source.unit)
    stage("save")
    assembly.save_copy(doc, out_dir)  # before any meshing, so the copy has no triangles
    stage("model")
    assembly.write_glb(doc, _model(out_dir))
    return {"kind": source.kind, "units_from": units_from, "mesh": None, "beside": source.beside, **assembly.report(doc, units)}


def _convert_mesh(source: Source, out_dir: str, stage: Callable[[str], None]) -> dict:
    """The copy of a mesh holds the bodies made of it, or nothing if it can't be one: export_robot then refuses it."""
    mesh = meshes.read_mesh(source.kind, source.path, source.unit)
    stage("save")
    bodies, left_out = meshes.bodies_of(mesh.parts)
    copy = assembly.new_document() if bodies is None else meshes.body_document(bodies)
    assembly.save_copy(copy, out_dir)
    stage("model")
    assembly.write_glb(meshes.document_of(mesh.parts, out_dir), _model(out_dir))
    report = meshes.report(mesh, sum(len(body.solids) for body in bodies or []), left_out)
    meshes.check_model(_model(out_dir), mesh, report["total_size"])
    return {"kind": source.kind, **report}


def _model(out_dir: str) -> str:
    return os.path.join(out_dir, "model.glb")
