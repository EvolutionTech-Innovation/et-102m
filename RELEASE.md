# ET-102M · RC25

**Prerelease for supervised evaluation** · Ubuntu Desktop 22.04 / 24.04 · x86-64 · Package `1.0.0~rc25-1`

[Installation guide](https://evolutiontech-innovation.github.io/et-102m/#download) · [Interactive demo](https://evolutiontech-innovation.github.io/et-102m/#yam) · [Operator guide](https://evolutiontech-innovation.github.io/et-102m/#guide)

RC25 updates the local ET-102M console for single and dual YAM setups. Use **Pairing & trial** to commission each side first. This build targets one or two standard I2RT YAM v1 followers with linear DM4310 grippers.

## Leader link recovery

RC24 was withdrawn following a loss of support during a leader communication interruption. In RC25, the active follow loop discards ambiguous leader readings, including duplicate replies from the same ID. The console records the last duplicate ID and the count of rejected reads. These faults pause following and require confirmation after valid feedback returns. Normal brief packet gaps retain their existing recovery checks.

In a guided trial, wait for the return option after feedback stabilizes. Confirm clearance and support at the destination before requesting return. If feedback is lost again while returning, a new confirmation is required. **An interruption does not initiate an automatic return.** Follower power, tracking, thermal or CAN faults and controller shutdown can still remove support. Do not unplug a powered system to simulate a fault.

RC24 已撤回。RC25 在跟随期间遇到同一 ID 重复回包等异常读数时，丢弃该组读数并暂停跟随，显示最近重复回包的 ID 和异常读取次数。普通短时缺包仍沿用原有自动恢复检查。试动中须等待反馈稳定，核实路径和终点支撑后再确认回位。回位途中再次中断，需要重新确认。**断线不会触发自动回位**。从臂供电、跟踪、过热、CAN 或控制进程异常仍可能导致失去支撑，请勿带电拔线测试。

## RC24 Ubuntu revision 2

One damaged frame in the local and offline leader preview has been restored. The control logic is unchanged from the RC24 evaluation build. The grip calibration step now explains the 70% target. Check the grip response with empty jaws before handling fragile items. Physical acceptance is pending.

本次修订恢复了本地控制台和离线预览中损坏的一帧主臂图像，控制逻辑与 RC24 测试版相同。标定第二步说明了舒适点对应的 70% 目标开度。接触易碎物品前请先空爪核对跟随情况。实物验收仍待完成。

## Leader movement notice · RC24

After ENABLE, the local console shows the largest measured joint excursion per side during startup checks, including the confirmed reference. Changes above 1° are displayed with the joint, peak span and settling status. The banner does not change control behavior. The grip slider previews target opening, not live feedback.

点击现场使能后，启动检查会比较各次读取和确认姿态。主臂六轴中变化超过 1° 时，页面显示每侧变化最大的关节、变化幅度和复核状态。提示不改变接合条件。夹爪滑块显示目标开度预览，实际反馈另列。

## Settling before following · RC23

A brief shift of a leader joint during startup no longer invalidates the whole first capture. Within the existing half-second window, the controller waits for 18 consecutive steady readings, then checks the final live pose against the original 8° entry window. Input loss discards the partial window. The switch must stay released and the handle must stay closed. No motion is replayed. Physical validation is pending.

启动期间主臂关节轻微挪动时，在原有半秒窗口内自动等待连续 18 帧稳定，最终实测姿态仍须通过原有 8° 接合检查。缺包后重新收集完整读数。保持手柄合拢、悬停解除。接入时不补走等待期间的动作。待现场验证。

## Startup and return · RC22

YAM arm joints use an 8° per-axis window about the final stable disabled reading during gripper calibration and engagement. The 12° absolute folded envelope and model limits remain. Delayed return ticks skip commands and wait for fresh feedback. Arrival requires 2° per joint and 8% jaw travel for 250 ms. A half-second stall, stale CAN feedback or a tracking fault still interrupts return. Hardware verification is pending.

夹爪校准与接入跟随时，YAM 六轴相对本轮电机使能前实测姿态各允许偏差 8°，保留 12° 回折范围和机械行程保护。回位遇单次短延迟跳过该拍，不补发。关节误差在 2° 内且夹爪偏差在行程 8% 内稳定 250 毫秒后确认到位。连续卡顿达到半秒、CAN 反馈过期或失跟仍会中断。待实机验证。

## Short interruptions on the latching switch · RC21

When only ID 7 misses a reply, the last target stays in place. A changed latching signal must remain stable for at least 80 ms across at least three fresh complete sets. All other leader channels must remain present and nearly stationary, and the follower must track with fresh feedback. A partial reply never unlocks the arm. Mixed losses retain the original pause behavior. Return timeouts now identify the timing condition and largest residual.

仅 ID 7 短暂缺包时保持原目标。自锁式开关的新电平须稳定至少 80 毫秒，且收到至少三组独立完整回包。其他主臂通道须持续在线且基本静止，从臂反馈须新鲜并跟上指令。缺包本身不会解锁。混合缺包仍按原保护逻辑处理。回位超时会显示计时原因及最大偏差。待实机验收。

## Hold switch selection

New left and right pairs default to Latching. Recalibration keeps each saved side, including Momentary and Not fitted. To change a mode, check **Change hold mode for this side** and select the actual switch. Pairing commits on side confirmation. A trial override commits only on PASS. Physical validation of this build remains pending.

左右首次配对均默认自锁式。重新标定保留本侧原设置，包括瞬时式和未安装。更换按钮类型时勾选「修改本侧悬停模式」并明确选择。配对时输入侧别确认后保存，试动更改仅在 PASS 后保存。待现场验证。

## Trial recovery introduced in RC19

A single-arm trial paused by missing input continues reading the leader. Once feedback is stable and the switch signal is inactive, support the leader and confirm release if it is still held. Check clearance and support before confirming return separately. No automatic unlock, follow, return or trial acceptance. Physical validation is pending.

单臂试动暂停后继续读主臂。信号恢复稳定且悬停信号已解除时，如主臂仍锁定，请先支撑再单独确认解除。核实路径、夹爪和起点支撑后另行确认回位。不会自行跟随、回位或通过验收。尚待现场验证。

## Inherited from RC18

- New left and right pairs default to **Latching**. Select **Momentary** for a switch that resets when released, or **Not fitted** for an arm without one. Saved profiles retain their own settings.
- During unpowered handle pairing, each leader joint can vary by up to 12° from the first capture. The 18-sample window allows a 3° joint spread and uses the median joint positions. Unsteady samples get two automatic retries. If a pose needs adjustment, repeat only that step. Grip checks, powered control and motion limits are unchanged.
- 左右新配对默认自锁式。松手后信号回落请选择瞬时式，没有按钮请选择未安装。已保存的配对保持不变。手柄标定的六轴姿态相对第一步允许偏差 12°，单次采样中六轴波动范围放宽到 3°。采样晃动自动重读两次，姿态超差只重采当前一步。仍须逐侧现场验收。

## Existing behavior from RC16

- **Motion timing has changed.** Trial and daily operation now ramp from 1.0 to at most 1.6 rad/s with fresh, closely tracking feedback. Return stays capped at 0.35 rad/s. Begin with small movements and commission each side on site.
- The guided trial measures the folded leader pose. Daily alignment allows 8° per joint from the saved pose, within the 12° YAM folded envelope and model limits. The unpowered alignment window is 180 seconds per side. At engagement, the console uses measured positions without rewriting encoder zeros.
- Brief input gaps can recover after three fresh samples within 0.5 seconds. For travel above 5° and up to 10°, additional tracking, jaw and target checks must pass. Longer interruptions require realignment.
- If a hold signal or missing input interrupts a healthy return, the console pauses the return. **Motors may still be powered.** Check clearance and support, then confirm **Continue return and stop**. Interrupted returns do not earn trial approval.
- Offline tests passed on both supported dependency profiles, with simulation and browser checks. Each installation requires physical acceptance.

## Setup and maintenance

- **Guided trial now uses normal travel and speed.** Begin with small movements. The folded posture check still applies at startup. The trial no longer clips motion to the folded envelope or imposes a separate speed cap on the arm or gripper.
- The console shows which joints need alignment before enabling. The first trial measures the supported, folded YAM pose for each side. Only a witnessed PASS saves the reference. Later sessions start relative to the measured engagement pose. Resume retains that origin.
- For a fitted hold button, tap twice about two seconds apart during **Check input**. The result suggests a switch type for each side. A long press can mimic a latching switch. Repeat with short taps if unsure. The check never changes the mode. The interval applies only to this check.
- For maintenance on the same hardware, use **Guided trial** to recalibrate that YAM or change its switch type. Recheck the side and all movements before accepting. Use the existing pairing for normal operation.

## Visual preview and official edition

- The product website uses the interactive WebGL leader and YAM models. The RC25 local console and downloadable offline demo use prerendered illustrations. Actual measurements appear in the local console as numbers.
- The download is available without an account. New Evolution Tech preview imagery is licensed for noncommercial evaluation and for commercial use with purchased genuine ET-102M equipment. Earlier Apache-2.0 rights and upstream licenses continue to apply. See the included ET-102M-Terms.txt.
- The package continues to include MIT-licensed I2RT YAM runtime and simulation assets.

## Ending a guided trial

**Do not use Stop now for a routine return.** An unsupported arm can fall when torque is removed. In RC12 and earlier, the guided trial has no automatic return. Park on a suitable support before ending it.

RC25 offers **Return and stop** in the local guided trial. Release hold, remove the payload, clear the full path and verify mechanical support at the measured starting pose. Confirm on site. The selected YAM returns its six joints, keeps the jaw opening and then releases torque. Hold, stale feedback or a paused trial can make return unavailable. A fault or a direct stop can interrupt the return and remove torque. Keep clear. Never try to catch a falling arm. Return alone cannot pass the trial. Complete all checks, including the supported folded pose, before returning and confirm shutdown before typing PASS.

## Session controls

- **Start / recover** checks the previous shutdown and paired adapters. An unconfirmed shutdown blocks another start. Ubuntu authorization for USB-CAN is separate from motor enable. A trained operator must verify the equipment and motion path, type `ENABLE` locally and select **Enable on site** for each physical start. The gripper cycles fully.
- **Resume following** applies to a paused session. A sustained loss of input pauses both sides. The original controller must confirm fresh feedback and alignment on all selected sides before following can resume.
- **Return and stop** moves each follower back to the pose measured when it engaged, keeping the gripper opening unchanged. Use it only during healthy trial or daily following with hold released and the path clear. There is no automatic obstacle avoidance.
- **Stop now** skips or interrupts the return. Closing the tab leaves the session running. Verify shutdown on the equipment and keep the physical emergency stop within reach.

## Validation

The offline suite covers Python 3.10 and 3.12, MuJoCo simulation and browser sessions with a simulated controller.

Both supported dependency profiles passed 126 runtime and 47 console tests. Simulated loss of leader replies and simulated serial read failures each ran for 30 seconds with healthy simulated follower feedback. A supervised workstation trial returned to its starting pose. Its last recorded run had no missing packets, so these results do not establish physical support during a disconnect. Commission each installation before use.

## Install

Download `et102m-ubuntu-amd64.deb` and `SHA256SUMS` from the [public release](https://github.com/EvolutionTech-Innovation/et-102m/releases/tag/et102m-v1.0.0-rc25-ubuntu1). Keep both files in the same folder and run the following there with an internet connection.

```bash
sha256sum -c SHA256SUMS && sudo apt install ./et102m-ubuntu-amd64.deb
```

Open **ET-102M** from Applications. Launching the console sends no motion commands.

The package SHA-256 is published in the release assets. RC25 has no publisher signature.

## 中文

RC25 为预发布版，每台设备须单独验收。跟随指令上限根据从臂反馈从 1.0 调至最高 1.6 rad/s，回位仍为最高 0.35 rad/s。日常启动允许相对基准偏差 8°，YAM 回折范围为 12°，每侧对齐等待延长到 180 秒。短时缺包后，满足反馈条件才允许最多 10° 的主臂位移。回位暂停期间电机仍可能带力，确认支撑和路径后才能继续。

官网用网格实时渲染。RC25 安装包和离线演示继续用多角度预渲染图，保留关节和线缆定位。新版自有主臂素材可非商用试用，购买正版硬件的客户可搭配所购设备商用。原软件开源许可继续有效。本机控制台包含「日常遥操」，支持中断后对齐恢复、回位并停机和直接停机。Ubuntu 22.04 / 24.04 桌面版（x86-64）共用同一安装包。完整桌面安装、升级和实机验收仍需现场确认。

首次试动按侧测量回折基准，现场验收通过后保存。试动已采用正式行程和速度，请先小幅操作。检查主臂时若安装了悬停按钮，可间隔 2 秒短按两次，按侧查看类型建议。长按可能造成误判，检查不会自动改写配置。日常遥操无需重复此步骤。

请先逐侧完成「配对与试动」。系统授权与电机使能分开进行。每次使能均需受训人员在现场确认并手动输入 `ENABLE`，夹爪会全程开合。回位无自动避障。关闭网页不会停机，请现场核实停机结果。软件按钮不能替代实体急停。
