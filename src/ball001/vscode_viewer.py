"""Send a CadQuery assembly to the OCP CAD Viewer VS Code extension.

The viewer is https://github.com/bernhard-42/vscode-ocp-cad-viewer
Opening a script that imports ``ocp_vscode`` starts it. ``show`` only
delivers a model when that viewer is already listening.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

_UNSET = object()

VIEWER_REPOSITORY = "https://github.com/bernhard-42/vscode-ocp-cad-viewer"
VIEWER_HELP = (
    "No OCP CAD Viewer is listening. Open this file in VS Code with the "
    "OCP CAD Viewer extension installed so the viewer starts, then run it again.\n"
    f"{VIEWER_REPOSITORY}"
)


def show_model(
    show: Callable[..., Any],
    assembly: Any,
    *,
    port: int | None | object = _UNSET,
    port_is_open: bool | object = _UNSET,
) -> bool:
    """Show ``assembly`` when a viewer is listening.

    ``port`` and ``port_is_open`` override discovery. They exist so a test can
    describe a closed viewer without starting one.
    """

    if port is _UNSET or port_is_open is _UNSET:
        from ocp_vscode import get_port, port_check

        discovered = get_port()
        port = int(discovered) if discovered else None
        port_is_open = port is not None and port_check(port)
    if not port or not port_is_open:
        print(VIEWER_HELP, file=sys.stderr)
        return False
    show(assembly, render_edges=False)
    return True
