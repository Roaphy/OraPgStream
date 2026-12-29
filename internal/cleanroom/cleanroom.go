// Package cleanroom integrates the clean-room Python implementation.
package cleanroom

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
)

// Dir returns the cleanroom directory, honoring the CLEANROOM_DIR env var.
func Dir() string {
	if d := os.Getenv("CLEANROOM_DIR"); d != "" {
		return d
	}
	return "internal/cleanroom"
}

// Run executes a cleanroom Python entry point with the given arguments.
func Run(script string, args []string) error {
	path := filepath.Join(Dir(), script)
	cmdArgs := append([]string{path}, args...)
	cmd := exec.Command("python3", cmdArgs...)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Stdin = os.Stdin
	if err := cmd.Run(); err != nil {
		return fmt.Errorf("cleanroom %s: %w", script, err)
	}
	return nil
}
