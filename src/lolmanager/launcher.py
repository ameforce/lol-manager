"""Dispatch before importing the automation stack (including OpenCV)."""

from __future__ import annotations

import logging
import sys


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if args:
        from lolmanager.cli.entrypoint import cli_main

        cli_main([arg for arg in args if arg != "--cli"])
        return

    from lolmanager.core.runtime_logging import (
        configure_runtime_logging,
        install_exception_logger,
    )

    configure_runtime_logging()
    install_exception_logger()
    from lolmanager.gui.app_gui import main as run_gui

    run_gui()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logging.getLogger("lolmanager").info("인터럽트 감지, 스크립트 종료.")
