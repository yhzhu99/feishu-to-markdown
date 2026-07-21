#!/usr/bin/env python3
"""Run the Feishu-to-Markdown exporter without installing the Python package."""

from feishu_to_markdown.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
