# USVocAssigner_neo

Windows application for multi-channel ultrasonic vocalization analysis and experimental USVSEG-derived detection.

## Run the latest Windows build

- Clone or download this repository as a whole, then double-click **USVocAssigner.exe** at its root.
- The complete packaged application is in `USVocAssigner_neo/dist/USVocAssigner/`. Keep its executable and `_internal` directory together.
- The two small convenience launchers (repository root and source-project root) both start the same packaged executable. They are not separate distributions.
- The previous `dist_gpu`, `dist_gpu_geometry` and `dist_selection_spatial_20261124` folders are superseded by this one `dist` directory.

## Rebuild locally

In Windows PowerShell, open `USVocAssigner_neo` and run `.\build.ps1`. It builds in staging, checks the output, installs the new distribution and launchers, and only then cleans the old generated folders. It does not remove research data or source backups.

See [USV detection documentation](USVocAssigner_neo/USV_DETECTION.md) for the experimental detector's parameters and limitations. Actual GUI behavior and real mouse USV accuracy require validation.
