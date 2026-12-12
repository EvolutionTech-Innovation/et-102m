# Copyright (c) 2026 Evolution Tech
# SPDX-License-Identifier: Apache-2.0
"""Print a snapshot from one ET-102M."""

import argparse

from evotech_102master import Master102Controller, Master102Error


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="ET-102M serial port")
    args = parser.parse_args()
    try:
        with Master102Controller(args.port) as master:
            sample = master.read()
            print("Joints and handle (degrees)", sample.as_pose())
            print("Button (degrees)", sample.button_angle)
    except Master102Error as exc:
        parser.exit(1, f"Read failed: {exc}\n")


if __name__ == "__main__":
    main()
