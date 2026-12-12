# Copyright (c) 2026 Evolution Tech
# SPDX-License-Identifier: Apache-2.0
"""Print two sequential ET-102M snapshots, each with its own timestamp."""

import argparse

from evotech_102master import Master102Controller, Master102Error


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--left", required=True, help="Left ET-102M serial port")
    parser.add_argument("--right", required=True, help="Right ET-102M serial port")
    args = parser.parse_args()
    if args.left == args.right:
        parser.error("Choose two different ports")
    try:
        with Master102Controller(args.left) as left, Master102Controller(args.right) as right:
            a, b = left.read(), right.read()
            print("Left", a.timestamp, a.as_pose())
            print("Right", b.timestamp, b.as_pose())
    except Master102Error as exc:
        parser.exit(1, f"Read failed: {exc}\n")


if __name__ == "__main__":
    main()
