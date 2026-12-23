"""Device-controlled child entrypoint with explicit local Ray lifecycle."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def main() -> None:
    cpus, backend, device, *arguments = sys.argv[1:]
    import torch

    if device not in {"cpu", "gpu"} or len(os.sched_getaffinity(0)) != int(cpus):
        raise RuntimeError("managed affinity/device preflight failed")
    if device == "cpu" and torch.cuda.is_available():
        raise RuntimeError("managed CPU preflight failed")
    if device == "gpu" and (not torch.cuda.is_available() or torch.cuda.device_count() != 1):
        raise RuntimeError("managed CUDA preflight failed")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    from loto.optimization.nf_direct_cli import main as run

    sys.argv = ["nf_direct_cli", *arguments]
    if backend == "optuna":
        run()
    elif backend == "ray":
        import ray

        # Keep UNIX socket paths short; avoid attaching to a production cluster.
        with tempfile.TemporaryDirectory(prefix="nf-ray-", dir="/tmp") as temp:
            ray.init(address="local", num_cpus=int(cpus), num_gpus=int(device == "gpu"),
                     include_dashboard=False, object_store_memory=256 * 1024 * 1024,
                     _temp_dir=str(Path(temp)))
            try:
                run()
            finally:
                ray.shutdown()
    else:
        raise ValueError("unsupported backend")


if __name__ == "__main__":
    main()
