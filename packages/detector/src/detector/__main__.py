"""Score one file and print the result as JSON: python -m detector PATH

The worker runs this in its own process, with no credentials in the
environment, because this is the only code that parses an upload.
"""

from __future__ import annotations

import json
import sys

from detector import detect_video


def main() -> int:
    try:
        result = detect_video(sys.argv[1])
    except Exception as exc:
        # The type only. The message can hold the file path.
        print(f"detector failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
