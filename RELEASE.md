# ET-102M · RC6

**Prerelease for supervised evaluation** · Ubuntu Desktop 22.04 / 24.04 · x86-64 · Package `1.0.0~rc6-1`

[Installation guide](https://evolutiontech-innovation.github.io/et-102m/#download) · [Interactive demo](https://evolutiontech-innovation.github.io/et-102m/#yam) · [Operator guide](https://evolutiontech-innovation.github.io/et-102m/#guide)

RC6 includes a dedicated **Teleoperation** view to the local ET-102M console. Use **Pairing & trial** to commission each side first. This build targets one or two standard I2RT YAM v1 followers with linear DM4310 grippers.

## RC6 visual preview and official edition

- The product website uses the interactive WebGL leader and YAM models. The RC6 local console and downloadable offline demo use prerendered illustrations. Actual measurements appear in the local console as numbers.
- The download is available without an account. New Evolution Tech preview imagery is licensed for noncommercial evaluation and for commercial use with purchased genuine ET-102M equipment. Earlier Apache-2.0 rights and upstream licenses continue to apply. See the included ET-102M-Terms.txt.
- The package continues to include MIT-licensed I2RT YAM runtime and simulation assets.

## Session controls

- **Start / recover** checks the previous shutdown and paired adapters. An unconfirmed shutdown blocks another start. Ubuntu authorization for USB-CAN is separate from motor enable. A trained operator must verify the equipment and motion path, type `ENABLE` locally and select **Enable on site** for each physical start. The gripper cycles fully.
- **Resume following** applies to a paused session. A sustained loss of input pauses both sides. The original controller must confirm fresh feedback and alignment on all selected sides before following can resume.
- **Return and stop** moves each follower back to the pose measured when it engaged, keeping the gripper opening unchanged. Use it only during normal following with hold released and the path clear. There is no automatic obstacle avoidance.
- **Stop now** skips or interrupts the return. Closing the tab leaves the session running. Verify shutdown on the equipment and keep the physical emergency stop within reach.

## Validation

Offline runtime and console tests passed on Python 3.10 and 3.12. Checks also covered MuJoCo simulation, browser sessions with a simulated controller, and APT dependency resolution for fresh installs and RC3 upgrades on both Ubuntu versions.

**On-site validation is pending.** This includes physical desktop installs and upgrades, plus witnessed hardware checks for pairing, motion, recovery, shutdown and emergency stop.

## Install

Download `et102m-ubuntu-amd64.deb` and `SHA256SUMS` from the [public release](https://github.com/EvolutionTech-Innovation/et-102m/releases/tag/et102m-v1.0.0-rc6-ubuntu1). Keep both files in the same folder and run the following there with an internet connection.

```bash
sha256sum -c SHA256SUMS && sudo apt install ./et102m-ubuntu-amd64.deb
```

Open **ET-102M** from Applications. Launching the console sends no motion commands.

The package SHA-256 is published in the release assets. RC6 has no publisher signature.

## 中文

官网用网格实时渲染。RC6 安装包和离线演示继续用多角度预渲染图，保留关节和线缆定位。新版自有主臂素材可非商用试用，购买正版硬件的客户可搭配所购设备商用。原软件开源许可继续有效。本机控制台包含「日常遥操」，支持中断后对齐恢复、回位并停机和直接停止。Ubuntu 22.04 / 24.04 桌面版（x86-64）共用同一安装包。离线测试、模拟控制和依赖解析已通过，实际桌面安装、升级和实机验收仍待完成。

请先逐侧完成「配对与试动」。系统授权与电机使能分开进行。每次使能均需受训人员在现场确认并手动输入 `ENABLE`，夹爪会全程开合。回位无自动避障。关闭网页不会停机，请现场核实停机结果。软件按钮不能替代实体急停。
