"""Independently verify delivered CAD session artifacts, standalone rebuild, and STEP reopen consistency."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from simplecadapi.inspect.brep import inspect_step_rbrepinspection

from cadagent.config import PROJECT_ROOT


def audit_session_dir(session_dir: Path) -> dict[str, Any]:
    """Verify latest valid version in ``session_dir`` via standalone ``model.py`` rebuild and STEP re-inspection."""
    sdir = session_dir.resolve()
    meta = json.loads((sdir / "meta.json").read_text(encoding="utf-8")) if (sdir / "meta.json").is_file() else {}
    ver_dirs = sorted(
        [p for p in sdir.glob("v*") if p.is_dir() and p.name[1:].isdigit()],
        key=lambda p: int(p.name[1:]),
    )
    if not ver_dirs:
        return {"session": sdir.name, "ok": False, "error": "no version directories found"}

    chosen = ver_dirs[-1]
    for vd in reversed(ver_dirs):
        val_p = vd / "validation.json"
        if val_p.is_file() and json.loads(val_p.read_text(encoding="utf-8")).get("passed"):
            chosen = vd
            break

    val = json.loads((chosen / "validation.json").read_text(encoding="utf-8")) if (chosen / "validation.json").is_file() else {}
    metrics = json.loads((chosen / "metrics.json").read_text(encoding="utf-8")) if (chosen / "metrics.json").is_file() else {}
    plan = json.loads((chosen / "plan.json").read_text(encoding="utf-8")) if (chosen / "plan.json").is_file() else {}
    orig_step = chosen / "model.step"
    model_py = chosen / "model.py"
    if not orig_step.is_file() or not model_py.is_file():
        return {"session": sdir.name, "version": chosen.name, "ok": False, "error": "missing model.step or model.py"}

    orig_insp = inspect_step_rbrepinspection(str(orig_step))
    standalone_ok = False
    vol_diff_pct = 100.0
    bbox_diff_mm = 999.0
    rebuild_err = ""

    with tempfile.TemporaryDirectory(prefix="cad_audit_", ignore_cleanup_errors=True) as tmp:
        td = Path(tmp)
        shutil.copy2(model_py, td / "model.py")
        if (chosen / "workspace").is_dir():
            shutil.copytree(chosen / "workspace", td / "workspace")
        # For standalone-capable model.py files, run with empty PYTHONPATH to prove zero cadagent dependency.
        model_text = model_py.read_text(encoding="utf-8", errors="replace")
        is_standalone = "except ImportError:" in model_text
        sub_env = {**dict(os.environ), "PYTHONPATH": "" if is_standalone else str(PROJECT_ROOT)}
        proc = subprocess.run(
            [sys.executable, "-s", "model.py"],
            cwd=td,
            env=sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        rebuilt_step = td / "model.step"
        if proc.returncode == 0 and rebuilt_step.is_file() and rebuilt_step.stat().st_size > 0:
            re_insp = inspect_step_rbrepinspection(str(rebuilt_step))
            vol_diff_pct = abs(float(re_insp.volume) - float(orig_insp.volume)) / max(1e-6, float(orig_insp.volume)) * 100.0
            bbox_diff_mm = max(
                abs(float(a) - float(b))
                for a, b in zip(re_insp.bounding_box, orig_insp.bounding_box)
            )
            standalone_ok = bool(re_insp.valid) and vol_diff_pct <= 0.5 and bbox_diff_mm <= 0.1
        else:
            rebuild_err = (proc.stderr or proc.stdout or f"rc={proc.returncode}")[-400:]

    brep = metrics.get("brep_features") or {}
    return {
        "session": sdir.name,
        "part": plan.get("part") or "",
        "version": chosen.name,
        "validation_passed": bool(val.get("passed")),
        "runtime_ms": val.get("runtime_ms"),
        "sca_version": ((meta.get("versions") or {}).get("simplecadapi") or ""),
        "sca_invocation": meta.get("sca_invocation") or {},
        "token_usage": meta.get("token_usage") or {},
        "volume": round(float(orig_insp.volume), 2),
        "bbox": [round(float(x), 3) for x in orig_insp.bounding_box],
        "through_hole_count": brep.get("through_hole_count"),
        "blind_hole_count": brep.get("blind_hole_count"),
        "standalone_rebuild_ok": standalone_ok,
        "vol_diff_pct": round(vol_diff_pct, 5),
        "bbox_diff_mm": round(bbox_diff_mm, 5),
        "rebuild_err": rebuild_err,
        "ok": bool(val.get("passed")) and standalone_ok,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify standalone model.py rebuild & STEP inspection.")
    parser.add_argument("sessions", nargs="+", help="Session directory paths (e.g. runs/s_xxx)")
    parser.add_argument("--out", default="", help="Optional Markdown report path")
    args = parser.parse_args()

    results = [audit_session_dir(Path(p)) for p in args.sessions]
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if args.out:
        lines = [
            "# 交付物独立重开与 B-Rep 复测报告",
            "",
            "| 会话 | 零件 | 版本 | 校验 | 独立重建 | 体积偏差 | 包围盒偏差 | 通孔/盲孔 | SCA 版本 | 总 Token |",
            "|---|---|---|:---:|:---:|---:|---:|---|---|---:|",
        ]
        for r in results:
            tok = (r.get("token_usage") or {}).get("total_tokens", 0)
            holes = f"{r.get('through_hole_count', '-')}/{r.get('blind_hole_count', '-')}"
            lines.append(
                f"| `{r.get('session')}` | {r.get('part', '')} | {r.get('version', '')} | "
                f"{'✅' if r.get('validation_passed') else '❌'} | {'✅' if r.get('standalone_rebuild_ok') else '❌'} | "
                f"{r.get('vol_diff_pct', '-')}% | {r.get('bbox_diff_mm', '-')} mm | {holes} | "
                f"{r.get('sca_version', '')} | {tok} |"
            )
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
