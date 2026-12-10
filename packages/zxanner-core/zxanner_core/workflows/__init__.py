"""Ways of working that take more than one scan of one page.

Each needs certain capabilities and is offered only where a device has them. All of them see a device
through `ScannerBackend`'s neutral terms alone.
"""

from zxanner_core.workflows.catalogue import WorkflowInfo, workflows
from zxanner_core.workflows.duplex import DuplexCountMismatch, finish_duplex, interleave
from zxanner_core.workflows.multipass import PassesDiffer, combine
from zxanner_core.workflows.photos import Photo, find_photos, split_photos
from zxanner_core.workflows.preview import preview_request, split_jobs

__all__ = [
    "DuplexCountMismatch",
    "PassesDiffer",
    "Photo",
    "WorkflowInfo",
    "combine",
    "find_photos",
    "finish_duplex",
    "interleave",
    "preview_request",
    "split_jobs",
    "split_photos",
    "workflows",
]
