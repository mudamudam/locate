#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
d_hook value calculator for lufting (pitch) mechanism.

Formula:
  d_hook = (angle2 - angle1) * single_luft / ((abs2 - abs1) * 360)

Usage:
  python d_hook_calculator.py
"""

SINGLE_LUFT = 8192
GEAR_RATIO = 360


def calculate_d_hook(abs_1: int, abs_2: int,
                     angle_1: float, angle_2: float) -> float:
    """
    Calculate d_hook value from two known positions.

    Args:
        abs_1:   Encoder value at position 1
        abs_2:   Encoder value at position 2
        angle_1: Actual angle at position 1 (degrees)
        angle_2: Actual angle at position 2 (degrees)

    Returns:
        d_hook value
    """
    delta_abs = abs_2 - abs_1
    delta_angle = angle_2 - angle_1

    if delta_abs == 0:
        raise ValueError("Encoder values are identical, positions must differ")

    d_hook = delta_angle * SINGLE_LUFT / (delta_abs * GEAR_RATIO)
    return abs(d_hook)


def main():
    print("=" * 50)
    print("Lufting (Pitch) Mechanism - d_hook Calculator")
    print("=" * 50)

    print(f"\nParameters:")
    print(f"  single_luft = {SINGLE_LUFT}")
    print(f"  gear_ratio  = {GEAR_RATIO}")
    print(f"  Formula: d_hook = (angle2 - angle1) * {SINGLE_LUFT} / ((abs2 - abs1) * {GEAR_RATIO})")

    try:
        abs_1 = int(input("\nEncoder value at position 1: ").strip())
        angle_1 = float(input("Actual angle at position 1 (deg): ").strip())
        abs_2 = int(input("\nEncoder value at position 2: ").strip())
        angle_2 = float(input("Actual angle at position 2 (deg): ").strip())
    except ValueError as e:
        print(f"\n[ERROR] Invalid input: {e}")
        return

    try:
        d_hook = calculate_d_hook(abs_1, abs_2, angle_1, angle_2)
    except ValueError as e:
        print(f"\n[ERROR] {e}")
        return

    delta_abs = abs_2 - abs_1
    delta_angle = angle_2 - angle_1

    print(f"\n{'='*50}")
    print(f"Calculation Result")
    print(f"{'='*50}")
    print(f"  Position 1 encoder : {abs_1}")
    print(f"  Position 2 encoder : {abs_2}")
    print(f"  Encoder delta      : {delta_abs}")
    print(f"  Position 1 angle   : {angle_1} deg")
    print(f"  Position 2 angle   : {angle_2} deg")
    print(f"  Angle delta        : {delta_angle} deg")
    print(f"  Pulses per revol.  : {SINGLE_LUFT}")
    print(f"  Gear ratio         : {GEAR_RATIO}")
    print(f"  ──────────────────────────────────────")
    print(f"  >>> d_hook = {d_hook:.6f}")
    print(f"")
    print(f"  Set this in config file:")
    print(f'      "d_hook": {d_hook:.6f},')
    print(f"{'='*50}")

    print(f"\n  Verify: 1 encoder rev = {d_hook:.6f} * {GEAR_RATIO} = {d_hook * GEAR_RATIO:.4f} deg")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
