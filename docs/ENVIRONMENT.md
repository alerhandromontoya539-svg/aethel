# Environment inventory

Read-only inventory recorded on 2026-10-30. No personal files were inspected.

| Item | Observed value |
|---|---|
| Operating system | Windows 11 Pro, x64, version 10.0.26200, build 26200 |
| Python on `PATH` | CPython 3.11.9 (supported by this project) |
| Python launcher default | Python 3.14.0; use `py -3.11` explicitly |
| Processor | AMD Ryzen 7 5700U with Radeon Graphics, 16 logical processors |
| System memory | 11.4 GiB total; 3.4 GiB available at inventory time |
| Graphics | AMD Radeon integrated graphics; Windows reports a 512 MiB adapter aperture, not dedicated VRAM. No NVIDIA CUDA GPU was found. |
| C: free space | 82.6 GiB at inventory time |
| Git | 2.54.0.windows.1 |
| Node.js / npm | 22.22.3 / 10.9.8 |
| WSL | 2.6.3.0; existing Ubuntu 24.04.3 LTS distro on WSL 2, stopped at inspection |
| Docker, CMake, ROS 2 | Not available on `PATH` |

The project and its Python optional dependencies were validated on CPython 3.11.9 in a temporary virtual environment. RAM and disk availability are point-in-time observations. The integrated GPU uses shared system memory; the reported adapter value must not be treated as available model VRAM. The 11.4 GiB system-memory limit constrains local speech and language models.

The WSL distribution does not have `ros2` available. Its package manager requests authorization; no password was collected and the distro was not modified. ROS 2 Jazzy, Nav2, Gazebo, and Webots therefore remain uninstalled and untested locally.
