package main

import (
	"encoding/json"
	"log"
	"net/http"
	"os"

	webassets "github.com/Roaphy/OraPgStream"
)

func main() {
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

	addr := "127.0.0.1:8765"
	if p := os.Getenv("PORT"); p != "" {
		addr = "127.0.0.1:" + p
	}
	log.Printf("OraPgStream GUI listening on http://%s", addr)
	log.Fatal(http.ListenAndServe(addr, mux))
}
