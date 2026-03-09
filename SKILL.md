---
name: rss-digest
description: Use when setting up automated RSS/Atom feed digests, building news pipelines, or creating scheduled content summaries for Discord/Slack/email delivery. Covers feed fetching, keyword filtering, deduplication, LLM-powered curation, and cron-based delivery.
---

# RSS Digest Pipeline

## Overview

A lightweight, agent-operated RSS digest system. Bash script fetches feeds, Python filters by keywords, agent curates the best articles, and a cron job delivers daily digests to messaging channels.

No RSSHub, no Miniflux, no heavy dependencies. Just `curl`, `python3`, and an agent.

## Architecture

```
Feed URLs → curl fetch → XML parse → keyword filter → dedup → agent curation → channel delivery
```

Three layers:
1. **Don't miss** — script pulls from all sources
2. **Don't drift** — keywords keep it on-topic
3. **Don't bore** — agent picks what's actually worth reading

## Jarvis Python Variant

A Python-based variant is also available under `examples/jarvis-python/`.
It demonstrates:

- 50% venture/startup weighting
- post-send local archive writes
- optional static-site rebuild + git commit/push

Use it when you want a more opinionated workflow than the shell example.

## Quick Start

### 1. Create feed list

One URL per line in `feeds.txt`:
```
https://simonwillison.net/atom/everything/
https://techcrunch.com/category/artificial-intelligence/feed/
https://krebsonsecurity.com/feed/
```

Shared curated lists: https://github.com/LLAgentTest/shared-feeds

### 2. Create fetch script

See `digest.sh` in this skill directory. Core logic:
- Reads each URL from feed list
- `curl -sL --max-time 8` to fetch
- Inline Python parses RSS/Atom XML
- Matches against keyword regex
- Deduplicates via `seen_urls.txt` (keeps last 2000)
- Outputs markdown to `latest.md`

### 3. Set up cron job

Use OpenClaw cron with `agentTurn` payload:
```json
{
  "schedule": {"kind": "cron", "expr": "0 14 * * *", "tz": "UTC"},
  "payload": {
    "kind": "agentTurn",
    "message": "Run the RSS digest script (bash ~/rss/digest.sh 24), then read ~/rss/latest.md. Pick the 8-12 most interesting articles, write a concise digest, and post it to Discord channel [CHANNEL_ID]. Format: short intro, each article as linked title + one-line summary. Wrap URLs in <> to suppress embeds. Keep it punchy."
  },
  "sessionTarget": "isolated"
}
```

## Keyword Sets

### AI/ML
```
ai|artificial.intelligence|machine.learning|deep.learning|llm|gpt|claude|gemini|openai|anthropic|neural|transformer|diffusion|generative|chatbot|copilot|llama|mistral|model.training|fine.tun|rag|embedding|token|prompt|agentic|agent|reasoning|rlhf|alignment|safety|benchmark|inference
```

### VC/Startup
```
startup|founder|funding|seed|series.a|series.b|venture|vc|investor|product.market.fit|pmf|go.to.market|gtm|saas|acquisition|demo.day|y.combinator|portfolio
```

Match against: title + first 500 chars of description + first 500 chars of content.

## Feed Categories

| Category | Purpose | Example Sources |
|----------|---------|----------------|
| Tech depth | Independent blogs, high signal | Simon Willison, antirez, gwern |
| Industry | News speed, tool discovery | TechCrunch AI, Product Hunt AI |
| Security | Low frequency, high importance | Krebs, Troy Hunt, lcamtuf |
| VC/Startup | Capital flow, market direction | a16z, YC, First Round, Sequoia |

Adjust category ratios in your agent prompt (e.g., "50% VC, 25% tech, 15% industry, 10% security").

## Output Format

```markdown
### source-domain.com
- [Article Title](https://link)
- [Another Article](https://link)
```

Agent then rewrites into digest format with summaries.

## Deduplication

- `seen_urls.txt` — append new URLs after each run
- `tail -n 2000` to prevent unbounded growth
- Check before outputting: skip if URL already in seen file

## Common Mistakes

- **Too few sources** — 4 feeds won't generate daily content. Aim for 20-30+
- **Only official blogs** — Corporate blogs update slowly and read like PR. Mix in independent bloggers
- **No dedup** — Without `seen_urls.txt`, same articles repeat daily
- **Timeout too high** — Use `--max-time 8` on curl; dead feeds shouldn't block the pipeline
- **Giant seen file** — Cap at 2000 entries or it slows down
