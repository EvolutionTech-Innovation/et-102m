# ET-102M Python SDK

Read the six joint angles, handle position and button level of one ET-102M per
serial port. The examples print measurements and never command a robot.

## Install

Use Python 3.10 or newer. From the repository root, create a separate Python
environment for the SDK. The YAM runtime installs separately. Close any other
program using the same serial port before reading.

```bash
python3 -m venv .venv-sdk
. .venv-sdk/bin/activate
python -m pip install ./sdk
```

If you are already inside `sdk/`, run `python -m pip install .` there.
This edition uses the `evotech_102master` import name. Keep other editions in
separate virtual environments.

## Read one sample

Replace the example path with the verified port for your ET-102M.

```python
from evotech_102master import Master102Controller

with Master102Controller("/dev/ttyACM0") as master:
    sample = master.read()
    print(sample.joints)          # Channels 0–5 in degrees
    print(sample.as_pose()[6])    # Handle angle in degrees
    print(sample.button_pressed)  # High signal, possibly latched
```

Each `read()` sends one fixed status request over the serial port. Opening or
closing a session sends no protocol packets. The SDK never commands motion,
changes settings or applies a hold. It does not query device identity.

| Field | Meaning |
| --- | --- |
| `timestamp` | Host reception time in Unix seconds |
| `joints` | Dictionary of joint angles for channels 0–5 |
| `as_pose()` | Joint angles and handle angle, keyed by channels 0–6 |
| `button_angle` | Measured button signal on channel 7 in degrees |
| `button_pressed` | True when the signal is within 5° of 180° |

A high signal on a latching handle can persist after the operator releases the
button. Never use it as an emergency stop or proof of operator presence.

## Examples and tests

Run these commands from the repository root. The dual example reads each port
in sequence and prints separate timestamps. Replace both paths with verified
ports on your system.

```bash
python sdk/examples/single_master.py --port /dev/ttyACM0
python sdk/examples/dual_master.py --left /dev/ttyACM0 --right /dev/ttyACM1
```

The test suite replaces the serial port with a mock. It needs no hardware.

```bash
python -m unittest discover -s sdk/tests -v
```

## Handling errors

A sample requires replies from all eight channels within a single read.
`FrameTimeout.missing` lists channels without a valid reply by the deadline
(default 90 ms). `InvalidSample` indicates a duplicate channel, an angle outside
the supported ±360° range, or an unrecognized button signal. `TransportError`
indicates a serial connection failure. All three inherit from `Master102Error`.

Use one reader per port and call it from one thread. If a read fails, stop
forwarding measurements and follow your robot's safe-stop procedure. Never
replay the last pose. An integration that drives a robot must independently
check freshness, axis mapping, units, travel and speed limits, and maintain a
working emergency stop.

## Source and license

This read-only edition adapts the Evolution Tech 102master SDK v1.0.0.
Copyright (c) 2026 Evolution Tech. Licensed under [Apache-2.0](LICENSE).
The serial dependency pySerial is installed separately under its own license.
