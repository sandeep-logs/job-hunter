import sys


def _dependency_help(missing: str) -> str:
    return (
        f"\nThis Python ({sys.executable}) is missing the '{missing}' package.\n"
        "You are probably running the system Python instead of the project's\n"
        "virtual environment. Use the wrappers, which pick the right one:\n"
        "\n"
        "    python -m jobscraper run --dry-run    scrape and update Excel\n"
        "    python -m jobscraper apply --limit 5    open top 5 matches in browser\n"
        "\n"
        "On Windows, you can also use the .bat shortcuts or activate .venv first:\n"
        "\n"
        "    .\\.venv\\Scripts\\Activate.ps1   (Windows)\n"
        "    source .venv/bin/activate       (macOS/Linux)\n"
    )


try:
    from .cli import main
except ModuleNotFoundError as error:  # most often openpyxl, on system Python
    print(_dependency_help(error.name or "a required"), file=sys.stderr)
    raise SystemExit(1)

if __name__ == "__main__":
    raise SystemExit(main())
