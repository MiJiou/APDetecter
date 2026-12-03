from __future__ import annotations

from ..config import Config
from .base import Adapter


def make_adapter(cfg: Config) -> Adapter:
    if cfg.target == "obs":
        from .obs import OBSAdapter

        return OBSAdapter(cfg.obs)
    from .vmix import VMixAdapter

    return VMixAdapter(cfg.vmix)
