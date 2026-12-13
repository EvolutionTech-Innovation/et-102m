# Evolution Tech ET-102M
**6+1 DoF Leader Arm · HD**  
Local YAM teleoperation | Ubuntu | commissioning build

This package drives one or two locally attached arms. A trained operator at the workstation must confirm each physical start at the terminal or in the local YAM console. A prompt cannot verify physical presence. The separate offline HTML is a viewer only. No account, internet connection during operation, remote desktop or hosted control server is required.

**Release status** — The offline suite and MuJoCo simulation have run. Live hardware, actual cable topology, locking torque, folded angles, motor direction, gripper endpoints, timing, shutdown and emergency stop still require witnessed validation on the exact shipping combination. Do not send an unvalidated build into unattended operation.

## 1. Confirm compatibility

| Component | Supported by this build |
|---|---|
| Host | Native Ubuntu 22.04 or 24.04, x86-64, Python 3.10–3.12, Linux SocketCAN |
| Leader | ET-102M HD, UART/TTL USB adapter, 1,000,000 baud. Servo IDs 0–5, handle 6, optional lock board 7 |
| Follower | Standard I2RT YAM v1. CAN IDs 1–3 DM4340, 4–6 DM4310, linear DM4310 gripper 7. Feedback ID offset 16. One uniquely serialized USB-CAN adapter per YAM, 1 Mbit/s |
| Outside this profile | YAM Pro, Ultra, teaching handles, crank or other grippers, custom firmware with a different ID convention, remote motion through the browser |

Secure bases and use the specified power supplies. Keep all joint paths and grippers clear, with a physical stop and trained operator within reach. Support the equipment against gravity before a stop. A cable failure, thermal fault or process failure can remove motor torque unexpectedly. A hold command may also persist after a communication failure. Never depend on a software stop to remove hazardous energy. Follow the equipment manuals for isolation and maintenance.

## 2. Install once

From the extracted **runtime** directory, use your regular desktop account. The first install downloads Python dependencies. The installer prefers Python venv and also supports a preinstalled virtualenv module. The included YAM code and models need no Git clone.

```bash
sudo apt update
sudo apt install python3-venv python3-pip libgl1 iproute2 psmisc
sudo usermod -aG dialout "$USER"
```

Log out and back in for the group membership. Open a terminal in **runtime** again.

```bash
bash install.sh
source .venv/bin/activate
python evt.py demo
python evt.py demo --sim
```

The installer runs offline automated tests and a headless MuJoCo self-test. Both demo commands use synthetic input only. They leave any existing pairing and live status untouched. For each subsequent terminal, run `source .venv/bin/activate` in **runtime**.

When using the browser, run `bash support.sh` in the parent folder and open **YAM control** on that same computer. The browser launches the commands below on your behalf. Use a single controller. A browser refresh can reconnect to the same local session and does not stop the arms. If you lose the connection, verify the physical equipment and use the physical stop when necessary. End the session from the running controller before closing the console service. Do not expose the service to the network.

## 3. Label and pair without motion commands

1. Turn off arm power. Label both ends of each USB and CAN cable with its physical side. Stop other serial, CAN and robot applications, including monitoring tools.
2. With the appropriate USB adapters connected, run `python evt.py inventory`. It lists one path per candidate serial port, including unrelated USB devices. Identify your adapter by connecting one at a time with the arms isolated. Record the **/dev/serial/by-path** path and the matching USB-CAN **serial number** for each side. Keep the leader on that exact physical USB port. Identical USB bridges may have no unique serial.
3. Set up the confirmed, idle CAN channel. For instance, if inventory identifies the correct adapter as **can0** and the interface is down, use the following. Repeat with the actual channel for a second YAM. Recheck after any reboot or replug. Never reconfigure an active bus.

```bash
ip -details link show dev can0
sudo ip link set dev can0 type can bitrate 1000000
sudo ip link set dev can0 up
ip -details link show dev can0
```

4. Prepare the leader in its folded reference, matching the YAM factory folded zero orientation. Keep YAM power isolated during leader pairing. Power the leader in accordance with its manual. Unlock the button. For the example below, replace both quoted values with actual inventory results.

```bash
LEADER='/dev/serial/by-path/REPLACE_WITH_RIGHT_LEADER'
ADAPTER='REPLACE_WITH_RIGHT_CAN_SERIAL'
python evt.py pair right --port "$LEADER" --can-serial "$ADAPTER" --button latching
python evt.py check --side right --seconds 15
```

