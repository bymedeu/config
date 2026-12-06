# XDG configuration

This repository lives at `~/.config`. It tracks only settings that are
worth restoring on another machine: bindings, theme, plugins, layout, and
workflow. App dumps, caches, and credentials stay untracked.

GitHub CLI auth (`gh/`) is not in this repo. On a new machine, run
`gh auth login`.

## Layers

1. **Shared theme** — [`colors/`](colors/) used by Waybar, SwayNC, Kitty, and Hyprland.
2. **Public app configs** — portable files under each allowlisted directory.
3. **Machine overlay** — gitignored `hypr/local/` and `zsh/private_*.zsh`.
4. **Secrets and junk** — never tracked.

`.gitignore` denies everything by default, then allowlists those trees.

## New machine

Clone this repository into `~/.config` and install its links:

```sh
git clone https://github.com/bymedeu/config.git ~/.config
python3 ~/.config/install.py
```

If it is already cloned, run the installer from that checkout. An existing
nonempty `~/.config` must be backed up or reconciled before cloning.

Optional machine settings can be created from the examples. Copy only files
that do not already exist, so existing local settings are preserved:

```sh
cp -n ~/.config/zsh/private_local.zsh.example ~/.config/zsh/private_local.zsh
cp -n ~/.config/hypr/local/hyprland.lua.example ~/.config/hypr/local/hyprland.lua
```

The default monitor preset works without an overlay. Add your own images under
`hypr/images/` and adapt local monitor settings for the machine. Local overlays
are optional, gitignored files that you manage independently.

VS Code / Codium: copy [`vscode/settings.json`](vscode/settings.json) into
`Code/User/settings.json` (or the equivalent Codium/Cursor user folder).
Those editor data directories are not versioned.

Clang helpers: [`clang/README.md`](clang/README.md).
Zsh modules: [`zsh/README.md`](zsh/README.md).

## Consolidated desktop files

Albert, its Waybar theme and web searches, GTK/COSMIC appearance, Vim, and the command helpers are now stored here. Files imported from the earlier desktop retain their existing contents and author comments. The original source was https://forge.oblic-parallels.fr/guillm/dotfiles, with local customisations.

`python3 ~/.config/install.py` links the home Zsh/Vim entry points, Albert's theme under ~/.local/share, and the portable command helpers under ~/.local/bin. It checks all targets first, accepts absent or identical regular files, and refuses conflicting content or unrelated links. Running it again is safe. No helper is executed during installation. Older system patch helpers are preserved, not recommended as installation steps.

Downloaded programs such as agy, Claude, Codex, Conan and Mermaid CLI must be reinstalled separately.

Application dependencies are not installed by these scripts: keep Albert, Kitty, GTK's adw-gtk3-dark theme, Adwaita icons, VolantesCursors, Hyprland/Hyprlock/Hyprpaper, the existing fonts and your usual Vim/Neovim plugin managers. Existing keyboard, lock, screenshot, Neovim and Zsh behaviour is unchanged.

