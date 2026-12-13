import logging
import os
import struct
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Optional, Protocol, Sequence, Tuple

import can
import numpy as np


from i2rt.motor_drivers.can_interface import CanInterface
from i2rt.motor_drivers.motor_check import run_startup_checks
from i2rt.motor_drivers.utils import (
    FeedbackFrameInfo,
    MotorErrorCode,
    MotorInfo,
    MotorType,
    ReceiveMode,
    float_to_uint,
    uint_to_float,
)

from i2rt.utils.utils import RateRecorder

log_level = os.getenv("LOGLEVEL", "ERROR").upper()

# if no log_level is set, set it to WARNING
logging.basicConfig(level=log_level)

# set control frequence
CONTROL_FREQ = 250
CONTROL_PERIOD = 1.0 / CONTROL_FREQ  # 4 ms

EXPECTED_CONTROL_PERIOD = 0.007
REPORT_INTERVAL = 30.0


class ControlMode:
    MIT = "MIT"
    POS_VEL = "POS_VEL"
    VEL = "VEL"

    @classmethod
    def get_id_offset(cls, control_mode: str) -> int:
        if control_mode == cls.MIT:
            return 0x000
        elif control_mode == cls.POS_VEL:
            return 0x100
        elif control_mode == cls.VEL:
            return 0x200
        else:
            raise ValueError(f"Control mode '{control_mode}' not recognized.")


######### for passive encoder #########
@dataclass
class PassiveEncoderInfo:
    """The encoder report."""

    id: int
    """The device number, uint8."""
    position: float
    """Position, in radian (encoder) or axis [-1, 1] center 0 (joystick analog)."""
    velocity: float
    """Velocity, in radian/s."""
    io_inputs: List[bool]
    """The discrete inputs, list of boolean."""


class PassiveEncoderReader:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("YAM teaching handles are not supported by this SDK subset.")


class EncoderChain:
    def __init__(self, encoder_ids: List[int], encoder_interface: PassiveEncoderReader):
        self.encoder_ids = encoder_ids
        self.encoder_interface = encoder_interface

    def read_states(self) -> List[PassiveEncoderInfo]:
        return [self.encoder_interface.read_encoder(encoder_id) for encoder_id in self.encoder_ids]