New sides default to `latching`. Pairing again preserves the existing mode even if an old script passes `--button`. To replace it, pass both `--change-button` and `--button latching` (or `momentary` or `off`) for the selected side. In the console, check **Change hold mode for this side** before selecting a different switch. A trial override requires PASS to persist.

With YAM off, use Check input. Tap the button twice, two seconds apart, releasing promptly each time. After a complete check, ET_SWITCH lists the side, saved mode and suggested mode. Hold duration alone cannot identify the board. Repeat the two taps if you held the button, saw a gap, or received an unclear result. This check never changes a setting or applies torque. Watch the ID 7 signal history. If the first tap remains at 180° until the second tap, choose **latching**. If it drops back immediately on release, choose **momentary**. The Guided trial switch menu can change a fitted button type for one side. PASS saves it.

Choose **latching** for 180° locked and 90° or 0° unlocked. Choose **momentary** for a pulse returning to 0° with each press alternating hold and release. Leave at least 150 ms between release and the next press. Choose **off** only for a unit deliberately supplied without a connected ID 7 board. A failed board that remains connected can still disrupt other IDs. Confirm hardware type with your supplier if uncertain.

Keep the six joints steady and follow the prompts for a closed, comfortably open, fully open and closed handle. Each capture needs 18 steady samples. Pairing stores a software reference. It never writes servo IDs, EEPROM or motor zero. Repeat with `pair left` using **different** values if needed. A second pairing invalidates the previous trial for that side. A preview build profile lacking a saved side binding must be paired and tested again.

During **check**, gently exercise only the selected, supported leader. Watch its printed angles, move one joint at a time, then open the handle. Press and release the button twice. The terminal shows the decoded state without commanding any holding torque. Check the other side with `python evt.py check --side both`. Only the intended side should change. Any missing replies or unexplained swaps need investigation before a trial. This reads the leader and checks Linux CAN settings. It does not certify YAM motor communication.

## 4. Commission one side at a time

On each guided trial, support both arms in matching folded poses. Inspect the six measured leader angles before ENABLE. The trial uses that pose in place of the old leader reference. A successful witnessed PASS saves the new software reference. A failed or cancelled trial cannot replace it. The gripper endpoints and encoder zeros do not change. The software samples all seven disabled motors three times, using the median of each of the six arm angles. The first reference must be within the ±12° startup posture envelope and the XML joint limits (up to the 1° projection tolerance at a stop is projected onto that stop). A spread over 0.3° requires a fresh set of readings. No encoder settings change. After ENABLE the controller rechecks the same pose. Only a completed trial and PASS save the reference for this pairing. Re-pair that side after hardware changes. A daily start uses a session-only reference. Older paired profiles without a YAM origin use zero to check the initial preview. Older releases cannot use new approvals.

Before applying YAM power, follow its manual to return the follower to the standard folded zero, secure the equipment and remove all objects. Return the matching leader to its captured reference with the handle closed. Unlock the button. Ensure nobody is in the operating envelope.

```bash
python evt.py trial --side right
```

Verify the printed side, path, adapter, channel and button. Type **ENABLE** at the local prompt only when ready. The driver checks the motor types and register configuration, enables torque, checks the folded pose and automatically cycles the gripper. Keep clear until **FOLLOWING** appears. A mismatch requires service. There is no automatic fault clear, hardware zero write or retry after shutdown.

Wait until the initial grip closure registers as grip phase 1. In the trial, move each joint separately by about 4–6° in an allowed direction, hold for half a second and bring it back before moving another joint. Follow the printed tested-axis list. Monitor which **physical** YAM joint moves and its direction. Check the handle from closed to fully open and back, with nothing between the fingers. If fitted, support the leader and verify lock and unlock twice, well away from a joint end stop. Stop immediately for wrong direction, oscillation, unusual heat or binding. **Full range and normal speed.** Once following, the trial uses the production XML joint ranges and adaptive slew up to 1.6 rad/s. The ±12° check only applies to the starting and folded posture. Start with small movements. The automatic gripper cycle still uses its full travel.

Return to the supported folded pose and release the hold. Wait for all seven axes in the tested list, grip phase 3, two lock cycles if fitted and parked true. In the local console, confirm a clear path, an empty jaw and mechanical support at the starting pose, then use **Return and stop**. Returning cannot complete missing checks. In a standalone terminal **Ctrl+C** requests shutdown without a return. Direct shutdown or a fault can cause an unsupported arm to fall. Verify torque off after stopping. Type **PASS** only if all physical observations were correct. The trial checks three fresh responses in the commanded direction for each individual input movement, a closed–open–closed grip cycle and two release cycles if fitted. A folded YAM target due to command clipping cannot substitute for a physically parked leader. Starting a trial with ENABLE cancels the previous trial approval. It cannot judge physical orientation. Repeat using `trial --side left` if applicable.

