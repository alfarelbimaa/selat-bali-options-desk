"""Sandbox entrypoint for Selat Bali Options Desk.

The grader runs this offline twice and expects /output/PREDICTED.json to
be byte-identical to the PREDICTED.json committed at the repository root
(the bind-by-receipt file for predicted-options-all-week-01). The live
trading bot lives in python/main.py and runs on our own machine; nothing
it does happens inside the sandbox.

Copy rules, in order:
  1. Read the bind file from /bot/PREDICTED.json when the sandbox mounts
     the repository there, else from beside this file (local runs).
  2. Validate it parses as JSON and carries handle/order/receipt, so a
     corrupt bind fails loudly instead of shipping silently.
  3. Write the exact original bytes to /output/PREDICTED.json (creating
     /output when needed), never re-serialised, so the receipt signature
     covers precisely what was committed.
"""
import json
import os
import sys


def locate_bind_file():
    """Return the first existing PREDICTED.json candidate path."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        "/bot/PREDICTED.json",
        os.path.join(here, "PREDICTED.json"),
        os.path.join(os.getcwd(), "PREDICTED.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "PREDICTED.json not found in /bot, beside main.py, or cwd")


def validate_bind(raw):
    """Check the bind payload shape; return the agent handle."""
    payload = json.loads(raw.decode("utf-8"))
    handle = payload.get("handle")
    order = payload.get("order") or {}
    receipt = payload.get("receipt") or {}
    if not handle:
        raise ValueError("PREDICTED.json missing handle")
    if not order.get("client_order_id", "").startswith("mf1:"):
        raise ValueError("PREDICTED.json order missing mf1: bind nonce")
    if not receipt.get("signature"):
        raise ValueError("PREDICTED.json receipt missing signature")
    return handle


def main():
    source = locate_bind_file()
    with open(source, "rb") as handle_file:
        raw = handle_file.read()
    handle = validate_bind(raw)
    os.makedirs("/output", exist_ok=True)
    target = "/output/PREDICTED.json"
    with open(target, "wb") as out:
        out.write(raw)
    with open(target, "rb") as check:
        written = check.read()
    if written != raw:
        raise IOError("copied PREDICTED.json is not byte-identical")
    print(f"copied PREDICTED.json for {handle}: {len(raw)} bytes, "
          f"{source} -> {target}, byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
