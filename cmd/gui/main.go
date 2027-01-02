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

package main

import (
	"context"
	"encoding/json"
	"io/fs"
	"log"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"time"

	webassets "github.com/Roaphy/OraPgStream"
)

const cmdTimeout = 15 * time.Second

var serviceStates = map[string]bool{
	"active":       true,
	"inactive":     true,
	"failed":       true,
	"activating":   true,
	"deactivating": true,
	"reloading":    true,
	"unknown":      true,
}

func envOr(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func runCmd(name string, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), cmdTimeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, args...)
	out, err := cmd.CombinedOutput()
	return string(out), err
}

func writeJSON(w http.ResponseWriter, status int, v interface{}) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func newHandler() http.Handler {
	sub, err := webassets.Sub()
	if err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()

	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})

	mux.HandleFunc("/api/status", func(w http.ResponseWriter, r *http.Request) {
		cfg := envOr("ORAPGSTREAM_CONFIG", "internal/cleanroom/config.yaml")
		python := envOr("ORAPGSTREAM_PYTHON", "python3")
		engineDir := envOr("ORAPGSTREAM_ENGINE_DIR", "internal/cleanroom")
		out, err := runCmd(python, engineDir+"/pg_apply.py", "--config", cfg, "--status")
		if err != nil {
			writeJSON(w, http.StatusOK, map[string]string{"status": "error", "output": out, "error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok", "output": strings.TrimSpace(out)})
	})

	mux.HandleFunc("/api/service", func(w http.ResponseWriter, r *http.Request) {
		svc := envOr("ORAPGSTREAM_SERVICE", "orapgstream")
		out, _ := runCmd("systemctl", "is-active", svc)
		state := strings.TrimSpace(out)
		if !serviceStates[state] {
			state = "unknown"
		}
		writeJSON(w, http.StatusOK, map[string]string{"service": svc, "state": state})
	})

	mux.HandleFunc("/api/service/", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		action := strings.TrimPrefix(r.URL.Path, "/api/service/")
		if action != "start" && action != "stop" && action != "restart" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		svc := envOr("ORAPGSTREAM_SERVICE", "orapgstream")
		out, err := runCmd("sudo", "-n", "systemctl", action, svc)
		if err != nil {
			writeJSON(w, http.StatusOK, map[string]string{"action": action, "result": "error", "output": out, "error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{"action": action, "result": "ok", "output": strings.TrimSpace(out)})
	})

	mux.Handle("/", http.FileServer(http.FS(sub)))
	return mux
}

func main() {
	mux := newHandler()

	addr := "127.0.0.1:8768"
	if p := os.Getenv("PORT"); p != "" {
		addr = "127.0.0.1:" + p
	}
	log.Printf("OraPgStream GUI listening on http://%s", addr)
	log.Fatal(http.ListenAndServe(addr, mux))
}

// EmbeddedAssets returns the embedded web filesystem for tests.
func EmbeddedAssets() (fs.FS, error) {
	return webassets.Sub()
}
