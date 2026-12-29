"""Stops a script that acts as soon as it runs when it's given an argument it doesn't know, --help included."""
import sys


def refuse_unknown(doc, *known, arguments=None):
    """Shows how to use the script, and exits 2, unless every argument is a known one. Call it before main()."""
    unknown = [argument for argument in (sys.argv[1:] if arguments is None else arguments) if argument not in known]
    if unknown:
        print(f"{doc.strip()}\n\nNothing was done. {'Options: ' + ', '.join(known) if known else 'It takes no arguments'}.", file=sys.stderr)
        raise SystemExit(0 if unknown[0] in ('--help', '-h') else 2)
