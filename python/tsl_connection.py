# -*- coding: utf-8 -*-
"""Connect to a TSL and read its power and wavelength.

Usage
    python tsl_connection.py
    python tsl_connection.py --dll ..\\lib\\win-x64\\Santec.Library.dll
"""

from __future__ import annotations

import argparse
import sys

from santec_library import AbiMismatch, Library, LibraryNotFound


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dll", help="path to Santec.Library.dll")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    try:
        library = Library(args.dll)
    except (LibraryNotFound, AbiMismatch) as error:
        print(error, file=sys.stderr)
        return 2

    with library:
        devices = library.list_devices()
        tsl = next((device for device in devices if "TSL" in device.product_name), None)
        if tsl is None:
            print("TSL not found", file=sys.stderr)
            return 1

        print(f"TSL: {tsl}")
        if not library.connect(tsl):
            print("connection failed; see the log", file=sys.stderr)
            return 1

        library.set_tsl_power(0.1)
        library.set_tsl_wavelength(1355.5)

        print(f"power      : {library.get_tsl_power()}")
        print(f"wavelength : {library.get_tsl_wavelength()}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
