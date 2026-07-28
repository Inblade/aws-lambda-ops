"""Daily AWS cost report Lambda.

Pulls yesterday's unblended cost from Cost Explorer, grouped by service,
and posts a compact summary to a Slack incoming webhook.

Environment variables:
    SLACK_WEBHOOK_URL  Slack incoming webhook. Required unless DRY_RUN=true.
    DRY_RUN            "true" (default) logs the message instead of posting.
    TOP_N              How many services to list individually (default: 8).
    COST_THRESHOLD_USD Optional: prefix the message with a warning emoji
                       when the daily total exceeds this value (default: 0,
                       disabled).

Cost Explorer must be enabled in the account, and the function needs the
``ce:GetCostAndUsage`` permission (see template.yaml).
"""

from __future__ import annotations

import json
import logging
import os
import urllib.request
from datetime import date, timedelta
from typing import Any

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DRY_RUN: bool = os.environ.get("DRY_RUN", "true").lower() != "false"
SLACK_WEBHOOK_URL: str = os.environ.get("SLACK_WEBHOOK_URL", "")
TOP_N: int = int(os.environ.get("TOP_N", "8"))
COST_THRESHOLD_USD: float = float(os.environ.get("COST_THRESHOLD_USD", "0"))

# Cost Explorer is only available in us-east-1.
ce = boto3.client("ce", region_name="us-east-1")


def get_daily_costs(day: date) -> list[tuple[str, float]]:
    """Return (service, cost_usd) pairs for ``day``, sorted descending."""
    response = ce.get_cost_and_usage(
        TimePeriod={
            "Start": day.isoformat(),
            "End": (day + timedelta(days=1)).isoformat(),
        },
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    costs: list[tuple[str, float]] = []
    for result in response["ResultsByTime"]:
        for group in result["Groups"]:
            amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
            if amount >= 0.01:  # ignore sub-cent noise
                costs.append((group["Keys"][0], amount))
    costs.sort(key=lambda item: item[1], reverse=True)
    return costs


def build_message(day: date, costs: list[tuple[str, float]]) -> str:
    """Format a Slack-friendly plain-text summary."""
    total = sum(amount for _, amount in costs)
    header = f"AWS daily spend for {day.isoformat()}: ${total:,.2f}"
    if COST_THRESHOLD_USD and total > COST_THRESHOLD_USD:
        header = f":warning: {header} (threshold ${COST_THRESHOLD_USD:,.2f})"

    lines = [header, ""]
    for service, amount in costs[:TOP_N]:
        lines.append(f"  {amount:>10,.2f}  {service}")
    rest = costs[TOP_N:]
    if rest:
        lines.append(f"  {sum(a for _, a in rest):>10,.2f}  ({len(rest)} other services)")
    return "\n".join(lines)


def post_to_slack(text: str) -> None:
    """POST a text payload to the configured Slack webhook."""
    payload = json.dumps({"text": text}).encode("utf-8")
    request = urllib.request.Request(
        SLACK_WEBHOOK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        logger.info("Slack responded with HTTP %s", response.status)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point. Reports yesterday's spend."""
    yesterday = date.today() - timedelta(days=1)
    costs = get_daily_costs(yesterday)
    message = build_message(yesterday, costs)

    if DRY_RUN:
        logger.info("[dry-run] would post to Slack:\n%s", message)
    else:
        if not SLACK_WEBHOOK_URL:
            raise RuntimeError("SLACK_WEBHOOK_URL is required when DRY_RUN=false")
        post_to_slack(message)

    return {
        "dry_run": DRY_RUN,
        "date": yesterday.isoformat(),
        "total_usd": round(sum(amount for _, amount in costs), 2),
        "services": len(costs),
    }
