# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "stepped_shaft"
# revision = "1.0.0"
# ///
import marimo

app = marimo.App()


# ---- datum & layout ----
# 轴自身局部坐标：轴线 = +Z，轴颈(配合段)底面在 z = 0，向 +Z 依次生长：
#   z in [0, journal_len]                       轴颈 journal_d  （装入轴套内孔）
#   z in [journal_len, journal_len+shoulder_len] 轴肩 shoulder_d （轴向定位台阶）
#   z in [.., ..+tail_len]                       尾端 tail_d
@app.cell
def _():
    import simplecadapi as scad
    import simplecadapi.ql as ql

    return scad, ql


@app.cell
def _():
    journal_d = 20.0
    return (journal_d,)


@app.cell
def _():
    journal_len = 60.0
    return (journal_len,)


@app.cell
def _():
    shoulder_d = 28.0
    return (shoulder_d,)


@app.cell
def _():
    shoulder_len = 18.0
    return (shoulder_len,)


@app.cell
def _():
    tail_d = 16.0
    return (tail_d,)


@app.cell
def _():
    tail_len = 20.0
    return (tail_len,)


@app.cell
def _():
    chamfer_ratio = 0.08
    return (chamfer_ratio,)


@app.cell
def _(scad, journal_d, journal_len, shoulder_d, shoulder_len, tail_d, tail_len):
    # ---- feature: journal-cylinder (base) ----
    journal = scad.make_cylinder_rsolid(
        radius=journal_d / 2.0, height=journal_len, bottom_face_center=(0.0, 0.0, 0.0)
    )

    # ---- feature: shoulder-cylinder (additive, 0.5mm overlap for robust union) ----
    overlap = 0.5
    shoulder = scad.make_cylinder_rsolid(
        radius=shoulder_d / 2.0,
        height=shoulder_len + overlap,
        bottom_face_center=(0.0, 0.0, journal_len - overlap),
    )

    # ---- feature: tail-cylinder (additive) ----
    tail_z0 = journal_len + shoulder_len - overlap
    tail = scad.make_cylinder_rsolid(
        radius=tail_d / 2.0, height=tail_len + overlap, bottom_face_center=(0.0, 0.0, tail_z0)
    )

    body = scad.union_rsolid(journal, shoulder, tail)
    total_len = journal_len + shoulder_len + tail_len
    return body, total_len, journal_d, shoulder_d, tail_d


@app.cell
def _(scad, ql, body, total_len, journal_d, tail_d, chamfer_ratio):
    # ---- feature: end-chamfers (detail, last) ----
    edges = ql.edges().resolve(body)
    bottom_edges = [e for e in edges if abs(e.get_center().z) < 1e-4]
    top_edges = [e for e in edges if abs(e.get_center().z - total_len) < 1e-4]

    solid = body
    if bottom_edges:
        solid = scad.chamfer_rsolid(solid, bottom_edges, journal_d / 2.0 * chamfer_ratio)
    if top_edges:
        e2 = [
            e
            for e in ql.edges().resolve(solid)
            if abs(e.get_center().z - total_len) < 1e-4
        ]
        solid = scad.chamfer_rsolid(solid, e2, tail_d / 2.0 * chamfer_ratio)
    return (solid,)


@app.cell
def _(scad, solid):
    part = scad.set_body_appearance_rpart(
        scad.make_part_rpart("stepped_shaft", solid, name="台阶轴"),
        color=(0.72, 0.75, 0.80),
        name="台阶轴",
    )
    return (part,)


if __name__ == "__main__":
    app.run()
