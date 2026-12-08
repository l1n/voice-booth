"""Machine-readable progress for Booth.app (enabled with BOOTH_PROGRESS=1).

Each update is one stdout line: @@progress {"stage", "step", "steps", "frac", "detail"}.
A command declares its stages with plan(); stage() moves to one, report() updates it.
"""
import json, os, sys, time

ON = os.environ.get("BOOTH_PROGRESS") == "1"
_s = {"plan": [], "stage": "", "detail": "", "last": 0.0, "frac": 0.0}


def plan(stages):
    """Declare the stages of this run (only the outermost command's plan counts)."""
    if not _s["plan"]:
        _s["plan"] = list(stages)


def planned(name):
    return name in _s["plan"]


def stage(name, detail=""):
    if name not in _s["plan"]:
        _s["plan"].append(name)
    _s.update(stage=name, detail=detail, frac=0.0)
    _emit(force=True)


def report(frac, detail=None):
    _s["frac"] = max(0.0, min(1.0, float(frac)))
    if detail is not None:
        _s["detail"] = detail
    _emit()


def sub(lo, hi):
    """A callback mapping 0..1 onto [lo, hi] of the current stage."""
    return lambda f, detail=None: report(lo + (hi - lo) * max(0.0, min(1.0, f)), detail)


def _emit(force=False):
    if not ON:
        return
    now = time.time()
    if not force and now - _s["last"] < 0.2 and _s["frac"] < 1.0:
        return
    _s["last"] = now
    step = _s["plan"].index(_s["stage"]) + 1 if _s["stage"] in _s["plan"] else 0
    sys.stdout.write("@@progress " + json.dumps({
        "stage": _s["stage"], "step": step, "steps": len(_s["plan"]),
        "frac": round(_s["frac"], 3), "detail": _s["detail"]}) + "\n")
    sys.stdout.flush()
