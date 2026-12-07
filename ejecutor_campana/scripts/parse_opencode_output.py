#!/usr/bin/env python3
"""Parse an `opencode run --format json` JSONL transcript.

Usage:
    python3 parse_opencode_output.py /path/to/out.jsonl

Prints: a count of tool calls by tool name, and the agent's final "text"
part (its own self-report). Use the tool-call counts as a sanity check
before trusting the self-report text — a task that clearly needed edits
but shows zero bash/apply_patch calls is the signature of the
external-directory auto-reject failure (see SKILL.md Pitfalls): check
stderr for "permission requested: external_directory ... auto-rejecting"
to confirm, then relaunch without asking the delegate to touch anything
outside its own workdir.
"""
import json
import sys


def parse(path):
    texts = []
    tool_counts = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "text":
                texts.append(event["part"].get("text", ""))
            elif event.get("type") == "tool_use":
                tool = event["part"].get("tool")
                tool_counts[tool] = tool_counts.get(tool, 0) + 1
    return texts, tool_counts


def main():
    if len(sys.argv) != 2:
        print("usage: parse_opencode_output.py <path-to-jsonl>", file=sys.stderr)
        raise SystemExit(2)
    texts, tool_counts = parse(sys.argv[1])
    print("num text parts:", len(texts))
    print("tools:", tool_counts)
    print("--- final text (self-report) ---")
    print(texts[-1] if texts else "NONE")
    if not any(k in tool_counts for k in ("bash", "apply_patch")):
        print(
            "\n⚠ No bash/apply_patch calls at all — if this task needed edits, "
            "check stderr for 'permission requested: external_directory ... "
            "auto-rejecting' before trusting the exit code or the text above.",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
