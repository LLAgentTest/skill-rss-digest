#!/usr/bin/env python3
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

ROOT = Path("/home/difanjia/.openclaw/rss-digest")
FEEDS_PATH = ROOT / "feeds.json"
STATE_PATH = ROOT / "state.json"
ARCHIVES_DIR = ROOT / "archives"
SITE_REPO = Path("/home/difanjia/.openclaw/rss-site-work")
SLACK_TARGET = "U0AC1L61QN5"
LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone.utc
USER_AGENT = "JarvisRSSDigest/1.0 (+OpenClaw)"
MAX_ITEMS_DEFAULT = 12
DEFAULT_BUCKET_TARGETS = {
    "venture": 0.50,
    "tech-depth": 0.25,
    "industry-tools": 0.17,
    "security": 0.08,
}
DEFAULT_BUCKET_LABELS = {
    "venture": "Venture / Startups",
    "tech-depth": "Tech Depth",
    "industry-tools": "Industry / Tools",
    "security": "Security",
}
DEFAULT_DIGEST_STRUCTURE = ["venture", "tech-depth", "industry-tools", "security"]
DEFAULT_MAX_PER_FEED = 2
DEFAULT_KEYWORD_BOOSTS = {
    "venture": [
        "startup", "funding", "seed", "series a", "series b", "vc", "venture",
        "founder", "go to market", "gtm", "pmf", "product market fit", "acquisition",
        "growth", "launch", "y combinator", "demo day", "benchmark", "saas",
    ],
    "tech-depth": [
        "architecture", "systems", "infra", "compiler", "database", "benchmark",
        "latency", "performance", "distributed", "open source", "protocol", "runtime",
    ],
    "industry-tools": [
        "tool", "workflow", "platform", "product", "release", "api", "sdk",
        "copilot", "automation", "stack", "framework", "integration",
    ],
    "security": [
        "security", "breach", "vulnerability", "cve", "exploit", "supply chain",
        "malware", "phishing", "incident", "zero day", "auth", "privacy",
    ],
}


@dataclass
class Item:
    feed_name: str
    category: str
    title: str
    link: str
    published_at: datetime | None
    item_id: str
    summary: str
    bucket: str
    bucket_label: str
    keywords: list[str]


@dataclass
class FeedConfig:
    name: str
    url: str
    category: str
    bucket: str
    bucket_label: str
    keywords: list[str]


