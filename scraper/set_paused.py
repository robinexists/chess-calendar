"""Pause or resume a source in sources.yaml: python scraper/set_paused.py "<source name>" pause|resume

Edits only that source's `paused:` line, keeping the file's comments and layout.
"""

import re
import sys
from pathlib import Path

path = Path(__file__).resolve().parent.parent / "sources.yaml"
name, action = sys.argv[1].strip(), sys.argv[2]
value = "true" if action == "pause" else "false"
lines = path.read_text().splitlines()

start = next((i for i, l in enumerate(lines)
              if re.match(r"\s*-\s*name:\s*", l) and l.split("name:", 1)[1].strip().strip("\"'") == name), None)
if start is None:
    names = [l.split("name:", 1)[1].strip() for l in lines if re.match(r"\s*-\s*name:\s*", l)]
    sys.exit(f"No source called {name!r}. Sources: {', '.join(names)}")
end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*-\s*name:\s*", lines[i])), len(lines))
indent = re.match(r"(\s*)-", lines[start]).group(1) + "  "

for i in range(start + 1, end):
    if re.match(rf"{indent}paused:", lines[i]):
        lines[i] = f"{indent}paused: {value}"
        break
else:
    lines.insert(start + 1, f"{indent}paused: {value}")

path.write_text("\n".join(lines) + "\n")
print(f"{name}: {'paused' if value == 'true' else 'resumed'}")
