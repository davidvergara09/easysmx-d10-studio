"""Entry point for EasySMX D10 Studio desktop application."""

from __future__ import annotations

import pathlib
import sys


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    force_tk = "--tk" in sys.argv[1:]
    from d10_configurator.desktop import launch_studio_app

    return launch_studio_app(force_tk=force_tk)


if __name__ == "__main__":
    raise SystemExit(main())
