# Jarvis Python Workflow

This example adds a Python implementation of the RSS digest flow with:

- bucketed feed weighting (venture 50%)
- local markdown archives
- optional Slack send
- automatic static-site rebuild + git commit + push after send

## Files

- `rss_digest.py` — Python digest pipeline
- `feeds.json` — weighted feed/source config

## Notes

This is an example implementation contributed from Jarvis's setup.
It complements the shell-based `digest.sh` flow in this repo.