**Coordinate check** — YAM J1 through J6 use leader IDs 0 through 5 in order, with provisional signs `[-1,+1,-1,-1,+1,-1]`. Inspect J5 and J6 separately. Alternate SDKs label wrist axes differently. For a wrong axis, stop, power down and request the correct per-unit mapping. A technician can update `order` (source IDs) and `signs` (per YAM output) in the saved JSON while stopped. A change invalidates the previous trial. Do not exchange USB leads to fix a sign.

## 5. Daily operation

### Adaptive YAM setup

After pairing and the witnessed trial, run the local planner. It uses the actual profile saved for each side. This command prints a JSON plan without opening a serial port, sending a CAN message, commanding torque or modifying calibration.

```bash
python evt.py adapt
```

Read **selected**, **ready** and the top-level **issues** first. The plan shows the fitted button type, resolved CAN channel, trial status and handle calibration for each side. The four input angles in **grip_deg** are closed, closed deadband, comfortable opening and fully open. **grip_target** shows their normalized YAM commands. A handle whose readings decrease while opening is valid. The controller uses the individual captured references and signs without learning from live loads, changing gains, writing motor zero or widening limits.

| Situation | Decision |
|---|---|
| One verified pair, one matching USB-CAN adapter | Auto selects that side. |
| Two paired sides, CAN numbers changed after reboot | Resolve each current channel by its saved USB-CAN serial. |
| A side of a stored dual pairing is missing | Auto remains blocked. Inspect it, or explicitly select the healthy side for intentional single-arm use. |
| A single profile with multiple adapters | Verify physical cabling and select the intended side explicitly. |
| Duplicate USB references, duplicate CAN serials, swapped or unsigned side profiles, changed calibration | Stop and correct the cause. Repeat pair and trial for a changed or unbound profile. |

**Ready** means the chosen profiles passed the configuration and USB matching checks. It does not prove CAN health, motor power or actual physical side. Identical USB bridges may be indistinguishable after exchanging cables. Repeat **check** and verify one handle at a time after rewiring, before enabling torque. The plan itself is read-only. The installed console can separately request a supervised trial or teleoperation after its local confirmation steps.

Once the equipment is clear, supported and physically verified, request the physical preflight with one of the following commands. The second example deliberately selects the right arm only.

```bash
python evt.py adapt --run
python evt.py adapt --side right --run
```

The runtime obtains exclusive access, rebuilds the plan, checks the selected channels and handles, and uses the same local **ENABLE** gate and shutdown procedure as an explicit start. A change of CAN assignment during startup cancels the attempt. Keep clear for the full automatic gripper cycle. Press Ctrl+C only after supporting and parking the arms during a normal stop.

### Explicit start

Use one of these commands after successful trials. Check the connections and readiness again before each enable.

```bash
python evt.py start --side right
python evt.py start --side left
python evt.py start --side both
```

Each physical start requires **ENABLE** and cycles the gripper. Wait for **FOLLOWING**. Dual-arm mode waits for both startup processes. Locking a fitted leader holds its six joints and freezes the six corresponding follower targets. Its handle remains live. The other side stays independent. Never use the button as an emergency stop.

**End a session** — Park, release any hold and support all arms. Press **Ctrl+C** in the original terminal or run `python evt.py stop` in a second activated terminal under the same account. Watch the original terminal for the shutdown result. These terminal stop paths never initiate a return. The local browser’s explicit **Return and stop** action is available during normal following only, after operator confirmation. It holds jaw opening and returns the selected followers to their own measured engagement poses before shutdown. It cannot avoid obstacles. Keep all paths clear and watch the arms until torque off is confirmed. The supervisor requests motor-off for IDs 1–7 after the control workers exit. A reply alone does not guarantee physical torque removal. Verify physically and isolate power before touching cables. If a process stalls, power remains on or a mechanism moves unexpectedly, use the physical stop.

## 6. Diagnose locally

