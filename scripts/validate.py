#!/usr/bin/env python3
"""Validate config/news-feeds.json, bot/worker.js contracts, and workflows."""

from __future__ import annotations

import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from validators.common import (  # noqa: E402,F401
    DEFAULT_ROOT as ROOT,
    ValidationError,
    read_json,
    rel_label,
    require,
    section_inputs,
    workflow_choice_options,
)
from validators.news import validate_news_feeds as _validate_news_feeds  # noqa: E402


def validate_news_feeds(news_feeds_path: Path | None = None) -> None:
    _validate_news_feeds(news_feeds_path, root=ROOT)


def validate_bot_worker(root: Path | None = None) -> None:
    base = root or ROOT
    worker = base / "bot" / "worker.js"
    require(worker.is_file(), "bot/worker.js must exist")
    wrangler = base / "bot" / "wrangler.toml"
    require(wrangler.is_file(), "bot/wrangler.toml must exist")
    text = worker.read_text(encoding="utf-8")
    for const_name in ("DEVICES", "AOSP_SOURCES", "MANAGERS", "BUILD_WORKFLOW_NAMES", "HEALTH_WORKFLOW_NAMES", "STATS_WORKFLOW_NAMES"):
        require(
            re.search(rf"const\s+{const_name}\s*=", text) is not None,
            f"bot/worker.js is missing {const_name}",
        )
    require("telegramRepoFromEnv" in text, "bot/worker.js must export telegramRepoFromEnv")
    require("workflowTargetRepo" in text, "bot/worker.js must export workflowTargetRepo")


def validate() -> list[str]:
    validate_news_feeds(ROOT / "config" / "news-feeds.json")
    validate_bot_worker(ROOT)
    deploy_wf = ROOT / ".github" / "workflows" / "deploy-bot.yml"
    require(deploy_wf.is_file(), ".github/workflows/deploy-bot.yml must exist")
    news_wf = ROOT / ".github" / "workflows" / "news-feed.yml"
    require(news_wf.is_file(), ".github/workflows/news-feed.yml must exist")
    promote_app_wf = ROOT / ".github" / "workflows" / "promote-kernelab.yml"
    require(promote_app_wf.is_file(), ".github/workflows/promote-kernelab.yml must exist")
    return [
        "config/news-feeds.json",
        "bot/worker.js",
        "bot/wrangler.toml",
        ".github/workflows/deploy-bot.yml",
        ".github/workflows/news-feed.yml",
        ".github/workflows/promote-kernelab.yml",
    ]


def main() -> None:
    try:
        checked = validate()
    except ValidationError as exc:
        print(f"VALIDATION ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"Validated {len(checked)} component(s) cleanly.")


if __name__ == "__main__":
    main()