@dataclass
class Config:
    feeds: list[FeedConfig]
    bucket_targets: dict[str, float]
    bucket_labels: dict[str, str]
    keyword_boosts: dict[str, list[str]]
    digest_structure: list[str]
    max_per_feed: int


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build/send Slack RSS digests")
    p.add_argument("--slot", choices=["morning", "evening", "custom"], default="custom")
    p.add_argument("--lookback-hours", type=float, default=None)
    p.add_argument("--max-items", type=int, default=MAX_ITEMS_DEFAULT)
    p.add_argument("--send", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-mark-sent", action="store_true")
    p.add_argument("--save-archive", action="store_true", help="write a markdown archive even when not sending")
    p.add_argument("--archive-dir", default=str(ARCHIVES_DIR), help="directory for markdown digest archives")
    p.add_argument("--no-site-publish", action="store_true", help="skip rebuilding/committing/pushing the static site after send")
    return p.parse_args()


def slot_lookback_hours(slot: str) -> float:
    if slot == "morning":
        return 15.0
    if slot == "evening":
        return 9.0
    return 24.0


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
    tmp.replace(path)


def load_config() -> Config:
    raw = load_json(FEEDS_PATH, [])
    if isinstance(raw, list):
        raw = {"feeds": raw}

    bucket_targets = dict(DEFAULT_BUCKET_TARGETS)
    bucket_targets.update(raw.get("bucket_targets", {}))

    bucket_labels = dict(DEFAULT_BUCKET_LABELS)
    bucket_labels.update(raw.get("bucket_labels", {}))

    keyword_boosts = {k: list(v) for k, v in DEFAULT_KEYWORD_BOOSTS.items()}
    for bucket, words in raw.get("keyword_boosts", {}).items():
        keyword_boosts[bucket] = list(words)

    digest_structure = list(raw.get("digest_structure", DEFAULT_DIGEST_STRUCTURE))
    max_per_feed = int(raw.get("max_per_feed", DEFAULT_MAX_PER_FEED))
    feeds: list[FeedConfig] = []
    for feed in raw.get("feeds", []):
        bucket = feed.get("bucket") or "tech-depth"
        feeds.append(
            FeedConfig(
                name=feed.get("name", "Unnamed Feed"),
                url=feed.get("url", ""),
                category=feed.get("category", bucket_labels.get(bucket, bucket.title())),
                bucket=bucket,
                bucket_label=feed.get("bucket_label", bucket_labels.get(bucket, bucket.title())),
                keywords=list(feed.get("keywords", [])),
            )
        )
    return Config(feeds, bucket_targets, bucket_labels, keyword_boosts, digest_structure, max_per_feed)


def fetch_url(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.1",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def strip_html(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def shorten(text: str, limit: int = 180) -> str:
    text = strip_html(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass
    for candidate in [value.replace("Z", "+00:00"), value]:
        try:
            dt = datetime.fromisoformat(candidate)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return None


def text_of(elem: ET.Element | None, tag: str) -> str:
    if elem is None:
        return ""
    child = elem.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse_feed(content: bytes, feed: FeedConfig) -> list[Item]:
    root = ET.fromstring(content)
    tag = root.tag.lower()
    items: list[Item] = []

    if tag.endswith("feed"):
        ns = "{http://www.w3.org/2005/Atom}"
        for entry in root.findall(f"{ns}entry"):
            title = text_of(entry, f"{ns}title")
            item_id = text_of(entry, f"{ns}id")
            summary = text_of(entry, f"{ns}summary") or text_of(entry, f"{ns}content")
            published_at = parse_date(text_of(entry, f"{ns}published") or text_of(entry, f"{ns}updated"))
            link = ""
            for link_el in entry.findall(f"{ns}link"):
                rel = (link_el.attrib.get("rel") or "alternate").lower()
                href = (link_el.attrib.get("href") or "").strip()
                if href and rel == "alternate":
                    link = href
                    break
                if href and not link:
                    link = href
            stable_id = item_id or link or title
            if title and stable_id:
                items.append(Item(feed.name, feed.category, title, link, published_at, stable_id, summary, feed.bucket, feed.bucket_label, feed.keywords))
        return items

    channel = root.find("channel")
    if channel is not None:
        for entry in channel.findall("item"):
            title = text_of(entry, "title")
            link = text_of(entry, "link")
            item_id = text_of(entry, "guid") or link or title
            summary = text_of(entry, "description")
            published_at = parse_date(text_of(entry, "pubDate"))
            if title and item_id:
                items.append(Item(feed.name, feed.category, title, link, published_at, item_id, summary, feed.bucket, feed.bucket_label, feed.keywords))
        return items

    return items


def canonical_id(item: Item) -> str:
    base = item.item_id or item.link or item.title
    return base.strip()


def keyword_score(item: Item, keyword_boosts: dict[str, list[str]]) -> int:
    haystack = f"{item.title}\n{strip_html(item.summary)}".lower()
    words = list(keyword_boosts.get(item.bucket, [])) + list(item.keywords)
    score = 0
    for word in words:
        w = word.strip().lower()
        if w and w in haystack:
            score += 1
    return score


def item_sort_key(item: Item, keyword_boosts: dict[str, list[str]]) -> tuple[int, float]:
    published = (item.published_at or datetime(1970, 1, 1, tzinfo=timezone.utc)).timestamp()
    return (keyword_score(item, keyword_boosts), published)


def bucket_quotas(targets: dict[str, float], max_items: int, available: dict[str, int], order: list[str]) -> dict[str, int]:
    quotas = {bucket: 0 for bucket in targets}
    if max_items <= 0:
        return quotas

    remainders: list[tuple[float, str]] = []
    assigned = 0
    for bucket, target in targets.items():
        raw = max_items * target
        whole = min(int(raw), available.get(bucket, 0))
        quotas[bucket] = whole
        assigned += whole
        remainders.append((raw - int(raw), bucket))

    for _fraction, bucket in sorted(remainders, reverse=True):
        if assigned >= max_items:
            break
        if quotas[bucket] >= available.get(bucket, 0):
            continue
        quotas[bucket] += 1
        assigned += 1

    while assigned < max_items:
        progressed = False
        for bucket in order:
            if quotas.get(bucket, 0) < available.get(bucket, 0):
                quotas[bucket] = quotas.get(bucket, 0) + 1
                assigned += 1
                progressed = True
                if assigned >= max_items:
                    break
        if not progressed:
            break
    return quotas


def choose_items(items: list[Item], delivered: dict[str, Any], cutoff: datetime, max_items: int, config: Config) -> list[Item]:
    seen_ids = set()
    eligible: list[Item] = []
    for item in items:
        cid = canonical_id(item)
        if cid in seen_ids or cid in delivered:
            continue
        seen_ids.add(cid)
        if item.published_at and item.published_at < cutoff:
            continue
        eligible.append(item)

    bucketed: dict[str, list[Item]] = defaultdict(list)
    for item in eligible:
        bucketed[item.bucket].append(item)

    for bucket in bucketed:
        bucketed[bucket].sort(key=lambda x: item_sort_key(x, config.keyword_boosts), reverse=True)

    quotas = bucket_quotas(
        config.bucket_targets,
        max_items,
        {bucket: len(entries) for bucket, entries in bucketed.items()},
        config.digest_structure,
    )

    chosen: list[Item] = []
    used_ids: set[str] = set()
    per_feed_counts: dict[str, int] = defaultdict(int)
    for bucket in config.digest_structure:
        for item in bucketed.get(bucket, []):
            if len([x for x in chosen if x.bucket == bucket]) >= quotas.get(bucket, 0):
                break
            if per_feed_counts[item.feed_name] >= config.max_per_feed:
                continue
            cid = canonical_id(item)
            if cid not in used_ids:
                chosen.append(item)
                used_ids.add(cid)
                per_feed_counts[item.feed_name] += 1

    if len(chosen) < max_items:
        leftovers = []
        for bucket_items in bucketed.values():
            for item in bucket_items:
                cid = canonical_id(item)
                if cid not in used_ids:
                    leftovers.append(item)
        leftovers.sort(key=lambda x: item_sort_key(x, config.keyword_boosts), reverse=True)
        for item in leftovers:
            if per_feed_counts[item.feed_name] >= config.max_per_feed:
                continue
            chosen.append(item)
            per_feed_counts[item.feed_name] += 1
            if len(chosen) >= max_items:
                break

    chosen.sort(key=lambda x: ((x.published_at or datetime(1970, 1, 1, tzinfo=timezone.utc)).timestamp()), reverse=True)
    return chosen[:max_items]


def digest_label(slot: str) -> str:
    return {
        "morning": "早报",
        "evening": "晚报",
        "custom": "RSS 摘要",
    }.get(slot, "RSS 摘要")


def render_digest(items: list[Item], slot: str, generated_at: datetime, lookback_hours: float, config: Config) -> str:
    label = digest_label(slot)
    bucket_counts = defaultdict(int)
    for item in items:
        bucket_counts[item.bucket] += 1
    mix = " / ".join(f"{config.bucket_labels.get(bucket, bucket)} {bucket_counts[bucket]}" for bucket in config.digest_structure if bucket_counts[bucket])
    header = f"Bobby，{label}来了 🦞\n\n过去 {lookback_hours:g} 小时里值得看的一些更新："
    if mix:
        header += f"\n今天配比：{mix}"
    lines = [header, ""]
    for idx, item in enumerate(items, start=1):
        when = ""
        if item.published_at:
            when = item.published_at.astimezone(LOCAL_TZ).strftime("%m-%d %H:%M")
        meta_parts = [part for part in [item.category, item.feed_name, when] if part]
        meta = " · ".join(meta_parts)
        lines.append(f"{idx}. {item.title}")
        if meta:
            lines.append(f"   {meta}")
        if item.summary:
            lines.append(f"   {shorten(item.summary)}")
        if item.link:
            lines.append(f"   <{item.link}>")
        lines.append("")
    lines.append(f"生成时间：{generated_at.astimezone(LOCAL_TZ).strftime('%Y-%m-%d %H:%M %Z')}")
    return "\n".join(lines).strip()


def render_digest_markdown(items: list[Item], slot: str, generated_at: datetime, lookback_hours: float, config: Config) -> str:
    label = digest_label(slot)
    lines = [
        f"# Jarvis RSS Digest · {label}",
        "",
        f"- Slot: `{slot}`",
        f"- Lookback: `{lookback_hours:g}h`",
        f"- Generated: `{generated_at.astimezone(LOCAL_TZ).strftime('%Y-%m-%d %H:%M %Z')}`",
        f"- Item count: `{len(items)}`",
        f"- Digest mix target: `venture≈50%, tech-depth≈25%, industry-tools≈17%, security≈8%`",
        "",
        f"过去 {lookback_hours:g} 小时里值得看的一些更新：",
        "",
    ]
    for idx, item in enumerate(items, start=1):
        when = item.published_at.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M %Z") if item.published_at else "Unknown"
        lines.append(f"## {idx}. {item.title}")
        lines.append("")
        lines.append(f"- Category: {item.category}")
        lines.append(f"- Bucket: {item.bucket_label}")
        lines.append(f"- Feed: {item.feed_name}")
        lines.append(f"- Published: {when}")
        if item.link:
            lines.append(f"- Link: {item.link}")
        if item.summary:
            lines.append(f"- Summary: {shorten(item.summary, 400)}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def archive_paths(archive_dir: Path, generated_at: datetime, slot: str) -> tuple[Path, Path]:
    month_dir = archive_dir / generated_at.astimezone(LOCAL_TZ).strftime("%Y/%m")
    stem = generated_at.astimezone(LOCAL_TZ).strftime(f"%Y-%m-%d-%H%M-{slot}")
    md_path = month_dir / f"{stem}.md"
    latest_path = archive_dir / "latest.md"
    return md_path, latest_path


def write_archive(archive_dir: Path, markdown: str, generated_at: datetime, slot: str) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    md_path, latest_path = archive_paths(archive_dir, generated_at, slot)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(markdown, encoding="utf-8")
    latest_path.write_text(markdown, encoding="utf-8")
    return md_path


def send_slack_message(text: str) -> int:
    proc = subprocess.run(
        [
            "openclaw",
            "message",
            "send",
            "--channel",
            "slack",
            "--target",
            SLACK_TARGET,
            "--message",
            text,
        ],
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
    return proc.returncode


def run_checked(command: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(command, cwd=str(cwd) if cwd else None, text=True, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"command failed ({proc.returncode}): {' '.join(command)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout.strip()


def publish_site(archive_path: Path) -> str:
    if not SITE_REPO.exists():
        raise RuntimeError(f"site repo not found: {SITE_REPO}")
    run_checked(["python3", "build.py"], cwd=SITE_REPO)
    status = run_checked(["git", "status", "--short"], cwd=SITE_REPO)
    if not status.strip():
        return "site rebuild ran, no repo changes to commit"

    run_checked(["git", "add", "content/archives", "docs"], cwd=SITE_REPO)
    commit_message = f"Publish digest archive {archive_path.name}"
    run_checked(["git", "commit", "-m", commit_message], cwd=SITE_REPO)
    run_checked(["git", "push", "origin", "HEAD"], cwd=SITE_REPO)
    return f"site rebuilt, committed, and pushed ({commit_message})"


def main() -> int:
    args = parse_args()
    archive_dir = Path(args.archive_dir).expanduser()
    lookback_hours = args.lookback_hours or slot_lookback_hours(args.slot)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=lookback_hours)

    config = load_config()
    state = load_json(STATE_PATH, {"delivered": {}})
    delivered = state.setdefault("delivered", {})

    all_items: list[Item] = []
    errors: list[str] = []

    for feed in config.feeds:
        if not feed.url:
            errors.append(f"skip {feed.name}: missing url")
            continue
        try:
            raw = fetch_url(feed.url)
            all_items.extend(parse_feed(raw, feed))
        except Exception as exc:
            errors.append(f"{feed.name}: {exc}")

    chosen = choose_items(all_items, delivered, cutoff, args.max_items, config)

    if not chosen:
        print(f"No new items for slot={args.slot} lookback={lookback_hours:g}h")
        if errors:
            print("Feed errors:")
            for err in errors:
                print(f"- {err}")
        return 0

    digest = render_digest(chosen, args.slot, now, lookback_hours, config)
    archive_markdown = render_digest_markdown(chosen, args.slot, now, lookback_hours, config)
    archive_path: Path | None = None

    if args.dry_run or not args.send:
        print(digest)
        if args.save_archive:
            archive_path = write_archive(archive_dir, archive_markdown, now, args.slot)
            print(f"\nArchive saved: {archive_path}")
        if errors:
            print("\nFeed errors:")
            for err in errors:
                print(f"- {err}")
        return 0

    rc = send_slack_message(digest)
    if rc != 0:
        return rc

    archive_path = write_archive(archive_dir, archive_markdown, now, args.slot)

    if not args.no_mark_sent:
        sent_at = now.isoformat()
        for item in chosen:
            delivered[canonical_id(item)] = {
                "title": item.title,
                "link": item.link,
                "sentAt": sent_at,
                "feed": item.feed_name,
                "bucket": item.bucket,
            }
        save_json(STATE_PATH, state)

    print(f"Sent {len(chosen)} items to Slack target {SLACK_TARGET}")
    print(f"Archive saved: {archive_path}")

    if not args.no_site_publish and archive_path is not None:
        try:
            result = publish_site(archive_path)
            print(f"Site publish: {result}")
        except Exception as exc:
            print(f"Site publish FAILED: {exc}", file=sys.stderr)
            return 1

    if errors:
        print("Feed errors:")
        for err in errors:
            print(f"- {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
