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
	"encoding/json"
	"io/fs"
	"log"
	"net/http"
	"os"

	webassets "github.com/Roaphy/OraPgStream"
)

func newHandler() http.Handler {
	sub, err := webassets.Sub()
	if err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"status": "ok"})
	})
	mux.Handle("/", http.FileServer(http.FS(sub)))
	return mux
}

func main() {
	mux := newHandler()

	addr := "127.0.0.1:8765"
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
