# -*- coding: utf-8 -*-
"""Principal states of polarization scan: TSL + PCU-200 + MPM-220.

Usage
    python psp_sts.py
    python psp_sts.py --dll ..\\lib\\win-x64\\Santec.Library.dll --export-dir measurements
    python psp_sts.py --start 1530 --stop 1570 --interval-width 5

PSP needs an MPM-220 and a PCU-200. The script asks the library to
validate that before it scans, parses the two payloads the scans return, and
writes them as CSV. The reference pass finds the principal states once per
interval, so a narrow --interval-width follows the device more closely and takes
longer.

The calibration follows the application defaults: grid refinement on a 3 by 3
grid at 5 degrees, single calibration, fast refinement off.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import sys

from santec_library import AbiMismatch, Library, LibraryNotFound
from santec_library.results import PspCalculation, PspReferenceSweep, parse_psp

#: Narrowest interval the script schedules. Below it a sweep runs far longer than
#: a script should.
MINIMUM_INTERVAL_WIDTH = 0.1

#: Most intervals the script schedules.
MAXIMUM_INTERVALS = 1000


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dll", help="path to Santec.Library.dll")
    parser.add_argument("--export-dir", default=".", help="directory for the scan CSV files")
    parser.add_argument("--start", type=float, default=1520.0, help="start wavelength (nm)")
    parser.add_argument("--stop", type=float, default=1580.0, help="stop wavelength (nm)")
    parser.add_argument("--step", type=float, default=0.1, help="wavelength step (nm)")
    parser.add_argument("--power", type=float, default=0.0, help="output power (dBm)")
    parser.add_argument("--speed", type=float, default=10.0, help="sweep speed (nm/s)")
    parser.add_argument(
        "--interval-width", type=float, default=10.0, help="characterization interval (nm)"
    )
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
    return parser.parse_args(argv)


def connect_instruments(library: Library) -> None:
    """List the instruments, then claim the TSL, MPM and polarization controller."""
    devices = library.list_devices()
    print("List of instruments.\n")
    for device in devices:
        print(device)

    tsl = pcu = mpm = None
    for device in devices:
        if "TSL" in device.product_name:
            tsl = device
        elif "PCU" in device.product_name or "XCS" in device.product_name:
            pcu = device
        elif "MPM" in device.product_name:
            mpm = device

    missing = [
        name for name, device in (("TSL", tsl), ("PCU", pcu), ("MPM", mpm)) if device is None
    ]
    if missing:
        raise RuntimeError(f"not found: {', '.join(missing)}")

    # A PSP scan has no DAQ: the MPM-220 measures both channels itself.
    if not library.set_connections(tsl, mpm, pcu, None):
        raise RuntimeError("the library refused the connections; the log names the instrument")

    print("\nConnected to the instruments.")


def configure(library: Library, args: argparse.Namespace) -> None:
    """Apply the sweep, the two MPM channels and the interval, then validate."""
    sweep = args.stop - args.start
    if sweep <= 0:
        raise RuntimeError("--stop has to be greater than --start")
    if args.interval_width < MINIMUM_INTERVAL_WIDTH:
        raise RuntimeError(
            f"--interval-width {args.interval_width} nm is below the "
            f"{MINIMUM_INTERVAL_WIDTH} nm floor"
        )
    if math.ceil(sweep / args.interval_width) > MAXIMUM_INTERVALS:
        raise RuntimeError(
            f"--interval-width {args.interval_width} nm schedules more than "
            f"{MAXIMUM_INTERVALS} intervals; widen it"
        )

    library.reset_parameters()
    # PSP runs one pass; the cycle and delay arguments do not change the scan.
    library.set_sweep_parameters(
        args.start, args.stop, args.step, args.power, args.speed, 1, 0
    )
    library.set_mpm_channel(args.module, args.measurement_channel, 0)
    library.set_psp_reference_channel(args.module, args.reference_channel)
    library.set_psp_interval_width(args.interval_width)
    library.set_psp_calibration(args.calibration)
    library.set_psp_grid_refinement(
        args.grid_refinement, args.grid_size, args.grid_step, 0 if args.dual_grid else 1
    )
    library.set_psp_fast_refinement(args.fast_refinement, args.fast_step)

    error = library.validate_psp_parameters()
    if error:
        raise RuntimeError(error)


def first_sweep(payload: bytes, expected: type):
    """Return the first parsed entry of the expected PSP type."""
    for sweep in parse_psp(payload):
        if isinstance(sweep, expected):
            return sweep
    raise RuntimeError(f"the payload holds no {expected.__name__}")


def write_reference_csv(path: str, sweep: PspReferenceSweep) -> None:
    with open(path, "w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(
            [
                "interval_start_nm",
                "interval_end_nm",
                "wavelength_nm",
                "power_a_dbm",
                "power_monitor_a_dbm",
                "power_b_dbm",
                "power_monitor_b_dbm",
            ]
        )
        for interval in sweep.intervals:
            for wavelength, power_a, monitor_a, power_b, monitor_b in zip(
                interval.wavelengths,
                interval.power_a,
                interval.power_monitor_a,
                interval.power_b,
                interval.power_monitor_b,
            ):
                writer.writerow(
                    [
                        interval.start,
                        interval.end,
                        wavelength,
                        power_a,
                        monitor_a,
                        power_b,
                        monitor_b,
                    ]
                )


def write_calculation_csv(path: str, sweep: PspCalculation) -> None:
    with open(path, "w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(
            [
                "interval_start_nm",
                "interval_end_nm",
                "wavelength_nm",
                "il_a_db",
                "il_b_db",
                "pdl_db",
                "per_db",
            ]
        )
        for interval in sweep.intervals:
            for values in zip(
                interval.wavelengths,
                interval.insertion_loss_a,
                interval.insertion_loss_b,
                interval.pdl,
                interval.polarization_extinction_ratio,
            ):
                writer.writerow([interval.start, interval.end, *values])


def main(argv=None) -> int:
    args = parse_args(argv)

    try:
        library = Library(args.dll)
    except (LibraryNotFound, AbiMismatch) as error:
        print(error, file=sys.stderr)
        return 2

    with library:
        library.enable_debug()

        try:
            connect_instruments(library)
            configure(library, args)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1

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

        os.makedirs(args.export_dir, exist_ok=True)

        print("\nStarting the PSP reference pass. It characterizes every interval and then sweeps.")
        try:
            reference = first_sweep(library.psp_reference_scan(), PspReferenceSweep)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1

        reference_path = os.path.join(args.export_dir, "PSP_Reference.csv")
        write_reference_csv(reference_path, reference)
        samples = sum(len(interval.wavelengths) for interval in reference.intervals)
        print(f"Reference: {len(reference.intervals)} interval(s), {samples} sample(s)")
        print(f"Saved {reference_path}")

        print("\nStarting the PSP measurement pass.")
        try:
            measurement = first_sweep(library.psp_measurement_scan(), PspCalculation)
        except RuntimeError as error:
            print(error, file=sys.stderr)
            return 1

        measurement_path = os.path.join(args.export_dir, "PSP_Measurement.csv")
        write_calculation_csv(measurement_path, measurement)
        samples = sum(len(interval.wavelengths) for interval in measurement.intervals)
        print(f"Measurement: {len(measurement.intervals)} interval(s), {samples} sample(s)")
        print(f"Saved {measurement_path}")

    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
