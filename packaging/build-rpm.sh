#!/bin/bash
# Build the OraPgStream RPM. Run on a RHEL/Fedora system with rpmbuild installed.
set -euo pipefail

VERSION="${1:-2.3}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RPMBUILD="${RPMBUILD_DIR:-$HOME/rpmbuild}"

mkdir -p "$RPMBUILD"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}

TARBALL="$RPMBUILD/SOURCES/orapgstream-$VERSION.tar.gz"
tar -czf "$TARBALL" \
    --transform "s,^.,orapgstream-$VERSION," \
    --exclude='./.git' \
    --exclude='./.github' \
    -C "$ROOT" .

sed "s/^Version:.*/Version:        $VERSION/" "$ROOT/packaging/orapgstream.spec" \
    > "$RPMBUILD/SPECS/orapgstream.spec"

rpmbuild -ba --nodeps --define "_topdir $RPMBUILD" "$RPMBUILD/SPECS/orapgstream.spec"

echo "RPMs are in $RPMBUILD/RPMS"
