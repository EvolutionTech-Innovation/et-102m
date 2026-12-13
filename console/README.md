# Evolution Tech ET-102M

**6+1 DoF HD leader arm · Local YAM control · 1.0.0-rc25**

The teleoperation software is Apache-2.0. See ET-102M-Terms.txt for the official edition terms and NOTICE for third-party notices and asset terms. Ubuntu desktop users can open ET-102M from Applications and skip the ZIP installation below. Each physical pair needs a witnessed trial. Simulation alone cannot validate the wiring, directions, gripper travel or shutdown of your unit.

**Keep a trained operator at the physical emergency stop.** Every enable cycles the grippers through their full travel. A fault can remove torque suddenly or leave it active. Never rely on a hold button, browser tab or software stop to secure the arms.

## Install once

Use native Ubuntu 22.04 or 24.04 on x86-64 with Python 3.10–3.12. Each ET-102M needs a standard I2RT YAM v1 with a linear DM4310 gripper and a uniquely serialized USB-CAN adapter. Other grippers, YAM Pro and Ultra require a different configuration.

Extract the full kit. Use a regular desktop account and connect to the internet for installation.

```bash
sudo apt update
sudo apt install python3-venv python3-pip libgl1 iproute2 psmisc
sudo usermod -aG dialout "$USER"
```

Sign out and back in. Open a terminal in this folder.

```bash
bash runtime/install.sh
bash support.sh
```

Keep the terminal open. Choose **YAM control** at the address it prints, normally [the local console](http://127.0.0.1:8791/#yam). On subsequent visits run only `bash support.sh`. For a different port use `bash support.sh --port 8792` and follow the printed address.

| How you open it | Available actions |
|---|---|
| [Offline page](web/index.html) or standalone file | Explore examples, inspect the 3D model and replay reports. **Open local console** links to an already running service on the default port. |
| `bash support.sh --inspect-only` | Check USB and CAN inventory. Hardware scans and session commands are disabled. |
| `bash support.sh` | Run diagnostics and operate the connected hardware from the local browser. |

## First session

1. Stop recording and other controllers. Support the arms. Disconnect power and USB before handling connectors. Label each side. Follow [connection checks](web/index.html#test) to verify SocketCAN at 1 Mbit/s. Recheck after a reboot or reconnection.
2. With YAM off and the leader powered, open **YAM → Pair & calibrate**. Match the side, leader USB path, YAM adapter serial and hold button. New pairs start with Latching selected. Recalibration retains the previous setting on each side. To change it, check **Change hold mode for this side** first. Choose Momentary if the signal resets on release. Choose Not fitted for an arm without a switch. Existing pairs retain their saved type. Capture four handle positions. Type the requested `left` or `right` to save. Run **Check input** for 15 seconds. Resolve missing replies or incorrect sides first.
3. Follow the [guided trial](web/index.html#pair) on one side at a time. Prepare YAM per its manual. Clear the workspace and verify the devices before entering `ENABLE` and clicking **Enable on site**. The trial uses the displayed folded leader pose. Confirm it before ENABLE. Only PASS stores this new reference. Test each direction, grip and hold if fitted. Confirm all tested axes, grip, hold and the supported folded pose before choosing **Return and stop**. A return alone does not qualify as a passed trial. Enter `PASS` only after checking the physical result and confirming torque is off. Repeat after pairing again.
4. For [daily use](web/index.html#daily), choose **YAM → Teleoperation → Start / recover**, select the verified sides, confirm readiness and click **Check before enabling**. Recheck the labels before each enable. Wait for **Following**. During operation use **Diagnostics → Controller → Live** to view status without a second serial reader.

## Stop before exiting

During guided trial or daily following, release hold, finish recording and remove any payload. Clear the entire path and ensure mechanical support at the measured starting pose. An unsupported arm can fall when torque is removed, even on a fault. Confirm on site and select **Return and stop** to return the selected YAM joints to the measured engagement poses. The jaws maintain their opening. The leaders stay in the operator’s hands. No obstacle avoidance is provided. **Stop now** requests a direct shutdown without returning, even during a return. Support the arms and physically confirm torque off.

After an input pause, match the previous posture, handle and hold state. **Resume following** is offered only for a current, aligned session. It requires a fresh confirmation and does not repeat the gripper calibration. For a lost device, stop and verify the equipment first. The Ubuntu app can request desktop authorization to bring up a verified pair’s offline CAN interface when you choose **Start / recover**. A missing shutdown confirmation requires on-site service.

**Closing or refreshing the tab does not stop the controller.** On connection loss the browser retries status reads only. It never resubmits a command or starts a session on reconnect. Do not repeat an unacknowledged request. Check the equipment and reopen the local console to verify the current step. Use the physical stop immediately for unexpected motion, stale feedback or uncertain shutdown.

## Help and terminal tools

- **Port unavailable** — Check `dialout` membership, USB data cables and competing serial tools. Diagnostic scans recognize bridges `1a86:7523`, `1a86:5523` and `1a86:55d4`. Confirm the device behind the bridge before scanning.
- **Intermittent fault** — Stop control and switch YAM off. Compare stationary and moving [leader scans](web/index.html#faults). [Export and review](web/index.html#privacy) the JSON before contacting support.
- **Terminal alternative** — See the [runtime manual](runtime/README.md). Use one control interface at a time. From this folder, the commands below list adapters and preview the saved pairing plan without commanding motion.

```bash
cd runtime
source .venv/bin/activate
python evt.py inventory
python evt.py adapt
```

For an accepted pair, `python evt.py adapt --run` requests the same physical preflight and local `ENABLE` confirmation in the terminal. Retain the previous kit and its matching settings before upgrading. Never reuse another unit’s calibration.

[Software terms](runtime/LICENSE) · [I2RT MIT notice](runtime/vendor/I2RT-LICENSE) · [3D credits](web/model/MODEL.md) · [Three.js notice](web/model/THIRD_PARTY.txt)