Hyprland plugins are optional and installed per machine. Add and enable any
plugins you want with [hyprpm](https://wiki.hypr.land/hyprland-plugins/using-plugins/).
Startup reloads plugins when a local plugin repository is configured.

## ChatGPT and clipboard

The installer links a user ChatGPT desktop launcher that selects native Wayland,
including launches from Albert. Fully quit ChatGPT and relaunch it after installing
the link. Native Wayland support in ChatGPT is experimental.

Mouse selections (middle-click paste) and the regular clipboard (Ctrl-C/Ctrl-V)
remain independent. Hyprland still records clipboard history through cliphist.

## Hardware and the right-hand bar

The shared bar discovers the current machine. CPU temperature supports Intel
thermal zones and Intel/AMD hwmon package sensors without fixed sensor numbers.
The bottom battery indicator uses a system battery (including its configured
charge ceiling) and hides when absent; wireless peripheral batteries are excluded.
It retains the charging glyph and green full-battery glyph, with a scaled
percentage below. If a BIOS charge ceiling is not reported by the kernel,
write its percentage (for example `85`) to the machine-local, gitignored file
`~/.config/waybar/battery-full-capacity`. That ceiling is displayed as 100%;
the tooltip retains the actual capacity. Other machines default to their
reported limit or 100% when no limit is available.
GPU usage and temperature live with CPU and disks beneath the workspace tabs.
Hover over the CPU icon or temperature for its model, core counts, clocks and
temperature when the kernel reports them. The GPU tile shows the first card
with load or temperature readings, checking NVIDIA devices before other DRM
cards. Its tooltip includes additional graphics devices even if their drivers
report no telemetry. The tile hides when no card reports load or temperature.
Detection follows the installed drivers
and rediscovers the cards on each refresh.
Mounted fixed Linux filesystems are shown separately, deduplicated by filesystem
UUID; removable drives and Windows filesystems are excluded. Hover for paths,
used capacity and available space. This requires Python 3 and the usual util-linux
utilities; `htop` is optional for the CPU click action.

Weather uses Python 3 and wttr.in; it needs no `wttrbar` package or Rust/OpenSSL
build. Choose a per-machine city (or latitude,longitude):

```sh
python3 ~/.config/scripts/waybar-weather.py --configure 'Paris'
```

Use `--configure auto` only if you want wttr.in to estimate location from your
public network address. No network request is made before a location is chosen.
The location file is gitignored. Network failures retain the last good forecast;
click the widget to refresh after configuring. `WAYBAR_WEATHER_LOCATION` can
override the saved value. All telemetry degrades gracefully when unsupported.

Hover over the network icon to reveal the speed widget and measure Internet
speed with the optional [LibreSpeed CLI](https://github.com/librespeed/speedtest-cli/releases).
Install the upstream Go CLI and make `librespeed-cli` available in your path or
under `~/.local/bin`. Hover detection uses AT-SPI through Python GObject and
starts at most one test per minute across all bars. Click the speed widget at
any time to run a test manually, including on desktops without AT-SPI.
Each test contacts a server over HTTPS and runs up to four seconds each for
downloads and uploads. The bar shows download speed in Mb/s, with upload, ping
and measurement time on hover. The result is marked
stale after 24 hours or a failed or interrupted re-test. Only the measurements
and local timestamp are saved in the result. The test disables result sharing.
The first test on a network chooses a server. With curl available, repeat tests
can reuse its ID for up to 24 hours to skip server selection. The server cache
stores the public ID, time, and a hash of the local default route. Results can
vary by test server. The network icon and right-click on the speed result open
network settings.

Run the hardware, weather and speed test checks offline with:

```sh
python3 scripts/test_waybar_portability.py
python3 scripts/test_waybar_speedtest.py
```

## Optional NVIDIA fan control

Waybar displays the fan command reported by NVIDIA. Confirm physical rotation
by observing both fans or checking their RPM. With the GPU idle and below 60°C,
an optional diagnostic requests 40% for ten seconds and then restores automatic
control. Watch the fans while it runs, and use `--gpu-index` if the intended GPU
is at an index other than 0. Run the diagnostic before enabling a fan controller.
It refuses to override an existing manual policy.

```sh
sudo python3 ~/.config/scripts/nvidia-fan-check.py
```

For a desktop GPU that [CoolerControl](https://docs.coolercontrol.org/devices/gpus)
detects with controllable NVML fan channels, create a Graph Profile using that
machine's GPU temperature sensor. An RTX 3060 starting curve is 40% up to 50°C,
55% at 60°C, 75% at 70°C, and 100% at 80°C. Select both verified fan channels
on that machine. Device and sensor IDs are machine-specific.

Confirm both fans respond at idle. Enable **Apply on boot** and the
`coolercontrold` system service if you want the profile active before desktop
login. This opt-in setup is per machine. Leave it disabled on laptops and
battery-powered systems by default. Checking idle RPM and persistence confirms
the settings apply. Thermal response under real load requires separate
verification. The profile runs through a Linux service and applies only in Linux.

Use the optional gitignored `hypr/local/overrides.lua` for input or environment
settings that must win over the shared settings on every reload. Monitor setup
remains in `local.hyprland`; final overrides run after shared input and appearance.
Do not use a startup-only callback for a persistent keyboard layout override.
