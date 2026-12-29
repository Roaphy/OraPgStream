// Package webassets embeds the web UI assets into the binary.
package webassets

import (
	"embed"
	"io/fs"
)

//go:embed web
var FS embed.FS

// Sub returns the embedded web directory as an fs.FS.
func Sub() (fs.FS, error) {
	return fs.Sub(FS, "web")
}