class DMSingleMotorCanInterface(CanInterface):
    """Class for CAN interface with a single motor."""

    def __init__(
        self,
        control_mode: str = ControlMode.MIT,
        channel: str = "PCAN_USBBUS1",
        bustype: str = "socketcan",
        bitrate: int = 1000000,
        receive_mode: ReceiveMode = ReceiveMode.p16,
        name: str = "default_can_DM_interface",
        use_buffered_reader: bool = False,
    ):
        super().__init__(
            channel, bustype, bitrate, receive_mode=receive_mode, name=name, use_buffered_reader=use_buffered_reader
        )
        self.control_mode = control_mode
        self.cmd_idoffset = ControlMode.get_id_offset(self.control_mode)
        self.receive_mode = receive_mode

    def _get_frame_id(self, motor_id: int) -> int:
        """Calculate the Control Frame ID for a given motor."""
        return self.cmd_idoffset + motor_id

    def motor_on(self, motor_id: int, motor_type: str) -> None:
        """Turn on the motor.

        Args:
            motor_id (int): The ID of the motor to turn on.
        """
        current_level = logging.getLogger().getEffectiveLevel()
        logging.getLogger().setLevel(logging.ERROR)

        id = motor_id  # self._get_frame_id(motor_id)
        data = [0xFF] * 7 + [0xFC]

        message = self._send_message_get_response(id, motor_id, data)

        # ET-102M: preserve a hardware fault. Do not clear and re-enable automatically.
        logging.getLogger().setLevel(current_level)
        motor_info = self.parse_recv_message(message, motor_type)
        return motor_info

    def clean_error(self, motor_id: int) -> None:
        raise RuntimeError("Unavailable in the ET-102M runtime")


    def motor_off(self, motor_id: int) -> None:
        """Turn off the motor.

        Args:
            motor_id (int): The ID of the motor to turn off.
        """
        id = self._get_frame_id(motor_id)
        data = [0xFF] * 7 + [0xFD]
        message = self._send_message_get_response(id, motor_id, data)
        if len(message.data) != 8 or (message.data[0] >> 4) != MotorErrorCode.disabled:
            raise RuntimeError(f"Motor {motor_id} did not report disabled")

    def save_zero_position(self, motor_id: int) -> None:
        raise RuntimeError("Unavailable in the ET-102M runtime")

        # message = self._receive_message(timeout=0.5)

    def set_control(
        self,
        motor_id: int,
        motor_type: str,
        pos: float,
        vel: float,
        kp: float,
        kd: float,
        torque: float,
    ) -> FeedbackFrameInfo:
        """Set the control of the motor and return its status.

        Args:
            motor_id (int): The ID of the motor. Check GUI for the CAN ID.
            motor_type (str): The type of the motor. Check MotorType class for available motor types.
            pos (float): The target position value.
            vel (float): The target velocity value.
            kp (float): The proportional gain value.
            kd (float): The derivative gain value.
            torque (float): The target torque value.

        Returns:
            FeedbackFrameInfo: The current state of the motor, including motor id, error code, position, velocity, torque, temperature.
        """
        frame_id = self._get_frame_id(motor_id)
        # Prepare the CAN message
        data = bytearray(8)
        if self.control_mode == ControlMode.MIT:
            const = MotorType.get_motor_constants(motor_type)

            if not np.isfinite(pos) or not (const.POSITION_MIN <= pos <= const.POSITION_MAX):
                raise ValueError(f"Motor {motor_id} position command outside register range")
            pos_tmp = float_to_uint(pos, const.POSITION_MIN, const.POSITION_MAX, 16)
            vel_tmp = float_to_uint(vel, const.VELOCITY_MIN, const.VELOCITY_MAX, 12)
            kp_tmp = float_to_uint(kp, const.KP_MIN, const.KP_MAX, 12)
            kd_tmp = float_to_uint(kd, const.KD_MIN, const.KD_MAX, 12)
            tor_tmp = float_to_uint(torque, const.TORQUE_MIN, const.TORQUE_MAX, 12)

            # "& 0xFF" (bitwise AND with 0xFF) is used to ensure that only the lowest 8 bits (one byte) of a value are kept,
            # and any higher bits are discarded.
            data[0] = (pos_tmp >> 8) & 0xFF
            data[1] = pos_tmp & 0xFF
            data[2] = (vel_tmp >> 4) & 0xFF
            data[3] = ((vel_tmp & 0xF) << 4) | (kp_tmp >> 8)
            data[4] = kp_tmp & 0xFF
            data[5] = (kd_tmp >> 4) & 0xFF
            data[6] = ((kd_tmp & 0xF) << 4) | (tor_tmp >> 8)
            data[7] = tor_tmp & 0xFF
        elif self.control_mode == ControlMode.VEL:
            # system will only response to vel command
            can_data = struct.pack("<f", vel)
            data[0:4] = can_data[0:4]
        else:
            # Without this, an unencodable mode falls through and transmits the zero-initialised
            # bytearray above -- a valid frame commanding nothing, on every motor, with no error
            # anywhere. ControlMode.get_id_offset already refuses an unknown mode this way; POS_VEL
            # passes that one (it has a frame id) and reaches here, which is the gap.
            raise ValueError(
                f"cannot encode a command in {self.control_mode}: set_control implements MIT and VEL "
                "only, and any other mode would silently transmit an all-zero frame."
            )

        # Send the CAN message
        message = self._send_message_get_response(frame_id, motor_id, data, max_retry=15)

        # Parse the received message to extract motor information
        motor_info = self.parse_recv_message(message, motor_type)
        return motor_info

    def parse_recv_message(
        self, message: can.Message, motor_type: str, ignore_error: bool = False
    ) -> FeedbackFrameInfo:
        """Parse the received message to extract motor information.

        Args:
            message (can.Message): The received message.

        Returns:
            FeedbackFrameInfo: The current state of the motor.
        """
        data = message.data
        error_int = (data[0] & 0xF0) >> 4  # TODO: error code seems incorrect, double check

        # convert error into hex
        error_hex = hex(error_int)
        error_message = MotorErrorCode.get_error_message(error_int)

        motor_id_of_this_response = self.receive_mode.to_motor_id(message.arbitration_id)
        if error_hex != "0x1":
            logging.warning(
                f"motor id: {motor_id_of_this_response}, error: {error_message} at {self.name} and channel {self.bus.channel_info}"
            )
            if not ignore_error:
                logging.error(
                    f"motor id: {motor_id_of_this_response}, error: {error_message} at {self.name} and channel {self.bus.channel_info}"
                )
                raise RuntimeError(
                    f"Motor error detected: motor id: {motor_id_of_this_response}, error: {error_message}"
                )
        p_int = (data[1] << 8) | data[2]
        v_int = (data[3] << 4) | (data[4] >> 4)
        t_int = ((data[4] & 0xF) << 8) | data[5]
        temporature_mos = data[6]
        temperature_rotor = data[7]

        const = MotorType.get_motor_constants(motor_type)
        position = uint_to_float(p_int, const.POSITION_MIN, const.POSITION_MAX, 16)
        velocity = uint_to_float(v_int, const.VELOCITY_MIN, const.VELOCITY_MAX, 12)
        torque = uint_to_float(t_int, const.TORQUE_MIN, const.TORQUE_MAX, 12)
        temperature_mos = float(temporature_mos)
        temperature_rotor = float(temperature_rotor)

        return FeedbackFrameInfo(
            id=motor_id_of_this_response,
            error_code=error_hex,
            error_message=error_message,
            position=position,
            velocity=velocity,
            torque=torque,
            temperature_mos=temperature_mos,
            temperature_rotor=temperature_rotor,
        )


