"""CLI for one deterministic exclusive-GPU forecast handoff."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .adapters import HttpRuntime, NvidiaSmiProbe
from .models import SupervisorConfig
from .supervisor import ExclusiveGpuSupervisor


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one exclusive GPU forecast handoff")
    parser.add_argument("--config", type=Path, required=True, help="JSON SupervisorConfig file")
    parser.add_argument(
        "--allow-interrupt",
        action="store_true",
        help="interrupt a busy or unknown LLM runtime instead of blocking",
    )
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="report GPU state and stop nothing",
    )
    return parser


def _preflight(config: SupervisorConfig) -> dict[str, object]:
    probe = NvidiaSmiProbe(config.gpu)
    snapshot = probe.snapshot()
    rows = probe.processes(gpu_uuid=snapshot.uuid)
    running = HttpRuntime(config.qwen).running()
    processes = [
        {
            "pid": row.pid,
            "process_name": row.process_name,
            "used_memory_mib": row.used_memory_mib,
        }
        for row in rows
    ]
    required_mib = sum(row.used_memory_mib or 0 for row in rows)
    return {
        "free_memory_mib": snapshot.memory_free_mib,
        "processes": processes,
        "llm_running": running,
        "required_mib": required_mib,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = SupervisorConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
    if args.preflight:
        payload = _preflight(config)
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    result = ExclusiveGpuSupervisor(config, allow_interrupt=args.allow_interrupt).run()
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
