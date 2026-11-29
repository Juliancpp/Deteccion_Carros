import ast
from pathlib import Path


def test_clip_replay_accepts_force():
    tree = ast.parse(
        Path("scripts/validate_release_load.py").read_text()
    )

    replay = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
        and node.name == "Replay"
    )

    method = next(
        node for node in replay.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_advance_clip_lifecycle"
    )

    assert "force" in [
        arg.arg for arg in method.args.kwonlyargs
    ]

    calls = [
        node for node in ast.walk(method)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_advance_clip_lifecycle"
    ]

    assert len(calls) == 1

    assert any(
        kw.arg == "force"
        and isinstance(kw.value, ast.Name)
        and kw.value.id == "force"
        for kw in calls[0].keywords
    )
