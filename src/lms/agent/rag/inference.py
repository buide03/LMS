"""Process-wide admission and CPU thread configuration for RAG models."""

from functools import cache
from threading import BoundedSemaphore, Lock

from lms.core.config import get_settings

model_slots = BoundedSemaphore(get_settings().rag_max_concurrency)
_torch_lock = Lock()


@cache
def _configure_torch() -> None:
    import torch

    torch.set_num_threads(get_settings().rag_torch_num_threads)


def configure_cpu_threads() -> None:
    """Set PyTorch's process-wide thread count before the first CPU forward."""
    with _torch_lock:
        _configure_torch()
