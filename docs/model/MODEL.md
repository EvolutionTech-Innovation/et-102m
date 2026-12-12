# ET-102M · HD leader parts locator

Drag the arm to turn the view. Use the wheel to zoom and double-click the background to reset the camera. Click a housing or a label to identify a section. Click a visible cable to inspect its two endpoints. If the labels are enabled, keyboard users can tab to a label and press Enter. 

| Label | Bus ID | Location |
|---|---|---|
| J1 | 0 | Base rotation |
| J2 | 1 | Shoulder beside the base |
| J3 | 2 | Outer elbow |
| J4 | 3 | Wrist hinge at the end of the forearm |
| J5 | 4 | Upright wrist module |
| J6 | 5 | Wrist module facing the handle |
| GRIP | 6 | Finger lever and handle servo |
| HOLD | 7 | Separate button near the base, if fitted |

The model shows eight example leads. One runs from the base electronics to J1, six link neighboring devices from J1 to GRIP, and one connects the separate HOLD module to the base. An amber trace follows the selected lead, including any portion behind a housing. Its end dots identify the two connector areas. If the selected pair is outside these eight routes, a dashed curve links the two reference points.

Trace the actual harness on your unit before choosing a replacement. Shared-bus faults can affect several devices at once. A highlighted lead is a place to inspect. The rendering cannot confirm a broken wire, a pinout, or installed cable lengths.

## Identifying marks

The digital labels show Evolution Tech branding, supply and interface information. Read the actual component markings for service. The visualization does not specify motor part numbers.

The model uses an inspection pose with the elbow and wrist raised to separate overlapping joints. It displays a single leader for either side. It has no live motion, calibration or collision information and cannot command a device. The recessed screw heads are visual approximations placed in modeled bores. Connector position, internal parts, fasteners, colors and cable routing may differ from the shipped unit.

## Offline viewer

The browser loads the geometry and renderer from `arm.js`. No network requests are needed. The viewer uses WebGL 2 when available and a software renderer otherwise. It draws on demand.

- `const viewer = window.mountArm(container, onPick)` mounts inside a sized element. Selecting a device calls `onPick(id)`. Selecting a visible cable calls `onPick(id, from)`, where `from` is the upstream ID or –1 for base electronics.
- `viewer.select(3, 2)` highlights J4 and the J3 to J4 connection. `viewer.select(7, -1)` highlights the button and base electronics. Pass one ID to show a single assembly. Pass `null` to clear selection.
- `viewer.labels(true)` shows all eight text labels. Labels are on by default. Use `false` to hide them while preserving fault highlights.
- `viewer.orbit(true)` starts a slow horizontal turntable. A drag stops it. Use `false` to pause. `viewer.grid(true)` adds fine lines on the ground plane. Both options are off by default.
- `viewer.detail('logo')` and `viewer.detail('servo')` frame the forearm mark and the handle servo nameplate. These close-ups pause rotation and hide overlays. Reset, select a device or start rotation to return to the general view.
- `viewer.zoom(1.15)`, `viewer.reset()` and `viewer.destroy()` adjust or remove the viewer.

## Geometry and attribution

The ET-102M body, mounting plate, grip, switch enclosure and raised brand mark use the Evolution Tech HD print project. Reference geometry for placement, servo casings, forearm, finger rings and handle rest comes from the [Fashion Star 102-HD STEP assembly](https://github.com/servodevelop/Star-Arm-102/blob/77102150d6e885e4cd2ef6dbb64b65a71432344d/hardware/102-hd/step/star-arm-102-hd-assembly-export-2026-11-01.step). Parts were aligned, simplified, recolored, grouped by service area and shaded for display. The locator follows the [HD module numbering](https://github.com/servodevelop/Star-Arm-102/blob/77102150d6e885e4cd2ef6dbb64b65a71432344d/docs/specifications.zh.md) and [button placement](https://github.com/servodevelop/Star-Arm-102/blob/77102150d6e885e4cd2ef6dbb64b65a71432344d/docs/diy-assembly/README.zh.md#button-installation-wiring). The original design and artwork remain with their respective owners. The [upstream hardware notice](https://github.com/servodevelop/Star-Arm-102/blob/77102150d6e885e4cd2ef6dbb64b65a71432344d/LICENSE.md) grants no blanket reuse rights.

Three.js r180 is bundled under its MIT license in [THIRD_PARTY.txt](THIRD_PARTY.txt). That license applies to the rendering library only.

The YAM v1 viewer and its linear gripper geometry derive from I2RT Robotics.
Their MIT license is embedded in yam.js. Copyright 2026 Evolution Tech.
Our viewer code is Apache-2.0. The leader display mesh, artwork and
trademarks are excluded from the software license.
