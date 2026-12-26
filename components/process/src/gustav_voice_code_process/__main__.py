"""Entry points: no argument starts the process, "download" only downloads the models."""
import sys


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "download":
        from .start import download_main
        return download_main()
    from .start import main as start_main
    return start_main()


sys.exit(main())
