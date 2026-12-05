#!/bin/sh

# This script is launched once at the start of each Hyprland session.
# It is intended for desktop-related programs only.
# If you want to add your own applications, prefer the hyprland.start handler
# in config/environment.lua.

hyprpaper &
# Reload only when a plugin repository has been configured.
if command -v hyprpm >/dev/null 2>&1
then
    for state in "/var/cache/hyprpm/$(id -un)"/*/state.toml \
        "${XDG_DATA_HOME:-$HOME/.local/share}/hyprpm"/*/state.toml
    do
        case "$state" in
            */headersRoot/state.toml|*/headersRoot.*/state.toml) continue ;;
        esac
        if [ -f "$state" ]
        then
            hyprpm reload &
            break
        fi
    done
fi
python3 ~/.config/hypr/scripts/albert-launcher.py --start &
swaync &
systemctl --user start hyprpolkitagent &
~/.config/hypr/scripts/restore-waybar.sh
