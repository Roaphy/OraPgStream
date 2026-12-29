// Package dml bridges the Go web GUI to the legacy DmlGenerator.py workload.
package dml

import (
	_ "embed"
	"fmt"
	"os"
	"os/exec"
)

//go:embed DmlGenerator.py
var script []byte

// Run executes the embedded DmlGenerator.py with the given arguments.
func Run(args []string) error {
	f, err := os.CreateTemp("", "DmlGenerator-*.py")
	if err != nil {
		return err
	}
	name := f.Name()
	if _, err := f.Write(script); err != nil {
		f.Close()
		_ = os.Remove(name)
		return err
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(name)
		return err
	}
	cmdArgs := append([]string{name}, args...)
	cmd := exec.Command("python3", cmdArgs...)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	cmd.Stdin = os.Stdin
	runErr := cmd.Run()
	_ = os.Remove(name)
	if runErr != nil {
		return fmt.Errorf("dml generator: %w", runErr)
	}
	return nil
}
