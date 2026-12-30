"""Detached per-brew worker entrypoint for non-blocking `brew start --background` / MCP `brew_start`.

Spawned on demand per brew (no resident daemon). Holds the single BLE connection across:
  8100 handshake -> 8102/8104/8001 arm -> 8002 execute -> live watch (with stop-file polling)
  -> 40512 settle -> BrewSummary & SVG/PNG card generation -> clean disconnect.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from ..config import load_config
from ..domain.errors import ErrorCode, XBarError
from ..domain.models import BrewDecisionRecord
from . import brew_service


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


async def _run_job(job_path: Path) -> None:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    ready_file = Path(job["ready_file"])
    cfg = load_config()
    signaled = False

    def _on_started(payload: dict[str, Any]) -> None:
        nonlocal signaled
        if not signaled:
            signaled = True
            _atomic_write_json(ready_file, {"ok": True, "data": payload})

    raw_decision = job.get("decision")
    decision = BrewDecisionRecord.model_validate(raw_decision) if raw_decision else None

    try:
        await brew_service._run_brew_start_in_process(
            cfg,
            job["raw_recipe"],
            cli_transport=job.get("transport"),
            address=job.get("address"),
            auto_switch_pro=job.get("auto_switch_pro"),
            post_brew_mode=job.get("post_brew_mode"),
            watch_s=float(job.get("watch_s", 0.0)),
            scenario=job.get("scenario"),
            replay_trace=Path(job["replay_trace"]) if job.get("replay_trace") else None,
            record_trace=Path(job["record_trace"]) if job.get("record_trace") else None,
            save_journal=bool(job.get("save_journal", True)),
            force_again=bool(job.get("force_again", False)),
            ice_ready=bool(job.get("ice_ready", False)),
            decision=decision,
            card_copy=job.get("card_copy"),
            export_png=bool(job.get("export_png", True)),
            lang=job.get("lang"),
            on_started=_on_started,
            initiated_at_wall=job.get("initiated_at_wall"),
        )
    except XBarError as exc:
        if not signaled:
            _atomic_write_json(
                ready_file,
                {"ok": False, "error": exc.to_dict(), "exit_code": int(exc.exit_code)},
            )
    except Exception as exc:
        if not signaled:
            _atomic_write_json(
                ready_file,
                {
                    "ok": False,
                    "error": {
                        "code": ErrorCode.E_INTERNAL.value,
                        "message": str(exc),
                        "retryable": False,
                    },
                    "exit_code": 10,
                },
            )
    finally:
        with contextlib.suppress(OSError):
            job_path.unlink()


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        raise SystemExit(2)
    asyncio.run(_run_job(Path(args[0])))


if __name__ == "__main__":
    main()
