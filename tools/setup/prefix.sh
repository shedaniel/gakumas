#!/bin/bash
set -u
D="$HOME/.dmmgameplayerfastlauncher"
PROTON="${DGP_PROTON:-$D/dwproton-11.0-18-x86_64}"
C="${STEAM_COMPAT_DATA_PATH:-$D/proton-fork}"
GAME="${GK_GAME_DIR:-$HOME/games/gakumas}"
: "${DISPLAY:?set DISPLAY to a running X server, e.g. :101}"

mkdir -p "$C"
cat > "$C/wine-wrapper.sh" <<EOF
#!/bin/sh
exec "$PROTON/proton" runinprefix "\$@"
EOF
chmod +x "$C/wine-wrapper.sh"

export WINEPREFIX="$C/pfx" WINEARCH=win64 PROTON_VERB=runinprefix WINE_SERVICES_SESSION0=1
export STEAM_COMPAT_DATA_PATH="$C" STEAM_COMPAT_CLIENT_INSTALL_PATH="$C"
export GST_PLUGIN_PATH_1_0=/usr/lib/gstreamer-1.0 WINE="$C/wine-wrapper.sh" WINEDEBUG=-all

echo "== wineboot"
"$PROTON/proton" runinprefix wineboot.exe
[ -d "$C/pfx/drive_c" ] || { echo "prefix was not created"; exit 1; }

for v in corefonts powershell; do
  echo "== winetricks $v"
  winetricks --unattended "$v" || echo "winetricks $v failed: $?"
done

# winetricks vcrun2022 aborts in its 32-bit step; the game's own x64 redist installs cleanly.
echo "== VC_redist x64"
"$PROTON/proton" runinprefix "$GAME/VC_redist/VC_redist.x64.exe" /install /quiet /norestart
echo "== done"
