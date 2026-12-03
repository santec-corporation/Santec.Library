# Python examples

Three standalone examples that run against a published `Santec.Library.dll` or
`Santec.Library.so`. The two package examples add the `python/` directory to
`sys.path`, so a checkout works without installing `santec_library`.

| Example | Measurement | Instruments | Run |
|---|---|---|---|
| `quickstart.py` | Insertion loss | TSL and an MPM, OPM-200 or Agilent/Keysight LMS | `python quickstart.py` |
| `agilent_integration.py` | Insertion loss | TSL and an Agilent/Keysight 8163B or 8164A | `python agilent_integration.py` |
| `psp_measurement.py` | Principal states of polarization | TSL, PCU-200 and MPM-220 | `python psp_measurement.py` |

Each example takes `--list-only` to print the instruments and exit without connecting.

## Loading the library

`quickstart.py` and `psp_measurement.py` call the DLL through `santec_library`, which
looks for it in this order:

1. the path passed with `--dll`
2. `$SANTEC_LIBRARY_DLL`
3. the working directory
4. the directory holding the package
5. `lib/<platform>` under the working directory or the package directory

`agilent_integration.py` declares its own `ctypes` bindings and does not use the
package. It looks for the DLL at the path passed with `--dll`, then
`$SANTEC_LIBRARY_DLL`, the directory holding the script, and the working directory.

## quickstart.py

The insertion-loss flow in one file: list the devices, connect the TSL and the first
power meter, configure the sweep, take the reference and the DUT scan. It prompts
between the two scans unless `--yes` is passed, and writes the IL CSV files when
`--export-dir` is given.

```
python quickstart.py --list-only
python quickstart.py --start 1530 --stop 1570 --step 0.01 --power 0 --speed 50
```

## agilent_integration.py

The same measurement with an Agilent/Keysight 8163B or 8164A as the power meter,
written against the C entry points without the Python package. The module, channel and
dynamic range are given on the command line, and the CSVs are exported unless
`--no-export` is passed.

```
python agilent_integration.py --list-only
python agilent_integration.py --modules 1 --channels 1 --range 0
```

## psp_measurement.py

The principal-states measurement. It needs an MPM-220 and a PCU-200; the MPM-220
receives the reference and the DUT on two channels, named with
`--reference-channel` and `--measurement-channel`.

The reference pass characterizes each interval and sweeps the two principal states,
then the script prompts for the DUT and runs the measurement pass. Results are printed
per interval: reference power for A and B, then IL A, IL B, PDL and the polarization
extinction ratio.

The calibration follows the PSP Measurement application's defaults: grid refinement on
a 3 by 3 grid at 5 degrees, single calibration, fast refinement off. The grid measures
`1 + 2 * size` angles per wave plate axis per interval, so an 11 by 11 grid costs 529
measurements per calibrated polarization.

| Option | Default | Meaning |
|---|---|---|
| `--calibration` / `--no-calibration` | on | run the wave plate calibration |
| `--grid-refinement` / `--no-grid-refinement` | on | use the grid refinement |
| `--grid-size` | 3 | angles per wave plate axis, 1 to 11 odd |
| `--grid-step` | 5 | grid angle step, degrees |
| `--dual-grid` | single | calibrate both polarizations instead of one |
| `--fast-refinement` | off | use the fast refinement |
| `--fast-step` | 10 | starting step of the fast refinement, degrees |
| `--interval-width` | 10 | characterization interval, nm |

An interval below 0.1 nm, or a plan above 1000 intervals, is refused before the DLL
loads. `--yes` skips the prompts between the passes.

```
python psp_measurement.py --list-only
python psp_measurement.py --start 1530 --stop 1570 --interval-width 5
python psp_measurement.py --no-calibration --yes
```

## Longer scripts

The scripts directly under `python/` run the same flows with more setup and export:

| Script | Flow |
|---|---|
| `../ultra_high_resolution.py` | Picometre insertion-loss scan with the DAQ |
| `../standard_pdl_sts.py` | PDL scan with an interactive setup |
| `../psp_sts.py` | PSP scan with the same flags as the example, writing two CSVs |
| `../tsl_connection.py` | Connect a TSL and read power and wavelength |
| `../mpm_connection.py` | Connect an MPM and read module information |
