package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestHealthEndpoint(t *testing.T) {
	h := newHandler()
	req := httptest.NewRequest(http.MethodGet, "/api/health", nil)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want %d", rec.Code, http.StatusOK)
	}
	body, _ := io.ReadAll(rec.Body)
	if !strings.Contains(string(body), "\"status\":\"ok\"") && !strings.Contains(string(body), "\"status\": \"ok\"") {
		t.Fatalf("unexpected body: %s", body)
	}
}

func TestEmbeddedAssets(t *testing.T) {
	fsys, err := EmbeddedAssets()
	if err != nil {
		t.Fatal(err)
	}
	f, err := fsys.Open("index.html")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	data, _ := io.ReadAll(f)
	if !strings.Contains(string(data), "OraPgStream") {
		t.Fatalf("index.html missing expected content")
	}
}
