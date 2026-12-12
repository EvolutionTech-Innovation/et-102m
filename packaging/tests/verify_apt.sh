#!/usr/bin/env bash
# Simulate a local ET-102M Debian package against both signed Ubuntu release
# indexes. This is metadata resolution on the current APT version, not a
# desktop installation. No sudo, system package updates or device interaction.
set -euo pipefail
umask 077
export LC_ALL=C
if (( EUID == 0 || ($# != 1 && $# != 3) )); then
    echo 'Run unprivileged: bash verify_apt.sh UNIVERSAL.deb [OLD-JAMMY.deb OLD-NOBLE.deb]' >&2
    exit 2
fi
new=$(realpath "$1")
test "$(dpkg-deb -f "$new" Package)" = et102m
test "$(dpkg-deb -f "$new" Architecture)" = amd64
test -r /usr/share/keyrings/ubuntu-archive-keyring.gpg
stage=$(mktemp -d /tmp/et102m-apt.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
sha256sum "$new"
version=$(dpkg-deb -f "$new" Version)
for release in jammy noble; do
    case "$release" in
        jammy) py=3.10; old=${2:-} ;;
        noble) py=3.12; old=${3:-} ;;
    esac
    base="$stage/$release"
    mkdir -p "$base"/{lists/partial,etc/empty,cache/archives/partial,log,tmp,state}
    export TMPDIR="$base/tmp" APT_CONFIG="$base/etc/test.conf"
    : >"$base/state/status"
    : >"$base/etc/extra.conf"
    cat >"$APT_CONFIG" <<CFG
Dir::Etc "$base/etc/";
Dir::Etc::parts "$base/etc/empty";
Dir::Etc::main "$base/etc/extra.conf";
Dir::Etc::sourceparts "$base/etc/empty";
Dir::Etc::sourcelist "$base/etc/sources.list";
Dir::Etc::preferencesparts "$base/etc/empty";
Dir::Etc::trustedparts "$base/etc/empty";
Dir::State "$base/state/";
Dir::State::lists "$base/lists";
Dir::State::status "$base/state/status";
Dir::Cache "$base/cache/";
Dir::Log "$base/log/";
APT::Architecture "amd64";
APT::Architectures { "amd64"; };
Acquire::Languages "none";
Acquire::Retries "1";
Acquire::https::Timeout "30";
APT::Update::Error-Mode "any";
CFG
    echo "deb [arch=amd64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu $release main universe" >"$base/etc/sources.list"
    apt-get update
    apt-get -s --no-install-recommends install "$new" >"$base/new.log"
    grep -F "Inst et102m ($version local-deb [amd64])" "$base/new.log"
    grep -F "Inst python$py-venv " "$base/new.log"
    grep -E '^Inst python3(-venv)? ' "$base/new.log"
    echo "PASS $release clean dependency resolution"
    [[ -n "$old" ]] || continue
    # Generate a synthetic installed package database from the old dependency
    # closure and verify that it is consistent before testing the upgrade.
    old=$(realpath "$old")
    test "$(dpkg-deb -f "$old" Package)" = et102m
    old_version=$(dpkg-deb -f "$old" Version)
    dpkg --compare-versions "$old_version" lt "$version"
    apt-get -s --no-install-recommends install "$old" >"$base/old.log"
    mapfile -t deps < <(awk '/^Inst / && $2 != "et102m" {print $2}' "$base/old.log")
    test "${#deps[@]}" -gt 0
    {
        dpkg-deb -f "$old"
        echo
        apt-cache show --no-all-versions "${deps[@]}"
    } | awk '{print}; /^Package: /{print "Status: install ok installed"}' > "$base/state/synthetic"
    sim=(apt-get -s -o Dir::State::status="$base/state/synthetic")
    "${sim[@]}" check
    "${sim[@]}" --no-install-recommends install "$new" > "$base/upgrade.log"
    grep -F "Inst et102m [$old_version] ($version local-deb [amd64])" "$base/upgrade.log"
    grep -E '^1 upgraded, [0-9]+ newly installed, 0 to remove' "$base/upgrade.log"
    echo "PASS $release synthetic upgrade"
done
