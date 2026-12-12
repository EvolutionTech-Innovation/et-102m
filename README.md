# Evolution Tech ET-102M

Pair an ET-102M HD leader arm with a standard I2RT YAM v1 to control six joints and a gripper. Connect a second pair for dual-arm teleoperation on the same Ubuntu workstation. The console runs locally and shows joint positions and gripper opening for the selected side.

[Explore the 3D models](https://evolutiontech-innovation.github.io/et-102m/) · [Operator guide](https://evolutiontech-innovation.github.io/et-102m/#guide) · [RC4 release notes](RELEASE.md) · [中文](#中文)

> [!IMPORTANT]
> **RC4 is a prerelease for supervised evaluation.** Offline tests and simulations passed. Installation on physical Ubuntu desktops and operation with real arms still require on-site validation. The online demo cannot move hardware.

![Local ET-102M teleoperation console showing simulated YAM feedback](docs/media/console.png)

*Teleoperation view with simulated feedback. The model cannot confirm physical clearance or motor shutdown.*

## Install on Ubuntu

Use native Ubuntu Desktop 22.04 or 24.04 on Intel or AMD x86-64. Both releases use the same package. Each standard YAM v1 needs a linear DM4310 gripper and its own USB-CAN adapter with a unique serial number. YAM Pro, Ultra and other gripper types are outside this release.

**Customer access required.** Accept the invitation to the download repository and sign in to GitHub with the invited account. A 404 can mean the account lacks access.

Download [et102m-ubuntu-amd64.deb](https://github.com/EvolutionTech-Innovation/et-102m-releases/releases/download/et102m-v1.0.0-rc4-ubuntu1/et102m-ubuntu-amd64.deb) and [SHA256SUMS](https://github.com/EvolutionTech-Innovation/et-102m-releases/releases/download/et102m-v1.0.0-rc4-ubuntu1/SHA256SUMS) into the same folder. Stay online for system dependencies. From that folder, run the following to verify the download before installing.

```bash
sha256sum -c SHA256SUMS && sudo apt install ./et102m-ubuntu-amd64.deb
```

The checksum detects changes to the package. RC4 has no publisher signature.

Open **ET-102M** from Applications. The first launch runs offline checks and opens the console in your browser on the same workstation. Keep the console local. Opening it sends no motion commands.

## First session

1. In **YAM → Pairing & trial**, follow the [connection checks](https://evolutiontech-innovation.github.io/et-102m/#test) and [pairing guide](https://evolutiontech-innovation.github.io/et-102m/#pair). Calibrate and check one side at a time with the follower powered off.
2. **The guided trial moves hardware.** A trained operator must verify the physical side, clear the motion path and keep the emergency stop within reach. Ubuntu may request permission to configure USB-CAN. Each physical start separately requires the operator to type `ENABLE` and select **Enable on site**. The gripper cycles through its full travel.
3. After a witnessed trial for each side, use **Teleoperation** for subsequent sessions. End the session from the console and verify shutdown at the equipment. **Closing the browser leaves the controller running.** Software controls cannot replace a physical emergency stop.

## 中文

ET-102M HD 主臂支持单臂或双臂本机遥操，适配标准 I2RT YAM v1 和直线 DM4310 夹爪。Ubuntu 22.04 / 24.04 桌面版（x86-64）共用一个[安装包](https://evolutiontech-innovation.github.io/et-102m/#download)。

安装包仅供已获授权的客户下载。请先接受仓库邀请并登录对应的 GitHub 账号。

**RC4 为预发布版。** 已通过离线测试和模拟验证，真实桌面安装与实机运行仍待现场验收。网页演示和上图使用模拟数据。安装后从应用菜单打开 **ET-102M**，按[配对指南](https://evolutiontech-innovation.github.io/et-102m/#pair)逐侧检查和试动。

试动会驱动实机，夹爪会全程开合。USB-CAN 接口配置授权与电机使能分开进行。每次使能都须由受训人员在现场核实设备、清空运动范围、确保可随时急停，再手动输入 `ENABLE` 并点击「现场使能」。关闭网页不会停机，请在本机控制台结束会话并现场确认停机结果。
