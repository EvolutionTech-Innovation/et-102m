# Evolution Tech ET-102M

A 6+1 DoF leader arm for single- and dual-arm teleoperation. Read the leader from Python, explore wiring faults in the browser, or run the local YAM console on Ubuntu.

[**3D product guide**](https://evolutiontech-innovation.github.io/et-102m/) · [Ubuntu download](https://github.com/EvolutionTech-Innovation/et-102m/releases/download/et102m-v1.0.0-rc25-ubuntu1/et102m-ubuntu-amd64.deb) · [Release notes](RELEASE.md) · [中文](#中文)

> **Fall hazard.** Stop now removes torque without returning. Use Return and stop only with a clear path and mechanical support at the starting pose. Faults may also remove torque. If the leader connection fails, check support and power before recovery. A lost connection does not trigger automatic return.
>
> **RC25 is a prerelease for supervised evaluation.** The six-axis command cap now reaches 1.6 rad/s under close tracking. Begin with small movements. Verify recovery and return on each installation before beginning work. The public demo uses example data and cannot move a robot.

**RC25 update** · Duplicate or malformed leader replies during active use interrupt following. The controller rejects the affected reading and waits for operator-confirmed recovery. See [recovery behavior and limitations](RELEASE.md#leader-link-recovery).

![English-language YAM console with simulated feedback](docs/media/console-en.png)

*Simulated feedback. Check clearance and shutdown at the equipment.*

## Choose a starting point

| Goal | Start here |
| --- | --- |
| Explore a joint or trace a possible cable fault | [Interactive demonstration](https://evolutiontech-innovation.github.io/et-102m/#diagnostics) · [Cable guide](console/ET-102M_Cable_Guide.pdf) |
| Read six joint angles, handle position and button level | [Python SDK](sdk/) · [Examples](sdk/examples/) |
| Use the local operator console | [Ubuntu installation](https://evolutiontech-innovation.github.io/et-102m/#download) · [Commissioning guide](console/runtime/README.md) |
| Modify the application | [Console](console/) · [YAM runtime](console/runtime/) · [Build instructions](packaging/) |

## Install on Ubuntu

Use native Ubuntu Desktop 22.04 or 24.04 on Intel or AMD x86-64. Both use the same package. Each standard YAM v1 needs a linear DM4310 gripper and its own USB-CAN adapter with a unique serial number. YAM Pro, Ultra and other gripper types are outside this release.

Download [et102m-ubuntu-amd64.deb](https://github.com/EvolutionTech-Innovation/et-102m/releases/download/et102m-v1.0.0-rc25-ubuntu1/et102m-ubuntu-amd64.deb) and [SHA256SUMS](https://github.com/EvolutionTech-Innovation/et-102m/releases/download/et102m-v1.0.0-rc25-ubuntu1/SHA256SUMS) into one folder. Open a terminal there and run the following. Internet access is needed for system dependencies.

```bash
sha256sum -c SHA256SUMS && sudo apt install ./et102m-ubuntu-amd64.deb
```

RC25 has an integrity checksum and no publisher signature. Open **ET-102M** from Applications. The console runs on the same computer. No GitHub account, activation code or recurring online check is required.

## First session

1. In **YAM → Pairing & trial**, follow the [connection checks](https://evolutiontech-innovation.github.io/et-102m/#test) and [pairing guide](https://evolutiontech-innovation.github.io/et-102m/#pair). Commission one side at a time. For a fitted hold button, use **Check input** and tap twice about two seconds apart. Review the suggested type for that side. New pairs default to **Latching**. Choose **Momentary** if the signal resets on release, or **Not fitted** if there is no switch. Each side remembers its saved setting.
2. **The guided trial uses normal travel and speed. Begin with small movements.** A trained operator must verify the physical side, clear the motion path and keep the emergency stop within reach. Ubuntu may request permission to configure USB-CAN. Each physical start separately requires the operator to type `ENABLE` and select **Enable on site**. The gripper cycles through its full travel.
3. After a witnessed trial for each side, use **Teleoperation** for subsequent sessions. End the session from the console and verify shutdown at the equipment. **Closing the browser leaves the controller running.** Software controls cannot replace a physical emergency stop.

## Licensing

The original Evolution Tech software in this repository is released under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) and [official edition terms](console/ET-102M-Terms.txt) for the new illustrations. The [YAM subset](console/runtime/vendor/I2RT-LICENSE) retains its MIT license. [Illustration credits](console/web/model/MODEL.md).

## 中文

ET-102M HD 主臂提供[只读 Python SDK](sdk/)、[本机遥操程序](console/)和[三维故障演示](https://evolutiontech-innovation.github.io/et-102m/#diagnostics)。支持单臂、双臂，适配标准 I2RT YAM v1 和直线 DM4310 夹爪。Ubuntu 22.04 / 24.04 桌面版（x86-64）共用一个[安装包](https://evolutiontech-innovation.github.io/et-102m/#download)。免登录、免激活，首次安装需要联网补齐系统依赖。新版自有素材可非商用试用，购买正版硬件的客户可配合其设备商用。详见安装包内的授权说明。

**防坠落提醒**　直接停机不回位，故障也可能卸力。正常结束试动前请解除悬停，确认路径清空且起始位有可靠支撑，再选回位并停机。RC12 单臂试动没有自动回位。

新配对默认选中**自锁式**。松手后信号回落时选**瞬时式**，没有悬停按钮选**未安装**。已配对的左右侧各自沿用原设置。

**RC25 是预发布版，每台设备须单独验收。** 跟随指令上限已提高至 1.6 rad/s。 请由受训人员在现场完成逐侧配对和试动。检查主臂时可间隔 2 秒短按两次，按侧核对悬停按钮类型。试动和日常遥操使用相同行程与速度，请从小幅动作开始。使能时夹爪会全程开合。关闭网页不会停机，结束操作请在控制台停机并现场确认。自研软件按 Apache-2.0 开源，商标、图形与主臂展示模型单独保留权利，第三方组件沿用各自许可。