@dataclass
class MotorCmd:
    type: str = "pos_vel_torque"
    pos: float = 0.0
    vel: float = 0.0
    torque: float = 0.0
    kp: float = 0.0
    kd: float = 0.0


class MotorChain(Protocol):
    """Class for CAN interface with multiple motors."""

    def __len__(self) -> int:
        """Get the number of motors in the chain."""
        raise NotImplementedError

    def set_commands(
        self,
        torques: np.ndarray,
        pos: Optional[np.ndarray] = None,
        vel: Optional[np.ndarray] = None,
        kp: Optional[np.ndarray] = None,
        kd: Optional[np.ndarray] = None,
    ) -> List[MotorInfo]:
        """Set commands to the motors in the chain."""
        raise NotImplementedError


# ET-102M: installed per worker before connecting a physical follower.
active_chain = None

def startup_guard():
    raise RuntimeError("Use the ET-102M supervisor to power YAM motors")


class DMChainCanInterface(MotorChain):
    def __init__(
        self,
        motor_list: List[Tuple[int, str]],
        motor_offset: np.ndarray,
        motor_direction: np.ndarray,
        channel: str = "PCAN_USBBUS1",
        bitrate: int = 1000000,
        start_thread: bool = True,  # If true, will start the internal motor reading loop
        motor_chain_name: str = "default_motor_chain",
        receive_mode: ReceiveMode = ReceiveMode.p16,
        control_mode: ControlMode = ControlMode.MIT,
        get_same_bus_device_driver: Optional[Callable] = None,
        use_buffered_reader: bool = False,  # buffered reader is not very stable, the latest encoder fix allows us to use the non-buffered reader
        report_interval: float = REPORT_INTERVAL,
        control_freq: float = CONTROL_FREQ,  # Control loop frequency (Hz), used for the CAN bandwidth check
        enable_auto_recovery: bool = False,  # if True, try to clean+re-enable errored motors in the control loop instead of failing fast
        check_motor_types: bool = False,  # read Gr and refuse a chain not holding its declared motor types
        check_motor_config: bool = False,  # ET-102M: compare only, never repair
        loop_critical_motor_ids: Optional[Sequence[int]] = None,  # motors whose feedback the caller's loop acts on
    ):
        assert not use_buffered_reader, (
            "buffered reader is not very stable, the latest encoder fix allows us to use the non-buffered reader"
        )
        assert len(motor_list) > 0
        assert len(motor_list) == len(motor_offset) == len(motor_direction), (
            f"len{len(motor_list)}, len{len(motor_offset)}, len{len(motor_direction)}"
        )
        motor_ids = [motor_id for motor_id, _ in motor_list]
        assert motor_ids == sorted(set(motor_ids)), (
            f"motor_list IDs must be strictly ascending (unique), got {motor_ids}"
        )
        self.motor_list = motor_list
        # float dtype so a homing routine can write a radian zero offset (see set_zero_position)
        self.motor_offset = np.array(motor_offset, dtype=float)
        self.motor_direction = np.array(motor_direction)
        self.channel = channel
        # Read live each control-loop iteration; must be set before _motor_on()/start_thread() since
        # some callers (e.g. _get_gripper_only_robot) start the thread inside this constructor.
        self.enable_auto_recovery = enable_auto_recovery
        logging.info(f"Channel: {channel}, Bitrate: {bitrate}")
        # Last moment the bus is idle: everything above is pure Python, and the branch below opens the
        # socket. Register reads need an idle bus, so there is no later window -- see motor_check's
        # module docstring. Which checks may run, and in what order, is run_startup_checks' business:
        # both rules have to hold for every caller, and this is not the only call site.
        run_startup_checks(
            channel,
            motor_list,
            check_motor_types=check_motor_types,
            check_motor_config=check_motor_config,
            control_mode=control_mode,
            loop_critical_motor_ids=loop_critical_motor_ids,
            # ET-102M: keep checks active, forbid nonvolatile repairs.
            repair=False,
        )
        if "can" in channel:
            self.motor_interface = DMSingleMotorCanInterface(
                channel=channel,
                bustype="socketcan",
                receive_mode=receive_mode,
                name=motor_chain_name,
                control_mode=control_mode,
                use_buffered_reader=use_buffered_reader,
            )
        else:
            self.motor_interface = DMSingleMotorCanInterface(
                channel=channel,
                bitrate=bitrate,
                name=motor_chain_name,
                use_buffered_reader=use_buffered_reader,
            )
        # CAN bus bandwidth check with 1.1x safety factor
        CAN_FRAME_BITS = 130  # approximate bits per CAN 2.0A frame including overhead
        frames_per_cycle = len(motor_list) * 2  # send + receive per motor
        bits_per_second = frames_per_cycle * CAN_FRAME_BITS * control_freq
        max_bits_per_second = bitrate / 1.1
        if bits_per_second > max_bits_per_second:
            max_safe_freq = max_bits_per_second / (frames_per_cycle * CAN_FRAME_BITS)
            logging.warning(
                f"CAN bus bandwidth exceeded: {bits_per_second:.0f} bps > {max_bits_per_second:.0f} bps "
                f"(bitrate={bitrate}, motors={len(motor_list)}, freq={control_freq}Hz). "
                f"Max safe frequency: {max_safe_freq:.0f} Hz"
            )

        self.state = None
        self.state_lock = threading.Lock()
        self._feedback_sequence = -1
        self._feedback_timestamp_ns = 0
        self._feedback_monotonic_ns = 0
        self._control_thread: Optional[threading.Thread] = None
        self._report_interval = report_interval
        self._rate_recorder = RateRecorder(name=self, report_interval=report_interval)

        self.same_bus_device_states = None
        self.same_bus_device_lock = threading.Lock()

        with self.same_bus_device_lock:
            if get_same_bus_device_driver is not None:
                self.same_bus_device_driver = get_same_bus_device_driver(self.motor_interface)
            else:
                self.same_bus_device_driver = None

            if self.same_bus_device_driver is not None:
                drained = self.motor_interface._drain_bus(timeout_s=0.2)
                if drained:
                    logging.info(f"Drained {drained} stale frames before motor bring-up")

            self.absolute_positions = None
            self._motor_on()
        starting_command = []
        for motor_state in self.state:
            starting_command.append(MotorCmd(torque=motor_state.torque))
        logging.info(f"Initializing motorchain with starting command: {starting_command}")
        self.commands = starting_command
        self.command_lock = threading.RLock()

        self.start_thread_flag = False
        if start_thread:
            self.start_thread()

    @property
    def comm_freq(self) -> float:
        return self._rate_recorder.last_rate

    def __repr__(self) -> str:
        return f"DMChainCanInterface(channel={self.channel})"

    def _update_absolute_positions(self, motor_feedback: List[MotorInfo]) -> None:
        init_mode = False
        if self.absolute_positions is None:
            self.absolute_positions = np.zeros(len(self.motor_list))
            init_mode = True

        for idx, motor_info in enumerate(self.motor_list):
            _motor_id, motor_type = motor_info
            const = MotorType.get_motor_constants(motor_type)
            position_min = const.POSITION_MIN
            position_max = const.POSITION_MAX
            position_range = position_max - position_min

            # Current position from feedback
            current_position = motor_feedback[idx].position

            # Previous absolute position
            previous_position = self.absolute_positions[idx]

            # Handle wrap-around
            delta_position = current_position - (previous_position % position_range)
            if delta_position > position_range / 2:  # Wrap backward
                delta_position -= position_range
            elif delta_position < -position_range / 2:  # Wrap forward
                delta_position += position_range

            if init_mode:
                self.absolute_positions[idx] = current_position
            else:
                self.absolute_positions[idx] += delta_position

    def __len__(self):
        return len(self.motor_list)

    def _joint_position_real_to_sim(self, joint_position_real: float) -> float:
        return (joint_position_real - self.motor_offset) * self.motor_direction

    def _joint_position_real_to_sim_idx(self, joint_position_real: float, idx: int) -> float:
        return (joint_position_real - self.motor_offset[idx]) * self.motor_direction[idx]

    def _joint_position_sim_to_real_idx(self, joint_position_sim: float, idx: int) -> float:
        return joint_position_sim * self.motor_direction[idx] + self.motor_offset[idx]

    def _motor_on(self) -> None:
        global active_chain
        active_chain = self
        started_ns = None
        motor_feedback = []
        self.motor_interface._drain_bus(timeout_s=0.05)
        for motor_id, motor_type in self.motor_list:
            logging.info(f"Turning on motor_id: {motor_id}, motor_type: {motor_type}")
            time.sleep(0.003)
            startup_guard()
            if started_ns is None:
                started_ns=time.monotonic_ns()
            motor_feedback.append(self.motor_interface.motor_on(motor_id, motor_type))
        self._commit_feedback(motor_feedback,started_ns)
        self.running = True

    def _commit_feedback(self, motor_feedback: List[FeedbackFrameInfo], started_ns: int) -> None:
        """Commit one complete received batch with a source sequence and host receipt time."""
        if not 0<=time.monotonic_ns()-started_ns<100_000_000:
            raise RuntimeError("CAN feedback batch expired before completion")
        if len(motor_feedback) != len(self.motor_list):
            raise RuntimeError("Incomplete CAN feedback batch")
        if [feedback.id for feedback in motor_feedback] != [motor[0] for motor in self.motor_list]:
            raise RuntimeError("CAN feedback IDs do not match the configured chain")
        if any(feedback.error_code != "0x1" for feedback in motor_feedback):
            raise RuntimeError("CAN feedback contains a motor fault or disabled motor")
        if not all(
            np.all(np.isfinite([feedback.position, feedback.velocity, feedback.torque, feedback.temperature_rotor, feedback.temperature_mos])) for feedback in motor_feedback
        ):
            raise RuntimeError("Non-finite CAN feedback")
        if any(max(m.temperature_rotor, m.temperature_mos) >= 55 for m in motor_feedback):
            hot = max(motor_feedback, key=lambda m: max(m.temperature_rotor, m.temperature_mos))
            raise RuntimeError(f"YAM thermal guard / 温度保护 ID {hot.id} "
                               f"{max(hot.temperature_rotor, hot.temperature_mos):.0f}°C. Support the arm and stop.")
        timestamp_ns = time.time_ns()
        with self.state_lock:
            if started_ns <= self._feedback_monotonic_ns:
                raise RuntimeError("CAN feedback monotonic clock did not advance")
            self._update_absolute_positions(motor_feedback)
            self.state = motor_feedback
            self._feedback_sequence += 1
            self._feedback_timestamp_ns = timestamp_ns
            self._feedback_monotonic_ns = started_ns

    def start_thread(self) -> None:
        if self.start_thread_flag:
            return
        logging.info("starting separate thread for control loop")
        self._control_thread = threading.Thread(target=self._set_torques_and_update_state)
        self._control_thread.start()
        self.start_thread_flag = True
        time.sleep(0.1)
        while self.state is None:
            time.sleep(0.1)
            logging.info("waiting for the first state")

    def _set_torques_and_update_state(self) -> None:
        """
        Control loop for updating motor torques and states at a fixed frequency.
        If step_time > EXPECTED_CONTROL_PERIODs, it will report the number of step_time > EXPECTED_CONTROL_PERIODs and mean step_time every REPORT_INTERVAL seconds.
        """
        last_step_time = time.time()
        step_time_exceed_count = 0
        step_time_sum = 0.0
        step_time_count = 0
        max_step_time = 0.0
        report_start_time = time.time()
        with self._rate_recorder:
            while self.running:
                try:
                    curr_time = time.time()
                    step_time = curr_time - last_step_time
                    last_step_time = curr_time

                    # Statistics
                    step_time_sum += step_time
                    step_time_count += 1
                    max_step_time = max(max_step_time, step_time)
                    if step_time > EXPECTED_CONTROL_PERIOD:
                        step_time_exceed_count += 1

                    # If step_time > EXPECTED_CONTROL_PERIOD, report every report_interval seconds
                    if step_time_exceed_count > 0 and curr_time - report_start_time >= self._report_interval:
                        mean_step_time = step_time_sum / step_time_count if step_time_count > 0 else 0.0
                        logging.info(
                            f"[{self} {self._report_interval}s Report] step_time > {EXPECTED_CONTROL_PERIOD}s: {step_time_exceed_count} times, mean step_time: {mean_step_time:.6f} s, max step_time: {max_step_time:.6f} s"
                        )
                        step_time_exceed_count = 0
                        step_time_sum = 0.0
                        step_time_count = 0
                        max_step_time = 0.0
                        report_start_time = curr_time

                    # Update state
                    with self.command_lock:
                        try:
                            started_ns=time.monotonic_ns()
                            motor_feedback = self._set_commands(self.commands)
                        except RuntimeError as e:
                            if self.enable_auto_recovery and "Motor error detected" in str(e):
                                logging.warning(f"Motor error in control loop, attempting recovery: {e}")
                                if self._try_recover_motors():
                                    logging.warning("Motor recovery successful, continuing control loop")
                                    continue
                                self.running = False
                                raise
                            raise

                        errors = np.array([motor_feedback[i].error_code != "0x1" for i in range(len(motor_feedback))])
                        if np.any(errors):
                            if self.enable_auto_recovery:
                                logging.warning(f"Motor errors detected in feedback: {errors}, attempting recovery")
                                if self._try_recover_motors(motor_feedback):
                                    logging.warning("Motor recovery successful, continuing control loop")
                                    continue
                            self.running = False
                            logging.error(f"motor errors: {errors}")
                            raise Exception(f"motor errors detected: {errors}, stopping control loop")

                    self._commit_feedback(motor_feedback,started_ns)
                    if self.same_bus_device_driver is not None:
                        time.sleep(0.001)
                        with self.same_bus_device_lock:
                            # assume the same bus device is a passive input device (no commands to send) for now.
                            self.same_bus_device_states = self.same_bus_device_driver.read_states()
                    time.sleep(0.0005)  # yield GIL so other threads can acquire locks
                    self._rate_recorder.track()
                except Exception as e:
                    print(f"DM Error in control loop: {e}")
                    self.running = False
                    raise e

    def _try_recover_motors(self, motor_feedback: Optional[List[MotorInfo]] = None, max_retries: int = 3) -> bool:
        raise RuntimeError("Unavailable in the ET-102M runtime")

    def _set_commands(self, commands: List[MotorCmd]) -> List[MotorInfo]:
        motor_feedback = []
        for idx, motor_info in enumerate(self.motor_list):
            motor_id, motor_type = motor_info
            torque = commands[idx].torque * self.motor_direction[idx]
            pos = self._joint_position_sim_to_real_idx(commands[idx].pos, idx)

            vel = commands[idx].vel * self.motor_direction[idx]
            kp = commands[idx].kp
            kd = commands[idx].kd
            try:
                fd_back = self.motor_interface.set_control(
                    motor_id=motor_id,
                    motor_type=motor_type,
                    pos=pos,
                    vel=vel,
                    kp=kp,
                    kd=kd,
                    torque=torque,
                )
            except Exception as e:
                logging.error(f"{idx}th motor at DMChainCanInterface {self} failed with info {motor_info}")
                raise e

            motor_feedback.append(fd_back)
        return motor_feedback

    def read_states(self, torques: Optional[np.ndarray] = None) -> List[MotorInfo]:
        with self.state_lock:
            return self._read_states_locked(torques)

    def get_feedback_snapshot(self) -> Dict[str, Any]:
        """Read an atomic feedback snapshot; reading never creates a new sample."""
        with self.state_lock:
            if self.state is None or self._feedback_timestamp_ns <= 0:
                raise RuntimeError("No complete CAN feedback batch")
            return {
                "sequence": self._feedback_sequence,
                "timestamp_ns": self._feedback_timestamp_ns,
                "monotonic_ns": self._feedback_monotonic_ns,
                "motor_states": self._read_states_locked(),
            }

    def _read_states_locked(self, torques: Optional[np.ndarray] = None) -> List[MotorInfo]:
        motor_infos = []
        timestamp = self._feedback_timestamp_ns / 1e9
        for idx in range(len(self.motor_list)):
            state = self.state[idx]
            motor_infos.append(
                MotorInfo(
                    id=state.id,
                    error_code=state.error_code,
                    target_torque=torques[idx] if torques is not None else 0.0,
                    vel=state.velocity * self.motor_direction[idx],
                    eff=state.torque * self.motor_direction[idx],
                    pos=self._joint_position_real_to_sim_idx(self.absolute_positions[idx], idx),
                    temp_rotor=state.temperature_rotor,
                    temp_mos=state.temperature_mos,
                    timestamp=timestamp,
                )
            )
        return motor_infos

    def set_zero_position(self, motor_idx: int) -> None:
        raise RuntimeError("Unavailable in the ET-102M runtime")

    def set_commands(
        self,
        torques: np.ndarray,
        pos: Optional[np.ndarray] = None,
        vel: Optional[np.ndarray] = None,
        kp: Optional[np.ndarray] = None,
        kd: Optional[np.ndarray] = None,
        get_state: bool = True,
    ) -> List[MotorInfo]:
        command = []
        for idx in range(len(self.motor_list)):
            command.append(
                MotorCmd(
                    torque=torques[idx],
                    pos=pos[idx] if pos is not None else 0.0,
                    vel=vel[idx] if vel is not None else 0.0,
                    kp=kp[idx] if kp is not None else 0.0,
                    kd=kd[idx] if kd is not None else 0.0,
                )
            )
        with self.command_lock:
            self.commands = command
        if get_state:
            return self.read_states(torques=torques)

    def get_same_bus_device_states(self) -> Any:
        with self.same_bus_device_lock:
            return self.same_bus_device_states

    def close(self) -> None:
        self.running = False
        if self._control_thread is not None and self._control_thread is not threading.current_thread():
            self._control_thread.join(timeout=2.0)
            if self._control_thread.is_alive():
                raise RuntimeError("CAN control thread did not stop before bus shutdown")
        self.motor_interface.close()
