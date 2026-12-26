"""
Run once to create a sandbox tenant key and print it.

Usage:
    python scripts/create_tenant.py --name "your-name"

The script prints the api_key to stdout ONLY.
Copy it and paste it into your .env file as:
    TMS_API_KEY=<printed key>

Never commit the .env file.
"""

import argparse
import asyncio
import sys

# Allow running from project root without installing the package
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from app.services.tms_client import create_sandbox_tenant


async def main() -> None:
    parser = argparse.ArgumentParser(description="Create a Dellivery TMS sandbox tenant key")
    parser.add_argument("--name", required=True, help="A short label for your tenant (e.g. your name)")
    args = parser.parse_args()

    print(f"Creating sandbox tenant '{args.name}' ...")
    api_key = await create_sandbox_tenant(args.name)
    print("\n✓ Success. Your TMS API key is:\n")
    print(f"    {api_key}\n")
    print("Copy this value into your .env file:")
    print("    TMS_API_KEY=<paste here>\n")
    print("Keep this key private. Do not commit it to git.")


if __name__ == "__main__":
    asyncio.run(main())
