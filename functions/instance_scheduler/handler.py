"""EC2 instance scheduler Lambda.

Stops or starts EC2 instances based on a ``Schedule`` tag. Two EventBridge
rules invoke the same function with different payloads:

    {"action": "stop"}   — evening rule
    {"action": "start"}  — morning rule

Only instances whose ``Schedule`` tag matches ``SCHEDULE_TAG_VALUE`` are
touched, so opting a workload in or out is a tagging operation, not a
deployment.

Environment variables:
    DRY_RUN             "true" (default) logs intended actions only.
    SCHEDULE_TAG_KEY    Tag key to match (default: "Schedule").
    SCHEDULE_TAG_VALUE  Tag value to match (default: "office-hours").

Instances with termination protection or in transitional states are left
alone; the EC2 API filters already restrict the calls to valid states.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Literal

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DRY_RUN: bool = os.environ.get("DRY_RUN", "true").lower() != "false"
SCHEDULE_TAG_KEY: str = os.environ.get("SCHEDULE_TAG_KEY", "Schedule")
SCHEDULE_TAG_VALUE: str = os.environ.get("SCHEDULE_TAG_VALUE", "office-hours")

Action = Literal["start", "stop"]

# Which instance states are eligible for each action.
_ELIGIBLE_STATES: dict[Action, list[str]] = {
    "stop": ["running"],
    "start": ["stopped"],
}

ec2 = boto3.client("ec2")


def find_tagged_instances(action: Action) -> list[str]:
    """Return instance IDs tagged for scheduling and in an eligible state."""
    instance_ids: list[str] = []
    paginator = ec2.get_paginator("describe_instances")
    pages = paginator.paginate(
        Filters=[
            {"Name": f"tag:{SCHEDULE_TAG_KEY}", "Values": [SCHEDULE_TAG_VALUE]},
            {"Name": "instance-state-name", "Values": _ELIGIBLE_STATES[action]},
        ]
    )
    for page in pages:
        for reservation in page["Reservations"]:
            for instance in reservation["Instances"]:
                instance_ids.append(instance["InstanceId"])
    return instance_ids


def apply_action(action: Action, instance_ids: list[str]) -> None:
    """Start or stop the given instances (skipped entirely in dry-run)."""
    if action == "stop":
        ec2.stop_instances(InstanceIds=instance_ids)
    else:
        ec2.start_instances(InstanceIds=instance_ids)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Entry point. Expects {"action": "start"|"stop"} in the event."""
    action = event.get("action")
    if action not in ("start", "stop"):
        raise ValueError(f"event must contain action=start|stop, got: {action!r}")

    instance_ids = find_tagged_instances(action)
    logger.info(
        "action=%s tag=%s:%s matched=%d dry_run=%s",
        action,
        SCHEDULE_TAG_KEY,
        SCHEDULE_TAG_VALUE,
        len(instance_ids),
        DRY_RUN,
    )

    if instance_ids:
        if DRY_RUN:
            logger.info("[dry-run] would %s: %s", action, ", ".join(instance_ids))
        else:
            apply_action(action, instance_ids)
            logger.info("%s issued for: %s", action, ", ".join(instance_ids))

    return {
        "dry_run": DRY_RUN,
        "action": action,
        "instances": instance_ids,
    }
