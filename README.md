# aws-lambda-ops

Scheduled operations automation on AWS Lambda (Python 3.12 + boto3), packaged
with AWS SAM. These are reference implementations of automation I have run in
production environments, generalized for reuse. **Every function defaults to
dry-run** — nothing is deleted, stopped, or posted until you flip the switch.

## What's inside

| Function | Purpose | Schedule |
|---|---|---|
| `ebs_snapshot_cleanup` | Deletes EBS snapshots older than the retention window. Skips snapshots tagged `Retain=<anything>` and snapshots backing registered AMIs. | Daily 03:15 UTC |
| `cost_report` | Yesterday's spend from Cost Explorer, grouped by service, posted to a Slack webhook. Optional daily threshold warning. | Daily 07:00 UTC |
| `instance_scheduler` | Starts/stops EC2 instances tagged `Schedule=office-hours`. Opting workloads in/out is a tagging operation. | Mon–Fri 06:00 / 19:00 UTC |

## Structure

```
.
├── template.yaml                          # SAM template: functions, IAM, EventBridge schedules
├── functions/
│   ├── ebs_snapshot_cleanup/handler.py
│   ├── cost_report/handler.py
│   └── instance_scheduler/handler.py
├── LICENSE
└── README.md
```

## Usage

Requires the [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
and credentials with permission to create Lambda functions, IAM roles, and
EventBridge rules.

```bash
sam build
sam deploy --guided \
  --parameter-overrides \
    DryRun=true \
    RetentionDays=30 \
    ScheduleTagValue=office-hours
```

Run in dry-run for a few days and review CloudWatch Logs — each function logs
exactly what it *would* do. When the output matches expectations:

```bash
sam deploy --parameter-overrides \
    DryRun=false \
    SlackWebhookUrl=https://hooks.slack.com/services/XXX/YYY/ZZZ
```

Invoke ad hoc without waiting for the schedule:

```bash
aws lambda invoke --function-name ops-instance-scheduler \
  --payload '{"action": "stop"}' --cli-binary-format raw-in-base64-out /dev/stdout
```

## Notes

- IAM policies in the template are scoped to the API calls each function
  makes; tighten `Resource` further with tags/ARNs if your account layout
  allows it.
- Cost Explorer must be enabled once per account (Billing console) before
  `cost_report` can query it; the API is only served from `us-east-1`.
- The snapshot cleanup treats AMI-backed snapshots as untouchable — deleting
  them silently breaks the AMI.

## License

MIT — see [LICENSE](LICENSE).
