# Recorded intent evaluation

`latest-live-40.json` records deployment `dpl_9VpRWNjtFFH7LtEY8USxqcj7JkoY`, before the later interface and group-chat changes. Its filename is retained for existing references. It does not mean all 40 cases were rerun after every commit.

The exercise handled all 40 supplied fixtures with 34 completed tasks, six catalogue-unavailable requests and zero observed constraint violations. Successful Gemini participation occurred in 34 cases. Seven final cases include fallback handling and the final records include nine fallback turns.

The complete exercise used the authorized ceiling of 200 provider HTTP attempts, including four additional checks. Times include deliberate pacing and exclude setup and direct REST verification. Reported cost estimates use returned usage and are not an invoice. Failed attempts may lack token usage.

The original fixtures remain under `twiggy_genie_v1/`. Organizer hidden tests were unavailable. Inspect `scripts/eval_intents.py --help` before consuming provider quota.
