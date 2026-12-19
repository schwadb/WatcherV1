#!/usr/bin/env bash
# Build Neolink.NET (github.com/borexola/neolink.net), the free bridge that lets the dashboard show
# Reolink cameras that only speak Reolink's own app protocol (Argus battery cameras, the E1).
#
#   bash deploy/cameras.sh install    download a private .NET 10 SDK, build the bridge, clean up
#   bash deploy/cameras.sh status     print what is installed, as JSON (used by the dashboard)
#
# The phone settings page runs "install" for you (Settings → Cameras → Install the camera bridge).
# Nothing system-wide changes and no Docker is needed: the build tools go to a temporary folder
# under ~/.cache and are deleted afterwards (about 1 GB while building); the finished bridge
# (about 110 MB) lives in ~/.local/share/watcher-dashboard/neolink and runs as a user service.
set -euo pipefail

VERSION="${NEOLINK_VERSION:-v1.2.6}"   # the release the dashboard was tested with
REPO="${NEOLINK_REPO:-https://github.com/borexola/neolink.net.git}"
BIN_DIR="${CAMERA_BRIDGE_DIR:-$HOME/.local/share/watcher-dashboard/neolink}"
WORK_ROOT="${CAMERA_BUILD_DIR:-$HOME/.cache/watcher-dashboard}"
PINS="${WATCHER_PINS:-$HOME/.local/share/watcher-dashboard/pins}"   # which exact code each installed version was
DOTNET_INSTALL="${DOTNET_INSTALL_URL:-https://dot.net/v1/dotnet-install.sh}"

say() { echo "[cameras] $*"; }

rid() {
  case "$(uname -m)" in
    x86_64) echo linux-x64 ;;
    aarch64|arm64) echo linux-arm64 ;;
    *) say "no .NET build for $(uname -m)"; exit 1 ;;
  esac
}

cmd_install() {
  for tool in git curl tar; do command -v "$tool" >/dev/null 2>&1 || { say "$tool is missing; install it first (Arch: sudo pacman -S $tool)"; exit 1; }; done
  local r; r="$(rid)"
  mkdir -p "$WORK_ROOT"
  local work; work="$(mktemp -d "$WORK_ROOT/neolink-build.XXXXXX")"
  trap "rm -rf '$work'" EXIT   # the build tools and sources (about 1 GB) go, whatever happens
  export DOTNET_ROOT="$work/dotnet" DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 NUGET_PACKAGES="$work/nuget"

  say "downloading the .NET 10 build tools (about 220 MB; used only for this build, deleted afterwards)"
  curl -fsSL -o "$work/dotnet-install.sh" "$DOTNET_INSTALL"
  bash "$work/dotnet-install.sh" --channel 10.0 --install-dir "$DOTNET_ROOT" --no-path >/dev/null
  "$DOTNET_ROOT/dotnet" --version >/dev/null || { say "the .NET tools did not install"; exit 1; }

  say "downloading Neolink.NET $VERSION"
  git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$VERSION" "$REPO" "$work/src"

  # A version name can be pointed at different code later. The first install writes down exactly which
  # code "$VERSION" was; from then on the same version name must be the same code, or nothing is built.
  local commit known
  commit="$(git -C "$work/src" rev-parse HEAD)"
  mkdir -p "$(dirname "$PINS")"
  known="$(grep -E "^neolink $VERSION " "$PINS" 2>/dev/null | awk '{print $3}' | head -1 || true)"
  known="${NEOLINK_COMMIT:-$known}"
  if [ -n "$known" ] && [ "$known" != "$commit" ]; then
    say "Neolink.NET $VERSION is not the same code as when it was first installed here (was ${known:0:12}, now ${commit:0:12})."
    say "Nothing was built. If the project really re-issued this version, delete the line for it in $PINS and try again."
    exit 1
  fi
  [ -n "$known" ] && say "Neolink.NET $VERSION is the same code as before (${commit:0:12})" || { echo "neolink $VERSION $commit" >> "$PINS"; say "remembering Neolink.NET $VERSION as ${commit:0:12}"; }

  say "building the bridge for $r (a few minutes the first time)"
  ( cd "$work/src" && "$DOTNET_ROOT/dotnet" publish src/Neolink.Server/Neolink.Server.csproj -c Release -r "$r" \
      --self-contained true -p:Version="${VERSION#v}" -o "$work/out" -nologo -v quiet ) || { say "the build failed; see the lines above"; exit 1; }
  [ -x "$work/out/neolink.net" ] || { say "the build finished but the program is missing"; exit 1; }
  DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 "$work/out/neolink.net" --version >/dev/null 2>&1 || { say "the new bridge does not start on this computer"; exit 1; }
  echo "$VERSION" > "$work/out/VERSION"
  echo "$commit" > "$work/out/COMMIT"

  mkdir -p "$(dirname "$BIN_DIR")"
  rm -rf "$BIN_DIR.old"
  [ -d "$BIN_DIR" ] && mv "$BIN_DIR" "$BIN_DIR.old"
  mv "$work/out" "$BIN_DIR"
  rm -rf "$BIN_DIR.old"
  say "installed Neolink.NET $VERSION in $BIN_DIR"
}

cmd_status() {
  local installed=false ver=""
  if [ -x "$BIN_DIR/neolink.net" ]; then installed=true; ver="$(cat "$BIN_DIR/VERSION" 2>/dev/null || true)"; fi
  printf '{"installed":%s,"binary":"%s","version":"%s","wanted":"%s"}\n' "$installed" "$BIN_DIR/neolink.net" "$ver" "$VERSION"
}

case "${1:-}" in
  install) cmd_install ;;
  status) cmd_status ;;
  *) echo "usage: $0 install|status"; exit 2 ;;
esac
