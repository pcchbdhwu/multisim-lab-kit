# Third-Party Notices & Acknowledgements

`multisim-lab-kit` is an independent companion and enhancement toolkit designed to work alongside **`multisim-mcp`**.

## Upstream Companion Dependency

- **Project**: [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp)
- **Authors**: Multisim MCP contributors
- **License**: MIT License
- **Relationship**: `multisim-lab-kit` does **not** copy or redistribute upstream `multisim-mcp` source files or NI Multisim proprietary binaries/XML component libraries. Instead, `multisim_serve_experiment.py` imports your locally installed `multisim-mcp` package (`pip install multisim-mcp`) inside a 32-bit Python environment and adds a 3-tool lazy discovery shell, virtual oscilloscope GUI vision verification, fail-closed Win32 focus lease guards, and Multisim 14.0 compatibility utilities.

## NI Multisim Trademark Notice

NI Multisim is a trademark of National Instruments Corporation (Emerson). This project is an unofficial engineering automation and lab verification toolkit and is not affiliated with or endorsed by National Instruments. Users must supply their own locally licensed installation of NI Multisim.
