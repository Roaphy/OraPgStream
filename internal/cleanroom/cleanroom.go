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
