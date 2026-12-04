#!/usr/bin/env python3
"""Brief, explicitly invoked fan spin check. Never performs a GPU load test."""

import argparse
import ctypes as c
import os
import signal
import time


def validate_fan_check(api, device):
    temperature = c.c_uint()
    api(
        "nvmlDeviceGetTemperature",
        [c.c_void_p, c.c_uint, c.POINTER(c.c_uint)],
        device,
        0,
        c.byref(temperature),
    )
    if temperature.value >= 60:
        raise RuntimeError(
            "This check is for an idle GPU below 60°C. Stop GPU workloads first."
        )
    count = c.c_uint()
    api(
        "nvmlDeviceGetNumFans",
        [c.c_void_p, c.POINTER(c.c_uint)],
        device,
        c.byref(count),
    )
    if not 1 <= count.value <= 8:
        raise RuntimeError("No supported GPU fans found.")
    for fan in range(count.value):
        policy = c.c_uint()
        api(
            "nvmlDeviceGetFanControlPolicy_v2",
            [c.c_void_p, c.c_uint, c.POINTER(c.c_uint)],
            device,
            fan,
            c.byref(policy),
        )
        if policy.value != 0:
            raise RuntimeError(
                "An external/manual fan policy is active; keeping it unchanged."
            )
    return count.value


def restore_fan_policy(api, device, changed):
    failures = []
    for fan in changed:
        try:
            api(
                "nvmlDeviceSetDefaultFanSpeed_v2",
                [c.c_void_p, c.c_uint],
                device,
                fan,
            )
        except RuntimeError as error:
            failures.append(str(error))
    api("nvmlShutdown", [])
    if failures:
        raise RuntimeError("Fan policy restoration failed: " + "; ".join(failures))
    if changed:
        print(
            "Automatic policy restored. Physical fan rotation still requires your observation.",
            flush=True,
        )


def check_fans(api, gpu_index):
    api("nvmlInit_v2", [])
    changed = []
    device = c.c_void_p()
    try:
        api(
            "nvmlDeviceGetHandleByIndex_v2",
            [c.c_uint, c.POINTER(c.c_void_p)],
            gpu_index,
            c.byref(device),
        )
        fan_count = validate_fan_check(api, device)
        print(
            "Watch the GPU fans: requesting 40% for 10 seconds. No GPU workload is started.",
            flush=True,
        )
        for fan in range(fan_count):
            api(
                "nvmlDeviceSetFanSpeed_v2",
                [c.c_void_p, c.c_uint, c.c_uint],
                device,
                fan,
                40,
            )
            changed.append(fan)
        time.sleep(10)
    finally:
        restore_fan_policy(api, device, changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu-index", type=int, default=0)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run with sudo while watching the GPU fans.")
    lib = c.CDLL("libnvidia-ml.so.1")

    def api(name, types, *values):
        function = getattr(lib, name)
        function.argtypes, function.restype = types, c.c_int
        result = function(*values)
        if result:
            raise RuntimeError(f"{name} returned NVIDIA status {result}")

    check_fans(api, args.gpu_index)


if __name__ == "__main__":

    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    main()