| Observation | Action |
|---|---|
| No serial path | Check the USB data cable, adapter and permissions. Verify inventory after reconnecting. |
| A contiguous group stops replying | With power isolated, inspect the cable between the last responding device and the first absent device **in physical cable order**. Check both sockets and the shared supply. Test one known-good cable at a time. IDs need not follow cable order. |
| Only ID 7 missing | Inspect the lock board and lead. A single missing intermediate ID with subsequent IDs responding can indicate a wrong ID, connector or device. |
| Long input gap | Both commanded targets freeze. Support the arms, stop, isolate power and troubleshoot. A browser session can offer **Resume following** when the original controller has verified alignment and fresh input. Otherwise stop and inspect before an attended restart. |
| Gripper short stroke, raw limit or does not follow | Stop, isolate power and check obstruction and connector. Save the diagnostic status and request service. Never repeatedly drive the gripper against an end stop. |
| CAN bus off, stale feedback, heat or motor configuration mismatch | Support and stop, follow YAM service guidance and check the exact adapter. Allow the system to cool. Never rewrite motor parameters to force a pass. |
| Lock oscillation | Support and stop immediately. Verify button type, cable and leader build with support before retrying. |
| Busy or permission denied | Close other tools. Check dialout membership and the USB path. Exclusive ownership checks cannot detect every non-cooperating process. |

The runtime publishes the most recent session to `~/.local/state/evolution-tech/hd-status.json`. A timestamp and mode distinguish live telemetry from an old session. The most recent nonempty missing-ID group remains available even after successful reads. If the site reports a busy port, use the live view and avoid starting a second reader. The runtime and diagnostics coordinate through `~/.local/state/evolution-tech/hardware.lock`. Pairings stay in `~/.config/evolution-tech/hd.json`. No telemetry is sent to a server by this program.

## Engineering notes

* A delayed return tick over 100 ms skips a command and waits for new feedback. A stall of 500 ms or stale CAN feedback is still a fault. The measured arrival window is 2° per joint and 0.08 of jaw travel for 250 ms. The time budget is at least 15 seconds. Return holds the current jaw opening. The software never waits out the full budget after confirmed arrival.

