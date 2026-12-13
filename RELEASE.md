# ET-102M · RC18

**Prerelease for supervised evaluation** · Ubuntu Desktop 22.04 / 24.04 · x86-64 · Package `1.0.0~rc18-1`

[Installation guide](https://evolutiontech-innovation.github.io/et-102m/#download) · [Interactive demo](https://evolutiontech-innovation.github.io/et-102m/#yam) · [Operator guide](https://evolutiontech-innovation.github.io/et-102m/#guide)

RC18 updates the local ET-102M console for single and dual YAM setups. Use **Pairing & trial** to commission each side first. This build targets one or two standard I2RT YAM v1 followers with linear DM4310 grippers.

## Changes since RC17

- New left and right pairs default to **Latching**. Select **Momentary** for a switch that resets when released, or **Not fitted** for an arm without one. Saved profiles retain their own settings.
- During unpowered handle pairing, each leader joint can vary by up to 12° from the first capture. The 18-sample window allows a 3° joint spread and uses the median joint positions. Unsteady samples get two automatic retries. If a pose needs adjustment, repeat only that step. Grip checks, powered control and motion limits are unchanged.
- 左右新配对默认自锁式。松手后信号回落请选择瞬时式，没有按钮请选择未安装。已保存的配对保持不变。手柄标定的六轴姿态相对第一步允许偏差 12°，单次采样中六轴波动范围放宽到 3°。采样晃动自动重读两次，姿态超差只重采当前一步。仍须逐侧现场验收。

## Existing behavior from RC16

- **Motion timing has changed.** Trial and daily operation now ramp from 1.0 to at most 1.6 rad/s with fresh, closely tracking feedback. Return stays capped at 0.35 rad/s. Begin with small movements and commission each side on site.
- The guided trial measures the folded leader pose. Daily alignment allows 8° per joint from the saved pose, within the 12° YAM folded envelope and model limits. The unpowered alignment window is 180 seconds per side. At engagement, the console uses measured positions without rewriting encoder zeros.
- Brief input gaps can recover after three fresh samples within 0.5 seconds. For travel above 5° and up to 10°, additional tracking, jaw and target checks must pass. Longer interruptions require realignment.
- If a hold signal or missing input interrupts a healthy return, the console pauses the return. **Motors may still be powered.** Check clearance and support, then confirm **Continue return and stop**. Interrupted returns do not earn trial approval.
- Offline tests passed on both supported dependency profiles, with simulation and browser checks. Physical acceptance of this build is pending.

## Setup and maintenance

- **Guided trial now uses normal travel and speed.** Begin with small movements. The folded posture check still applies at startup. The trial no longer clips motion to the folded envelope or imposes a separate speed cap on the arm or gripper.
- The console shows which joints need alignment before enabling. The first trial measures the supported, folded YAM pose for each side. Only a witnessed PASS saves the reference. Later sessions start relative to the measured engagement pose. Resume retains that origin.
- For a fitted hold button, tap twice about two seconds apart during **Check input**. The result suggests a switch type for each side. A long press can mimic a latching switch. Repeat with short taps if unsure. The check never changes the mode. The interval applies only to this check.
- For maintenance on the same hardware, use **Guided trial** to recalibrate that YAM or change its switch type. Recheck the side and all movements before accepting. Use the existing pairing for normal operation.

## Visual preview and official edition

- The product website uses the interactive WebGL leader and YAM models. The RC18 local console and downloadable offline demo use prerendered illustrations. Actual measurements appear in the local console as numbers.
- The download is available without an account. New Evolution Tech preview imagery is licensed for noncommercial evaluation and for commercial use with purchased genuine ET-102M equipment. Earlier Apache-2.0 rights and upstream licenses continue to apply. See the included ET-102M-Terms.txt.
- The package continues to include MIT-licensed I2RT YAM runtime and simulation assets.

## Ending a guided trial

**Do not use Stop now for a routine return.** An unsupported arm can fall when torque is removed. In RC12 and earlier, the guided trial has no automatic return. Park on a suitable support before ending it.

RC18 offers **Return and stop** in the local guided trial. Release hold, remove the payload, clear the full path and verify mechanical support at the measured starting pose. Confirm on site. The selected YAM returns its six joints, keeps the jaw opening and then releases torque. Hold, stale feedback or a paused trial can make return unavailable. A fault or a direct stop can interrupt the return and remove torque. Keep clear. Never try to catch a falling arm. Return alone cannot pass the trial. Complete all checks, including the supported folded pose, before returning and confirm shutdown before typing PASS.

## Session controls

- **Start / recover** checks the previous shutdown and paired adapters. An unconfirmed shutdown blocks another start. Ubuntu authorization for USB-CAN is separate from motor enable. A trained operator must verify the equipment and motion path, type `ENABLE` locally and select **Enable on site** for each physical start. The gripper cycles fully.
- **Resume following** applies to a paused session. A sustained loss of input pauses both sides. The original controller must confirm fresh feedback and alignment on all selected sides before following can resume.
- **Return and stop** moves each follower back to the pose measured when it engaged, keeping the gripper opening unchanged. Use it only during healthy trial or daily following with hold released and the path clear. There is no automatic obstacle avoidance.
- **Stop now** skips or interrupts the return. Closing the tab leaves the session running. Verify shutdown on the equipment and keep the physical emergency stop within reach.

## Validation

The offline suite covers Python 3.10 and 3.12, MuJoCo simulation and browser sessions with a simulated controller.

**On-site validation is pending.** This includes physical desktop installs and upgrades, plus witnessed hardware checks for pairing, motion, recovery, shutdown and emergency stop.

## Install

Download `et102m-ubuntu-amd64.deb` and `SHA256SUMS` from the [public release](https://github.com/EvolutionTech-Innovation/et-102m/releases/tag/et102m-v1.0.0-rc18-ubuntu1). Keep both files in the same folder and run the following there with an internet connection.

```bash
sha256sum -c SHA256SUMS && sudo apt install ./et102m-ubuntu-amd64.deb
```

Open **ET-102M** from Applications. Launching the console sends no motion commands.

The package SHA-256 is published in the release assets. RC18 has no publisher signature.

## 中文

RC18 仍待实机验收。跟随指令上限根据从臂反馈从 1.0 调至最高 1.6 rad/s，回位仍为最高 0.35 rad/s。日常启动允许相对基准偏差 8°，YAM 回折范围为 12°，每侧对齐等待延长到 180 秒。短时缺包后，满足反馈条件才允许最多 10° 的主臂位移。回位暂停期间电机仍可能带力，确认支撑和路径后才能继续。

官网用网格实时渲染。RC18 安装包和离线演示继续用多角度预渲染图，保留关节和线缆定位。新版自有主臂素材可非商用试用，购买正版硬件的客户可搭配所购设备商用。原软件开源许可继续有效。本机控制台包含「日常遥操」，支持中断后对齐恢复、回位并停机和直接停机。Ubuntu 22.04 / 24.04 桌面版（x86-64）共用同一安装包。完整桌面安装、升级和实机验收仍需现场确认。

首次试动按侧测量回折基准，现场验收通过后保存。试动已采用正式行程和速度，请先小幅操作。检查主臂时若安装了悬停按钮，可间隔 2 秒短按两次，按侧查看类型建议。长按可能造成误判，检查不会自动改写配置。日常遥操无需重复此步骤。

请先逐侧完成「配对与试动」。系统授权与电机使能分开进行。每次使能均需受训人员在现场确认并手动输入 `ENABLE`，夹爪会全程开合。回位无自动避障。关闭网页不会停机，请现场核实停机结果。软件按钮不能替代实体急停。
