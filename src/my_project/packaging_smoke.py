"""Keep the installed bootstrap's package check usable with new releases."""

from report_workbench.packaging_smoke import main, run_smoke

__all__ = ["main", "run_smoke"]

if __name__ == "__main__":
    main()