* At steady state the leader monitor issues a fresh group query at most every 10 ms. Each partial response times out after 60 ms. A brief missed set holds the last target and requires three consecutive fresh samples inside 0.5 s. If only ID 7 missed a reply on a latching board, a new switch level can be accepted after at least three distinct complete readings agree over at least 80 ms, with continuous near-stationary arm and handle evidence and fresh, tracking follower feedback. No missing value is treated as a release. Mixed losses or momentary switches still reject a changed signal. Recovery rejects jumps over 10° or 0.10 grip fraction relative to the last valid input. A host stall of 0.5 s also pauses control. Feedback batches older than 100 ms are rejected. A sustained gap pauses both sides. Hardware faults can end the session and remove torque.
* Arm target = session YAM origin + configured sign × (selected leader angle − session leader origin), in radians, clipped to the standard YAM XML joint ranges. The six-axis command rate varies from 1.0 to 1.6 rad/s with fresh tracking feedback. The handle curve maps closed, 4% of travel, comfort and fully open to 0, 0, 0.70 and 1 using piecewise linear interpolation. The gripper uses the SDK normalized command convention. It is rate-limited to 1 stroke/s during initial engagement, then follows directly during normal operation.
* The startup gates include ±8° against the paired pose for daily preview and ±8° for the stable leader and ±8° for the YAM against the last stable disabled reading, ±2° handle closure, a measured gripper stroke between 4 and 7 motor radians, raw endpoints within ±12.49 rad and a cool-start check below 50 °C. A 55 °C software trip applies to MOS and rotor telemetry. These are commissioning defaults for this build. Verify them with the actual equipment before release.
* The included I2RT subset is based on [commit 120c3c8](https://github.com/i2rt-robotics/i2rt/tree/120c3c81400171174604e503943f8d1ebc891058). See [the MIT license](vendor/I2RT-LICENSE). Changes include coherent CAN telemetry, explicit supervisor shutdown, read-only register checks, disabled repair and zero-write routines, temperature and stroke guards, and a reduced model set. The Evolution Tech license applies to Evolution Tech code. Upstream licenses remain in effect.


## Attended restart

The Ubuntu app runs the adaptive preflight with `--run --recover`. The ordinary terminal command without `--recover` leaves all interfaces alone. Only verified, offline, idle adapters can be brought up. If needed, Ubuntu asks the operator to authorize a fixed system-installed helper. The helper verifies each physical adapter, interface index and state again. The controller checks the inventory and waits for a separate ENABLE. No commands are replayed on page refresh.

If the previous shutdown is unconfirmed, the application retains `~/.local/state/evolution-tech/enable_pending.json` and refuses to enable again. Support the arms, isolate power and request on-site verification by qualified service personnel. Do not bypass the shutdown check to resume operation.

## Local maintenance and extension points

* **Same hardware, new fixture alignment** — Choose the side in Guided trial and select **Recalibrate this YAM**, or add `--recalibrate-yam` to a single-side trial. Only use this after verifying the standard folded pose, support, wiring and identity. Start and resume never rewrite the saved references. After calibration, a fresh engagement uses the first aligned leader and measured follower angles as temporary session origins within the approved gates. This avoids pulling toward a previous pose. The gripper retains its own endpoints. Resume keeps both session origins. Legacy profiles retain the previous mapping until their trial passes. A different arm or port requires pairing again.
* **Private backup** — With all sessions stopped, keep a private copy of `~/.config/evolution-tech/hd.json` and the matching release. It contains local device identifiers and per-side references. Do not copy approvals across machines. A failed trial after ENABLE invalidates approval. Resolve the fault and repeat the witnessed trial.
* **Offline development** — Copy the source kit, retain licenses and use a separate environment. From runtime, run `.venv/bin/python -B -m unittest` and `.venv/bin/python -B evt.py demo --sim`. Keep experimental software off the production workstation. Validate every change with a trained operator before deployment.
* **Interfaces** — Start with `mapping.py` for signed SI-coordinate mapping, `equipment.py` for inventory and profile integrity, `session.py` for preflight and telemetry, and `commissioning.py` for witnessed trial evidence. For a read-only integration consume `~/.local/state/evolution-tech/hd-status.json`, verify the session, timestamp and sequence, and treat stale data as unavailable. Avoid a second USB/CAN reader. Keep device-specific changes separate from the operator UI.

## RC24 supervised return and input recovery

* On a missing leader frame or a hold request during return, each participating worker stops advancing its target. Motors stay enabled while feedback and tracking remain healthy. A fault or direct stop can release torque. An unsupported arm can fall. Keep clear and have a trained operator at the physical stop.
* Release the switch and check the connection. Each side needs three fresh, independent samples. After verifying support and clearance, explicitly confirm **Continue return and stop**. A new disturbance invalidates the old confirmation. A new return path starts from the held command with the same destination. This never restarts live following or awards trial approval.
* During startup a brief six-axis movement uses a sliding 18-frame window within the same 0.5 s deadline. Follow starts on fresh stable feedback, without replaying the initial offset. Handle motion or a hold signal still blocks engagement. A short missing leader read may be retried within 0.5 seconds. Recovery requires a fresh stable capture and all original pose checks. Device faults, thermal checks and stale follower feedback are independent.
* Use **Use accepted settings** for a single-side check of unchanged, verified equipment. This selects daily operation on that side. A new calibration trial still revokes the active approval before enabling. The last accepted side configuration is archived privately in the local state directory for service review. It is never restored automatically.
* The display separates command lag in degrees from the measured jaw opening. Neither is a measured time delay. Return remains capped at 0.35 rad/s. The calibrated handle curve is unchanged.


## RC24 attended validation

* Each side has up to 180 seconds for alignment before power is enabled. The separate 45-second motor startup watchdog remains active. The daily preview measures the current starting poses within 8° of each saved joint, subject to the 12° absolute folded envelope and model limits for the YAM. Review both poses before ENABLE. The temporary origins are discarded on exit. The leader is checked against both the daily reference and the preview within 8°. After ENABLE, the last stable disabled measurement establishes the session origin. Each arm joint must stay within 8° of that measurement during gripper calibration, inside the 12° folded envelope. The stable leader reading at engagement sets the live origin for following and trial evidence.
* Full tracking boost requires feedback younger than 30 ms and at most 1° behind the last command. Boost tapers to zero at 3°. Increases are ramped. Displayed rate is a command ceiling, not measured joint speed.
* Recovery after more than 5° and up to 10° of leader movement also requires fresh YAM feedback, tracking error at most 3°, target displacement at most 10° and jaw error at most 10% of travel. Recovery starts with at most 0.01 rad per arm joint and uses the base rate while catching up. Larger mismatches require operator realignment. No motion command is replayed.
* Validate with trained supervision on the actual hardware before production use. This candidate changes motion timing. Prior approval records do not validate these changes.

## RC24 handle pairing

With the follower off, keep the leader folded. The first capture sets the six-axis reference. Later captures may vary by up to 12° per joint from that same reference. Each capture uses the joint medians of 18 fresh readings, allowing 3° peak-to-peak variation per arm joint and 1° for the handle. Unsteady readings trigger at most two automatic retries. If prompted again, adjust the indicated joint and repeat the current step only. The final handle closure must still be within 2° of the first. Check the physical switch type on each side before saving. Latching is preselected for new pairs.
