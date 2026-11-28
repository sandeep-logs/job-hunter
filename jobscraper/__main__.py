import sys


def _dependency_help(missing: str) -> str:
    return (
        f"\nThis Python ({sys.executable}) is missing the '{missing}' package.\n"
        "You are probably running the system Python instead of the project's\n"
        "virtual environment. Use the wrappers, which pick the right one:\n"
        "\n"
        "    .\\apply.bat --limit 3      prepare application forms\n"
        "    .\\run.bat                  scrape and update the tracker\n"
        "\n"
        "Or activate the environment first:\n"
        "\n"
        "    .\\.venv\\Scripts\\Activate.ps1\n"
        "    python -m jobscraper apply --limit 3\n"
    )


try:
    from .cli import main
except ModuleNotFoundError as error:  # most often openpyxl, on system Python
    print(_dependency_help(error.name or "a required"), file=sys.stderr)
    raise SystemExit(1)

if __name__ == "__main__":
    raise SystemExit(main())
