// Copyright 2026 Mustafa Hassan
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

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
