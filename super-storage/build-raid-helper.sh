#!/bin/bash
set -euo pipefail

source_dir=$(dirname "$(realpath -- "${BASH_SOURCE[0]}")")
destination=${1:-.}
version=$(<"$source_dir/VERSION")
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+-alpha$ ]]
package_version=${version%-alpha}~alpha
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 0755 "$stage"
install -d -m 0755 "$stage/DEBIAN" "$stage/usr/lib/super-storage" "$destination"
install -m 0755 "$source_dir/raid-create" "$stage/usr/lib/super-storage/create-array"
install -m 0644 "$source_dir"/{backends.py,inventory.py} "$stage/usr/lib/super-storage/"
cat >"$stage/DEBIAN/control" <<EOF
Package: super-storage-raid-helper
Version: $package_version
Architecture: all
Maintainer: Linux Workshop Toolkit contributors
Depends: python3, util-linux, libblkid1, mdadm
Description: Super Storage privileged RAID creation helper
 Checks a confirmed drive selection before creating an mdraid array.
EOF
dpkg-deb --root-owner-group --build "$stage" "$destination/super-storage-raid-helper_${package_version}_all.deb"
