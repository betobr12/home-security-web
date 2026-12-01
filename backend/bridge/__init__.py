"""Drop-in compatibility layer for VideoPlayTool.exe (/Cmd-WebLocalCtrl & /VideoPlay)."""

from .local_ctrl import create_bridge_router

__all__ = ["create_bridge_router"]
