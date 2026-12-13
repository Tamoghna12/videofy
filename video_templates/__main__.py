"""Enable ``python -m video_templates`` invocation."""

from __future__ import annotations

from .app.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
