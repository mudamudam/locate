#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lead value calculator for rotating mechanism.

Formula:
  lead = (max_range - min_range) * single_rotate / |abs_start - abs_end|

Usage:
  python lead_calculator.py
"""

SINGLE_ROTATE = 8192


def calculate_lead(abs_start: int, abs_end: int,
                   min_range: float, max_range: float,
                   single_rotate: int = SINGLE_ROTATE) -> float:
    """
    Calculate lead value from two known positions.

    Args:
        abs_start: Encoder value at position 1
        abs_end:   Encoder value at position 2
        min_range: Actual travel distance at position 1 (m)
        max_range: Actual travel distance at position 2 (m)
        single_rotate: Encoder pulses per revolution (default 8192)

    Returns:
        lead value (distance per revolution)
    """
    delta_abs = abs(abs_start - abs_end)
    delta_range = max_range - min_range

    if delta_abs == 0:
        raise ValueError("Encoder values are identical, positions must differ")

    lead = delta_range * single_rotate / delta_abs
    return lead


def main():
    print("=" * 50)
    print("Rotating Mechanism - Lead Calculator")
    print("=" * 50)

    print(f"\nParameters:")
    print(f"  single_rotate = {SINGLE_ROTATE}")
    print(f"  Formula: lead = (max_range - min_range) * {SINGLE_ROTATE} / |abs1 - abs2|")

    try:
        abs_start = int(input("\nEncoder value at position 1: ").strip())
        min_range = float(input("Actual distance at position 1 (m): ").strip())
        abs_end = int(input("\nEncoder value at position 2: ").strip())
        max_range = float(input("Actual distance at position 2 (m): ").strip())
    except ValueError as e:
        print(f"\n[ERROR] Invalid input: {e}")
        return

    try:
        lead = calculate_lead(abs_start, abs_end, min_range, max_range)
    except ValueError as e:
        print(f"\n[ERROR] {e}")
        return

    delta_abs = abs(abs_start - abs_end)
    delta_range = max_range - min_range

    print(f"\n{'='*50}")
    print(f"Calculation Result")
    print(f"{'='*50}")
    print(f"  Position 1 encoder : {abs_start}")
    print(f"  Position 2 encoder : {abs_end}")
    print(f"  Encoder delta      : {delta_abs}")
    print(f"  Position 1 distance: {min_range} m")
    print(f"  Position 2 distance: {max_range} m")
    print(f"  Travel distance    : {delta_range} m")
    print(f"  Pulses per revol.  : {SINGLE_ROTATE}")
    print(f"  ──────────────────────────────────")
    print(f"  >>> lead = {lead:.6f}")
    print(f"")
    print(f"  Set this in config file:")
    print(f'      "lead": {lead:.6f},')
    print(f"{'='*50}")

    pitch_diameter = lead / 3.141592653589793
    print(f"\n  Equivalent pitch diameter: {pitch_diameter:.4f} m")
    print(f"  Travel per revolution   : {lead:.4f} m")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
