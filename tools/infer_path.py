"""Suggest monthly Report Workbench placeholders without opening the file."""

import argparse
import os
import re
import subprocess
import sys
from calendar import monthrange
from datetime import date

YEAR = r"(?:19|20)[0-9]{2}"
SEP = r"[-._ /\\]?"
# Match whole numeric runs, longest first. Consume existing expressions intact.
TOKEN = re.compile(
    r"(?P<expression>\{\{.*?\}\})|(?<!\d)(?:"
    rf"(?P<ymd>{YEAR}(?P<ymd_sep>{SEP})[0-9]{{2}}(?P=ymd_sep)[0-9]{{2}})|"
    rf"(?P<year_last>[0-9]{{2}}(?P<suffix_sep>{SEP})[0-9]{{2}}(?P=suffix_sep){YEAR})|"
    rf"(?P<ym>{YEAR}(?P<ym_sep>{SEP})[0-9]{{2}})|"
    rf"(?P<year>{YEAR}))(?!\d)"
)


def candidates(token: re.Match[str]) -> list[tuple[date, str]]:
    """Keep both readings of a year-last date until we know the report month."""
    digits = re.sub(r"\D", "", token[0])
    if token.lastgroup == "year_last":
        left, right, year = int(digits[:2]), int(digits[2:4]), int(digits[4:])
        readings = [(left, right, "MM DD YYYY"), (right, left, "DD MM YYYY")]
        separator = token["suffix_sep"]
    else:
        year = int(digits[:4])
        month = int(digits[4:6] or 1)
        day = int(digits[6:] or 1)
        pattern = {4: "YYYY", 6: "YYYY MM", 8: "YYYY MM DD"}[len(digits)]
        readings = [(month, day, pattern)]
        separator = token["ymd_sep"] or token["ym_sep"] or ""
    results = []
    for month, day, pattern in readings:
        try:
            value = date(year, month, day)
        except ValueError:
            continue
        results.append((value, pattern.replace(" ", separator)))
    return results


def boundary(day: date) -> str | None:
    """Prefer calendar boundaries when they also fall on a weekday."""
    first = day.replace(day=1)
    last = day.replace(day=monthrange(day.year, day.month)[1])
    if day == first:
        return "calendar_start"
    if day == last:
        return "calendar_end"
    if first.weekday() >= 5 and day.day == 1 + (7 - first.weekday()):
        return "business_start"
    if day.day == last.day - max(0, last.weekday() - 4):
        return "business_end"
    return None


def placeholder(offset: int, rule: str, fmt: str) -> str:
    period = "reporting_period"
    if offset:
        sign = "+" if offset > 0 else "-"
        period = f"({period} {sign} {abs(offset)}M)"
    # Keep directory separators literal, including unsupported backslashes.
    return "".join(
        part if part in ("/", "\\") else f"{{{{ {period}.{rule}:{part} }}}}"
        for part in re.split(r"([/\\])", fmt)
    )


def infer_period(known: list[tuple[date, str]], *, years_only: bool) -> date | None:
    """Prefer explicit month boundaries to month folders and standalone years."""
    boundaries = [day for day, fmt in known if "DD" in fmt and boundary(day)]
    months = [day for day, fmt in known if "MM" in fmt and "DD" not in fmt]
    if boundaries or months:
        return max(boundaries or months)
    if years_only and len(set(known)) == 1:
        return known[0][0]
    return None


def infer_path(path: str, period: date | None = None) -> tuple[str, list[str]]:
    """Return a suggested template and separate notes for the person reviewing it."""
    matches = list(TOKEN.finditer(path))
    tokens = [(m, candidates(m)) for m in matches if m.lastgroup != "expression"]
    known = [options[0] for _, options in tokens if len(options) == 1]
    if period is None:
        period = infer_period(
            known, years_only=all(m.lastgroup == "year" for m in matches)
        )

    # A value like 31-01-2026 also establishes the order for 01-01-2026.
    orders = {fmt[:2] for _, fmt in known if "DD" in fmt and fmt.endswith("YYYY")}
    notes = []
    parts = []
    pos = 0
    for match, options in tokens:
        if not options:
            notes.append(f"Left invalid date {match[0]} unchanged.")
            continue
        if len(options) > 1:
            if len(orders) == 1:
                options = [opt for opt in options if opt[1][:2] in orders]
            elif period:
                options = [
                    opt
                    for opt in options
                    if opt[0].replace(day=1) == period.replace(day=1)
                ]
            if len(options) != 1:
                notes.append(
                    f"Left ambiguous date {match[0]} unchanged. Check --period YYYY-MM."
                )
                continue
        day, fmt = options[0]
        rule = boundary(day) if "DD" in fmt else "calendar_end"
        if not rule or not period or (fmt == "YYYY" and day.year != period.year):
            notes.append(f"Left {match[0]} unchanged.")
            continue
        offset = (
            (day.year - period.year) * 12 + day.month - period.month
            if "MM" in fmt
            else 0
        )
        if offset:
            notes.append(
                f"Using {period:%Y-%m} as the report month for {match[0]} ({offset:+d}M)."
            )
        parts.extend((path[pos : match.start()], placeholder(offset, rule, fmt)))
        pos = match.end()
    parts.append(path[pos:])
    return "".join(parts), notes


def parse_period(value: str) -> date:
    try:
        return date.fromisoformat(value + "-01")
    except ValueError:
        raise argparse.ArgumentTypeError(
            "expected a report month like 2026-10"
        ) from None


def unquote_path(path: str) -> str:
    """Explorer's Copy as path surrounds the filename with double quotes."""
    return path[1:-1] if path.startswith('"') and path.endswith('"') else path


def copy_template(template: str) -> None:
    clip = os.path.join(os.environ["SystemRoot"], "System32", "clip.exe")
    subprocess.run([clip], input=template.encode("utf-16-le"), check=True, timeout=5)


def show_template(path: str, period: date | None) -> str:
    template, notes = infer_path(path, period)
    for note in notes:
        print(note, file=sys.stderr)
    print(template)
    return template


def interactive(period: date | None, *, copy: bool) -> None:
    print("Paste a path and press Enter. Type exit to finish.")
    if copy:
        print("Suggestions will replace your clipboard. Use --no-copy to disable.")
    try:
        while True:
            line = input("Path > ").strip()
            if line.lower() in {"exit", "quit"}:
                return
            path = unquote_path(line)
            if not path:
                continue
            template = show_template(path, period)
            if template == path:
                print("No changes suggested.")
            elif copy:
                try:
                    copy_template(template)
                except (OSError, subprocess.SubprocessError):
                    print(
                        "Could not copy to clipboard. Copy the result above.",
                        file=sys.stderr,
                    )
                else:
                    print("Copied to clipboard.")
    except (EOFError, KeyboardInterrupt):
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        nargs="?",
        help="sample path or text (default: prompt or read piped input)",
    )
    parser.add_argument(
        "--no-copy",
        action="store_true",
        help="disable automatic clipboard updates in the Windows prompt",
    )
    parser.add_argument(
        "--period",
        type=parse_period,
        metavar="YYYY-MM",
        help="override the inferred reporting month",
    )
    args = parser.parse_args()
    path = args.path
    if path is None:
        if sys.stdin.isatty():
            interactive(
                args.period,
                copy=sys.platform == "win32"
                and sys.stdout.isatty()
                and not args.no_copy,
            )
            return
        path = unquote_path(sys.stdin.read().rstrip("\r\n"))
    if not path or "\n" in path or "\r" in path:
        parser.error("expected a single non-empty line")
    show_template(path, args.period)


if __name__ == "__main__":
    main()
