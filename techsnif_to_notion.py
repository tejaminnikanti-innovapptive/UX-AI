#!/usr/bin/env python3
"""
techsnif_to_notion.py
---------------------
Fetches top articles from https://techsnif.com/ and updates
the Notion page "Technif Top articles".

Requirements:
    pip install requests beautifulsoup4 notion-client

Configuration (set as env vars or edit the constants below):
    NOTION_TOKEN  – your Notion internal integration secret
    NOTION_PAGE_ID – the Notion page ID to update
                    (default: 3445861a47828072a7acdaece6aca57d)

Schedule (cron example – runs daily at 10:00 AM):
    0 10 * * * /usr/local/bin/python3 /home/user/UX-AI/techsnif_to_notion.py >> /home/user/UX-AI/techsnif_notion.log 2>&1
"""

import os
import sys
import logging
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
from notion_client import Client

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
NOTION_TOKEN   = os.environ.get("NOTION_TOKEN", "")          # Required
NOTION_PAGE_ID = os.environ.get(
    "NOTION_PAGE_ID", "3445861a47828072a7acdaece6aca57d"
)
TARGET_URL     = "https://techsnif.com/"
MAX_ARTICLES   = 10   # how many top articles to write to Notion

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Step 1 – Scrape techsnif.com
# ---------------------------------------------------------------------------
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}


def scrape_articles() -> list[dict]:
    """Return a list of {'title': str, 'url': str, 'excerpt': str} dicts."""
    log.info("Fetching %s …", TARGET_URL)
    try:
        resp = requests.get(TARGET_URL, headers=HEADERS, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.error("Failed to fetch %s: %s", TARGET_URL, exc)
        sys.exit(1)

    soup = BeautifulSoup(resp.text, "html.parser")
    articles = []

    # Common WordPress/blog article selectors – tries several patterns
    selectors = [
        "article",
        ".post",
        ".entry",
        ".blog-post",
        ".article-item",
        "h2.entry-title",
        "h3.entry-title",
    ]

    seen_urls: set[str] = set()

    for selector in selectors:
        for item in soup.select(selector):
            # Title
            title_tag = (
                item.find("h1")
                or item.find("h2")
                or item.find("h3")
                or item.find("h4")
            )
            if not title_tag:
                continue

            title = title_tag.get_text(strip=True)
            if not title:
                continue

            # URL
            link_tag = title_tag.find("a") or item.find("a")
            url = ""
            if link_tag and link_tag.get("href"):
                url = link_tag["href"]
                if url.startswith("/"):
                    url = TARGET_URL.rstrip("/") + url

            if url in seen_urls:
                continue
            seen_urls.add(url)

            # Excerpt
            excerpt_tag = item.find(class_=lambda c: c and "excerpt" in c.lower())
            if not excerpt_tag:
                excerpt_tag = item.find("p")
            excerpt = excerpt_tag.get_text(strip=True) if excerpt_tag else ""

            articles.append({"title": title, "url": url, "excerpt": excerpt})
            if len(articles) >= MAX_ARTICLES:
                break

        if len(articles) >= MAX_ARTICLES:
            break

    if not articles:
        log.warning(
            "No articles found with standard selectors. "
            "The site layout may have changed – inspect the HTML and update selectors."
        )

    log.info("Found %d article(s)", len(articles))
    return articles[:MAX_ARTICLES]


# ---------------------------------------------------------------------------
# Step 2 – Build Notion blocks
# ---------------------------------------------------------------------------

def build_notion_blocks(articles: list[dict]) -> list[dict]:
    """Convert scraped articles into Notion block objects."""
    now_str = datetime.now(timezone.utc).strftime("%B %d, %Y – %H:%M UTC")

    blocks: list[dict] = [
        # Header
        {
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": [
                    {"type": "text", "text": {"content": f"Top Articles – {now_str}"}}
                ]
            },
        },
        # Divider
        {"object": "block", "type": "divider", "divider": {}},
    ]

    for idx, art in enumerate(articles, start=1):
        title   = art.get("title", "Untitled")
        url     = art.get("url", "")
        excerpt = art.get("excerpt", "")

        # Numbered item with clickable title
        title_rich: list[dict] = []
        if url:
            title_rich.append(
                {
                    "type": "text",
                    "text": {"content": f"{idx}. {title}", "link": {"url": url}},
                    "annotations": {"bold": True},
                }
            )
        else:
            title_rich.append(
                {
                    "type": "text",
                    "text": {"content": f"{idx}. {title}"},
                    "annotations": {"bold": True},
                }
            )

        blocks.append(
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": title_rich},
            }
        )

        if excerpt:
            blocks.append(
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {
                        "rich_text": [
                            {
                                "type": "text",
                                "text": {"content": excerpt},
                                "annotations": {"color": "gray"},
                            }
                        ]
                    },
                }
            )

        # Small spacer
        blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}})

    return blocks


# ---------------------------------------------------------------------------
# Step 3 – Update Notion page
# ---------------------------------------------------------------------------

def update_notion_page(articles: list[dict]) -> None:
    if not NOTION_TOKEN:
        log.error(
            "NOTION_TOKEN is not set. "
            "Export it with:  export NOTION_TOKEN='secret_...' "
            "or add it to the cron environment."
        )
        sys.exit(1)

    notion = Client(auth=NOTION_TOKEN)

    # Delete existing child blocks (so the page is replaced, not appended)
    log.info("Clearing existing blocks from page %s …", NOTION_PAGE_ID)
    try:
        existing = notion.blocks.children.list(block_id=NOTION_PAGE_ID)
        for block in existing.get("results", []):
            notion.blocks.delete(block_id=block["id"])
    except Exception as exc:
        log.warning("Could not clear existing blocks: %s", exc)

    # Append fresh content
    new_blocks = build_notion_blocks(articles)
    log.info("Writing %d blocks to Notion …", len(new_blocks))

    # Notion API accepts max 100 blocks per request – chunk if needed
    chunk_size = 100
    for i in range(0, len(new_blocks), chunk_size):
        chunk = new_blocks[i : i + chunk_size]
        notion.blocks.children.append(block_id=NOTION_PAGE_ID, children=chunk)

    log.info("Notion page updated successfully.")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    log.info("=== techsnif → Notion update started ===")
    articles = scrape_articles()
    update_notion_page(articles)
    log.info("=== Done ===")


if __name__ == "__main__":
    main()
