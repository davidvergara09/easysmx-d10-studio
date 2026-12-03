"""Entrypoint for EasySMX D10 configurator GUI (--demo simulated hardware supported)."""

from __future__ import annotations

import argparse
import pathlib
import sys
from typing import Optional


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="d10_configurator",
        description="EasySMX D10 Studio (Configurador USB/HID en modo D-Input)",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Arrancar en modo simulación sin mando físico ni llamadas HID Win32.",
    )
    parser.add_argument(
        "--demo-fail-after",
        type=int,
        default=None,
        metavar="N",
        help="En modo --demo, simular desconexión en el paquete de escritura N.",
    )
    parser.add_argument(
        "--apply-profile",
        default=None,
        metavar="PERFIL",
        help="Activar un perfil guardado (id o nombre) sin abrir la ventana y salir (accesos directos).",
    )
    args = parser.parse_args(argv)
    if args.demo_fail_after is not None and args.demo_fail_after < 1:
        parser.error("--demo-fail-after debe ser >= 1")
    if args.apply_profile is not None and args.demo:
        parser.error("--apply-profile no se puede combinar con --demo")
    return args


def main(argv: Optional[list[str]] = None) -> int:
    root = pathlib.Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.apply_profile is not None:
        from d10_configurator.quickapply import run_apply_profile

        return run_apply_profile(args.apply_profile)

    from d10_configurator.desktop import launch_studio_app

    return launch_studio_app(
        demo=args.demo,
        demo_fail_after=args.demo_fail_after,
    )


if __name__ == "__main__":
    raise SystemExit(main())
