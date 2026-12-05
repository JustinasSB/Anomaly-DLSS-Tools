# Multiplayer executable compatibility (v0.92.0-rc4; resolver inherited from v0.91.8)

The November 2026 `AnomalyDX11AVX.exe` supplied for this project differs from the original validated multiplayer executable. Simply whitelisting its SHA-256 or adding a fixed RVA delta is **not safe**: some functions and globals moved by different amounts.

## Verified offline against the new executable

- New executable SHA-256: `ac994860e30efc9ddf3dd7d398ca059cff49db22b273c1afe07490246f3cc10b`
- Size: 27,769,344 bytes; 64-bit PE
- Unique function signatures and PE `.pdata` entry validation passed
- The final renderer callsite invokes the uniquely discovered renderer
- Constructor invokes the discovered target allocator at 60+ callsites
- Frame counter, width/height, FOV/aspect, active-level/HUD data references recovered
- Six shader-stage table references and renderer color/motion/depth slot offsets verified

| Role | New RVA |
| --- | ---: |
| Decompression/jitter hook | `0x2223F0` |
| SSFX sync hook | `0x370800` |
| World-frame hook | `0x2CD860` |
| Renderer constructor | `0x28B5C0` |
| Named target allocator | `0x2EEBC0` |
| Final renderer hook | `0x3A4310` |
| Final renderer callsite | `0x330C2B` |
| Width / height | `0x19195E8` / `0x19195EC` |
| Engine frame counter | `0x1919608` |
| FOV / aspect | `0x1919BBC` / `0x1919BC0` |
| Active level / HUD | `0x18FCC78` / `0x18FCBC8` |
| Shader-stage tables (0–5) | `0x191D940`, `0x191D8D0`, `0x191D9B0`, `0x191DA20`, `0x191DA90`, `0x191DB00` |

These addresses are included for **inspection**, not as new hard-coded offsets. The DLL resolves them from verified signatures and RIP-relative references at startup. A future binary with substantially changed instructions or data layout will be rejected, not guessed.

## Compatibility policy

- **Original known multiplayer executable**: retains original exact-hash profile and RVAs.
- **Original known GAMMA executable**: retains the original SHA-256 requirement and unchanged GAMMA adapter.
- **Changed multiplayer executable**: allowed **only** after *all* structural checks succeed (six unique function signatures, `.pdata`, compositor call target, constructor-to-allocator cross-references, writable global-data references, all six shader tables, and critical texture-wrapper field offsets).
- **Other binaries**: fail closed. Static compatibility cannot establish API semantics, synchrony, render-target ownership, or runtime stability.

The previous release's default `validation_mode=3` performance path remains unchanged; it has its own separate risk: guarded reads and SEH writes are not equivalent to page-protection checks.

## Testing on Windows

1. Build with `build.bat` in the Visual Studio x64 Native Tools Command Prompt; compile the real DLL and launcher.
2. Install the freshly produced `build_out/DLSS_Tools.zip` in MO2. Do not reuse the old DLL from v0.91.7.
3. Launch the **new** multiplayer binary. Check that DLAA works with SSFX Sync Halton on, then DLSS Quality/Balanced as available.
4. Verify menu-to-game transitions and Esc pause (native-resolution menu behavior depends on renderer construction/frame hooks).
5. Check foliage motion, world jitter and frame stability; compare FPS/GPU utilization with your previous good runs.
6. If the DLL refuses or crashes, set `[COMPATIBILITY] write_report=1` in launcher-local INI and share the report; the optional report goes into `%TEMP%`. If necessary, roll back to v0.91.7 with the original game binary.

This package has passed source/static binary checks on Linux, **not** an MSVC build or in-game verification. No game executable is bundled in this repository.

## v0.92.0-rc1 multiplayer UI caller probe (experimental)

The `probe_executable.py` JSON report adds `pause_composite_anchor_valid`
for the indirect `DrawIndexed(6)` call immediately preceding the FullFrame
entry (caller RVA = `full_frame - 0x20`, instruction `FF 50 60`).
This marker is optional: an unrecognized pause UI callsite does not falsely
reject a valid executable for DLAA/DLSS, but the automatic native-pause
detector cannot rely on the call until it is structurally verified.

After the November update the old hardcoded pause DrawIndexed return RVA
0x2C2710 became 0x2CD840, even though core engine hooks resolve cleanly.
The runtime now verifies the new caller-relative anchor instead of requiring
a static pause return address. See the README for native-output safeguards.
