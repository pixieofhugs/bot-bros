"""bros <command> [args]"""

import sys

from bros import (
    audit,
    board,
    check,
    comments,
    guard,
    issue,
    merge,
    prbody,
    ratchet,
    reap,
    scrub,
    stack,
)

COMMANDS = {
    "audit": audit.main,
    "board": board.main,
    "check": check.main,
    "comments": comments.main,
    "guard": guard.main,
    "issue": issue.main,
    "merge": merge.main,
    "pr-body": prbody.main,
    "ratchet": ratchet.main,
    "reap": reap.main,
    "scrub": scrub.main,
    "stack": stack.main,
}


def main() -> None:
    name, *args = sys.argv[1:] or ["--help"]
    if name not in COMMANDS:
        print(f"usage: bros {{{','.join(COMMANDS)}}} [args]", file=sys.stderr)
        sys.exit(0 if name in ("-h", "--help") else 2)
    sys.exit(COMMANDS[name](args))
