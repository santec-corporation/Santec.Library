# -*- coding: utf-8 -*-
"""Principal states of polarization: Santec TSL + PCU-200 + MPM-220.

The reference pass finds the principal states of polarization once per interval
and sweeps them as polarization A and B. The measurement pass repeats the sweep
through the device under test, and the library reports the insertion loss at both
states, the PDL and the polarization extinction ratio per interval.

Instruments
    Laser                 Santec TSL-570 (or compatible)
    Polarization control  Santec PCU-200
    Power meter           Santec MPM-220 (the PSP engine requires it)

Usage
    python psp_measurement.py --list-only
    python psp_measurement.py --dll ..\\..\\lib\\win-x64\\Santec.Library.dll
    python psp_measurement.py --start 1520 --stop 1580 --interval-width 5

The interval width divides the sweep into the ranges that each get their own
principal states. A narrower interval follows the device more closely and takes
longer; 10 nm is the library default. A width below 0.1 nm, or more than 1000
intervals, is refused here before any measurement starts.

The calibration follows the PSP Measurement application's defaults: grid
refinement on a 3 by 3 grid at 5 degrees, single calibration, fast refinement
off. Pass --no-calibration to sweep with the angles the characterization
computes. A scan runs one pass, so the cycle and delay settings do not apply.

The PSP maps the two MPM-220 channels separately: the reference channel sees the
laser before the device under test, the measurement channel sees it after. Name
both with --reference-channel and --measurement-channel. PSP runs on one channel,
so the last --module/--measurement-channel pair is the one it measures.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

# Running from a checkout: the package sits two directories up. Install it with
# `pip install ..` and this bootstrap can go away.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from santec_library import AbiMismatch, Library, LibraryNotFound  # noqa: E402
from santec_library.results import (  # noqa: E402
    PspCalculation,
    PspReferenceSweep,
    parse_psp,
)

#: Narrowest interval this sample schedules; below it a sweep takes far longer than a sample should.
MINIMUM_INTERVAL_WIDTH = 0.1

#: Most intervals this sample schedules.
MAXIMUM_INTERVALS = 1000


def pick(devices, *fragments):
    """First device whose product name contains one of the fragments."""
    for device in devices:
        name = device.product_name.upper()
        if any(fragment.upper() in name for fragment in fragments):
            return device
    return None


def span(values):
    """Range of a vector, or a placeholder when it is empty."""
    return f"{min(values):.2f} .. {max(values):.2f}" if values else "no data"


def interval_count(args) -> int:
    """Check the interval plan and return the number of characterizations."""
    sweep = args.stop - args.start
    if sweep <= 0:
        raise ValueError("--stop has to be greater than --start")
    if args.interval_width < MINIMUM_INTERVAL_WIDTH:
        raise ValueError(
            f"--interval-width {args.interval_width} nm is below the "
            f"{MINIMUM_INTERVAL_WIDTH} nm floor"
        )

    count = math.ceil(sweep / args.interval_width)
    if count > MAXIMUM_INTERVALS:
        raise ValueError(
            f"{count} intervals exceed the {MAXIMUM_INTERVALS} this sample schedules; "
            "widen --interval-width"
        )
    return count


def parse_single(payload, expected):
    """First parsed entry of the expected PSP type."""
    for sweep in parse_psp(payload):
        if isinstance(sweep, expected):
            return sweep
    raise RuntimeError(f"the payload holds no {expected.__name__}")


def describe_reference(sweep):
    print(f"reference: {len(sweep.intervals)} interval(s)")
    for interval in sweep.intervals:
        print(
            f"  {interval.start:.1f}-{interval.end:.1f} nm, {len(interval.wavelengths)} points, "
            f"A {span(interval.power_a)} dBm, B {span(interval.power_b)} dBm"
        )


def describe_calculation(sweep):
    print(f"measurement: {len(sweep.intervals)} interval(s)")
    for interval in sweep.intervals:
        print(
            f"  {interval.start:.1f}-{interval.end:.1f} nm, {len(interval.wavelengths)} points, "
            f"IL A {span(interval.insertion_loss_a)} dB, "
            f"IL B {span(interval.insertion_loss_b)} dB, "
            f"PDL {span(interval.pdl)} dB, PER {span(interval.polarization_extinction_ratio)} dB"
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dll", help="path to Santec.Library.dll")
    parser.add_argument("--list-only", action="store_true", help="list the devices and exit")
    parser.add_argument("--start", type=float, default=1520.0, help="start wavelength, nm")
    parser.add_argument("--stop", type=float, default=1580.0, help="stop wavelength, nm")
    parser.add_argument("--step", type=float, default=0.1, help="step width, nm")
    parser.add_argument("--power", type=float, default=0.0, help="output power, dBm")
    parser.add_argument("--speed", type=float, default=10.0, help="sweep speed, nm/s")
    parser.add_argument("--interval-width", type=float, default=10.0, help="interval width, nm")
    parser.add_argument(
        "--calibration",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="run the wave plate calibration",
    )
    parser.add_argument(
        "--grid-refinement",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="use the grid refinement",
    )
    parser.add_argument("--grid-size", type=int, default=3, help="angles per wave plate axis")
    parser.add_argument("--grid-step", type=float, default=5.0, help="grid angle step, degrees")
    parser.add_argument(
        "--dual-grid", action="store_true", help="calibrate both polarizations (default: single)"
    )
    parser.add_argument("--fast-refinement", action="store_true", help="use the fast refinement")
    parser.add_argument(
        "--fast-step", type=float, default=10.0, help="fast refinement start step, degrees"
    )
    parser.add_argument("--module", type=int, default=0, help="MPM-220 module index")
    parser.add_argument("--measurement-channel", type=int, default=1, help="MPM-220 DUT channel")
    parser.add_argument(
        "--reference-channel", type=int, default=2, help="MPM-220 reference channel"
    )
    parser.add_argument("--yes", action="store_true", help="skip the prompts between the passes")
    args = parser.parse_args(argv)

    try:
        intervals = interval_count(args)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    try:
        library = Library(args.dll)
    except (LibraryNotFound, AbiMismatch) as error:
        print(error, file=sys.stderr)
        return 2

    with library:
        library.enable_debug()

        devices = library.list_devices()
        print(f"{len(devices)} device(s):")
        for device in devices:
            print(f"  {device}")

        if args.list_only:
            return 0

        tsl = pick(devices, "TSL")
        controller = pick(devices, "PCU", "XCS")
        power_meter = pick(devices, "MPM")
        if tsl is None or controller is None or power_meter is None:
            print(
                "need a TSL, a PCU-200 and an MPM-220; see --list-only output",
                file=sys.stderr,
            )
            return 1

        # A PSP scan takes no DAQ: the MPM-220 measures both channels itself.
        if not library.set_connections(tsl, power_meter, controller):
            print("could not connect the instruments; see the log", file=sys.stderr)
            return 1

        library.reset_parameters()
        # PSP runs one pass; the cycle and delay arguments do not change the scan.
        library.set_sweep_parameters(args.start, args.stop, args.step, args.power,
                                     args.speed, 1, 0)
        library.set_mpm_channel(args.module, args.measurement_channel, 0)
        library.set_psp_reference_channel(args.module, args.reference_channel)
        library.set_psp_interval_width(args.interval_width)
        library.set_psp_calibration(args.calibration)
        library.set_psp_grid_refinement(
            args.grid_refinement, args.grid_size, args.grid_step, 0 if args.dual_grid else 1
        )
        library.set_psp_fast_refinement(args.fast_refinement, args.fast_step)

        problem = library.validate_psp_parameters()
        if problem:
            print(f"the PSP setup is not valid for this hardware: {problem}", file=sys.stderr)
            return 1

        print(f"sweep {args.start:g}-{args.stop:g} nm, {intervals} interval(s) "
              f"of {args.interval_width:g} nm")
        if args.calibration:
            grid = (
                f"grid {args.grid_size}x{args.grid_size} at {args.grid_step:g} deg"
                if args.grid_refinement
                else "grid off"
            )
            fast = f", fast at {args.fast_step:g} deg" if args.fast_refinement else ""
            print(f"calibration: {grid}, {'dual' if args.dual_grid else 'single'}{fast}")
        else:
            print("calibration: skipped")

        if not args.yes:
            input("Reference path connected? Press ENTER to measure the reference. ")
        print("reference pass ...")
        try:
            reference = parse_single(library.psp_reference_scan(), PspReferenceSweep)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1
        describe_reference(reference)

        if not args.yes:
            input("DUT connected? Press ENTER to measure it. ")
        print("measurement pass ...")
        try:
            calculation = parse_single(library.psp_measurement_scan(), PspCalculation)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1
        describe_calculation(calculation)

        print("done")
        return 0


if __name__ == "__main__":
    sys.exit(main())
