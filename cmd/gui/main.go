package main

import (
	"encoding/json"
	"log"
	"net/http"
	"os"
	"path/filepath"
)

func main() {
	webDir := os.Getenv("WEB_DIR")
	if webDir == "" {
		webDir = "web"
	}
	// Resolve relative to the executable's directory when possible.
	if !filepath.IsAbs(webDir) {
		if exe, err := os.Executable(); err == nil {
			candidate := filepath.Join(filepath.Dir(exe), webDir)
			if info, err := os.Stat(candidate); err == nil && info.IsDir() {
				webDir = candidate
			}
		}
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/api/health", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"status": "ok"})
	})
	mux.Handle("/", http.FileServer(http.Dir(webDir)))

	addr := "127.0.0.1:8765"
	if p := os.Getenv("PORT"); p != "" {
		addr = "127.0.0.1:" + p
	}
	log.Printf("OraPgStream GUI listening on http://%s (web=%s)", addr, webDir)
	log.Fatal(http.ListenAndServe(addr, mux))
}
