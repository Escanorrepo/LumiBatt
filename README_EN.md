# LumiBatt

**Wireless peripheral battery levels in the Windows tray — real readings only.**

LumiBatt shows battery levels for mice, keyboards, headsets and controllers when the device exposes a trustworthy path. If it cannot read a value, it shows `--` instead of estimating from voltage, time or packet heuristics.

[中文 README](README.md)

![LumiBatt device panel](docs/dev_home.png)

## Highlights

- Per-device tray icons with battery rings, a Qt panel and a settings window.
- Real-value guard: charging jumps over 8 percentage points are treated as firmware false-full readings and are not published.
- `full` is shown only when the protocol explicitly reports it; `100% + charging` alone is not “full”.
- Device families: Logitech HID++, ATK / VGN / VXE, MCHOSE (GLW / QHW), AULA / LANGTU, PMO / WOB, Razer, Windows Bluetooth properties and BLE 0x180F. AULA F87Pro on the CompX 3554:FA09 receiver is measured on hardware; F75 / F99 Pro share the protocol but were not individually verified.
- 122 catalog entries, including 25 keyboards. “Protocol regression” means real packet samples and tests; it does not mean every model was tested on hardware.
- Six UN languages: Chinese, English, French, Russian, Spanish, Arabic.
- History chart, low-battery alerts with hysteresis and quiet hours, auto update check with SHA-256 verification, `--json` / `--text` / `--list` CLI.

## Run from source

Windows 10/11 and Python 3.10+:

```powershell
pip install -r requirements.txt
py -3 PeripheralBatteryQt.pyw
```

Or double-click `启动.bat`.

## Build

PyInstaller onedir + Inno Setup 7, with PowerShell 7:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1
```

## Tests

```powershell
py -3 -m unittest discover -s tests -t .
```

182 tests pass; GUI tests are skipped when PySide6 is unavailable.

## Privacy

All device access is read-only HID / device-property access. No telemetry. The only network request is the GitHub Releases update check; update downloads require a SHA-256 digest.

## License

MIT for LumiBatt's own code. PySide6 / Qt are LGPL-3.0 and are shipped as replaceable dynamic libraries. See `LICENSE`, `THIRD_PARTY_NOTICES.md` and `licenses/`.

## Contributing

See `CONTRIBUTING.md`. New device support needs a real packet sample, the device model / VID / PID / connection type, and tests. Do not add guessed battery percentages.


