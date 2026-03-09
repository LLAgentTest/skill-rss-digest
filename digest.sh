#!/bin/bash
# RSS Digest — fetch feeds, filter by keywords, deduplicate
# Usage: ./digest.sh [hours_ago] [feed_file] [output_file]

HOURS=${1:-24}
FEED_FILE=${2:-"$(dirname "$0")/feeds.txt"}
OUTPUT=${3:-"$(dirname "$0")/latest.md"}
SEEN_FILE="$(dirname "$0")/seen_urls.txt"
KEYWORDS_FILE="$(dirname "$0")/keywords.txt"

touch "$SEEN_FILE"

# Load keywords from file or use default AI/ML set
if [ -f "$KEYWORDS_FILE" ]; then
    KEYWORDS=$(tr '\n' '|' < "$KEYWORDS_FILE" | sed 's/|$//')
else
    KEYWORDS='ai|artificial.intelligence|machine.learning|deep.learning|llm|gpt|claude|gemini|openai|anthropic|neural|transformer|diffusion|generative|chatbot|copilot|llama|mistral|model.training|fine.tun|rag|embedding|token|prompt|agentic|agent|reasoning|rlhf|alignment|safety|benchmark|inference'
fi

echo "" > "$OUTPUT"

while IFS= read -r url; do
    [[ "$url" =~ ^#.*$ || -z "$url" ]] && continue
    
    result=$(curl -sL --max-time 8 "$url" 2>/dev/null | python3 -c "
import sys, xml.etree.ElementTree as ET, re

data = sys.stdin.read()
try:
    root = ET.fromstring(data)
except:
    sys.exit(0)

ns = {'atom': 'http://www.w3.org/2005/Atom'}
items = root.findall('.//item') or root.findall('.//atom:entry', ns)

keywords = re.compile(r'\b($KEYWORDS)\b', re.I)

seen = set()
try:
    with open('$SEEN_FILE') as f:
        seen = set(line.strip() for line in f if line.strip())
except:
    pass

for item in items[:5]:
    title = item.findtext('title') or item.findtext('atom:title', namespaces=ns) or ''
    link = item.findtext('link') or ''
    if not link:
        link_el = item.find('atom:link', ns)
        if link_el is not None:
            link = link_el.get('href', '')
    
    link = link.strip()
    if not link or link in seen:
        continue
    
    desc = item.findtext('description') or item.findtext('atom:summary', namespaces=ns) or ''
    content = item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or ''
    
    text = f'{title} {desc[:500]} {content[:500]}'
    if title and keywords.search(text):
        print(f'URL:{link}')
        print(f'- [{title.strip()}]({link})')
" 2>/dev/null)
    
    if [ -n "$result" ]; then
        urls=$(echo "$result" | grep '^URL:' | sed 's/^URL://')
        entries=$(echo "$result" | grep -v '^URL:')
        
        if [ -n "$entries" ]; then
            domain=$(echo "$url" | sed 's|https\?://\([^/]*\).*|\1|')
            echo "### $domain" >> "$OUTPUT"
            echo "$entries" >> "$OUTPUT"
            echo "" >> "$OUTPUT"
            echo "$urls" >> "$SEEN_FILE"
        fi
    fi
done < "$FEED_FILE"

# Keep seen file bounded
tail -n 2000 "$SEEN_FILE" > "$SEEN_FILE.tmp" && mv "$SEEN_FILE.tmp" "$SEEN_FILE"
